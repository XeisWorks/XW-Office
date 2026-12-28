"""Tests for sevDesk invoice DTO parsing."""
import base64
from datetime import date, datetime, timedelta, timezone
import json
import httpx
import pytest

from xw_office.core.config import AppConfig
from xw_office.services.http_client import SevdeskConnection
from xw_office.services.sevdesk.invoice_client import InvoiceClient, InvoiceSummary


def test_invoice_summary_from_api_object() -> None:
    raw = {
        "id": 12,
        "invoiceNumber": "R-99",
        "invoiceDate": "2024-03-01",
        "create": "2024-03-01T08:15:00+01:00",
        "status": "200",
        "sumGross": 19.99,
        "contact": {"name": "Test GmbH"},
    }
    summary = InvoiceSummary.from_api_object(raw)
    assert summary.id == "12"
    assert summary.invoice_number == "R-99"
    assert summary.source_created_at == "2024-03-01T08:15:00+01:00"
    assert summary.status_code == 200
    assert summary.contact_name == "Test GmbH"
    row = summary.as_table_row()
    assert row["sevDesk"] == "R-99"
    assert row["WIX"] == "—"
    assert row["🔎"] == "🟠"
    assert row["Datum"] == "01.03.24"
    assert row["BETRAG"] == "19,99 €"
    assert "Test GmbH" in summary.detail_lines()
    assert summary.formatted_date == "01.03.2024"
    assert "19,99 €" in summary.formatted_brutto


def test_invoice_client_resolves_contact_name_from_contact_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/Contact/42")
        return httpx.Response(200, json={"objects": [{
            "name": "Muster GmbH", "surename": "Anna", "familyname": "Muster",
        }]})

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://example.test/api/v1"
    )
    invoice_client = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))
    assert invoice_client.fetch_contact_name("42") == "Muster GmbH | Anna Muster"


def test_invoice_summary_flags_delivery_override_and_sensitive_country() -> None:
    raw = {
        "id": 99,
        "invoiceNumber": "R-100",
        "invoiceDate": "2024-04-01",
        "status": 200,
        "sumGross": 49.0,
        "contact": {"name": "Risk Co"},
        "addressCountry": {"code": "RU"},
        "street": "Alpha 1",
        "zip": "1010",
        "city": "Wien",
        "deliveryStreet": "Beta 9",
        "deliveryZip": "9999",
        "deliveryCity": "Berlin",
        "buyerNote": "Bitte ohne Klingeln",
    }

    summary = InvoiceSummary.from_api_object(raw)
    assert summary.has_delivery_address_override is True
    assert summary.is_sensitive_country is True
    row = summary.as_table_row()
    assert row["Hinweise"] == "✎ ⌂ ⚠"
    assert row["__icons__Hinweise"] == ["note", "alternateshippingaddress", "country"]
    assert "Käufernotiz" in row["__tooltip__Hinweise"]
    assert "Heikles Zielland" in row["__tooltip__Hinweise"]
    details = summary.detail_lines()
    assert "Lieferanschrift: abweichend" in details
    assert "Achtung: heikles Land" in details


def test_invoice_summary_country_precedence_and_bridge_reference() -> None:
    raw = {
        "id": "42", "reference": "PO 12345", "customerInternalNote": "Wix | 54321",
        "contact": {"name": "Musikhaus", "familyname": "Muster", "country": "DE",
                    "address": {"country": {"code": "AT"}}},
        "invoiceAddressCountry": {"country": {"isoCode": "ch"}}, "shippingCountry": "IT",
    }
    summary = InvoiceSummary.from_api_object(raw)
    assert summary.contact_name == "Musikhaus | Muster"
    assert summary.address_country_code == "CH"
    assert summary.delivery_country_code == "IT"
    assert summary.order_reference == "54321"
    del raw["invoiceAddressCountry"]
    assert InvoiceSummary.from_api_object(raw).address_country_code == "DE"
    del raw["contact"]["country"]
    assert InvoiceSummary.from_api_object(raw).address_country_code == "AT"
    raw["customerInternalNote"] = "LIEFERKORREKTUR: 12345 | BEHALTEN"
    retained = InvoiceSummary.from_api_object(raw)
    assert retained.order_reference == ""
    assert retained.sevdesk_reference == raw["customerInternalNote"]


def test_invoice_summary_highlights_draft_status() -> None:
    summary = InvoiceSummary.model_validate(
        {
            "id": "17",
            "invoiceNumber": "R-17",
            "status": 100,
        }
    )

    row = summary.as_table_row()

    assert row["🔎"] == "📝"
    assert row["__icons__Hinweise"] == []
    assert "abgearbeitet" in row["__tooltip__🔎"]


