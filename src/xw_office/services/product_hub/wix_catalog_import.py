"""Explicit, read-only-provider import of an entire Wix parent product.

Legacy Hub products, SKU aliases and print relationships are never overwritten.
New products are created atomically from verified Wix detail and media data.
"""
from __future__ import annotations

import hashlib
import json
import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy import func, select

from xw_office.core.database import session_scope
from xw_office.models.product_hub import ChannelMapping, Product, ProductVariant
from xw_office.models.product_hub_conflicts import WixReconciliationDisposition
from xw_office.repositories.product_hub import ProductHubRepository, normalize_sku
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.services.product_hub.wix_import import (
    _inline_variants,
    gallery_assets,
    variant_choices,
    variant_sku,
)
from xw_office.services.wix.identifiers import canonical_wix_id, ambiguous_wix_variant_mapping
from xw_office.services.wix.metadata_edit import cached_metadata, digital_variant_evidence


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() and result >= 0 else None


def _price(row: dict[str, Any], raw: dict[str, Any]) -> tuple[Decimal | None, str]:
    nested = row.get("variant")
    values = nested if isinstance(nested, dict) else row
    currency = str(raw.get("currency") or "")
    price = values.get("price")
    if isinstance(price, dict):
        actual = price.get("actualPrice")
        if isinstance(actual, dict):
            return _decimal(actual.get("amount")), str(actual.get("currency") or currency)
    price_data = values.get("priceData")
    if isinstance(price_data, dict):
        return _decimal(price_data.get("price")), str(price_data.get("currency") or currency)
    # V1 single implicit variant, no managed options.
    if row is raw:
        return _decimal(raw.get("price")), currency
    return None, currency


def _storage_sku(parent_id: str, variant_id: str) -> str:
    # A storage identity, never a sellable SKU. Stable and scoped by Wix parent.
    return "WIX-UNASSIGNED-" + hashlib.sha256(
        f"{parent_id}:{variant_id}".encode("utf-8")
    ).hexdigest()[:32].upper()


