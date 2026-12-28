from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep
from typing import Any
import httpx
import pytest

from xw_office.services.wix.client import WixOrdersClient
from xw_office.services.wix.client import _parse_order_line_item
from xw_office.services.wix.order_cache import WixOrderCache
from xw_office.services.wix.order_payments import parse_order_payment_details


class _Secrets:
    def get_secret(self, key: str) -> str:
        return {"WIX_API_KEY": "key", "WIX_SITE_ID": "site", "WIX_ACCOUNT_ID": ""}.get(key, "")


def test_copilot_exact_order_search_visits_all_pages_and_preserves_numbers() -> None:
    import json

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ecom/v1/orders/search"
        assert request.headers["wix-site-id"] == "site"
        search = json.loads(request.content)["search"]
        if "cursor" not in search["cursorPaging"]:
            assert search["filter"] == {"number": {"$eq": "00123"}}
            return httpx.Response(200, json={"orders": [{"id": "one", "number": "00123"}],
                "metadata": {"count": 1, "cursors": {"next": "next"}, "hasNext": True}})
        assert search["cursorPaging"]["cursor"] == "next"
        return httpx.Response(200, json={"orders": [{"id": "two", "number": "00123"}],
            "metadata": {"count": 1, "hasNext": False}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        client = WixOrdersClient(secret_service=_Secrets(), http_client=transport)  # type: ignore[arg-type]
        assert [row["id"] for row in client.search_exact_orders("00123")] == ["one", "two"]


def test_copilot_exact_order_search_rejects_missing_second_page() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"orders": [{"id": "one", "number": "12345"}],
            "metadata": {"count": 1, "hasNext": True}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        client = WixOrdersClient(secret_service=_Secrets(), http_client=transport)  # type: ignore[arg-type]
        with pytest.raises(RuntimeError, match="cursor"):
            client.search_exact_orders("12345")


def test_copilot_fulfillments_use_documented_nested_response() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ecom/v1/fulfillments/orders/order-1"
        return httpx.Response(200, json={"orderWithFulfillments": {"orderId": "order-1",
            "fulfillments": [{"id": "f-1", "lineItems": [{"id": "line-1", "quantity": 2}]}]}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        client = WixOrdersClient(secret_service=_Secrets(), http_client=transport)  # type: ignore[arg-type]
        assert client.read_order_fulfillments("order-1")[0]["id"] == "f-1"


def test_sheet_music_print_countries_reads_the_current_public_country_list() -> None:
    responses = iter([{"countries": ["DE", "US"]}, {"countries": ["DE", "PT"]}, {"error": "unavailable"}])

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/_functions/xw_sheet_music_print_destinations"
        assert "Authorization" not in request.headers
        return httpx.Response(200, json=next(responses))

    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        client = WixOrdersClient(secret_service=_Secrets(), http_client=transport)  # type: ignore[arg-type]
        assert client.sheet_music_print_countries() == {"DE", "US"}
        assert client.sheet_music_print_countries() == {"DE", "PT"}
        with pytest.raises(ValueError, match="Invalid sheet music shipping destinations"):
            client.sheet_music_print_countries()


def test_concurrent_cold_resolves_share_one_upstream_lookup() -> None:
    client = WixOrdersClient(secret_service=_Secrets())  # type: ignore[arg-type]
    calls = 0

    def search(field: str, value: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        assert field == "number"
        assert value == "20999"
        sleep(0.08)
        return {"id": "order-1", "number": value, "lineItems": []}

    client._search_order_by_field = search  # type: ignore[method-assign]

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(client.resolve_order, ["20999", "20999", "20999"]))

    assert calls == 1
    assert [result["id"] for result in results] == ["order-1", "order-1", "order-1"]


@pytest.mark.parametrize("stale_cache", [False, True])
def test_uuid_lookup_rejects_foreign_order_and_retries(tmp_path, stale_cache: bool) -> None:
    reference = "11111111-2222-3333-4444-555555555555"
    foreign = {"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "number": "20200"}
    cache = WixOrderCache(tmp_path / "cache.sqlite")
    if stale_cache:
        cache.put_order(site_id="site", account_id="", reference=reference, order=foreign)
    replies = iter([foreign, {"id": reference, "number": "20201"}])

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith(reference)
        return httpx.Response(200, json={"order": next(replies)})

    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        client = WixOrdersClient(secret_service=_Secrets(), http_client=transport, order_cache=cache)  # type: ignore[arg-type]
        assert client.resolve_order(reference) == {}
        assert client.resolve_order(reference)["id"] == reference
        assert client.resolve_order(reference)["id"] == reference


def test_raw_order_is_cached_before_optional_category_enrichment_finishes(tmp_path) -> None:
    cache = WixOrderCache(tmp_path / "cache.sqlite")
    enrichment_started = Event()
    release_enrichment = Event()

    class _SlowProductDetails:
        def get_product(self, _product_id: str):
            enrichment_started.set()
            assert release_enrichment.wait(timeout=1)
            return None

    client = WixOrdersClient(
        secret_service=_Secrets(),  # type: ignore[arg-type]
        order_cache=cache,
        product_details_client=_SlowProductDetails(),  # type: ignore[arg-type]
    )
    client._search_order_by_field = lambda _field, value: {  # type: ignore[method-assign]
        "id": "order-2",
        "number": value,
        "lineItems": [{"catalogReference": {"catalogItemId": "product-1"}}],
    }

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.resolve_order, "21000")
        assert enrichment_started.wait(timeout=1)
        cached = cache.get_order(site_id="site", account_id="", reference="21000")
        assert cached is not None
        assert cached.order["id"] == "order-2"
        release_enrichment.set()
        assert future.result(timeout=1)["id"] == "order-2"


def test_latest_shipping_address_uses_newest_matching_cached_order(tmp_path, monkeypatch) -> None:
    cache = WixOrderCache(tmp_path / "cache.sqlite")

    def order(number: str, created: str, street: str) -> dict[str, Any]:
        return {
            "id": f"id-{number}",
            "number": number,
            "createdDate": created,
            "buyerInfo": {"email": "max@example.test", "firstName": "Max", "lastName": "Muster"},
            "shippingInfo": {
                "logistics": {
                    "shippingDestination": {
                        "address": {"addressLine": street, "postalCode": "1010", "city": "Wien", "country": "AT"},
                        "contactDetails": {"firstName": "Max", "lastName": "Muster"},
                    }
                }
            },
        }

    cache.put_order(site_id="site", account_id="account", reference="100", order=order("100", "2026-01-01", "Altweg 1"))
    cache.put_order(site_id="site", account_id="account", reference="200", order=order("200", "2026-07-01", "Neuweg 2"))

    class _Secrets:
        def get_secret(self, key: str) -> str:
            return {"WIX_API_KEY": "key", "WIX_SITE_ID": "site", "WIX_ACCOUNT_ID": "account"}.get(key, "")

    client = WixOrdersClient(secret_service=_Secrets(), order_cache=cache)  # type: ignore[arg-type]
    monkeypatch.setattr(client, "_search_orders", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("API must not be called")))

    result = client.resolve_latest_shipping_address(customer_name="Max Muster", email="max@example.test")

    assert result["order_number"] == "200"
    assert "Neuweg 2" in result["address_lines"]
    assert result["source"] == "wix-customer-cache"


def test_pick_exact_order_match_uses_exact_number() -> None:
    orders: list[dict[str, Any]] = [
        {"id": "a", "number": "20463"},
        {"id": "b", "number": "20460"},
    ]

    picked = WixOrdersClient._pick_exact_order_match("20460", orders)  # noqa: SLF001

    assert picked.get("id") == "b"


def test_line_item_is_digital_detects_wix_item_type_flags() -> None:
    assert WixOrdersClient.line_item_is_digital({"itemType": {"preset": "DIGITAL"}})
    assert WixOrdersClient.line_item_is_digital({"physicalProperties": {"shippable": False}})
    assert WixOrdersClient.line_item_is_digital({"productType": "digital"})
    assert not WixOrdersClient.line_item_is_digital({"itemType": {"preset": "PHYSICAL"}})


def test_wix_order_normalizers_tolerate_null_optional_payload_nodes() -> None:
    line_item = _parse_order_line_item(
        {
            "id": "line-1",
            "catalogReference": None,
            "physicalProperties": None,
            "itemType": None,
        }
    )

    assert line_item.line_item_id == "line-1"
    assert line_item.sku == ""
    assert WixOrdersClient.line_item_is_digital(
        {"itemType": None, "physicalProperties": None}
    ) is False
    address = WixOrdersClient._shipping_address_parts_from_order(  # noqa: SLF001
        {"buyerInfo": None, "shippingInfo": None}
    )
    assert address["name"] == ""
    assert address["street1"] == ""
    assert address["postal_code"] == ""
    assert WixOrdersClient._physical_fulfillment_line_items_from_order(  # noqa: SLF001
        {"lineItems": None}
    ) == []


def test_is_reference_digital_only_checks_all_line_items() -> None:
    class _Client(WixOrdersClient):
        def __init__(self) -> None:
            pass

        def _resolve_order(self, reference: str, *, use_cache: bool = True) -> dict[str, Any]:
            if reference == "all-digital":
                return {
                    "lineItems": [
                        {"itemType": {"preset": "DIGITAL"}},
                        {"physicalProperties": {"shippable": "false"}},
                    ]
                }
            if reference == "mixed":
                return {
                    "lineItems": [
                        {"itemType": {"preset": "DIGITAL"}},
                        {"itemType": {"preset": "PHYSICAL"}},
                    ]
                }
            return {}

    client = _Client()

    assert client.is_reference_digital_only("all-digital") is True
    assert client.is_reference_digital_only("mixed") is False
    assert client.is_reference_digital_only("missing") is False


def test_is_reference_manual_digital_license_requires_paylink_custom_item() -> None:
    class _Client(WixOrdersClient):
        def __init__(self) -> None:
            pass

        def _resolve_order(self, reference: str, *, use_cache: bool = True) -> dict[str, Any]:
            if reference == "regular-digital":
                return {
                    "lineItems": [
                        {
                            "itemType": {"preset": "DIGITAL"},
                            "digitalFile": {"id": "file-1"},
                            "physicalProperties": {"shippable": False},
                        }
                    ]
                }
            if reference == "paylink-digital":
                return {
                    "lineItems": [
                        {
                            "itemType": {"custom": "PAYLINK_ITEM"},
                            "customLineItem": True,
                            "physicalProperties": {"shippable": False},
                        }
                    ]
                }
            if reference == "paylink-physical":
                return {
                    "lineItems": [
                        {
                            "itemType": {"custom": "PAYLINK_ITEM"},
                            "customLineItem": True,
                            "physicalProperties": {"shippable": True},
                        }
                    ]
                }
            return {}

    client = _Client()

    assert client.is_reference_manual_digital_license("regular-digital") is False
    assert client.is_reference_manual_digital_license("paylink-digital") is True
    assert client.is_reference_manual_digital_license("paylink-physical") is False


def test_manual_license_contract_covers_both_website_flows_without_mixing_physical_orders() -> None:
    score = {
        "productName": {"original": "Unreleased arrangement"},
        "physicalProperties": {"sku": "XW-010", "shippable": True},
        "customTextFields": [{"title": "Name des Stückes / der Stücke", "value": "Example"}],
    }
    handling = {
        "productName": {"original": "Digital Delivery Handling"},
        "physicalProperties": {"sku": "XW-033", "shippable": True},
    }
    other = {"productName": {"original": "Paper score"}, "physicalProperties": {"sku": "XW-123"}}
    legacy = {"lineItems": [score, handling]}
    mixed = {"lineItems": [score, handling, other]}
    pure_physical = {"lineItems": [score]}
    paylink = {"lineItems": [
        {"name": "Example published piece", "itemType": {"custom": "PAYLINK_ITEM"},
         "physicalProperties": {"sku": "XW-123", "shippable": False}},
        {"name": "Digital Delivery Handling", "itemType": {"custom": "PAYLINK_ITEM"},
         "physicalProperties": {"sku": "XW-033", "shippable": False}},
    ]}
    assert WixOrdersClient.order_requires_manual_license(legacy)
    assert WixOrdersClient.order_is_digital_only(legacy)
    assert WixOrdersClient.order_requires_manual_license(paylink)
    assert WixOrdersClient.order_is_digital_only(paylink)
    native = {"lineItems": [
        {**line, "itemType": {"custom": "XW_LICENSED_SHEET_MUSIC"}} for line in paylink["lineItems"]
    ]}
    assert WixOrdersClient.order_requires_manual_license(native)
    assert WixOrdersClient.order_is_digital_only(native)
    assert not WixOrdersClient.order_requires_manual_license(mixed)
    assert not WixOrdersClient.order_is_digital_only(mixed)
    assert not WixOrdersClient.order_requires_manual_license(pure_physical)
    assert not WixOrdersClient.order_requires_manual_license({"lineItems": paylink["lineItems"][:1]})

    class Client(WixOrdersClient):
        def __init__(self) -> None:
            pass

        def _resolve_order(self, reference: str, *, use_cache: bool = True) -> dict[str, Any]:
            return mixed if reference == "mixed" else legacy

    assert Client().is_reference_mixed_legacy_license("mixed")
    assert not Client().is_reference_mixed_legacy_license("legacy")


def test_best_address_lines_prefers_shipping_then_billing() -> None:
    order_shipping = {
        "buyerInfo": {"firstName": "Max", "lastName": "Mustermann"},
        "shippingInfo": {
            "shippingDestination": {
                "addressLine1": "Musterstrasse 1",
                "postalCode": "1010",
                "city": "Wien",
                "country": "AT",
            }
        },
        "billingInfo": {
            "contactDetails": {"company": "Fallback GmbH"},
            "address": {"addressLine1": "Fallbackweg 9"},
        },
    }
    lines = WixOrdersClient.best_address_lines_from_order(order_shipping)
    assert lines[0] == "Max Mustermann"
    assert "Musterstrasse 1" in lines
    assert "AUSTRIA" in lines

    order_billing_only = {
        "billingInfo": {
            "contactDetails": {"company": "Billing GmbH"},
            "address": {
                "addressLine1": "Rechnungsweg 7",
                "postalCode": "5020",
                "city": "Salzburg",
                "country": "AT",
            },
        }
    }
    lines2 = WixOrdersClient.best_address_lines_from_order(order_billing_only)
    assert lines2[0] == "Billing GmbH"
    assert "Rechnungsweg 7" in lines2
    assert "AUSTRIA" in lines2


def test_billing_address_lines_always_use_billing_address_when_shipping_differs() -> None:
    order = {
        "shippingInfo": {
            "shippingDestination": {
                "address": {
                    "addressLine1": "Lieferweg 9",
                    "postalCode": "1010",
                    "city": "Wien",
                    "countryCode": "AT",
                }
            }
        },
        "billingInfo": {
            "contactDetails": {"firstName": "Lennart", "lastName": "Graf"},
            "address": {
                "addressLine1": "Rechnungsweg 7",
                "postalCode": "5020",
                "city": "Salzburg",
                "countryCode": "AT",
            },
        },
    }

    assert WixOrdersClient.billing_address_lines_from_order(order) == [
        "Lennart Graf",
        "Rechnungsweg 7",
        "5020 Salzburg",
        "AUSTRIA",
    ]


def test_invoice_address_uses_matching_current_shipping_location_when_billing_is_incomplete() -> None:
    order = {
        "billingInfo": {
            "contactDetails": {"firstName": "Lennart", "lastName": "Graf"},
            "address": {"country": "DE", "countryFullname": "Deutschland"},
        },
        "shippingInfo": {
            "logistics": {
                "shippingDestination": {
                    "contactDetails": {"firstName": "Lennart", "lastName": "Graf"},
                    "address": {
                        "streetAddress": {"name": "Auerdorfl", "number": "16"},
                        "postalCode": "20038",
                        "city": "Berchtesgaden",
                        "country": "DE",
                    },
                }
            }
        },
    }

    assert WixOrdersClient.invoice_address_lines_from_order(order) == [
        "Lennart Graf",
        "Auerdorfl 16",
        "20038 Berchtesgaden",
        "GERMANY",
    ]


def test_invoice_address_does_not_use_shipping_for_a_different_recipient() -> None:
    order = {
        "billingInfo": {
            "contactDetails": {"firstName": "Max", "lastName": "Kaufmann"},
            "address": {"country": "AT"},
        },
        "shippingInfo": {
            "shippingDestination": {
                "contactDetails": {"firstName": "Eva", "lastName": "Empfang"},
                "address": {
                    "addressLine1": "Lieferweg 9",
                    "postalCode": "1010",
                    "city": "Wien",
                    "country": "AT",
                },
            }
        },
    }

    assert WixOrdersClient.invoice_address_lines_from_order(order) == [
        "Max Kaufmann",
        "AUSTRIA",
    ]


def test_invoice_address_does_not_use_shipping_from_a_different_country() -> None:
    order = {
        "billingInfo": {
            "contactDetails": {"firstName": "Max", "lastName": "Kaufmann"},
            "address": {"country": "DE"},
        },
        "shippingInfo": {
            "shippingDestination": {
                "contactDetails": {"firstName": "Max", "lastName": "Kaufmann"},
                "address": {
                    "addressLine1": "Lieferweg 9",
                    "postalCode": "1010",
                    "city": "Wien",
                    "country": "AT",
                },
            }
        },
    }

    assert WixOrdersClient.invoice_address_lines_from_order(order) == [
        "Max Kaufmann",
        "GERMANY",
    ]


def test_invoice_address_does_not_invent_location_for_digital_order() -> None:
    order = {
        "billingInfo": {
            "contactDetails": {"firstName": "Digital", "lastName": "Buyer"},
            "address": {"country": "DE"},
        }
    }

    assert WixOrdersClient.invoice_address_lines_from_order(order) == [
        "Digital Buyer",
        "GERMANY",
    ]


def test_order_summary_preserves_billing_company_and_contact_for_licensing() -> None:
    order = {
        "number": "20999",
        "billingInfo": {
            "contactDetails": {
                "firstName": "Sienamarie",
                "lastName": "Fox",
                "company": "University of Florida",
            },
            "address": {
                "addressLine1": "PO Box 117007",
                "postalCode": "32611-7007",
                "city": "Gainesville",
                "countryCode": "US",
            },
        },
    }

    summary = WixOrdersClient._summary_from_order(order)  # noqa: SLF001

    assert summary["wix_customer_company"] == "University of Florida"
    assert summary["wix_customer_person_name"] == "Sienamarie Fox"
    assert summary["wix_customer_name"] == "University of Florida / Sienamarie Fox"
    assert summary["wix_billing_country_code"] == "US"


def test_best_address_lines_supports_nested_shipping_address_variants() -> None:
    order = {
        "shippingInfo": {
            "shipmentDetails": {
                "firstName": "Jakob",
                "lastName": "Aichberger",
            },
            "shippingDestination": {
                "address": {
                    "addressLine1": "Wolfsbacher Straße 12",
                    "postalCode": "3354",
                    "city": "Wolfsbach",
                    "countryCode": "AT",
                }
            },
        }
    }

    lines = WixOrdersClient.best_address_lines_from_order(order)

    assert lines == [
        "Jakob Aichberger",
        "Wolfsbacher Straße 12",
        "3354 Wolfsbach",
        "AUSTRIA",
    ]


def test_shipping_address_lines_include_company_and_contact_name() -> None:
    order = {
        "shippingInfo": {
            "shippingDestination": {
                "contactDetails": {
                    "firstName": "Franz",
                    "lastName": "Muster",
                    "company": "Muster Musik GmbH",
                },
                "address": {
                    "addressLine": "Hauptstrasse 9",
                    "postalCode": "8010",
                    "city": "Graz",
                    "countryCode": "AT",
                },
            }
        }
    }

    lines = WixOrdersClient.shipping_address_lines_from_order(order)

    assert lines == [
        "Muster Musik GmbH",
        "Franz Muster",
        "Hauptstrasse 9",
        "8010 Graz",
        "AUSTRIA",
    ]


def test_shipping_address_lines_read_nested_shipping_address_payload() -> None:
    order = {
        "shippingInfo": {
            "shippingAddress": {
                "name": "Dr. Werner Scheitzeneider",
                "address": {
                    "addressLine1": "Hauptstrasse 15",
                    "postalCode": "8912",
                    "city": "Admont",
                    "countryCode": "AT",
                },
            }
        }
    }

    lines = WixOrdersClient.shipping_address_lines_from_order(order)

    assert lines == [
        "Dr. Werner Scheitzeneider",
        "Hauptstrasse 15",
        "8912 Admont",
        "AUSTRIA",
    ]


def test_best_address_lines_falls_back_when_shipping_only_has_name() -> None:
    order = {
        "shippingInfo": {
            "shippingAddress": {
                "name": "Dr. Werner Scheitzeneider",
            }
        },
        "billingInfo": {
            "contactDetails": {"firstName": "Werner", "lastName": "Scheitzeneider"},
            "address": {
                "addressLine1": "Rechnungsweg 7",
                "postalCode": "5020",
                "city": "Salzburg",
                "countryCode": "AT",
            },
        },
    }

    lines = WixOrdersClient.best_address_lines_from_order(order)

    assert lines == [
        "Werner Scheitzeneider",
        "Rechnungsweg 7",
        "5020 Salzburg",
        "AUSTRIA",
    ]


def test_resolve_order_address_lines_refreshes_name_only_shipping() -> None:
    class _Client(WixOrdersClient):
        def __init__(self) -> None:
            self.calls: list[bool] = []

        def has_credentials(self) -> bool:
            return True

        def _resolve_order(
            self,
            reference: str,
            *,
            use_cache: bool = True,
            cancel_token: object | None = None,
        ) -> dict[str, Any]:
            self.calls.append(use_cache)
            if use_cache:
                return {
                    "shippingInfo": {
                        "shippingAddress": {"name": "Dr. Werner Scheitzeneider"}
                    }
                }
            return {
                "shippingInfo": {
                    "shippingAddress": {
                        "name": "Dr. Werner Scheitzeneider",
                        "address": {
                            "addressLine1": "Hauptstrasse 15",
                            "postalCode": "8912",
                            "city": "Admont",
                            "countryCode": "AT",
                        },
                    }
                }
            }

    client = _Client()

    lines = client.resolve_order_address_lines("12345")

    assert lines == [
        "Dr. Werner Scheitzeneider",
        "Hauptstrasse 15",
        "8912 Admont",
        "AUSTRIA",
    ]
    assert client.calls == [True, False]


def test_shipping_address_lines_translate_german_country_for_label() -> None:
    order = {
        "buyerInfo": {"firstName": "Nora", "lastName": "Nord"},
        "shippingInfo": {
            "shippingDestination": {
                "address": {
                    "addressLine": "Fjordveien 7",
                    "postalCode": "5003",
                    "city": "Bergen",
                    "countryName": "Norwegen",
                },
            }
        },
    }

    lines = WixOrdersClient.shipping_address_lines_from_order(order)

    assert lines[-1] == "NORWAY"


def test_best_address_lines_merges_structured_street_address_number() -> None:
    order = {
        "buyerInfo": {"firstName": "Florian", "lastName": "Brandner"},
        "shippingInfo": {
            "shippingDestination": {
                "contactDetails": {"firstName": "Florian", "lastName": "Brandner"},
                "streetAddress": {"name": "Auerdörfl", "number": "16", "apt": ""},
                "postalCode": "20038",
                "city": "Berchtesgaden",
                "countryCode": "DE",
            }
        },
        "billingInfo": {
            "address": {
                "streetAddress": {"name": "Auerdörfl", "number": "16"},
                "postalCode": "20038",
                "city": "Berchtesgaden",
                "countryCode": "DE",
            }
        },
    }

    lines = WixOrdersClient.best_address_lines_from_order(order)

    assert lines == [
        "Florian Brandner",
        "Auerdörfl 16",
        "20038 Berchtesgaden",
        "GERMANY",
    ]

    summary = WixOrdersClient._summary_from_order(order)  # noqa: SLF001

    assert summary["wix_shipping_name"] == "Florian Brandner"
    assert summary["wix_shipping_street"] == "Auerdörfl 16"
    assert summary["wix_billing_street"] == "Auerdörfl 16"
    assert summary["wix_billing_city"] == "Berchtesgaden"
    assert summary["wix_billing_country"] == "Germany"

    buyer_only = {
        "buyerInfo": {"firstName": "Buyer", "lastName": "Only"},
        "shippingInfo": {
            "shippingDestination": {
                "streetAddress": {"name": "Auerdörfl", "number": "16"},
                "postalCode": "20038",
                "city": "Berchtesgaden",
                "countryCode": "DE",
            }
        },
    }
    buyer_summary = WixOrdersClient._summary_from_order(buyer_only)  # noqa: SLF001
    assert buyer_summary["wix_shipping_name"] == "Buyer Only"


def test_physical_fulfillment_line_items_from_order_skips_digital_items() -> None:
    order = {
        "lineItems": [
            {"id": "phys-1", "quantity": 2, "itemType": {"preset": "PHYSICAL"}},
            {"id": "digital-1", "quantity": 1, "itemType": {"preset": "DIGITAL"}},
            {"id": "phys-2", "quantity": "3", "physicalProperties": {"shippable": True}},
        ]
    }

    items = WixOrdersClient._physical_fulfillment_line_items_from_order(order)  # noqa: SLF001

    assert items == [
        {"id": "phys-1", "quantity": 2},
        {"id": "phys-2", "quantity": 3},
    ]


def test_resolve_order_queries_supported_number_field_once() -> None:
    searches: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = request.read().decode("utf-8")
        searches.append(payload)
        assert '"number"' in payload
        assert '"orderNumber"' not in payload
        return httpx.Response(200, json={"orders": []})

    class _SecretService:
        def get_secret(self, name: str) -> str:
            values = {
                "WIX_API_KEY": "key",
                "WIX_SITE_ID": "site",
                "WIX_ACCOUNT_ID": "",
            }
            return values.get(name, "")

    client = WixOrdersClient(secret_service=_SecretService())  # type: ignore[arg-type]
    original_client = httpx.Client

    class _Client(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    httpx.Client = _Client  # type: ignore[assignment]
    try:
        summary = client.resolve_order_summary("20348")
    finally:
        httpx.Client = original_client  # type: ignore[assignment]

    assert summary == {}
    assert len(searches) == 1


def test_resolve_order_summary_uses_persistent_cache(tmp_path, monkeypatch) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "orders": [
                    {
                        "id": "ord-cache-1",
                        "number": "20845",
                        "orderNumber": "20845",
                        "buyerInfo": {
                            "email": "cache@example.test",
                            "firstName": "Cache",
                            "lastName": "Kunde",
                        },
                    }
                ]
            },
        )

    class _SecretService:
        def get_secret(self, name: str) -> str:
            values = {
                "WIX_API_KEY": "key",
                "WIX_SITE_ID": "site",
                "WIX_ACCOUNT_ID": "",
            }
            return values.get(name, "")

    class _Client(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _Client)
    cache = WixOrderCache(tmp_path / "cache.sqlite")
    client = WixOrdersClient(secret_service=_SecretService(), order_cache=cache)  # type: ignore[arg-type]

    first = client.resolve_order_summary("20845")
    second = client.resolve_order_summary("20845")
    cache.clear()
    cache.put_missing(site_id="site", account_id="", reference="20845")
    after_negative_cache = client.resolve_order_summary("20845")

    assert first["wix_customer_email"] == "cache@example.test"
    assert second["wix_customer_name"] == "Cache Kunde"
    assert after_negative_cache == {}
    assert calls == 1


def test_dashboard_lookup_refreshes_cached_miss(tmp_path, monkeypatch) -> None:
    cache = WixOrderCache(tmp_path / "cache.sqlite")
    cache.put_missing(site_id="site", account_id="", reference="21568")
    client = WixOrdersClient(secret_service=_Secrets(), order_cache=cache)  # type: ignore[arg-type]
    calls = []

    def search(field: str, value: str) -> dict[str, Any]:
        calls.append((field, value))
        return {"id": "test-order-id", "number": value}

    monkeypatch.setattr(client, "_search_order_by_field", search)
    monkeypatch.setattr("xw_office.services.wix.client.time.sleep", lambda _seconds: None)
    expected = "https://manage.wix.com/dashboard/site/ecom-platform/order-details/test-order-id"
    assert client.resolve_order_dashboard_url("21568") == expected
    assert client.resolve_order_dashboard_url("21568") == expected
    assert calls == [("number", "21568")]


def test_fetch_order_payment_details_uses_top_level_provider_fields(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "orderTransactions": {
                    "paymentStatus": "PAID",
                    "provider": "mollie",
                    "paymentProviderTransactionId": "tr_order_top_level",
                    "paymentGatewayTransactionId": "tr_order_gateway",
                    "externalTransactionId": "tr_order_external",
                }
            },
        )

    class _SecretService:
        def get_secret(self, name: str) -> str:
            values = {
                "WIX_API_KEY": "key",
                "WIX_SITE_ID": "site",
                "WIX_ACCOUNT_ID": "",
            }
            return values.get(name, "")

    class _Client(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _Client)
    client = WixOrdersClient(secret_service=_SecretService())  # type: ignore[arg-type]

    details = client.fetch_order_payment_details("ord-123")

    assert details["provider"] == "mollie"
    assert details["paymentStatus"] == "PAID"
    assert details["providerTransactionId"] == "tr_order_top_level"
    assert details["providerTransactionIds"] == [
        "tr_order_top_level",
        "tr_order_gateway",
        "tr_order_external",
    ]


def test_fetch_order_payment_details_reads_current_wix_payment_provider(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "orderTransactions": {
                    "payments": [
                        {
                            "status": "APPROVED",
                            "createdDate": "2026-09-09T08:15:00Z",
                            "amount": {"amount": "29.90", "currency": "EUR"},
                            "regularPaymentDetails": {
                                "providerTransactionId": "08ede05f-1f9f-4c2a-a27a-2328b5fe5928",
                                "paymentProvider": "Stripe",
                                "paymentMethodId": "creditCard",
                            },
                        }
                    ]
                }
            },
        )

    class _SecretService:
        def get_secret(self, name: str) -> str:
            return {"WIX_API_KEY": "key", "WIX_SITE_ID": "site", "WIX_ACCOUNT_ID": ""}.get(name, "")

    class _Client(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _Client)
    client = WixOrdersClient(secret_service=_SecretService())  # type: ignore[arg-type]

    details = client.fetch_order_payment_details("ord-123")

    assert details["provider"] == "Stripe"
    assert details["paymentStatus"] == "APPROVED"
    assert details["providerTransactionId"] == "08ede05f-1f9f-4c2a-a27a-2328b5fe5928"
    assert details["amount"] == "29.90"


