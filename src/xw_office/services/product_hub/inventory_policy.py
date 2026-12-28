"""Shared stock and print policy calculations.

Keeping these rules pure makes the invoice planner, product UI, and future Hub
worker agree on quantities before any printer or ledger side effect occurs.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import json
import uuid
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from xw_office.repositories.settings_kv import SettingKvRepository
    from xw_office.repositories.product_hub import ResolvedSku
    from xw_office.models.product_hub_inventory import InventoryStock
    from xw_office.models.product_hub import PrintRule, Product, ProductVariant


OPENING_KEY = "product_hub.inventory_opening.main.v1"
START_LOCK = "product_hub.inventory.start.main"
RECOUNT_KEY = "product_hub.inventory_opening.recounts.v1"


def effective_opening_rows(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep the original cohort immutable and overlay only recorded resolutions."""
    rows = snapshot.get("rows", [])
    resolved = snapshot.get("resolved", {})
    if not isinstance(rows, list) or not isinstance(resolved, dict):
        raise ValueError("Startliste prüfen")
    return [resolved[row["variant_id"]] if row["variant_id"] in resolved else row for row in rows]


def opening_blocks(settings: SettingKvRepository) -> set[uuid.UUID]:
    """Only explicit conflicts in the frozen opening cohort block later operations."""
    raw = settings.get_value_json(OPENING_KEY)
    if not raw:
        return set()
    cleared = json.loads(settings.get_value_json(RECOUNT_KEY) or "{}")
    return {
        uuid.UUID(str(row["variant_id"])) for row in effective_opening_rows(json.loads(raw))
        if row["status"] == "review" and row["variant_id"] not in cleared
    }


def require_clear_variant(variant_id: uuid.UUID, blocked: set[uuid.UUID]) -> None:
    if variant_id in blocked:
        raise ValueError("Erstbestand prüfen: Variante für Buchungen gesperrt")


class ArticleKind(StrEnum):
    EXTERNAL_PRINT = "external_print"
    POD = "pod"
    DIGITAL = "digital"


def resolve_article_kind(variant: ProductVariant, product: Product) -> str:
    """Only explicit, consistent classifications may drive stock or production."""
    variant_kind = (variant.attributes or {}).get("article_kind")
    product_kind = (product.attributes or {}).get("article_kind")
    if (product.category or "").strip().casefold() == "dienstleistung":
        return _service_kind(variant_kind or product_kind)
    return _consistent_kind(variant_kind, product_kind)


def _consistent_kind(variant_kind: object, product_kind: object) -> str:
    if variant_kind and product_kind:
        if variant_kind != product_kind:
            return ""
    kind = variant_kind or product_kind
    if kind not in ("external_print", "pod", "digital"):
        return ""
    return str(kind)


def _service_kind(explicit: object) -> str:
    # A conflicting explicit production rule needs review.
    return "" if explicit else "service"


def has_stock_kind(variant: ProductVariant, product: Product) -> bool:
    return resolve_article_kind(variant, product) not in ("service", "digital")


def excluded_from_stock(variant: ProductVariant, product: Product, kind: str) -> bool:
    if not variant.stock_enabled or product.product_type == "digital":
        return True
    return kind in ("digital", "service")


@dataclass(frozen=True)
class StockAvailability:
    on_hand: int
    reserved: int

    @property
    def available(self) -> int:
        return max(0, int(self.on_hand) - int(self.reserved))


@dataclass(frozen=True)
class PrintPlan:
    article_kind: ArticleKind
    demand: int
    available_before: int
    consume_from_stock: int
    print_qty: int
    shortage: int
    reason: str


def print_profile(
    variant: ProductVariant, stock: InventoryStock | None, rule: PrintRule | None,
) -> tuple[int, str]:
    mode = str(variant.attributes.get("print_mode") or ("multiple" if rule is not None else "minimum"))
    if mode == "exact":
        return 1, mode
    if mode not in {"minimum", "multiple"}:
        raise ValueError(f"{variant.sku}: Druckmodus prüfen")
    if rule is not None:
        return max(1, rule.reprint_batch_qty), mode
    return max(1, stock.default_reprint_qty if stock else 1), mode


