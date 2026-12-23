from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from xw_office.services.invoice_processing.edu_routing import EduInvoiceClient, EduInvoiceRoute
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.sevdesk.invoice_client import InvoiceSummary


def test_edu_invoice_client_reads_verified_recipient_and_payment_mode():
    keys = {
        "EDU_INVOICE_BRIDGE_ORIGIN": "https://bridge.example.test",
        "EDU_INVOICE_READ_SECRET": "b" * 32,
    }

    def transport(request):
        assert request.url.path == "/api/v1/edu-invoice-routing/55"
        assert request.headers["x-api-key"] == keys["EDU_INVOICE_READ_SECRET"]
        return httpx.Response(200, json={
            "to": "school@example.test", "cc": "copy@example.test",
            "target": "school", "paymentMode": "online",
        })

    client = EduInvoiceClient(
        SimpleNamespace(get_secret=keys.get), transport=httpx.MockTransport(transport)
    )
    assert client.invoice_route("55") == EduInvoiceRoute(
        "school@example.test", "copy@example.test", "school", "online"
    )


@pytest.mark.parametrize("target,is_reminder", [
    ("school", False), ("school", True), ("private", False), ("private", True),
])
def test_office_offline_invoice_and_reminder_use_verified_order_recipient(target, is_reminder):
    service = object.__new__(InvoiceProcessingService)
    flags = SimpleNamespace(mail_sent=False)
    cc = "copy@example.test" if target == "school" else ""
    route = EduInvoiceRoute("recipient@example.test", cc, target, "offline")
    service._edu_client = Mock()
    service._edu_client.invoice_route.return_value = route
    original = {"id": "55", "invoiceType": "RE", "customerInternalNote": "EDU:order-1 | 25111"}
    reminder = {
        "id": "56", "invoiceType": "MA", "invoiceNumber": "MA-56",
        "origin": {"id": "55", "objectName": "Invoice"},
    }
    service._fetch_invoice_detail = Mock(
        side_effect=lambda invoice_id, **kwargs: reminder if str(invoice_id) == "56" else original
    )
    service._assert_prepayment_allowed = Mock()
    service._operation_claims = Mock()
    service._operation_claims.acquire.return_value = SimpleNamespace(acquired=True)
    service._mail_service = Mock()
    service._build_invoice_attachment = Mock()
    service._invoice_mail_kind = Mock(return_value="invoice")
    service._build_mail_content = Mock(return_value=("Rechnung", "Beleg anbei"))
    service._resolve_customer_email = Mock(return_value="teacher@example.test")
    service.read_fulfillment_flags = Mock(return_value=flags)
    service.write_fulfillment_flags = Mock()
    service._next_flags = Mock()
    item = reminder if is_reminder else original
    summary = InvoiceSummary(id=item["id"], invoiceNumber=item.get("invoiceNumber", "RE-55"))
    _, recipient, subject = service.send_invoice_mail_for_invoice(
        summary, recipient_override="other@example.test"
    )
    assert recipient == route.to
    assert subject == ("Mahnung MA-56" if is_reminder else "Rechnung")
    service._edu_client.invoice_route.assert_called_once_with("55")
    sent = service._mail_service.send_mail.call_args.kwargs
    assert sent["to_email"] == route.to
    assert sent.get("cc_email", "") == route.cc
    service._resolve_customer_email.assert_not_called()


def test_online_edu_invoice_must_not_generate_reminder_and_missing_route_fails_closed():
    service = object.__new__(InvoiceProcessingService)
    service._edu_client = None
    marked = InvoiceSummary(id="1", sevdesk_reference="EDU:order-1 | 25111")
    with pytest.raises(RuntimeError, match="EDU-Rechnungsempfänger"):
        service._edu_invoice_route(marked, {})
    service._edu_client = Mock()
    service._edu_client.invoice_route.return_value = EduInvoiceRoute(
        "school@example.test", "", "school", "online"
    )
    service._fetch_invoice_detail = Mock(return_value={"customerInternalNote": "EDU:order-1 | 25111"})
    with pytest.raises(RuntimeError, match="online bezahlte"):
        service._edu_invoice_route(InvoiceSummary(id="2"), {
            "invoiceType": "MA", "origin": {"id": "1", "objectName": "Invoice"}
        })
