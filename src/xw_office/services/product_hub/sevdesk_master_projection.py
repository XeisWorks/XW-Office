"""One-way, identity-bound sevDesk master data projection from the Wix catalog.

Unmapped parts are review candidates, never deletion candidates. No inventory,
invoice, tax, cost or internal comment mutation is performed here.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.wix_import import _inline_variants, variant_choices, variant_sku
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.product_details_client import CatalogVersion, WixProductDetailsClient


@dataclass(frozen=True)
class ArticlePreview:
    variant_id: uuid.UUID
    part_id: str
    sku: str
    source_token: str
    actual: dict[str, str]
    desired: dict[str, str]
    changes: dict[str, str]


class SevdeskMasterProjection:
    def __init__(self, factory: sessionmaker[Session], *, wix: WixProductDetailsClient, parts: PartClient) -> None:
        self._repo = ProductHubRepository(factory)
        self._wix = wix
        self._parts = parts

    def preview(self, variant_id: uuid.UUID) -> ArticlePreview:
        variant = self._repo.get_variant(variant_id)
        if variant is None:
            raise KeyError("Unknown Hub variant")
        mappings = self._repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant_id)
        part_ids = [m.external_id for m in mappings if m.channel == "sevdesk"]
        parents = self._repo.list_channel_mappings(entity_type="product", internal_entity_id=variant.product_id)
        wix_variants = [m for m in mappings if m.channel == "wix"]
        parent_ids = {canonical_wix_id(m.external_id) for m in parents if m.channel == "wix"}
        if len(part_ids) != 1 or len(wix_variants) > 1:
            raise ValueError("Explicit unique variant and article mappings required")
        if wix_variants:
            parent_id = canonical_wix_id(wix_variants[0].external_parent_id)
        elif len(parent_ids) == 1 and len(self._repo.list_variants(variant.product_id)) == 1:
            parent_id = next(iter(parent_ids))
        else:
            raise ValueError("No unique Wix source")
        if not parent_id:
            raise ValueError("No valid Wix source")
        version = self._wix.detect_catalog_version()
        raw = self._wix.get_product_raw(parent_id)
        if version not in {CatalogVersion.V1, CatalogVersion.V3} or not raw or canonical_wix_id(raw.get("id")) != parent_id:
            raise RuntimeError("Wix source unavailable")
        rows = self._wix.query_variants(parent_id, strict=True) if version == CatalogVersion.V3 else _inline_variants(raw)
        if version == CatalogVersion.V3 and not rows:
            raise RuntimeError("Wix variant coverage unavailable")
        if wix_variants:
            external = canonical_wix_id(wix_variants[0].external_id)
            matches = [row for row in rows if canonical_wix_id(row.get("variantId") or row.get("id")) == external]
            if not external or len(matches) != 1:
                raise ValueError("Wix variant identity ambiguous")
            row = matches[0]
        elif len(rows) <= 1:
            row = rows[0] if rows else raw
        else:
            raise ValueError("Missing explicit Wix variant mapping")
        sku = variant_sku(row)
        if not sku or sku.casefold() != variant.sku.casefold():
            raise ValueError("Wix SKU does not match confirmed Hub variant")
        title = raw.get("name")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Wix title unavailable")
        choices = variant_choices(row)
        if len(rows) > 1 and not choices:
            raise ValueError("Wix variant title incomplete")
        name = title + (" - " + " / ".join(choices.values()) if choices else "")
        part_id = part_ids[0]
        unique = self._parts.find_unique_part_by_sku(sku)
        if unique is None or unique.id != part_id:
            raise ValueError("sevDesk SKU and explicit mapping disagree")
        part = self._parts.get_part_raw_strict(part_id)
        if str(part.get("partNumber") or "").casefold() != sku.casefold():
            raise ValueError("sevDesk article changed during lookup")
        if not isinstance(part.get("name"), str):
            raise ValueError("sevDesk title unavailable")
        actual = {"name": part["name"]}
        desired = {"name": name}
        token = hashlib.sha256(json.dumps({
            "parent": parent_id, "version": version.value, "revision": raw.get("revision"),
            "variant": row, "title": title, "part": part, "sku": sku,
        }, sort_keys=True, default=str).encode()).hexdigest()
        return ArticlePreview(variant_id, part_id, sku, token, actual, desired,
                              {key: value for key, value in desired.items() if actual[key] != value})

    def review_unmapped_articles(self) -> list[dict[str, Any]]:
        """Complete read-only comparison; unlinked does NOT imply unused."""
        mapped = {m.external_id for entity in ("product", "variant") for m in
                  self._repo.list_channel_mappings_by_channel(channel="sevdesk", entity_type=entity)}
        return [{"part_id": str(row["id"]), "sku": str(row.get("partNumber") or ""),
                 "name": str(row.get("name") or ""), "status": row.get("status"),
                 "reason": "unmapped_usage_unknown"}
                for row in self._parts.fetch_parts_complete() if str(row["id"]) not in mapped]