def test_order_payment_attempts_prioritize_approved_and_deduplicate_ids() -> None:
    details = parse_order_payment_details({"orderTransactions": [
        {"payments": [{"status": "DECLINED", "providerTransactionId": "failed"}]},
        {"payments": [
            {"status": "APPROVED", "amount": {"value": "29.90"}, "regularPaymentDetails": {
                "providerTransactionId": "approved", "gatewayTransactionId": "approved",
                "paymentProvider": "Stripe",
            }},
            {"status": "PAID", "providerTransactionId": "second"},
        ]},
    ]})
    assert details["providerTransactionIds"] == ["approved", "second", "failed"]
    assert details["providerTransactionId"] == "approved"
    assert details["paymentStatus"] == "APPROVED"
    assert details["provider"] == "Stripe"
    assert details["amount"] == "29.90"


def test_get_cached_order_summary_does_not_call_wix(tmp_path, monkeypatch) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={})

    class _SecretService:
        def get_secret(self, name: str) -> str:
            values = {
                "WIX_API_KEY": "key",
                "WIX_SITE_ID": "site",
                "WIX_ACCOUNT_ID": "",
            }
            return values.get(name, "")

    class _Client(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _Client)
    cache = WixOrderCache(tmp_path / "cache.sqlite")
    cache.put_order(
        site_id="site",
        account_id="",
        reference="20899",
        order={
            "id": "ord-cache-only",
            "number": "20899",
            "orderNumber": "20899",
            "lineItems": [
                {
                    "id": "line-1",
                    "productName": {"original": "Cache Produkt"},
                    "quantity": 2,
                    "physicalProperties": {"sku": "XW-CACHE-1"},
                }
            ],
            "buyerInfo": {
                "email": "cached-only@example.test",
                "firstName": "Cached",
                "lastName": "Only",
            },
            "buyerNote": "Bitte PLC pruefen",
        },
    )
    cache.put_order(
        site_id="site",
        account_id="",
        reference="20901",
        order={
            "id": "ord-cache-digital",
            "number": "20901",
            "lineItems": [
                {
                    "id": "line-digital",
                    "productName": {"original": "Digital Produkt"},
                    "quantity": 1,
                    "itemType": {"preset": "DIGITAL"},
                }
            ],
        },
    )
    client = WixOrdersClient(secret_service=_SecretService(), order_cache=cache)  # type: ignore[arg-type]

    summary = client.get_cached_order_summary("20899")
    items = client.get_cached_order_line_items("20899")
    missing_cache_entry = client.get_cached_order_summary("99999")
    cached_physical = client.get_cached_reference_digital_only("20899")
    cached_digital = client.get_cached_reference_digital_only("20901")
    cached_note = client.get_cached_order_buyer_note("20899")
    cache.put_missing(site_id="site", account_id="", reference="missing")
    cached_missing = client.get_cached_order_summary("missing")
    missing_items = client.get_cached_order_line_items("missing")
    missing_digital = client.get_cached_reference_digital_only("missing")

    assert summary is not None
    assert summary["wix_customer_email"] == "cached-only@example.test"
    assert items is not None
    assert len(items) == 1
    assert items[0].sku == "XW-CACHE-1"
    assert items[0].name == "Cache Produkt"
    assert items[0].qty == 2
    assert cached_physical is False
    assert cached_digital is True
    assert cached_note == "Bitte PLC pruefen"
    assert missing_cache_entry is None
    assert cached_missing == {}
    assert missing_items == []
    assert missing_digital is None
    assert calls == 0