def _local_variant(sku: str, resolved: ResolvedSku | None) -> ResolvedSku:
    if resolved is None or resolved.matched_via != "sku":
        raise ValueError(f"{sku}: eindeutige Lagerausgabe fehlt")
    if sku.strip().upper() == "XW-010":
        raise ValueError(f"{sku}: Sammel-SKU prüfen")
    return resolved


def local_print_tracking(sku: str, resolved: ResolvedSku | None) -> bool:
    """Only explicit POD variants may add copies to the journal."""
    match = _local_variant(sku, resolved)
    variant, product = match.variant, match.product
    if not _physical_product(product) or not variant.active:
        raise ValueError(f"{sku}: Produkt prüfen")
    kind = resolve_article_kind(variant, product)
    if kind in ("digital", "service"):
        raise ValueError(f"{sku}: Keine physische Druckausgabe")
    if not variant.stock_enabled:
        return False
    if kind != "pod":
        raise ValueError(f"{sku}: Artikelart prüfen oder Druckerei nachbestellen")
    return True


def _physical_product(product: Product) -> bool:
    return product.active and product.status == "live" and product.product_type == "physical"


def plan_variant(
    sku: str, demand: int, resolved: ResolvedSku, stock: InventoryStock | None, rule: PrintRule | None = None,
) -> PrintPlan:
    variant, product = resolved.variant, resolved.product
    if not all((variant.active, _physical_product(product), variant.stock_enabled)):
        raise ValueError(f"{sku}: keine aktive Lagerausgabe")
    kind = resolve_article_kind(variant, product)
    if kind not in ("external_print", "pod"):
        raise ValueError(f"{sku}: Artikelart prüfen")
    available = StockAvailability(stock.on_hand, stock.reserved) if stock else StockAvailability(0, 0)
    minimum, mode = print_profile(variant, stock, rule)
    return build_print_plan(
        article_kind=str(kind), demand=demand, availability=available,
        minimum_qty=None if mode == "multiple" else minimum, pod_batch_qty=minimum,
    )


def build_print_plan(
    *,
    article_kind: ArticleKind | str,
    demand: int,
    availability: StockAvailability,
    pod_batch_qty: int = 3,
    minimum_qty: int | None = None,
) -> PrintPlan:
    """Plan stock consumption and production without changing stock.

    External-print items never trigger an automatic local production run; their
    shortage is a replenishment signal. POD items print whole batches, while
    digital items have no physical demand. Negative inputs are rejected so callers
    cannot accidentally hide an accounting error by clamping it.
    """
    kind = ArticleKind(str(article_kind))
    if min(demand, availability.on_hand, availability.reserved) < 0:
        raise ValueError("Bestands- und Bedarfsmengen dürfen nicht negativ sein")
    if minimum_qty is not None:
        _validate_minimum(minimum_qty)
    if pod_batch_qty <= 0:
        raise ValueError("POD-Druckcharge muss größer als 0 sein")
    requested = int(demand)
    available = availability.available
    if kind is ArticleKind.DIGITAL:
        return PrintPlan(kind, requested, available, 0, 0, 0, "digital")

    consume = min(requested, available)
    shortage = requested - consume
    if shortage == 0:
        return PrintPlan(kind, requested, available, consume, 0, 0, "lager")
    if kind is ArticleKind.EXTERNAL_PRINT:
        return PrintPlan(kind, requested, available, consume, 0, shortage, "replenishment")
    if minimum_qty is not None:
        return PrintPlan(kind, requested, available, consume, max(shortage, minimum_qty), shortage, "minimum")
    batches = ((shortage + pod_batch_qty - 1) // pod_batch_qty) * pod_batch_qty
    return PrintPlan(kind, requested, available, consume, batches, shortage, "pod_batch")


def _validate_minimum(value: int) -> None:
    if value < 1:
        raise ValueError("Mindestdruck muss positiv sein")


__all__ = ["ArticleKind", "PrintPlan", "StockAvailability", "build_print_plan"]