def test_invoice_summary_detects_plc_and_adds_plc_icon() -> None:
    summary = InvoiceSummary.model_validate(
        {
            "id": "31",
            "invoiceNumber": "R-31",
            "status": 200,
            "buyer_note": "Bitte mit PLC Label versenden",
        }
    )

    assert summary.has_plc_label_candidate() is True
    row = summary.as_table_row()
    assert row["__plc__enabled"] is True
    assert "plc" not in row["__icons__Hinweise"]


def test_invoice_client_list_parses_objects() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/Invoice" in str(request.url)
        body = {
            "objects": [
                {
                    "id": 1,
                    "invoiceNumber": "A",
                    "invoiceDate": "2024-01-01",
                    "status": 1000,
                    "sumGross": "10",
                    "contact": {"name": "ACME"},
                }
            ]
        }
        return httpx.Response(200, json=body)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    cfg = AppConfig()
    conn = SevdeskConnection(client=client, config=cfg)
    inv = InvoiceClient(conn)
    rows = inv.list_invoice_summaries(embed_contact=False)
    assert len(rows) == 1
    assert rows[0].invoice_number == "A"
    assert rows[0].status_label() == "Bezahlt"


def test_recent_invoice_list_can_use_short_single_attempt_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"objects": []})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    assert inv.list_recent_non_draft_summaries(request_timeout=12, max_retries=0) == []
    assert len(seen) == 1


def test_invoice_client_fetch_invoice_positions_uses_invoice_filter_params() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/InvoicePos")
        params = dict(request.url.params)
        assert params["invoice[id]"] == "123"
        assert params["invoice[objectName]"] == "Invoice"
        assert params["embed"] == "part"
        return httpx.Response(200, json={"objects": [{"id": "POS-1", "name": "Artikel"}]})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    cfg = AppConfig()
    conn = SevdeskConnection(client=client, config=cfg)
    inv = InvoiceClient(conn)

    positions = inv.fetch_invoice_positions("123")

    assert len(positions) == 1
    assert positions[0]["id"] == "POS-1"


def test_invoice_client_rejects_malformed_invoice_positions_payload() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"objects": {"unexpected": "shape"}})
        ),
        base_url="https://example.test/api/v1",
    )
    invoice_client = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    with pytest.raises(ValueError, match="Unexpected InvoicePos payload"):
        invoice_client.fetch_invoice_positions("123")


def test_update_invoice_draft_includes_tax_set_and_discount_passthrough() -> None:
    """taxSet is a Lieferkorrektur-only addition — must not affect existing callers that omit it."""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/Invoice/Factory/saveInvoice")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"objects": {"invoice": {"id": "1"}}})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    inv.update_invoice_draft(
        {"id": "1", "taxType": "custom", "taxSet": {"id": "77", "objectName": "TaxSet"}},
        [{"name": "Artikel", "quantity": 1, "price": 10.0, "taxRate": 19, "discount": 30, "isPercentage": True}],
    )

    body = captured["body"]
    assert body["invoice"]["taxSet"] == {"id": "77", "objectName": "TaxSet"}
    assert body["invoice"]["taxType"] == "custom"
    assert body["invoicePosSave"][0]["discount"] == 30.0
    assert body["invoicePosSave"][0]["isPercentage"] is True


def test_normalize_invoice_for_save_omits_tax_set_when_absent() -> None:
    """Existing (non-Lieferkorrektur) callers that never set taxSet keep the old payload shape."""
    inv = InvoiceClient(SevdeskConnection(client=httpx.Client(base_url="https://example.test/api/v1"), config=AppConfig()))

    payload = inv._normalize_invoice_for_save({"id": "1", "taxType": "default"})  # noqa: SLF001

    assert "taxSet" not in payload


def test_invoice_client_extracts_q1_2026_objects_pdf_payload() -> None:
    pdf = b"%PDF-1.7\nq1-2026"
    payload = {"objects": {"pdf": base64.b64encode(pdf).decode("ascii")}}
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json={}))
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    assert inv.extract_pdf_from_payload(payload) == pdf


def test_invoice_client_render_requests_pdf_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/Invoice/123/render")
        assert request.url.params["getAsPdf"] == "true"
        return httpx.Response(200, json={"objects": {"pdf": ""}})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    assert inv.render_invoice_pdf("123") == {"objects": {"pdf": ""}}


