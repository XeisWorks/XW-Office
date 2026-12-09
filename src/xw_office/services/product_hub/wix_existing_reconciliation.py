"""Conservative local reconciliation of explicitly reviewed single Playalong products.

The approved title convention moves only the word Playalongs; all other ordered
title tokens, numbers and instruments must agree. No external writes or merging.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub_conflicts import WixReconciliationDisposition
from xw_office.repositories.product_hub import ProductHubRepository, normalize_sku
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.wix_import import _inline_variants, variant_sku
from xw_office.services.wix.identifiers import ambiguous_wix_variant_mapping, canonical_wix_id


def playalong_title_matches(left: str, right: str) -> bool:
    def tokens(value: str) -> tuple[str, ...]:
        return tuple(re.findall(r"[^\W_]+", value.casefold()))
    a, b = tokens(left), tokens(right)
    return (a.count("playalongs") == b.count("playalongs") == 1
            and tuple(x for x in a if x != "playalongs") == tuple(x for x in b if x != "playalongs")
            and len(a) > 2)


def link_reviewed_playalong(
    factory: sessionmaker[Session], *, local_product_id: uuid.UUID,
    parent_id: str, variant_id: str, sku: str, raw: dict[str, Any],
    variants: list[dict[str, Any]], index_sku_counts: Counter[str],
) -> None:
    """Atomically add both local mappings after complete index/detail verification."""
    parent_id = canonical_wix_id(parent_id)
    variant_id = canonical_wix_id(variant_id)
    sku = normalize_sku(sku)
    rows = variants or _inline_variants(raw)
    if (not parent_id or not variant_id or not sku or index_sku_counts[sku] != 1
            or canonical_wix_id(raw.get("id")) != parent_id or len(rows) != 1
            or canonical_wix_id(rows[0].get("variantId") or rows[0].get("id")) != variant_id
            or normalize_sku(variant_sku(rows[0])) != sku
            or str(raw.get("productType")).casefold() != "digital"
            or not isinstance(raw.get("visible"), bool)
            or not isinstance(raw.get("name"), str)):
        raise ValueError("Wix single digital identity not confirmed")
    with SettingKvRepository(factory).advisory_lock(f"product-onboarding:{local_product_id}"):
        with session_scope(factory) as session:
            repo = ProductHubRepository(session)
            match = repo.resolve_sku(sku)
            if not match or match.matched_via != "sku" or match.product.id != local_product_id:
                raise ValueError("Exact local SKU no longer matches")
            p, v = match.product, match.variant
            if (not p.active or p.status == "archived" or p.archived_at or p.product_type != "digital"
                    or not playalong_title_matches(p.name, raw["name"])
                    or len(repo.list_variants(p.id)) != 1
                    or normalize_sku(p.sku) != sku
                    or (p.wix_product_id and canonical_wix_id(p.wix_product_id) != parent_id)):
                raise ValueError("Reviewed local identity no longer matches")
            pending = p.attributes.get("wix_edit")
            if (isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}
                    or v.attributes.get("wix_variant_add")):
                raise ValueError("Pending Wix operation")
            decisions = session.scalars(select(WixReconciliationDisposition).where(
                func.lower(WixReconciliationDisposition.external_id) == parent_id.casefold())).all()
            for d in decisions:
                until = d.deferred_until
                if until is not None and until.tzinfo is None:
                    until = until.replace(tzinfo=dt.UTC)
                if d.disposition == "ignored" or (d.disposition == "deferred" and until and until > dt.datetime.now(dt.UTC)):
                    raise ValueError("Deferred/ignored reconciliation")
            parents = repo.list_channel_mappings_by_channel(channel="wix", entity_type="product")
            mapped = repo.list_channel_mappings_by_channel(channel="wix", entity_type="variant")
            if any(m.internal_entity_id == p.id or canonical_wix_id(m.external_id).casefold() == parent_id.casefold() for m in parents):
                raise ValueError("Parent already mapped")
            if any(m.internal_entity_id == v.id or canonical_wix_id(m.external_parent_id).casefold() == parent_id.casefold()
                   or ambiguous_wix_variant_mapping(m.entity_type, m.external_id, m.external_parent_id, variant_id=variant_id)
                   for m in mapped):
                raise ValueError("Variant or parent already mapped")
            repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=p.id,
                external_id=parent_id, sync_status="never")
            repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=v.id,
                external_id=variant_id, external_parent_id=parent_id, sync_status="never")
            repo.record_audit(actor_type="user", actor_id="reviewed-playalong-reconciliation",
                entity_type="product", entity_id=p.id, action="wix_catalog_link_existing",
                changed_fields=["channel_mappings"])
