"""Wix Product Details client — version-aware field updates.

Autodetects whether the connected site uses CATALOG_V1 (Stores v1 product API)
or the newer v3 catalog, then routes each write to the correct endpoint with
the correct payload shape.

v3 differences vs v1
---------------------
- Every PATCH requires the current ``revision`` string (optimistic concurrency).
- Bulk property updates: ``POST /stores/v3/products/bulkUpdateProperty``.
- Bulk percentage adjustments: ``POST /stores/v3/products/bulkAdjustProperty``.

v1 differences
--------------
- PATCH does NOT need ``revision``.
- Bulk operations are done as individual PATCH calls (no dedicated bulk endpoint).
- Field names differ in some cases (e.g. ``compareAtPrice`` vs ``salePrice``).
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from enum import Enum
from threading import RLock
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict

from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.resumable_upload import SINGLE_UPLOAD_BYTES, MAX_SALES_UPLOAD_BYTES, upload_tus
from xw_office.services.wix.catalog_reads import V3_DETAIL_FIELDS, query_cursor_rows, variant_identity

if TYPE_CHECKING:
    from xw_office.services.secrets.service import SecretService

logger = logging.getLogger(__name__)

_TIMEOUT = 20.0
_RETRY_ATTEMPTS = 3
_RETRY_BACKOFF_SEC = 0.4
_BULK_CHUNK = 100  # max products per bulk request


def _dict_or_empty(value: object) -> dict[str, Any]:
    """Normalize an optional Wix object field before reading nested values."""
    return value if isinstance(value, dict) else {}


def _raw_fetch_failure(
    statuses: list[int], failures: list[str], invalid_response: bool
) -> dict[str, object]:
    if any(status in {401, 403} for status in statuses):
        return {
            "state": "permission_denied",
            "status_codes": sorted(set(statuses)),
            "error": "Wix hat den Produktabruf wegen fehlender Berechtigung abgelehnt.",
        }
    if statuses and not failures and not invalid_response and all(status in {404, 410} for status in statuses):
        return {
            "state": "not_found",
            "status_codes": sorted(set(statuses)),
            "error": "Wix hat unter dieser Produkt-ID kein Produkt gefunden.",
        }
    if any(status >= 500 or status == 429 for status in statuses) or failures:
        return {
            "state": "temporary_error",
            "status_codes": sorted(set(statuses)),
            "error": "Wix war beim Produktabruf voruebergehend nicht erreichbar.",
        }
    if invalid_response:
        return {
            "state": "invalid_response",
            "status_codes": sorted(set(statuses)),
            "error": "Wix hat geantwortet, aber keine gueltigen Produktdaten geliefert.",
        }
    return {
        "state": "api_error",
        "status_codes": sorted(set(statuses)),
        "error": "Der Wix-Produktabruf ist fehlgeschlagen.",
    }


def _api_product_id(value: str) -> str:
    """Return the GUID expected by Wix Stores API endpoints.

    Wix exports and historic Product-Hub mappings commonly use ``product_<guid>``
    while the V1/V3 REST endpoints accept only the GUID.  Keep the mapping's original
    external ID for provenance; normalize only at the HTTP boundary.
    """
    return canonical_wix_id(value)

# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


class CatalogVersion(str, Enum):
    """Detected catalog version for the connected Wix site."""

    V3 = "v3"
    V1 = "v1"
    UNKNOWN = "unknown"


class WixProductCreateError(RuntimeError):
    """A user-facing, version-aware Wix create failure."""

    def __init__(self, message: str, *, status_code: int | None = None, catalog_version: CatalogVersion = CatalogVersion.UNKNOWN) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.catalog_version = catalog_version


@dataclass(frozen=True)
class ProductFieldUpdate:
    """One field/value pair to be written to a product."""

    product_id: str
    field: str
    value: Any  # str, float, bool, list — depends on field
    wix_id: str = ""  # alias; ignored, product_id is authoritative


@dataclass
class UpdateResult:
    """Outcome of a single or bulk update run."""

    requested: int = 0
    succeeded: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    catalog_version: str = ""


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


def _parse_detail(raw: dict[str, Any]) -> WixProductDetail:
    """Parse a raw Wix product dict into WixProductDetail."""
    pid = str(raw.get("id") or "")
    revision = str(raw.get("revision") or raw.get("_revision") or "")
    name = str(raw.get("name") or "")
    sku = ""
    price: float | None = None
    compare_at_price: float | None = None
    cost: float | None = None
    weight: float | None = None

    # v3 layout
    variants = raw.get("variants") or raw.get("variantsInfo", {}).get("variants") or []
    if isinstance(variants, list) and variants and isinstance(variants[0], dict):
        v = variants[0]
        sku = str(v.get("sku") or "")
        pd = v.get("priceData") or {}
        if isinstance(pd, dict):
            try:
                price = float(pd.get("price") or 0)
            except (TypeError, ValueError):
                pass
            try:
                compare_at_price = float(pd.get("compareAtPrice") or 0) or None
            except (TypeError, ValueError):
                pass

    # v1 layout fallback
    if not sku:
        sku = str(raw.get("sku") or "")
    if price is None:
        try:
            price = float(raw.get("price") or raw.get("priceGross") or 0)
        except (TypeError, ValueError):
            price = None

    # cost / weight — v3 top-level or v1 top-level
    for key in ("cost", "cost_of_goods"):
        val = raw.get(key)
        if val is not None:
            try:
                cost = float(val)
            except (TypeError, ValueError):
                pass
            break
    for key in ("weight", "shippingWeight"):
        val = raw.get(key)
        if val is not None:
            try:
                weight = float(val)
            except (TypeError, ValueError):
                pass
            break

    visible = bool(raw.get("visible", True))
    description = str(raw.get("description") or raw.get("plainDescription") or "")

    raw_brand = raw.get("brand")
    brand_name = ""
    brand_id = ""
    if isinstance(raw_brand, str):
        brand_name = raw_brand.strip()
    elif isinstance(raw_brand, dict):
        brand_name = str(raw_brand.get("name") or "").strip()
        brand_id = str(raw_brand.get("id") or "").strip()
    if not brand_name:
        brand_name = str(raw.get("brandName") or "").strip()

    ribbon_raw = raw.get("ribbon") or raw.get("ribbonText") or ""
    ribbon = str(ribbon_raw).strip() if isinstance(ribbon_raw, str) else ""

    # stock / inventory
    qty = 0
    inv = raw.get("stock") or raw.get("inventoryItem") or {}
    if isinstance(inv, dict):
        try:
            qty = int(inv.get("quantity") or inv.get("totalQuantity") or 0)
        except (TypeError, ValueError):
            pass

    # categories
    raw_cats = raw.get("categories") or raw.get("categoryIds") or raw.get("collectionIds") or []
    category_ids: list[str] = []
    category_names_by_id: dict[str, str] = {}
    if isinstance(raw_cats, list):
        for cat in raw_cats:
            if isinstance(cat, str) and cat.strip():
                category_ids.append(cat.strip())
            elif isinstance(cat, dict):
                cid = str(cat.get("id") or cat.get("categoryId") or "").strip()
                if cid:
                    category_ids.append(cid)
                    category_name = str(
                        cat.get("name")
                        or cat.get("displayName")
                        or cat.get("label")
                        or cat.get("title")
                        or ""
                    ).strip()
                    if category_name:
                        category_names_by_id[cid] = category_name
    main_category_id = str(raw.get("mainCategoryId") or raw.get("main_category_id") or "").strip()
    if main_category_id and main_category_id not in category_ids:
        category_ids.insert(0, main_category_id)
    main_category_raw = raw.get("mainCategory")
    if isinstance(main_category_raw, dict):
        cid = str(main_category_raw.get("id") or main_category_raw.get("categoryId") or main_category_id or "").strip()
        category_name = str(
            main_category_raw.get("name")
            or main_category_raw.get("displayName")
            or main_category_raw.get("label")
            or main_category_raw.get("title")
            or ""
        ).strip()
        if cid and cid not in category_ids:
            category_ids.insert(0, cid)
        if cid and category_name:
            category_names_by_id[cid] = category_name

    return WixProductDetail(
        id=pid,
        revision=revision,
        name=name,
        sku=sku,
        price=price if price else None,
        compare_at_price=compare_at_price,
        cost=cost,
        weight=weight,
        visible=visible,
        description=description,
        brand_name=brand_name,
        brand_id=brand_id,
        ribbon=ribbon,
        inventory_quantity=qty,
        category_ids=category_ids,
        category_names_by_id=category_names_by_id,
    )


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class WixProductDetailsClient:
    """Catalog-version-aware client for reading and updating individual product fields.

    Usage::

        client = WixProductDetailsClient(secret_service=secret_svc)
        # Version is probed lazily on the first write call:
        result = client.update_product_price("abc123", price=19.99)
    """

    _V3_BASE = "https://www.wixapis.com/stores/v3"
    _V1_BASE = "https://www.wixapis.com/stores/v1"

    def __init__(
        self,
        *,
        secret_service: "SecretService | None" = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._secrets = secret_service
        self._detected_version: CatalogVersion | None = None
        self._http_client = http_client
        self._owns_http_client = http_client is None
        self._http_client_lock = RLock()
        self._last_raw_fetch_failure: dict[str, object] | None = None

    def _client(self) -> httpx.Client:
        """Return the reusable connection pool for product/category requests."""
        with self._http_client_lock:
            if self._http_client is None:
                self._http_client = httpx.Client(timeout=_TIMEOUT)
            return self._http_client

    def close(self) -> None:
        """Close the owned pool during application shutdown."""
        with self._http_client_lock:
            client = self._http_client
            self._http_client = None
        if client is not None and self._owns_http_client:
            client.close()

    # ------------------------------------------------------------------
    # Credentials
    # ------------------------------------------------------------------

    def _api_key(self) -> str:
        return (self._secrets.get_secret("WIX_API_KEY") if self._secrets else "") or ""

    def _site_id(self) -> str:
        return (self._secrets.get_secret("WIX_SITE_ID") if self._secrets else "") or ""

    def _account_id(self) -> str:
        return (self._secrets.get_secret("WIX_ACCOUNT_ID") if self._secrets else "") or ""

    def has_credentials(self) -> bool:
        return bool(self._api_key() and self._site_id())

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": self._api_key(),
            "wix-site-id": self._site_id(),
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------
    # Version detection
    # ------------------------------------------------------------------

    def detect_catalog_version(self, *, force: bool = False) -> CatalogVersion:
        """Probe the site to determine whether it uses CATALOG_V1 or v3.

        Result is cached after the first successful probe.
        Pass ``force=True`` to re-probe.
        """
        if self._detected_version is not None and not force:
            return self._detected_version

        if not self.has_credentials():
            self._detected_version = CatalogVersion.UNKNOWN
            return self._detected_version

        headers = self._headers()
        # A minimal v3 query — if we get HTTP 428 ("wrong catalog version"),
        # the site is on CATALOG_V1.
        probe_url = f"{self._V3_BASE}/catalog/products/query"
        probe_body: dict[str, Any] = {"query": {"paging": {"limit": 1}}}
        try:
            resp = self._client().post(probe_url, headers=headers, json=probe_body)
            if resp.status_code == 428:
                # Wix returns 428 with "CATALOG_V1" when the site uses the old catalog
                self._detected_version = CatalogVersion.V1
            elif resp.status_code < 400:
                self._detected_version = CatalogVersion.V3
            elif resp.status_code in (401, 403):
                self._detected_version = CatalogVersion.UNKNOWN
            else:
                # Other v3-style paths
                alt_url = f"{self._V3_BASE}/products/query"
                resp2 = self._client().post(alt_url, headers=headers, json=probe_body)
                if resp2.status_code == 428:
                    self._detected_version = CatalogVersion.V1
                elif resp2.status_code < 400:
                    self._detected_version = CatalogVersion.V3
                else:
                    self._detected_version = CatalogVersion.UNKNOWN
        except Exception as exc:  # noqa: BLE001
            logger.warning("WixProductDetailsClient: version probe failed: %s", exc)
            self._detected_version = CatalogVersion.UNKNOWN

        logger.info("WixProductDetailsClient: detected catalog version = %s", self._detected_version.value)
        return self._detected_version

    # ------------------------------------------------------------------
    # Read: get product detail
    # ------------------------------------------------------------------

    def get_store_locale(self) -> tuple[str, str]:
        """Read signing-site currency and locale weight unit without guessing."""
        if not self.has_credentials():
            raise RuntimeError("Wix credentials missing")
        response = self._do_request("GET", "https://www.wixapis.com/ecom/v1/ecommerce-settings?fields=BUSINESS_LOCALE",
                                    headers=self._headers())
        locale = _dict_or_empty(_dict_or_empty(response.get("ecommerceSettings")).get("businessLocale"))
        currency, unit = locale.get("currency"), locale.get("weightUnit")
        if response.get("errors") or not isinstance(currency, str) or not currency:
            raise RuntimeError("Wix business locale currency unavailable")
        return currency, unit if unit in {"KG", "LB"} else ""

    def create_product(
        self,
        *,
        name: str,
        sku: str,
        product_type: str,
        price: str,
        brand_name: str = "",
        weight: float | None = None,
        digital_file_id: str | None = None,
    ) -> tuple[str, CatalogVersion]:
        """Create a hidden product using the connected site's catalog version.

        Wix requires different request shapes for Catalog V1 and V3.  V1 only
        supports physical products through this API, so digital products fail
        with an explicit explanation instead of a generic server error.
        """
        if not self.has_credentials():
            raise WixProductCreateError("Wix-Zugangsdaten fehlen.")
        clean_name = str(name or "").strip()
        clean_sku = str(sku or "").strip()
        if not clean_name or not clean_sku or not str(price or "").strip():
            raise WixProductCreateError("Name, SKU und Verkaufspreis sind fuer Wix erforderlich.")

        version = self.detect_catalog_version()
        if version == CatalogVersion.UNKNOWN:
            raise WixProductCreateError(
                "Die Wix-Katalogversion konnte nicht ermittelt werden. Bitte API-Key, Site-ID und Berechtigungen prüfen.",
                catalog_version=version,
            )
        if version == CatalogVersion.V1 and str(product_type).strip().casefold() == "digital":
            raise WixProductCreateError(
                "Diese Wix-Site verwendet Catalog V1. Dort können Produkte über die API nur als physisch angelegt werden.",
                catalog_version=version,
            )

        try:
            amount = float(price)
        except (TypeError, ValueError) as exc:
            raise WixProductCreateError(
                f"Der Verkaufspreis „{price}“ ist kein gültiger Betrag.", catalog_version=version
            ) from exc

        if not math.isfinite(amount) or amount < 0 or len(clean_name) > 80 or len(clean_sku) > 40 or len(brand_name.strip()) > 50:
            raise WixProductCreateError("Invalid Wix product fields", catalog_version=version)
        if weight is not None and (not math.isfinite(weight) or weight < 0 or product_type.casefold() != "physical"):
            raise WixProductCreateError("Invalid Wix shipping weight", catalog_version=version)

        if product_type.casefold() == "digital" and not digital_file_id:
            raise WixProductCreateError("Wix V3 requires a verified private sales PDF before creation.", catalog_version=version)
        if digital_file_id and product_type.casefold() != "digital":
            raise WixProductCreateError("A physical product cannot have a digital sales file.", catalog_version=version)
        if version == CatalogVersion.V3:
            payload: dict[str, Any] = {
                "product": {
                    "name": clean_name,
                    "productType": "DIGITAL" if str(product_type).strip().casefold() == "digital" else "PHYSICAL",
                    "visible": False,
                    "variantsInfo": {
                        "variants": [
                            {
                                "sku": clean_sku, "visible": False,
                                "price": {"actualPrice": {"amount": str(price)}},
                            }
                        ]
                    },
                }
            }
            variant = payload["product"]["variantsInfo"]["variants"][0]
            if payload["product"]["productType"] == "PHYSICAL":
                payload["product"]["physicalProperties"] = {}
                variant["physicalProperties"] = {"weight": weight} if weight is not None else {}
            else:
                variant["digitalProperties"] = {"digitalFile": {"id": digital_file_id}}
            if brand_name.strip():
                payload["product"]["brand"] = {"name": brand_name.strip()}
            url = f"{self._V3_BASE}/products"
        else:
            payload = {
                "product": {
                    "name": clean_name,
                    "productType": "physical",
                    "sku": clean_sku,
                    "manageVariants": False,
                    "visible": False,
                    "priceData": {"price": amount},
                }
            }
            if brand_name.strip():
                payload["product"]["brand"] = brand_name.strip()
            if weight is not None:
                payload["product"]["weight"] = weight
            url = f"{self._V1_BASE}/products"

        try:
            data = self._do_request("POST", url, headers=self._headers(), json_body=payload, retry=False)
        except httpx.HTTPStatusError as exc:
            response = exc.response
            detail = ""
            try:
                raw = response.json()
                if isinstance(raw, dict):
                    detail = str(raw.get("message") or raw.get("error") or raw.get("details") or "")
            except ValueError:
                detail = response.text[:500]
            suffix = f" – {detail}" if detail else ""
            raise WixProductCreateError(
                f"Wix Catalog {version.value.upper()} hat die Anlage abgelehnt (HTTP {response.status_code}){suffix}",
                status_code=response.status_code,
                catalog_version=version,
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise WixProductCreateError(
                f"Wix Catalog {version.value.upper()} konnte nicht erreicht werden: {exc}",
                catalog_version=version,
            ) from exc

        product = data.get("product") if isinstance(data, dict) else None
        product = product if isinstance(product, dict) else data
        external_id = str(product.get("id") or product.get("_id") or "").strip() if isinstance(product, dict) else ""
        if not external_id:
            raise WixProductCreateError(
                f"Wix Catalog {version.value.upper()} antwortete ohne Produkt-ID.", catalog_version=version
            )
        return external_id, version

    def get_product(self, product_id: str) -> WixProductDetail | None:
        """Fetch full product details for one product by ID."""
        pid = _api_product_id(product_id)
        if not pid or not self.has_credentials():
            return None

        version = self.detect_catalog_version()
        urls = self._get_endpoint_candidates(pid, version)
        headers = self._headers()

        client = self._client()
        for url in urls:
            try:
                resp = client.get(url, headers=headers)
                if resp.status_code < 400:
                    raw = resp.json() if resp.content else {}
                    product_raw = raw.get("product") or raw
                    if isinstance(product_raw, dict) and product_raw.get("id"):
                        return _parse_detail(product_raw)
            except Exception as exc:  # noqa: BLE001
                logger.debug("WixProductDetailsClient.get_product %s failed at %s: %s", pid, url, exc)

        logger.warning("WixProductDetailsClient: could not fetch product %s", pid)
        return None

    def get_product_revision(self, product_id: str) -> str:
        """Return the current revision string for a product (needed for v3 updates)."""
        detail = self.get_product(product_id)
        return detail.revision if detail is not None else ""

    def search_catalog_products(self, query: str) -> list[dict[str, Any]]:
        """Search Wix's own catalogue independently of local product mappings."""
        if not self.has_credentials():
            raise RuntimeError("Wix credentials missing")
        response = self._do_request(
            "POST", f"{self._V3_BASE}/products/search", headers=self._headers(), retry=False,
            json_body={"search": {"search": {"expression": query,
                "fields": ["name", "variantsInfo.variants.sku"], "fuzzy": False},
                "cursorPaging": {"limit": 12}}},
        )
        rows = response.get("products") if isinstance(response, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise RuntimeError("Invalid Wix catalogue search response")
        return rows

    def get_product_raw(self, product_id: str) -> dict[str, Any] | None:
        """Fetch the full, unparsed product payload.

        ``get_product``/``WixProductDetail`` intentionally drop fields (media, full
        variant list) that field-update callers never needed. The Product Hub importer
        (PR03) needs the raw payload for media provenance (Wix's first media item is the
        cover, see docs/product_hub/), so this is a read-only, additive sibling method —
        it does not change ``get_product``'s behavior or its callers.
        """
        pid = _api_product_id(product_id)
        self._last_raw_fetch_failure = None
        if not pid:
            self._last_raw_fetch_failure = {
                "state": "invalid_mapping",
                "error": "Die gespeicherte Wix-Produkt-ID ist leer oder ungueltig.",
            }
            return None
        if not self.has_credentials():
            self._last_raw_fetch_failure = {
                "state": "configuration_error",
                "error": "Wix-Zugangsdaten sind nicht vollstaendig konfiguriert.",
            }
            return None

        version = self.detect_catalog_version()
        urls = self._get_endpoint_candidates(pid, version)
        if version == CatalogVersion.V3:
            urls = [f"{self._V3_BASE}/products/{pid}"]
        headers = self._headers()

        client = self._client()
        statuses: list[int] = []
        failures: list[str] = []
        invalid_response = False
        for url in urls:
            try:
                resp = client.get(
                    url, headers=headers,
                    params=[("fields", field) for field in V3_DETAIL_FIELDS] if version == CatalogVersion.V3 else None,
                )
                statuses.append(resp.status_code)
                if resp.status_code < 400:
                    raw = resp.json() if resp.content else {}
                    product_raw = raw.get("product") or raw
                    if isinstance(product_raw, dict) and canonical_wix_id(product_raw.get("id")) == pid:
                        return product_raw
                    invalid_response = True
            except Exception as exc:  # noqa: BLE001
                failures.append(type(exc).__name__)
                logger.debug(
                    "WixProductDetailsClient.get_product_raw %s failed at %s: %s", pid, url, exc
                )

        logger.warning("WixProductDetailsClient: could not fetch raw product %s", pid)
        self._last_raw_fetch_failure = _raw_fetch_failure(statuses, failures, invalid_response)
        return None

    def get_last_product_raw_failure(self) -> dict[str, object] | None:
        """Return a credential-free diagnostic for the latest raw-product read."""
        return dict(self._last_raw_fetch_failure) if self._last_raw_fetch_failure else None

    def query_variants_v1_strict(self, product_id: str) -> list[dict[str, Any]]:
        """Read all legacy variants using offset paging and explicit coverage."""
        pid = _api_product_id(product_id)
        if not pid or not self.has_credentials():
            raise RuntimeError("Wix V1 variant identity or credentials missing")
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        total: int | None = None
        for _ in range(11):
            offset = len(rows)
            data = self._do_request("POST", f"https://www.wixapis.com/stores-reader/v1/products/{pid}/variants/query",
                headers=self._headers(), json_body={"includeMerchantSpecificData": True, "paging": {"limit": 100, "offset": offset}})
            page, metadata, count = data.get("variants"), data.get("metadata"), data.get("totalResults")
            if not isinstance(page, list) or not isinstance(metadata, dict) or type(count) is not int or not 0 <= count <= 1000:
                raise RuntimeError("Wix V1 variant coverage unavailable")
            if total is None:
                total = count
            if total != count or metadata.get("offset") != offset or metadata.get("items") != len(page) or len(page) > 100:
                raise RuntimeError("Wix V1 variant paging inconsistent")
            for row in page:
                identity = canonical_wix_id(row.get("id")) if isinstance(row, dict) else ""
                if not identity or identity in seen:
                    raise RuntimeError("Wix V1 variant identity missing or duplicate")
                seen.add(identity)
                rows.append(row)
            if len(rows) == total:
                return rows
            if not page or len(rows) > total:
                raise RuntimeError("Wix V1 variant coverage incomplete")
        raise RuntimeError("Wix V1 variant paging limit exceeded")

    def query_variants(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]:
        """Read V3 variants by parent identity with documented cursor paging."""
        pid = _api_product_id(product_id)
        if not pid or not self.has_credentials():
            if strict:
                raise RuntimeError("Wix variant read: missing credentials or product identity")
            return []
        try:
            rows = query_cursor_rows(
                lambda body: self._client().post(
                    f"{self._V3_BASE}/products/query-variants",
                    headers=self._headers(), json=body,
                ),
                response_key="variants",
                identity=lambda row: variant_identity(row, require_parent=strict),
                query_filter={"productData.productId": {"$eq": pid}},
                fields=["CURRENCY", "WEIGHT_MEASUREMENT_UNIT_INFO", "MERCHANT_DATA"],
                strict=strict,
            )
            for row in rows:
                parent = row.get("productData")
                if isinstance(parent, dict) and canonical_wix_id(parent.get("productId")) != pid:
                    raise RuntimeError("Wix returned a variant of another product")
            return rows
        except (httpx.HTTPError, ValueError, RuntimeError):
            if strict:
                raise
            return []

    def query_inventory(self, product_id: str, *, strict: bool = False) -> list[dict[str, Any]]:
        """Read V3 inventory provenance; strict mode rejects incomplete pages."""
        pid = _api_product_id(product_id)
        if not pid or not self.has_credentials():
            if strict:
                raise RuntimeError("Wix inventory read: missing credentials or product identity")
            return []
        try:
            rows = query_cursor_rows(
                lambda body: self._client().post(
                    f"{self._V3_BASE}/inventory-items/query",
                    headers=self._headers(), json=body,
                ),
                response_key="inventoryItems",
                identity=lambda row: str(row.get("id") or ""),
                query_filter={"productId": {"$eq": pid}},
                strict=strict,
            )
            if any(
                canonical_wix_id(row.get("productId")) != pid
                for row in rows if strict or row.get("productId")
            ):
                raise RuntimeError("Wix returned inventory of another product")
            return rows
        except (httpx.HTTPError, ValueError, RuntimeError):
            if strict:
                raise
            return []

    def update_inventory_item(
        self,
        inventory_item_id: str,
        *,
        revision: str,
        quantity: int,
        reason: str = "MANUAL",
    ) -> dict[str, Any]:
        """Set one Wix Stores V3 inventory item's exact quantity.

        Wix requires the current optimistic-concurrency ``revision`` on every
        inventory update.  The caller must therefore query the item immediately
        before this call and treat a 428/409 response as a resumable conflict.
        Only the quantity and revision are sent so unrelated inventory fields are
        never overwritten.
        """
        item_id = str(inventory_item_id or "").strip()
        current_revision = str(revision or "").strip()
        if not item_id:
            raise ValueError("Wix inventory item ID fehlt")
        if not current_revision:
            raise ValueError("Wix inventory revision fehlt")
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")
        if int(quantity) < 0:
            raise ValueError("Wix inventory quantity darf nicht negativ sein")
        payload = {
            "inventoryItem": {
                "id": item_id,
                "revision": current_revision,
                "quantity": int(quantity),
            },
            "reason": str(reason or "MANUAL").strip() or "MANUAL",
        }
        data = self._do_request(
            "PATCH",
            f"{self._V3_BASE}/inventory-items/{item_id}",
            headers=self._headers(),
            json_body=payload,
        )
        result = data.get("inventoryItem") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            raise ValueError("Wix inventory update returned no inventoryItem")
        return result

    def query_category_names(self) -> dict[str, str]:
        """Return Wix category/collection display names by ID.

        Wix uses Catalog V3 categories on newer stores and Stores V1
        collections on older catalogs. The UI presents both as categories.
        """
        if not self.has_credentials():
            return {}
        headers = self._headers()
        endpoints = [
            (f"{self._V3_BASE}/catalog/categories/query", {"query": {"paging": {"limit": 100}}}),
            (f"{self._V3_BASE}/categories/query", {"query": {"paging": {"limit": 100}}}),
            (
                f"{self._V1_BASE}/collections/query",
                {"query": {}, "includeNumberOfProducts": False, "includeDescription": False},
            ),
        ]
        names: dict[str, str] = {}
        client = self._client()
        for url, body in endpoints:
            try:
                resp = client.post(url, headers=headers, json=body)
                if resp.status_code >= 400:
                    continue
                data = resp.json() if resp.content else {}
            except Exception as exc:  # noqa: BLE001 - category fallback must stay best-effort.
                logger.debug("WixProductDetailsClient category query failed at %s: %s", url, exc)
                continue
            for raw in self._extract_category_rows(data):
                cid = str(raw.get("id") or raw.get("categoryId") or "").strip()
                name = str(
                    raw.get("name")
                    or raw.get("displayName")
                    or raw.get("label")
                    or raw.get("title")
                    or ""
                ).strip()
                if cid and name:
                    names[cid] = name
            if names:
                return names
        return names

    @staticmethod
    def _extract_category_rows(data: object) -> list[dict[str, Any]]:
        if not isinstance(data, dict):
            return []
        rows: list[dict[str, Any]] = []
        for key in ("categories", "collections", "items", "results"):
            raw_rows = data.get(key)
            if isinstance(raw_rows, list):
                rows.extend(item for item in raw_rows if isinstance(item, dict))
        return rows

    # ------------------------------------------------------------------
    # Write: field-specific update methods
    # ------------------------------------------------------------------

    def update_product_price(self, product_id: str, *, price: float) -> UpdateResult:
        """Set the base price for a product."""
        return self._update_single(product_id, "price", price)

    def update_product_compare_at_price(self, product_id: str, *, compare_at_price: float | None) -> UpdateResult:
        """Set the sale/compare-at price. Pass None to clear it."""
        return self._update_single(product_id, "compareAtPrice", compare_at_price)

    def update_product_cost(self, product_id: str, *, cost: float) -> UpdateResult:
        """Set cost of goods."""
        return self._update_single(product_id, "cost", cost)

    def update_product_weight(self, product_id: str, *, weight: float) -> UpdateResult:
        """Set shipping weight."""
        return self._update_single(product_id, "weight", weight)

    def update_product_visible(self, product_id: str, *, visible: bool) -> UpdateResult:
        """Show or hide a product in the storefront."""
        return self._update_single(product_id, "visible", visible)

    def update_product_name(self, product_id: str, *, name: str) -> UpdateResult:
        """Rename a product."""
        return self._update_single(product_id, "name", str(name))

    def update_product_description(self, product_id: str, *, description: str) -> UpdateResult:
        """Replace the product description (plain HTML/text, no rich-content)."""
        return self._update_single(product_id, "description", str(description))

    def update_product_ribbon(self, product_id: str, *, ribbon: str) -> UpdateResult:
        """Set the ribbon/badge label on a product."""
        return self._update_single(product_id, "ribbon", str(ribbon))

    def update_product_brand(self, product_id: str, *, brand_name: str) -> UpdateResult:
        """Set the product brand name."""
        return self._update_single(product_id, "brand", brand_name)

    def update_variant_sku(
        self,
        product_id: str,
        *,
        choices: dict[str, str],
        sku: str,
    ) -> tuple[bool, str, CatalogVersion]:
        """Change one Catalog V1 variant SKU, identified by its option choices.

        Catalog V1 variants are updated at ``/products/{id}/variants``.  The API
        identifies an override by its complete ``choices`` object, rather than a
        parent-product PATCH.  This is especially important for products such as
        ``XW-6012`` where the parent product deliberately has no own SKU.
        """
        pid = _api_product_id(product_id)
        clean_sku = str(sku or "").strip()
        clean_choices = {
            str(key).strip(): str(value).strip()
            for key, value in choices.items()
            if str(key).strip() and str(value).strip()
        }
        if not pid:
            raise ValueError("product_id fehlt")
        if not clean_sku:
            raise ValueError("Die neue SKU darf nicht leer sein")
        if not clean_choices:
            raise ValueError("Die Wix-Variante hat keine verwertbaren Optionen")
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        version = self.detect_catalog_version()
        if version != CatalogVersion.V1:
            return (
                False,
                "Die Varianten-SKU-Aktualisierung ist für diesen Wix-Katalog nur mit Catalog V1 verfügbar.",
                version,
            )

        url = f"{self._V1_BASE}/products/{pid}/variants"
        body = {"variants": [{"choices": clean_choices, "sku": clean_sku}]}
        try:
            self._do_request("PATCH", url, headers=self._headers(), json_body=body)
            logger.info("WixProductDetailsClient v1 variant SKU updated: product %s", pid)
            return True, "", version
        except Exception as exc:  # noqa: BLE001
            logger.debug("WixProductDetailsClient v1 variant SKU PATCH failed: %s", exc)
            return False, str(exc), version

    def upload_reviewed_media(self, *, content: bytes, filename: str, mime_type: str,
                              private: bool, correlation_id: str) -> str:
        """One bounded binary upload. Never log signed URLs or forward API credentials."""
        types = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
        if (not self.has_credentials() or mime_type not in types or not content
                or len(content) > (MAX_SALES_UPLOAD_BYTES if mime_type == "application/pdf" else SINGLE_UPLOAD_BYTES) or not filename or len(filename) > 255
                or "/" in filename or "\\" in filename or not correlation_id
                or (mime_type == "application/pdf" and not private)):
            raise ValueError("Invalid reviewed media upload")
        try:
            if len(content) > SINGLE_UPLOAD_BYTES:
                result = self._do_request("POST", "https://www.wixapis.com/site-media/v1/files/generate-resumable-upload-url",
                    headers=self._headers(), json_body={"mimeType": mime_type, "fileName": filename,
                        "sizeInBytes": str(len(content)), "private": True, "uploadProtocol": "TUS"}, retry=False)
                if result.get("uploadProtocol") != "TUS" or not isinstance(result.get("uploadToken"), str):
                    raise ValueError("Wix TUS session unavailable")
                with httpx.Client(timeout=60, follow_redirects=False, trust_env=False) as client:
                    return upload_tus(client, endpoint=str(result.get("uploadUrl") or ""), token=result["uploadToken"],
                                      content=content, filename=filename, mime_type=mime_type)
            result = self._do_request("POST", "https://www.wixapis.com/site-media/v1/files/generate-upload-url",
                headers=self._headers(), json_body={"mimeType": mime_type, "fileName": filename,
                    "sizeInBytes": str(len(content)), "private": private,
                    "externalInfo": {"origin": "xw-office", "externalIds": [correlation_id]}}, retry=False)
            url = urlsplit(str(result.get("uploadUrl") or ""))
            if (url.scheme != "https" or url.hostname != "upload.wixmp.com"
                    or url.username or url.password or url.port or url.fragment):
                raise ValueError("Unexpected Wix upload host")
            with httpx.Client(timeout=60, follow_redirects=False, trust_env=False) as client:
                response = client.put(url.geturl(), headers={"Content-Type": mime_type}, content=content)
                response.raise_for_status()
                file = response.json().get("file")
            identity = file.get("id") if isinstance(file, dict) else None
            if not isinstance(identity, str) or not identity:
                raise ValueError("Wix upload identity unavailable")
            return identity
        except Exception:
            raise RuntimeError("Wix media upload outcome unconfirmed") from None

    def get_media_descriptor(self, file_id: str) -> dict[str, Any]:
        if not self.has_credentials() or not file_id:
            raise ValueError("Missing Wix media identity")
        try:
            response = self._client().get("https://www.wixapis.com/site-media/v1/files/get-file-by-id",
                headers=self._headers(), params={"fileId": file_id})
            response.raise_for_status()
            file = response.json().get("file")
            if not isinstance(file, dict) or file.get("id") != file_id:
                raise ValueError("Wix media identity mismatch")
            return file
        except Exception:
            raise RuntimeError("Wix media descriptor unavailable") from None

    def patch_reviewed_gallery(self, product_id: str, *, revision: str,
                               items: list[dict[str, Any]], options: list[dict[str, Any]] | None = None,
                               variants: list[dict[str, Any]] | None = None) -> None:
        """Replace only the reviewed gallery, with the exact Wix revision."""
        pid = _api_product_id(product_id)
        if not pid or not revision or not self.has_credentials() or len(items) > 50:
            raise ValueError("Wix gallery identity or revision missing")
        if any(not item.get("id") or set(item) - {"id", "altText"} for item in items):
            raise ValueError("Invalid reviewed gallery item")
        self._do_request("PATCH", f"{self._V3_BASE}/products/{pid}", headers=self._headers(),
            json_body={"product": {"id": pid, "revision": revision,
                "media": {"itemsInfo": {"items": items}},
                **({"options": options, "variantsInfo": {"variants": variants}} if options is not None and variants else {})}}, retry=False)

    def patch_reviewed_variant_matrix(self, product_id: str, *, revision: str,
                                      options: list[dict[str, Any]], variants: list[dict[str, Any]]) -> None:
        """One exact revision-bound V3 PATCH; inventory is never included."""
        pid = _api_product_id(product_id)
        if not pid or not revision or not self.has_credentials() or not variants:
            raise ValueError("Wix variant matrix identity or revision missing")
        self._do_request("PATCH", f"{self._V3_BASE}/products/{pid}", headers=self._headers(),
            json_body={"product": {"id": pid, "revision": revision, "options": options,
                "variantsInfo": {"variants": variants}}}, retry=False)

    def query_brands_strict(self) -> list[dict[str, Any]]:
        if not self.has_credentials():
            raise RuntimeError("Wix credentials missing")
        rows = query_cursor_rows(lambda body: self._client().post(
            f"{self._V3_BASE}/brands/query", headers=self._headers(), json=body),
            response_key="brands", identity=lambda row: canonical_wix_id(row.get("id")), limit=100)
        if any(not isinstance(row.get("name"), str) or not row["name"] for row in rows):
            raise RuntimeError("Wix brand names unavailable")
        return [{"id": canonical_wix_id(row["id"]), "name": row["name"]} for row in rows]

    def query_store_categories_strict(self) -> list[dict[str, Any]]:
        if not self.has_credentials():
            raise RuntimeError("Wix credentials missing")
        rows = query_cursor_rows(lambda body: self._client().post(
            "https://www.wixapis.com/categories/v1/categories/query", headers=self._headers(),
            json={**body, "treeReference": {"appNamespace": "@wix/stores"},
                  "returnNonVisibleCategories": True, "fields": ["BREADCRUMBS_INFO"]}),
            response_key="categories", identity=lambda row: canonical_wix_id(row.get("id")), limit=1000)
        if any(not isinstance(row.get("name"), str) or not row["name"] or not isinstance(row.get("visible"), bool) for row in rows):
            raise RuntimeError("Wix category names or visibility unavailable")
        return [{"id": canonical_wix_id(row["id"]), "name": row["name"], "visible": row["visible"],
                 "path": [item["categoryName"] for item in (_dict_or_empty(row.get("breadcrumbsInfo")).get("breadcrumbs") or [])
                          if isinstance(item, dict) and isinstance(item.get("categoryName"), str)] + [row["name"]]}
                for row in rows]

    def get_all_products_category_id(self) -> str:
        """Identify the system category by Wix ID, never by localized name."""
        if not self.has_credentials():
            raise RuntimeError("Wix credentials missing")
        data = self._do_request("GET", f"{self._V3_BASE}/all-products-category", headers=self._headers())
        identity = canonical_wix_id(data.get("categoryId"))
        if not identity:
            raise RuntimeError("Wix system category identity unavailable")
        return identity

    def get_direct_category_ids(self, product_id: str) -> list[str]:
        """Read the category service's authoritative direct memberships."""
        pid = _api_product_id(product_id)
        if not pid or not self.has_credentials():
            raise RuntimeError("Wix product identity or credentials missing")
        app = "215238eb-22a5-4c36-9e7b-e7c08025e04e"
        data = self._do_request("POST",
            "https://www.wixapis.com/categories/v1/categories/list-categories-for-items",
            headers=self._headers(), json_body={"items": [{"catalogItemId": pid, "appId": app}],
                "treeReference": {"appNamespace": "@wix/stores"}})
        rows = data.get("categoriesForItems")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise RuntimeError("Wix category membership coverage unavailable")
        row = rows[0]
        item = row.get("item")
        ids = row.get("directCategoryIds")
        if not isinstance(item, dict) or canonical_wix_id(item.get("catalogItemId")) != pid or item.get("appId") != app or not isinstance(ids, list):
            raise RuntimeError("Wix category membership identity mismatch")
        result = [canonical_wix_id(value) for value in ids]
        if not all(result) or len(set(result)) != len(result):
            raise RuntimeError("Wix category membership IDs invalid")
        return sorted(result)

    def patch_reviewed_category_membership(self, product_id: str, category_id: str, *,
                                           add: bool, system_category_id: str) -> None:
        """One reviewed category membership mutation, without automatic retry."""
        pid, cid = _api_product_id(product_id), canonical_wix_id(category_id)
        system = canonical_wix_id(system_category_id)
        if not pid or not cid or not system or cid == system or not self.has_credentials():
            raise ValueError("Invalid or protected Wix category membership")
        if self.get_all_products_category_id() != system:
            raise ValueError("Wix protected category identity changed")
        app = "215238eb-22a5-4c36-9e7b-e7c08025e04e"
        action = "add-items" if add else "remove-items"
        data = self._do_request("POST", f"https://www.wixapis.com/categories/v1/bulk/categories/{cid}/{action}",
            headers=self._headers(), json_body={"items": [{"catalogItemId": pid, "appId": app}],
                "treeReference": {"appNamespace": "@wix/stores"}}, retry=False)
        results, summary = data.get("results"), data.get("bulkActionMetadata")
        if not isinstance(results, list) or len(results) != 1 or not isinstance(summary, dict):
            raise RuntimeError("Wix category change result unavailable")
        metadata = _dict_or_empty(results[0].get("itemMetadata")) if isinstance(results[0], dict) else {}
        item = _dict_or_empty(metadata.get("item"))
        if canonical_wix_id(item.get("catalogItemId")) != pid or item.get("appId") != app:
            raise RuntimeError("Wix category change result identity mismatch")
        if metadata.get("success") is True and summary.get("totalSuccesses") == 1 and summary.get("totalFailures") == 0:
            return
        raise RuntimeError("Wix category change not confirmed; read back membership")

    def patch_reviewed_metadata(self, product_id: str, *, version: CatalogVersion,
                                revision: str, fields: dict[str, Any]) -> None:
        """Send the immutable reviewed metadata patch, never re-fetch revision."""
        pid = _api_product_id(product_id)
        if not pid or not self.has_credentials() or not fields:
            raise ValueError("Wix metadata identity or fields missing")
        if version == CatalogVersion.V3 and revision and set(fields) <= {"brand", "mainCategoryId", "infoSections"}:
            body = {"product": {"id": pid, "revision": revision, **fields}}
            url = f"{self._V3_BASE}/products/{pid}"
        elif version == CatalogVersion.V1 and set(fields) <= {"brand", "additionalInfoSections"}:
            body = {"product": fields}
            url = f"{self._V1_BASE}/products/{pid}"
        else:
            raise ValueError("Unsupported Wix metadata fields or catalog version")
        self._do_request("PATCH", url, headers=self._headers(), json_body=body, retry=False)

    def patch_reviewed_catalog_fields(
        self, product_id: str, *, version: CatalogVersion, revision: str,
        fields: dict[str, Any],
    ) -> None:
        """Send only explicitly reviewed fields; never refresh the approved revision.

        V3 caller provides rich-content object when replacing description. V1
        has no optimistic token, so the service performs immediate preflight
        and post-write readback. No blind HTTP retry after an ambiguous PATCH.
        """
        pid = _api_product_id(product_id)
        if not pid or not self.has_credentials():
            raise RuntimeError("Wix identity or credentials missing")
        if not fields or not set(fields) <= {"name", "description", "visible"}:
            raise ValueError("Unsupported reviewed Wix fields")
        if version == CatalogVersion.V3:
            if not revision:
                raise ValueError("Wix revision missing")
            body = {"product": {"id": pid, "revision": revision, **fields}}
            url = f"{self._V3_BASE}/products/{pid}"
        elif version == CatalogVersion.V1:
            body = {"product": fields}
            url = f"{self._V1_BASE}/products/{pid}"
        else:
            raise RuntimeError("Unknown Wix catalog version")
        self._do_request("PATCH", url, headers=self._headers(), json_body=body, retry=False)

    def patch_product_field_with_conflict_detection(
        self, product_id: str, *, field: str, value: Any
    ) -> tuple[bool, str, int | None]:
        """Write one field using the site's actual Catalog API version.

        Catalog V3 writes are revision-aware and return the HTTP status code so the
        caller can distinguish a 409 revision conflict from another failure.  Catalog
        V1 has no revision mechanism; it uses the established V1 PATCH payload and
        returns ``None`` for the status code.

        Returns ``(success, error_message, http_status_code)``.
        """
        pid = _api_product_id(product_id)
        if not pid:
            raise ValueError("product_id fehlt")
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        version = self.detect_catalog_version()
        if version == CatalogVersion.V1:
            success, error = self._patch_v1(pid, field, value)
            return success, error, None
        if version != CatalogVersion.V3:
            return False, "Wix-Katalogversion konnte nicht bestimmt werden", None

        revision = self.get_product_revision(pid)
        payload = self._build_v3_payload(field, value, revision)
        url = f"{self._V3_BASE}/products/{pid}"
        headers = self._headers()
        try:
            self._do_request("PATCH", url, headers=headers, json_body=payload)
            return True, "", None
        except httpx.HTTPStatusError as exc:
            return False, str(exc), exc.response.status_code
        except Exception as exc:  # noqa: BLE001
            return False, str(exc), None

    # ------------------------------------------------------------------
    # Write: bulk property update
    # ------------------------------------------------------------------

    def bulk_update_property(
        self,
        product_ids: list[str],
        *,
        field: str,
        value: Any,
    ) -> UpdateResult:
        """Set one field on multiple products at once.

        For v3 sites: uses ``POST /bulkUpdateProperty`` (up to 100 per call).
        For v1 sites: falls back to individual PATCH calls.
        """
        ids = [_api_product_id(pid) for pid in product_ids if _api_product_id(pid)]
        if not ids:
            return UpdateResult()
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        version = self.detect_catalog_version()
        if version == CatalogVersion.V3:
            return self._bulk_update_v3(ids, field=field, value=value)
        return self._bulk_update_v1_loop(ids, field=field, value=value)

    def bulk_adjust_price(
        self,
        product_ids: list[str],
        *,
        adjust_type: str = "PERCENTAGE",
        adjust_value: float,
    ) -> UpdateResult:
        """Adjust price by a percentage or flat amount on multiple products.

        For v3 uses ``bulkAdjustProperty``. For v1 falls back to individual PATCHes
        (requires a pre-fetch of current prices).

        ``adjust_type``: ``"PERCENTAGE"`` or ``"AMOUNT"``.
        """
        ids = [_api_product_id(pid) for pid in product_ids if _api_product_id(pid)]
        if not ids:
            return UpdateResult()
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        version = self.detect_catalog_version()
        result = UpdateResult(requested=len(ids), catalog_version=version.value)

        if version == CatalogVersion.V3:
            headers = self._headers()
            bulk_url = f"{self._V3_BASE}/products/bulkAdjustProperty"
            for chunk_start in range(0, len(ids), _BULK_CHUNK):
                chunk = ids[chunk_start : chunk_start + _BULK_CHUNK]
                body: dict[str, Any] = {
                    "productIds": chunk,
                    "property": "price",
                    "adjustValue": adjust_value,
                    "adjustType": adjust_type.upper(),
                }
                try:
                    resp = self._do_request("POST", bulk_url, headers=headers, json_body=body)
                    chunk_results = resp.get("results") or []
                    if chunk_results:
                        for r in chunk_results:
                            if isinstance(r, dict) and r.get("error"):
                                result.failed += 1
                                result.errors.append(str(r["error"]))
                            else:
                                result.succeeded += 1
                    else:
                        # Empty results list but no exception → count all as succeeded
                        result.succeeded += len(chunk)
                except Exception as exc:  # noqa: BLE001
                    result.failed += len(chunk)
                    result.errors.append(str(exc))
        else:
            # v1 fallback: fetch-then-patch per product
            for pid in ids:
                detail = self.get_product(pid)
                if detail is None or detail.price is None:
                    result.failed += 1
                    result.errors.append(f"{pid}: Produktpreis nicht abrufbar")
                    continue
                current_price = float(detail.price)
                if adjust_type.upper() == "PERCENTAGE":
                    new_price = round(current_price * (1 + adjust_value / 100), 2)
                else:
                    new_price = round(current_price + adjust_value, 2)
                r = self._update_single(pid, "price", max(0.0, new_price))
                result.succeeded += r.succeeded
                result.failed += r.failed
                result.errors.extend(r.errors)

        return result

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _update_single(self, product_id: str, field: str, value: Any) -> UpdateResult:
        """Route a single-product field update to the correct version handler."""
        pid = _api_product_id(product_id)
        if not pid:
            raise ValueError("product_id fehlt")
        if not self.has_credentials():
            raise RuntimeError("Wix Credentials fehlen")

        version = self.detect_catalog_version()
        result = UpdateResult(requested=1, catalog_version=version.value)

        if version == CatalogVersion.V3:
            ok, err = self._patch_v3(pid, field, value)
        else:
            ok, err = self._patch_v1(pid, field, value)

        if ok:
            result.succeeded = 1
        else:
            result.failed = 1
            result.errors.append(err or "unknown")
        return result

    def _patch_v3(self, product_id: str, field: str, value: Any) -> tuple[bool, str]:
        """PATCH via v3 endpoint — requires fetching revision first."""
        revision = self.get_product_revision(product_id)
        payload = self._build_v3_payload(field, value, revision)
        urls = [
            f"{self._V3_BASE}/catalog/products/{product_id}",
            f"{self._V3_BASE}/products/{product_id}",
        ]
        headers = self._headers()
        for url in urls:
            try:
                self._do_request("PATCH", url, headers=headers, json_body=payload)
                logger.info("WixProductDetailsClient v3 PATCH ok: product %s, field %s", product_id, field)
                return True, ""
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 428:
                    # CATALOG_V1 on this endpoint — flip to v1 silently
                    self._detected_version = CatalogVersion.V1
                    return self._patch_v1(product_id, field, value)
                logger.debug("WixProductDetailsClient v3 PATCH failed at %s: %s", url, exc)
            except Exception as exc:  # noqa: BLE001
                logger.debug("WixProductDetailsClient v3 PATCH failed at %s: %s", url, exc)
        return False, f"v3 PATCH fehlgeschlagen fuer Produkt {product_id}"

    def _patch_v1(self, product_id: str, field: str, value: Any) -> tuple[bool, str]:
        """PATCH via v1 endpoint — no revision required."""
        payload = self._build_v1_payload(field, value)
        url = f"{self._V1_BASE}/products/{product_id}"
        headers = self._headers()
        try:
            self._do_request("PATCH", url, headers=headers, json_body=payload)
            logger.info("WixProductDetailsClient v1 PATCH ok: product %s, field %s", product_id, field)
            return True, ""
        except Exception as exc:  # noqa: BLE001
            logger.debug("WixProductDetailsClient v1 PATCH failed: %s", exc)
            return False, str(exc)

    def _bulk_update_v3(self, ids: list[str], *, field: str, value: Any) -> UpdateResult:
        """v3 bulk property update via ``POST /bulkUpdateProperty``."""
        result = UpdateResult(requested=len(ids), catalog_version=CatalogVersion.V3.value)
        headers = self._headers()
        bulk_url = f"{self._V3_BASE}/products/bulkUpdateProperty"
        wix_field = self._v3_field_name(field)

        for chunk_start in range(0, len(ids), _BULK_CHUNK):
            chunk = ids[chunk_start : chunk_start + _BULK_CHUNK]
            body: dict[str, Any] = {
                "productIds": chunk,
                "property": wix_field,
                "value": self._coerce_value(field, value),
            }
            try:
                resp = self._do_request("POST", bulk_url, headers=headers, json_body=body)
                chunk_results = resp.get("results") or []
                for r in chunk_results:
                    if isinstance(r, dict) and r.get("error"):
                        result.failed += 1
                        result.errors.append(str(r["error"]))
                    else:
                        result.succeeded += 1
                # If results is empty but no error, count all as succeeded
                if not chunk_results:
                    result.succeeded += len(chunk)
            except Exception as exc:  # noqa: BLE001
                result.failed += len(chunk)
                result.errors.append(str(exc))

        return result

    def _bulk_update_v1_loop(self, ids: list[str], *, field: str, value: Any) -> UpdateResult:
        """v1 fallback: individual PATCH calls for each product."""
        result = UpdateResult(requested=len(ids), catalog_version=CatalogVersion.V1.value)
        for pid in ids:
            ok, err = self._patch_v1(pid, field, value)
            if ok:
                result.succeeded += 1
            else:
                result.failed += 1
                result.errors.append(f"{pid}: {err}")
        return result

    # ------------------------------------------------------------------
    # Payload builders
    # ------------------------------------------------------------------

    @staticmethod
    def _build_v3_payload(field: str, value: Any, revision: str) -> dict[str, Any]:
        """Build a PATCH payload for v3 (with revision, correct field path)."""
        coerced = WixProductDetailsClient._coerce_value(field, value)
        wix_field = WixProductDetailsClient._v3_field_name(field)

        # Fields that live inside a nested dict
        if field == "price":
            inner: dict[str, Any] = {"revision": revision, "priceData": {"price": coerced}}
        elif field == "compareAtPrice":
            inner = {"revision": revision, "priceData": {"compareAtPrice": coerced}}
        elif field == "brand":
            inner = {"revision": revision, "brand": {"name": str(coerced)}}
        elif field == "visible":
            inner = {"revision": revision, "visible": bool(coerced)}
        else:
            inner = {"revision": revision, wix_field: coerced}

        return {"product": inner}

    @staticmethod
    def _build_v1_payload(field: str, value: Any) -> dict[str, Any]:
        """Build a PATCH payload for v1 (no revision needed, slightly different field names)."""
        coerced = WixProductDetailsClient._coerce_value(field, value)
        v1_field = WixProductDetailsClient._v1_field_name(field)

        if field == "price":
            inner: dict[str, Any] = {"priceData": {"price": str(coerced)}}
        elif field == "compareAtPrice":
            inner = {"priceData": {"compareAtPrice": str(coerced)}}
        elif field == "brand":
            inner = {"brand": str(coerced)}
        elif field == "visible":
            inner = {"visible": bool(coerced)}
        else:
            inner = {v1_field: coerced}

        return {"product": inner}

    @staticmethod
    def _coerce_value(field: str, value: Any) -> Any:
        """Coerce a Python value to the expected type for the given field."""
        if field in {"price", "compareAtPrice", "cost", "weight"}:
            if value is None:
                return None
            return round(float(value), 2)
        if field == "visible":
            if isinstance(value, str):
                return value.lower() in ("true", "1", "yes", "ja")
            return bool(value)
        if field == "categories":
            if isinstance(value, str):
                return [v.strip() for v in value.split(",") if v.strip()]
            return list(value) if isinstance(value, (list, tuple)) else [str(value)]
        return value

    @staticmethod
    def _v3_field_name(field: str) -> str:
        """Map canonical field names to v3 API property names."""
        mapping = {
            "compareAtPrice": "compareAtPrice",
            "compare_at_price": "compareAtPrice",
            "cost": "cost",
            "weight": "weight",
            "visible": "visible",
            "name": "name",
            "description": "description",
            "ribbon": "ribbon",
            "brand": "brand",
            "categories": "categories",
            "price": "price",
        }
        return mapping.get(field, field)

    @staticmethod
    def _v1_field_name(field: str) -> str:
        """Map canonical field names to v1 API property names (differ slightly)."""
        mapping = {
            "compareAtPrice": "salePrice",
            "compare_at_price": "salePrice",
            "cost": "costOfGoodsSold",
            "weight": "weight",
            "visible": "visible",
            "name": "name",
            "description": "description",
            "ribbon": "ribbon",
            "brand": "brand",
            "categories": "categoryIds",
            "price": "price",
        }
        return mapping.get(field, field)

    def _get_endpoint_candidates(self, product_id: str, version: CatalogVersion) -> list[str]:
        """Return ordered GET endpoint candidates for a product."""
        if version == CatalogVersion.V3:
            return [
                f"{self._V3_BASE}/catalog/products/{product_id}",
                f"{self._V3_BASE}/products/{product_id}",
                f"{self._V1_BASE}/products/{product_id}",
            ]
        return [
            f"{self._V1_BASE}/products/{product_id}",
            f"{self._V3_BASE}/catalog/products/{product_id}",
        ]

    def _do_request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        """Execute an HTTP request with retry logic; raises on non-2xx."""
        last_error: Exception | None = None
        attempts = _RETRY_ATTEMPTS if retry else 1
        for attempt in range(1, attempts + 1):
            try:
                resp = self._client().request(method, url, headers=headers, json=json_body)
                if resp.status_code >= 400:
                    if resp.status_code in (408, 429, 500, 502, 503, 504) and attempt < attempts:
                        time.sleep(_RETRY_BACKOFF_SEC * attempt)
                        continue
                    resp.raise_for_status()
                return resp.json() if resp.content else {}
            except httpx.HTTPStatusError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < attempts:
                    time.sleep(_RETRY_BACKOFF_SEC * attempt)
                    continue
                break
        if last_error is not None:
            raise last_error
        raise RuntimeError(f"{method} {url} failed without exception")