@pytest.mark.parametrize("tx_status_after, expected_status_updates", [(100, 1), (200, 0), (400, 0)])
def test_invoice_client_preserves_a_linked_or_booked_transaction(
    tx_status_after: int, expected_status_updates: int
) -> None:
    invoice_reads = 0
    status_updates = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal invoice_reads, status_updates
        path = request.url.path
        if request.method == "GET" and path.endswith("/Invoice/123"):
            invoice_reads += 1
            status = 200 if invoice_reads == 1 else 1000
            return httpx.Response(200, json={"objects": {"id": 123, "status": status}})
        if request.method == "GET" and path.endswith("/CheckAccountTransaction/99"):
            return httpx.Response(
                200,
                json={
                    "objects": {
                        "id": 99,
                        "status": 100 if invoice_reads == 1 else tx_status_after,
                        "checkAccount": {"id": 11},
                    },
                },
            )
        if request.method == "GET" and path.endswith("/Tools/bookkeepingSystemVersion"):
            return httpx.Response(200, json={"objects": {"version": "2.0"}})
        if request.method == "PUT" and path.endswith("/Invoice/123/bookAmount"):
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["checkAccountTransaction"] == {"id": 99, "objectName": "CheckAccountTransaction"}
            return httpx.Response(200, json={"objects": {}})
        if request.method == "PUT" and path.endswith("/CheckAccountTransaction/99"):
            status_updates += 1
            return httpx.Response(200, json={"objects": {"id": 99, "status": 100}})
        return httpx.Response(404, text=f"unexpected {request.method} {path}")

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    result = inv.book_invoice_with_transaction(
        123,
        29.9,
        check_account_id=11,
        transaction_id=99,
        booking_date=int(datetime(2026, 7, 3, 8, 0, tzinfo=timezone.utc).timestamp()),
    )

    assert result["status"] == "booked"
    assert result["tx_status"] == str(tx_status_after)
    assert status_updates == expected_status_updates


@pytest.mark.parametrize("wrong_path", ["/Invoice/123", "/CheckAccountTransaction/99"])
def test_booking_rejects_foreign_object_before_write(wrong_path: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        path = request.url.path
        if path.endswith(wrong_path):
            return httpx.Response(200, json={"objects": [{"id": 555, "status": 200}]})
        assert path.endswith("/Invoice/123")
        return httpx.Response(200, json={"objects": {"id": 123, "status": 200}})

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="https://example.test/api/v1") as client:
        inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))
        with pytest.raises(RuntimeError, match="ID"):
            inv.book_invoice_with_transaction(123, 29.9, check_account_id=11, transaction_id=99, booking_date=1)


def test_invoice_client_search_matches_wix_order_and_customer_within_initial_window() -> None:
    today = date.today()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/Invoice")
        body = {
            "objects": [
                {
                    "id": 3,
                    "invoiceNumber": "RE-300",
                    "invoiceDate": today.isoformat(),
                    "status": 200,
                    "sumGross": "48.80",
                    "customerInternalNote": "20522",
                    "contact": {
                        "name": "XeisWorks",
                        "surename": "Felix",
                        "familyname": "Griesbach",
                    },
                },
                {
                    "id": 2,
                    "invoiceNumber": "RE-200",
                    "invoiceDate": (today - timedelta(days=10)).isoformat(),
                    "status": 200,
                    "sumGross": "19.90",
                    "contact": {"name": "Anderes Unternehmen"},
                },
            ]
        }
        return httpx.Response(200, json=body)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    by_order, order_days = inv.search_invoice_summaries("20522")
    by_name, name_days = inv.search_invoice_summaries("felix griesbach")
    by_invoice, invoice_days = inv.search_invoice_summaries("RE-300")

    assert order_days == 100
    assert name_days == 100
    assert invoice_days == 100
    assert [row.id for row in by_order] == ["3"]
    assert [row.id for row in by_name] == ["3"]
    assert [row.id for row in by_invoice] == ["3"]


def test_invoice_client_search_expands_to_next_100_day_window_when_needed() -> None:
    today = date.today()
    first_page = {
        "objects": [
            {
                "id": 9,
                "invoiceNumber": "RE-009",
                "invoiceDate": (today - timedelta(days=5)).isoformat(),
                "status": 200,
                "sumGross": "10.00",
                "contact": {"name": "Nah GmbH"},
            },
            {
                "id": 8,
                "invoiceNumber": "RE-008",
                "invoiceDate": (today - timedelta(days=130)).isoformat(),
                "status": 200,
                "sumGross": "10.00",
                "customerInternalNote": "20599",
                "contact": {"name": "Weiter GmbH", "surename": "Anna", "familyname": "Alt"},
            },
        ]
    }
    second_page = {"objects": []}

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        return httpx.Response(200, json=first_page if offset == 0 else second_page)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    rows, searched_days = inv.search_invoice_summaries("20599")

    assert searched_days == 200
    assert [row.id for row in rows] == ["8"]


