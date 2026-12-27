"""Unit tests for WixProductDetailsClient.

All tests run without network access via httpx.MockTransport.
"""
from __future__ import annotations

import json

import httpx
import pytest

from xw_office.services.wix.product_details_client import (
    CatalogVersion,
    WixProductCreateError,
    WixProductDetail,
    WixProductDetailsClient,
    _parse_detail,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _Secrets:
    def __init__(self, *, key: str = "test-key", site: str = "test-site") -> None:
        self._data = {"WIX_API_KEY": key, "WIX_SITE_ID": site, "WIX_ACCOUNT_ID": ""}

    def get_secret(self, name: str) -> str:
        return self._data.get(name, "")


def _client(*, key: str = "k", site: str = "s") -> WixProductDetailsClient:
    return WixProductDetailsClient(secret_service=_Secrets(key=key, site=site))  # type: ignore[arg-type]


def _client_no_creds() -> WixProductDetailsClient:
    return WixProductDetailsClient(secret_service=_Secrets(key="", site=""))  # type: ignore[arg-type]


def _make_product(pid: str = "P1", revision: str = "r1", name: str = "Test") -> dict:
    return {
        "id": pid,
        "revision": revision,
        "name": name,
        "visible": True,
        "brand": {"name": "XeisWorks"},
        "variants": [{"sku": "XW-100", "priceData": {"price": "9.99"}}],
        "weight": 0.5,
        "cost": 3.00,
        "ribbon": "NEU",
        "description": "Eine Beschreibung",
        "stock": {"quantity": 5},
        "categories": [{"id": "CAT-1"}, {"id": "CAT-2"}],
    }


# ---------------------------------------------------------------------------
# _parse_detail
# ---------------------------------------------------------------------------


def test_parse_detail_extracts_all_fields() -> None:
    raw = _make_product("P-42", revision="rev-7", name="Testprodukt")
    detail = _parse_detail(raw)

    assert detail.id == "P-42"
    assert detail.revision == "rev-7"
    assert detail.name == "Testprodukt"
    assert detail.sku == "XW-100"
    assert detail.price == pytest.approx(9.99)
    assert detail.weight == pytest.approx(0.5)
    assert detail.cost == pytest.approx(3.0)
    assert detail.ribbon == "NEU"
    assert detail.brand_name == "XeisWorks"
    assert detail.visible is True
    assert detail.inventory_quantity == 5
    assert "CAT-1" in detail.category_ids
    assert "CAT-2" in detail.category_ids


def test_parse_detail_mixed_category_formats_and_main_category_precedence() -> None:
    detail = _parse_detail({
        "categories": [" A ", {"categoryId": "B", "displayName": "Alt"}, None],
        "mainCategoryId": "C",
        "mainCategory": {"id": "B", "title": "Neu"},
    })
    assert detail.category_ids == ["C", "A", "B"]
    assert detail.category_names_by_id == {"B": "Neu"}


def test_parse_detail_invalid_variant_price_preserves_other_values() -> None:
    detail = _parse_detail({
        "variantsInfo": {"variants": [{"priceData": {"price": "?", "compareAtPrice": "15"}}]},
        "priceGross": "12",
        "cost": 0,
        "cost_of_goods": 5,
        "shippingWeight": "0.5",
    })
    assert detail.price == 12
    assert detail.compare_at_price == 15
    assert detail.cost == 0
    assert detail.weight == 0.5


def test_parse_detail_v1_flat_layout() -> None:
    raw = {
        "id": "P-v1",
        "name": "V1 Produkt",
        "sku": "XW-V1",
        "price": "12.00",
        "visible": False,
        "brand": "OldBrand",
    }
    detail = _parse_detail(raw)
    assert detail.sku == "XW-V1"
    assert detail.price == pytest.approx(12.0)
    assert detail.visible is False
    assert detail.brand_name == "OldBrand"
    assert detail.revision == ""


# ---------------------------------------------------------------------------
# Credential checks
# ---------------------------------------------------------------------------


def test_has_credentials_false_when_no_key() -> None:
    c = _client_no_creds()
    assert c.has_credentials() is False


def test_has_credentials_true_when_key_and_site() -> None:
    c = _client()
    assert c.has_credentials() is True


def test_search_catalog_products_uses_wix_v3_free_text_search() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/stores/v3/products/search"
        assert json.loads(request.content) == {"search": {"search": {"expression": "Weihnachtsmarsch",
            "fields": ["name", "variantsInfo.variants.sku"], "fuzzy": False}, "cursorPaging": {"limit": 12}}}
        return httpx.Response(200, json={"products": [{"id": "test-product", "name": "Weihnachtsmarsch"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = WixProductDetailsClient(secret_service=_Secrets(), http_client=http_client)  # type: ignore[arg-type]
        assert client.search_catalog_products("Weihnachtsmarsch") == [{"id": "test-product", "name": "Weihnachtsmarsch"}]


def test_detect_version_returns_unknown_without_credentials() -> None:
    c = _client_no_creds()
    assert c.detect_catalog_version() == CatalogVersion.UNKNOWN


# ---------------------------------------------------------------------------
# Version detection via mock transport
# ---------------------------------------------------------------------------


def _transport_428_then_ok() -> httpx.MockTransport:
    """First call → 428 (v3 probe fails), second GET call returns product data."""
    call_count = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        call_count[0] += 1
        if "v3" in str(request.url) and "query" in str(request.url):
            return httpx.Response(428, json={"message": "CATALOG_V1"})
        return httpx.Response(200, json={"products": []})

    return httpx.MockTransport(handler)


def _transport_v3_ok() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"products": []})

    return httpx.MockTransport(handler)


def _patched_client(transport: httpx.MockTransport) -> WixProductDetailsClient:
    """Return a client that uses the mock transport for all requests."""
    original = httpx.Client

    class _MockClient(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = transport
            super().__init__(*args, **kwargs)

    httpx.Client = _MockClient  # type: ignore[assignment]
    try:
        c = _client()
        c.detect_catalog_version()
    finally:
        httpx.Client = original  # type: ignore[assignment]
    return c


def test_detect_version_v1_on_428() -> None:
    original = httpx.Client
    results: list[CatalogVersion] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(428, json={"message": "CATALOG_V1"})

    class _Mock(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        results.append(c.detect_catalog_version())
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert results[0] == CatalogVersion.V1


def test_detect_version_v3_on_200() -> None:
    original = httpx.Client
    results: list[CatalogVersion] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"products": []})

    class _Mock(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        results.append(c.detect_catalog_version())
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert results[0] == CatalogVersion.V3


def test_detect_version_cached_after_first_call() -> None:
    """Second call must not go to the network again."""
    original = httpx.Client
    probe_count = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        probe_count[0] += 1
        return httpx.Response(200, json={"products": []})

    class _Mock(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        c.detect_catalog_version()
        c.detect_catalog_version()  # second call — should be cached
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert probe_count[0] == 1  # only one network call


def test_create_product_uses_v3_after_version_probe() -> None:
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append({"url": str(request.url), "payload": payload})
        if str(request.url).endswith("/stores/v3/catalog/products/query"):
            return httpx.Response(200, json={"products": []})
        return httpx.Response(200, json={"product": {"id": "v3-created"}})

    original = httpx.Client
    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        product_id, version = _client().create_product(
            name="V3 Produkt", sku="XW-V3", product_type="physical", price="12.90", brand_name="XeisWorks", weight=.22
        )
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert product_id == "v3-created"
    assert version == CatalogVersion.V3
    create_call = calls[-1]
    assert str(create_call["url"]).endswith("/stores/v3/products")
    variant = create_call["payload"]["product"]["variantsInfo"]["variants"][0]  # type: ignore[index]
    assert variant["price"]["actualPrice"]["amount"] == "12.90"
    assert variant["physicalProperties"] == {"weight": .22} and variant["visible"] is False
    assert create_call["payload"]["product"]["brand"] == {"name": "XeisWorks"}
    assert create_call["payload"]["product"]["physicalProperties"] == {}
    assert "inventoryItem" not in variant


def test_create_product_uses_v1_for_legacy_catalog() -> None:
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append({"url": str(request.url), "payload": payload})
        if "products/query" in str(request.url):
            return httpx.Response(428, json={"message": "CATALOG_V1"})
        return httpx.Response(200, json={"product": {"id": "v1-created"}})

    original = httpx.Client
    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        product_id, version = _client().create_product(
            name="V1 Produkt", sku="XW-V1", product_type="physical", price="8.50", brand_name="XeisWorks", weight=.1
        )
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert product_id == "v1-created"
    assert version == CatalogVersion.V1
    create_call = calls[-1]
    assert str(create_call["url"]).endswith("/stores/v1/products")
    assert create_call["payload"]["product"]["priceData"]["price"] == 8.5  # type: ignore[index]
    assert create_call["payload"]["product"]["brand"] == "XeisWorks"
    assert create_call["payload"]["product"]["weight"] == .1


def test_create_product_surfaces_wix_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "products/query" in str(request.url):
            return httpx.Response(200, json={"products": []})
        return httpx.Response(403, json={"message": "Insufficient permissions"})

    original = httpx.Client
    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        with pytest.raises(WixProductCreateError, match="HTTP 403"):
            _client().create_product(
                name="No access", sku="XW-NO", product_type="physical", price="4.00"
            )
    finally:
        httpx.Client = original  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# get_product
# ---------------------------------------------------------------------------


def _product_get_transport(product_data: dict) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "query" in url:
            return httpx.Response(200, json={"products": []})  # probe/list
        return httpx.Response(200, json={"product": product_data})

    return httpx.MockTransport(handler)


def test_get_product_returns_detail() -> None:
    raw = _make_product("P-1", revision="rev-1", name="Detail Produkt")
    original = httpx.Client
    results: list[WixProductDetail | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "query" in str(request.url):
            return httpx.Response(200, json={"products": []})
        return httpx.Response(200, json={"product": raw})

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        results.append(c.get_product("P-1"))
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert results[0] is not None
    assert results[0].id == "P-1"
    assert results[0].revision == "rev-1"
    assert results[0].name == "Detail Produkt"


def test_get_product_returns_none_without_credentials() -> None:
    c = _client_no_creds()
    assert c.get_product("any-id") is None


def test_get_product_revision_returns_empty_on_failure() -> None:
    original = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        rev = c.get_product_revision("missing-id")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert rev == ""


# ---------------------------------------------------------------------------
# get_product_raw / query_variants / query_inventory (PR03 additions)
# ---------------------------------------------------------------------------


def test_get_product_raw_returns_full_payload_including_media() -> None:
    raw = _make_product("P-2", revision="rev-2", name="Mit Medien")
    raw["media"] = {"items": [{"id": "m1", "image": {"url": "https://x/cover.jpg"}}]}
    original = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if "query" in str(request.url):
            return httpx.Response(200, json={"products": []})
        return httpx.Response(200, json={"product": raw})

    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        result = _client().get_product_raw("P-2")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result is not None
    assert result["id"] == "P-2"
    assert result["media"]["items"][0]["id"] == "m1"


def test_get_product_raw_strips_wix_export_product_prefix_for_api_request() -> None:
    raw = _make_product("01234567-89ab-cdef-0123-456789abcdef")
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "query" in str(request.url):
            return httpx.Response(428, json={"message": "CATALOG_V1"})
        return httpx.Response(200, json={"product": raw})

    original = httpx.Client
    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        result = _client().get_product_raw("product_01234567-89ab-cdef-0123-456789abcdef")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result is not None
    assert any("/products/01234567-89ab-cdef-0123-456789abcdef" in url for url in seen_urls)
    assert all("product_01234567" not in url for url in seen_urls)


def test_get_product_raw_returns_none_without_credentials() -> None:
    client = _client_no_creds()
    assert client.get_product_raw("any-id") is None
    assert client.get_last_product_raw_failure() == {
        "state": "configuration_error",
        "error": "Wix-Zugangsdaten sind nicht vollstaendig konfiguriert.",
    }


def test_get_product_raw_distinguishes_not_found_from_permission_error() -> None:
    def not_found(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"products": []})
        return httpx.Response(404)

    client = WixProductDetailsClient(
        secret_service=_Secrets(),
        http_client=httpx.Client(transport=httpx.MockTransport(not_found)),
    )
    assert client.get_product_raw("missing") is None
    assert client.get_last_product_raw_failure() == {
        "state": "not_found",
        "status_codes": [404],
        "error": "Wix hat unter dieser Produkt-ID kein Produkt gefunden.",
    }

    def forbidden(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"products": []})
        return httpx.Response(403)

    client = WixProductDetailsClient(
        secret_service=_Secrets(),
        http_client=httpx.Client(transport=httpx.MockTransport(forbidden)),
    )
    assert client.get_product_raw("forbidden") is None
    assert client.get_last_product_raw_failure() == {
        "state": "permission_denied",
        "status_codes": [403],
        "error": "Wix hat den Produktabruf wegen fehlender Berechtigung abgelehnt.",
    }


def test_query_variants_returns_variant_list() -> None:
    variants = [
        {"id": "v1", "sku": "XW-1-A", "choices": {"Instrument": "Trompete"}},
        {"id": "v2", "sku": "XW-1-B", "choices": {"Instrument": "Posaune"}},
    ]
    original = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if "products/query-variants" in str(request.url):
            return httpx.Response(200, json={"variants": variants})
        return httpx.Response(200, json={"products": []})

    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        result = _client().query_variants("P-1")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert [v["sku"] for v in result] == ["XW-1-A", "XW-1-B"]


def test_query_variants_returns_empty_without_credentials() -> None:
    assert _client_no_creds().query_variants("any-id") == []


def test_query_variants_returns_empty_on_no_options_product() -> None:
    original = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if "products/query-variants" in str(request.url):
            return httpx.Response(200, json={"variants": []})
        return httpx.Response(200, json={"products": []})

    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        result = _client().query_variants("P-1")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result == []


def test_query_inventory_returns_items() -> None:
    items = [
        {"id": "inv1", "variantId": "v1", "quantity": 7, "inStock": True, "locationId": "loc-1"},
    ]
    original = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if "inventory-items/query" in str(request.url):
            return httpx.Response(200, json={"inventoryItems": items})
        return httpx.Response(200, json={"products": []})

    httpx.Client = _with_transport(httpx.MockTransport(handler))  # type: ignore[assignment]
    try:
        result = _client().query_inventory("P-1")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result[0]["quantity"] == 7


def test_update_inventory_item_sends_revision_and_exact_quantity() -> None:
    calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), json.loads(request.content)))
        return httpx.Response(
            200,
            json={"inventoryItem": {"id": "inv-1", "revision": "8", "quantity": 12}},
        )

    client = _client()
    client._http_client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = client.update_inventory_item("inv-1", revision="7", quantity=12)
    finally:
        client.close()

    assert result["revision"] == "8"
    assert calls == [
        (
            "https://www.wixapis.com/stores/v3/inventory-items/inv-1",
            {
                "inventoryItem": {"id": "inv-1", "revision": "7", "quantity": 12},
                "reason": "MANUAL",
            },
        )
    ]


# ---------------------------------------------------------------------------
# Single-field updates — v3
# ---------------------------------------------------------------------------


def _make_patch_recorder() -> tuple[list[dict], httpx.MockTransport]:
    """Return (captured_patches, transport) for intercepting PATCH calls."""
    patches: list[dict] = []
    raw_product = _make_product("P-1", revision="rev-9", name="Test")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "PATCH":
            body = json.loads(request.content) if request.content else {}
            patches.append({"url": url, "body": body})
            return httpx.Response(200, json={"product": raw_product})
        # v3 query probe
        if "query" in url:
            return httpx.Response(200, json={"products": []})
        # GET for revision
        return httpx.Response(200, json={"product": raw_product})

    return patches, httpx.MockTransport(handler)


def _with_transport(transport: httpx.MockTransport) -> type:
    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    return _Mock


def test_update_price_v3_sends_correct_payload() -> None:
    patches, transport = _make_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        c = _client()
        result = c.update_product_price("P-1", price=24.99)
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.succeeded == 1
    assert result.failed == 0
    assert patches, "expected at least one PATCH"
    body = patches[-1]["body"]["product"]
    # v3: revision must be present
    assert "revision" in body
    # price via priceData
    assert "priceData" in body
    assert float(body["priceData"]["price"]) == pytest.approx(24.99)


def test_update_visible_v3_sends_boolean() -> None:
    patches, transport = _make_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        c = _client()
        result = c.update_product_visible("P-1", visible=False)
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.succeeded == 1
    body = patches[-1]["body"]["product"]
    assert body["visible"] is False
    assert "revision" in body


def test_update_brand_v3_sends_nested_brand_object() -> None:
    patches, transport = _make_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        c = _client()
        result = c.update_product_brand("P-1", brand_name="Neumarke")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.succeeded == 1
    body = patches[-1]["body"]["product"]
    assert isinstance(body.get("brand"), dict)
    assert body["brand"]["name"] == "Neumarke"


def test_update_ribbon_v3() -> None:
    patches, transport = _make_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        c = _client()
        result = c.update_product_ribbon("P-1", ribbon="SALE")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.succeeded == 1
    body = patches[-1]["body"]["product"]
    assert body.get("ribbon") == "SALE"


# ---------------------------------------------------------------------------
# Single-field updates — v1 (patch after 428 probe)
# ---------------------------------------------------------------------------


def _make_v1_patch_recorder() -> tuple[list[dict], httpx.MockTransport]:
    patches: list[dict] = []
    raw_product = _make_product("P-2", revision="", name="V1 Test")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        # v3 query probe returns 428
        if "v3" in url and "query" in url:
            return httpx.Response(428, json={"message": "CATALOG_V1"})
        if request.method == "PATCH":
            body = json.loads(request.content) if request.content else {}
            patches.append({"url": url, "body": body})
            return httpx.Response(200, json={"product": raw_product})
        return httpx.Response(200, json={"product": raw_product})

    return patches, httpx.MockTransport(handler)


def test_update_price_v1_no_revision() -> None:
    patches, transport = _make_v1_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        c = _client()
        result = c.update_product_price("P-2", price=14.50)
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.succeeded == 1
    body = patches[-1]["body"]["product"]
    # v1: no revision
    assert "revision" not in body
    assert "priceData" in body


def test_update_compare_at_price_v1_uses_salePrice_field() -> None:
    patches, transport = _make_v1_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        c = _client()
        result = c.update_product_compare_at_price("P-2", compare_at_price=9.99)
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.succeeded == 1
    body = patches[-1]["body"]["product"]
    # v1 uses salePrice (via priceData.compareAtPrice in our impl)
    assert "revision" not in body
    assert "priceData" in body


def test_conflict_patch_uses_v1_without_fetching_a_v3_revision() -> None:
    patches, transport = _make_v1_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        success, error, status = _client().patch_product_field_with_conflict_detection(
            "P-2", field="visible", value=False
        )
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert success is True
    assert error == ""
    assert status is None
    assert patches[-1]["url"].endswith("/stores/v1/products/P-2")
    assert patches[-1]["body"]["product"]["visible"] is False
    assert "revision" not in patches[-1]["body"]["product"]


def test_update_variant_sku_v1_uses_variant_choices_not_parent_sku() -> None:
    patches, transport = _make_v1_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        success, error, version = _client().update_variant_sku(
            "product_P-2",
            choices={"Besetzung": "Kleine Besetzung"},
            sku="XW-6012-KB",
        )
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert success is True
    assert error == ""
    assert version == CatalogVersion.V1
    assert patches[-1]["url"].endswith("/stores/v1/products/P-2/variants")
    assert patches[-1]["body"] == {
        "variants": [{"choices": {"Besetzung": "Kleine Besetzung"}, "sku": "XW-6012-KB"}]
    }


def test_update_variant_sku_declines_catalog_v3() -> None:
    patches, transport = _make_patch_recorder()
    original = httpx.Client
    httpx.Client = _with_transport(transport)  # type: ignore[assignment]
    try:
        success, error, version = _client().update_variant_sku(
            "P-1", choices={"Size": "S"}, sku="XW-NEW"
        )
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert success is False
    assert "Catalog V1" in error
    assert version == CatalogVersion.V3
    assert patches == []


def test_patch_reviewed_variant_matrix_no_blind_retry() -> None:
    patches = []

    def handler(request: httpx.Request) -> httpx.Response:
        patches.append(json.loads(request.content))
        raise httpx.ReadTimeout("unknown outcome", request=request)

    client = WixProductDetailsClient(
        secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler))
    )  # type: ignore[arg-type]
    with pytest.raises(Exception, match="unknown outcome"):
        client.patch_reviewed_variant_matrix("P-1", revision="7", options=[],
            variants=[{"id": "old-v", "sku": "XW-4057"}])
    assert patches == [{"product": {"id": "P-1", "revision": "7", "options": [],
                       "variantsInfo": {"variants": [{"id": "old-v", "sku": "XW-4057"}]}}}]


