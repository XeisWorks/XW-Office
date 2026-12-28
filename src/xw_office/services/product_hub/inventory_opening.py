"""Freeze the MAIN opening cohort and book it in a single transaction."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from contextlib import nullcontext
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, TypedDict

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.inventory_count import InventoryCountLine, InventoryCountSession
from xw_office.models.product_hub import Product, ProductSkuAlias, ProductVariant
from xw_office.models.product_hub_inventory import InventoryLocation, InventoryMovement, InventoryStock
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.sevdesk_feed_checkpoint import resolve_invoice_feed_since, set_invoice_feed_start

from xw_office.services.product_hub.inventory_policy import (
    resolve_article_kind,
    OPENING_KEY, RECOUNT_KEY, START_LOCK, effective_opening_rows, opening_blocks,
)
from xw_office.services.product_hub.opening_reconciliation import cached_balances, exact_alias_targets


@dataclass(frozen=True)
class OpeningRow:
    variant_id: str
    sku: str
    kind: str
    status: str
    delta: int = 0
    on_hand: int = 0
    issue: str = ""
    legacy_sku: str = ""


@dataclass(frozen=True)
class OpeningPreview:
    rows: list[OpeningRow]
    legacy: dict[str, object]
    first_eligible_date: dt.date

    def fingerprint(self) -> str:
        payload = {
            "rows": [row.__dict__ for row in self.rows],
            "legacy": self.legacy,
            "first_eligible_date": self.first_eligible_date.isoformat(),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def verify(self, expected: str) -> None:
        if self.fingerprint() != expected:
            raise ValueError("Vorschau geändert")
        if not any(row.status != "review" for row in self.rows):
            raise ValueError("Keine freigegebene Lagerausgabe")


def opening_preview(factory: sessionmaker[Session], first_eligible_date: dt.date) -> OpeningPreview:
    with factory.begin() as session:
        settings = SettingKvRepository(session)
        with settings.advisory_lock(OPENING_KEY):
            rows = [] if settings.get_value_json(OPENING_KEY) else _preview(session, _main_location(session, False))
            return OpeningPreview(rows, _opening_values(settings), first_eligible_date)


def opening(
    factory: sessionmaker[Session], *, apply: bool = False, first_eligible_date: dt.date | None = None,
    expected_preview: str | None = None,
) -> list[OpeningRow]:
    """Preview without writes. Applying requires an agreed sales boundary."""
    with factory.begin() as session:
        settings = SettingKvRepository(session)
        guard = settings.advisory_lock(START_LOCK) if apply else nullcontext()
        with guard, settings.advisory_lock(OPENING_KEY):
            if settings.get_value_json(OPENING_KEY):
                return []
            location = _main_location(session, apply)
            rows = _preview(session, location)
            if apply:
                if first_eligible_date is None:
                    raise ValueError("Stichtag für neue Verkäufe fehlt")
                preview = OpeningPreview(rows, _opening_values(settings), first_eligible_date)
                if expected_preview is not None:
                    preview.verify(expected_preview)
                _commit_opening(factory, session, preview)
            return rows


def _main_location(session: Session, apply: bool) -> InventoryLocation | None:
    query = select(InventoryLocation).filter_by(code="MAIN")
    if not apply:
        return session.scalar(query)
    location = session.scalar(query.with_for_update())
    if location is None:
        return InventoryRepository(session).get_or_create_location(code="MAIN", name="Hauptlager")
    return location


def _commit_opening(factory: sessionmaker[Session], session: Session, preview: OpeningPreview) -> None:
    settings = SettingKvRepository(session)
    set_invoice_feed_start(settings, first_eligible_date=preview.first_eligible_date)
    if resolve_invoice_feed_since(settings, requested_since=dt.date.min) != preview.first_eligible_date:
        raise ValueError("Verkaufsstichtag widerspricht bestehender Inventur")
    _apply(factory, session, preview.rows)
    settings.set_value_json(OPENING_KEY, json.dumps({
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
        "rows": [row.__dict__ for row in preview.rows],
        "legacy_sources": preview.legacy,
        "first_eligible_date": preview.first_eligible_date.isoformat(),
        "preview": preview.fingerprint(),
    }))
    _initialize_zero_alerts(session, preview.rows)


def _initialize_zero_alerts(session: Session, rows: list[OpeningRow]) -> None:
    repository = InventoryRepository(session)
    location = repository.get_or_create_location(code="MAIN", name="Hauptlager")
    for row in rows:
        if any((row.status in {"review", "excluded"}, row.delta, row.on_hand)):
            continue
        variant_id = uuid.UUID(row.variant_id)
        if repository.get_stock(variant_id, location.id) is None:
            repository.set_stock_thresholds(variant_id, location.id, reorder_mode="off" if row.kind == "pod" else "auto")
        repository.reconcile_alert(variant_id, location.id)


class OpeningReport(TypedDict):
    created: str
    counts: dict[str, int]
    review: list[str]
    errors: list[str]
    balances: dict[str, int]


def opening_report(factory: sessionmaker[Session]) -> OpeningReport | None:
    """Verify the frozen list against the opening movements and today's ledger."""
    with factory() as session:
        settings = SettingKvRepository(session)
        raw = settings.get_value_json(OPENING_KEY)
        if not raw:
            return None
        snapshot = json.loads(raw)
        rows = [OpeningRow(**item) for item in effective_opening_rows(snapshot)]
        repository = InventoryRepository(session)
        location = repository.get_location_by_code("MAIN")
        if location is None:
            raise ValueError("Erstbelegung ohne Lager MAIN")
        balances, errors = _verify_journal(session, location, rows)
        blocked = opening_blocks(settings)
        return {
            "created": snapshot["created"], "counts": dict(Counter(row.status for row in rows)),
            "review": [row.sku for row in rows if uuid.UUID(row.variant_id) in blocked],
            "errors": errors, "balances": balances,
        }


