"""Read-only, reference-aware review of unlinked sevDesk articles.

No delete/deactivation adapter exists here. Absence from checked sources is a
review candidate, not authorization or proof of absence from all business data.
"""
from __future__ import annotations

import datetime
import json
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.customer_aftercare import CustomerAftercareItem
from xw_office.models.product_hub import ChannelMapping, Product, ProductSkuAlias, ProductVariant
from xw_office.models.settings_kv import SettingKV
from xw_office.services.product_hub.sevdesk_history_audit import _parse_date
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.wix.client import WixProductsClient

RESOURCES = ("InvoicePos", "CreditNotePos", "OrderPos")


def _sku(value: object) -> str:
    return str(value or "").strip().casefold()


def _stock(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


class SevdeskArticleReview:
    def __init__(self, factory: sessionmaker[Session], *, parts: PartClient, wix: WixProductsClient,
                 expected_tenant: str = "") -> None:
        self._factory = factory
        self._parts = parts
        self._wix = wix
        self._expected_tenant = expected_tenant

    def _local_references(self) -> tuple[set[str], set[str], set[str]]:
        with session_scope(self._factory) as session:
            mapped = set(session.scalars(select(ChannelMapping.external_id).where(ChannelMapping.channel == "sevdesk")))
            ids = {str(value) for value in session.scalars(select(Product.sevdesk_part_id)) if value}
            skus = {_sku(value) for model, column in ((Product, Product.sku), (ProductVariant, ProductVariant.sku),
                    (ProductSkuAlias, ProductSkuAlias.alias_sku), (CustomerAftercareItem, CustomerAftercareItem.sku))
                    for value in session.scalars(select(column).select_from(model)) if value}
            ids.update(str(value) for value in session.scalars(select(CustomerAftercareItem.sevdesk_part_id)) if value)
            setting = session.get(SettingKV, "inventory.products")
            if setting is not None:
                legacy = json.loads(setting.value_json)
                if not isinstance(legacy, list) or any(not isinstance(row, dict) for row in legacy):
                    raise ValueError("Legacy inventory reference data invalid")
                for row in legacy:
                    if row.get("sevdesk_id"):
                        ids.add(str(row["sevdesk_id"]))
                    if row.get("sku"):
                        skus.add(_sku(row["sku"]))
            return mapped, ids, skus

    def run(self) -> dict[str, Any]:
        parts = self._parts.fetch_parts_complete()
        coverage: dict[str, bool] = {"parts": True}
        mapped, local_ids, local_skus = self._local_references()
        coverage["local_references"] = True
        wix_skus: set[str] = set()
        try:
            catalog = self._wix.list_products(include_hidden=True, strict=True)
            wix_skus = {_sku(sku) for product in catalog for sku in (*product.all_skus, *(v.sku for v in product.variants)) if sku}
            coverage["wix_catalog"] = True
        except Exception:
            coverage["wix_catalog"] = False
        counts: dict[str, Counter[str]] = defaultdict(Counter)
        dates: dict[str, datetime.date] = {}
        for resource in RESOURCES:
            try:
                positions = self._parts.fetch_part_usage_positions(resource)
                for position in positions:
                    part = position.get("part")
                    if part is None:
                        continue
                    part_id = str(part["id"])
                    counts[part_id][resource] += 1
                    occurred = _parse_date(position, ("create",))
                    if occurred and (part_id not in dates or occurred > dates[part_id]):
                        dates[part_id] = occurred
                coverage[resource] = True
            except Exception:
                coverage[resource] = False
        duplicate_skus = Counter(_sku(row.get("partNumber")) for row in parts if _sku(row.get("partNumber")))
        items: list[dict[str, Any]] = []
        for row in parts:
            part_id = str(row["id"])
            if part_id in mapped:
                continue
            sku = _sku(row.get("partNumber"))
            tenant = row.get("sevClient")
            tenant_verified = bool(self._expected_tenant and isinstance(tenant, dict) and str(tenant.get("id")) == self._expected_tenant)
            stock = _stock(row.get("stock"))
            references = {resource: counts[part_id][resource] for resource in RESOURCES}
            reasons: list[str] = []
            if any(references.values()):
                reasons.append("document_reference")
            if stock is not None and stock != 0:
                reasons.append("nonzero_stock")
            if part_id in local_ids or sku in local_skus:
                reasons.append("local_reference")
            if sku in wix_skus:
                reasons.append("wix_sku_match")
            if duplicate_skus[sku] > 1:
                reasons.append("duplicate_sku")
            if not sku:
                reasons.append("missing_sku")
            if not tenant_verified:
                reasons.append("tenant_unverified")
            if stock is None:
                reasons.append("stock_unknown")
            if not all(coverage.values()):
                reasons.append("coverage_incomplete")
            if "document_reference" in reasons or "nonzero_stock" in reasons:
                state = "used"
            elif "local_reference" in reasons or "wix_sku_match" in reasons:
                state = "protected"
            elif reasons:
                state = "unknown"
            else:
                state = "review_candidate"
                reasons.append("no_reference_in_checked_scope")
            items.append({"part_id": part_id, "sku": str(row.get("partNumber") or ""), "name": str(row.get("name") or ""),
                          "status": row.get("status"), "state": state, "reasons": reasons, "references": references,
                          "last_position_date": dates[part_id].isoformat() if part_id in dates else None,
                          "stock": str(stock) if stock is not None else None, "tenant_verified": tenant_verified})
        items.sort(key=lambda item: (item["state"] != "review_candidate", item["sku"].casefold(), item["part_id"]))
        return {"coverage": coverage, "items": items, "mapped_excluded": len(parts) - len(items),
                "counts": dict(Counter(item["state"] for item in items)), "deactivation_allowed": False,
                "limitations": ["stock_movement_history_not_verified", "external_deleted_documents_not_verified"]}
