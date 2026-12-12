"""End-to-end test for invoice printing + mail flow parity."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.core.config import AppConfig, InventorySection
from xw_office.models.digital_license_fulfillment import DigitalLicenseFulfillment
from xw_office.repositories.digital_license_fulfillment import DigitalLicenseFulfillmentRepository
from xw_office.services.invoice_processing.service import (
    FulfillmentFlags,
    InvoiceProcessingService,
)
from xw_office.services.invoice_processing.buyer_notes import (
    BUYER_NOTE_ACK,
    BUYER_NOTE_DELIVERY_NOTE,
    BUYER_NOTE_SKIP,
    BuyerNoteCase,
    BuyerNoteReviewSelection,
)
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.wix.client import WixOrdersClient


class _InvoiceClientE2E:
    def __init__(self) -> None:
        self.render_calls: list[str] = []
        self.send_calls: list[tuple[str, str, bool]] = []
        self.mail_calls: list[dict[str, object]] = []
        self.fail_mail = False

    def list_invoice_summaries(self, *, limit: int, offset: int, status: int | None = None):
        if offset > 0 or status != 100:
            return []
        return [
            InvoiceSummary(
                id="INV-001",
                invoice_number="R-001",
                contact_name="John Doe",
                address_country_code="AT",
            )
        ]

    def render_invoice_pdf(self, invoice_id: str) -> None:
        self.render_calls.append(invoice_id)

    def get_invoice_pdf(self, invoice_id: str) -> bytes:
        return b"%PDF-1.4\ntest pdf content"

    def fetch_invoice_by_id(self, invoice_id: str) -> dict:
        return {
            "id": invoice_id,
            "invoiceNumber": "R-001",
            "sent": False,
            "name": "John Doe",
            "street": "Main St 1",
            "zip": "6020",
            "city": "Innsbruck",
            "addressCountryCode": "AT",
            "contact": {
                "name": "John Doe",
                "emails": [{"value": "john@example.test"}],
            },
        }

    def fetch_invoice_positions(self, invoice_id: str) -> list[dict]:
        return []

    def send_invoice_document(self, invoice_id: str, *, send_type: str, send_draft: bool) -> None:
        self.send_calls.append((invoice_id, send_type, send_draft))

    def send_invoice_via_email(
        self,
        invoice_id: str,
        *,
        to_email: str,
        subject: str,
        text: str,
        copy: bool = True,
    ) -> None:
        if self.fail_mail:
            raise RuntimeError("sevDesk mail down")
        self.mail_calls.append(
            {
                "invoice_id": invoice_id,
                "to_email": to_email,
                "subject": subject,
                "text": text,
                "copy": copy,
            }
        )


class _WixOrdersDigitalOnlyStub:
    def has_credentials(self) -> bool:
        return True

    def resolve_order_address_lines(self, reference: str) -> list[str]:
        return []

    def resolve_order_summary(self, reference: str) -> dict[str, str]:
        return {
            "wix_customer_email": "digital@example.test",
            "wix_customer_name": "John Doe",
        }

    def is_reference_digital_only(self, reference: str) -> bool:
        return True

    def list_fulfillments(self, reference: str) -> list[dict]:
        return []

    def get_fulfillable_items(self, reference: str) -> list[dict]:
        return []

    def fulfillment_status(self, reference: str) -> str:
        return "FULFILLED"


class _WixOrdersManualLicenseStub(_WixOrdersDigitalOnlyStub):
    def is_reference_manual_licensed_delivery(
        self,
        reference: str,
        *,
        use_cache: bool = True,
    ) -> bool:
        return True


class _WixOrdersPhysicalStub:
    def __init__(self) -> None:
        self.fulfillment_calls: list[tuple[str, list[dict]]] = []

    def has_credentials(self) -> bool:
        return True

    def resolve_order_address_lines(self, reference: str) -> list[str]:
        return ["John Doe", "Main St 1", "6020 Innsbruck", "AT"]

    def resolve_order_summary(self, reference: str) -> dict[str, str]:
        return {
            "wix_customer_email": "john@example.test",
            "wix_customer_name": "John Doe",
        }

    def is_reference_digital_only(self, reference: str) -> bool:
        return False

    def get_fulfillable_items(self, reference: str) -> list[dict]:
        return [{"id": "line-1"}]

    def create_fulfillment(self, reference: str, items: list[dict]) -> dict:
        self.fulfillment_calls.append((reference, items))
        return {"id": "ful-1"}

    def list_fulfillments(self, reference: str) -> list[dict]:
        return []

    def fulfillment_status(self, reference: str) -> str:
        return "NOT_FULFILLED"


class _SettingsRepoE2E:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get_value_json(self, key: str) -> str | None:
        return self.values.get(key)

    def set_value_json(self, key: str, value_json: str) -> None:
        self.values[key] = value_json


class _MailServiceStub:
    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.calls: list[dict[str, object]] = []

    def is_configured(self, *, shared_sender_mailbox: str | None = None) -> bool:
        return self.configured

    @staticmethod
    def plain_text_to_html(value: str) -> str:
        return "<p>" + value.replace("\n\n", "</p><p>").replace("\n", "<br>") + "</p>"

    def send_mail(
        self,
        *,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str = "",
        attachments: list[object] | None = None,
        shared_sender_mailbox: str | None = None,
    ) -> None:
        self.calls.append(
            {
                "to_email": to_email,
                "subject": subject,
                "text_body": text_body,
                "html_body": html_body,
                "attachments": list(attachments or []),
                "shared_sender_mailbox": shared_sender_mailbox,
            }
        )


def test_invoice_print_step_uses_legacy_printer() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    with (
        patch(
            "xw_office.services.printing.invoice_printer.InvoicePrinter._queue_file"
        ) as mock_print,
        patch(
            "xw_office.services.printing.invoice_printer.InvoicePrinter._printer_name"
        ) as mock_printer_name,
    ):
        mock_printer_name.return_value = "TestPrinter"
        summary = InvoiceSummary(id="INV-001", invoice_number="R-001", contact_name="John Doe")
        result = service._run_invoice_print_step(summary, FulfillmentFlags(invoice_printed=False))  # noqa: SLF001

    assert result.invoice_printed is True
    assert result.last_error == ""
    assert invoice_client.render_calls == ["INV-001"]
    assert mock_print.called
    assert mock_print.call_args.kwargs["wait"] is True


def test_label_print_step_uses_shipping_address_fallback() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    summary = InvoiceSummary(
        id="INV-001",
        invoice_number="R-001",
        contact_name="John Doe",
        display_country="AT",
    )
    full_invoice = {
        "id": "INV-001",
        "name": "John Doe",
        "street": "Billing St 1",
        "zip": "1010",
        "city": "Wien",
        "addressCountryCode": "AT",
        "deliveryName": "Jane Doe",
        "deliveryStreet": "Delivery St 5",
        "deliveryZip": "6020",
        "deliveryCity": "Innsbruck",
        "deliveryAddressCountry": "AT",
    }

    lines = service._shipping_lines_from_invoice(full_invoice, summary)  # noqa: SLF001

    assert "Jane Doe" in lines
    assert "Delivery St 5" in lines
    assert any("6020" in line for line in lines)


def test_label_print_step_falls_back_to_billing_when_no_delivery() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    summary = InvoiceSummary(
        id="INV-002",
        invoice_number="R-002",
        contact_name="Fallback Name",
        display_country="DE",
    )
    full_invoice = {
        "id": "INV-002",
        "name": "John Doe",
        "street": "Main St 1",
        "zip": "1010",
        "city": "Wien",
        "addressCountryCode": "AT",
    }

    lines = service._shipping_lines_from_invoice(full_invoice, summary)  # noqa: SLF001

    assert "John Doe" in lines
    assert "Main St 1" in lines
    assert any("1010" in line for line in lines)


def test_fullflow_invoice_and_label_steps() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    wix_orders = _WixOrdersPhysicalStub()
    service = InvoiceProcessingService(config, invoice_client, repo, wix_orders, mailer)
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="INV-001",
            invoice_number="R-001",
            contact_name="John Doe",
            order_reference="WIX-INV-001",
            address_country_code="AT",
        )
    ]

    with (
        patch(
            "xw_office.services.printing.invoice_printer.InvoicePrinter._queue_file"
        ) as mock_inv_print,
        patch(
            "xw_office.services.printing.label_printer.LabelPrinter.print_address"
        ) as mock_label_print,
        patch(
            "xw_office.services.printing.invoice_printer.InvoicePrinter._printer_name"
        ) as mock_printer_name,
        patch(
            "xw_office.services.printing.label_printer.LabelPrinter._printer_name"
        ) as mock_label_printer_name,
    ):
        mock_printer_name.return_value = "TestPrinter"
        mock_label_printer_name.return_value = "TestLabelPrinter"
        result = service.run_start_fullflow(full_mode=True)

    assert result["processed"] == 1
    assert result["failures"] == 0
    assert result["successful"] == 1
    assert mock_inv_print.called
    assert mock_label_print.called
    assert invoice_client.send_calls == [("INV-001", "VPR", False)]
    assert wix_orders.fulfillment_calls == [("WIX-INV-001", [{"id": "line-1", "quantity": 1}])]
    assert invoice_client.mail_calls == []
    assert mailer.calls[0]["to_email"] == "john@example.test"
    assert mailer.calls[0]["shared_sender_mailbox"] == "shop@xeisworks.at"
    assert mailer.calls[0]["subject"] == (
        "Rechnung und Versandbestätigung zu Bestellung WIX-INV-001 (R-001)"
    )
    assert "versendet wurde" in str(mailer.calls[0]["text_body"])
    assert len(mailer.calls[0]["attachments"]) == 1


def test_aftercare_failure_blocks_invoice_and_label_print() -> None:
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        repo,
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
    )
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="INV-AFTERCARE",
            invoice_number="R-AFTERCARE",
            contact_name="John Doe",
            order_reference="WIX-INV-001",
            address_country_code="AT",
        )
    ]

    with (
        patch.object(
            service,
            "_run_aftercare_delivery_note_step",
            side_effect=RuntimeError("customer_aftercare_case.sevdesk_contact_id missing"),
        ),
        patch.object(
            service,
            "_run_finalize_step",
            side_effect=lambda _summary, flags, **_kwargs: flags,
        ),
        patch.object(
            service,
            "_run_payment_step",
            side_effect=lambda _summary, flags: flags,
        ),
        patch.object(
            service,
            "_run_invoice_print_step",
            side_effect=lambda _summary, flags: replace(flags, invoice_printed=True),
        ) as invoice_print,
        patch.object(
            service,
            "_run_label_print_step",
            side_effect=lambda _summary, flags: replace(flags, label_printed=True),
        ) as label_print,
        patch.object(
            service,
            "_run_product_step",
            side_effect=lambda _summary, flags: replace(flags, wix_fulfilled=True),
        ),
        patch.object(
            service,
            "_run_mail_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, mail_sent=True),
        ),
    ):
        result = service.run_start_fullflow(full_mode=True)

    assert result["failures"] == 1
    assert result["successful"] == 0
    assert result["invoice_print_ids"] == ["INV-AFTERCARE"]
    assert result["label_print_ids"] == ["INV-AFTERCARE"]
    invoice_print.assert_not_called()
    label_print.assert_not_called()


def test_print_run_documents_continues_after_one_label_failure() -> None:
    service = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientE2E(),
        _SettingsRepoE2E(),
        None,
        _MailServiceStub(),
    )

    with patch.object(
        service,
        "print_label_for_invoice",
        side_effect=[FulfillmentFlags(label_printed=True), RuntimeError("label offline")],
    ) as print_label:
        result = service.print_run_documents(["INV-1", "INV-2", "INV-1"], labels=True)

    assert result["requested"] == 2
    assert result["printed"] == 1
    assert result["failures"] == [{"invoice_id": "INV-2", "error": "label offline"}]
    assert [call.kwargs for call in print_label.call_args_list] == [{"wait": True}, {"wait": True}]


def test_fullflow_prints_all_physical_output_before_fulfillment_and_mail() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    wix_orders = _WixOrdersPhysicalStub()
    service = InvoiceProcessingService(config, invoice_client, repo, wix_orders, mailer)
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="INV-001",
            invoice_number="R-001",
            contact_name="John Doe",
            order_reference="WIX-INV-001",
            address_country_code="AT",
        ),
        InvoiceSummary(
            id="INV-002",
            invoice_number="R-002",
            contact_name="Jane Doe",
            order_reference="WIX-INV-002",
            address_country_code="AT",
        ),
    ]

    events: list[str] = []

    def finalize(
        summary: InvoiceSummary, flags: FulfillmentFlags, **_kwargs: object
    ) -> FulfillmentFlags:
        events.append(f"finalize:{summary.id}")
        return replace(flags, payment_applicable=True)

    def invoice_print(summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
        events.append(f"invoice_print:{summary.id}")
        return replace(flags, invoice_printed=True)

    def label_print(summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
        events.append(f"label_print:{summary.id}")
        return replace(flags, label_printed=True)

    def wix_fulfillment(summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
        stored = json.loads(repo.values["rechnungen.fulfillment_status"])
        assert stored[summary.id]["invoice_printed"] is True
        assert stored[summary.id]["label_printed"] is True
        events.append(f"wix:{summary.id}")
        return replace(flags, product_ready=True, wix_fulfilled=True)

    def mail(
        summary: InvoiceSummary, flags: FulfillmentFlags, **_kwargs: object
    ) -> FulfillmentFlags:
        events.append(f"mail:{summary.id}")
        return replace(flags, mail_sent=True)

    with (
        patch.object(service, "_run_finalize_step", side_effect=finalize),
        patch.object(service, "_run_invoice_print_step", side_effect=invoice_print),
        patch.object(service, "_run_label_print_step", side_effect=label_print),
        patch.object(service, "_run_product_step", side_effect=wix_fulfillment),
        patch.object(service, "_run_mail_step", side_effect=mail),
    ):
        result = service.run_start_fullflow(full_mode=True)

    assert result["processed"] == 2
    assert result["failures"] == 0
    assert result["successful"] == 2
    assert events == [
        "finalize:INV-001",
        "invoice_print:INV-001",
        "label_print:INV-001",
        "finalize:INV-002",
        "invoice_print:INV-002",
        "label_print:INV-002",
        "wix:INV-001",
        "mail:INV-001",
        "wix:INV-002",
        "mail:INV-002",
    ]


def test_fullflow_orders_physical_invoices_by_wait_time_not_invoice_date() -> None:
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        repo,
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
    )
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="30",
            invoice_number="R-030",
            invoice_date="2026-11-01",
            source_created_at="2026-11-08T10:00:00+01:00",
            order_reference="WIX-30",
        ),
        InvoiceSummary(
            id="20",
            invoice_number="R-020",
            invoice_date="2026-11-12",
            source_created_at="2026-11-08T08:00:00+01:00",
            order_reference="WIX-20",
        ),
        InvoiceSummary(
            id="10",
            invoice_number="R-010",
            invoice_date="2026-11-15",
            source_created_at="2026-11-07T18:00:00+01:00",
            order_reference="WIX-10",
        ),
    ]
    print_events: list[str] = []

    with (
        patch.object(
            service,
            "_run_finalize_step",
            side_effect=lambda _summary, flags, **_kwargs: flags,
        ),
        patch.object(
            service,
            "_run_payment_step",
            side_effect=lambda _summary, flags: flags,
        ),
        patch.object(
            service,
            "_run_aftercare_delivery_note_step",
            side_effect=lambda _summary, flags: flags,
        ),
        patch.object(
            service,
            "_run_invoice_print_step",
            side_effect=lambda summary, flags: (
                print_events.append(f"invoice:{summary.id}") or replace(flags, invoice_printed=True)
            ),
        ),
        patch.object(
            service,
            "_run_label_print_step",
            side_effect=lambda summary, flags, **_kwargs: (
                print_events.append(f"label:{summary.id}") or replace(flags, label_printed=True)
            ),
        ),
        patch.object(
            service,
            "_run_product_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, wix_fulfilled=True),
        ),
        patch.object(
            service,
            "_run_mail_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, mail_sent=True),
        ),
    ):
        result = service.run_start_fullflow(full_mode=True)

    assert result["failures"] == 0
    assert result["invoice_print_ids"] == ["10", "20", "30"]
    assert result["label_print_ids"] == ["10", "20", "30"]
    assert print_events == [
        "invoice:10",
        "label:10",
        "invoice:20",
        "label:20",
        "invoice:30",
        "label:30",
    ]


def test_start_priority_uses_numeric_id_when_creation_time_is_missing() -> None:
    service = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientE2E(),
        _SettingsRepoE2E(),
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
    )
    summaries = [
        InvoiceSummary(id="103", invoice_date="2026-11-01", order_reference="WIX-103"),
        InvoiceSummary(id="101", invoice_date="2026-11-15", order_reference="WIX-101"),
        InvoiceSummary(id="102", invoice_date="2026-11-08", order_reference="WIX-102"),
    ]

    summaries.sort(key=service._start_processing_priority)  # noqa: SLF001

    assert [summary.id for summary in summaries] == ["101", "102", "103"]


def test_start_priority_uses_numeric_id_for_equal_creation_time() -> None:
    service = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientE2E(),
        _SettingsRepoE2E(),
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
    )
    created = "2026-11-08T08:00:00+01:00"
    summaries = [
        InvoiceSummary(id="202", source_created_at=created, order_reference="WIX-202"),
        InvoiceSummary(id="201", source_created_at=created, order_reference="WIX-201"),
    ]

    summaries.sort(key=service._start_processing_priority)  # noqa: SLF001

    assert [summary.id for summary in summaries] == ["201", "202"]


def test_start_priority_keeps_older_digital_invoice_after_physical_queue() -> None:
    class _MixedWixOrdersStub(_WixOrdersPhysicalStub):
        def is_reference_digital_only(self, reference: str) -> bool:
            return reference.startswith("DIGITAL-")

        def is_reference_manual_licensed_delivery(
            self,
            reference: str,
            *,
            use_cache: bool = True,
        ) -> bool:
            return reference.startswith("LICENSE-")

    service = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientE2E(),
        _SettingsRepoE2E(),
        _MixedWixOrdersStub(),
        _MailServiceStub(),
    )
    summaries = [
        InvoiceSummary(id="1", invoice_date="2026-11-01", order_reference="DIGITAL-1"),
        InvoiceSummary(id="4", invoice_date="2026-11-04", order_reference="PHYSICAL-4"),
        InvoiceSummary(id="2", invoice_date="2026-11-02", order_reference="LICENSE-2"),
        InvoiceSummary(id="3", invoice_date="2026-11-03", order_reference="PHYSICAL-3"),
    ]

    summaries.sort(key=service._start_processing_priority)  # noqa: SLF001

    assert [summary.id for summary in summaries] == ["3", "4", "1", "2"]


def test_buyer_note_actions_keep_chronology_and_paper_bundle_order(tmp_path) -> None:
    invoice_client = _InvoiceClientE2E()
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        _SettingsRepoE2E(),
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
    )
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(id="3", invoice_date="2026-11-08", order_reference="WIX-3"),
        InvoiceSummary(id="1", invoice_date="2026-11-06", order_reference="WIX-1"),
        InvoiceSummary(id="2", invoice_date="2026-11-07", order_reference="WIX-2"),
    ]
    delivery_note = tmp_path / "delivery-note.pdf"
    delivery_note.write_bytes(b"%PDF-1.4\ntest")
    events: list[str] = []
    note_actions = {
        "1": (
            BuyerNoteCase(
                invoice_id="1",
                invoice_number="R-1",
                order_reference="WIX-1",
                customer_name="Old Customer",
                address_lines=("Old Customer", "Old Street 1", "1010 Wien"),
            ),
            BuyerNoteReviewSelection(
                action=BUYER_NOTE_DELIVERY_NOTE,
                address_lines=("Old Customer", "Old Street 1", "1010 Wien"),
            ),
        ),
        "2": (
            BuyerNoteCase(
                invoice_id="2",
                invoice_number="R-2",
                order_reference="WIX-2",
                customer_name="Middle Customer",
            ),
            BuyerNoteReviewSelection(action=BUYER_NOTE_ACK),
        ),
        "3": (
            BuyerNoteCase(
                invoice_id="3",
                invoice_number="R-3",
                order_reference="WIX-3",
                customer_name="New Customer",
            ),
            BuyerNoteReviewSelection(action=BUYER_NOTE_SKIP),
        ),
    }

    with (
        patch.object(
            service,
            "_run_finalize_step",
            side_effect=lambda _summary, flags, **_kwargs: flags,
        ),
        patch.object(
            service,
            "_run_payment_step",
            side_effect=lambda _summary, flags: flags,
        ),
        patch.object(
            service,
            "_run_aftercare_delivery_note_step",
            side_effect=lambda _summary, flags: flags,
        ),
        patch.object(
            service._delivery_notes,
            "generate_pdf",
            side_effect=lambda _context: delivery_note,
        ),
        patch.object(
            service._invoice_printer,
            "print_pdf_bytes",
            side_effect=lambda _data, **_kwargs: events.append("delivery-note:1"),
        ),
        patch.object(
            service,
            "_run_invoice_print_step",
            side_effect=lambda summary, flags: (
                events.append(f"invoice:{summary.id}") or replace(flags, invoice_printed=True)
            ),
        ),
        patch.object(
            service,
            "_run_label_print_step",
            side_effect=lambda summary, flags, **_kwargs: (
                events.append(f"label:{summary.id}") or replace(flags, label_printed=True)
            ),
        ),
        patch.object(
            service,
            "_run_product_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, wix_fulfilled=True),
        ),
        patch.object(
            service,
            "_run_mail_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, mail_sent=True),
        ),
    ):
        result = service.run_start_fullflow(
            full_mode=True,
            buyer_note_actions=note_actions,
        )

    assert result["failures"] == 0
    assert result["skipped"] == 1
    assert result["invoice_print_ids"] == ["1", "2"]
    assert events == [
        "delivery-note:1",
        "invoice:1",
        "label:1",
        "invoice:2",
        "label:2",
    ]


def test_fullflow_stops_before_fulfillment_and_mail_when_invoice_print_fails() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    wix_orders = _WixOrdersPhysicalStub()
    service = InvoiceProcessingService(config, invoice_client, repo, wix_orders, mailer)
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="INV-001",
            invoice_number="R-001",
            contact_name="John Doe",
            order_reference="WIX-INV-001",
            address_country_code="AT",
        )
    ]

    with patch.object(
        service._invoice_printer,  # noqa: SLF001
        "print_pdf_bytes",
        side_effect=RuntimeError("printer offline"),
    ):
        result = service.run_start_fullflow(full_mode=True)

    assert result["failures"] == 1
    assert result["successful"] == 0
    assert wix_orders.fulfillment_calls == []
    assert invoice_client.mail_calls == []


def test_fullflow_skips_print_for_digital_only_wix_orders() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    wix_orders = _WixOrdersDigitalOnlyStub()
    service = InvoiceProcessingService(config, invoice_client, repo, wix_orders, mailer)

    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="INV-DIGI-001",
            invoice_number="R-DIGI-001",
            contact_name="John Doe",
            order_reference="WIX-12345",
        )
    ]

    with (
        patch(
            "xw_office.services.printing.invoice_printer.InvoicePrinter._queue_file"
        ) as mock_inv_print,
        patch(
            "xw_office.services.printing.label_printer.LabelPrinter.print_address"
        ) as mock_label_print,
    ):
        result = service.run_start_fullflow(full_mode=True)

    assert result["processed"] == 1
    assert result["failures"] == 0
    assert result["successful"] == 1
    assert invoice_client.send_calls == [("INV-DIGI-001", "VPDF", False)]
    assert invoice_client.mail_calls == []
    assert mailer.calls[0]["to_email"] == "digital@example.test"
    assert mailer.calls[0]["subject"] == "Rechnung zu Bestellung WIX-12345 (R-001)"
    assert "Download-Link" in str(mailer.calls[0]["text_body"])
    assert "Versandbestätigung" not in str(mailer.calls[0]["subject"])
    assert len(mailer.calls) == 1
    stored = json.loads(repo.values["rechnungen.fulfillment_status"])
    assert stored["INV-DIGI-001"]["mail_sent"] is True
    assert not mock_inv_print.called
    assert not mock_label_print.called


def test_digital_fullflow_finalizes_before_graph_mail_fallback() -> None:
    class _FinalizingInvoiceClient(_InvoiceClientE2E):
        def __init__(self) -> None:
            super().__init__()
            self.finalized = False
            self.fail_mail = True

        def fetch_invoice_by_id(self, invoice_id: str) -> dict:
            payload = super().fetch_invoice_by_id(invoice_id)
            payload["status"] = 200 if self.finalized else 100
            payload["invoiceNumber"] = "RE-263001" if self.finalized else ""
            return payload

        def send_invoice_document(
            self, invoice_id: str, *, send_type: str, send_draft: bool
        ) -> None:
            super().send_invoice_document(
                invoice_id,
                send_type=send_type,
                send_draft=send_draft,
            )
            self.finalized = True

    invoice_client = _FinalizingInvoiceClient()
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="INV-DIGI-FALLBACK",
            invoice_number="",
            contact_name="John Doe",
            order_reference="WIX-12345",
            status_code=100,
        )
    ]
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        _SettingsRepoE2E(),
        _WixOrdersDigitalOnlyStub(),
        mailer,
    )

    result = service.run_start_fullflow(full_mode=True)

    assert result["failures"] == 0
    assert invoice_client.send_calls == [("INV-DIGI-FALLBACK", "VPDF", False)]
    assert len(mailer.calls) == 1
    attachment = mailer.calls[0]["attachments"][0]
    assert attachment.filename == "RE-263001.pdf"


def test_finalize_reuses_validated_positions_and_inventory_failure_is_non_blocking() -> None:
    invoice_client = _InvoiceClientE2E()
    inventory = Mock()
    inventory.apply_invoice_context.side_effect = RuntimeError("Movement would drive on_hand to -1")
    service = InvoiceProcessingService(
        AppConfig(inventory=InventorySection(start_stock_booking_enabled=True)),
        invoice_client,
        _SettingsRepoE2E(),
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
        invoice_inventory=inventory,
    )
    summary = InvoiceSummary(id="INV-STOCK-1", order_reference="21766")
    context = SimpleNamespace(
        positions=(SimpleNamespace(source_id="POS-1"),),
        positions_loaded=True,
    )

    with patch.object(
        service,
        "load_invoice_work_context",
        return_value=context,
    ) as load_context:
        flags = service._run_finalize_step(  # noqa: SLF001
            summary,
            FulfillmentFlags(),
            printed_copy=True,
        )

    assert invoice_client.send_calls == [("INV-STOCK-1", "VPR", False)]
    load_context.assert_called_once_with(summary, load_positions=True, force=True)
    inventory.validate_invoice_context.assert_called_once_with(context.positions)
    inventory.apply_invoice_context.assert_called_once_with(
        document_id="INV-STOCK-1",
        positions=context.positions,
    )
    assert "Product-Hub-Bestandsbuchung fehlgeschlagen" in flags.last_warning


def test_fullflow_resumes_stranded_physical_invoice_without_duplicate_print() -> None:
    class _FinalizedPhysicalInvoiceClient(_InvoiceClientE2E):
        def list_invoice_summaries(
            self, *, limit: int, offset: int, status: int | None = None
        ) -> list[InvoiceSummary]:
            return []

        def fetch_invoice_by_id(self, invoice_id: str) -> dict:
            payload = super().fetch_invoice_by_id(invoice_id)
            payload.update(
                {
                    "status": 200,
                    "invoiceNumber": "RE-262719",
                    "customerInternalNote": "21766",
                    "create": "2026-11-09T16:50:41+01:00",
                }
            )
            return payload

    invoice_client = _FinalizedPhysicalInvoiceClient()
    repo = _SettingsRepoE2E()
    repo.values["rechnungen.fulfillment_status"] = json.dumps(
        {
            "138929853": FulfillmentFlags(
                payment_applicable=True,
                last_run_iso=(datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
                last_error="Movement would drive on_hand to -1",
            ).as_row_payload()
        }
    )
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        repo,
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
    )
    prints: list[str] = []

    with (
        patch.object(
            service,
            "_run_invoice_print_step",
            side_effect=lambda summary, flags: (
                prints.append(f"invoice:{summary.order_reference}")
                or replace(flags, invoice_printed=True)
            ),
        ),
        patch.object(
            service,
            "_run_label_print_step",
            side_effect=lambda summary, flags, **_kwargs: (
                prints.append(f"label:{summary.order_reference}")
                or replace(flags, label_printed=True)
            ),
        ),
        patch.object(
            service,
            "_run_payment_step",
            side_effect=lambda _summary, flags: replace(flags, payment_booked=True),
        ),
        patch.object(
            service,
            "_run_product_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, wix_fulfilled=True),
        ),
        patch.object(
            service,
            "_run_mail_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, mail_sent=True),
        ),
    ):
        first = service.run_start_fullflow(full_mode=True)
        second = service.run_start_fullflow(full_mode=True)

    assert first["resumed"] == 1
    assert first["failures"] == 0
    assert second["resumed"] == 0
    assert prints == ["invoice:21766", "label:21766"]
    flags = service.read_fulfillment_flags("138929853")
    assert flags.invoice_printed is True
    assert flags.label_printed is True
    assert flags.mail_sent is True


def test_fullflow_uses_finalized_revision_for_physical_followup() -> None:
    class _ChangingInvoiceClient(_InvoiceClientE2E):
        finalized = False
        payment_booked = False

        def list_invoice_summaries(self, *, limit: int, offset: int, status: int | None = None):
            if offset or status != 100 or self.finalized:
                return []
            return [InvoiceSummary(
                id="INV-001",
                invoiceNumber="R-DRAFT",
                order_reference="WIX-001",
                sourceUpdatedAt="draft-revision",
            )]

        def fetch_invoice_by_id(self, invoice_id: str) -> dict:
            payload = super().fetch_invoice_by_id(invoice_id)
            payload.update({
                "status": 1000 if self.payment_booked else (200 if self.finalized else 100),
                "invoiceNumber": "R-FINAL" if self.finalized else "R-DRAFT",
                "update": "paid-revision" if self.payment_booked else ("final-revision" if self.finalized else "draft-revision"),
                "customerInternalNote": "WIX-001",
            })
            return payload

        def send_invoice_document(self, invoice_id: str, *, send_type: str, send_draft: bool) -> None:
            super().send_invoice_document(invoice_id, send_type=send_type, send_draft=send_draft)
            self.finalized = True

    invoice_client = _ChangingInvoiceClient()
    service = InvoiceProcessingService(
        AppConfig(), invoice_client, _SettingsRepoE2E(), _WixOrdersPhysicalStub(),
    )
    observed: list[tuple[str, str]] = []

    def check_current(summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
        detail = service._fetch_invoice_detail(  # noqa: SLF001
            summary.id, expected_source_updated_at=summary.source_updated_at,
        )
        observed.append((summary.source_updated_at, detail["invoiceNumber"]))
        return flags

    def book_payment(summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
        check_current(summary, flags)
        invoice_client.payment_booked = True
        service.invalidate_invoice_detail_cache(summary.id)
        return replace(flags, payment_booked=True)

    def send_mail(summary: InvoiceSummary, flags: FulfillmentFlags, **_kwargs: object) -> FulfillmentFlags:
        check_current(summary, flags)
        return replace(flags, mail_sent=True)

    with (
        patch.object(service, "_run_aftercare_delivery_note_step", side_effect=check_current),
        patch.object(service, "_run_invoice_print_step", side_effect=lambda _s, f: replace(f, invoice_printed=True)),
        patch.object(service, "_run_label_print_step", side_effect=lambda _s, f, **_kw: replace(f, label_printed=True)),
        patch.object(service, "_run_payment_step", side_effect=book_payment),
        patch.object(service, "_run_product_step", side_effect=lambda _s, f, **_kw: replace(f, wix_fulfilled=True)),
        patch.object(service, "_run_mail_step", side_effect=send_mail),
    ):
        result = service.run_start_fullflow(full_mode=True)

    assert result["failures"] == 0
    assert result["successful"] == 1
    assert observed == [
        ("final-revision", "R-FINAL"),
        ("final-revision", "R-FINAL"),
        ("paid-revision", "R-FINAL"),
    ]
    assert invoice_client.send_calls == [("INV-001", "VPR", False)]


def test_fullflow_runs_independent_post_processing_concurrently() -> None:
    invoice_client = _InvoiceClientE2E()
    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(id="101", order_reference="WIX-101"),
        InvoiceSummary(id="102", order_reference="WIX-102"),
    ]
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        _SettingsRepoE2E(),
        _WixOrdersPhysicalStub(),
        _MailServiceStub(),
    )
    payment_barrier = Barrier(2, timeout=2)

    def book_payment(_summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
        payment_barrier.wait()
        return replace(flags, payment_booked=True)

    with (
        patch.object(
            service,
            "_run_finalize_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, payment_applicable=True),
        ),
        patch.object(
            service,
            "_run_invoice_print_step",
            side_effect=lambda _summary, flags: replace(flags, invoice_printed=True),
        ),
        patch.object(
            service,
            "_run_label_print_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, label_printed=True),
        ),
        patch.object(
            service,
            "_run_payment_step",
            side_effect=book_payment,
        ),
        patch.object(
            service,
            "_run_product_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, wix_fulfilled=True),
        ),
        patch.object(
            service,
            "_run_mail_step",
            side_effect=lambda _summary, flags, **_kwargs: replace(flags, mail_sent=True),
        ),
    ):
        result = service.run_start_fullflow(full_mode=True)

    assert result["failures"] == 0
    assert result["successful"] == 2


def test_fullflow_resumes_incomplete_finalized_digital_invoice_once() -> None:
    class _FinalizedInvoiceClient(_InvoiceClientE2E):
        def list_invoice_summaries(
            self, *, limit: int, offset: int, status: int | None = None
        ) -> list[InvoiceSummary]:
            return []

        def fetch_invoice_by_id(self, invoice_id: str) -> dict:
            payload = super().fetch_invoice_by_id(invoice_id)
            payload.update(
                {
                    "status": 200,
                    "invoiceNumber": "RE-RESUME-1",
                    "customerInternalNote": "WIX-21466",
                }
            )
            return payload

    invoice_client = _FinalizedInvoiceClient()
    repo = _SettingsRepoE2E()
    repo.values["rechnungen.fulfillment_status"] = json.dumps(
        {
            "INV-RESUME-1": FulfillmentFlags(
                payment_applicable=True,
                payment_booked=True,
                last_run_iso=datetime.now(timezone.utc).isoformat(),
                last_error="Wix temporarily unavailable",
            ).as_row_payload()
        }
    )
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        repo,
        _WixOrdersDigitalOnlyStub(),
        mailer,
    )

    first = service.run_start_fullflow(full_mode=True)
    second = service.run_start_fullflow(full_mode=True)

    assert first["resumed"] == 1
    assert first["failures"] == 0
    assert first["successful"] == 1
    assert second["resumed"] == 0
    assert invoice_client.send_calls == []
    assert invoice_client.mail_calls == []
    assert len(mailer.calls) == 1
    flags = service.read_fulfillment_flags("INV-RESUME-1")
    assert flags.wix_fulfilled is True
    assert flags.mail_sent is True
    assert flags.last_error == ""


def test_fullflow_never_resumes_cancelled_digital_invoice() -> None:
    class _CancelledInvoiceClient(_InvoiceClientE2E):
        def list_invoice_summaries(
            self, *, limit: int, offset: int, status: int | None = None
        ) -> list[InvoiceSummary]:
            return []

        def fetch_invoice_by_id(self, invoice_id: str) -> dict:
            payload = super().fetch_invoice_by_id(invoice_id)
            payload.update(
                {
                    "status": 1001,
                    "invoiceNumber": "RE-CANCELLED-1",
                    "customerInternalNote": "WIX-21466",
                }
            )
            return payload

    invoice_client = _CancelledInvoiceClient()
    repo = _SettingsRepoE2E()
    repo.values["rechnungen.fulfillment_status"] = json.dumps(
        {
            "INV-CANCELLED-1": FulfillmentFlags(
                last_run_iso=datetime.now(timezone.utc).isoformat(),
                last_error="mail failed",
            ).as_row_payload()
        }
    )
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        repo,
        _WixOrdersDigitalOnlyStub(),
        _MailServiceStub(),
    )

    result = service.run_start_fullflow(full_mode=True)

    assert result["resumed"] == 0
    assert invoice_client.mail_calls == []


def test_fullflow_ignores_stale_digital_resume_journal() -> None:
    class _OldInvoiceClient(_InvoiceClientE2E):
        def list_invoice_summaries(
            self, *, limit: int, offset: int, status: int | None = None
        ) -> list[InvoiceSummary]:
            return []

        def fetch_invoice_by_id(self, invoice_id: str) -> dict:
            payload = super().fetch_invoice_by_id(invoice_id)
            payload.update(
                {
                    "status": 200,
                    "invoiceNumber": "RE-OLD-1",
                    "customerInternalNote": "WIX-21466",
                }
            )
            return payload

    invoice_client = _OldInvoiceClient()
    repo = _SettingsRepoE2E()
    repo.values["rechnungen.fulfillment_status"] = json.dumps(
        {
            "INV-OLD-1": FulfillmentFlags(
                last_run_iso="2020-01-01T00:00:00+00:00",
                last_error="old failure",
            ).as_row_payload()
        }
    )
    service = InvoiceProcessingService(
        AppConfig(),
        invoice_client,
        repo,
        _WixOrdersDigitalOnlyStub(),
        _MailServiceStub(),
    )

    result = service.run_start_fullflow(full_mode=True)

    assert result["resumed"] == 0
    assert invoice_client.mail_calls == []


@pytest.mark.parametrize("legacy_cart", [False, True])
@pytest.mark.parametrize("full_mode", [False, True])
def test_fullflow_routes_manual_license_before_generic_digital_only(
    legacy_cart: bool, full_mode: bool, tmp_path: Path,
) -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    class Wix(_WixOrdersDigitalOnlyStub):
        def is_reference_manual_licensed_delivery(self, reference: str, **_kwargs: object) -> bool:
            assert reference == "21222"
            raw = {
                "lineItems": [
                    {"name": "Test score", "physicalProperties": {
                        "sku": "XW-010" if legacy_cart else "XW-123", "shippable": legacy_cart,
                    }, "customLineItem": not legacy_cart},
                    {"name": "Digital Delivery Handling", "physicalProperties": {
                        "sku": "XW-033", "shippable": legacy_cart,
                    }, "customLineItem": not legacy_cart},
                ],
            }
            return WixOrdersClient.order_requires_manual_license(raw)
    wix_orders = Wix()
    engine = create_engine(f"sqlite:///{(tmp_path / 'licenses.sqlite').as_posix()}")
    DigitalLicenseFulfillment.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    license_queue = DigitalLicenseFulfillmentRepository(sessions)
    service = InvoiceProcessingService(
        config, invoice_client, repo, wix_orders, mailer,
        digital_license_fulfillment=license_queue,
    )
    summary = InvoiceSummary.from_api_object({
        "id": "INV-LICENSE-001",
        "invoiceNumber": "R-LICENSE-001",
        "addressName": "John Doe",
        "status": 100,
        "reference": "19001",
        "customerInternalNote": "21222",
    })
    invoice_client.list_invoice_summaries = lambda **_: [summary]

    finalized = []

    def finalize(current: InvoiceSummary) -> InvoiceSummary:
        # A new repository can find the case even if START stops during finalization.
        reopened_queue = DigitalLicenseFulfillmentRepository(sessions)
        row = reopened_queue.get(current.id)
        assert row is not None and row.order_reference == "21222"
        finalized.append(current)
        return current.model_copy(update={"status_code": 200})

    try:
        with (
            patch.object(service, "finalize_invoice_without_delivery", side_effect=finalize),
            patch.object(service, "_run_payment_step", side_effect=lambda _summary, flags: flags),
        ):
            result = service.run_start_fullflow(full_mode=full_mode)

        assert license_queue.count_open() == 1
    finally:
        engine.dispose()

    assert result["failures"] == 0
    assert result["successful"] == 1
    assert result["pending_digital_license_case_ids"] == ["INV-LICENSE-001"]
    assert [item.id for item in finalized] == ["INV-LICENSE-001"]
    assert invoice_client.mail_calls == []
    assert result["invoice_print_ids"] == []
    assert result["label_print_ids"] == []
    assert result["stock_consumed_invoice_ids"] == []


def test_start_fullflow_honors_abort_between_invoices() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    invoice_client.list_invoice_summaries = lambda **kwargs: (
        [
            InvoiceSummary(id="INV-001", invoice_number="R-001", contact_name="John Doe"),
            InvoiceSummary(id="INV-002", invoice_number="R-002", contact_name="Jane Doe"),
        ]
        if kwargs.get("offset", 0) == 0 and kwargs.get("status") == 100
        else []
    )

    state = {"checks": 0}

    def should_abort() -> bool:
        state["checks"] += 1
        return state["checks"] > 1

    result = service.run_start_fullflow(full_mode=False, should_abort=should_abort)

    assert result["processed"] == 1
    assert result["successful"] == 1
    assert result["failures"] == 0
    assert result["aborted"] is True
    assert invoice_client.send_calls == [("INV-001", "VPDF", False)]
    assert invoice_client.mail_calls == []
    assert len(mailer.calls) == 1


def test_mail_only_fullflow_uses_shop_mailbox_when_no_print_copy_exists() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    invoice_client.list_invoice_summaries = lambda **_: [
        InvoiceSummary(
            id="INV-ORDER-001",
            invoice_number="R-ORDER-001",
            contact_name="John Doe",
            order_reference="20519",
        )
    ]

    result = service.run_start_fullflow(full_mode=False)

    assert result["processed"] == 1
    assert result["failures"] == 0
    assert invoice_client.send_calls == [("INV-ORDER-001", "VPDF", False)]
    assert invoice_client.mail_calls == []
    assert mailer.calls[0]["to_email"] == "john@example.test"
    assert mailer.calls[0]["shared_sender_mailbox"] == "shop@xeisworks.at"
    stored = json.loads(repo.values["rechnungen.fulfillment_status"])
    assert stored["INV-ORDER-001"]["mail_sent"] is True


def test_mail_step_uses_graph_only_when_sevdesk_mail_fails() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    invoice_client.fail_mail = True
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    summary = InvoiceSummary(id="INV-001", invoice_number="R-001", contact_name="John Doe")
    result = service._run_mail_step(summary, FulfillmentFlags())  # noqa: SLF001

    assert result.mail_sent is True
    assert invoice_client.mail_calls == []
    assert len(mailer.calls) == 1
    assert mailer.calls[0]["to_email"] == "john@example.test"
    assert len(mailer.calls[0]["attachments"]) == 1


def test_print_label_for_invoice_uses_override_lines_and_persists_flag() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    with patch(
        "xw_office.services.printing.label_printer.LabelPrinter.print_address"
    ) as mock_label_print:
        result = service.print_label_for_invoice(
            "INV-001",
            override_lines=["John Doe", "Edited Street 9", "6020 Innsbruck", "AT"],
        )

    mock_label_print.assert_called_once_with(
        ["John Doe", "Edited Street 9", "6020 Innsbruck", "AT"], wait=True,
    )
    assert result.label_printed is True
    stored = repo.get_value_json("rechnungen.fulfillment_status") or ""
    assert "label_printed" in stored


@pytest.mark.parametrize(
    ("action", "printer_method", "flag"),
    [
        ("print_label_for_invoice", "_label_printer", "label_printed"),
        ("print_invoice_for_invoice", "_invoice_printer", "invoice_printed"),
    ],
)
def test_direct_print_failure_does_not_persist_success_and_can_be_retried(
    action: str, printer_method: str, flag: str,
) -> None:
    repo = _SettingsRepoE2E()
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientE2E(), repo, None)
    printer = getattr(service, printer_method)
    method = "print_address" if flag == "label_printed" else "print_pdf_bytes"
    with patch.object(printer, method, side_effect=[RuntimeError("Drucker offline"), None]) as dispatch:
        with pytest.raises(RuntimeError, match="offline"):
            getattr(service, action)("INV-001")
        assert getattr(service.read_fulfillment_flags("INV-001"), flag) is False
        assert getattr(getattr(service, action)("INV-001"), flag) is True
    assert dispatch.call_count == 2
    assert all(call.kwargs["wait"] is True for call in dispatch.call_args_list)


def test_invoice_label_status_rejects_unconfirmed_queue_dispatch() -> None:
    repo = _SettingsRepoE2E()
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientE2E(), repo, None)
    with patch.object(service._label_printer, "print_address") as dispatch:
        with pytest.raises(ValueError, match="bestaetigt"):
            service.print_label_for_invoice(
                "INV-001", override_lines=["Synthetic recipient", "Example street"], wait=False
            )
    dispatch.assert_not_called()
    assert service.read_fulfillment_flags("INV-001").label_printed is False


def test_fulfillment_flags_persist_across_batch() -> None:
    config = AppConfig()
    invoice_client = _InvoiceClientE2E()
    repo = _SettingsRepoE2E()
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(config, invoice_client, repo, None, mailer)

    flags = FulfillmentFlags(invoice_printed=True, last_run_iso="2026-04-04T09:00:00")
    service.write_fulfillment_flags("123", flags)

    loaded = service.read_fulfillment_flags("123")

    assert loaded.invoice_printed is True
    assert loaded.last_run_iso == "2026-04-04T09:00:00"
    stored = json.loads(repo.values["rechnungen.fulfillment_status"])
    assert stored["123"]["invoice_printed"] is True
