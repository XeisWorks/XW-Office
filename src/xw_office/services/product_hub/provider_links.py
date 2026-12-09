"""Navigation only: verified Wix identities and honest provider fallbacks."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.wix.identifiers import WIX_CATALOG_MISSING, canonical_wix_id


def _guid(value: object) -> str:
    try:
        return str(uuid.UUID(canonical_wix_id(value)))
    except (ValueError, AttributeError, TypeError):
        return ""


def _storefront_url(raw: dict[str, Any]) -> str:
    page = raw.get("url")
    if not isinstance(page, dict):
        return ""
    url, path = page.get("url"), page.get("relativePath")
    if not isinstance(url, str) or not isinstance(path, str) or any(c.isspace() for c in url):
        return ""
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or parsed.port not in {None, 443}
                or parsed.path != path or not path.startswith("/") or path.startswith("//")):
            return ""
    except ValueError:
        return ""
    return url


def provider_links(repo: ProductHubRepository, product_id: uuid.UUID, *, site_id: str,
                   variant_id: uuid.UUID | None = None,
                   read_storefront: Callable[[str], dict[str, Any] | None] | None = None) -> dict[str, Any]:
    """No provider writes or credential-bearing URL. Public page requires fresh read."""
    variants = repo.list_variants(product_id)
    if variant_id and not any(v.id == variant_id for v in variants):
        raise KeyError("Variant does not belong to this product")
    mappings = repo.list_channel_mappings(entity_type="product", internal_entity_id=product_id)
    variant_mappings = repo.list_channel_mappings_for_entities([v.id for v in variants], entity_type="variant")
    wix_parents = [m for m in mappings if m.channel == "wix"]
    wix_variants = [m for m in variant_mappings if m.channel == "wix"]
    site = _guid(site_id)
    overview = f"https://manage.wix.com/dashboard/{site}/wix-stores/products" if site else None
    parent = _guid(wix_parents[0].external_id) if len(wix_parents) == 1 and wix_parents[0].sync_status != WIX_CATALOG_MISSING else ""
    if parent and any(_guid(m.external_parent_id) != parent for m in wix_variants):
        parent = ""
    identity = "mapped" if parent and site else "unconfigured" if not site else "ambiguous" if wix_parents or wix_variants else "unmapped"
    editor = f"{overview}/product/{parent}" if parent and overview else None
    storefront = None
    shop_status = "not_checked" if editor else "not_mapped"
    if editor and read_storefront:
        try:
            raw = read_storefront(parent)
        except Exception:
            raw = None
        if not raw or _guid(raw.get("id")) != parent or not isinstance(raw.get("visible"), bool):
            shop_status = "unavailable"
        elif not raw["visible"]:
            shop_status = "hidden"
        else:
            storefront = _storefront_url(raw) or None
            shop_status = "confirmed_visible" if storefront else "invalid_url"
    articles: list[dict[str, str]] = []
    for variant in variants:
        if variant_id and variant.id != variant_id:
            continue
        matches = [m for m in variant_mappings if m.channel == "sevdesk" and m.internal_entity_id == variant.id]
        if len(matches) == 1 and matches[0].external_id.isdecimal():
            articles.append({"sku": variant.sku, "part_id": matches[0].external_id, "variant_id": str(variant.id)})
    return {"wix_identity": identity, "wix_editor_url": editor, "wix_overview_url": overview,
            "shop_url": storefront, "shop_status": shop_status,
            "sevdesk_app_url": "https://my.sevdesk.de/" if articles else None, "sevdesk_articles": articles}