def test_expired_persistent_order_snapshot_is_refreshed(tmp_path, monkeypatch) -> None:
    import sqlite3

    class _SecretService:
        def get_secret(self, name: str) -> str:
            return {"WIX_API_KEY": "key", "WIX_SITE_ID": "site", "WIX_ACCOUNT_ID": ""}.get(
                name, ""
            )

    cache = WixOrderCache(tmp_path / "cache.sqlite")
    cache.put_order(
        site_id="site",
        account_id="",
        reference="20899",
        order={"id": "order-1", "number": "20899", "customer": "Old name"},
    )
    with sqlite3.connect(cache.path) as connection:
        connection.execute("UPDATE wix_order_cache SET fetched_at = 0")

    client = WixOrdersClient(secret_service=_SecretService(), order_cache=cache)  # type: ignore[arg-type]
    refresh_calls: list[tuple[str, bool]] = []

    def refresh(reference: str, *, use_cache: bool) -> dict[str, object]:
        refresh_calls.append((reference, use_cache))
        return {"id": "order-1", "number": "20899", "customer": "Updated name"}

    monkeypatch.setattr(client, "_resolve_order_upstream", refresh)
    monkeypatch.setattr(
        client,
        "_summary_from_order",
        lambda order: {"wix_customer_name": str(order.get("customer") or "")},
    )

    summary = client.resolve_order_summary("20899")

    assert summary["wix_customer_name"] == "Updated name"
    assert refresh_calls == [("20899", True)]