def _verify_journal(
    session: Session, location: InventoryLocation, rows: list[OpeningRow]
) -> tuple[dict[str, int], list[str]]:
    repository = InventoryRepository(session)
    ids = [uuid.UUID(row.variant_id) for row in rows]
    ledger = repository.list_ledger_balances_by_variants(ids, location.id)
    stocks = {s.variant_id: s.on_hand for s in repository.list_stock_by_variants(ids, location.id)}
    movements = {m.idempotency_key: m for m in session.scalars(
        select(InventoryMovement).filter_by(location_id=location.id, source=OPENING_KEY)
    )}
    errors = []
    balances = {}
    for row in rows:
        variant_id = uuid.UUID(row.variant_id)
        balances[row.sku] = stocks.get(variant_id, 0)
        movement = movements.pop(f"{OPENING_KEY}:{row.variant_id}", None)
        if not _matches(row, stocks, ledger, movement):
            errors.append(row.sku)
    errors.extend(str(m.variant_id) for m in movements.values())
    return balances, errors


def clear_recounted_conflicts(session: Session, count_id: uuid.UUID) -> None:
    """A count resolves a quantity discrepancy only, never an ambiguous identity."""
    settings = SettingKvRepository(session)
    raw = settings.get_value_json(OPENING_KEY)
    if not raw:
        return
    candidates = {
        row["variant_id"] for row in effective_opening_rows(json.loads(raw))
        if row.get("issue") == "Altbestand weicht ab" or row.get("status") == "unverified"
    }
    if not candidates:
        return
    lines = session.scalars(select(InventoryCountLine).filter_by(
        session_id=count_id, location_code="MAIN", status="applied"
    ))
    cleared = {str(line.variant_id): str(count_id) for line in lines if str(line.variant_id) in candidates}
    if cleared:
        settings.mutate_value_json(RECOUNT_KEY, lambda old: json.dumps({**json.loads(old or "{}"), **cleared}))


def resolve_opening_review(
    factory: sessionmaker[Session], session: Session, variant_ids: set[uuid.UUID]
) -> None:
    """Resolve first-time classification only. Never extend the frozen cohort."""
    settings = SettingKvRepository(session)
    raw = settings.get_value_json(OPENING_KEY)
    if not raw:
        return
    snapshot = json.loads(raw)
    original = {row["variant_id"]: row for row in effective_opening_rows(snapshot)}
    location = _main_location(session, True)
    pending = {row.variant_id: row for row in _preview(session, location)}
    legacy = _opening_values(settings)
    resolved: list[OpeningRow] = []
    new: list[OpeningRow] = []
    for variant_id in sorted(variant_ids):
        key = str(variant_id)
        candidate = pending.get(key) or _digital_exclusion(session, variant_id)
        if key not in original:
            new.append(_new_variant(candidate))
            continue
        row = _resolve_review(original[key], candidate)
        _verify_source(snapshot, legacy, row)
        resolved.append(row)
    _apply(factory, session, resolved)
    _initialize_zero_alerts(session, [*resolved, *new])
    snapshot.setdefault("resolved", {}).update({row.variant_id: row.__dict__ for row in resolved})
    snapshot.setdefault("new_variants", {}).update({row.variant_id: row.__dict__ for row in new})
    settings.set_value_json(OPENING_KEY, json.dumps(snapshot))