def import_wix_parent(
    factory: sessionmaker[Session],
    *,
    external_id: str,
    raw: dict[str, Any],
    variants: list[dict[str, Any]],
) -> Product:
    parent_id = canonical_wix_id(external_id)
    if not parent_id or canonical_wix_id(raw.get("id")) != parent_id:
        raise ValueError("Wix product identity does not match.")
    name = raw.get("name")
    product_type = str(raw.get("productType") or "").casefold()
    if not isinstance(name, str) or not name.strip() or product_type not in {"physical", "digital"}:
        raise ValueError("Wix name or product type is not confirmed.")
    if not isinstance(raw.get("visible"), bool):
        raise ValueError("Wix visibility is not confirmed.")
    rows = variants or _inline_variants(raw) or [raw]
    if len(rows) > 1 and any(not variant_choices(row) for row in rows):
        raise ValueError("Wix variant option data incomplete.")
    media, _complete = gallery_assets(raw)
    # Explicitly do not fabricate tax, stock or accounting data.
    description = raw.get("description")
    if not isinstance(description, str):
        description = raw.get("plainDescription")
    if not isinstance(description, str):
        description = ""
    brand = raw.get("brand")
    brand_name = str(brand.get("name") or "") if isinstance(brand, dict) else str(brand or "")

    with session_scope(factory) as session:
        repo = ProductHubRepository(session)
        mappings = repo.list_channel_mappings_by_channel(channel="wix", entity_type="product")
        matching = [m for m in mappings if canonical_wix_id(m.external_id).casefold() == parent_id.casefold()]
        if len(matching) > 1:
            raise ValueError("Existing Wix parent mapping is ambiguous.")
        existing = repo.get_product(matching[0].internal_entity_id) if matching else None
        if matching and existing is None:
            raise ValueError("Existing Wix mapping has no Hub parent.")
        decisions = session.scalars(select(WixReconciliationDisposition).where(
            func.lower(WixReconciliationDisposition.external_id) == parent_id.casefold()
        )).all()
        now = datetime.datetime.now(datetime.UTC)
        for decision in decisions:
            until = decision.deferred_until
            if until is not None and until.tzinfo is None:
                until = until.replace(tzinfo=datetime.UTC)
            if decision.disposition == "ignored" or (
                decision.disposition == "deferred" and until is not None and until > now
            ):
                raise ValueError("Wix parent or variant was deferred or ignored; reopen before import.")
        variant_mappings = repo.list_channel_mappings_by_channel(channel="wix", entity_type="variant")
        if existing is not None:
            return _extend_parent(repo, existing, parent_id, raw, rows, variant_mappings, mappings)
        if any(canonical_wix_id(m.external_parent_id).casefold() == parent_id.casefold() for m in variant_mappings):
            raise ValueError("Wix parent already has legacy variant mappings; review before import.")
        identities: list[tuple[str, str, str, dict[str, Any]]] = []
        seen_skus: set[str] = set()
        seen_ids: set[str] = set()
        for row in rows:
            variant_id = canonical_wix_id(row.get("variantId") or row.get("id")) if row is not raw else ""
            if len(rows) > 1 and (not variant_id or variant_id.casefold() in seen_ids):
                raise ValueError("Wix variant identity is missing or duplicated.")
            if variant_id:
                seen_ids.add(variant_id.casefold())
            source_sku = normalize_sku(variant_sku(row))
            sku = source_sku or _storage_sku(parent_id, variant_id)
            if len(sku) > 64 or sku in seen_skus or repo.resolve_sku(sku) is not None:
                raise ValueError(f"SKU {sku} requires explicit reconciliation.")
            seen_skus.add(sku)
            if variant_id and any(ambiguous_wix_variant_mapping(
                m.entity_type, m.external_id, m.external_parent_id, variant_id=variant_id
            ) for m in variant_mappings):
                raise ValueError("Wix variant has an unresolved legacy parent; review required.")
            identities.append((sku, source_sku, variant_id, row))

        default_sku = identities[0][0]
        product, default_variant = repo.create_product(
            sku=default_sku, name=name, product_type=product_type,
            status="live" if raw["visible"] else "review",
            description=description, brand_name=brand_name,
            stock_enabled=False,
        )
        product.active = raw["visible"]
        product.is_digital = product_type == "digital"
        version = "v3" if "revision" in raw or "variantsInfo" in raw else "v1"
        metadata = cached_metadata(raw, version)
        product.attributes = {
            "wix_imported": True,
            **({"wix_metadata": metadata} if metadata is not None else {}),
            "wix_sku_missing": not bool(identities[0][1]),
            "wix_catalog_review": any(not item[1] for item in identities),
        }
        repo.create_channel_mapping(
            channel="wix", entity_type="product", internal_entity_id=product.id,
            external_id=parent_id, sync_status="synced",
        )
        price_list = repo.get_price_list_by_code("RETAIL_EUR")

        for index, (sku, source_sku, variant_id, row) in enumerate(identities):
            choices = variant_choices(row)
            label = " / ".join(choices.values()) or name
            variant: ProductVariant
            if index == 0:
                variant = default_variant
                variant.option_values = dict(choices)
                variant.name = label
            else:
                variant = repo.create_variant(
                    product_id=product.id, sku=sku, name=label,
                    option_values=dict(choices), stock_enabled=False,
                )
            variant.active = bool(source_sku and row.get("visible", raw["visible"]))
            variant.attributes = {
                "wix_sku": source_sku, "wix_variant_id": variant_id,
                "wix_sku_missing": not bool(source_sku),
                "wix_projection_review": True,
                **(digital_variant_evidence(row) if product_type == "digital" else {}),
            }
            if variant_id:
                repo.create_channel_mapping(
                    channel="wix", entity_type="variant", internal_entity_id=variant.id,
                    external_id=variant_id, external_parent_id=parent_id, sync_status="synced",
                )
            price, currency = _price(row, raw)
            if price_list and price is not None and currency.upper() == "EUR":
                repo.set_price(
                    variant.id, price_list_id=price_list.id, currency="EUR",
                    gross_amount=price, source="wix_catalog_import",
                )

        repo.sync_wix_image_assets(product.id, images=media, mark_stale=False)
        payload: dict[str, object] = {"product": raw, "variants": rows, "inventory": []}
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        ).hexdigest()
        SyncRepository(session).archive_external_payload_if_changed(
            channel="wix", entity_type="product", external_id=parent_id,
            payload=payload, payload_hash=digest,
        )
        repo.record_audit(
            actor_type="user", actor_id="wix-catalog-import", entity_type="product",
            entity_id=product.id, action="wix_catalog_import", changed_fields=["product", "variants", "media"],
        )
        return product