def test_bulk_update_property_v3_sends_correct_payload() -> None:
    bulk_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "query" in url:
            return httpx.Response(200, json={"products": []})
        if "bulkUpdateProperty" in url:
            body = json.loads(request.content) if request.content else {}
            bulk_calls.append(body)
            return httpx.Response(200, json={"results": [{"id": pid} for pid in body.get("productIds", [])]})
        return httpx.Response(200, json={})

    original = httpx.Client

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        result = c.bulk_update_property(["P-1", "P-2", "P-3"], field="visible", value=False)
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert len(bulk_calls) == 1
    call = bulk_calls[0]
    assert call["property"] == "visible"
    assert call["value"] is False
    assert set(call["productIds"]) == {"P-1", "P-2", "P-3"}
    assert result.succeeded == 3
    assert result.failed == 0


def test_bulk_update_property_v3_chunks_at_100() -> None:
    bulk_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "query" in str(request.url):
            return httpx.Response(200, json={"products": []})
        if "bulkUpdateProperty" in str(request.url):
            body = json.loads(request.content) if request.content else {}
            bulk_calls.append(body)
            return httpx.Response(200, json={"results": [{"id": p} for p in body.get("productIds", [])]})
        return httpx.Response(200, json={})

    original = httpx.Client

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        ids = [f"P-{i}" for i in range(150)]  # more than the 100-per-call limit
        result = c.bulk_update_property(ids, field="ribbon", value="SALE")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert len(bulk_calls) == 2  # 150 / 100 = 2 chunks
    assert result.requested == 150
    assert result.succeeded == 150
    assert result.failed == 0


