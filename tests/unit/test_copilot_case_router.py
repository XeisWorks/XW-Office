from __future__ import annotations

from unittest.mock import Mock

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.web.routers.copilot_case import build_copilot_case_router


TOKEN = "synthetic-test-read-token" * 2
REQUEST = {
    "mailbox": "office@example.test", "sender": "customer@example.test", "message_key": "a" * 64,
    "number": "00123", "kind": "order",
}


def fixture():
    wix, invoices, repo = Mock(), Mock(), Mock()
    order = {
        "id": "order-1", "number": "00123", "buyerInfo": {"email": "customer@example.test"},
        "paymentStatus": "PAID", "fulfillmentStatus": "PARTIALLY_FULFILLED",
        "lineItems": [
            {"id": "physical", "quantity": 3, "productName": {"original": "Heft"},
             "physicalProperties": {"sku": "DEMO-1"}},
            {"id": "digital", "quantity": 1, "productName": {"original": "Download"},
             "itemType": {"preset": "DIGITAL"}},
        ],
    }
    wix.search_exact_orders.return_value = [order]
    wix.verified_order_dashboard_url.return_value = "https://manage.wix.com/dashboard/site/order-1"
    wix.read_order_fulfillments.return_value = [
        {"id": "first", "createdDate": "2026-07-01T10:00:00Z", "lineItems": [{"id": "physical", "quantity": 1}],
         "trackingInfo": {"shippingProvider": "Österreichische Post", "trackingNumber": "TEST1"}},
        {"id": "second", "createdDate": "2026-12-01T10:00:00Z", "lineItems": [{"id": "physical", "quantity": 1}]},
    ]
    repo.assignment_status.return_value = None
    app = FastAPI()
    app.include_router(build_copilot_case_router(wix, invoices, repo, token=TOKEN,
                                               mailbox=REQUEST["mailbox"], invoice_base_url="https://my.sevdesk.de/api/v1"))
    return TestClient(app), wix, invoices, repo, order


def read(client: TestClient, data: dict | None = None, token: str = TOKEN):
    return client.post("/api/v1/copilot/case", json=data or REQUEST, headers={"Authorization": f"Bearer {token}"})


def test_case_projects_positions_and_two_packages_without_claiming_dispatch():
    client, *_ = fixture()
    result = read(client).json()
    assert result["state"] == "matched"
    assert result["articles"][0]["quantity"] == 3
    assert result["articles"][0]["fulfilled_quantity"] == 2
    assert result["articles"][0]["open_quantity"] == 1
    assert result["articles"][1]["digital"] is True
    assert result["articles"][1]["fulfilled_quantity"] is None
    assert result["packages"][0]["recorded_at"].endswith("+02:00")
    assert result["packages"][1]["recorded_at"].endswith("+01:00")
    assert result["packages"][0]["tracking_url"].endswith("snr=TEST1")
    assert result["packages"][1]["tracking_url"] is None
    assert "shipped_at" not in result["packages"][0]


def test_invalid_mailbox_ambiguous_order_customer_and_start_conflict_disclose_no_case():
    client, wix, _, repo, order = fixture()
    assert read(client, token="wrong").status_code == 401
    assert read(client, dict(REQUEST, mailbox="other@example.test")).status_code == 403
    wix.search_exact_orders.assert_not_called()
    for data, assignment, orders in [
        (dict(REQUEST, sender="other@example.test"), None, [order]),
        (REQUEST, ("12345", 1, False), [order]),
        (REQUEST, None, [order, dict(order, id="second")]),
    ]:
        repo.assignment_status.return_value = assignment
        wix.search_exact_orders.return_value = orders
        result = read(client, data).json()
        assert result["state"] == "conflict" and result["order_id"] is None and not result["articles"]
    wix.read_order_fulfillments.assert_not_called()


def test_provider_failure_distinguished_from_missing_and_partial_context():
    client, wix, *_ = fixture()
    wix.read_order_fulfillments.side_effect = httpx.ReadTimeout("synthetic")
    result = read(client).json()
    assert result["state"] == "matched" and not result["fulfillment_data_available"]
    assert result["articles"][0]["open_quantity"] is None
    wix.search_exact_orders.side_effect = httpx.ReadTimeout("synthetic")
    assert read(client).json()["state"] == "unavailable"


def test_invoice_link_only_uses_exact_invoice_and_linked_order():
    client, wix, invoices, _, order = fixture()
    order["number"] = "12345"
    wix.search_exact_orders.return_value = [order]
    for status, action in [(100, "edit"), (1000, "detail")]:
        invoices.search_by_invoice_number.return_value = [InvoiceSummary(
            id="123", invoiceNumber="RE-4711", status=status, order_reference="12345",
        )]
        result = read(client, dict(REQUEST, kind="invoice", number="RE-4711")).json()
        assert result["state"] == "matched"
        assert result["invoice"]["url"] == f"https://my.sevdesk.de/fi/{action}/type/RE/id/123"
