"""Wix Store REST client — products and order status."""

from __future__ import annotations

import datetime
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from threading import Event, RLock
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field

from xw_office.core.performance_metrics import performance_metrics
from xw_office.services.shipping.countries import country_label_for_address, country_name_en
from xw_office.services.wix.order_cache import WixOrderCache
from xw_office.services.wix.catalog_reads import query_cursor_rows, variant_identity

if TYPE_CHECKING:
    from xw_office.services.secrets.service import SecretService
    from xw_office.services.wix.product_details_client import WixProductDetailsClient

logger = logging.getLogger(__name__)

_TIMEOUT = 15.0
_PRODUCTS_PAGE_SIZE = 100
_RETRY_ATTEMPTS = 3
_RETRY_BACKOFF_SEC = 0.35

_ORDERS_BASE = "https://www.wixapis.com/ecom/v1"
_SHEET_MUSIC_PRINT_DESTINATIONS = "https://www.xeisworks.at/_functions/xw_sheet_music_print_destinations"
_UNRELEASED_PREFIXES = ("XW-600", "XW-010")
_UNRELEASED_TITLE_FIELD = "name des stuckes der stucke"
_MAIN_CATEGORY_IDS = {
    "033996b3-d79b-5e09-e398-1ab118108b58",
    "d855e175-a905-415b-b2f3-90ee321493dd",
    "db5f373c-61a5-2aa6-27cb-7ddbd29d3ab2",
    "979e514c-9890-c5ad-b1a1-07c84846160a",
    "12e9a041-adf3-dbfd-7be6-918a9c83f1ec",
    "3b489d36-13c3-aabc-1d9a-e66d659a8702",
    "9f510e18-9542-f278-ef75-7dd0e69f7fe3",
    "45b79d25-394f-1dcc-cc2a-05571a03cea3",
    "98158053-171d-4aa6-988d-ebeb66c78c07",
    "93f754b2-b917-2643-3cc3-ddf0454f6e0b",
    "98d95571-686b-8321-7ea1-452c72dee8d0",
    "47139091-34c8-581e-721e-ae94f6076c67",
    "b2f979c1-bdbf-4609-57e3-0161ac704609",
}


def _dict_or_empty(value: object) -> dict[str, Any]:
    """Normalize optional, untrusted Wix object fields to a typed dictionary."""
    return value if isinstance(value, dict) else {}


class CancellationToken(Protocol):
    @property
    def cancelled(self) -> bool: ...

    def raise_if_cancelled(self) -> None: ...


@dataclass
class _InFlightOrder:
    done: Event
    result: dict[str, Any] | None = None


class WixProduct(BaseModel):
    """Minimal Wix Catalog product row for sync."""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    name: str = ""
    sku: str = ""
    skus: list[str] = Field(default_factory=list)
    variants: list["WixProductVariant"] = Field(default_factory=list)
    price: str = ""
    brand_name: str = ""
    brand_id: str = ""
    visible: bool = True
    inventory_quantity: int = 0
    revision: str = ""
    updated_at: str = ""

    @property
    def all_skus(self) -> tuple[str, ...]:
        """Return every product and variant SKU exactly once, in API order."""
        values: list[str] = []
        seen: set[str] = set()
        for raw in (self.sku, *self.skus):
            value = str(raw or "").strip()
            normalized = value.casefold()
            if value and normalized not in seen:
                seen.add(normalized)
                values.append(value)
        return tuple(values)


class WixProductVariant(BaseModel):
    """A sellable Wix variant nested below one Catalog product."""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    sku: str = ""
    name: str = ""


def _variant_name(raw: dict[str, Any]) -> str:
    """Return the human-readable option selection from V1 and V3 variant shapes."""
    choices = raw.get("choices")
    nested = raw.get("variant")
    if not isinstance(choices, dict) and isinstance(nested, dict):
        choices = nested.get("choices")
    if not isinstance(choices, dict):
        option_choices = raw.get("optionChoices")
        if isinstance(option_choices, list):
            return " / ".join(
                str(item.get("choiceName") or _dict_or_empty(item.get("optionChoiceNames")).get("choiceName") or "")
                for item in option_choices if isinstance(item, dict)
            )
        return ""
    values = [
        f"{str(key).strip()}: {str(value).strip()}"
        for key, value in choices.items()
        if str(key).strip() and str(value).strip()
    ]
    return " · ".join(values)


def _product_variants(raw: dict[str, Any]) -> list[WixProductVariant]:
    """Extract V1/V3 variants with their own stable Wix IDs and option labels."""
    extracted: list[WixProductVariant] = []
    seen: set[str] = set()
    for item in raw.get("variants") or []:
        if not isinstance(item, dict):
            continue
        nested = _dict_or_empty(item.get("variant"))
        variant_id = str(item.get("id") or nested.get("id") or "").strip()
        sku = str(item.get("sku") or nested.get("sku") or "").strip()
        if not variant_id or variant_id.casefold() in seen:
            continue
        seen.add(variant_id.casefold())
        extracted.append(WixProductVariant(id=variant_id, sku=sku, name=_variant_name(item)))
    return extracted


def _product_skus(raw: dict[str, Any]) -> list[str]:
    """Extract product and variant SKUs from both Catalog V1 and V3 shapes.

    In Catalog V1 variant-managed products store their SKU below
    ``variants[].variant.sku``.  The parent ``product.sku`` is then empty, so
    treating it as the only SKU makes an otherwise visible product impossible
    to find by SKU.
    """
    values: list[str] = []

    def add(value: object) -> None:
        text = str(value or "").strip()
        if text and text.casefold() not in {item.casefold() for item in values}:
            values.append(text)

    add(raw.get("sku"))
    physical = raw.get("physicalProperties")
    if isinstance(physical, dict):
        add(physical.get("sku"))
    for item in raw.get("variants") or []:
        if not isinstance(item, dict):
            continue
        add(item.get("sku"))
        nested = item.get("variant")
        if isinstance(nested, dict):
            add(nested.get("sku"))
    return values