# ---------------------------------------------------------------------------
# Bulk property update — v1 fallback (loop)
# ---------------------------------------------------------------------------


def test_bulk_update_property_v1_falls_back_to_loop() -> None:
    patch_count = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "v3" in url and "query" in url:
            return httpx.Response(428, json={"message": "CATALOG_V1"})
        if request.method == "PATCH":
            patch_count[0] += 1
            return httpx.Response(200, json={})
        return httpx.Response(200, json={})

    original = httpx.Client

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        result = c.bulk_update_property(["P-1", "P-2"], field="name", value="Neuer Name")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    # v1 fallback: one PATCH per product
    assert patch_count[0] == 2
    assert result.requested == 2
    assert result.succeeded == 2


# ---------------------------------------------------------------------------
# Bulk adjust price — v3
# ---------------------------------------------------------------------------


def test_bulk_adjust_price_v3_continues_after_failed_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    monkeypatch.setattr(client, "detect_catalog_version", lambda: CatalogVersion.V3)
    responses = iter([{"results": [{"error": "invalid"}, {}]}, {}, {"results": []}])

    def request(*args: object, **kwargs: object) -> dict:
        response = next(responses)
        if not response:
            raise RuntimeError("unavailable")
        return response

    monkeypatch.setattr(client, "_do_request", request)
    monkeypatch.setattr("xw_office.services.wix.product_details_client._BULK_CHUNK", 2)
    result = client.bulk_adjust_price(["A", "B", "C", "D", "E"], adjust_value=5)
    assert (result.requested, result.succeeded, result.failed) == (5, 2, 3)
    assert result.errors == ["invalid", "unavailable"]