def test_fetch_order_line_items_refreshes_incomplete_cache(tmp_path, monkeypatch) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "orders": [
                    {
                        "id": "ord-refreshed",
                        "number": "20900",
                        "orderNumber": "20900",
                        "lineItems": [
                            {
                                "id": "line-1",
                                "productName": {"original": "Refreshed Produkt"},
                                "quantity": 1,
                                "physicalProperties": {"sku": "XW-REFRESH"},
                            }
                        ],
                    }
                ]
            },
        )

    class _SecretService:
        def get_secret(self, name: str) -> str:
            values = {
                "WIX_API_KEY": "key",
                "WIX_SITE_ID": "site",
                "WIX_ACCOUNT_ID": "",
            }
            return values.get(name, "")

    class _Client(httpx.Client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _Client)
    cache = WixOrderCache(tmp_path / "cache.sqlite")
    cache.put_order(
        site_id="site",
        account_id="",
        reference="20900",
        order={
            "id": "ord-incomplete",
            "number": "20900",
            "orderNumber": "20900",
            "buyerInfo": {"email": "cached@example.test"},
        },
    )
    client = WixOrdersClient(secret_service=_SecretService(), order_cache=cache)  # type: ignore[arg-type]

    cached_items = client.get_cached_order_line_items("20900")
    items = client.fetch_order_line_items("20900")

    assert cached_items is None
    assert len(items) == 1
    assert items[0].sku == "XW-REFRESH"
    assert calls == 1


