"""Read a single variant's policy without creating stock or inferring an opening."""
from __future__ import annotations

import json
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from xw_office.models.product_hub import PrintRule, Product, ProductVariant
from xw_office.models.product_hub_inventory import InventoryStock
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.inventory_policy import (
    resolve_article_kind,
    OPENING_KEY, RECOUNT_KEY, effective_opening_rows, opening_blocks, print_profile,
)
from xw_office.services.product_hub.print_rules import RECOMMENDATIONS
from xw_office.services.product_hub.replenishment import deliveries


def _status(session: Session, variant_id: uuid.UUID, stock: InventoryStock | None) -> str:
    settings = SettingKvRepository(session)
    if variant_id in opening_blocks(settings):
        return "review"
    if stock is None:
        return "uninitialized"
    status = _opening_status(settings, str(variant_id))
    if status:
        return status
    balances = InventoryRepository(session).list_ledger_balances_by_variants([variant_id], stock.location_id)
    return "journal" if variant_id in balances else "uninitialized"


def _opening_status(settings: SettingKvRepository, key: str) -> str:
    snapshot = json.loads(settings.get_value_json(OPENING_KEY) or "{}")
    counted = json.loads(settings.get_value_json(RECOUNT_KEY) or "{}")
    if key in counted:
        return "counted"
    if key in snapshot.get("new_variants", {}):
        return str(snapshot["new_variants"][key]["status"])
    for row in effective_opening_rows(snapshot):
        if row["variant_id"] == key:
            return str(row["status"])
    return ""


def _policy(session: Session, variant: ProductVariant, kind: str, stock: InventoryStock | None) -> dict[str, object]:
    settings = SettingKvRepository(session)
    snapshot = json.loads(settings.get_value_json(RECOMMENDATIONS) or "{}")
    key = str(variant.id)
    delivery = deliveries(settings).get(key)
    rule = session.scalar(select(PrintRule).filter_by(variant_id=variant.id))
    minimum, mode = print_profile(variant, stock, rule)
    pod = kind == "pod"
    return {
        "minimum": minimum if pod else None, "print_mode": mode if pod else None,
        "locked": pod and (bool(variant.attributes.get("minimum_locked")) or mode != "minimum"),
        "recommendation": snapshot.get("variants", {}).get(key, {}), "stale": bool(snapshot.get("stale")),
        "alarm_mode": stock.reorder_mode if stock else "unset", "reorder_point": stock.reorder_point if stock else None,
        "target_stock": stock.target_stock if stock else 0, "incoming": delivery.quantity if delivery else 0,
    }


def _balance(stock: InventoryStock | None, status: str) -> dict[str, int | None]:
    if stock is None or status in {"uninitialized", "review"}:
        return {"on_hand": None, "reserved": None, "available": None}
    return {"on_hand": stock.on_hand, "reserved": stock.reserved, "available": stock.available}


def variant_state(session: Session, variant_id: uuid.UUID) -> dict[str, object] | None:
    variant = session.get(ProductVariant, variant_id)
    if variant is None:
        return None
    product = session.get_one(Product, variant.product_id)
    kind = resolve_article_kind(variant, product)
    if not all((variant.active, variant.stock_enabled, product.active, product.status == "live",
                product.product_type == "physical", kind not in ("digital", "service"))):
        return None
    repository = InventoryRepository(session)
    location = repository.get_location_by_code("MAIN")
    stock = repository.get_stock(variant_id, location.id) if location else None
    status = _status(session, variant_id, stock)
    if kind not in {"pod", "external_print"} or variant.sku.strip().upper() in {"", "XW-010"}:
        status = "review"
    balance = _balance(stock, status)
    return {
        "variant_id": variant_id, "sku": variant.sku, "article_kind": kind,
        "producible": kind == "pod" and balance["on_hand"] is not None, "status": status,
        **balance,
        **_policy(session, variant, kind, stock),
    }