def test_bulk_adjust_price_v3_sends_adjust_payload() -> None:
    adjust_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "query" in url:
            return httpx.Response(200, json={"products": []})
        if "bulkAdjustProperty" in url:
            body = json.loads(request.content) if request.content else {}
            adjust_calls.append(body)
            return httpx.Response(200, json={"results": [{"id": p} for p in body.get("productIds", [])]})
        return httpx.Response(200, json={})

    original = httpx.Client

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        result = c.bulk_adjust_price(["P-1", "P-2"], adjust_type="PERCENTAGE", adjust_value=10.0)
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert len(adjust_calls) == 1
    call = adjust_calls[0]
    assert call["adjustValue"] == 10.0
    assert call["adjustType"] == "PERCENTAGE"
    assert call["property"] == "price"
    assert result.succeeded >= 1


# ---------------------------------------------------------------------------
# Payload builders — pure logic, no HTTP
# ---------------------------------------------------------------------------


def test_build_v3_payload_price() -> None:
    payload = WixProductDetailsClient._build_v3_payload("price", 19.99, "rev-1")
    inner = payload["product"]
    assert inner["revision"] == "rev-1"
    assert inner["priceData"]["price"] == pytest.approx(19.99)


def test_build_v3_payload_visible_false() -> None:
    payload = WixProductDetailsClient._build_v3_payload("visible", False, "rev-2")
    assert payload["product"]["visible"] is False
    assert payload["product"]["revision"] == "rev-2"


