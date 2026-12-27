"""Normalize Wix Stores V1 and Catalog V3 product details."""

from __future__ import annotations

from dataclasses import field
from typing import Any

from pydantic import BaseModel, ConfigDict


def dict_or_empty(value: object) -> dict[str, Any]:
    """Normalize an optional Wix object field before reading nested values."""
    return value if isinstance(value, dict) else {}


class WixProductDetail(BaseModel):
    """Extended product detail model, richer than the list-level WixProduct."""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    revision: str = ""
    name: str = ""
    sku: str = ""
    price: float | None = None
    compare_at_price: float | None = None
    cost: float | None = None
    weight: float | None = None
    visible: bool = True
    description: str = ""
    brand_name: str = ""
    brand_id: str = ""
    ribbon: str = ""
    inventory_quantity: int = 0
    category_ids: list[str] = field(default_factory=list)
    category_names_by_id: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _optional_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _numeric_field(raw: dict[str, Any], key: str, fallback: str) -> float | None:
    value = raw.get(key)
    return _optional_float(raw.get(fallback) if value is None else value)


def _first_variant(raw: dict[str, Any]) -> dict[str, Any]:
    variants = raw.get("variants") or dict_or_empty(raw.get("variantsInfo")).get("variants")
    if isinstance(variants, list) and variants:
        return dict_or_empty(variants[0])
    return {}


def _variant_prices(variant: dict[str, Any]) -> tuple[float | None, float | None]:
    if not variant:
        return None, None
    data = variant.get("priceData") or {}
    if not isinstance(data, dict):
        return None, None
    price = _optional_float(data.get("price") or 0)
    compare_at = _optional_float(data.get("compareAtPrice") or 0)
    return price, compare_at or None


def _brand(raw: dict[str, Any]) -> tuple[str, str]:
    brand = raw.get("brand")
    data = dict_or_empty(brand)
    name = brand if isinstance(brand, str) else str(data.get("name") or "")
    return name.strip() or str(raw.get("brandName") or "").strip(), str(data.get("id") or "").strip()


def _inventory_quantity(raw: dict[str, Any]) -> int:
    inventory = dict_or_empty(raw.get("stock") or raw.get("inventoryItem"))
    try:
        return int(inventory.get("quantity") or inventory.get("totalQuantity") or 0)
    except (TypeError, ValueError):
        return 0


def category_label(category: dict[str, Any]) -> str:
    for key in ("name", "displayName", "label", "title"):
        if category.get(key):
            return str(category[key]).strip()
    return ""


def category_id(category: dict[str, Any]) -> str:
    return str(category.get("id") or category.get("categoryId") or "").strip()


def _category_rows(raw: dict[str, Any]) -> list[object]:
    rows = raw.get("categories") or raw.get("categoryIds") or raw.get("collectionIds")
    return rows if isinstance(rows, list) else []


def _categories(raw: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    ids: list[str] = []
    names: dict[str, str] = {}
    for row in _category_rows(raw):
        category = dict_or_empty(row)
        cid = row.strip() if isinstance(row, str) else category_id(category)
        if not cid:
            continue
        ids.append(cid)
        if label := category_label(category):
            names[cid] = label

    _include_main_category(raw, ids, names)
    return ids, names


def _include_main_category(raw: dict[str, Any], ids: list[str], names: dict[str, str]) -> None:
    main_id = str(raw.get("mainCategoryId") or raw.get("main_category_id") or "").strip()
    main = dict_or_empty(raw.get("mainCategory"))
    explicit_id = category_id(main) or main_id
    for cid in filter(None, (main_id, explicit_id)):
        if cid not in ids:
            ids.insert(0, cid)
    label = category_label(main)
    if explicit_id and label:
        names[explicit_id] = label


def _ribbon(raw: dict[str, Any]) -> str:
    ribbon = raw.get("ribbon") or raw.get("ribbonText")
    return ribbon.strip() if isinstance(ribbon, str) else ""


def _product_prices(raw: dict[str, Any], variant: dict[str, Any]) -> tuple[float | None, float | None]:
    price, compare_at_price = _variant_prices(variant)
    if price is None:
        price = _optional_float(raw.get("price") or raw.get("priceGross") or 0)
    return price or None, compare_at_price


def _text_field(raw: dict[str, Any], key: str, fallback: str) -> str:
    return str(raw.get(key) or raw.get(fallback) or "")


def parse_detail(raw: dict[str, Any]) -> WixProductDetail:
    """Parse a raw Wix product dict into WixProductDetail."""
    variant = _first_variant(raw)
    price, compare_at_price = _product_prices(raw, variant)
    brand_name, brand_id = _brand(raw)
    category_ids, category_names_by_id = _categories(raw)
    return WixProductDetail(
        id=str(raw.get("id") or ""),
        revision=_text_field(raw, "revision", "_revision"),
        name=str(raw.get("name") or ""),
        sku=str(variant.get("sku") or raw.get("sku") or ""),
        price=price,
        compare_at_price=compare_at_price,
        cost=_numeric_field(raw, "cost", "cost_of_goods"),
        weight=_numeric_field(raw, "weight", "shippingWeight"),
        visible=bool(raw.get("visible", True)),
        description=_text_field(raw, "description", "plainDescription"),
        brand_name=brand_name,
        brand_id=brand_id,
        ribbon=_ribbon(raw),
        inventory_quantity=_inventory_quantity(raw),
        category_ids=category_ids,
        category_names_by_id=category_names_by_id,
    )
