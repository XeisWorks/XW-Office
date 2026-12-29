"""Read-only variant selection from exact catalog metadata and fresh Wix evidence."""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from xw_office.models.product_hub import Product, ProductVariant
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.provider_links import _guid, _storefront_url
from xw_office.services.wix.identifiers import WIX_CATALOG_MISSING, canonical_wix_id


def _normalize(value: object) -> str:
    return str(value or "").strip().casefold()


def _format(value: object) -> str:
    normalized = _normalize(value)
    if normalized in {"d", "digital", "download", "pdf", "digital download"}:
        return "download"
    if normalized in {"p", "print", "druck", "gedruckt", "physical", "papier"}:
        return "print"
    return normalized


def _transposition(value: object) -> str:
    normalized = _normalize(value).replace("♭", "b").removeprefix("in ")
    return {"bb": "b", "bes": "b", "eb": "es", "ees": "es"}.get(normalized, normalized)


def _voice(value: object) -> int | None:
    match = re.fullmatch(r"\s*(\d{1,2})\s*\.?\s*(?:stimme|voice|part)?\s*", str(value or ""), re.I)
    return int(match.group(1)) if match else None


def _instrument(value: object) -> str:
    normalized = _normalize(value)
    return {"trumpet": "trompete", "clarinet": "klarinette", "flute": "flöte", "trombone": "posaune",
            "french horn": "horn", "euphonium": "euphonium"}.get(normalized, normalized)


def _metadata(variant: ProductVariant, source: Product | None) -> dict[str, Any]:
    # Grouping preserves the original product row by exact variant SKU. Never
    # give a grouped sibling the parent instrument or voice by default.
    attrs = dict(source.attributes or {}) if source else {}
    variant_attrs = variant.attributes or {}
    music = attrs.get("music_attributes")
    fields = dict(music) if isinstance(music, dict) else {}
    variant_music = variant_attrs.get("music_attributes")
    if isinstance(variant_music, dict):
        fields.update(variant_music)
    options = {_normalize(key): value for key, value in (variant.option_values or {}).items()}
    return {
        "instrument": _instrument(fields.get("instrument") or options.get("instrument")),
        "transposition": _transposition(fields.get("transposition") or options.get("stimmung")),
        "voice": _voice(fields.get("voice") or options.get("stimme")),
        "format": _format(variant_attrs.get("format") or attrs.get("format") or options.get("format")),
    }


def _purchase_status(raw: dict[str, Any], external_id: str, sku: str, format_: str) -> str:
    """Wix V3 exact variant visibility/inventory and digital sales-file evidence."""
    if raw.get("visible") is not True:
        return "hidden" if raw.get("visible") is False else "unavailable"
    info = raw.get("variantsInfo")
    rows = info.get("variants") if isinstance(info, dict) else None
    if not isinstance(rows, list):
        return "variant_unverified"
    matches = [row for row in rows if isinstance(row, dict)
               and canonical_wix_id(row.get("id")) == external_id
               and _normalize(row.get("sku")) == _normalize(sku)]
    if len(matches) != 1:
        return "variant_unverified"
    row = matches[0]
    if row.get("visible") is False:
        return "hidden"
    inventory = row.get("inventoryStatus")
    default_variant = len(rows) == 1 and not raw.get("options") and "visible" not in row
    if (row.get("visible") is not True and not default_variant) or not isinstance(inventory, dict) or inventory.get("inStock") is not True:
        return "not_purchasable"
    product_type = raw.get("productType")
    if product_type == "DIGITAL" and format_ != "print":
        digital = row.get("digitalProperties")
        file = digital.get("digitalFile") if isinstance(digital, dict) else None
        if not isinstance(file, dict) or not file.get("id"):
            return "not_purchasable"
    elif product_type != "PHYSICAL" or format_ == "download":
        return "variant_unverified"
    return "confirmed_purchasable"


def _price(raw: dict[str, Any], external_id: str) -> float | None:
    if raw.get("currency") != "EUR":
        return None
    rows = raw.get("variantsInfo", {}).get("variants", [])
    for row in rows:
        if isinstance(row, dict) and canonical_wix_id(row.get("id")) == external_id:
            try:
                value = Decimal(str(row["price"]["actualPrice"]["amount"]))
            except (KeyError, TypeError, InvalidOperation):
                return None
            return float(value) if value.is_finite() and Decimal("0") < value <= Decimal("1000000") else None
    return None