def _new_variant(candidate: OpeningRow) -> OpeningRow:
    if candidate.status == "review" or candidate.legacy_sku:
        raise ValueError(f"{candidate.sku}: Bestand oder Zuordnung prüfen")
    if candidate.status in {"preserved", "excluded"}:
        return candidate
    return replace(candidate, status="new", delta=0)


def _verify_source(snapshot: dict[str, Any], legacy: dict[str, object], row: OpeningRow) -> None:
    source = row.legacy_sku
    if source and snapshot.get("legacy_sources", {}).get(source) != legacy.get(source):
        raise ValueError(f"{row.sku}: Altbestand geändert")


def _digital_exclusion(session: Session, variant_id: uuid.UUID) -> OpeningRow:
    variant = session.get_one(ProductVariant, variant_id)
    if variant.attributes.get("article_kind") != "digital":
        raise ValueError("Lagerausgabe fehlt oder ist nicht aktiv")
    return OpeningRow(str(variant_id), variant.sku, "digital", "excluded")


def _resolve_review(original: dict[str, object], candidate: OpeningRow) -> OpeningRow:
    if (original["status"], original["kind"]) != ("review", ""):
        raise ValueError("Ausgabe gehört nicht zur offenen Startliste")
    if candidate.status == "review":
        raise ValueError(f"{candidate.sku}: {candidate.issue}")
    if candidate.sku != original["sku"]:
        raise ValueError(f"{candidate.sku}: {candidate.issue or 'Ausgabe geändert'}")
    source = original["legacy_sku"] if candidate.kind != "digital" else ""
    if (candidate.legacy_sku, candidate.on_hand) != (source, original["on_hand"]):
        raise ValueError(f"{candidate.sku}: Altbestand geändert")
    return candidate


def _matches(
    row: OpeningRow, stocks: dict[uuid.UUID, int], balances: dict[uuid.UUID, int],
    movement: InventoryMovement | None,
) -> bool:
    variant_id = uuid.UUID(row.variant_id)
    if stocks.get(variant_id, 0) != balances.get(variant_id, 0):
        return False
    if not row.delta:
        return movement is None
    if movement is None:
        return False
    return movement.variant_id == variant_id and movement.delta == row.delta


@dataclass(frozen=True)
class _OpeningStock:
    stock: InventoryStock | None
    balance: int | None
    counted: bool
    source: str
    legacy: object
    ambiguous: bool

    @property
    def on_hand(self) -> int:
        return self.stock.on_hand if self.stock else 0


def _live_variants(session: Session) -> list[tuple[ProductVariant, Product]]:
    return list(session.execute(select(ProductVariant, Product).join(Product).where(
        Product.active.is_(True), Product.status == "live", ProductVariant.active.is_(True)
    ).order_by(ProductVariant.sku)).tuples())


def _preview(session: Session, location: InventoryLocation | None) -> list[OpeningRow]:
    variants = _live_variants(session)
    stocks = _stock_by_variant(session, location, variants)
    rows = []
    for variant, product in variants:
        kind = resolve_article_kind(variant, product)
        if not variant.stock_enabled or "digital" in (product.product_type, kind):
            continue
        rows.append(_opening_row(variant, kind, stocks[variant.id]))
    return rows


def _read_stock(
    session: Session, location: InventoryLocation | None, ids: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, InventoryStock], dict[uuid.UUID, int]]:
    if location is None:
        return {}, {}
    repo = InventoryRepository(session)
    stocks = {s.variant_id: s for s in repo.list_stock_by_variants(ids, location.id)}
    return stocks, repo.list_ledger_balances_by_variants(ids, location.id)