def test_build_v3_payload_brand_is_nested() -> None:
    payload = WixProductDetailsClient._build_v3_payload("brand", "NewBrand", "r")
    brand = payload["product"]["brand"]
    assert isinstance(brand, dict)
    assert brand["name"] == "NewBrand"


def test_build_v1_payload_no_revision() -> None:
    payload = WixProductDetailsClient._build_v1_payload("price", 5.00)
    inner = payload["product"]
    assert "revision" not in inner
    assert "priceData" in inner


def test_build_v1_payload_compare_at_maps_to_salePrice() -> None:
    """v1 uses priceData.compareAtPrice path (consistent with our impl)."""
    payload = WixProductDetailsClient._build_v1_payload("compareAtPrice", 7.99)
    inner = payload["product"]
    assert "priceData" in inner
    assert "revision" not in inner


def test_coerce_value_rounds_floats() -> None:
    assert WixProductDetailsClient._coerce_value("price", 3.141592) == pytest.approx(3.14)
    assert WixProductDetailsClient._coerce_value("weight", "1.234") == pytest.approx(1.23)


def test_coerce_value_visible_from_string() -> None:
    assert WixProductDetailsClient._coerce_value("visible", "true") is True
    assert WixProductDetailsClient._coerce_value("visible", "0") is False
    assert WixProductDetailsClient._coerce_value("visible", "ja") is True