def _single_print_price(raw: dict[str, Any], variants: list[Any]) -> float | None:
    """Only a standalone print edition has an unambiguous product-level price."""
    if len(variants) != 1 or raw.get("options") or raw.get("modifiers"):
        return None
    row = variants[0]
    if not isinstance(row, dict) or row.get("choices"):
        return None
    variant_id = _guid(row.get("id"))
    sku = str(row.get("sku") or "").strip()
    if not variant_id or not sku or _purchase_status(raw, variant_id, sku, "print") != "confirmed_purchasable":
        return None
    price = _price(raw, variant_id)
    return price if price is not None and round(price, 2) == price else None


def wix_product_link(raw: dict[str, Any] | None, product_id: str, *, site_id: str,
                     query: str = "") -> dict[str, Any] | None:
    """A current Wix parent page, including products awaiting Hub reconciliation."""
    site = _guid(site_id)
    if not raw or not site or _guid(raw.get("id")) != product_id or not isinstance(raw.get("visible"), bool):
        return None
    title = raw.get("name")
    if not isinstance(title, str) or not title.strip():
        return None
    info = raw.get("variantsInfo")
    variants = info.get("variants", []) if isinstance(info, dict) else []
    if not isinstance(variants, list):
        variants = []
    skus = list(dict.fromkeys(str(row["sku"]) for row in variants if isinstance(row, dict) and row.get("sku")))
    matching_skus = [sku for sku in skus if _normalize(query) in _normalize(sku)] if query else []
    if query and _normalize(query) not in _normalize(title) and not matching_skus:
        return None
    sku = matching_skus[0] if len(matching_skus) == 1 else skus[0] if len(skus) == 1 else ""
    url = _storefront_url(raw) if raw["visible"] else ""
    if url and urlsplit(url).hostname in {"manage.wix.com", "editor.wix.com", "my.sevdesk.de"}:
        url = ""
    return {"id": f"wix:{product_id}", "title": title, "sku": sku, "url": url,
            "editor_url": f"https://manage.wix.com/dashboard/{site}/wix-stores/products/product/{product_id}",
            "shop_status": "confirmed_visible" if url else "invalid_url" if raw["visible"] else "hidden",
            "catalog_price": _single_print_price(raw, variants) if url else None,
            "price": None, "currency": "EUR", "imageUrl": "", "source": "wix"}


def wix_variant_links(raw: dict[str, Any] | None, product_id: str, *, site_id: str,
                      query: str = "", selected_variant: str = "") -> list[dict[str, Any]]:
    """Expand a shop product into its actual selectable Wix options."""
    parent = wix_product_link(raw, product_id, site_id=site_id)
    if not parent or raw is None:
        return []
    info = raw.get("variantsInfo")
    rows = info.get("variants") if isinstance(info, dict) else None
    if not isinstance(rows, list) or (len(rows) < 2 and not selected_variant):
        return []
    links = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        variant_id, sku = _guid(row.get("id")), str(row.get("sku") or "")
        if not variant_id or not sku or (selected_variant and variant_id != selected_variant):
            continue
        choices = row.get("choices") or []
        labels = [str(names["choiceName"]) for choice in choices if isinstance(choice, dict)
                  and isinstance(names := choice.get("optionChoiceNames"), dict) and names.get("choiceName")]
        label = " · ".join(labels) or sku
        title = str(parent["title"])
        if query and not any(_normalize(query) in _normalize(value) for value in (title, sku, f"{title} [{label}]")):
            continue
        format_ = "download" if raw.get("productType") == "DIGITAL" else "print"
        status = _purchase_status(raw, variant_id, sku, format_)
        confirmed = status == "confirmed_purchasable" and bool(parent["url"])
        links.append({**parent, "id": f"wix:{product_id}:{variant_id}", "sku": sku,
                      "variant_label": label, "format": format_, "link_scope": "product",
                      "shop_status": status if confirmed or status != "confirmed_purchasable" else "invalid_url",
                      "purchase_confirmed": confirmed, "url": parent["url"] if confirmed else "",
                      "price": _price(raw, variant_id) if confirmed else None})
    return links


