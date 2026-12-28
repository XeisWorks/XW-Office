"""Versioned manual print rules and guarded adoption of a worker snapshot."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.models.product_hub import Product, ProductVariant, PrintRule
from xw_office.services.product_hub.inventory_policy import print_profile
from xw_office.models.product_hub_inventory import InventoryLocation, InventoryStock
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory_policy import (
    resolve_article_kind,
    OPENING_KEY, RECOUNT_KEY, START_LOCK, effective_opening_rows, opening_blocks,
)
from xw_office.services.product_hub.inventory_opening import classification_evidence, resolve_opening_review

RECOMMENDATIONS = "product_hub.print_recommendations.v1"


@dataclass(frozen=True)
class Rule:
    variant_id: uuid.UUID
    sku: str
    name: str
    minimum: int
    locked: bool
    balance: int
    suggestion: dict[str, Any]
    stale: bool
    version: int
    kind: str = "pod"
    reserved: int = 0
    alarm: int = 0
    automatic: int = 0
    mode: str = "auto"
    target: int = 0
    shelf: str = ""
    review: bool = False
    unverified: bool = False
    print_mode: str = "minimum"
    rule_version: int = 0
    print_configured: bool = False
    legacy_evidence: str = ""

    @property
    def available(self) -> int:
        return self.balance - self.reserved


def list_rules(factory: sessionmaker[Session]) -> list[Rule]:
    with factory() as session:
        return _list_rules(session)


def _list_rules(session: Session) -> list[Rule]:
    settings = SettingKvRepository(session)
    snapshot = json.loads(settings.get_value_json(RECOMMENDATIONS) or "{}")
    blocked = opening_blocks(settings)
    unverified = _unverified(settings)
    stocks = _stocks(session)
    variants = list(session.execute(select(ProductVariant, Product).join(Product).where(
        Product.active.is_(True), Product.status == "live", ProductVariant.active.is_(True),
        ProductVariant.stock_enabled.is_(True), Product.product_type == "physical",
    ).order_by(ProductVariant.sku)).tuples())
    evidence = _classification_hints(session, variants)
    rows = []
    rules = {rule.variant_id: rule for rule in session.scalars(select(PrintRule))}
    for variant, product in variants:
        row = _rule(variant, product, stocks.get(variant.id), rules.get(variant.id))
        if row.kind in ("digital", "service"):
            continue
        rows.append(replace(
            row, suggestion=snapshot.get("variants", {}).get(str(variant.id), {}),
            stale=bool(snapshot.get("stale")), review=row.review or variant.id in blocked,
            unverified=str(variant.id) in unverified,
            legacy_evidence=evidence.get(variant.id, ""),
        ))
    return rows


def _classification_hints(
    session: Session, variants: list[tuple[ProductVariant, Product]]
) -> dict[uuid.UUID, str]:
    if all(resolve_article_kind(v, p) for v, p in variants):
        return {}
    return classification_evidence(session)


def _unverified(settings: SettingKvRepository) -> set[str]:
    opening = json.loads(settings.get_value_json(OPENING_KEY) or "{}")
    counted = json.loads(settings.get_value_json(RECOUNT_KEY) or "{}")
    pending = {str(row["variant_id"]) for row in effective_opening_rows(opening) if row["status"] == "unverified"}
    return pending.difference(counted)


def _stocks(session: Session) -> dict[uuid.UUID, InventoryStock]:
    location = session.scalar(select(InventoryLocation).filter_by(code="MAIN"))
    if location is None:
        return {}
    return {s.variant_id: s for s in session.scalars(
        select(InventoryStock).filter_by(location_id=location.id)
    )}


def _rule(variant: ProductVariant, product: Product, stock: InventoryStock | None, rule: PrintRule | None) -> Rule:
    kind = resolve_article_kind(variant, product)
    minimum, print_mode = print_profile(variant, stock, rule)
    row = Rule(
        variant.id, variant.sku, variant.name or product.name,
        minimum, bool(variant.attributes.get("minimum_locked")) or print_mode != "minimum",
        0, {}, False, variant.row_version, kind=str(kind or ""),
        shelf=str(variant.attributes.get("shelf") or ""),
        review=kind not in ("pod", "external_print") or variant.sku.strip().upper() in {"XW-010", ""},
        print_mode=print_mode, rule_version=rule.row_version if rule else 0,
        print_configured=_print_configured(rule),
    )
    if stock is None:
        return row
    return replace(
        row, balance=stock.on_hand, reserved=stock.reserved, alarm=stock.reorder_point,
        mode=stock.reorder_mode, automatic=stock.automatic_reorder_point, target=stock.target_stock,
    )


def _print_configured(rule: PrintRule | None) -> bool:
    return rule is not None and bool(rule.print_profile_id or rule.print_plan)


def classify_variants(factory: sessionmaker[Session], rows: list[Rule], kind: str) -> None:
    """Explicitly classify unassigned variants before freezing the opening cohort."""
    if kind not in {"pod", "external_print", "digital"} or not rows:
        raise ValueError("Artikelart und Ausgaben auswählen")
    with factory.begin() as session:
        settings = SettingKvRepository(session)
        with settings.advisory_lock(START_LOCK), settings.advisory_lock(OPENING_KEY):
            if kind == "digital":
                _check_exclusions(session, rows)
            for row in sorted(rows, key=lambda rule: rule.variant_id):
                _classify(session, row, kind)
            session.flush()
            resolve_opening_review(factory, session, {row.variant_id for row in rows})


def _check_exclusions(session: Session, rows: list[Rule]) -> None:
    current = {rule.variant_id: rule for rule in _list_rules(session)}
    for row in rows:
        actual = current.get(row.variant_id)
        if actual is None or any((actual.balance, actual.reserved, actual.legacy_evidence)):
            raise ValueError(f"{row.sku}: Bestand oder Zuordnung prüfen")


def _classify(session: Session, row: Rule, kind: str) -> None:
    variant = _lock_variant(session, row)
    product = session.get_one(Product, variant.product_id)
    if variant.attributes.get("article_kind") or product.attributes.get("article_kind"):
        raise ValueError(f"{row.sku}: Artikelart bereits vergeben")
    if not all((variant.active, variant.stock_enabled, product.active, product.status == "live",
                product.product_type == "physical", variant.sku.strip().upper() not in {"", "XW-010"})):
        raise ValueError(f"{row.sku}: Zuordnung prüfen")
    variant.attributes = {**variant.attributes, "article_kind": kind}
    variant.row_version += 1


def _lock_variant(session: Session, row: Rule) -> ProductVariant:
    variant = session.get_one(ProductVariant, row.variant_id, with_for_update=True, populate_existing=True)
    if (variant.row_version, variant.sku) != (row.version, row.sku):
        raise ValueError(f"{row.sku}: Ausgabe geändert, bitte neu laden")
    return variant


def _quantity(row: Rule, manual: int | None, mode: str) -> int:
    if row.kind != "pod" or row.review:
        raise ValueError(f"{row.sku}: Druckregel nicht verfügbar")
    if manual is not None:
        return 1 if mode == "exact" else manual
    return _suggested_quantity(row)


def _suggested_quantity(row: Rule) -> int:
    if any((row.locked, row.stale)):
        raise ValueError(f"{row.sku}: Vorschlag gesperrt")
    if row.suggestion.get("status") not in {"ready", "low_data"}:
        raise ValueError(f"{row.sku}: Vorschlag fehlt")
    minimum = row.suggestion["minimum"]
    if type(minimum) is not int or minimum < 1:
        raise ValueError(f"{row.sku}: Mindestmenge prüfen")
    return minimum


def _validate_request(rows: list[Rule], manual: int | None, mode: str) -> None:
    if mode not in {"minimum", "multiple", "exact"}:
        raise ValueError("Druckmodus prüfen")
    if manual is None:
        if mode != "minimum":
            raise ValueError("Druckmodus prüfen")
        return
    if not all((manual >= 1, len(rows) == 1)):
        raise ValueError("Eine Ausgabe und eine positive Mindestmenge auswählen")


def save_rules(
    factory: sessionmaker[Session], rows: list[Rule], *, manual: int | None = None, mode: str = "minimum"
) -> None:
    _validate_request(rows, manual, mode)
    if not rows:
        return
    with factory.begin() as session:
        settings = SettingKvRepository(session)
        with settings.advisory_lock(RECOMMENDATIONS):
            current = {rule.variant_id: rule for rule in _list_rules(session)}
            repository = InventoryRepository(session)
            location = repository.get_or_create_location(code="MAIN", name="Hauptlager")
            for row in sorted(rows, key=lambda rule: rule.variant_id):
                if current.get(row.variant_id) != row:
                    raise ValueError(f"{row.sku}: Daten geändert, bitte neu laden")
                variant = _lock_variant(session, row)
                minimum = _quantity(row, manual, mode)
                variant.attributes = {**variant.attributes, "minimum_locked": manual is not None, "print_mode": mode}
                variant.row_version += 1
                _save_profile(session, row, minimum)
                repository.set_stock_thresholds(variant.id, location.id, default_reprint_qty=minimum)


def _save_profile(session: Session, row: Rule, minimum: int) -> None:
    rule = session.scalar(select(PrintRule).filter_by(variant_id=row.variant_id).with_for_update())
    if rule is None:
        if row.rule_version:
            raise ValueError("Druckregel geändert")
        session.add(PrintRule(variant_id=row.variant_id, reprint_batch_qty=minimum))
        return
    if rule.row_version != row.rule_version:
        raise ValueError("Druckregel geändert")
    rule.reprint_batch_qty = minimum
    rule.row_version += 1