def test_invoice_client_search_matches_reverse_name_order_and_umlaut_variants() -> None:
    today = date.today()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "objects": [
                    {
                        "id": 12,
                        "invoiceNumber": "RE-012",
                        "invoiceDate": today.isoformat(),
                        "status": 200,
                        "sumGross": "20.00",
                        "contact": {
                            "name": "Staufner Böhmische",
                            "surename": "Karl",
                            "familyname": "Bogner",
                        },
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test/api/v1")
    inv = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))

    reverse_rows, reverse_days = inv.search_invoice_summaries("Bogner Karl")
    umlaut_rows, umlaut_days = inv.search_invoice_summaries("Staufner Boehmische")

    assert reverse_days == 100
    assert umlaut_days == 100
    assert [row.id for row in reverse_rows] == ["12"]
    assert [row.id for row in umlaut_rows] == ["12"]


def test_invoice_summary_coerces_null_invoice_number() -> None:
    summary = InvoiceSummary.model_validate(
        {
            "id": "41",
            "invoiceNumber": None,
            "status": 200,
        }
    )

    assert summary.invoice_number == ""
    row = summary.as_table_row()
    assert row["sevDesk"] == "—"


def test_invoice_summary_extracts_country_from_string_code() -> None:
    summary = InvoiceSummary.from_api_object(
        {
            "id": "52",
            "invoiceNumber": "R-52",
            "status": 200,
            "addressCountryCode": "de",
        }
    )

    assert summary.display_country == "DE"


def test_invoice_summary_wix_order_column_uses_order_number_not_uuid() -> None:
    numeric_ref = InvoiceSummary.model_validate(
        {
            "id": "77",
            "invoiceNumber": "R-77",
            "order_reference": "WIX-10023",
        }
    )
    uuid_ref = InvoiceSummary.model_validate(
        {
            "id": "78",
            "invoiceNumber": "R-78",
            "order_reference": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
        }
    )

    assert numeric_ref.as_table_row()["WIX"] == "10023"
    assert uuid_ref.as_table_row()["WIX"] == "—"


def test_prepayment_api_uses_documented_account_and_paginates_transactions() -> None:
    offsets = []
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Invoice/1"):
            assert request.url.params.get("embed") == "paymentMethod"
            return httpx.Response(200, json={"objects": [{"paymentMethod": {"id": "77", "name": "Vorkasse"}}]})
        if request.url.path.endswith("/CheckAccount/5"):
            return httpx.Response(200, json={"objects": [{"id": 5, "type": "online", "status": "100", "currency": "EUR", "iban": "TEST"}]})
        assert request.url.path.endswith("/CheckAccountTransaction")
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        assert request.url.params["checkAccount[id]"] == "5"
        return httpx.Response(200, json={"objects": [{"id": i + 1} for i in range(offset, 100 if offset == 0 else 101)]})
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://example.test/api/v1")
    invoice_client = InvoiceClient(SevdeskConnection(client=client, config=AppConfig()))
    assert invoice_client.read_prepayment_method_id("1") == 77
    assert invoice_client.get_prepayment_bank_account(5)["currency"] == "EUR"
    assert len(invoice_client.list_prepayment_transactions(5, datetime(2026, 12, 1, tzinfo=timezone.utc))) == 101
    assert offsets == [0, 100]


def test_wix_customer_mapping_requires_unique_contact_and_prefers_person():
    rows = [{"id": "42"}, {"id": "43", "parent": {"id": "42"}}]

    def handler(request):
        assert request.url.path.endswith("/Contact/Factory/findContactsByCustomFieldValue")
        assert request.url.params["customFieldName"] == "wixCustomerId"
        assert request.url.params["value"] == "customer-1"
        return httpx.Response(200, json={"objects": rows})

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="https://example.test/api/v1") as transport:
        client = InvoiceClient(SevdeskConnection(client=transport, config=AppConfig()))
        assert client.contact_matches_wix("43", "customer-1")
        assert not client.contact_matches_wix("42", "customer-1")
        rows.append({"id": "44", "parent": {"id": "42"}})
        assert not client.contact_matches_wix("43", "customer-1")
        rows.clear()
        assert not client.contact_matches_wix("43", "customer-1")