def test_parse_order_line_item_prefers_product_options_note() -> None:
    item = _parse_order_line_item(
        {
            "id": "line-1",
            "quantity": 1,
            "productName": {"original": "Polka"},
            "physicalProperties": {"sku": "XW-777"},
            "productOptions": [
                {
                    "name": {"translated": "Besetzung"},
                    "value": {"translated": "Mnozil Brass"},
                }
            ],
            "descriptionLines": [
                {
                    "name": {"translated": "Alt"},
                    "plainText": {"translated": "Nicht verwenden"},
                }
            ],
        }
    )

    assert item.note == "Besetzung: Mnozil Brass"


def test_parse_order_line_item_uses_product_variations_note_when_options_missing() -> None:
    item = _parse_order_line_item(
        {
            "id": "line-2",
            "quantity": 2,
            "productName": {"original": "Marsch"},
            "physicalProperties": {"sku": "XW-778"},
            "productVariations": [
                {
                    "name": {"translated": "Besetzung"},
                    "value": {"translated": "Böhmische Besetzung"},
                }
            ],
        }
    )

    assert item.note == "Besetzung: Böhmische Besetzung"


def test_parse_order_line_item_filters_rabatt_but_keeps_besetzung() -> None:
    item = _parse_order_line_item(
        {
            "id": "line-3",
            "quantity": 1,
            "productName": {"original": "Polka"},
            "physicalProperties": {"sku": "XW-779"},
            "productOptions": [
                {
                    "name": {"translated": "Besetzung"},
                    "value": {"translated": "Musikkapelle"},
                },
                {
                    "name": {"translated": "Rabatt"},
                    "value": {"translated": "B2B-Rabatt 30%"},
                },
            ],
        }
    )

    assert item.note == "Besetzung: Musikkapelle"


