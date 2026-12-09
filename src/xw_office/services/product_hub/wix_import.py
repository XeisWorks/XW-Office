"""Wix -> Product Hub staging importer (PR03).

Reads Wix products, variants, inventory and media via the existing Wix clients and
writes everything into staging tables (``models/product_hub_import.py``) for later
review/matching. **Never writes to Wix** and never touches a canonical product-hub
table directly — committing staged rows is a separate, explicit step (PR06).

Media rule: product images are preserved as product images (first = cover, subsequent
= gallery). Videos and unknown media retain separate roles; neither is a sample score.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from xw_office.repositories.product_hub_import import ProductHubImportRepository
from xw_office.services.wix.client import WixProduct

logger = logging.getLogger(__name__)


class WixProductsSource(Protocol):
    """Structural interface satisfied by :class:`~xw_office.services.wix.client.WixProductsClient`."""

    def list_products(self, *, include_hidden: bool = True, strict: bool = False) -> list[WixProduct]: ...


class WixDetailsSource(Protocol):
    """Structural interface satisfied by
    :class:`~xw_office.services.wix.product_details_client.WixProductDetailsClient`."""

    def get_product_raw(self, product_id: str) -> dict[str, Any] | None: ...

    def query_variants(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]: ...

    def query_inventory(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]: ...


@dataclass
class WixImportReport:
    """Outcome of one :meth:`WixProductImporter.run` call."""

    batch_id: uuid.UUID
    products_seen: int = 0
    products_staged: int = 0
    variants_staged: int = 0
    assets_staged: int = 0
    inventory_rows_staged: int = 0
    categories_staged: int = 0
    errors: list[str] = field(default_factory=list)


class WixProductImporter:
    """Read-only Wix -> staging importer. Never calls a Wix write endpoint."""

    def __init__(
        self,
        *,
        products_client: WixProductsSource,
        details_client: WixDetailsSource,
        import_repo: ProductHubImportRepository,
    ) -> None:
        self._products_client = products_client
        self._details_client = details_client
        self._import_repo = import_repo

    def run(self) -> WixImportReport:
        """Import every Wix product into a fresh staging batch."""
        batch = self._import_repo.create_batch(source="wix")
        report = WixImportReport(batch_id=batch.id)

        try:
            products = self._products_client.list_products(include_hidden=True, strict=True)
        except Exception as exc:
            report.errors.append(f"Catalog scan failed: {exc}")
            self._import_repo.finish_batch(batch.id, status="failed", error_summary=report.errors[0])
            return report
        report.products_seen = len(products)

        for product in products:
            product_id = str(product.id or "").strip()
            if not product_id:
                report.errors.append("Catalog product missing ID")
                continue
            try:
                counts = self._import_one_product(batch.id, product_id)
            except Exception as exc:  # noqa: BLE001 - one bad product must not abort the batch
                logger.exception("Wix import: product %s failed", product_id)
                report.errors.append(f"{product_id}: {exc}")
                continue
            report.products_staged += 1
            report.variants_staged += counts["variants"]
            report.assets_staged += counts["assets"]
            report.inventory_rows_staged += counts["inventory"]
            report.categories_staged += counts["categories"]

        self._import_repo.finish_batch(
            batch.id,
            status="completed" if not report.errors else "failed",
            error_summary="; ".join(report.errors[:20]),
        )
        return report

    # -- per-product ------------------------------------------------------------

    def _import_one_product(self, batch_id: uuid.UUID, product_id: str) -> dict[str, int]:
        raw_product = self._details_client.get_product_raw(product_id)
        if raw_product is None:
            raise RuntimeError("product detail fetch returned nothing")
        raw_variants = _inline_variants(raw_product)
        version_reader = getattr(self._details_client, "detect_catalog_version", None)
        version = version_reader() if callable(version_reader) else None
        is_v1 = str(getattr(version, "value", version)).casefold() == "v1"
        if not raw_variants and not is_v1:
            raw_variants = self._details_client.query_variants(product_id, strict=True)
        raw_inventory = [] if is_v1 else self._details_client.query_inventory(product_id, strict=True)

        sku, name = _default_sku_and_name(raw_product, raw_variants)
        revision = str(raw_product.get("revision") or raw_product.get("_revision") or "")

        staging_product = self._import_repo.ingest_staging_product(
            import_batch_id=batch_id,
            source="wix",
            source_key=product_id,
            source_external_id=product_id,
            sku=sku,
            name=name,
            raw_payload={
                "product": raw_product,
                "variants": raw_variants,
                "inventory": raw_inventory,
            },
            normalized_fields={"revision": revision, "visible": raw_product.get("visible")},
        )

        assets_count = self._stage_media(staging_product.id, raw_product)
        variants_count = self._stage_variants(staging_product.id, raw_variants)
        inventory_count = self._stage_inventory(staging_product.id, raw_inventory)
        categories_count = self._stage_categories(staging_product.id, raw_product)

        return {
            "variants": variants_count,
            "assets": assets_count,
            "inventory": inventory_count,
            "categories": categories_count,
        }

    def _stage_media(self, staging_product_id: uuid.UUID, raw_product: dict[str, Any]) -> int:
        rows, _complete = gallery_assets(raw_product)
        for item in rows:
            self._import_repo.add_asset(
                staging_product_id, role=str(item["role"]),
                source_external_id=str(item["external_id"]),
                source_url=str(item["url"]),
                sort_order=int(str(item["sort_order"])),
            )
        return len(rows)

    def _stage_variants(
        self, staging_product_id: uuid.UUID, raw_variants: list[dict[str, Any]]
    ) -> int:
        for variant in raw_variants:
            sku = variant_sku(variant)
            choices = variant_choices(variant)
            name = ", ".join(f"{key}: {value}" for key, value in choices.items()) if choices else sku
            self._import_repo.add_variant(
                staging_product_id,
                sku=sku,
                name=name,
                source_external_id=str(
                    variant.get("variantId") or variant.get("id") or ""
                ).strip(),
                option_values=dict(choices),
                raw_payload=variant,
            )
        return len(raw_variants)

    def _stage_inventory(
        self, staging_product_id: uuid.UUID, raw_inventory: list[dict[str, Any]]
    ) -> int:
        for item in raw_inventory:
            in_stock = item.get("inStock")
            self._import_repo.add_inventory(
                staging_product_id,
                quantity=_inventory_quantity(item),
                location_external_id=_inventory_location_id(item),
                stock_enabled=bool(in_stock) if isinstance(in_stock, bool) else True,
            )
        return len(raw_inventory)

    def _stage_categories(self, staging_product_id: uuid.UUID, raw_product: dict[str, Any]) -> int:
        categories = _extract_categories(raw_product)
        for category_id, category_name in categories:
            self._import_repo.add_category(
                staging_product_id,
                external_category_id=category_id,
                external_category_name=category_name,
            )
        return len(categories)


# ---------------------------------------------------------------------------
# Raw-payload parsing helpers (defensive: Wix's exact JSON shape varies by account/version,
# matching the existing style in services/wix/client.py and product_details_client.py)
# ---------------------------------------------------------------------------


def _gallery_items(raw_product: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    media = raw_product.get("media")
    if not isinstance(media, dict):
        return [], False
    for candidate in (media.get("items"), media.get("item"),
                      (media.get("itemsInfo") or {}).get("items") if isinstance(media.get("itemsInfo"), dict) else None):
        if isinstance(candidate, list):
            items = [item for item in candidate if isinstance(item, dict)]
            return items, len(items) == len(candidate)
    main = media.get("main")
    return ([main] if isinstance(main, dict) else []), False


def _extract_media_items(raw_product: dict[str, Any]) -> list[dict[str, Any]]:
    return _gallery_items(raw_product)[0]


def _media_url(item: dict[str, Any]) -> str:
    video = item.get("video")
    if isinstance(video, dict):
        resolutions = video.get("resolutions")
        if isinstance(resolutions, list):
            for resolution in resolutions:
                if isinstance(resolution, dict) and str(resolution.get("format") or "").casefold() == "mp4":
                    url = str(resolution.get("url") or "").strip()
                    if url:
                        return url
            for resolution in resolutions:
                if isinstance(resolution, dict) and resolution.get("url"):
                    return str(resolution["url"]).strip()
        if video.get("url"):
            return str(video["url"]).strip()
    image = item.get("image")
    if isinstance(image, dict) and image.get("url"):
        return str(image["url"]).strip()
    return str(item.get("url") or "").strip()


def gallery_assets(raw: dict[str, Any]) -> tuple[list[dict[str, object]], bool]:
    """Preserve gallery order and identity; incomplete lists cannot mark media stale."""
    items, complete = _gallery_items(raw)
    results: list[dict[str, object]] = []
    seen: set[str] = set()
    has_cover = False
    for index, item in enumerate(items):
        url = _media_url(item)
        nested = item.get("video") if _is_video_item(item) else item.get("image")
        external_id = str(item.get("id") or (
            nested.get("id") if isinstance(nested, dict) else ""
        ) or "").strip()
        if not external_id and url:
            external_id = "wix-media:" + hashlib.sha256(url.encode("utf-8")).hexdigest()
        if not external_id or external_id in seen:
            complete = False
            continue
        seen.add(external_id)
        if _is_image_item(item):
            role = "GALLERY_IMAGE" if has_cover else "COVER"
            has_cover = True
        else:
            role = "VIDEO" if _is_video_item(item) else "OTHER"
        results.append({
            "external_id": external_id, "url": url, "role": role, "sort_order": index,
            "original_filename": (
                str(nested.get("filename") or item.get("displayName") or "") or None
                if isinstance(nested, dict) else str(item.get("displayName") or "") or None
            ),
        })
    return results, complete


def _inline_variants(raw: dict[str, Any]) -> list[dict[str, Any]]:
    rows = raw.get("variants")
    if not isinstance(rows, list):
        info = raw.get("variantsInfo")
        rows = info.get("variants") if isinstance(info, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def variant_sku(row: dict[str, Any]) -> str:
    nested = row.get("variant")
    return str(row.get("sku") or (nested.get("sku") if isinstance(nested, dict) else "") or "").strip()


def variant_choices(row: dict[str, Any]) -> dict[str, str]:
    choices = row.get("choices")
    if isinstance(choices, dict):
        return {str(k): str(v) for k, v in choices.items()}
    if not isinstance(choices, list):
        choices = row.get("optionChoices")
    result: dict[str, str] = {}
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            names = choice.get("optionChoiceNames")
            if not isinstance(names, dict):
                names = choice
            name, value = names.get("optionName"), names.get("choiceName")
            if name and value:
                result[str(name)] = str(value)
    return result


def _is_video_item(item: dict[str, Any]) -> bool:
    return isinstance(item.get("video"), dict) or str(
        item.get("mediaType") or item.get("type") or ""
    ).strip().lower() == "video"


def _is_image_item(item: dict[str, Any]) -> bool:
    if _is_video_item(item):
        return False
    if isinstance(item.get("image"), dict):
        return True
    return str(item.get("mediaType") or item.get("type") or "").strip().lower() in {
        "image",
        "photo",
    }


def _default_sku_and_name(
    raw_product: dict[str, Any], raw_variants: list[dict[str, Any]]
) -> tuple[str, str]:
    name = str(raw_product.get("name") or "").strip()
    sku = ""
    if raw_variants:
        sku = variant_sku(raw_variants[0])
    if not sku:
        inline_variants = raw_product.get("variants")
        if not isinstance(inline_variants, list):
            variants_info = raw_product.get("variantsInfo")
            inline_variants = variants_info.get("variants") if isinstance(variants_info, dict) else None
        if isinstance(inline_variants, list) and inline_variants and isinstance(inline_variants[0], dict):
            sku = str(inline_variants[0].get("sku") or "").strip()
    if not sku:
        sku = str(raw_product.get("sku") or "").strip()
    return sku, name


def _inventory_quantity(item: dict[str, Any]) -> int:
    for key in ("quantity", "availableQuantity", "totalQuantity"):
        value = item.get(key)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                continue
    return 0


def _inventory_location_id(item: dict[str, Any]) -> str:
    location = item.get("locationId") or item.get("location")
    if isinstance(location, dict):
        return str(location.get("id") or "").strip()
    return str(location or "").strip()


def _extract_categories(raw_product: dict[str, Any]) -> list[tuple[str, str]]:
    raw_categories = (
        raw_product.get("categories")
        or raw_product.get("categoryIds")
        or raw_product.get("collectionIds")
        or []
    )
    results: list[tuple[str, str]] = []
    if not isinstance(raw_categories, list):
        return results
    for category in raw_categories:
        if isinstance(category, str) and category.strip():
            results.append((category.strip(), ""))
        elif isinstance(category, dict):
            category_id = str(category.get("id") or category.get("categoryId") or "").strip()
            category_name = str(
                category.get("name") or category.get("displayName") or category.get("label") or ""
            ).strip()
            if category_id:
                results.append((category_id, category_name))
    return results