def _stock_by_variant(
    session: Session, location: InventoryLocation | None, variants: list[tuple[ProductVariant, Product]]
) -> dict[uuid.UUID, _OpeningStock]:
    stocks, balances = _read_stock(session, location, [variant.id for variant, _ in variants])
    counted = set(session.scalars(select(InventoryCountLine.variant_id).join(
        InventoryCountSession
    ).where(InventoryCountSession.status == "confirmed", InventoryCountLine.location_code == "MAIN")))
    legacy = _opening_values(SettingKvRepository(session))
    counts = Counter(variant.sku.strip().upper() for variant, _ in variants)
    targets = exact_alias_targets(session, legacy, variants)
    sources = {target: sku for sku, target in targets.items()}
    aliases = {
        alias.product_id for alias in session.scalars(select(ProductSkuAlias))
        if alias.alias_sku.strip().upper() in legacy and alias.alias_sku.strip().upper() not in targets
    }
    result = {}
    for variant, product in variants:
        sku = variant.sku.strip().upper()
        source = sources.get(sku, sku)
        result[variant.id] = _OpeningStock(
            stocks.get(variant.id), balances.get(variant.id), variant.id in counted,
            source, legacy.get(source), counts[sku] > 1 or product.id in aliases,
        )
    return result


def classification_evidence(session: Session) -> dict[uuid.UUID, str]:
    """Expose the same legacy sources used by opening, including unambiguous aliases."""
    location = InventoryRepository(session).get_location_by_code("MAIN")
    stocks = _stock_by_variant(session, location, _live_variants(session))
    return {variant_id: _evidence(stock) for variant_id, stock in stocks.items()}


def _evidence(stock: _OpeningStock) -> str:
    if stock.ambiguous:
        return "SKU oder Alias prüfen"
    if type(stock.legacy) is int:
        return f"Altbestand {stock.legacy} · {stock.source}" if stock.legacy else ""
    if stock.legacy is not None:
        return "Altbestand prüfen"
    return ""


def _opening_row(variant: ProductVariant, kind: str, stock: _OpeningStock) -> OpeningRow:
    status, delta = _classify(kind, stock)
    issue = _issue(variant.sku, stock, status)
    if issue:
        status, delta = "review", 0
    source = stock.source if stock.legacy is not None else ""
    return OpeningRow(str(variant.id), variant.sku, kind, status, delta, stock.on_hand, issue, source)


def _issue(sku: str, stock: _OpeningStock, status: str) -> str:
    if stock.ambiguous or sku.strip().upper() in {"", "XW-010"}:
        return "SKU oder Alias prüfen"
    if stock.balance is not None and stock.balance != stock.on_hand:
        return "Journal und Regal weichen ab"
    if status == "preserved" and stock.legacy not in (None, stock.on_hand):
        return "Altbestand weicht ab"
    if status == "review":
        return "Artikelart, Reservierung oder Altbestand prüfen"
    return ""


def _opening_values(settings: SettingKvRepository) -> dict[str, object]:
    legacy = _legacy_values(settings.get_value_json("inventory.stock_levels"))
    for sku, value in cached_balances(settings).items():
        if value is not None and value != legacy.get(sku, 0):
            legacy[sku] = "review"
    return legacy


def _legacy_values(raw: str | None) -> dict[str, object]:
    values = json.loads(raw or "{}")
    if not isinstance(values, dict):
        raise ValueError("Altbestand ist kein SKU-Verzeichnis")
    result: dict[str, object] = {}
    for key, quantity in values.items():
        sku = key.strip().upper()
        if sku in result or not _valid_quantity(quantity):
            result[sku] = "review"
        else:
            result[sku] = quantity
    return result


def _valid_quantity(quantity: object) -> bool:
    return type(quantity) is int and quantity >= 0


def _classify(kind: str, stock: _OpeningStock) -> tuple[str, int]:
    if kind not in {"pod", "external_print"}:
        return "review", 0
    if stock.stock and stock.stock.reserved:
        return "review", 0
    if any((stock.counted, stock.balance is not None, stock.on_hand)):
        return "preserved", 0
    if type(stock.legacy) is int:
        return "legacy", stock.legacy
    if stock.legacy is not None:
        return "review", 0
    return ("pod", 0) if kind == "pod" else ("unverified", 150)


def _apply(factory: sessionmaker[Session], session: Session, rows: list[OpeningRow]) -> None:
    inventory = InventoryV2Service(factory)
    for row in rows:
        if row.delta:
            inventory.record_movement(
                session=session, variant_id=uuid.UUID(row.variant_id), delta=row.delta,
                reason="import_baseline", source=OPENING_KEY,
                idempotency_key=f"{OPENING_KEY}:{row.variant_id}", note=row.status,
            )