def test_coerce_value_categories_from_csv() -> None:
    result = WixProductDetailsClient._coerce_value("categories", "CAT-1, CAT-2 , CAT-3")
    assert result == ["CAT-1", "CAT-2", "CAT-3"]


def test_v1_field_name_mapping() -> None:
    assert WixProductDetailsClient._v1_field_name("compareAtPrice") == "salePrice"
    assert WixProductDetailsClient._v1_field_name("cost") == "costOfGoodsSold"
    assert WixProductDetailsClient._v1_field_name("categories") == "categoryIds"
    assert WixProductDetailsClient._v1_field_name("price") == "price"
    assert WixProductDetailsClient._v1_field_name("visible") == "visible"


def test_v3_field_name_mapping() -> None:
    assert WixProductDetailsClient._v3_field_name("compareAtPrice") == "compareAtPrice"
    assert WixProductDetailsClient._v3_field_name("compare_at_price") == "compareAtPrice"
    assert WixProductDetailsClient._v3_field_name("cost") == "cost"
    assert WixProductDetailsClient._v3_field_name("weight") == "weight"


# ---------------------------------------------------------------------------
# Error resilience
# ---------------------------------------------------------------------------


def test_update_single_returns_failure_result_on_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "query" in str(request.url):
            return httpx.Response(200, json={"products": []})
        if request.method == "PATCH":
            return httpx.Response(500, json={"message": "Internal Server Error"})
        return httpx.Response(200, json={"product": _make_product()})

    original = httpx.Client

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        result = c.update_product_name("P-1", name="Fail")
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.failed >= 1
    assert result.succeeded == 0


def test_bulk_update_property_v3_partial_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "query" in str(request.url):
            return httpx.Response(200, json={"products": []})
        if "bulkUpdateProperty" in str(request.url):
            body = json.loads(request.content) if request.content else {}
            ids = body.get("productIds", [])
            results = [
                {"id": ids[0]},  # success
                {"id": ids[1], "error": "product not found"},  # failure
            ]
            return httpx.Response(200, json={"results": results})
        return httpx.Response(200, json={})

    original = httpx.Client

    class _Mock(httpx.Client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    httpx.Client = _Mock  # type: ignore[assignment]
    try:
        c = _client()
        result = c.bulk_update_property(["P-ok", "P-fail"], field="visible", value=True)
    finally:
        httpx.Client = original  # type: ignore[assignment]

    assert result.succeeded == 1
    assert result.failed == 1
    assert len(result.errors) == 1


def test_create_product_does_not_retry_ambiguous_response():
    attempts = 0

    def handler(request):
        nonlocal attempts
        if "products/query" in str(request.url):
            return httpx.Response(200, json={"products": []})
        attempts += 1
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    original = httpx.Client
    httpx.Client = _with_transport(httpx.MockTransport(handler))
    try:
        with pytest.raises(WixProductCreateError):
            _client().create_product(name="Demo", sku="XW-TEST", product_type="physical", price="0")
    finally:
        httpx.Client = original
    assert attempts == 1


def test_strict_variant_reader_uses_documented_cursor_and_parent_filter():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert request.url.path == "/stores/v3/products/query-variants"
        cursor = body["query"]["cursorPaging"].get("cursor")
        row = {"variantId": "v2" if cursor else "v1", "sku": "XW-1", "productData": {"productId": "P-1"}}
        return httpx.Response(200, json={
            "variants": [row],
            "pagingMetadata": {"count": 1, "hasNext": not cursor, "cursors": {} if cursor else {"next": "next"}},
        })

    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(client.query_variants("P-1", strict=True)) == 2
    assert calls[0]["query"]["filter"] == {"productData.productId": {"$eq": "P-1"}}
    assert "filter" not in calls[1]["query"]


def test_get_product_raw_requests_complete_v3_fields():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"products": []})
        fields = request.url.params.get_list("fields")
        assert {"MEDIA_ITEMS_INFO", "DESCRIPTION", "CURRENCY", "VARIANT_OPTION_CHOICE_NAMES"}.issubset(fields)
        return httpx.Response(200, json={"product": {"id": "P-1"}})

    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.get_product_raw("P-1") == {"id": "P-1"}

def test_store_locale_is_site_scoped_and_not_guessed():
    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/ecom/v1/ecommerce-settings"
        assert request.url.params["fields"] == "BUSINESS_LOCALE"
        assert request.headers.get("wix-site-id")
        return httpx.Response(200, json={"ecommerceSettings": {"businessLocale": {"currency": "EUR", "weightUnit": "LB"}}})
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.get_store_locale() == ("EUR", "LB")


def test_store_locale_rejects_partial_response():
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"errors": [{"requestedField": "BUSINESS_LOCALE"}],
            "ecommerceSettings": {"businessLocale": {"currency": "EUR"}}}))))
    with pytest.raises(RuntimeError, match="locale"):
        client.get_store_locale()