def test_parse_order_line_item_drops_rabatt_only_description_lines() -> None:
    item = _parse_order_line_item(
        {
            "id": "line-4",
            "quantity": 1,
            "productName": {"original": "Marsch"},
            "physicalProperties": {"sku": "XW-780"},
            "descriptionLines": [
                {
                    "name": {"translated": "Rabatt"},
                    "plainText": {"translated": "B2B-Rabatt 25%"},
                }
            ],
        }
    )

    assert item.note == ""


def test_parse_order_line_item_reads_enriched_category_label() -> None:
    item = _parse_order_line_item(
        {
            "id": "line-5",
            "quantity": 1,
            "productName": {"original": "Marsch"},
            "physicalProperties": {"sku": "XW-781"},
            "catalogReference": {"catalogItemId": "product-1"},
            "xwMainCategoryLabel": "Musikkapelle",
        }
    )

    assert item.catalog_item_id == "product-1"
    assert item.category_label == "Musikkapelle"


def test_parse_order_line_item_normalizes_wix_weight_and_currency_for_customs() -> None:
    item = _parse_order_line_item(
        {
            "quantity": 2,
            "productName": {"original": "Marsch"},
            "physicalProperties": {"sku": "XW-782", "weight": 1.5},
            "price": {"amount": "19.90"},
        },
        weight_unit="LB",
        currency="CHF",
    )

    assert item.unit_weight_kg == pytest.approx(0.680388555)
    assert item.unit_price_gross == pytest.approx(19.9)
    assert item.currency == "CHF"
    assert item.is_digital is False


