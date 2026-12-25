"""Synthetic B2B correction across the approved draft and the real START entry point."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import fitz
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.core.config import AppConfig
from xw_office.models.base import Base
from xw_office.repositories.customer_aftercare import CustomerAftercareRepository
from xw_office.services.customer_aftercare.invoice_service import CustomerAftercareInvoiceService
from xw_office.services.customer_aftercare.service import CustomerAftercareService
from xw_office.services.customer_aftercare.wrong_delivery import WrongDeliveryService
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.sendungen.service import SendungCase, SendungProductLine
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.sevdesk.part_client import SevdeskPart


@pytest.fixture
def workflow():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    repo = CustomerAftercareRepository(sessionmaker(engine, expire_on_commit=False))
    invoices, parts, shipments = Mock(), Mock(), Mock()
    invoices.fetch_invoice_by_id.return_value = {
        "id": "41", "invoiceNumber": "RE-123456", "invoiceType": "RE", "status": 200,
        "customerInternalNote": "22058", "currency": "EUR", "showNet": False, "taxType": "default",
        "taxRule": {"id": "1"}, "address": "Test GmbH\nRechnungsweg 9\n1010 Wien",
        "addressCountry": {"id": "2"}, "contact": {"id": "22", "email": "bookkeeping@example.test"},
        "deliveryDate": "2026-01-05", "invoiceDate": "2026-01-06", "timeToPay": 14,
        "discount": 2, "discountTime": 10,
    }
    invoices.search_by_invoice_number.return_value = [InvoiceSummary.from_api_object(
        invoices.fetch_invoice_by_id.return_value
    )]
    invoices.fetch_invoice_positions.return_value = [
        {"id": "321", "name": "Bier-Polka", "quantity": 2, "part": {"id": "7", "partNumber": "DEMO-BIER"},
         "discount": 25, "isPercentage": "1", "taxRate": 10},
        {"id": "322", "name": "Versand", "quantity": 1, "price": 5.9, "taxRate": 10},
    ]
    invoices.contact_has_email.return_value = True
    invoices.update_invoice_draft.return_value = {"objects": {"invoice": {"id": "42", "invoiceNumber": "RE-999"}}}
    parts.find_unique_part_by_sku.return_value = SevdeskPart(id="8", name="BH Polka", sku="DEMO-BH")
    parts.get_part_raw_strict.return_value = {
        "id": "8", "name": "BH Polka", "partNumber": "DEMO-BH", "unity": {"id": "1"},
        "priceGross": "40.00", "priceNet": "36.36", "taxRate": "10",
    }
    parts.list_parts.return_value = [parts.find_unique_part_by_sku.return_value]
    aftercare = CustomerAftercareInvoiceService(repo, invoices, Mock(), Mock(), Mock(), Mock())
    service = WrongDeliveryService(repo, invoices, parts, aftercare, shipments)
    case = SendungCase(
        id="mail-1", received_at="", sender="office@example.test", subject="Ersatzlieferung",
        snippet="", body="", thread_id="", order_number="22058", invoice_number="RE-123456",
    )
    args = (case, "RE-123456", "22058", (SendungProductLine(sku="DEMO-BIER", quantity="2"),),
            ("Test Kunde", "Lieferweg 3", "4020 Linz"))
    return service, repo, invoices, parts, shipments, args


def test_rejects_wrong_reference_ambiguous_discount_and_unconfirmed_sale(workflow):
    service, _, invoices, _, _, args = workflow
    with pytest.raises(ValueError, match="stimmt nicht"):
        service.prepare(args[0], args[1], "99999", *args[3:])
    position = invoices.fetch_invoice_positions.return_value[0]
    position["isPercentage"] = False
    with pytest.raises(ValueError, match="prozentualen|prozentualer"):
        service.prepare(*args)
    position["isPercentage"] = True
    quote = service.quote(service.prepare(*args), "DEMO-BH", 2)
    with pytest.raises(ValueError, match="bestätigt"):
        service.create(quote, delivered=date(2026, 1, 5), email="", agreed=False)
    invoices.contact_has_email.return_value = False
    with pytest.raises(ValueError, match="Kontakt"):
        service.create(quote, delivered=date(2026, 1, 5), email="wrong@example.test", agreed=True)
    invoices.update_invoice_draft.assert_not_called()


def test_uses_only_original_position_if_shipping_table_is_empty(workflow):
    service, _, _, _, shipments, args = workflow
    shipments.copilot_replacement_products.return_value = ()
    origin = service.prepare(*args[:3], (), args[4])
    assert [line.sku for line in origin.replacements] == ["DEMO-BIER"]
    assert origin.replacements[0].quantity == 2


def test_uncertain_create_is_not_replayed(workflow):
    service, _, invoices, _, _, args = workflow
    quote = service.quote(service.prepare(*args), "DEMO-BH", 2)
    invoices.update_invoice_draft.side_effect = TimeoutError()
    with pytest.raises(RuntimeError, match="unklar"):
        service.create(quote, delivered=date(2026, 1, 5), email="", agreed=True)
    with pytest.raises(ValueError, match="bereits erfasst"):
        service.create(quote, delivered=date(2026, 1, 5), email="", agreed=True)
    assert invoices.update_invoice_draft.call_count == 1


@pytest.mark.parametrize(("send_email", "retry"), [(True, ""), (False, ""), (True, "pdf"), (True, "mail")])
def test_start_prints_correct_goods_bills_retained_and_never_touches_original_order(workflow, send_email, retry):
    service, repo, invoices, _, shipments, args = workflow
    quote = service.quote(service.prepare(*args), "DEMO-BH", 2)
    assert quote.gross_total == Decimal("60.00")
    email = "bookkeeping@example.test" if send_email else ""
    service.create(quote, delivered=date(2026, 1, 5), email=email, agreed=True, delivery_note="Vielen Dank")
    invoice, positions = invoices.update_invoice_draft.call_args.args
    assert invoice["deliveryDate"] == "2026-01-05" and invoice["timeToPay"] == 14
    assert "RE-123456" in invoice["headText"] and "Wix-Bestellung 22058" in invoice["headText"]
    assert ("Papierbeleg" in invoice["headText"]) == send_email
    assert "discount" not in invoice
    assert len(positions) == 1 and positions[0]["name"] == "BH Polka"
    assert positions[0]["quantity"] == 2 and positions[0]["discount"] == 25
    assert not repo.claim_for_invoice(invoice_id="88", invoice_number="RE-88", sevdesk_contact_id="22")
    draft = {**invoice, "id": "42", "invoiceNumber": "RE-999", "sumGross": "60.00"}
    summary = InvoiceSummary.from_api_object(draft)
    assert summary.order_reference == ""
    invoices.fetch_invoice_positions.return_value = positions
    invoices.fetch_invoice_by_id.side_effect = lambda _: dict(draft)
    invoices.list_invoice_summaries.side_effect = lambda **kw: [summary] if draft["status"] == 100 else []
    invoices.send_invoice_document.side_effect = lambda *a, **k: draft.update(status=200, sendType="VPR")
    invoices.get_invoice_pdf.return_value = b"%PDF-1.4 synthetic"
    invoices.render_invoice_pdf.return_value = None
    invoices.extract_pdf_from_payload.return_value = None
    settings = Mock()
    values = {}
    settings.get_value_json.side_effect = lambda key: values.get(key)
    settings.set_value_json.side_effect = lambda key, value: values.update({key: value})
    settings.mutate_value_json.side_effect = lambda key, fn: values.update({key: fn(values.get(key))})
    wix, mailer = Mock(), Mock()
    customer = CustomerAftercareService(repo, Mock(), Mock(), AppConfig(), shipments)
    start = InvoiceProcessingService(AppConfig(), invoices, settings, wix, mailer, customer_aftercare=customer)
    start._invoice_printer = Mock()
    start._label_printer = Mock()
    start._get_invoice_pdf_bytes = Mock(return_value=b"%PDF-1.4 synthetic")
    assert start.build_invoice_inventory_requirements(summaries=[summary]) == {}
    assert start.run_start_fullflow(full_mode=False)["skipped"] == 1
    assert start.run_start_fullflow(full_mode=True, unavailable_print_roles=frozenset({"invoice"}))["failures"] == 1
    invoices.send_invoice_document.assert_not_called()
    positions[0]["discount"] = 20
    assert start.run_start_fullflow(full_mode=True)["failures"] == 1
    invoices.send_invoice_document.assert_not_called()
    positions[0]["discount"] = 25
    if retry == "pdf":
        start._get_invoice_pdf_bytes.side_effect = [RuntimeError("PDF derzeit nicht geladen"), b"%PDF-1.4 synthetic",
                                                    b"%PDF-1.4 synthetic"]
    if retry == "mail":
        mailer.is_configured.side_effect = [False, True]
    if retry:
        assert start.run_start_fullflow(full_mode=True)["failures"] == 1
        assert not mailer.send_mail.called and not shipments.mark_done.called
    result = start.run_start_fullflow(full_mode=True)
    assert result["successful"] == 1, start.read_fulfillment_flags("42").last_error
    invoices.send_invoice_document.assert_called_once_with("42", send_type="VPR", send_draft=False)
    assert not wix.create_fulfillment.called and not invoices.book_invoice_with_transaction.called
    copies = start._invoice_printer.print_pdf_bytes.call_args_list
    assert len(copies) == 2 and copies[0].args[0] == b"%PDF-1.4 synthetic"
    with fitz.open(stream=copies[1].args[0], filetype="pdf") as doc:
        note = doc[0].get_text()
    assert "Vielen Dank" in note
    assert "Bier-Polka" in note and "BH Polka" not in note and "Lieferweg 3" in note
    start._label_printer.print_address.assert_called_once_with(list(args[-1]), wait=True)
    if send_email:
        mailer.send_mail.assert_called_once()
        mail = mailer.send_mail.call_args.kwargs
        assert mail["to_email"] == email and "Zusatzrechnung" in mail["subject"]
        assert mail["attachments"][0].content == copies[0].args[0]
    else:
        mailer.send_mail.assert_not_called()
    shipments.mark_done.assert_called_once_with("mail-1", done=True, resolve_aftercare=False)
    assert start.run_start_fullflow(full_mode=True)["processed"] == 0
    assert start._invoice_printer.print_pdf_bytes.call_count == 2