def _extend_parent(
    repo: ProductHubRepository,
    product: Product,
    parent_id: str,
    raw: dict[str, Any],
    rows: list[dict[str, Any]],
    mappings: list[ChannelMapping],
    parent_mappings: list[ChannelMapping],
) -> Product:
    """Add only new exact identities; never rewrite historical variants or baseline."""
    if product.status == "archived" or product.archived_at or product.product_type != str(raw["productType"]).casefold():
        raise ValueError("Existing Hub parent is archived or has a different type.")
    key = parent_id.casefold()
    if sum(m.internal_entity_id == product.id for m in parent_mappings) != 1:
        raise ValueError("Hub parent has ambiguous Wix mapping.")
    local = {v.id: v for v in repo.list_variants(product.id)}
    same = [m for m in mappings if canonical_wix_id(m.external_parent_id).casefold() == key]
    by_id = {canonical_wix_id(m.external_id).casefold(): m for m in same}
    if len(by_id) != len(same) or any(m.internal_entity_id not in local for m in same):
        raise ValueError("Existing variant mapping is ambiguous.")
    if any(m.internal_entity_id in local and m not in same for m in mappings):
        raise ValueError("Existing variant belongs to another or unresolved Wix parent.")
    mapped_local = {m.internal_entity_id for m in same}
    if len(mapped_local) != len(same):
        raise ValueError("Existing variant mapping is ambiguous.")
    # V1 implicit variant: an already imported parent remains idempotent.
    if rows == [raw] and not same and len(local) == 1:
        if normalize_sku(variant_sku(raw)) == normalize_sku(next(iter(local.values())).sku):
            return product
    pending = product.attributes.get("wix_edit")
    if isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
        raise ValueError("Resolve pending Wix edit before variant import.")
    if any(v.attributes.get("wix_variant_add") for v in local.values()):
        raise ValueError("Resolve pending variant creation before import.")
    unused = set(local) - mapped_local
    planned: list[tuple[str, str, str, dict[str, Any], ProductVariant | None]] = []
    seen_ids: set[str] = set()
    seen_skus: set[str] = set()
    legacy = None
    if unused:
        if len(local) != 1 or same:
            raise ValueError("Unmapped existing Hub variants require explicit reconciliation.")
        legacy = local[next(iter(unused))]
    matched_legacy = False
    for row in rows:
        vid = canonical_wix_id(row.get("variantId") or row.get("id")) if row is not raw else ""
        source = normalize_sku(variant_sku(row))
        sku = source or _storage_sku(parent_id, vid)
        if not vid or vid.casefold() in seen_ids or sku in seen_skus or len(sku) > 64:
            raise ValueError("Wix variant identities or SKUs require explicit reconciliation.")
        seen_ids.add(vid.casefold())
        seen_skus.add(sku)
        if any(ambiguous_wix_variant_mapping(m.entity_type, m.external_id, m.external_parent_id, variant_id=vid) for m in mappings):
            raise ValueError("Wix variant has an unresolved legacy parent; review required.")
        mapped = by_id.get(vid.casefold())
        if mapped:
            v = local[mapped.internal_entity_id]
            if sku != normalize_sku(v.sku):
                raise ValueError("Existing Wix variant SKU changed; review before import.")
            continue
        if legacy is not None and source and source == normalize_sku(legacy.sku):
            matched_legacy = True
            planned.append((sku, source, vid, row, legacy))
            continue
        if repo.resolve_sku(sku) is not None:
            raise ValueError(f"SKU {sku} requires explicit reconciliation.")
        planned.append((sku, source, vid, row, None))
    if legacy is not None and not matched_legacy:
        raise ValueError("Existing default variant requires explicit reconciliation.")
    price_list = repo.get_price_list_by_code("RETAIL_EUR")
    for sku, source, vid, row, variant in planned:
        if variant is None:
            choices = variant_choices(row)
            variant = repo.create_variant(product_id=product.id, sku=sku,
                name=" / ".join(choices.values()) or raw["name"], option_values=dict(choices), stock_enabled=False)
            variant.active = bool(source and row.get("visible", raw["visible"]))
            variant.attributes = {"wix_sku": source, "wix_variant_id": vid,
                "wix_sku_missing": not bool(source), "wix_projection_review": True,
                **(digital_variant_evidence(row) if product.product_type == "digital" else {})}
            price, currency = _price(row, raw)
            if price_list and price is not None and currency.upper() == "EUR":
                repo.set_price(variant.id, price_list_id=price_list.id, currency="EUR",
                    gross_amount=price, source="wix_catalog_import")
        repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
            external_id=vid, external_parent_id=parent_id, sync_status="synced")
    if planned:
        repo.record_audit(actor_type="user", actor_id="wix-catalog-import", entity_type="product",
            entity_id=product.id, action="wix_catalog_extend", changed_fields=["variants"])
    return product