def test_v1_strict_variant_query_rejects_inconsistent_offset_metadata():
    calls = []
    def handler(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert request.url.path == "/stores-reader/v1/products/parent/variants/query"
        return httpx.Response(200, json={"variants": [{"id": "v1"}], "metadata": {"items": 1, "offset": 0}, "totalResults": 2})
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(RuntimeError, match="paging"):
        client.query_variants_v1_strict("parent")
    assert [c["paging"]["offset"] for c in calls] == [0, 1]


def test_v1_strict_variant_query_confirms_empty_and_single_default():
    def handler(request):
        assert json.loads(request.content)["includeMerchantSpecificData"] is True
        return httpx.Response(200, json={"variants": [{"id": "v1", "choices": {}}], "metadata": {"items": 1, "offset": 0}, "totalResults": 1})
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.query_variants_v1_strict("parent") == [{"id": "v1", "choices": {}}]

def test_strict_metadata_choices_paged_and_scoped():
    calls = []
    def handler(request):
        payload = json.loads(request.content)
        calls.append((request.url.path, payload))
        if request.url.path.endswith("/brands/query"):
            if not payload["query"]["cursorPaging"].get("cursor"):
                return httpx.Response(200, json={"brands": [{"id": "a", "name": "A"}],
                    "pagingMetadata": {"count": 1, "hasNext": True, "cursors": {"next": "next"}}})
            return httpx.Response(200, json={"brands": [{"id": "b", "name": "B"}],
                    "pagingMetadata": {"count": 1, "hasNext": False}})
        assert payload["treeReference"] == {"appNamespace": "@wix/stores"}
        assert payload["returnNonVisibleCategories"] is True
        return httpx.Response(200, json={"categories": [{"id": "c", "name": "Subcategory", "visible": False,
             "breadcrumbsInfo": {"breadcrumbs": [{"categoryName": "Parent"}]}}],
             "pagingMetadata": {"count": 1, "hasNext": False}})
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.query_brands_strict() == [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    assert client.query_store_categories_strict() == [{"id": "c", "name": "Subcategory", "visible": False, "path": ["Parent", "Subcategory"]}]
    assert len(calls) == 3


def test_reviewed_metadata_patch_never_retries():
    calls = []
    def handler(request):
        calls.append(json.loads(request.content))
        raise httpx.ReadTimeout("unknown", request=request)
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(httpx.ReadTimeout):
        client.patch_reviewed_metadata("parent", version=CatalogVersion.V3, revision="7",
            fields={"brand": {"id": "b"}, "infoSections": [{"id": "keep"}]})
    assert calls == [{"product": {"id": "parent", "revision": "7", "brand": {"id": "b"}, "infoSections": [{"id": "keep"}]}}]

def test_reviewed_category_membership_protects_system_category_and_checks_identity():
    calls = []
    app = "215238eb-22a5-4c36-9e7b-e7c08025e04e"
    def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"categoryId": "all"})
        payload = json.loads(request.content)
        assert payload == {"items": [{"catalogItemId": "parent", "appId": app}],
                           "treeReference": {"appNamespace": "@wix/stores"}}
        if request.url.path.endswith("list-categories-for-items"):
            return httpx.Response(200, json={"categoriesForItems": [{"item": payload["items"][0],
                "directCategoryIds": ["all", "old"], "indirectCategoryIds": ["ancestor"]}]})
        return httpx.Response(200, json={"results": [{"itemMetadata": {"item": payload["items"][0], "success": True}}],
            "bulkActionMetadata": {"totalSuccesses": 1, "totalFailures": 0}})
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.get_direct_category_ids("parent") == ["all", "old"]
    with pytest.raises(ValueError, match="protected"):
        client.patch_reviewed_category_membership("parent", "all", add=False, system_category_id="all")
    client.patch_reviewed_category_membership("parent", "new", add=True, system_category_id="all")
    assert calls[-1] == ("POST", "/categories/v1/bulk/categories/new/add-items")


