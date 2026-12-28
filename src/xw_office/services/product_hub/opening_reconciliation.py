"""Reconcile both legacy stock sources before any opening movements."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.services.product_hub.inventory_policy import resolve_article_kind
from xw_office.models.product_hub import Product, ProductSkuAlias, ProductVariant
from xw_office.repositories.settings_kv import SettingKvRepository


@dataclass(frozen=True)
class LegacyBalance:
    sku: str
    quantity: int
    status: str
    canonical_sku: str = ""


@dataclass(frozen=True)
class _Catalog:
    statuses: dict[str, str]
    counts: Counter[str]
    aliases: set[str]
    targets: dict[str, str]

    def classify(self, sku: str) -> str:
        if sku in self.targets:
            return self.statuses[self.targets[sku]]
        if sku in self.aliases or self.counts[sku] > 1:
            return "alias"
        return self.statuses.get(sku, "unmapped")


def _target(alias: ProductSkuAlias, variants: dict[object, ProductVariant]) -> str:
    variant = variants.get(alias.variant_id)
    if variant is None or variant.product_id != alias.product_id:
        return ""
    return variant.sku.strip().upper()


def exact_alias_targets(
    session: Session, levels: dict[str, object], variants: list[tuple[ProductVariant, Product]]
) -> dict[str, str]:
    """Only explicit one-to-one variant links with a single stock source qualify."""
    by_id: dict[object, ProductVariant] = {variant.id: variant for variant, _ in variants}
    canonical = Counter(variant.sku.strip().upper() for variant, _ in variants)
    eligible = _eligible_targets(canonical, levels)
    candidates: dict[str, str] = {}
    for alias in session.scalars(select(ProductSkuAlias)):
        sku = alias.alias_sku.strip().upper()
        if sku not in levels or sku in canonical:
            continue
        target = _target(alias, by_id)
        if target in eligible:
            candidates[sku] = target
    return _unique_targets(candidates)


def _eligible_targets(canonical: Counter[str], levels: dict[str, object]) -> set[str]:
    eligible = {sku for sku, count in canonical.items() if count == 1}
    eligible.difference_update(levels, {"XW-010", ""})
    return eligible


def _unique_targets(candidates: dict[str, str]) -> dict[str, str]:
    targets = Counter(candidates.values())
    return {sku: target for sku, target in candidates.items() if targets[target] == 1}


def _status(variant: ProductVariant, product: Product) -> str:
    if not all((product.active, variant.active, product.status == "live")):
        return "inactive"
    if product.product_type != "physical":
        return "non_physical"
    if not variant.stock_enabled:
        return "disabled"
    kind = resolve_article_kind(variant, product)
    if kind in ("digital", "service"):
        return "non_physical"
    return "exact" if kind in ("external_print", "pod") else "unclassified"


def reconcile_legacy(factory: sessionmaker[Session]) -> list[LegacyBalance]:
    """Include excluded and alias-only SKUs, even when absent from the opening cohort."""
    with factory() as session:
        settings = SettingKvRepository(session)
        levels = json.loads(settings.get_value_json("inventory.stock_levels") or "{}")
        cached = cached_balances(settings)
        variants = list(session.execute(select(ProductVariant, Product).join(Product)).tuples())
        counts = Counter(v.sku.strip().upper() for v, _ in variants)
        statuses = {v.sku.strip().upper(): _status(v, p) for v, p in variants}
        aliases = {sku.strip().upper() for sku in session.scalars(select(ProductSkuAlias.alias_sku))}
        targets = exact_alias_targets(session, {k.strip().upper(): v for k, v in levels.items()}, variants)
        return _compare(levels, cached, _Catalog(statuses, counts, aliases, targets))


def cached_balances(settings: SettingKvRepository) -> dict[str, object]:
    products = json.loads(settings.get_value_json("inventory.products") or "[]")
    return {str(item["sku"]).strip().upper(): item.get("on_hand") for item in products}


def _compare(
    levels: dict[str, object], cached: dict[str, object], catalog: _Catalog,
) -> list[LegacyBalance]:
    normalized = {key.strip().upper(): value for key, value in levels.items()}
    result = []
    for sku in sorted(normalized.keys() | cached.keys()):
        value = normalized.get(sku, cached.get(sku))
        conflict = sku not in normalized or cached.get(sku, value) != value
        item = _balance(sku, value, conflict, catalog)
        if any((item.quantity, item.status == "invalid", cached.get(sku))):
            result.append(item)
    return result


def _balance(sku: str, value: object, conflict: bool, catalog: _Catalog) -> LegacyBalance:
    if type(value) is not int or value < 0:
        return LegacyBalance(sku, 0, "invalid")
    status = "source_conflict" if conflict else catalog.classify(sku)
    return LegacyBalance(sku, value, status, catalog.targets.get(sku, ""))