def search_wix_product_links(query: str, *, site_id: str, candidates: list[dict[str, Any]],
                             read_storefront: Callable[[str], dict[str, Any] | None]) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    seen: set[str] = set()
    unavailable = False
    for candidate in candidates:
        product_id = _guid(candidate.get("id"))
        if not product_id or product_id in seen:
            continue
        seen.add(product_id)
        raw = read_storefront(product_id)
        if raw is None:
            unavailable = True
            continue
        variants = wix_variant_links(raw, product_id, site_id=site_id, query=query)
        if variants:
            links.extend(variants)
        else:
            link = wix_product_link(raw, product_id, site_id=site_id, query=query)
            if link:
                links.append(link)
    if unavailable and not links:
        raise RuntimeError("Wix product details unavailable")
    return links


def search_product_variants(
    repo: ProductHubRepository, products: list[Product], criteria: dict[str, Any], *, query: str, site_id: str,
    read_storefront: Callable[[str], dict[str, Any] | None],
) -> list[dict[str, Any]]:
    normalized = dict(criteria)
    for key, converter in (("instrument", _instrument), ("transposition", _transposition), ("format", _format)):
        if key in normalized:
            normalized[key] = converter(normalized[key])
    results: list[dict[str, Any]] = []
    raw_by_id: dict[str, dict[str, Any] | None] = {}
    for product in products:
        variants = [row for row in repo.list_variants(product.id) if row.active]
        sources = {row.sku: row for row in repo.list_products_by_skus([row.sku for row in variants])}
        mappings = repo.list_channel_mappings_for_entities([row.id for row in variants], entity_type="variant")
        conflicts = repo.open_wix_mapping_conflict_ids([product.id, *(row.id for row in variants)])

        for variant in variants:
            source = sources.get(variant.sku)
            titles = [product.name, (product.attributes or {}).get("title_short"), variant.sku]
            if source:
                titles.extend([source.name, (source.attributes or {}).get("title_short")])
            if _normalize(query) not in {_normalize(title) for title in titles}:
                continue
            metadata = _metadata(variant, source)
            if not all(metadata.get(key) == value for key, value in normalized.items()):
                continue
            mapped = [mapping for mapping in mappings if mapping.channel == "wix"
                      and mapping.internal_entity_id == variant.id and mapping.sync_status != WIX_CATALOG_MISSING]
            status, url, editor, price = "variant_unverified", "", None, None
            not_for_sale = (source.attributes or {}).get("not_for_sale") is True if source else False
            if len(mapped) == 1 and product.id not in conflicts and variant.id not in conflicts and not not_for_sale:
                parent_id = _guid(mapped[0].external_parent_id)
                external_id = _guid(mapped[0].external_id)
                site = _guid(site_id)
                if parent_id and external_id and site:
                    if parent_id not in raw_by_id:
                        try:
                            raw_by_id[parent_id] = read_storefront(parent_id)
                        except Exception:
                            raw_by_id[parent_id] = None
                    raw = raw_by_id[parent_id]
                    if isinstance(raw, dict) and _guid(raw.get("id")) == parent_id:
                        editor = f"https://manage.wix.com/dashboard/{site}/wix-stores/products/product/{parent_id}"
                        status = _purchase_status(raw, external_id, variant.sku, metadata["format"])
                        if status == "confirmed_purchasable":
                            url = _storefront_url(raw)
                            if url and urlsplit(url).hostname in {"manage.wix.com", "editor.wix.com", "my.sevdesk.de"}:
                                url = ""
                            if not url:
                                status = "invalid_url"
                            else:
                                price = _price(raw, external_id)
                    else:
                        status = "unavailable"
            results.append({"id": str(variant.id), "title": source.name if source else product.name,
                            "sku": variant.sku, **metadata, "variant_label": variant.name or variant.sku,
                            "url": url, "editor_url": editor,
                            "shop_status": status, "purchase_confirmed": status == "confirmed_purchasable",
                            "link_scope": "product",
                            "price": price, "currency": "EUR", "imageUrl": "", "source": "wix"})
    return results[:12]