def _parse_product(raw: dict[str, Any]) -> WixProduct:
    pid = str(raw.get("id") or "")
    name = str(raw.get("name") or "")
    wix_variants = _product_variants(raw)
    skus = _product_skus(raw)
    sku = skus[0] if skus else ""
    price = ""
    variants: list[Any] = raw.get("variants") or []
    if variants and isinstance(variants[0], dict):
        v = variants[0]
        nested_variant = _dict_or_empty(v.get("variant"))
        pricing = v.get("priceData") or nested_variant.get("priceData") or {}
        if isinstance(pricing, dict):
            price = str(pricing.get("price") or "")
    if not price:
        pricing = raw.get("priceData") or {}
        if isinstance(pricing, dict):
            price = str(pricing.get("price") or "")
    brand_name = ""
    brand_id = ""
    raw_brand = raw.get("brand")
    if isinstance(raw_brand, str):
        brand_name = raw_brand.strip()
    elif isinstance(raw_brand, dict):
        brand_name = str(raw_brand.get("name") or raw_brand.get("label") or "").strip()
        brand_id = str(raw_brand.get("id") or "").strip()
    if not brand_name:
        brand_name = str(raw.get("brandName") or "").strip()
    if not brand_id:
        brand_id = str(raw.get("brandId") or "").strip()
    visible = bool(raw.get("visible", True))
    revision = str(raw.get("revision") or raw.get("_revision") or "")
    updated_at = str(
        raw.get("lastUpdatedDate")
        or raw.get("updatedDate")
        or raw.get("updatedAt")
        or raw.get("_updatedDate")
        or ""
    )
    inv = raw.get("stock") or {}
    qty = 0
    if isinstance(inv, dict):
        try:
            qty = int(inv.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0
    return WixProduct(
        id=pid,
        name=name,
        sku=sku,
        skus=skus,
        variants=wix_variants,
        price=price,
        brand_name=brand_name,
        brand_id=brand_id,
        visible=visible,
        inventory_quantity=qty,
        revision=revision,
        updated_at=updated_at,
    )


class WixProductsClient:
    """Read Wix Stores Catalog (v3) products.

    Credentials come from :class:`SecretService` (DB/env):
    - WIX_API_KEY  — bearer token
    - WIX_SITE_ID  — target site
    - WIX_ACCOUNT_ID — optional cache scope only; not sent to website-level APIs
    """

    def __init__(
        self,
        *,
        secret_service: "SecretService | None" = None,
        base_url: str = "https://www.wixapis.com/stores/v3",
    ) -> None:
        self._secrets = secret_service
        self._base_url = base_url.rstrip("/")
        self._brand_catalog_supported: bool | None = None

    # ------------------------------------------------------------------
    # Credential helpers
    # ------------------------------------------------------------------

    def _api_key(self) -> str:
        if self._secrets:
            return self._secrets.get_secret("WIX_API_KEY") or ""
        return ""

    def _site_id(self) -> str:
        if self._secrets:
            return self._secrets.get_secret("WIX_SITE_ID") or ""
        return ""

    def _account_id(self) -> str:
        if self._secrets:
            return self._secrets.get_secret("WIX_ACCOUNT_ID") or ""
        return ""

    def has_credentials(self) -> bool:
        return bool(self._api_key() and self._site_id())

    def _build_headers(self) -> dict[str, str]:
        return {
            "Authorization": self._api_key(),
            "wix-site-id": self._site_id(),
            "Content-Type": "application/json",
        }

    def _brand_endpoint_candidates(self, suffix: str) -> list[str]:
        base_v3 = self._base_url.rstrip("/")
        # Keep fallbacks broad because Wix API surfaces differ between accounts/versions.
        candidates = [
            f"{base_v3}/brands{suffix}",
            f"{base_v3}/catalog/brands{suffix}",
            "https://www.wixapis.com/stores/v1/brands" + suffix,
            "https://www.wixapis.com/ecom/v1/brands" + suffix,
        ]
        # Preserve order while removing duplicates.
        return list(dict.fromkeys(candidates))

    def _product_query_endpoint_candidates(self) -> list[str]:
        base_v3 = self._base_url.rstrip("/")
        candidates = [
            f"{base_v3}/catalog/products/query",
            f"{base_v3}/products/query",
            "https://www.wixapis.com/stores-reader/v1/products/query",
            "https://www.wixapis.com/stores/v1/products/query",
            "https://www.wixapis.com/ecom/v1/products/query",
        ]
        return list(dict.fromkeys(candidates))

    @staticmethod
    def _product_query_body(
        endpoint: str,
        *,
        limit: int,
        offset: int = 0,
        cursor: str | None = None,
        include_hidden: bool = True,
    ) -> dict[str, Any]:
        """Build a compatible query body for the selected Wix catalog API.

        The legacy Stores Reader API uses top-level flags for hidden products and
        variants. Catalog V3 uses the query object only and requires the admin
        read scope for hidden products, so sending the legacy flags there can
        make an otherwise valid query fail with HTTP 400.
        """
        query: dict[str, Any] = {
            "paging": {
                "limit": limit,
                **({"offset": offset} if offset > 0 else {}),
            }
        }
        if cursor:
            query["cursorPaging"] = {"cursor": cursor}
        body: dict[str, Any] = {"query": query}
        if "/stores-reader/" in endpoint or "/stores/v1/" in endpoint:
            body["includeHiddenProducts"] = include_hidden
            body["includeVariants"] = True
        return body

    @staticmethod
    def _extract_product_list(data: object) -> list[dict[str, Any]]:
        if not isinstance(data, dict):
            return []
        candidates = [
            data.get("products"),
            data.get("items"),
            data.get("results"),
        ]
        for raw in candidates:
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)]
        return []

    @staticmethod
    def _extract_next_cursor(data: object) -> str | None:
        if not isinstance(data, dict):
            return None
        for meta_key in ("metadata", "pagingMetadata"):
            meta = data.get(meta_key)
            if not isinstance(meta, dict):
                continue
            cursors = meta.get("cursors")
            if isinstance(cursors, dict):
                nxt = str(cursors.get("next") or "").strip()
                if nxt:
                    return nxt
            nxt_direct = str(meta.get("nextCursor") or "").strip()
            if nxt_direct:
                return nxt_direct
        paging = data.get("paging")
        if isinstance(paging, dict):
            nxt = str(paging.get("nextCursor") or paging.get("next") or "").strip()
            if nxt:
                return nxt
        return None

    @staticmethod
    def _extract_has_next(data: object) -> bool:
        if not isinstance(data, dict):
            return False
        for meta_key in ("metadata", "pagingMetadata", "paging"):
            meta = data.get(meta_key)
            if not isinstance(meta, dict):
                continue
            for key in ("hasNext", "has_next", "nextPage"):
                value = meta.get(key)
                if isinstance(value, bool):
                    return value
                if isinstance(value, str):
                    normalized = value.strip().lower()
                    if normalized in {"true", "1", "yes", "ja", "on"}:
                        return True
                    if normalized in {"false", "0", "no", "nein", "off"}:
                        return False
        return False

    @staticmethod
    def _is_retryable_status(code: int) -> bool:
        return code in (408, 409, 425, 429, 500, 502, 503, 504)

    def _request_with_retry(
        self,
        client: httpx.Client,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(1, _RETRY_ATTEMPTS + 1):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            try:
                resp = client.request(method, url, headers=headers, json=json_body)
                if resp.status_code >= 400:
                    if self._is_retryable_status(resp.status_code) and attempt < _RETRY_ATTEMPTS:
                        self._sleep_retry(_RETRY_BACKOFF_SEC * attempt, cancel_token)
                        continue
                    resp.raise_for_status()
                return resp
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < _RETRY_ATTEMPTS:
                    self._sleep_retry(_RETRY_BACKOFF_SEC * attempt, cancel_token)
                    continue
                break
        if last_error is not None:
            raise last_error
        raise RuntimeError(f"HTTP request failed without explicit error: {method} {url}")

    @staticmethod
    def _sleep_retry(delay: float, cancel_token: CancellationToken | None) -> None:
        end_at = time.monotonic() + max(0.0, float(delay))
        while time.monotonic() < end_at:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            time.sleep(min(0.1, max(0.0, end_at - time.monotonic())))

    # ------------------------------------------------------------------
    # Products
    # ------------------------------------------------------------------

    def list_products(
        self,
        *,
        include_hidden: bool = True,
        strict: bool = False,
        cancel_token: CancellationToken | None = None,
    ) -> list[WixProduct]:
        """Fetch all products from Wix Catalog (paginated).

        Returns an empty list when credentials are not configured — no exception.
        """
        if not self.has_credentials():
            if strict:
                raise RuntimeError("Wix credentials missing; catalog completeness unknown")
            logger.info("WixProductsClient: no credentials — returning empty list")
            return []

        headers = self._build_headers()

        results: list[WixProduct] = []
        max_pages = 50
        endpoints = self._product_query_endpoint_candidates()
        if strict:
            preferred = f"{self._base_url}/products/query"
            endpoints = [preferred, *(url for url in endpoints if "/stores-reader/" in url or "/stores/v1/" in url)]

        with httpx.Client(timeout=_TIMEOUT) as client:
            chosen_endpoint = ""
            for endpoint in endpoints:
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                try:
                    probe = self._request_with_retry(
                        client,
                        "POST",
                        endpoint,
                        headers=headers,
                        json_body=(
                            {"query": {"cursorPaging": {"limit": 1}}}
                            if strict and "/stores/v3/" in endpoint
                            else self._product_query_body(endpoint, limit=1, include_hidden=include_hidden)
                        ),
                        cancel_token=cancel_token,
                    )
                    data_probe = probe.json() if probe.content else {}
                    if self._extract_product_list(data_probe) or probe.status_code < 400:
                        chosen_endpoint = endpoint
                        break
                except Exception as exc:  # noqa: BLE001
                    if strict and (
                        not isinstance(exc, httpx.HTTPStatusError)
                        or exc.response.status_code not in {404, 428}
                    ):
                        raise
                    logger.info(
                        "WixProductsClient: product endpoint probe failed %s: %s", endpoint, exc
                    )

            if not chosen_endpoint:
                logger.error("WixProductsClient: no working product query endpoint found")
                if strict:
                    raise RuntimeError("Wix-Produktkatalog ist nicht erreichbar.")
                return []

            logger.info("WixProductsClient: using product query endpoint %s", chosen_endpoint)
            if strict and "/stores/v3/" in chosen_endpoint:
                return self._strict_v3_catalog(client, headers=headers, cancel_token=cancel_token)


            cursor: str | None = None
            seen_cursors: set[str] = set()
            seen_product_ids: set[str] = set()
            offset = 0
            page = 0
            while page < max_pages:
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                body = self._product_query_body(
                    chosen_endpoint,
                    limit=_PRODUCTS_PAGE_SIZE,
                    offset=offset,
                    cursor=cursor,
                    include_hidden=include_hidden,
                )

                try:
                    resp = self._request_with_retry(
                        client,
                        "POST",
                        chosen_endpoint,
                        headers=headers,
                        json_body=body,
                        cancel_token=cancel_token,
                    )
                except Exception:
                    logger.exception("WixProductsClient: HTTP error on page %s", page)
                    if strict:
                        raise
                    break

                data = resp.json() if resp.content else {}
                products = self._extract_product_list(data)
                if strict:
                    raw_rows = next(
                        (data[key] for key in ("products", "items", "results")
                         if isinstance(data, dict) and isinstance(data.get(key), list)),
                        None,
                    )
                    if raw_rows is None or len(raw_rows) != len(products):
                        raise RuntimeError("Invalid Wix catalog page")
                count_before = len(results)
                for raw in products:
                    if cancel_token is not None:
                        cancel_token.raise_if_cancelled()
                    parsed = _parse_product(raw)
                    pid = str(parsed.id or "").strip()
                    if strict and not pid:
                        raise RuntimeError("Wix catalog product has no ID")
                    if pid:
                        if pid in seen_product_ids:
                            continue
                        seen_product_ids.add(pid)
                    results.append(parsed)
                new_items_added = len(results) - count_before

                next_cursor = self._extract_next_cursor(data)
                has_next = self._extract_has_next(data)
                if not products:
                    if strict and (next_cursor or has_next):
                        raise RuntimeError("Empty Wix catalog page with continuation")
                    break
                if strict and new_items_added != len(products):
                    raise RuntimeError("Duplicate Wix IDs in catalog pagination")

                if next_cursor:
                    if next_cursor in seen_cursors:
                        if strict:
                            raise RuntimeError("Repeated Wix catalog cursor")
                        break
                    seen_cursors.add(next_cursor)
                    cursor = next_cursor
                    page += 1
                    continue

                if has_next:
                    cursor = None
                    offset += len(products)
                    page += 1
                    continue

                # Some Wix endpoints return full pages without cursor/hasNext metadata.
                # In that case, continue with offset while new items are still discovered.
                if len(products) >= _PRODUCTS_PAGE_SIZE and new_items_added > 0:
                    cursor = None
                    offset += len(products)
                    page += 1
                    continue

                page += 1
                break
            else:
                if strict:
                    raise RuntimeError("Wix catalog page limit reached before completion")

        logger.info("WixProductsClient: fetched %s products", len(results))
        return results

    def _strict_v3_catalog(
        self, client: httpx.Client, *, headers: dict[str, str],
        cancel_token: CancellationToken | None,
    ) -> list[WixProduct]:
        def request(path: str, body: dict[str, Any]) -> httpx.Response:
            return self._request_with_retry(
                client, "POST", f"{self._base_url}/{path}", headers=headers,
                json_body=body, cancel_token=cancel_token,
            )

        products = query_cursor_rows(
            lambda body: request("products/query", body),
            response_key="products", identity=lambda row: str(row.get("id") or "").casefold(),
            limit=_PRODUCTS_PAGE_SIZE,
        )
        if not products:
            return []
        variants = query_cursor_rows(
            lambda body: request("products/query-variants", body),
            response_key="variants", identity=variant_identity,
        )
        by_parent: dict[str, list[dict[str, Any]]] = {
            str(raw["id"]).casefold(): [] for raw in products
        }
        for variant in variants:
            parent = str(_dict_or_empty(variant.get("productData")).get("productId") or "").casefold()
            if parent not in by_parent:
                raise RuntimeError("Wix product and variant indexes disagree")
            by_parent[parent].append(variant)
        result = []
        for raw in products:
            rows = by_parent[str(raw["id"]).casefold()]
            if not rows:
                raise RuntimeError("Wix product variant coverage incomplete")
            parsed = _parse_product(raw)
            parsed.variants = [
                WixProductVariant(
                    id=str(row["variantId"]), sku=str(row.get("sku") or ""),
                    name=_variant_name(row),
                )
                for row in rows
            ]
            parsed.skus = [v.sku for v in parsed.variants if v.sku]
            parsed.sku = parsed.skus[0] if parsed.skus else ""
            result.append(parsed)
        return result

    def update_product_brand(self, product_id: str, *, brand_name: str, brand_id: str = "") -> None:
        """Update Wix product brand (best-effort payload compatibility).

        Uses Stores Product APIs (not Stores/Products collection writes).
        """
        pid = str(product_id or "").strip()
        name = str(brand_name or "").strip()
        bid = str(brand_id or "").strip()
        if not pid:
            raise ValueError("Wix product_id fehlt")
        if not name:
            raise ValueError("Brand-Name fehlt")
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        headers = self._build_headers()
        payload_candidates: list[dict[str, Any]] = [
            {"product": {"brand": {"name": name, **({"id": bid} if bid else {})}}},
            {"product": {"brand": name}},
            {"product": {"brandName": name, **({"brandId": bid} if bid else {})}},
        ]
        endpoint_candidates = [
            f"{self._base_url}/products/{pid}",
            f"{self._base_url}/catalog/products/{pid}",
            f"https://www.wixapis.com/stores/v1/products/{pid}",
        ]

        last_error: Exception | None = None
        with httpx.Client(timeout=_TIMEOUT) as client:
            for endpoint in endpoint_candidates:
                for payload in payload_candidates:
                    try:
                        self._request_with_retry(
                            client,
                            "PATCH",
                            endpoint,
                            headers=headers,
                            json_body=payload,
                        )
                        logger.info("Wix brand updated for product %s", pid)
                        return
                    except httpx.HTTPError as exc:
                        last_error = exc
                        continue
        if last_error is not None:
            raise RuntimeError(
                f"Wix Brand-Update fehlgeschlagen fuer Produkt {pid}: {last_error}"
            ) from last_error
        raise RuntimeError(f"Wix Brand-Update fehlgeschlagen fuer Produkt {pid}")

    def list_brands(self) -> list[dict[str, str]]:
        """Fetch Wix brands (best-effort across possible API paths)."""
        if not self.has_credentials():
            return []

        headers = self._build_headers()
        endpoints = [
            ("POST", endpoint, {"query": {"paging": {"limit": 100}}})
            for endpoint in self._brand_endpoint_candidates("/query")
        ]

        with httpx.Client(timeout=_TIMEOUT) as client:
            for method, url, payload in endpoints:
                try:
                    resp = self._request_with_retry(
                        client, method, url, headers=headers, json_body=payload
                    )
                    data = resp.json() if resp.content else {}
                    raw: object = []
                    if isinstance(data, dict):
                        raw = data.get("brands")
                        if not isinstance(raw, list):
                            raw = data.get("items")
                        if not isinstance(raw, list):
                            raw = data.get("results")
                    if not isinstance(raw, list):
                        continue
                    out: list[dict[str, str]] = []
                    for item in raw:
                        if not isinstance(item, dict):
                            continue
                        bid = str(item.get("id") or "").strip()
                        name = str(item.get("name") or item.get("label") or "").strip()
                        if name:
                            out.append({"id": bid, "name": name})
                    return out
                except Exception as exc:  # noqa: BLE001
                    logger.info("Wix list_brands endpoint failed %s: %s", url, exc)
                    continue
        return []

    def supports_brand_catalog(self, *, force: bool = False) -> bool:
        """Return whether this Wix site appears to expose a usable brand catalog API.

        This check is intentionally quiet: it probes the known brand query endpoints
        without logging per-endpoint failures, so CATALOG_V1 sites do not spam the log
        when brand updates can already succeed by name-only PATCH.
        """
        if self._brand_catalog_supported is not None and not force:
            return self._brand_catalog_supported
        if not self.has_credentials():
            self._brand_catalog_supported = False
            return self._brand_catalog_supported

        headers = self._build_headers()
        with httpx.Client(timeout=_TIMEOUT) as client:
            for endpoint in self._brand_endpoint_candidates("/query"):
                try:
                    resp = client.request(
                        "POST", endpoint, headers=headers, json={"query": {"paging": {"limit": 1}}}
                    )
                    if resp.status_code < 400:
                        self._brand_catalog_supported = True
                        return True
                except Exception:
                    continue
        self._brand_catalog_supported = False
        return False

    def update_product_field(self, product_id: str, field_name: str, value: str) -> None:
        """Update a single product field via PATCH (generic, best-effort).

        Supports: price, name, description, weight, visible, etc.
        Tries v3 and v1 endpoints with multiple payload variants.
        """
        pid = str(product_id or "").strip()
        fname = str(field_name or "").strip()
        val = str(value or "").strip()
        if not pid:
            raise ValueError("Wix product_id fehlt")
        if not fname:
            raise ValueError("Field-Name fehlt")
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        headers = self._build_headers()

        # Build payload variants for common fields
        payload_candidates: list[dict[str, Any]] = []

        if fname in ("price", "compareAtPrice", "cost", "weight"):
            # Numeric fields - try nested structure first
            try:
                num_val = float(val)
                payload_candidates.append({"product": {fname: num_val}})
            except (ValueError, TypeError):
                pass

        if fname == "price":
            payload_candidates.extend(
                [
                    {"product": {"priceData": {"price": val}}},
                    {"product": {"variants": [{"priceData": {"price": val}}]}},
                ]
            )
        elif fname == "visible":
            # Convert boolean string
            bool_val = val.lower() in ("true", "1", "yes", "ja")
            payload_candidates.append({"product": {"visible": bool_val}})
        elif fname == "name":
            payload_candidates.append({"product": {"name": val}})
        elif fname == "description":
            payload_candidates.append({"product": {"description": val}})
        elif fname == "categories":
            # categories may be an array
            payload_candidates.append({"product": {"categories": val.split(",")}})

        # Fallback: generic nested structure
        payload_candidates.append({"product": {fname: val}})

        endpoint_candidates = [
            f"{self._base_url}/products/{pid}",
            f"{self._base_url}/catalog/products/{pid}",
            f"https://www.wixapis.com/stores/v1/products/{pid}",
        ]

        last_error: Exception | None = None
        with httpx.Client(timeout=_TIMEOUT) as client:
            for endpoint in endpoint_candidates:
                for payload in payload_candidates:
                    try:
                        self._request_with_retry(
                            client,
                            "PATCH",
                            endpoint,
                            headers=headers,
                            json_body=payload,
                        )
                        logger.info("Wix field updated: product %s, field %s = %s", pid, fname, val)
                        return
                    except httpx.HTTPError as exc:
                        last_error = exc
                        continue

        if last_error is not None:
            raise RuntimeError(
                f"Wix field update failed for product {pid}, field {fname}: {last_error}"
            ) from last_error
        raise RuntimeError(f"Wix field update failed for product {pid}, field {fname}")

    def create_brand(self, brand_name: str) -> str:
        """Create a Wix brand and return its ID when available."""
        name = str(brand_name or "").strip()
        if not name:
            raise ValueError("Brand-Name fehlt")
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        headers = self._build_headers()
        endpoints: list[tuple[str, str, dict[str, Any]]] = []
        for endpoint in self._brand_endpoint_candidates(""):
            endpoints.append(("POST", endpoint, {"brand": {"name": name}}))
            endpoints.append(("POST", endpoint, {"name": name}))

        last_error: Exception | None = None
        with httpx.Client(timeout=_TIMEOUT) as client:
            for method, url, payload in endpoints:
                try:
                    resp = self._request_with_retry(
                        client, method, url, headers=headers, json_body=payload
                    )
                    data = _dict_or_empty(resp.json() if resp.content else {})
                    brand_obj = data
                    brand_candidate = data.get("brand")
                    item_candidate = data.get("item")
                    if isinstance(brand_candidate, dict):
                        brand_obj = _dict_or_empty(brand_candidate)
                    elif isinstance(item_candidate, dict):
                        brand_obj = _dict_or_empty(item_candidate)
                    bid = str(brand_obj.get("id") or "").strip()
                    if bid:
                        return bid
                    # Some endpoints may create by name but not return ID; resolve again.
                    for item in self.list_brands():
                        if str(item.get("name") or "").strip().casefold() == name.casefold():
                            return str(item.get("id") or "").strip()
                    return ""
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    logger.info("Wix create_brand endpoint failed %s: %s", url, exc)
                    continue
        if last_error is not None:
            raise RuntimeError(
                f"Wix Brand konnte nicht erstellt werden: {last_error}"
            ) from last_error
        raise RuntimeError("Wix Brand konnte nicht erstellt werden")

    def ensure_brand(self, brand_name: str, *, create_if_missing: bool = True) -> str:
        """Resolve a Wix brand by name, optionally create when missing."""
        name = str(brand_name or "").strip()
        if not name:
            return ""
        for item in self.list_brands():
            if str(item.get("name") or "").strip().casefold() == name.casefold():
                return str(item.get("id") or "").strip()
        if not create_if_missing:
            return ""
        return self.create_brand(name)


class WixOrderItem(BaseModel):
    """Single line item from a Wix order — used in the Stücke panel."""

    model_config = ConfigDict(extra="ignore")

    line_item_id: str = ""
    catalog_item_id: str = ""
    sku: str = ""
    name: str = ""
    qty: int = 1
    note: str = ""
    category_label: str = ""
    unit_price_gross: float = 0.0
    currency: str = "EUR"
    unit_weight_kg: float = 0.0
    is_digital: bool = False
    is_unreleased: bool = False
    custom_piece_titles: list[str] = Field(default_factory=list)
    """Individual titles entered for a multi-title unreleased product."""
    is_paylink_custom: bool = False


def _wix_text(value: object) -> str:
    if isinstance(value, dict):
        for key in (
            "translated",
            "original",
            "value",
            "name",
            "label",
            "title",
            "text",
        ):
            text = str(value.get(key) or "").strip()
            if text:
                return text
        return ""
    return str(value or "").strip()


def _format_option_entry(entry: object) -> str:
    if isinstance(entry, dict):
        label = _wix_text(
            entry.get("name") or entry.get("optionName") or entry.get("label") or entry.get("key")
        )
        value = _wix_text(
            entry.get("value")
            or entry.get("optionValue")
            or entry.get("selection")
            or entry.get("choice")
            or entry.get("plainText")
        )
        if label and value:
            return f"{label}: {value}"
        return value or label
    return _wix_text(entry)


def _option_lines(source: object) -> list[str]:
    lines: list[str] = []
    if isinstance(source, list):
        for entry in source:
            text = _format_option_entry(entry)
            if text:
                lines.append(text)
        return lines
    if isinstance(source, dict):
        for key, value in source.items():
            if key in {"id", "sku", "code"}:
                continue
            value_text = _wix_text(value)
            key_text = _wix_text(key)
            if key_text and value_text:
                lines.append(f"{key_text}: {value_text}")
            elif value_text:
                lines.append(value_text)
        return lines
    text = _wix_text(source)
    return [text] if text else []


def _line_item_note(raw: dict[str, Any]) -> str:
    def sanitize(lines: list[str]) -> list[str]:
        cleaned: list[str] = []
        for line in lines:
            text = str(line or "").strip()
            if not text:
                continue
            if "rabatt" in text.casefold():
                continue
            cleaned.append(text)
        return cleaned

    # Primary source: Wix option payloads (captures "Besetzung"-like variants)
    for key in ("productOptions", "productOption", "productVariations", "productVariation"):
        lines = sanitize(_option_lines(raw.get(key)))
        if lines:
            return " | ".join(lines)

    # Fallback: legacy description lines
    desc = raw.get("descriptionLines") or []
    if isinstance(desc, list):
        parts: list[str] = []
        for entry in desc:
            if not isinstance(entry, dict):
                continue
            label = _wix_text(entry.get("name"))
            value_obj = entry.get("plainText") or entry.get("colorInfo") or {}
            value = _wix_text(value_obj)
            if label and value:
                parts.append(f"{label}: {value}")
            elif value:
                parts.append(value)
        filtered = sanitize(parts)
        return " | ".join(filtered)
    return ""


def _normalized_custom_field_name(value: object) -> str:
    text = unicodedata.normalize("NFKD", _wix_text(value))
    text = "".join(char for char in text if not unicodedata.combining(char)).casefold()
    text = text.replace("stueck", "stuck")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _unreleased_piece_text(raw: dict[str, Any]) -> str:
    """Read the legacy 'Name des Stueckes / der Stuecke' Wix field."""

    fields = raw.get("customTextFields")
    if isinstance(fields, dict):
        for key, value in fields.items():
            if _normalized_custom_field_name(key) == _UNRELEASED_TITLE_FIELD:
                return _wix_text(value)
    elif isinstance(fields, list):
        for field in fields:
            if not isinstance(field, dict):
                continue
            if _normalized_custom_field_name(field.get("title")) == _UNRELEASED_TITLE_FIELD:
                return _wix_text(field.get("value"))

    catalog = _dict_or_empty(raw.get("catalogReference"))
    options = _dict_or_empty(catalog.get("options"))
    nested_fields = options.get("customTextFields")
    if isinstance(nested_fields, dict):
        for key, value in nested_fields.items():
            if _normalized_custom_field_name(key) == _UNRELEASED_TITLE_FIELD:
                return _wix_text(value)

    lines = raw.get("descriptionLines")
    if isinstance(lines, list):
        for line in lines:
            if not isinstance(line, dict):
                continue
            if _normalized_custom_field_name(line.get("name")) != _UNRELEASED_TITLE_FIELD:
                continue
            value = line.get("plainTextValue") or line.get("plainText")
            text = _wix_text(value)
            if text:
                return text
    return ""


def _unreleased_piece_titles(raw: dict[str, Any]) -> list[str]:
    """Return the non-empty title lines from Wix's unreleased-piece field.

    Wix stores several requested pieces in one multiline custom field while the
    line-item quantity carries the authoritative number of pieces.  Keep the
    individual lines here; the print decision engine can then create one print
    job per title instead of trying to match a concatenated string to a PDF.
    """

    text = _unreleased_piece_text(raw)
    return [line.strip() for line in re.split(r"[\r\n]+", text) if line.strip()]


def _line_item_is_digital(raw: dict[str, Any]) -> bool:
    product_type = str(raw.get("productType") or "").strip().lower()
    item_type = _dict_or_empty(raw.get("itemType"))
    physical_props = _dict_or_empty(raw.get("physicalProperties"))
    shippable_raw = physical_props.get("shippable")
    shippable = str(shippable_raw).strip().lower() if shippable_raw is not None else ""
    return bool(
        product_type == "digital"
        or str(item_type.get("preset") or "").strip().lower() == "digital"
        or shippable in ("false", "0", "no")
        or raw.get("digitalFile")
    )


def _weight_to_kg(value: float, unit: object) -> float:
    normalized = str(unit or "KG").strip().upper()
    factors = {
        "KG": 1.0,
        "KILOGRAM": 1.0,
        "KILOGRAMS": 1.0,
        "G": 0.001,
        "GRAM": 0.001,
        "GRAMS": 0.001,
        "LB": 0.45359237,
        "LBS": 0.45359237,
        "POUND": 0.45359237,
        "POUNDS": 0.45359237,
        "OZ": 0.028349523125,
        "OUNCE": 0.028349523125,
        "OUNCES": 0.028349523125,
    }
    return max(float(value), 0.0) * factors.get(normalized, 1.0)


def _money_amount(value: object) -> float | None:
    candidate = value
    if isinstance(candidate, dict):
        candidate = candidate.get("amount") or candidate.get("value") or candidate.get("price")
    try:
        return float(str(candidate).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _parse_order_line_item(
    raw: dict[str, Any],
    *,
    weight_unit: object = "KG",
    currency: object = "EUR",
) -> WixOrderItem:
    """Extract a normalized WixOrderItem from a Wix ecom lineItem dict."""
    line_item_id = str(raw.get("id") or "").strip()
    catalog = _dict_or_empty(raw.get("catalogReference"))
    catalog_item_id = str(
        catalog.get("catalogItemId")
        or catalog.get("catalogProductId")
        or catalog.get("productId")
        or ""
    ).strip()
    # SKU is nested: physicalProperties.sku or catalogReference.catalogItemOptions.sku
    sku = ""
    phys = raw.get("physicalProperties")
    if isinstance(phys, dict):
        sku = str(phys.get("sku") or "").strip()
    if not sku:
        if isinstance(catalog, dict):
            opts = catalog.get("catalogItemOptions") or {}
            if isinstance(opts, dict):
                sku = str(opts.get("sku") or "").strip()

    if not sku:
        sku = str(raw.get("sku") or "").strip()

    # Product name
    product_name = raw.get("productName") or {}
    if isinstance(product_name, dict):
        name = str(product_name.get("translated") or product_name.get("original") or raw.get("name") or raw.get("title") or "").strip()
    else:
        name = str(product_name or raw.get("name") or raw.get("title") or "").strip()
    if not name and sku:
        name = sku

    # Quantity
    try:
        qty = int(raw.get("quantity") or 1)
    except (TypeError, ValueError):
        qty = 1
    qty = max(qty, 1)

    # Gross line-item price is required when a non-EU PLC label needs customs
    # declarations. Wix has used several representations across API versions.
    unit_price_gross = 0.0
    currency_code = str(currency or "EUR").strip().upper() or "EUR"
    line_total = _money_amount(raw.get("lineItemPrice"))
    total_discount = _money_amount(raw.get("totalDiscount")) or 0.0
    if line_total is not None and line_total >= 0:
        # Wix keeps GLOBAL coupon discounts at line-item level. Use the actual
        # transaction value per unit for customs instead of the catalogue price.
        unit_price_gross = max(line_total - max(total_discount, 0.0), 0.0) / qty
    else:
        for key in ("price", "priceBeforeDiscountsAndTax", "priceBeforeDiscounts"):
            parsed = _money_amount(raw.get(key))
            if parsed is not None and parsed >= 0:
                unit_price_gross = parsed
                break
    for key in ("currency", "currencyCode"):
        value = str(raw.get(key) or "").strip().upper()
        if value:
            currency_code = value
            break
    unit_weight_kg = 0.0
    raw_weight = phys.get("weight") if isinstance(phys, dict) else None
    if isinstance(raw_weight, dict):
        raw_weight = raw_weight.get("value") or raw_weight.get("amount")
    try:
        unit_weight_kg = _weight_to_kg(float(str(raw_weight).replace(",", ".")), weight_unit)
    except (TypeError, ValueError):
        pass

    note = _line_item_note(raw)
    category_label = str(
        raw.get("xwMainCategoryLabel")
        or raw.get("xw_main_category_label")
        or raw.get("mainCategoryLabel")
        or ""
    ).strip()

    is_unreleased = any(sku.upper().startswith(p) for p in _UNRELEASED_PREFIXES)
    custom_piece_titles: list[str] = []
    if is_unreleased:
        custom_piece_titles = _unreleased_piece_titles(raw)
        if custom_piece_titles:
            # Preserve the complete raw field in ``name`` for diagnostics.  A
            # separate title is selected by PrintDecisionEngine only when its
            # cardinality agrees with the ordered quantity.
            name = "\n".join(custom_piece_titles)

    return WixOrderItem(
        line_item_id=line_item_id,
        catalog_item_id=catalog_item_id,
        sku=sku,
        name=name,
        qty=qty,
        note=note,
        category_label=category_label,
        unit_price_gross=unit_price_gross,
        currency=currency_code,
        unit_weight_kg=unit_weight_kg,
        is_digital=_line_item_is_digital(raw),
        is_unreleased=is_unreleased,
        custom_piece_titles=custom_piece_titles,
        is_paylink_custom=WixOrdersClient.line_item_is_paylink_custom(raw),
    )


class WixOrdersClient:
    """Fetch Wix ecom orders and their line items.

    Credentials from :class:`SecretService` (same keys as WixProductsClient).
    """

    def __init__(
        self,
        *,
        secret_service: "SecretService | None" = None,
        orders_base: str = _ORDERS_BASE,
        order_cache: WixOrderCache | None = None,
        product_details_client: "WixProductDetailsClient | None" = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._secrets = secret_service
        self._orders_base = orders_base.rstrip("/")
        self._order_cache = order_cache
        self._product_details_client = product_details_client
        self._product_category_memory: dict[str, str] = {}
        self._category_names_memory: dict[str, str] | None = None
        self._http_client = http_client
        self._owns_http_client = http_client is None
        self._http_client_lock = RLock()
        self._inflight_orders: dict[tuple[str, bool], _InFlightOrder] = {}
        self._inflight_orders_lock = RLock()

    def _orders_http_client(self) -> httpx.Client:
        """Return the lazily-created client shared by hot order lookups."""
        with self._http_client_lock:
            if self._http_client is None:
                self._http_client = httpx.Client(timeout=_TIMEOUT)
            return self._http_client

    def sheet_music_print_countries(self) -> frozenset[str]:
        """Read the same current shipping policy used by the digital checkout."""
        response = self._orders_http_client().get(_SHEET_MUSIC_PRINT_DESTINATIONS, timeout=5.0)
        response.raise_for_status()
        payload = _dict_or_empty(response.json())
        countries = payload.get("countries")
        if not isinstance(countries, list) or any(
            not isinstance(code, str) or not re.fullmatch(r"[A-Z]{2}", code) for code in countries
        ):
            raise ValueError("Invalid sheet music shipping destinations")
        return frozenset(countries)

    def close(self) -> None:
        """Release the owned HTTP pool during orderly application shutdown."""
        with self._http_client_lock:
            client = self._http_client
            self._http_client = None
        if client is not None and self._owns_http_client:
            client.close()

    def _api_key(self) -> str:
        return self._secrets.get_secret("WIX_API_KEY") if self._secrets else ""

    def _site_id(self) -> str:
        return self._secrets.get_secret("WIX_SITE_ID") if self._secrets else ""

    def _account_id(self) -> str:
        return self._secrets.get_secret("WIX_ACCOUNT_ID") if self._secrets else ""

    def has_credentials(self) -> bool:
        return bool(self._api_key() and self._site_id())

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": self._api_key(),
            "wix-site-id": self._site_id(),
            "Content-Type": "application/json",
        }

    @staticmethod
    def _extract_text(value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, dict):
            for key in (
                "name",
                "displayName",
                "value",
                "label",
                "shortName",
                "country",
                "code",
                "translated",
                "original",
            ):
                candidate = value.get(key)
                if candidate is not None:
                    text = str(candidate).strip()
                    if text:
                        return text
            return ""
        return str(value).strip()

    @classmethod
    def _nested_dict(cls, source: object, *path: str) -> dict[str, Any]:
        current = source
        for key in path:
            if not isinstance(current, dict):
                return {}
            current = current.get(key)
        return current if isinstance(current, dict) else {}

    @classmethod
    def _first_address_node(cls, order: dict[str, Any]) -> dict[str, Any]:
        paths = (
            ("shippingInfo", "shippingAddress", "address"),
            ("shippingInfo", "address"),
            ("shippingInfo", "shippingDestination", "address"),
            ("shippingInfo", "deliveryAddress"),
            ("shippingInfo", "logistics", "shippingDestination", "address"),
            ("shippingInfo", "shippingAddress"),
        )
        for path in paths:
            node = cls._nested_dict(order, *path)
            if node:
                return node
        return {}

    @classmethod
    def _resolve_country_name(cls, value: object) -> str:
        return country_name_en(value)

    @classmethod
    def _street_line_from_value(cls, value: object) -> str:
        if isinstance(value, dict):
            for key in ("addressLine1", "addressLine", "street", "formattedAddress"):
                text = cls._extract_text(value.get(key))
                if text:
                    return text
            name = cls._extract_text(value.get("name"))
            number = cls._extract_text(value.get("number"))
            apt = cls._extract_text(value.get("apt"))
            parts = [part for part in (name, number) if part]
            line = " ".join(parts).strip()
            if apt:
                line = " ".join(part for part in (line, apt) if part).strip()
            return line
        return cls._extract_text(value)

    @staticmethod
    def _looks_like_numeric_address_addition(value: str) -> bool:
        text = str(value or "").strip()
        return bool(re.match(r"^\d[\w\s./-]*$", text))

    @staticmethod
    def _contains_house_number(value: str) -> bool:
        return bool(re.search(r"\d", str(value or "")))

    @classmethod
    def _merge_street_with_addition(cls, street1: str, street2: str) -> tuple[str, str]:
        primary = str(street1 or "").strip().rstrip(",")
        addition = str(street2 or "").strip().rstrip(",")
        if (
            primary
            and addition
            and not cls._contains_house_number(primary)
            and cls._looks_like_numeric_address_addition(addition)
        ):
            return " ".join(part for part in (primary, addition) if part).strip(), ""
        return primary, addition

    @classmethod
    def _address_field(cls, *sources: object, keys: tuple[str, ...]) -> str:
        for source in sources:
            if not isinstance(source, dict):
                continue
            for key in keys:
                raw_value = source.get(key)
                if key in {"addressLine1", "addressLine", "streetAddress", "street", "address"}:
                    text = cls._street_line_from_value(raw_value)
                else:
                    text = cls._extract_text(raw_value)
                if text:
                    return text
        return ""

    @classmethod
    def _shipping_address_parts_from_order(cls, order: dict[str, Any]) -> dict[str, str]:
        if not isinstance(order, dict):
            return {}
        buyer = _dict_or_empty(order.get("buyerInfo"))
        shipping = _dict_or_empty(order.get("shippingInfo"))
        shipping_address = _dict_or_empty(shipping.get("shippingAddress"))
        shipment_details = _dict_or_empty(shipping.get("shipmentDetails"))
        destination = _dict_or_empty(shipping.get("shippingDestination"))
        destination_address = _dict_or_empty(destination.get("address"))
        destination_contact = _dict_or_empty(destination.get("contactDetails"))
        logistics_destination = cls._nested_dict(
            order, "shippingInfo", "logistics", "shippingDestination"
        )
        logistics_address = _dict_or_empty(logistics_destination.get("address"))
        logistics_contact = _dict_or_empty(logistics_destination.get("contactDetails"))
        address_node = cls._first_address_node(order)

        first = cls._address_field(
            shipment_details,
            destination_contact,
            logistics_contact,
            shipping_address,
            buyer,
            shipping,
            keys=("firstName", "givenName", "firstname", "givenname", "surename", "name"),
        )
        last = cls._address_field(
            shipment_details,
            destination_contact,
            logistics_contact,
            shipping_address,
            buyer,
            shipping,
            keys=("lastName", "familyName", "familyname", "surname", "lastname"),
        )
        company = cls._address_field(
            shipment_details,
            destination_contact,
            logistics_contact,
            shipping_address,
            shipping,
            keys=("company", "companyName", "businessName", "addressName"),
        )
        person_name = " ".join(part for part in (first, last) if part).strip()
        if not person_name:
            person_name = cls._norm_text(buyer.get("firstName"))
            fallback_last = cls._norm_text(buyer.get("lastName"))
            if fallback_last and fallback_last not in person_name:
                person_name = " ".join(
                    part for part in (person_name, fallback_last) if part
                ).strip()
        if company and person_name and company.casefold() == person_name.casefold():
            company = ""
        name = company or person_name

        street1 = cls._address_field(
            destination_address,
            logistics_address,
            address_node,
            destination,
            logistics_destination,
            shipping,
            keys=("addressLine1", "addressLine", "streetAddress", "street", "address"),
        )
        house = cls._address_field(
            destination_address,
            logistics_address,
            address_node,
            destination,
            logistics_destination,
            shipping,
            keys=("houseNumber", "streetNumber", "addressNumber"),
        )
        if house and house not in street1:
            street1 = " ".join(part for part in (street1, house) if part).strip()
        street2 = cls._address_field(
            destination_address,
            logistics_address,
            address_node,
            destination,
            logistics_destination,
            shipping,
            keys=("addressLine2", "addressAddition", "addressDetail"),
        )
        street1, street2 = cls._merge_street_with_addition(street1, street2)
        postal_code = cls._address_field(
            destination_address,
            logistics_address,
            address_node,
            destination,
            logistics_destination,
            shipping,
            keys=("postalCode", "zipCode", "zip"),
        )
        city = cls._address_field(
            destination_address,
            logistics_address,
            address_node,
            destination,
            logistics_destination,
            shipping,
            keys=("city", "town", "region", "locality"),
        )
        country = cls._resolve_country_name(
            cls._address_field(
                destination_address,
                logistics_address,
                address_node,
                destination,
                logistics_destination,
                shipping,
                keys=(
                    "countryFullname",
                    "country",
                    "countryName",
                    "countryCode",
                    "isoCountry",
                    "addressCountry",
                ),
            )
        )
        return {
            "name": name,
            "company": company,
            "person_name": person_name,
            "street1": street1,
            "street2": street2,
            "postal_code": postal_code,
            "city": city,
            "country": country,
        }

    @staticmethod
    def _has_usable_address_location(parts: dict[str, str]) -> bool:
        street = str(parts.get("street1") or parts.get("street2") or "").strip()
        postal_or_city = str(parts.get("postal_code") or parts.get("city") or "").strip()
        return bool(street or postal_or_city)

    @staticmethod
    def _has_complete_address_location(parts: dict[str, str]) -> bool:
        return all(
            str(parts.get(field) or "").strip()
            for field in ("street1", "postal_code", "city", "country")
        )

    @classmethod
    def _shipping_address_is_name_only(cls, order: dict[str, Any]) -> bool:
        shipping = order.get("shippingInfo") if isinstance(order, dict) else {}
        if not isinstance(shipping, dict) or not shipping:
            return False
        parts = cls._shipping_address_parts_from_order(order)
        if not parts or cls._has_usable_address_location(parts):
            return False
        return bool(
            str(parts.get("name") or parts.get("company") or parts.get("person_name") or "").strip()
        )

    @classmethod
    def _billing_address_parts_from_order(cls, order: dict[str, Any]) -> dict[str, str]:
        if not isinstance(order, dict):
            return {}
        billing = _dict_or_empty(order.get("billingInfo"))
        details = _dict_or_empty(billing.get("contactDetails"))
        address = _dict_or_empty(billing.get("address"))
        first = cls._address_field(details, keys=("firstName", "givenName", "surename"))
        last = cls._address_field(details, keys=("lastName", "familyName", "familyname"))
        company = cls._address_field(
            details, billing, keys=("company", "companyName", "businessName")
        )
        person_name = " ".join(part for part in (first, last) if part).strip()
        name = company or person_name
        street1 = cls._address_field(
            address, keys=("addressLine1", "addressLine", "streetAddress", "street", "address")
        )
        street2 = cls._address_field(
            address, keys=("addressLine2", "addressAddition", "addressDetail")
        )
        street1, street2 = cls._merge_street_with_addition(street1, street2)
        postal_code = cls._address_field(address, keys=("postalCode", "zipCode", "zip"))
        city = cls._address_field(address, keys=("city", "town", "region", "locality"))
        country = cls._resolve_country_name(
            cls._address_field(
                address,
                keys=(
                    "countryFullname",
                    "country",
                    "countryName",
                    "countryCode",
                    "isoCountry",
                    "addressCountry",
                ),
            )
        )
        return {
            "name": name,
            "company": company,
            "person_name": person_name,
            "street1": street1,
            "street2": street2,
            "postal_code": postal_code,
            "city": city,
            "country": country,
        }

    def _get_order_by_id(self, order_id: str) -> dict[str, Any]:
        try:
            resp = self._orders_http_client().get(
                f"{self._orders_base}/orders/{order_id}",
                headers=self._headers(),
            )
            resp.raise_for_status()
            payload = resp.json()
            return payload.get("order") or payload or {}
        except httpx.HTTPError as exc:
            logger.warning("WixOrdersClient GET order/%s failed: %s", order_id, exc)
            return {}

    def _search_order_by_field(self, field: str, value: str) -> dict[str, Any]:
        body = {
            "search": {
                "filter": {str(field): {"$eq": str(value)}},
                "cursorPaging": {"limit": 25},
            }
        }
        try:
            resp = self._orders_http_client().post(
                f"{self._orders_base}/orders/search",
                headers=self._headers(),
                json=body,
            )
            resp.raise_for_status()
            payload = resp.json()
            orders = payload.get("orders") or []
            return self._pick_exact_order_match(str(value), orders)
        except httpx.HTTPError as exc:
            logger.warning("WixOrdersClient search %s=%s failed: %s", field, value, exc)
            return {}

    def search_exact_orders(self, number: str) -> list[dict[str, Any]]:
        """Strict, uncached CoPilot lookup, including every cursor page."""
        if not re.fullmatch(r"[0-9]{4,12}", number) or not self.has_credentials():
            raise ValueError("Invalid order search or missing Wix credentials")
        orders: dict[str, dict[str, Any]] = {}
        seen_cursors: set[str] = set()
        cursor = ""
        for _ in range(25):
            paging: dict[str, Any] = {"limit": 25}
            search: dict[str, Any] = {"cursorPaging": paging}
            if cursor:
                paging["cursor"] = cursor
            else:
                search["filter"] = {"number": {"$eq": number}}
            response = self._orders_http_client().post(
                f"{self._orders_base}/orders/search", headers=self._headers(), json={"search": search}
            )
            response.raise_for_status()
            payload = response.json()
            rows = payload.get("orders") if isinstance(payload, dict) else None
            metadata = payload.get("metadata") if isinstance(payload, dict) else None
            if not isinstance(rows, list) or not isinstance(metadata, dict):
                raise RuntimeError("Invalid Wix order search response")
            if metadata.get("count", len(rows)) != len(rows):
                raise RuntimeError("Inconsistent Wix order page")
            for row in rows:
                if not isinstance(row, dict) or not row.get("id") or str(row.get("number")) != number:
                    raise RuntimeError("Unexpected Wix order identity")
                order_id = str(row["id"])
                if order_id in orders:
                    raise RuntimeError("Duplicate Wix order identity across pages")
                orders[order_id] = row
            next_cursor = _dict_or_empty(metadata.get("cursors")).get("next")
            if not next_cursor:
                if metadata.get("hasNext") is True or (len(rows) >= 25 and metadata.get("hasNext") is not False):
                    raise RuntimeError("Missing Wix order continuation cursor")
                return list(orders.values())
            if not isinstance(next_cursor, str) or next_cursor in seen_cursors or not rows:
                raise RuntimeError("Invalid Wix order continuation cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        raise RuntimeError("Wix order search page budget exceeded")

    @staticmethod
    def _normalize_order_number(value: str) -> str:
        text = str(value or "").strip()
        digits = "".join(ch for ch in text if ch.isdigit())
        return digits if digits else text.casefold()

    @classmethod
    def _pick_exact_order_match(cls, requested_number: str, orders: list[Any]) -> dict[str, Any]:
        if not isinstance(orders, list):
            return {}
        requested_norm = cls._normalize_order_number(requested_number)
        if not requested_norm:
            return {}
        for raw in orders:
            if not isinstance(raw, dict):
                continue
            candidate_norm = cls._normalize_order_number(str(raw.get("number") or ""))
            if candidate_norm and candidate_norm == requested_norm:
                return raw
        return {}

    def _cache_scope(self) -> tuple[str, str]:
        try:
            site_id = self._site_id()
            account_id = self._account_id()
        except Exception:  # noqa: BLE001 - cache must never break API access.
            return "", ""
        return str(site_id or "").strip(), str(account_id or "").strip()

    def _cached_order(self, reference: str) -> dict[str, Any] | None:
        cache = getattr(self, "_order_cache", None)
        if cache is None:
            return None
        site_id, account_id = self._cache_scope()
        if not site_id:
            return None
        cached = cache.get_order(site_id=site_id, account_id=account_id, reference=reference)
        if cached is None:
            return None
        logger.debug(
            "Wix order cache hit ref=%s found=%s age_ms=%s",
            str(reference or "").strip(),
            cached.found,
            int(cached.age_seconds * 1000),
        )
        performance_metrics.increment("wix.order_cache.hit")
        # Negative markers are intentional cache hits.  They avoid repeatedly
        # asking Wix for historical sevDesk references that are known to have
        # no matching Wix order.
        return dict(cached.order) if cached.found else {}

    def _cache_order(self, reference: str, order: dict[str, Any]) -> None:
        cache = getattr(self, "_order_cache", None)
        if cache is None or not order:
            return
        site_id, account_id = self._cache_scope()
        if not site_id:
            return
        cache.put_order(site_id=site_id, account_id=account_id, reference=reference, order=order)

    def _cache_missing_order(self, reference: str) -> None:
        cache = getattr(self, "_order_cache", None)
        if cache is None:
            return
        site_id, account_id = self._cache_scope()
        if not site_id:
            return
        cache.put_missing(site_id=site_id, account_id=account_id, reference=reference)

    def _order_with_enriched_line_item_categories(
        self,
        reference: str,
        order: dict[str, Any],
        *,
        allow_network: bool = True,
    ) -> dict[str, Any]:
        raw_items = order.get("lineItems")
        if not isinstance(raw_items, list):
            raw_items = []
        if not raw_items:
            return order
        changed = False
        enriched_items: list[Any] = []
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                enriched_items.append(raw_item)
                continue
            if str(raw_item.get("xwMainCategoryLabel") or "").strip():
                enriched_items.append(raw_item)
                continue
            catalog = _dict_or_empty(raw_item.get("catalogReference"))
            product_id = str(
                catalog.get("catalogItemId")
                or catalog.get("catalogProductId")
                or catalog.get("productId")
                or ""
            ).strip()
            label = self._category_label_for_product(product_id, allow_network=allow_network)
            if label:
                item_copy = dict(raw_item)
                item_copy["xwMainCategoryLabel"] = label
                enriched_items.append(item_copy)
                changed = True
            else:
                enriched_items.append(raw_item)
        if not changed:
            return order
        order_copy = dict(order)
        order_copy["lineItems"] = enriched_items
        self._cache_order(reference, order_copy)
        return order_copy

    def _category_label_for_product(self, product_id: str, *, allow_network: bool = True) -> str:
        pid = str(product_id or "").strip()
        if not pid:
            return ""
        if pid in self._product_category_memory:
            return self._product_category_memory[pid]
        site_id, account_id = self._cache_scope()
        cache = getattr(self, "_order_cache", None)
        if cache is not None and site_id:
            cached = cache.get_product_category_label(
                site_id=site_id,
                account_id=account_id,
                product_id=pid,
            )
            if cached is not None:
                label = str(cached)
                self._product_category_memory[pid] = label
                return label
        if not allow_network:
            return ""
        label = self._fetch_category_label_for_product(pid)
        self._product_category_memory[pid] = label
        if cache is not None and site_id:
            cache.put_product_category_label(
                site_id=site_id,
                account_id=account_id,
                product_id=pid,
                category_label=label,
            )
        return label

    def _fetch_category_label_for_product(self, product_id: str) -> str:
        client = getattr(self, "_product_details_client", None)
        if client is None:
            return ""
        try:
            detail = client.get_product(product_id)
        except Exception as exc:  # noqa: BLE001 - category fallback must never break order fetch.
            logger.debug("Wix product detail lookup failed product_id=%s: %s", product_id, exc)
            return ""
        if detail is None:
            return ""
        detail_names = getattr(detail, "category_names_by_id", {}) or {}
        category_ids = list(getattr(detail, "category_ids", []) or [])
        for category_id in category_ids:
            cid = str(category_id or "").strip()
            if cid not in _MAIN_CATEGORY_IDS:
                continue
            name = str(detail_names.get(cid) or self._category_names().get(cid) or "").strip()
            return name or cid
        return ""

    def _category_names(self) -> dict[str, str]:
        if self._category_names_memory is not None:
            return self._category_names_memory
        client = getattr(self, "_product_details_client", None)
        if client is None:
            self._category_names_memory = {}
            return self._category_names_memory
        try:
            self._category_names_memory = client.query_category_names()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Wix category-name lookup failed: %s", exc)
            self._category_names_memory = {}
        return self._category_names_memory

    def get_cached_order_summary(self, reference: str) -> dict[str, str] | None:
        """Return a normalized order summary from the persistent cache only.

        ``None`` means no cache entry exists.  An empty dict means the
        reference is cached as missing and must not trigger a Wix lookup.
        """
        ref = str(reference or "").strip()
        if not ref:
            return None
        cached = self._cached_order(ref)
        if cached is None:
            return None
        if not cached:
            return {}
        return self._summary_from_order(cached)

    def get_cached_order_line_items(self, reference: str) -> list[WixOrderItem] | None:
        """Return normalized line items from the persistent cache only.

        ``None`` means no cache entry exists.  An empty list can mean either a
        cached missing order or a cached order without line items.
        """
        ref = str(reference or "").strip()
        if not ref:
            return None
        cached = self._cached_order(ref)
        if cached is None:
            return None
        if not cached:
            return []
        if not isinstance(cached.get("lineItems"), list):
            return None
        cached = self._order_with_enriched_line_item_categories(
            ref,
            cached,
            allow_network=False,
        )
        raw_items = cached.get("lineItems")
        if not isinstance(raw_items, list):
            return None
        return [
            _parse_order_line_item(
                item,
                weight_unit=cached.get("weightUnit") or "KG",
                currency=cached.get("currency") or "EUR",
            )
            for item in raw_items
            if isinstance(item, dict)
        ]

    def get_cached_plc_order_context(self, reference: str) -> dict[str, object] | None:
        """Return the complete PLC popup context from one cache snapshot only.

        ``None`` means that the snapshot is absent or incomplete and a regular
        Wix lookup is needed. An empty/missing order marker is a valid cached
        result and deliberately does not trigger another request.
        """
        ref = str(reference or "").strip()
        if not ref:
            return None
        cached = self._cached_order(ref)
        if cached is None:
            return None
        if not cached:
            return {"meta": {}, "shipping": {}, "items": []}
        if not isinstance(cached.get("lineItems"), list):
            return None
        if self._shipping_address_is_name_only(cached):
            return None
        cached = self._order_with_enriched_line_item_categories(
            ref,
            cached,
            allow_network=False,
        )
        raw_items = cached.get("lineItems") or []
        return {
            "meta": self._summary_from_order(cached),
            "shipping": self._plc_shipping_context_from_order(cached),
            "items": [
                _parse_order_line_item(
                    item,
                    weight_unit=cached.get("weightUnit") or "KG",
                    currency=cached.get("currency") or "EUR",
                )
                for item in raw_items
                if isinstance(item, dict)
            ],
        }

    def get_cached_reference_digital_only(self, reference: str) -> bool | None:
        """Return cached digital-only classification without calling Wix.

        ``None`` means no usable cache entry exists yet.  Missing orders and
        cached orders without line items also stay unknown because treating them
        as physical would make the Rechnungen overview look complete too early.
        """
        ref = str(reference or "").strip()
        if not ref:
            return None
        cached = self._cached_order(ref)
        if not cached:
            return None
        cached_items = cached.get("lineItems")
        raw_items = [item for item in cached_items if isinstance(item, dict)] if isinstance(cached_items, list) else []
        if not raw_items:
            return None
        return self.order_is_digital_only(cached)

    def get_cached_order_buyer_note(self, reference: str) -> str | None:
        """Return the cached Wix buyer note without calling Wix."""
        ref = str(reference or "").strip()
        if not ref:
            return None
        cached = self._cached_order(ref)
        if not cached:
            return None
        return str(cached.get("buyerNote") or cached.get("buyerNotes") or "").strip()

    def _resolve_order(
        self,
        reference: str,
        *,
        use_cache: bool = True,
        cancel_token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        ref = str(reference or "").strip()
        if not ref or not self.has_credentials():
            return {}
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if use_cache:
            cached = self._cached_order(ref)
            if cached is not None:
                return cached
        return self._resolve_order_single_flight(
            ref, use_cache=use_cache, cancel_token=cancel_token
        )

    def _resolve_order_single_flight(
        self,
        ref: str,
        *,
        use_cache: bool,
        cancel_token: CancellationToken | None,
    ) -> dict[str, Any]:
        """Share one cold resolve per reference without sharing cancellation.

        A cancelled UI consumer may stop waiting, but must not cancel the
        upstream request another selected row or background task is using.
        """
        key = (ref, use_cache)
        with self._inflight_orders_lock:
            flight = self._inflight_orders.get(key)
            if flight is None:
                flight = _InFlightOrder(done=Event())
                self._inflight_orders[key] = flight
                leader = True
                performance_metrics.increment("wix.singleflight.started")
            else:
                leader = False
                performance_metrics.increment("wix.singleflight.joined")
        if not leader:
            while not flight.done.wait(0.05):
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            return dict(flight.result or {})

        try:
            # Do not pass a consumer's cancellation token into shared work.
            result = self._resolve_order_upstream(ref, use_cache=use_cache)
            flight.result = dict(result)
            return result
        finally:
            flight.done.set()
            with self._inflight_orders_lock:
                self._inflight_orders.pop(key, None)

    def _resolve_order_upstream(self, ref: str, *, use_cache: bool) -> dict[str, Any]:
        if self._looks_like_uuid(ref):
            order_by_id = self._get_order_by_id(ref)
            if order_by_id:
                # Persist the usable raw snapshot before optional category I/O.
                self._cache_order(ref, order_by_id)
                order_by_id = self._order_with_enriched_line_item_categories(ref, order_by_id)
                self._cache_order(ref, order_by_id)
                return order_by_id
        order = self._search_order_by_field("number", ref)
        if not order and not ref.startswith("00"):
            digits = "".join(c for c in ref if c.isdigit())
            if digits and digits != ref:
                order = self._search_order_by_field("number", digits)
        if order:
            # A second consumer can now use the raw order while enrichment
            # performs optional product/category lookups.
            self._cache_order(ref, order)
            order = self._order_with_enriched_line_item_categories(ref, order)
            self._cache_order(ref, order)
        elif use_cache:
            self._cache_missing_order(ref)
        return order

    @staticmethod
    def line_item_is_digital(raw: dict[str, Any]) -> bool:
        return _line_item_is_digital(raw)

    @classmethod
    def order_is_digital_only(cls, order: dict[str, Any]) -> bool:
        raw_items = order.get("lineItems")
        if not isinstance(raw_items, list) or not raw_items or not all(
            isinstance(item, dict) for item in raw_items
        ):
            return False
        return cls.order_requires_manual_license(order) or all(
            cls.line_item_is_digital(item) for item in raw_items
        )

    def is_reference_digital_only(self, reference: str, *, use_cache: bool = True) -> bool:
        return self.order_is_digital_only(self._resolve_order(reference, use_cache=use_cache))

    @staticmethod
    def line_item_is_paylink_custom(raw: dict[str, Any]) -> bool:
        if raw.get("customLineItem") is True:
            return True
        item_type = _dict_or_empty(raw.get("itemType"))
        custom = str(item_type.get("custom") or "").strip().upper()
        return custom in {"PAYLINK_ITEM", "XW_LICENSED_SHEET_MUSIC"}

    def is_reference_manual_digital_license(
        self, reference: str, *, use_cache: bool = True
    ) -> bool:
        """Backward-compatible broad classifier used by older callers."""
        order = self._resolve_order(reference, use_cache=use_cache)
        if not order:
            return False
        raw_items = order.get("lineItems")
        if not isinstance(raw_items, list):
            raw_items = []
        valid_items = [item for item in raw_items if isinstance(item, dict)]
        if not valid_items or not all(self.line_item_is_digital(item) for item in valid_items):
            return False
        return any(self.line_item_is_paylink_custom(item) for item in valid_items)

    def is_reference_manual_licensed_delivery(
        self, reference: str, *, use_cache: bool = True
    ) -> bool:
        """Recognize both non-shippable paylinks and the old unreleased cart.

        The legacy page adds XW-010 plus XW-033 as physical catalog items.
        Only an exclusive cart of these two SKUs is a manual digital order;
        a mixed cart must never silently lose its physical shipping lines.
        """
        return self.order_requires_manual_license(self._resolve_order(reference, use_cache=use_cache))

    @staticmethod
    def order_requires_manual_license(order: dict[str, Any]) -> bool:
        raw_items = order.get("lineItems")
        if not isinstance(raw_items, list) or not raw_items or not all(
            isinstance(item, dict) for item in raw_items
        ):
            return False
        items = [_parse_order_line_item(item) for item in raw_items]
        handling = [
            item.sku.strip().upper() == "XW-033"
            or (item.sku.strip().upper() != "XW-010" and item.name.strip().casefold() == "digital delivery handling")
            for item in items
        ]
        if not any(handling) or all(handling):
            return False
        if all(item.is_digital for item in items) and any(item.is_paylink_custom for item in items):
            return True
        return all(
            marker or item.sku.strip().upper() == "XW-010"
            for item, marker in zip(items, handling, strict=True)
        )

    def is_reference_mixed_legacy_license(self, reference: str) -> bool:
        """The old cart can mix physical purchases with digital unreleased scores."""
        order = self._resolve_order(reference)
        raw_items = order.get("lineItems") or []
        items = [_parse_order_line_item(item) for item in raw_items if isinstance(item, dict)]
        skus = {item.sku.strip().upper() for item in items}
        return (
            {"XW-010", "XW-033"}.issubset(skus)
            and not self.order_requires_manual_license(order)
        )

    def fulfillment_status(self, reference: str) -> str:
        order = self._resolve_order(reference, use_cache=False)
        return (
            str(order.get("fulfillmentStatus") or "").strip().upper()
            if isinstance(order, dict)
            else ""
        )

    def _resolve_order_id(self, reference: str) -> str:
        order = self._resolve_order(reference)
        return str(order.get("id") or "").strip()

    def resolve_order(self, reference: str) -> dict[str, Any]:
        """Resolve an order by order number/reference or UUID."""
        return self._resolve_order(reference)

    @staticmethod
    def _norm_text(value: object) -> str:
        return str(value or "").strip()

    @classmethod
    def shipping_address_lines_from_order(cls, order: dict[str, Any]) -> list[str]:
        parts = cls._shipping_address_parts_from_order(order)
        if not parts or not cls._has_usable_address_location(parts):
            return []
        name = parts.get("name", "")
        company = parts.get("company", "")
        person_name = parts.get("person_name", "")
        name_lines = [
            line for line in (company, person_name if person_name != company else "") if line
        ]
        if not name_lines and name:
            name_lines = [name]
        street1 = parts.get("street1", "")
        street2 = parts.get("street2", "")
        postal_code = parts.get("postal_code", "")
        city = parts.get("city", "")
        country = country_label_for_address(parts.get("country", ""))
        city_line = " ".join(part for part in (postal_code, city) if part)

        return [line for line in (*name_lines, street1, street2, city_line, country) if line]

    @classmethod
    def billing_address_lines_from_order(cls, order: dict[str, Any]) -> list[str]:
        parts = cls._billing_address_parts_from_order(order)
        if not parts:
            return []
        name = parts.get("name", "")
        street = parts.get("street1", "")
        street2 = parts.get("street2", "")
        postal_code = parts.get("postal_code", "")
        city = parts.get("city", "")
        country = country_label_for_address(parts.get("country", ""))
        city_line = " ".join(part for part in (postal_code, city) if part)

        return [line for line in (name, street, street2, city_line, country) if line]

    @classmethod
    def _same_address_recipient(
        cls, billing_parts: dict[str, str], shipping_parts: dict[str, str]
    ) -> bool:
        billing_company = cls._customer_match_text(billing_parts.get("company"))
        shipping_company = cls._customer_match_text(shipping_parts.get("company"))
        billing_person = cls._customer_match_text(billing_parts.get("person_name"))
        shipping_person = cls._customer_match_text(shipping_parts.get("person_name"))
        if not billing_company and not billing_person:
            return False
        if billing_company and billing_company != shipping_company:
            return False
        if billing_person and billing_person != shipping_person:
            return False
        return True

    @classmethod
    def invoice_address_lines_from_order(cls, order: dict[str, Any]) -> list[str]:
        """Return a safe invoice address, with a narrow current-order fallback."""
        billing_parts = cls._billing_address_parts_from_order(order)
        if cls._has_complete_address_location(billing_parts):
            return cls.billing_address_lines_from_order(order)

        shipping_parts = cls._shipping_address_parts_from_order(order)
        billing_country = cls._customer_match_text(billing_parts.get("country"))
        shipping_country = cls._customer_match_text(shipping_parts.get("country"))
        can_use_shipping_location = (
            cls._has_complete_address_location(shipping_parts)
            and cls._same_address_recipient(billing_parts, shipping_parts)
            and bool(billing_country)
            and billing_country == shipping_country
        )
        if not can_use_shipping_location:
            return cls.billing_address_lines_from_order(order)

        name = billing_parts.get("name") or shipping_parts.get("name", "")
        street1 = shipping_parts.get("street1", "")
        street2 = shipping_parts.get("street2", "")
        postal_code = shipping_parts.get("postal_code", "")
        city = shipping_parts.get("city", "")
        country = country_label_for_address(shipping_parts.get("country", ""))
        city_line = " ".join(part for part in (postal_code, city) if part)
        return [line for line in (name, street1, street2, city_line, country) if line]

    @classmethod
    def best_address_lines_from_order(cls, order: dict[str, Any]) -> list[str]:
        shipping_lines = cls.shipping_address_lines_from_order(order)
        if shipping_lines:
            return shipping_lines
        return cls.billing_address_lines_from_order(order)

    def resolve_order_address_lines(self, reference: str) -> list[str]:
        order = self._resolve_order(reference)
        if not order:
            return []
        lines = self.best_address_lines_from_order(order)
        if lines:
            return lines
        if self._shipping_address_is_name_only(order):
            refreshed = self._resolve_order(reference, use_cache=False)
            return self.best_address_lines_from_order(refreshed)
        return []

    @staticmethod
    def _customer_match_text(value: object) -> str:
        text = (
            unicodedata.normalize("NFKD", str(value or ""))
            .encode("ascii", "ignore")
            .decode("ascii")
        )
        text = re.sub(r"\b(?:dr|prof|mag|dipl|ing|herr|frau)\.?\b", " ", text, flags=re.IGNORECASE)
        return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))

    @classmethod
    def _order_customer_names(cls, order: dict[str, Any]) -> set[str]:
        buyer = cls._nested_dict(order, "buyerInfo")
        billing = cls._billing_address_parts_from_order(order)
        shipping = cls._shipping_address_parts_from_order(order)
        buyer_name = " ".join(
            part
            for part in (
                cls._norm_text(buyer.get("firstName")),
                cls._norm_text(buyer.get("lastName")),
            )
            if part
        )
        values = {
            buyer_name,
            billing.get("name", ""),
            shipping.get("name", ""),
            shipping.get("person_name", ""),
            shipping.get("company", ""),
        }
        return {normalized for value in values if (normalized := cls._customer_match_text(value))}

    @classmethod
    def _order_customer_emails(cls, order: dict[str, Any]) -> set[str]:
        buyer = cls._nested_dict(order, "buyerInfo")
        shipping = cls._nested_dict(order, "shippingInfo")
        destination = cls._nested_dict(order, "shippingInfo", "shippingDestination")
        logistics_destination = cls._nested_dict(
            order, "shippingInfo", "logistics", "shippingDestination"
        )
        contacts = [
            buyer,
            destination.get("contactDetails"),
            logistics_destination.get("contactDetails"),
            shipping.get("shipmentDetails"),
        ]
        return {
            email
            for node in contacts
            if isinstance(node, dict)
            for email in [
                str(node.get("email") or node.get("emailAddress") or "").strip().casefold()
            ]
            if email
        }

    @classmethod
    def _order_matches_customer(
        cls, order: dict[str, Any], *, customer_name: str, email: str
    ) -> bool:
        wanted_email = str(email or "").strip().casefold()
        if wanted_email and wanted_email in cls._order_customer_emails(order):
            return True
        wanted_name = cls._customer_match_text(customer_name)
        if not wanted_name:
            return False
        wanted_tokens = set(wanted_name.split())
        for candidate in cls._order_customer_names(order):
            candidate_tokens = set(candidate.split())
            if wanted_name == candidate or (
                len(wanted_tokens) >= 2 and wanted_tokens <= candidate_tokens
            ):
                return True
        return False

    def _search_orders(
        self, field: str | None = None, value: str = "", *, limit: int = 100,
        after: datetime.datetime | None = None,
    ) -> list[dict[str, Any]]:
        search: dict[str, Any] = {
            "sort": [{"fieldName": "createdDate", "order": "ASC" if after is not None else "DESC"}],
            "cursorPaging": {"limit": max(1, min(int(limit), 100))},
        }
        if field and value:
            search["filter"] = {field: {"$eq": value}}
        if after is not None:
            timestamp = after.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
            search["filter"] = {"$and": [search["filter"], {"createdDate": {"$gt": timestamp}}]}
        try:
            with httpx.Client(timeout=_TIMEOUT) as client:
                resp = client.post(
                    f"{self._orders_base}/orders/search",
                    headers=self._headers(),
                    json={"search": search},
                )
                resp.raise_for_status()
                payload = resp.json()
        except httpx.HTTPError as exc:
            logger.warning("WixOrdersClient customer order search failed: %s", exc)
            return []
        orders = payload.get("orders") if isinstance(payload, dict) else None
        return (
            [item for item in orders if isinstance(item, dict)] if isinstance(orders, list) else []
        )

    def find_recent_orders_by_contact_or_email(
        self,
        *,
        contact_id: str = "",
        email: str = "",
        since: datetime.datetime | None = None,
        exclude_order_id: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Find a customer's orders created after *since* (Lieferkorrektur 20-day trigger, spec §5).

        A known contact ID is authoritative. A bounded search starts with the
        earliest approved physical order and rechecks the returned buyer locally.
        """
        if not self.has_credentials():
            return []
        orders: list[dict[str, Any]] = []
        cid = str(contact_id or "").strip()
        mail = str(email or "").strip()
        if not cid and not mail:
            return []
        if since is not None and since.tzinfo is None:
            since = since.replace(tzinfo=datetime.timezone.utc)
        field = "buyerInfo.contactId" if cid else "buyerInfo.email"
        if since is not None:
            orders = self._search_orders(field, cid or mail, limit=limit, after=since)
        else:
            orders = self._search_orders(field, cid or mail, limit=limit)

        exclude_id = str(exclude_order_id or "").strip()
        results: list[dict[str, Any]] = []
        for order in orders:
            order_id = str(order.get("id") or "").strip()
            if not order_id or order_id == exclude_id:
                continue
            if since is not None:
                buyer = _dict_or_empty(order.get("buyerInfo"))
                if cid and str(buyer.get("contactId") or "").strip() != cid:
                    continue
                if not cid and str(buyer.get("email") or "").strip().casefold() != mail.casefold():
                    continue
                if str(order.get("status") or "").upper() != "APPROVED" or self.order_is_digital_only(order):
                    continue
                if not str(order.get("number") or "").strip() or not order.get("lineItems"):
                    continue
                created = self._parse_wix_datetime(order.get("createdDate"))
                if created is None or created <= since:
                    continue
            results.append(order)
        return results

    @staticmethod
    def _parse_wix_datetime(value: object) -> datetime.datetime | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return parsed

    def resolve_latest_shipping_address(
        self,
        *,
        reference: str = "",
        customer_name: str = "",
        email: str = "",
    ) -> dict[str, object]:
        """Resolve the latest *shipping* address, using persistent cache first."""
        if not self.has_credentials():
            return {}
        ref = str(reference or "").strip()
        if ref:
            cached = self._cached_order(ref)
            if cached:
                lines = self.shipping_address_lines_from_order(cached)
                if lines:
                    return {
                        "address_lines": lines,
                        "order_number": str(cached.get("number") or ref),
                        "source": "wix-cache",
                    }
            order = self._resolve_order(ref)
            lines = self.shipping_address_lines_from_order(order)
            if lines:
                return {
                    "address_lines": lines,
                    "order_number": str(order.get("number") or ref),
                    "source": "wix-order",
                }

        if not customer_name.strip() and not email.strip():
            return {}

        cache = getattr(self, "_order_cache", None)
        site_id, account_id = self._cache_scope()
        cached_orders = (
            cache.get_recent_orders(site_id=site_id, account_id=account_id)
            if cache is not None and site_id
            else []
        )
        cached_orders.sort(
            key=lambda item: str(item.get("createdDate") or item.get("purchasedDate") or ""),
            reverse=True,
        )
        for order in cached_orders:
            if self._order_matches_customer(order, customer_name=customer_name, email=email):
                lines = self.shipping_address_lines_from_order(order)
                if lines:
                    return {
                        "address_lines": lines,
                        "order_number": str(order.get("number") or ""),
                        "source": "wix-customer-cache",
                    }

        searches: list[tuple[str | None, str, int]] = []
        if email:
            searches.append(("buyerInfo.email", email.strip(), 25))
        normalized_name = self._customer_match_text(customer_name)
        if normalized_name:
            searches.append(
                ("billingInfo.contactDetails.lastName", normalized_name.split()[-1], 25)
            )
        searches.append((None, "", 100))
        seen: set[str] = set()
        for field, value, limit in searches:
            for order in self._search_orders(field, value, limit=limit):
                order_id = str(order.get("id") or order.get("number") or "").strip()
                if order_id in seen:
                    continue
                seen.add(order_id)
                self._cache_order(str(order.get("number") or order_id), order)
                if not self._order_matches_customer(
                    order, customer_name=customer_name, email=email
                ):
                    continue
                lines = self.shipping_address_lines_from_order(order)
                if lines:
                    return {
                        "address_lines": lines,
                        "order_number": str(order.get("number") or ""),
                        "source": "wix-customer",
                    }
        return {}

    @classmethod
    def _summary_from_order(cls, order: dict[str, Any]) -> dict[str, str]:
        buyer = _dict_or_empty(order.get("buyerInfo"))
        first = cls._norm_text(buyer.get("firstName"))
        last = cls._norm_text(buyer.get("lastName"))
        buyer_name = " ".join(part for part in (first, last) if part).strip()
        email = cls._norm_text(buyer.get("email"))

        shipping_lines = cls.best_address_lines_from_order(order)
        shipping_parts = cls._shipping_address_parts_from_order(order)
        billing_lines = cls.billing_address_lines_from_order(order)
        billing_parts = cls._billing_address_parts_from_order(order)
        shipping_country_code = cls._address_field(
            cls._nested_dict(order, "shippingInfo", "logistics", "shippingDestination", "address"),
            cls._nested_dict(order, "shippingInfo", "shippingDestination", "address"),
            cls._nested_dict(order, "shippingInfo", "shippingAddress"),
            keys=("countryCode", "country", "isoCountry"),
        ).upper()
        billing_country_code = cls._address_field(
            cls._nested_dict(order, "billingInfo", "address"),
            keys=("countryCode", "country", "isoCountry"),
        ).upper()
        # Billing data identifies the purchaser most reliably.  Preserve both
        # a company and its named contact for licences, rather than discarding
        # one of them when Wix provides both fields.
        company = str(
            billing_parts.get("company") or shipping_parts.get("company") or ""
        ).strip()
        person_name = str(
            billing_parts.get("person_name")
            or shipping_parts.get("person_name")
            or buyer_name
            or ""
        ).strip()
        if company and person_name and company.casefold() != person_name.casefold():
            full_name = f"{company} / {person_name}"
        else:
            full_name = company or person_name or str(shipping_parts.get("name") or "").strip()

        return {
            "wix_order_id": cls._norm_text(order.get("id")),
            "wix_order_number": cls._norm_text(order.get("number")),
            "wix_customer_name": full_name,
            "wix_customer_company": company,
            "wix_customer_person_name": person_name,
            "wix_customer_email": email,
            "wix_order_status": cls._norm_text(order.get("status")),
            "wix_payment_status": cls._norm_text(order.get("paymentStatus")),
            "wix_fulfillment_status": cls._norm_text(order.get("fulfillmentStatus")),
            "wix_shipping_name": shipping_parts.get("person_name", ""),
            "wix_shipping_street": shipping_parts.get("street1", ""),
            "wix_shipping_street2": shipping_parts.get("street2", ""),
            "wix_shipping_zip": shipping_parts.get("postal_code", ""),
            "wix_shipping_city": shipping_parts.get("city", ""),
            "wix_shipping_country": shipping_parts.get("country", ""),
            "wix_shipping_country_code": shipping_country_code,
            "wix_shipping_address": "\n".join(shipping_lines),
            "wix_billing_street": billing_parts.get("street1", ""),
            "wix_billing_street2": billing_parts.get("street2", ""),
            "wix_billing_zip": billing_parts.get("postal_code", ""),
            "wix_billing_city": billing_parts.get("city", ""),
            "wix_billing_country": billing_parts.get("country", ""),
            "wix_billing_country_code": billing_country_code,
            "wix_billing_address": "\n".join(billing_lines),
            "wix_buyer_note": cls._norm_text(order.get("buyerNote") or order.get("buyerNotes")),
        }

    def resolve_order_summary(
        self,
        reference: str,
        *,
        cancel_token: CancellationToken | None = None,
        use_cache: bool = True,
    ) -> dict[str, str]:
        """Return normalized customer/order fields used by the details panel."""
        started = time.perf_counter()
        order = self._resolve_order(reference, use_cache=use_cache, cancel_token=cancel_token)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.debug(
            "Wix metric summary_ms=%s ref=%s found=%s",
            elapsed_ms,
            str(reference or "").strip(),
            bool(order),
        )
        if not order:
            return {}
        if use_cache and self._shipping_address_is_name_only(order):
            refreshed = self._resolve_order(reference, use_cache=False, cancel_token=cancel_token)
            if refreshed:
                order = refreshed
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        return self._summary_from_order(order)

    def resolve_plc_shipping_context(self, reference: str) -> dict[str, str]:
        """Return normalized address contact fields needed by the PLC dialog.

        The regular invoice detail summary intentionally stays compact. PLC
        customs validation additionally needs recipient email/phone, so this
        method exposes them only in the short-lived dialog context.
        """
        order = self._resolve_order(reference)
        if not order:
            return {}
        return self._plc_shipping_context_from_order(order)

    def _plc_shipping_context_from_order(self, order: dict[str, Any]) -> dict[str, str]:
        """Normalize PLC contact fields from an already available order."""
        parts = self._shipping_address_parts_from_order(order)
        shipping = _dict_or_empty(order.get("shippingInfo"))
        logistics = _dict_or_empty(shipping.get("logistics"))
        direct_destination = shipping.get("shippingDestination")
        logistics_destination = logistics.get("shippingDestination")
        destination = (
            direct_destination
            if isinstance(direct_destination, dict)
            else logistics_destination
            if isinstance(logistics_destination, dict)
            else {}
        )
        contact = (
            destination.get("contactDetails")
            if isinstance(destination.get("contactDetails"), dict)
            else {}
        )
        shipment_details = (
            shipping.get("shipmentDetails")
            if isinstance(shipping.get("shipmentDetails"), dict)
            else {}
        )
        buyer = order.get("buyerInfo") if isinstance(order.get("buyerInfo"), dict) else {}

        email = self._address_field(
            contact,
            shipment_details,
            buyer,
            logistics,
            shipping,
            keys=("email", "emailAddress"),
        )
        phone = self._address_field(
            contact,
            shipment_details,
            buyer,
            logistics,
            shipping,
            keys=("phone", "phoneNumber", "phoneNumber1", "mobile", "mobilePhone"),
        )
        return {
            **parts,
            "email": email,
            "phone": phone,
            "order_number": self._norm_text(order.get("number")),
        }

    def resolve_order_dashboard_url(self, reference: str) -> str:
        """Return Wix dashboard URL for an order reference (number or UUID)."""
        ref = str(reference or "").strip()
        site_id = self._site_id().strip()
        if not ref or not site_id or not self.has_credentials():
            return ""
        for attempt in range(3):
            # An explicit click must be able to recover from a cached miss.
            order = self._resolve_order(ref, use_cache=(attempt == 0))
            order_id = str(order.get("id") or "").strip()
            if order_id:
                return f"https://manage.wix.com/dashboard/{site_id}/ecom-platform/order-details/{order_id}"
            if attempt < 2:
                time.sleep(0.25)
        logger.info("Wix dashboard: no matching order for ref=%s after 3 attempts", ref)
        return ""

    def verified_order_dashboard_url(self, order_id: str) -> str:
        """Build the dashboard URL from an ID already returned by a successful search."""
        site_id = self._site_id().strip()
        if not site_id or not order_id:
            return ""
        return f"https://manage.wix.com/dashboard/{quote(site_id, safe='')}/ecom-platform/order-details/{quote(order_id, safe='')}"

    def list_fulfillments(self, reference: str) -> list[dict[str, Any]]:
        order_id = self._resolve_order_id(reference)
        if not order_id or not self.has_credentials():
            return []
        try:
            return self.read_order_fulfillments(order_id)
        except (httpx.HTTPError, ValueError, RuntimeError):
            logger.warning("WixOrdersClient list fulfillments failed")
            return []

    def read_order_fulfillments(self, order_id: str) -> list[dict[str, Any]]:
        """Read an already verified ID. Provider failure remains distinguishable from an empty list."""
        if not order_id or not self.has_credentials():
            raise ValueError("Missing order ID or Wix credentials")
        response = self._orders_http_client().get(
            f"{self._orders_base}/fulfillments/orders/{quote(order_id, safe='')}", headers=self._headers()
        )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict):
            nested = payload.get("orderWithFulfillments")
            if isinstance(nested, dict):
                if nested.get("orderId") != order_id:
                    raise RuntimeError("Unexpected Wix fulfillment order identity")
                payload = nested.get("fulfillments")
            else:
                payload = payload.get("fulfillments")
        if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
            raise RuntimeError("Invalid Wix fulfillment response")
        return payload

    def fetch_order_payment_details(self, order_id: str) -> dict[str, Any]:
        real_id = str(order_id or "").strip()
        if not real_id or not self.has_credentials():
            return {}
        with httpx.Client(timeout=_TIMEOUT) as client:
            try:
                resp = client.get(
                    f"{self._orders_base}/payments/orders/{real_id}",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                payload = resp.json() if resp.content else {}
            except httpx.HTTPError as exc:
                logger.warning(
                    "WixOrdersClient payment details order_id=%s failed: %s", real_id, exc
                )
                return {}
        if not isinstance(payload, dict):
            return {}
        order_transactions = payload.get("orderTransactions")
        if isinstance(order_transactions, list):
            sources = [item for item in order_transactions if isinstance(item, dict)]
        elif isinstance(order_transactions, dict):
            sources = [order_transactions]
        else:
            sources = [payload]
        if not sources:
            return {}

        provider_ids: list[str] = []
        primary_provider_id = ""
        provider_hint = ""
        payment_status = ""
        payment_created = ""
        payment_updated = ""
        amount = ""
        payments_to_read: list[dict[str, Any]] = []
        for source in sources:
            for key in (
                "paymentProviderTransactionId",
                "paymentGatewayTransactionId",
                "externalTransactionId",
            ):
                candidate = str(source.get(key) or payload.get(key) or "").strip()
                if candidate:
                    provider_ids.append(candidate)
                    if not primary_provider_id:
                        primary_provider_id = candidate
            if not provider_hint:
                provider_hint = str(
                    source.get("paymentProvider")
                    or source.get("provider")
                    or payload.get("paymentProvider")
                    or payload.get("provider")
                    or ""
                ).strip()
            if not payment_status:
                payment_status = str(
                    source.get("paymentStatus") or payload.get("paymentStatus") or ""
                ).strip()
            if not payment_created:
                payment_created = str(
                    source.get("paymentCreatedDate") or payload.get("paymentCreatedDate") or ""
                ).strip()
            if not payment_updated:
                payment_updated = str(
                    source.get("paymentUpdatedDate") or payload.get("paymentUpdatedDate") or ""
                ).strip()
            if not amount:
                amount = str(source.get("amount") or payload.get("amount") or "").strip()
            payments = source.get("payments")
            if isinstance(payments, list):
                payments_to_read.extend(
                    payment for payment in payments if isinstance(payment, dict)
                )

        # Wix currently returns the actual provider as
        # regularPaymentDetails.paymentProvider (for example "Stripe").  Older
        # payloads used provider, so accept both.  Prefer an approved payment
        # when an order contains multiple attempts.
        payments_to_read.sort(
            key=lambda payment: (
                str(payment.get("status") or "").strip().upper() not in {"APPROVED", "PAID"}
            )
        )
        for payment in payments_to_read:
            if not isinstance(payment, dict):
                continue
            regular = _dict_or_empty(payment.get("regularPaymentDetails"))
            for key in ("providerTransactionId", "gatewayTransactionId", "paymentOrderId"):
                candidate = str(regular.get(key) or payment.get(key) or "").strip()
                if candidate:
                    provider_ids.append(candidate)
                    if not primary_provider_id:
                        primary_provider_id = candidate
            if not provider_hint:
                provider_hint = str(
                    regular.get("paymentProvider")
                    or payment.get("paymentProvider")
                    or payment.get("provider")
                    or regular.get("provider")
                    or regular.get("paymentMethodId")
                    or regular.get("paymentMethod")
                    or ""
                ).strip()
            if not payment_status:
                payment_status = str(payment.get("status") or regular.get("status") or "").strip()
            if not payment_created:
                payment_created = str(
                    payment.get("createdDate") or payment.get("createdAt") or ""
                ).strip()
            if not payment_updated:
                payment_updated = str(
                    payment.get("updatedDate") or payment.get("updatedAt") or ""
                ).strip()
            amount_obj = _dict_or_empty(payment.get("amount"))
            if not amount:
                amount = str(
                    amount_obj.get("amount")
                    or amount_obj.get("value")
                    or source.get("amount")
                    or ""
                ).strip()

        unique_provider_ids: list[str] = []
        for candidate in provider_ids:
            if candidate and candidate not in unique_provider_ids:
                unique_provider_ids.append(candidate)
        if not primary_provider_id and unique_provider_ids:
            primary_provider_id = unique_provider_ids[0]
        return {
            "paymentStatus": payment_status,
            "provider": provider_hint,
            "providerTransactionId": primary_provider_id,
            "providerTransactionIds": unique_provider_ids,
            "paymentCreatedDate": payment_created,
            "paymentUpdatedDate": payment_updated,
            "amount": amount,
        }

    def get_fulfillable_items(self, reference: str) -> list[dict[str, Any]]:
        started = time.perf_counter()
        order_id = self._resolve_order_id(reference)
        if not order_id or not self.has_credentials():
            return []
        with httpx.Client(timeout=_TIMEOUT) as client:
            try:
                resp = client.get(
                    f"{self._orders_base}/fulfillments/orders/{order_id}/fulfillable-items",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                payload = resp.json()
                if isinstance(payload, dict):
                    data = payload.get("fulfillableLineItems")
                    if isinstance(data, list):
                        elapsed_ms = int((time.perf_counter() - started) * 1000)
                        logger.debug(
                            "Wix metric fulfillable_items_ms=%s ref=%s items=%s",
                            elapsed_ms,
                            str(reference or "").strip(),
                            len(data),
                        )
                        return [item for item in data if isinstance(item, dict)]
                if isinstance(payload, list):
                    elapsed_ms = int((time.perf_counter() - started) * 1000)
                    logger.debug(
                        "Wix metric fulfillable_items_ms=%s ref=%s items=%s",
                        elapsed_ms,
                        str(reference or "").strip(),
                        len(payload),
                    )
                    return [item for item in payload if isinstance(item, dict)]
                return []
            except httpx.HTTPError as exc:
                response = getattr(exc, "response", None)
                if getattr(response, "status_code", None) == 404:
                    logger.debug(
                        "WixOrdersClient fulfillable items unavailable ref=%s status=404",
                        str(reference or "").strip(),
                    )
                else:
                    logger.warning("WixOrdersClient get fulfillable items failed: %s", exc)
                return []

    def physical_fulfillment_line_items(self, reference: str) -> list[dict[str, object]]:
        order = self._resolve_order(reference)
        return self._physical_fulfillment_line_items_from_order(order)

    @classmethod
    def _physical_fulfillment_line_items_from_order(
        cls, order: dict[str, Any]
    ) -> list[dict[str, object]]:
        raw_items = order.get("lineItems")
        if not isinstance(raw_items, list):
            raw_items = []
        items: list[dict[str, object]] = []
        for raw in raw_items:
            if not isinstance(raw, dict) or cls.line_item_is_digital(raw):
                continue
            item_id = str(raw.get("id") or raw.get("lineItemId") or "").strip()
            if not item_id:
                continue
            quantity_raw = raw.get("quantity") or raw.get("qty") or 1
            try:
                quantity = int(float(str(quantity_raw)))
            except (TypeError, ValueError):
                quantity = 1
            if quantity <= 0:
                continue
            items.append({"id": item_id, "quantity": quantity})
        return items

    def create_fulfillment(
        self,
        reference: str,
        line_items: list[dict[str, Any]],
        *,
        notify_customer: bool = False,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        order_id = self._resolve_order_id(reference)
        items = [item for item in line_items if isinstance(item, dict)]
        if not order_id or not items or not self.has_credentials():
            return {}
        payload: dict[str, Any] = {
            "fulfillment": {
                "lineItems": items,
            },
            "notifyCustomer": bool(notify_customer),
        }
        with httpx.Client(timeout=_TIMEOUT) as client:
            try:
                resp = client.post(
                    f"{self._orders_base}/fulfillments/orders/{order_id}/create-fulfillment",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                logger.debug(
                    "Wix metric create_fulfillment_ms=%s ref=%s lines=%s",
                    elapsed_ms,
                    str(reference or "").strip(),
                    len(items),
                )
                return resp.json() if resp.content else {"created": True}
            except httpx.HTTPError as exc:
                response = getattr(exc, "response", None)
                if getattr(response, "status_code", None) == 409:
                    logger.info(
                        "WixOrdersClient create fulfillment already exists ref=%s", reference
                    )
                    return {"already_exists": True}
                logger.warning("WixOrdersClient create fulfillment failed: %s", exc)
                return {}

    def get_order_refundability(self, order_id: str) -> dict[str, Any]:
        real_id = str(order_id or "").strip()
        if not real_id or not self.has_credentials():
            return {}
        body = {"orderId": real_id}
        with httpx.Client(timeout=_TIMEOUT) as client:
            try:
                resp = client.post(
                    f"{self._orders_base}/order-billing/get-order-refundability",
                    headers=self._headers(),
                    json=body,
                )
                resp.raise_for_status()
                return resp.json() if resp.content else {}
            except httpx.HTTPError as exc:
                logger.warning(
                    "WixOrdersClient refundability order_id=%s failed: %s",
                    real_id,
                    exc,
                )
                return {}

    def refund_order_payments(
        self,
        order_id: str,
        payment_refunds: list[dict[str, Any]],
        *,
        send_customer_email: bool = True,
        customer_reason: str = "",
    ) -> dict[str, Any]:
        real_id = str(order_id or "").strip()
        refunds = [entry for entry in payment_refunds if isinstance(entry, dict)]
        if not real_id or not refunds or not self.has_credentials():
            return {}

        body: dict[str, Any] = {
            "orderId": real_id,
            "paymentRefunds": refunds,
            "sideEffects": {
                "notifications": {
                    "sendCustomerEmail": bool(send_customer_email),
                },
            },
        }
        if customer_reason.strip():
            body["customerReason"] = customer_reason.strip()

        with httpx.Client(timeout=_TIMEOUT) as client:
            try:
                resp = client.post(
                    f"{self._orders_base}/order-billing/refund-payments",
                    headers=self._headers(),
                    json=body,
                )
                resp.raise_for_status()
                return resp.json() if resp.content else {}
            except httpx.HTTPError as exc:
                logger.warning(
                    "WixOrdersClient refund payments order_id=%s failed: %s", real_id, exc
                )
                return {}

    def refund_full_order(
        self,
        reference: str,
        *,
        send_customer_email: bool = True,
        customer_reason: str = "",
    ) -> dict[str, Any]:
        """Refund all currently refundable payments for an order reference."""
        order = self._resolve_order(reference)
        order_id = str(order.get("id") or "").strip()
        if not order_id:
            return {}

        refundability = self.get_order_refundability(order_id)
        payments = refundability.get("payments")
        if not isinstance(payments, list):
            payments = []

        payment_refunds: list[dict[str, Any]] = []
        for entry in payments:
            if not isinstance(entry, dict) or not entry.get("refundable"):
                continue
            payment = entry.get("payment")
            if not isinstance(payment, dict):
                continue
            payment_id = str(payment.get("paymentId") or "").strip()
            amount_obj = entry.get("availableRefundAmount")
            if not isinstance(amount_obj, dict):
                continue
            amount = str(amount_obj.get("amount") or "").strip()
            if not payment_id or not amount:
                continue
            payment_refunds.append(
                {
                    "paymentId": payment_id,
                    "amount": {"amount": amount},
                }
            )

        if not payment_refunds:
            return {}

        return self.refund_order_payments(
            order_id,
            payment_refunds,
            send_customer_email=send_customer_email,
            customer_reason=customer_reason,
        )

    @staticmethod
    def _looks_like_uuid(value: str) -> bool:
        parts = value.split("-")
        return len(parts) == 5 and len(value) == 36

    def fetch_order_line_items(
        self,
        reference: str,
        *,
        cancel_token: CancellationToken | None = None,
    ) -> list[WixOrderItem]:
        """Resolve a sevDesk order reference to Wix line items.

        *reference* can be a Wix order number (digits) or order UUID.
        Returns an empty list when credentials are missing or order not found.
        """
        started = time.perf_counter()
        ref = str(reference or "").strip()
        if not ref or not self.has_credentials():
            return []

        order = self._resolve_order(ref, cancel_token=cancel_token)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if order and not isinstance(order.get("lineItems"), list):
            order = self._resolve_order(ref, use_cache=False, cancel_token=cancel_token)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        if not order:
            logger.debug("WixOrdersClient: no order found for reference=%r", ref)
            return []

        raw_items = order.get("lineItems") or []
        items: list[WixOrderItem] = []
        for item in raw_items:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if isinstance(item, dict):
                items.append(
                    _parse_order_line_item(
                        item,
                        weight_unit=order.get("weightUnit") or "KG",
                        currency=order.get("currency") or "EUR",
                    )
                )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.debug(
            "Wix metric line_items_ms=%s ref=%s items=%s",
            elapsed_ms,
            ref,
            len(items),
        )
        return items