def test_category_membership_timeout_is_never_retried():
    calls = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"categoryId": "all"})
        calls.append(request.url.path)
        raise httpx.ReadTimeout("unknown outcome", request=request)
    client = WixProductDetailsClient(secret_service=_Secrets(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(httpx.ReadTimeout):
        client.patch_reviewed_category_membership("parent", "old", add=False, system_category_id="all")
    assert calls == ["/categories/v1/bulk/categories/old/remove-items"]


def test_reviewed_media_upload_uses_binary_put_without_api_credentials(monkeypatch):
    import json
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("generate-upload-url"):
            body = json.loads(request.content)
            assert body["private"] is True and body["sizeInBytes"] == "8"
            assert request.headers.get("Authorization")
            return httpx.Response(200, json={"uploadUrl": "https://upload.wixmp.com/upload/synthetic"})
        if request.method == "PUT":
            assert request.url.host == "upload.wixmp.com"
            assert "Authorization" not in request.headers and "wix-site-id" not in request.headers
            assert request.content == b"%PDF-1.4"
            return httpx.Response(200, json={"file": {"id": "file-1"}})
        assert request.url.params["fileId"] == "file-1"
        return httpx.Response(200, json={"file": {"id": "file-1", "private": True, "operationStatus": "READY"}})

    monkeypatch.setattr(httpx, "Client", _with_transport(httpx.MockTransport(handler)))
    client = _client()
    assert client.upload_reviewed_media(content=b"%PDF-1.4", filename="score.pdf", mime_type="application/pdf",
        private=True, correlation_id="review") == "file-1"
    assert client.get_media_descriptor("file-1")["private"] is True
    assert [call.method for call in calls] == ["POST", "PUT", "GET"]


def test_reviewed_media_rejects_unexpected_host_without_upload(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"uploadUrl": "https://example.invalid/upload/synthetic"})

    monkeypatch.setattr(httpx, "Client", _with_transport(httpx.MockTransport(handler)))
    client = _client()
    with pytest.raises(RuntimeError, match="outcome unconfirmed"):
        client.upload_reviewed_media(content=b"image", filename="cover.jpg", mime_type="image/jpeg",
            private=False, correlation_id="review")
    with pytest.raises(ValueError):
        client.upload_reviewed_media(content=b"pdf", filename="score.pdf", mime_type="application/pdf",
            private=False, correlation_id="review")
    assert len(calls) == 1


def test_reviewed_large_private_pdf_resumes_same_tus_session(monkeypatch):
    import base64
    import json
    content = b"pdf" * (4 * 1024 * 1024)
    calls = []
    token = "t" * 3520
    received = bytearray()
    failed = False

    def handler(request):
        nonlocal failed
        calls.append((request.method, request.url.host))
        if request.url.path.endswith("generate-resumable-upload-url"):
            body = json.loads(request.content)
            assert body == {"mimeType": "application/pdf", "fileName": "score.pdf",
                "sizeInBytes": str(len(content)), "private": True, "uploadProtocol": "TUS"}
            return httpx.Response(200, json={"uploadProtocol": "TUS", "uploadUrl": "https://upload.wixmp.com/upload/tus", "uploadToken": token})
        assert request.url.host == "upload.wixmp.com"
        assert "Authorization" not in request.headers and "wix-site-id" not in request.headers
        if request.method == "POST":
            metadata = dict(pair.split(" ", 1) for pair in request.headers["Upload-Metadata"].split(","))
            assert base64.b64decode(metadata["token"]) == token.encode()
            assert request.headers["Upload-Length"] == str(len(content))
            return httpx.Response(201, headers={"Location": "/upload/tus/session"})
        if request.method == "PATCH":
            assert int(request.headers["Upload-Offset"]) == len(received)
            if not failed:
                failed = True
                received.extend(request.content[:1024])
                raise httpx.ReadTimeout("partial chunk", request=request)
            received.extend(request.content)
            return httpx.Response(204, headers={"Upload-Offset": str(len(received))})
        if request.method == "HEAD":
            return httpx.Response(200, headers={"Upload-Offset": str(len(received)), "Upload-Length": str(len(content))})
        assert request.method == "PUT" and request.url.path == "/upload/tus/" + token
        assert bytes(received) == content
        return httpx.Response(200, json={"file": {"id": "private-large"}})

    monkeypatch.setattr(httpx, "Client", _with_transport(httpx.MockTransport(handler)))
    client = _client()
    assert client.upload_reviewed_media(content=content, filename="score.pdf", mime_type="application/pdf",
        private=True, correlation_id="review") == "private-large"
    assert [method for method, _ in calls].count("POST") == 2
    assert [method for method, _ in calls].count("HEAD") == 1
    assert [method for method, _ in calls].count("PUT") == 1


@pytest.mark.parametrize("failure", ["foreign_location", "invalid_offset", "final_timeout"])
def test_tus_never_recreates_or_repeats_finalization(failure):
    from xw_office.services.wix.resumable_upload import upload_tus
    calls = []
    def handler(request):
        calls.append(request.method)
        assert request.url.host == "upload.wixmp.com"
        if request.method == "POST":
            location = "https://example.invalid/session" if failure == "foreign_location" else "/upload/tus/session"
            return httpx.Response(201, headers={"Location": location})
        if request.method == "PATCH":
            return httpx.Response(204, headers={"Upload-Offset": "99" if failure == "invalid_offset" else "3"})
        if request.method == "PUT":
            raise httpx.ReadTimeout("unknown", request=request)
        raise AssertionError("unexpected request")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises((ValueError, RuntimeError, httpx.ReadTimeout)):
            upload_tus(client, endpoint="https://upload.wixmp.com/upload/tus", token="test",
                content=b"pdf", filename="score.pdf", mime_type="application/pdf")
    assert calls == {"foreign_location": ["POST"], "invalid_offset": ["POST", "PATCH"],
                     "final_timeout": ["POST", "PATCH", "PUT"]}[failure]


def test_mixed_not_found_and_transport_error_is_not_confirmed_absence():
    from xw_office.services.wix.product_details_client import _raw_fetch_failure
    result = _raw_fetch_failure([404], ["ReadTimeout"], False)
    assert result["state"] == "temporary_error"
    assert _raw_fetch_failure([404], [], True)["state"] == "invalid_response"

def test_create_digital_requires_file_before_provider_write():
    requests = []
    def handler(request):
        requests.append(request)
        if "query" in str(request.url):
            return httpx.Response(200,json={"products":[]})
        return httpx.Response(200,json={"product":{"id":"digital-test"}})
    original = httpx.Client
    httpx.Client = _with_transport(httpx.MockTransport(handler))
    try:
        client = _client()
        with pytest.raises(WixProductCreateError,match="verified private sales PDF"):
            client.create_product(name="Test",sku="PDF",product_type="digital",price="12.90")
        assert len(requests)==1
        identity,version=client.create_product(name="Test",sku="PDF",product_type="digital",price="12.90",digital_file_id="private.pdf")
        assert identity=="digital-test" and version==CatalogVersion.V3
        data=json.loads(requests[-1].content)["product"]
        assert data["visible"] is False and data["variantsInfo"]["variants"][0]["digitalProperties"]=={"digitalFile":{"id":"private.pdf"}}
        assert data["variantsInfo"]["variants"][0]["visible"] is False
    finally:
        httpx.Client=original