def test_parse_order_line_item_marks_digital_items_for_customs_filtering() -> None:
    item = _parse_order_line_item(
        {
            "productName": {"original": "PDF Download"},
            "itemType": {"preset": "DIGITAL"},
            "price": {"amount": "9.90"},
        }
    )

    assert item.is_digital is True
    assert item.unit_weight_kg == 0.0


def test_parse_order_line_item_uses_discounted_transaction_value_for_customs() -> None:
    item = _parse_order_line_item(
        {
            "quantity": 2,
            "productName": {"original": "Polka"},
            "price": {"amount": "15.00"},
            "lineItemPrice": {"amount": "30.00"},
            "totalDiscount": {"amount": "6.00"},
        }
    )

    assert item.unit_price_gross == pytest.approx(12.0)


def test_parse_order_line_item_uses_unreleased_custom_piece_title() -> None:
    item = _parse_order_line_item(
        {
            "id": "line-xw-010",
            "quantity": 1,
            "productName": {"original": "Diverse Noten unveroeffentlicht"},
            "physicalProperties": {"sku": "XW-010"},
            "catalogReference": {
                "options": {
                    "customTextFields": {
                        "Name des Stueckes / der Stuecke": "Junelklaenge Marsch ",
                        "Sonstige Bemerkungen": "",
                    }
                }
            },
        }
    )

    assert item.name == "Junelklaenge Marsch"
    assert item.custom_piece_titles == ["Junelklaenge Marsch"]
    assert item.is_unreleased is True


