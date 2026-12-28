"""Refresh Product Hub reorder points from finalized sevDesk history."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from collections import Counter
from decimal import Decimal
import datetime as dt
import json
from uuid import UUID, uuid4
from collections.abc import Callable, Iterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from xw_office.models.product_hub import Product, ProductSkuAlias, ProductVariant
from xw_office.models.product_hub_inventory import InventoryStock
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.print_recommendation import ActiveRule, recommend
from xw_office.services.product_hub.inventory_policy import resolve_article_kind, print_profile
from xw_office.services.product_hub.print_rules import RECOMMENDATIONS
from xw_office.services.product_hub.sevdesk_feed_validation import document_state, feed_quantity
from xw_office.services.product_hub.sevdesk_credit_note_inventory import _origin_invoice_id, _origin_position_key

from xw_office.repositories.product_hub import ProductFilter, ProductHubRepository
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.services.product_hub.inventory import DEFAULT_LOCATION_CODE, InventoryV2Service
from xw_office.services.product_hub.inventory_forecast import FinalizedSale, ReorderPointResult
from xw_office.services.product_hub.sevdesk_history_audit import SevdeskHistoryProvider, _parse_date, _position_sku


@dataclass
class ForecastRefreshResult:
    suggestions: dict[str, dict[str, object]] = field(default_factory=dict)
    refreshed: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    results: list[ReorderPointResult] = field(default_factory=list)


@dataclass(frozen=True)
class _Profile:
    variant: ProductVariant
    product: Product
    stock: InventoryStock | None
    rule: ActiveRule


class InventoryForecastRefreshService:
    """Recompute every active physical variant without touching sales history."""

    def __init__(
        self, session_factory: sessionmaker[Session], provider: SevdeskHistoryProvider
    ) -> None:
        self._factory = session_factory
        self._products = ProductHubRepository(session_factory)
        self._inventory = InventoryRepository(session_factory)
        self._service = InventoryV2Service(session_factory)
        self._provider = provider
        self._settings = SettingKvRepository(session_factory)

    def refresh(self, *, as_of: dt.date | None = None, years: int = 5, dry_run: bool = False) -> ForecastRefreshResult:
        as_of = as_of or dt.date.today()
        window_start = _window_start(as_of, years)
        generation = uuid4().hex
        if not dry_run:
            self._settings.mutate_value_json(RECOMMENDATIONS, lambda raw: json.dumps({
                **json.loads(raw or "{}"), "stale": True, "generation": generation,
            }))
        history, review = self._load_history(window_start=window_start, as_of=as_of)
        history, review = self._resolve_sales(history, review)
        result = ForecastRefreshResult()
        for profile in self._profiles():
            variant = profile.variant
            sku = variant.sku.strip().upper()
            sales = history.get(sku, [])
            suggestion = _suggestion(profile, sales, as_of)
            if sku in review and suggestion["status"] != "not_applicable":
                suggestion = {"status": "review"}
            result.suggestions[str(variant.id)] = {"sku": sku, **suggestion}
            if any((dry_run, sku in review, not _forecast_enabled(profile))):
                result.skipped += 1
                continue
            self._refresh_threshold(result, profile, sales, as_of)
        if not dry_run:
            self._publish(generation, as_of, result)
        return result

    def _profiles(self) -> Iterator[_Profile]:
        products = self._products.list_products(ProductFilter(status="live", active=True))
        by_id = {product.id: product for product in products}
        variants = self._products.list_variants_for_products(list(by_id))
        rules = {rule.variant_id: rule for rule in self._products.list_print_rules_for_variants(
            [variant.id for variant in variants]
        )}
        location = self._inventory.get_location_by_code(DEFAULT_LOCATION_CODE)
        for variant in variants:
            product = by_id.get(variant.product_id)
            if product is None or not variant.active:
                continue
            stock = self._inventory.get_stock(variant.id, location.id) if location else None
            yield _Profile(variant, product, stock, ActiveRule(*print_profile(variant, stock, rules.get(variant.id))))

    def _refresh_threshold(
        self, result: ForecastRefreshResult, profile: _Profile, sales: list[FinalizedSale], as_of: dt.date,
    ) -> None:
        variant, product = profile.variant, profile.product
        try:
            forecast = self._service.refresh_reorder_point(
                variant_id=variant.id, sales=sales, as_of=as_of,
                sellable_since=product.release_date,
            )
        except Exception as exc:  # noqa: BLE001 - continue independent variants
            result.errors.append(f"{variant.sku}: {exc}")
            return
        result.refreshed += 1
        result.results.append(forecast)

    def _resolve_sales(
        self, history: dict[str, list[FinalizedSale]], review: set[str]
    ) -> tuple[dict[str, list[FinalizedSale]], set[str]]:
        with self._factory() as session:
            variants = list(session.scalars(select(ProductVariant)))
            aliases = list(session.scalars(select(ProductSkuAlias)))
            relevant = [a for a in aliases if a.alias_sku.strip().upper() in history.keys() | review]
            return _map_sales(history, review, variants, relevant)

    def _publish(self, generation: str, as_of: dt.date, result: ForecastRefreshResult) -> None:
        def finish(raw: str | None) -> str:
            if json.loads(raw or "{}").get("generation") != generation:
                raise ValueError("Neuere Prognose gestartet. Veraltetes Ergebnis verworfen.")
            return json.dumps({
                "stale": False, "as_of": as_of.isoformat(), "variants": result.suggestions,
                "generation": generation,
            })

        self._settings.mutate_value_json(RECOMMENDATIONS, finish)

    def _load_history(self, *, window_start: dt.date, as_of: dt.date) -> tuple[dict[str, list[FinalizedSale]], set[str]]:
        review: set[str] = set()
        sales: dict[tuple[str, str], FinalizedSale] = {}
        credits: dict[tuple[str, str], tuple[tuple[str, str], str, int]] = {}
        for document, positions, signed, occurred_on in self._window_documents(window_start, as_of):
            lines = _valid_positions(document, positions, review)
            if signed > 0:
                for identity, sku, quantity, _ in lines:
                    sales[identity] = FinalizedSale(sku, occurred_on, quantity)
                continue
            for identity, sku, quantity, position in lines:
                origin = (_origin_invoice_id(document), _origin_position_key(position))
                credits[identity] = (origin, sku, quantity)
        history = _net_history(sales, credits, review)
        return history, review

    def _window_documents(
        self, start: dt.date, as_of: dt.date
    ) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]], int, dt.date]]:
        end = as_of.replace(day=1)
        for year in range(start.year, (end - dt.timedelta(days=1)).year + 1):
            for document, positions, signed in self._documents_for_year(year):
                day = _parse_date(document, ("invoiceDate", "creditNoteDate", "date", "create", "updated"))
                if day is None:
                    raise ValueError("sevDesk-Historie unvollständig: Belegdatum fehlt")
                if not start <= day < end:
                    continue
                if not positions:
                    positions = self._single_loader(signed)(str(document["id"]))
                if not positions:
                    raise ValueError("sevDesk-Historie unvollständig: Belegpositionen fehlen")
                yield document, positions, signed, day

    def _single_loader(self, signed: int) -> Callable[[str], list[dict[str, Any]]]:
        if signed == 1:
            return self._provider.list_invoice_positions
        return self._provider.list_credit_note_positions

    def _documents_for_year(
        self, year: int
    ) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]], int]]:
        invoices = [
            document
            for document in self._provider.list_invoices_for_year(year)
            if not _is_draft(document) and not _is_reminder(document)
        ]
        credits = [
            document
            for document in self._provider.list_credit_notes_for_year(year)
            if not _is_draft(document)
        ]
        invoice_positions = self._positions_by_document(
            invoices, resource="invoice", bulk_name="list_invoice_positions_bulk"
        )
        credit_positions = self._positions_by_document(
            credits, resource="creditNote", bulk_name="list_credit_note_positions_bulk"
        )
        for document in invoices:
            document_id = str(document.get("id") or "")
            yield document, invoice_positions.get(document_id, []), 1
        for document in credits:
            document_id = str(document.get("id") or "")
            yield document, credit_positions.get(document_id, []), -1

    def _positions_by_document(
        self,
        documents: list[dict[str, Any]],
        *,
        resource: str,
        bulk_name: str,
    ) -> dict[str, list[dict[str, Any]]]:
        document_ids = [str(document.get("id") or "").strip() for document in documents]
        if not document_ids:
            return {}
        if not all(document_ids):
            raise ValueError("sevDesk-Historie unvollständig: Beleg-ID fehlt")
        bulk_loader = getattr(self._provider, bulk_name, None)
        if callable(bulk_loader):
            return _group_positions(bulk_loader(document_ids), resource)
        single_loader = self._single_loader(1 if resource == "invoice" else -1)
        return {document_id: single_loader(document_id) for document_id in document_ids}


def _is_reminder(document: dict[str, Any]) -> bool:
    return str(document.get("invoiceType") or "").strip().upper() == "MA"


def _group_positions(rows: list[dict[str, Any]], resource: str) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("sevDesk-Historie unvollständig: ungültige Position")
        parent = row.get(resource)
        parent_id = str(parent.get("id") if isinstance(parent, dict) else parent or "").strip()
        if not parent_id:
            raise ValueError("sevDesk-Historie unvollständig: Belegbezug fehlt")
        grouped.setdefault(parent_id, []).append(row)
    return grouped


def _net_history(
    sales: dict[tuple[str, str], FinalizedSale],
    credits: dict[tuple[str, str], tuple[tuple[str, str], str, int]], review: set[str],
) -> dict[str, list[FinalizedSale]]:
    for origin, sku, quantity in credits.values():
        sale = sales.get(origin)
        if sale is None:
            review.add(sku)
            continue
        if sale.sku != sku or quantity > sale.quantity:
            review.update((sku, sale.sku))
            continue
        sales[origin] = replace(sale, quantity=sale.quantity - quantity)
    history: dict[str, list[FinalizedSale]] = {}
    for sale in sales.values():
        history.setdefault(sale.sku, []).append(sale)
    return history


def _map_sales(
    history: dict[str, list[FinalizedSale]], review: set[str],
    variants: list[ProductVariant], aliases: list[ProductSkuAlias],
) -> tuple[dict[str, list[FinalizedSale]], set[str]]:
    canonical = Counter(v.sku.strip().upper() for v in variants)
    review.update(sku for sku, count in canonical.items() if count > 1)
    by_id = {v.id: v for v in variants}
    targets = _alias_map(aliases, by_id, canonical, review)
    mapped: dict[str, list[FinalizedSale]] = {}
    for sku, sales in history.items():
        target = targets.get(sku, sku)
        mapped.setdefault(target, []).extend(replace(sale, sku=target) for sale in sales)
    review.update(targets.get(sku, sku) for sku in set(review))
    return mapped, review


def _alias_map(
    aliases: list[ProductSkuAlias], variants: dict[UUID, ProductVariant],
    canonical: Counter[str], review: set[str],
) -> dict[str, str]:
    targets = {}
    counts = Counter(alias.alias_sku.strip().upper() for alias in aliases)
    for alias in aliases:
        sku = alias.alias_sku.strip().upper()
        variant = variants.get(alias.variant_id) if alias.variant_id else None
        if variant is None or variant.product_id != alias.product_id:
            review.update(v.sku.strip().upper() for v in variants.values() if v.product_id == alias.product_id)
            continue
        target = variant.sku.strip().upper()
        if sku == target:
            continue
        if any((sku in canonical, counts[sku] > 1, sku == "XW-010")):
            review.update((sku, target))
            continue
        targets[sku] = target
    return targets


def _forecast_enabled(profile: _Profile) -> bool:
    variant, product, stock = profile.variant, profile.product, profile.stock
    kind = resolve_article_kind(variant, product)
    return all((variant.stock_enabled, product.product_type == "physical", kind in ("pod", "external_print"),
                stock is None or stock.reorder_mode != "off"))


def _suggestion(
    profile: _Profile, sales: list[FinalizedSale], as_of: dt.date,
) -> dict[str, object]:
    variant, product = profile.variant, profile.product
    kind = resolve_article_kind(variant, product)
    if not variant.stock_enabled or product.product_type != "physical":
        return {"status": "not_applicable", "kind": product.product_type}
    if kind in ("digital", "external_print", "service"):
        return {"status": "not_applicable", "kind": kind}
    if kind != "pod" or variant.sku.strip().upper() in {"XW-010", ""}:
        return {"status": "review"}
    start = as_of.replace(year=as_of.year - 1, day=1)
    return recommend(sales, start=max(start, product.release_date or start), end=as_of.replace(day=1), rule=profile.rule)


def _whole_units(units: Decimal | None) -> bool:
    return units is not None and units == units.to_integral_value()


def _valid_positions(
    document: dict[str, Any], positions: list[dict[str, Any]], review: set[str]
) -> Iterator[tuple[tuple[str, str], str, int, dict[str, Any]]]:
    document_id = str(document.get("id") or "")
    final = document_state(document) == "final"
    for position in positions:
        sku = _position_sku(position).upper()
        if not sku:
            continue
        units = feed_quantity(position)
        if not final or not _whole_units(units):
            review.add(sku)
            continue
        if not units:
            continue
        position_id = str(position.get("id") or "")
        if not position_id:
            review.add(sku)
            continue
        yield (document_id, position_id), sku, int(units), position


def _is_draft(document: dict[str, Any]) -> bool:
    status = document.get("status")
    if not isinstance(status, (int, float, str)):
        status = ""
    try:
        return int(status) == 100
    except (TypeError, ValueError):
        return str(document.get("status") or "").strip().casefold() in {"draft", "entwurf"}


def _window_start(as_of: dt.date, years: int) -> dt.date:
    end = as_of.replace(day=1)
    index = end.year * 12 + end.month - 1 - years * 12
    return dt.date(index // 12, index % 12 + 1, 1)


__all__ = ["ForecastRefreshResult", "InventoryForecastRefreshService"]