def test_parse_order_line_item_keeps_each_multiline_unreleased_title() -> None:
    item = _parse_order_line_item(
        {
            "quantity": 2,
            "productName": {"original": "Diverse Noten unveroeffentlicht"},
            "physicalProperties": {"sku": "XW-010"},
            "catalogReference": {
                "options": {
                    "customTextFields": {
                        "Name des Stueckes / der Stuecke": "Gabriellas Song\nIn deinen Augen"
                    }
                }
            },
        }
    )

    assert item.name == "Gabriellas Song\nIn deinen Augen"
    assert item.custom_piece_titles == ["Gabriellas Song", "In deinen Augen"]


def test_cached_order_line_items_are_enriched_with_cached_category_label(tmp_path) -> None:
    class _SecretService:
        def get_secret(self, name: str) -> str:
            return {"WIX_API_KEY": "key", "WIX_SITE_ID": "site", "WIX_ACCOUNT_ID": ""}.get(name, "")

    cache = WixOrderCache(tmp_path / "cache.sqlite")
    cache.put_order(
        site_id="site",
        account_id="",
        reference="20910",
        order={
            "id": "order-1",
            "number": "20910",
            "lineItems": [
                {
                    "id": "line-1",
                    "quantity": 1,
                    "productName": {"original": "Polka"},
                    "physicalProperties": {"sku": "XW-779"},
                    "catalogReference": {"catalogItemId": "product-1"},
                }
            ],
        },
    )
    cache.put_product_category_label(
        site_id="site",
        account_id="",
        product_id="product-1",
        category_label="Böhmische Besetzung",
    )
    client = WixOrdersClient(secret_service=_SecretService(), order_cache=cache)  # type: ignore[arg-type]

    items = client.get_cached_order_line_items("20910")
    cached_order = cache.get_order(site_id="site", account_id="", reference="20910")

    assert items is not None
    assert items[0].category_label == "Böhmische Besetzung"
    assert cached_order is not None
    assert cached_order.order["lineItems"][0]["xwMainCategoryLabel"] == "Böhmische Besetzung"


def test_cached_plc_context_never_fetches_product_details(tmp_path) -> None:
    class _SecretService:
        def get_secret(self, name: str) -> str:
            return {"WIX_API_KEY": "key", "WIX_SITE_ID": "site", "WIX_ACCOUNT_ID": ""}.get(name, "")

    class _ProductDetails:
        def get_product(self, _product_id: str) -> object:
            raise AssertionError("cache-only PLC context must not fetch product details")

    cache = WixOrderCache(tmp_path / "cache.sqlite")
    cache.put_order(
        site_id="site",
        account_id="",
        reference="20911",
        order={
            "id": "order-plc",
            "number": "20911",
            "currency": "EUR",
            "buyerInfo": {"email": "buyer@example.test"},
            "shippingInfo": {
                "logistics": {
                    "shippingDestination": {
                        "address": {
                            "addressLine": "Teststrasse 1",
                            "postalCode": "8000",
                            "city": "Zuerich",
                            "country": "CH",
                        },
                        "contactDetails": {
                            "firstName": "Anna",
                            "lastName": "Muster",
                            "phone": "+41440000000",
                        },
                    }
                }
            },
            "lineItems": [
                {
                    "id": "line-1",
                    "quantity": 2,
                    "productName": {"original": "Polka"},
                    "physicalProperties": {"sku": "XW-780", "weight": 0.25},
                    "catalogReference": {"catalogItemId": "uncached-product"},
                    "price": {"amount": "12.50"},
                }
            ],
        },
    )
    client = WixOrdersClient(
        secret_service=_SecretService(),  # type: ignore[arg-type]
        order_cache=cache,
        product_details_client=_ProductDetails(),  # type: ignore[arg-type]
    )

    context = client.get_cached_plc_order_context("20911")

    assert context is not None
    assert context["meta"]["wix_order_number"] == "20911"  # type: ignore[index]
    assert context["shipping"]["phone"] == "+41440000000"  # type: ignore[index]
    assert len(context["items"]) == 1  # type: ignore[arg-type]
