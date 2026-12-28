"""Tests for invoice processing service post-processing rules."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from xw_office.core.config import AppConfig, InventorySection
from xw_office.services.invoice_processing.context import InvoiceWorkContext
from xw_office.services.invoice_processing.service import FulfillmentFlags, InvoiceProcessingService
from xw_office.services.sevdesk.invoice_client import InvoiceSummary


def _stock_enabled_config() -> AppConfig:
    return AppConfig(inventory=InventorySection(start_stock_booking_enabled=True))


def test_recent_invoice_batch_is_cached_when_prepayment_adds_an_invoice(monkeypatch) -> None:
    recent = InvoiceSummary(id="1", status=1000)
    pending = InvoiceSummary(id="2", status=200)
    page_requests = []

    def list_recent(**kwargs):
        page_requests.append(kwargs)
        return [recent]

    client = SimpleNamespace(list_recent_non_draft_summaries=list_recent)
    service = InvoiceProcessingService(AppConfig(), client, None)  # type: ignore[arg-type]
    case = {"state": "PAID_READY", "due_date": "2026-12-10", "amount": "10.00", "currency": "EUR"}
    monkeypatch.setattr(
        service, "prepayment",
        SimpleNamespace(store=SimpleNamespace(snapshot=lambda: {"cases": {"2": case}})),
    )
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _id: pending)

    rows, summaries = service.load_recent_non_draft_batch()
    assert [summary.id for summary in summaries] == ["1", "2"]
    assert rows[-1]["__prepayment_injected__"] is True
    assert service.load_recent_non_draft_batch() == (rows, summaries)
    assert len(page_requests) == 1


class _InvoiceClientStub:
    def __init__(self, rows: list[InvoiceSummary]) -> None:
        self._rows = rows
        self.render_calls: list[str] = []
        self.invoice_payloads: dict[str, dict[str, object]] = {}
        self.mail_calls: list[dict[str, object]] = []
        self.fail_mail = False
        self.check_accounts = {"Stripe": 11, "Mollie": 12}
        self.linked_transactions: dict[int, list[dict[str, object]]] = {}
        self.existing_transactions: dict[int, list[dict[str, object]]] = {}
        self.created_transactions: list[dict[str, object]] = []
        self.booked_transactions: list[dict[str, object]] = []
        self.book_result_status = "booked"
        self.invoice_positions: dict[str, list[dict[str, object]]] = {}
        self.position_fetch_errors: dict[str, Exception] = {}
        self.position_fetch_calls: list[str] = []
        self.invoice_fetch_calls = 0
        self.fail_invoice_fetch_call: int | None = None
        self.send_invoice_mail_calls = 0
        self.send_invoice_document_calls = 0
        self.fail_send_invoice_document = False

    def list_invoice_summaries(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: int | None = None,
    ) -> list[InvoiceSummary]:
        return list(self._rows)

    def fetch_invoice_by_id(self, invoice_id: str) -> dict[str, object]:
        self.invoice_fetch_calls += 1
        if self.invoice_fetch_calls == self.fail_invoice_fetch_call:
            raise TimeoutError("sevDesk readback timed out")
        if invoice_id in self.invoice_payloads:
            return dict(self.invoice_payloads[invoice_id])
        return {
            "id": invoice_id,
            "invoiceNumber": "RE-TEST-1",
            "name": "Max Mustermann",
            "contact": {"emails": [{"value": "max@example.test"}]},
        }

    def fetch_invoice_positions(self, invoice_id: str) -> list[dict[str, object]]:
        self.position_fetch_calls.append(invoice_id)
        error = self.position_fetch_errors.get(invoice_id)
        if error is not None:
            raise error
        return list(self.invoice_positions.get(invoice_id, []))

    def render_invoice_pdf(self, invoice_id: str) -> None:
        self.render_calls.append(invoice_id)

    def get_invoice_pdf(self, invoice_id: str) -> bytes:
        return b"%PDF-1.4\nstub"

    def send_invoice_document(self, invoice_id: str, *, send_type: str, send_draft: bool) -> None:
        self.send_invoice_document_calls += 1
        self.last_send_document = {
            "invoice_id": invoice_id,
            "send_type": send_type,
            "send_draft": send_draft,
        }
        if self.fail_send_invoice_document:
            raise TimeoutError("sevDesk finalize response timed out")

    def send_invoice_via_email(
        self,
        invoice_id: str,
        *,
        to_email: str,
        subject: str,
        text: str,
        copy: bool = True,
    ) -> dict[str, object]:
        self.send_invoice_mail_calls += 1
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
        return {"ok": True}

    @staticmethod
    def invoice_reference(invoice: dict[str, object]) -> str:
        for key in ("reference", "customerInternalNote", "customerInternalNoteText", "referenceNumber", "orderNumber"):
            value = str(invoice.get(key) or "").strip()
            if value:
                return value
        return ""

    def get_check_account_id_by_name(self, name: str, *, preferred_types: tuple[str, ...] = ()) -> int | None:
        return self.check_accounts.get(name)

    def get_invoice_check_account_transactions(self, invoice_id: int) -> list[dict[str, object]]:
        return list(self.linked_transactions.get(invoice_id, []))

    def find_check_account_transactions(
        self,
        check_account_id: int,
        *,
        purpose: str = "",
        start_date: object = None,
        end_date: object = None,
    ) -> list[dict[str, object]]:
        rows = list(self.existing_transactions.get(check_account_id, []))
        if not purpose:
            return rows
        exact = str(purpose).strip().casefold()
        return [row for row in rows if str(row.get("paymtPurpose") or "").strip().casefold() == exact]

    def create_check_account_transaction(
        self,
        check_account_id: int,
        amount: float,
        *,
        value_date: object,
        payee: str,
        purpose: str,
    ) -> int:
        tx_id = 900 + len(self.created_transactions)
        payload = {
            "id": tx_id,
            "check_account_id": check_account_id,
            "amount": amount,
            "value_date": value_date,
            "payee": payee,
            "purpose": purpose,
        }
        self.created_transactions.append(payload)
        self.existing_transactions.setdefault(check_account_id, []).append(
            {"id": tx_id, "paymtPurpose": purpose}
        )
        return tx_id

    def book_invoice_with_transaction(
        self,
        invoice_id: int,
        amount: float,
        *,
        check_account_id: int,
        transaction_id: int,
        booking_date: int,
    ) -> dict[str, object]:
        self.booked_transactions.append(
            {
                "invoice_id": invoice_id,
                "amount": amount,
                "check_account_id": check_account_id,
                "transaction_id": transaction_id,
                "booking_date": booking_date,
            }
        )
        if self.book_result_status in {"booked", "already_booked", "invoice_already_paid"}:
            self.linked_transactions.setdefault(invoice_id, []).append({"id": transaction_id})
        return {
            "status": self.book_result_status,
            "invoice_status": "200" if self.book_result_status == "not_booked" else "1000",
            "tx_status": "100" if self.book_result_status == "not_booked" else "400",
        }


class _RepoStub:
    def __init__(self, data: dict[str, str]) -> None:
        self._data = data

    def get_value_json(self, key: str) -> str | None:
        return self._data.get(key)

    def set_value_json(self, key: str, value_json: str) -> None:
        self._data[key] = value_json


class _ClaimRepoStub(_RepoStub):
    def mutate_value_json(self, key: str, mutator: object) -> str:
        self._data[key] = mutator(self._data.get(key))  # type: ignore[operator]
        return self._data[key]


class _UnavailableRepoStub(_RepoStub):
    calls = 0

    def get_value_json(self, key: str) -> str | None:
        self.calls += 1
        raise ConnectionError("database unavailable")


def test_last_start_overview_round_trips_through_settings_repository() -> None:
    repo = _ClaimRepoStub({})
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), repo)  # type: ignore[arg-type]
    payload = {
        "schema_version": 1,
        "saved_at": "2026-09-17T12:00:00+02:00",
        "print_products": [{"sku": "XW-010", "title": "Marsch", "quantity": 1}],
        "unreleased_assignments": [
            {"title": "Marsch", "shipping_name": "Anna Versand", "order_reference": "20910"}
        ],
    }

    service.write_last_start_overview(payload)

    assert service.read_last_start_overview() == payload


def test_last_start_overview_preserves_runs_across_stale_settings_writes() -> None:
    repo = _ClaimRepoStub({})
    first_pc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), repo)  # type: ignore[arg-type]
    second_pc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), repo)  # type: ignore[arg-type]
    legacy = {"schema_version": 1, "saved_at": "2026-11-15T20:00:00+01:00", "processed": 2}
    first_pc.write_last_start_overview(legacy)
    early = {"run_id": "early", "saved_at": "2026-11-16T19:00:00+01:00"}
    late = {"run_id": "late", "saved_at": "2026-11-16T18:30:00+00:00"}
    second_pc.write_last_start_overview({"schema_version": 4, "runs": [late]})
    merged = first_pc.write_last_start_overview({"schema_version": 4, "runs": [early]})

    assert merged == first_pc.read_last_start_overview()
    assert [run.get("run_id") for run in merged["runs"]] == ["late", "early", None]
    assert merged["runs"][-1]["products_complete"] is False
    assert merged["runs"][-1]["processed"] == 2


def test_last_start_overview_uses_local_fallback_without_database(monkeypatch, tmp_path) -> None:
    target = tmp_path / "last-start.json"
    monkeypatch.setattr(
        "xw_office.services.invoice_processing.service._LAST_START_OVERVIEW_PATH",
        target,
    )
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), None)  # type: ignore[arg-type]
    payload = {"schema_version": 1, "saved_at": "2026-09-17T12:00:00+02:00"}

    service.write_last_start_overview(payload)

    assert target.exists()
    assert service.read_last_start_overview() == payload


class _WixOrdersStub:
    def __init__(self) -> None:
        self.calls = 0
        self._digital_only = False
        self._fulfillment_status = "NOT_FULFILLED"
        self._fulfillable_items: list[dict[str, str]] = []
        self._fulfillments: list[dict[str, str]] = []
        self.orders: dict[str, dict[str, object]] = {}
        self.line_items: dict[str, list[object]] = {}
        self.payment_details: dict[str, dict[str, object]] = {}
        self.create_fulfillment_calls = 0
        self.create_fulfillment_result: dict[str, str] = {"id": "fulfillment-1"}

    def has_credentials(self) -> bool:
        return True

    def resolve_order_address_lines(self, reference: str) -> list[str]:
        self.calls += 1
        if reference == "12345":
            return ["Wix Name", "Wix Strasse 1", "1010 Wien", "AT"]
        return []

    def list_fulfillments(self, reference: str) -> list[dict[str, str]]:
        return list(self._fulfillments)

    def resolve_order_summary(self, reference: str) -> dict[str, str]:
        return {
            "wix_customer_email": "wix@example.test",
            "wix_customer_name": "Wix Name",
        }

    def resolve_order(self, reference: str) -> dict[str, object]:
        return dict(self.orders.get(reference, {}))

    @staticmethod
    def shipping_address_lines_from_order(order: dict[str, object]) -> list[str]:
        value = order.get("shipping_lines")
        return list(value) if isinstance(value, list) else []

    @staticmethod
    def billing_address_lines_from_order(order: dict[str, object]) -> list[str]:
        value = order.get("billing_lines")
        return list(value) if isinstance(value, list) else []

    def is_reference_digital_only(self, reference: str) -> bool:
        return self._digital_only

    def get_fulfillable_items(self, reference: str) -> list[dict[str, str]]:
        return list(self._fulfillable_items)

    def physical_fulfillment_line_items(self, reference: str) -> list[dict[str, object]]:
        order = self.orders.get(reference, {})
        raw_items = order.get("lineItems") if isinstance(order.get("lineItems"), list) else []
        items: list[dict[str, object]] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            item_id = str(raw.get("id") or "").strip()
            if item_id:
                items.append({"id": item_id, "quantity": int(raw.get("quantity") or 1)})
        return items

    def create_fulfillment(self, reference: str, items: list[dict[str, str]]) -> dict[str, str]:
        self.create_fulfillment_calls += 1
        self._created_fulfillment = (reference, list(items))
        return dict(self.create_fulfillment_result) if items else {}

    def fulfillment_status(self, reference: str) -> str:
        return self._fulfillment_status

    def fetch_order_line_items(self, reference: str) -> list[object]:
        return list(self.line_items.get(reference, []))

    def fetch_order_payment_details(self, order_id: str) -> dict[str, object]:
        return dict(self.payment_details.get(order_id, {}))


class _InventoryFulfillmentStub:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def record_wix_fulfillment_sale(self, **kwargs: object) -> None:
        self.calls.append(kwargs)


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


class _DraftServiceStub:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def repair_draft_product_mapping(
        self,
        invoice_id: str,
        wix_order_number: str,
        *,
        create_missing_products: bool = False,
    ) -> bool:
        self.calls.append((invoice_id, wix_order_number))
        return True


def test_sensitive_country_override_from_settings() -> None:
    rows = [
        InvoiceSummary(
            id="1",
            invoice_number="R-1",
            address_country_code="AT",
            delivery_country_code="KP",
            is_sensitive_country=False,
        )
    ]
    repo = _RepoStub({"rechnungen.sensitive_country_codes": json.dumps(["AT"])})
    svc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(rows), repo)  # type: ignore[arg-type]

    result = svc.load_invoice_summaries()

    assert len(result) == 1
    assert result[0].is_sensitive_country is True


def test_sensitive_country_falls_back_to_default_list() -> None:
    rows = [
        InvoiceSummary(
            id="2",
            invoice_number="R-2",
            address_country_code="RU",
            is_sensitive_country=False,
        )
    ]
    svc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(rows), None)  # type: ignore[arg-type]

    result = svc.load_invoice_summaries()

    assert result[0].is_sensitive_country is True


def test_unreleased_sku_flags_from_settings() -> None:
    rows = [
        InvoiceSummary(
            id="3",
            invoice_number="R-3",
            order_reference="WIX XW-6-003",
            has_unreleased_sku=False,
        )
    ]
    repo = _RepoStub(
        {
            "rechnungen.sku_flags": json.dumps(
                {
                    "exact": ["XW-123"],
                    "prefixes": ["XW-6"],
                }
            )
        }
    )
    svc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(rows), repo)  # type: ignore[arg-type]

    result = svc.load_invoice_summaries()

    assert len(result) == 1
    assert result[0].has_unreleased_sku is True


def test_is_flagged_sku_uses_same_settings_as_hint_logic() -> None:
    repo = _RepoStub(
        {
            "rechnungen.sku_flags": json.dumps(
                {
                    "exact": ["XW-123"],
                    "prefixes": ["XW-6"],
                }
            )
        }
    )
    svc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), repo)  # type: ignore[arg-type]

    assert svc.is_flagged_sku("XW-6213") is True
    assert svc.is_flagged_sku("XW-123") is True
    assert svc.is_flagged_sku("XW-561.14-P") is True
    assert svc.is_flagged_sku("XW-9999") is False


def test_sku_flags_fall_back_when_settings_database_is_unavailable() -> None:
    repo = _UnavailableRepoStub({})
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([]),
        repo,
    )  # type: ignore[arg-type]

    assert svc.is_flagged_sku("XW-010") is True
    assert svc.is_flagged_sku("XW-010") is True
    assert repo.calls == 1


def test_sku_flags_support_custom_suffixes_for_hints_and_orders() -> None:
    rows = [
        InvoiceSummary(
            id="3p",
            invoice_number="R-3P",
            order_reference="WIX XW-561.14-P",
            has_unreleased_sku=False,
        )
    ]
    repo = _RepoStub(
        {
            "rechnungen.sku_flags": json.dumps(
                {
                    "exact": [],
                    "prefixes": [],
                    "suffixes": ["-P"],
                }
            )
        }
    )
    svc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(rows), repo)  # type: ignore[arg-type]

    result = svc.load_invoice_summaries()

    assert result[0].has_unreleased_sku is True
    assert svc.is_flagged_sku("XW-561.14-P") is True
    assert svc._order_has_flagged_sku(  # noqa: SLF001
        {"lineItems": [{"physicalProperties": {"sku": "XW-561.14-P"}}]}
    ) is True
    assert svc.is_flagged_sku("XW-561.14") is False


def test_unreleased_sku_flags_fall_back_to_defaults() -> None:
    rows = [
        InvoiceSummary(
            id="4",
            invoice_number="R-4",
            order_reference="XW-010",
            has_unreleased_sku=False,
        )
    ]
    svc = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(rows), None)  # type: ignore[arg-type]

    result = svc.load_invoice_summaries()

    assert result[0].has_unreleased_sku is True


def test_shipping_lines_prefer_wix_when_available() -> None:
    summary = InvoiceSummary(id="5", invoiceNumber="R-5", order_reference="12345")
    wix = _WixOrdersStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
    )

    lines = svc._shipping_lines_from_invoice({}, summary)  # noqa: SLF001

    assert lines == ["Wix Name", "Wix Strasse 1", "1010 Wien", "AT"]
    assert wix.calls == 1


def test_shipping_lines_prefer_invoice_panel_address_over_wix_when_complete() -> None:
    summary = InvoiceSummary(id="5a", invoiceNumber="R-5A", order_reference="12345")
    wix = _WixOrdersStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
    )

    lines = svc._shipping_lines_from_invoice(  # noqa: SLF001
        {
            "deliveryName": "Anja Gundermann",
            "deliveryStreet": "Storchenblick 30",
            "deliveryZip": "21243",
            "deliveryCity": "Winsen",
            "deliveryAddressCountry": "Germany",
        },
        summary,
    )

    assert lines == ["Anja Gundermann", "Storchenblick 30", "21243 Winsen", "GERMANY"]
    assert wix.calls == 1


def test_shipping_lines_use_wix_cache_for_same_reference() -> None:
    summary = InvoiceSummary(id="6", invoiceNumber="R-6", order_reference="12345")
    wix = _WixOrdersStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
    )

    first = svc._shipping_lines_from_invoice({}, summary)  # noqa: SLF001
    second = svc._shipping_lines_from_invoice({}, summary)  # noqa: SLF001

    assert first == second
    assert wix.calls == 1


def test_invoice_detail_context_uses_sevdesk_shipping_for_older_invoices() -> None:
    summary = InvoiceSummary(id="6a", invoiceNumber="RE-ALT-1", contact_name="Alt Kunde")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["6a"] = {
        "id": "6a",
        "invoiceNumber": "RE-ALT-1",
        "deliveryName": "Alt Kunde",
        "deliveryStreet": "Hauptstrasse 7",
        "deliveryZip": "8010",
        "deliveryCity": "Graz",
        "deliveryAddressCountry": "Austria",
        "contact": {"emails": [{"value": "alt@example.test"}]},
    }
    svc = InvoiceProcessingService(AppConfig(), client, None)  # type: ignore[arg-type]

    context = svc.get_invoice_detail_context(summary)

    assert context["customer_email"] == "alt@example.test"
    assert context["shipping_lines"] == ["Alt Kunde", "Hauptstrasse 7", "8010 Graz", "AUSTRIA"]


def test_mail_step_uses_saved_template_when_available() -> None:
    summary = InvoiceSummary(id="7", invoiceNumber="RE-TEST-1", contact_name="Max Mustermann")
    client = _InvoiceClientStub([summary])
    mailer = _MailServiceStub()
    repo = _RepoStub(
        {
            "rechnungen.fulfillment_mail_subject": "Rechnung {{invoice_number}}",
            "rechnungen.fulfillment_mail_template_html": "Hallo {{customer_name}},\n\nRE={{invoice_number}}",
        }
    )
    svc = InvoiceProcessingService(AppConfig(), client, repo, None, mailer)  # type: ignore[arg-type]

    flags = svc._run_mail_step(summary, svc.read_fulfillment_flags("7"))  # noqa: SLF001

    assert flags.mail_sent is True
    assert client.mail_calls == []
    assert mailer.calls[0]["to_email"] == "max@example.test"
    assert mailer.calls[0]["subject"] == "Rechnung RE-TEST-1"
    assert "Hallo Max Mustermann" in str(mailer.calls[0]["text_body"])
    assert mailer.calls[0]["shared_sender_mailbox"] == "shop@xeisworks.at"
    assert str(mailer.calls[0]["html_body"]).startswith("<html><body")
    assert "<html>" not in str(mailer.calls[0]["text_body"])
    assert len(mailer.calls[0]["attachments"]) == 1
    assert client.render_calls == ["7"]


def test_graph_mail_renders_paragraphs_and_single_signature() -> None:
    summary = InvoiceSummary(id="7-html", invoiceNumber="RE-HTML-1", contact_name="Max Mustermann")
    client = _InvoiceClientStub([summary])
    repo = _RepoStub(
        {
            "rechnungen.fulfillment_mail_subject": "Ihre Rechnung {{invoice_number}}",
            "rechnungen.fulfillment_mail_template_html": (
                "Guten Tag,\n\nIhre Bestellung wurde versendet.\n\n"
                "Mit freundlichen Grüßen\nXeisWorks\nMag. Bernhard Holl"
            ),
        }
    )
    mailer = _MailServiceStub()
    svc = InvoiceProcessingService(AppConfig(), client, repo, None, mailer)  # type: ignore[arg-type]

    svc.send_invoice_mail_for_invoice(summary)

    rendered = str(mailer.calls[0]["html_body"])
    assert "<p style=" in rendered
    assert "Ihre Bestellung wurde versendet." in rendered
    assert "Ihr XeisWorks-Team" in rendered
    assert "color:#808080" in rendered
    assert "font-size:12px" in rendered
    assert rendered.count("Musikverlag Mag. Bernhard Holl") == 1
    assert client.mail_calls == []


def test_finalize_refreshes_invoice_number_before_mail_subject() -> None:
    summary = InvoiceSummary(id="7-number", invoiceNumber="", contact_name="Max Mustermann")
    client = _InvoiceClientStub([summary])
    repo = _RepoStub(
        {
            "rechnungen.fulfillment_mail_subject": "Ihre Rechnung {{invoice_number}}",
            "rechnungen.fulfillment_mail_template_html": "Guten Tag",
        }
    )
    mailer = _MailServiceStub()
    svc = InvoiceProcessingService(AppConfig(), client, repo, None, mailer)  # type: ignore[arg-type]
    svc._put_invoice_detail_cache(  # noqa: SLF001
        summary.id,
        {
            "id": summary.id,
            "header": "Rechnung",
            "contact": {"emails": [{"value": "max@example.test"}]},
        },
    )

    svc._run_finalize_step(  # noqa: SLF001
        summary,
        svc.read_fulfillment_flags(summary.id),
        printed_copy=True,
    )
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": "RE-262060",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    svc.send_invoice_mail_for_invoice(summary)

    assert mailer.calls[0]["subject"] == "Ihre Rechnung RE-262060"


def test_invoice_header_is_not_used_as_invoice_number() -> None:
    summary = InvoiceSummary(id="fallback-id", invoiceNumber="")

    assert InvoiceProcessingService._invoice_number(summary, {"header": "Rechnung"}) == "fallback-id"  # noqa: SLF001


def test_mail_step_honors_recipient_override() -> None:
    summary = InvoiceSummary(id="8", invoiceNumber="RE-TEST-2", contact_name="Max Mustermann")
    client = _InvoiceClientStub([summary])
    mailer = _MailServiceStub()
    svc = InvoiceProcessingService(AppConfig(), client, _RepoStub({}), None, mailer)  # type: ignore[arg-type]

    flags = svc._run_mail_step(  # noqa: SLF001
        summary,
        svc.read_fulfillment_flags("8"),
        recipient_override="bernhard.holl@gmx.at",
    )

    assert flags.mail_sent is True
    assert client.mail_calls == []
    assert mailer.calls[0]["to_email"] == "bernhard.holl@gmx.at"


def test_manual_send_invoice_mail_uses_same_graph_template_path() -> None:
    summary = InvoiceSummary(id="8a", invoiceNumber="RE-TEST-8A", contact_name="Max Mustermann")
    client = _InvoiceClientStub([summary])
    mailer = _MailServiceStub()
    repo = _RepoStub(
        {
            "rechnungen.fulfillment_mail_subject": "Rechnung {{invoice_number}}",
            "rechnungen.fulfillment_mail_template_html": "Hallo {{customer_name}},\n\nAnbei {{invoice_number}}",
        }
    )
    svc = InvoiceProcessingService(AppConfig(), client, repo, None, mailer)  # type: ignore[arg-type]

    flags, recipient, subject = svc.send_invoice_mail_for_invoice(summary)

    assert flags.mail_sent is True
    assert recipient == "max@example.test"
    assert subject == "Rechnung RE-TEST-8A"
    assert client.mail_calls == []
    assert mailer.calls[0]["to_email"] == "max@example.test"
    assert "Hallo Max Mustermann" in str(mailer.calls[0]["text_body"])


def test_product_step_marks_digital_fulfilled_without_warning() -> None:
    summary = InvoiceSummary(id="9", invoiceNumber="RE-TEST-9", order_reference="12345")
    wix = _WixOrdersStub()
    wix._digital_only = True
    wix._fulfillment_status = "FULFILLED"
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
    )

    flags = svc._run_product_step(summary, svc.read_fulfillment_flags("9"))  # noqa: SLF001

    assert flags.product_ready is True
    assert flags.wix_fulfilled is True
    assert flags.last_warning == ""


def test_product_step_returns_warning_for_unconfirmed_physical_fulfillment() -> None:
    summary = InvoiceSummary(id="10", invoiceNumber="RE-TEST-10", order_reference="54321")
    wix = _WixOrdersStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
    )

    flags = svc._run_product_step(summary, svc.read_fulfillment_flags("10"))  # noqa: SLF001

    assert flags.product_ready is True
    assert flags.wix_fulfilled is False
    assert "Wix-Fulfillment nicht bestaetigt" in flags.last_warning


def test_product_step_falls_back_to_physical_order_line_items() -> None:
    summary = InvoiceSummary(id="10b", invoiceNumber="RE-TEST-10B", order_reference="54321")
    wix = _WixOrdersStub()
    wix.orders["54321"] = {
        "lineItems": [
            {"id": "physical-1", "quantity": 2, "itemType": {"preset": "PHYSICAL"}},
        ]
    }
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
    )

    flags = svc._run_product_step(summary, svc.read_fulfillment_flags("10b"))  # noqa: SLF001

    assert flags.product_ready is True
    assert flags.wix_fulfilled is True
    assert wix._created_fulfillment == ("54321", [{"id": "physical-1", "quantity": 2}])


def test_direct_wix_fulfillment_mirrors_only_completed_physical_skus() -> None:
    summary = InvoiceSummary(id="10c", invoiceNumber="RE-TEST-10C", order_reference="54322")
    wix = _WixOrdersStub()
    wix._fulfillable_items = [
        {"id": "physical-1", "quantity": 2},
        {"id": "digital-1", "quantity": 1},
    ]
    wix.line_items["54322"] = [
        SimpleNamespace(line_item_id="physical-1", sku="XW-7001", is_digital=False),
        SimpleNamespace(line_item_id="digital-1", sku="XW-DIGITAL", is_digital=True),
    ]
    inventory = _InventoryFulfillmentStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
        inventory_service=inventory,  # type: ignore[arg-type]
    )

    flags = svc._run_product_step(summary, svc.read_fulfillment_flags("10c"))  # noqa: SLF001

    assert flags.wix_fulfilled is True
    assert inventory.calls == [{
        "sku": "XW-7001",
        "quantity": 2,
        "invoice_id": "10c",
        "order_reference": "54322",
        "fulfillment_id": "fulfillment-1",
    }]

    # START consumes these lines through execute_start_workflow; never book twice.
    svc._run_product_step(  # noqa: SLF001
        summary, svc.read_fulfillment_flags("10c"), inventory_already_accounted=True
    )
    assert len(inventory.calls) == 1


def test_uncertain_wix_fulfillment_blocks_automatic_retry() -> None:
    summary = InvoiceSummary(id="10d", invoiceNumber="RE-TEST-10D", order_reference="54323")
    wix = _WixOrdersStub()
    wix._fulfillable_items = [{"id": "physical-1", "quantity": 1}]
    wix.create_fulfillment_result = {}
    service = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([summary]),  # type: ignore[arg-type]
        None,
        wix,  # type: ignore[arg-type]
    )

    first = service._run_product_step(summary, FulfillmentFlags())  # noqa: SLF001
    second = service._run_product_step(summary, FulfillmentFlags())  # noqa: SLF001

    assert first.wix_fulfilled is False
    assert "Retry gesperrt" in first.last_warning
    assert second.wix_fulfilled is False
    assert "Claim-Status unknown" in second.last_warning
    assert wix.create_fulfillment_calls == 1


def test_invoice_list_hints_follow_legacy_alarm_rules() -> None:
    wix = _WixOrdersStub()
    wix.orders["20519"] = {
        "buyerNote": "Bitte rasch liefern",
        "shipping_lines": ["Max Muster", "Via Roma 1", "00100 Rom", "Italy"],
        "billing_lines": ["Max Muster", "Hauptplatz 1", "8010 Graz", "Austria"],
        "lineItems": [
            {"physicalProperties": {"sku": "XW-700.1"}},
            {"physicalProperties": {"sku": "XW-100"}},
        ],
    }
    repo = _RepoStub(
        {
            "rechnungen.allowed_country_codes": json.dumps(["Austria", "Germany"]),
            "rechnungen.sku_flags": json.dumps({"exact": ["XW-010"], "prefixes": ["XW-7"]}),
        }
    )
    svc = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([]),  # type: ignore[arg-type]
        repo,
        wix,  # type: ignore[arg-type]
    )

    hints = svc.resolve_invoice_list_hints("20519")

    assert hints.buyer_note == "Bitte rasch liefern"
    assert hints.address_mismatch is True
    assert hints.unreleased_sku is True
    assert hints.country_invalid is True
    assert hints.icon_keys() == ["print", "note", "alternateshippingaddress", "country"]
    assert "Lieferland außerhalb Freigabe" in hints.tooltip()


def test_invoice_list_hints_retry_after_transient_wix_failure() -> None:
    class _FlakyWixOrdersStub(_WixOrdersStub):
        def __init__(self) -> None:
            super().__init__()
            self.resolve_calls = 0
            self.orders["20519"] = {"buyerNote": "Bitte rasch liefern", "lineItems": []}

        def resolve_order(self, reference: str) -> dict[str, object]:
            self.resolve_calls += 1
            if self.resolve_calls == 1:
                raise TimeoutError("temporary Wix timeout")
            return super().resolve_order(reference)

    wix = _FlakyWixOrdersStub()
    service = InvoiceProcessingService(
        AppConfig(),
        _InvoiceClientStub([]),  # type: ignore[arg-type]
        _RepoStub({}),
        wix,  # type: ignore[arg-type]
    )

    first = service.resolve_invoice_list_hints("20519")
    second = service.resolve_invoice_list_hints("20519")

    assert first.buyer_note == ""
    assert second.buyer_note == "Bitte rasch liefern"
    assert wix.resolve_calls == 2


def test_start_fullflow_repairs_draft_products_before_finalize() -> None:
    summary = InvoiceSummary(id="11", invoiceNumber="RE-TEST-11", order_reference="20519")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": summary.invoice_number,
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    mailer = _MailServiceStub()
    drafts = _DraftServiceStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        wix,  # type: ignore[arg-type]
        mailer,  # type: ignore[arg-type]
        drafts,  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False)

    assert result["successful"] == 1
    assert drafts.calls == [("11", "20519")]
    assert client.last_send_document == {
        "invoice_id": "11",
        "send_type": "VPDF",
        "send_draft": False,
    }
    assert client.mail_calls == []
    assert mailer.calls[0]["shared_sender_mailbox"] == "shop@xeisworks.at"
    assert mailer.calls[0]["subject"] == "Rechnung zu Bestellung 20519 (RE-TEST-11)"
    assert "versendet wurde" not in str(mailer.calls[0]["text_body"])


def test_start_fullflow_processes_only_requested_invoice_ids() -> None:
    rows = [
        InvoiceSummary(id="11", invoiceNumber="RE-TEST-11"),
        InvoiceSummary(id="12", invoiceNumber="RE-TEST-12"),
    ]
    client = _InvoiceClientStub(rows)
    client.invoice_payloads["12"] = {
        "id": "12",
        "invoiceNumber": "RE-TEST-12",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    mailer = _MailServiceStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        mailer,  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False, invoice_ids=["12"])

    assert result["processed"] == 1
    assert result["successful"] == 1
    assert [row.id for row in result["run_summaries"]] == ["12"]
    assert client.last_send_document == {
        "invoice_id": "12",
        "send_type": "VPDF",
        "send_draft": False,
    }
    assert client.mail_calls == []
    assert mailer.calls[0]["subject"] == "Ihre Rechnung RE-TEST-12"


def test_start_fullflow_recovers_invoice_by_wix_reference_after_product_creation() -> None:
    stale = InvoiceSummary(id="old-11", invoiceNumber="RE-OLD", order_reference="20519")
    current = InvoiceSummary(id="new-11", invoiceNumber="RE-NEW", order_reference="20519")

    class RecoveringClient(_InvoiceClientStub):
        def __init__(self) -> None:
            super().__init__([stale])
            self.list_calls = 0

        def list_invoice_summaries(self, *, limit: int = 50, offset: int = 0, status: int | None = None):
            if offset > 0:
                return []
            self.list_calls += 1
            return [stale] if self.list_calls == 1 else [current]

        def fetch_invoice_by_id(self, invoice_id: str) -> dict[str, object]:
            if invoice_id == "old-11":
                return {}
            return {
                "id": invoice_id,
                "invoiceNumber": "RE-NEW",
                "customerInternalNote": "20519",
                "name": "Max Mustermann",
                "contact": {"emails": [{"value": "max@example.test"}]},
            }

    client = RecoveringClient()
    mailer = _MailServiceStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        mailer,  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False)

    assert result["processed"] == 1
    assert result["successful"] == 1
    assert client.mail_calls == []
    assert mailer.calls[0]["subject"] == "Rechnung zu Bestellung 20519 (RE-NEW)"


def test_load_all_open_invoice_summaries_pages_until_exhausted() -> None:
    rows = [
        InvoiceSummary(id="open-1", invoiceNumber="RE-1", status_code=100),
        InvoiceSummary(id="open-2", invoiceNumber="RE-2", status_code=100),
        InvoiceSummary(id="open-3", invoiceNumber="RE-3", status_code=100),
    ]

    class PagingClient(_InvoiceClientStub):
        def list_invoice_summaries(
            self, *, limit: int = 50, offset: int = 0, status: int | None = None
        ) -> list[InvoiceSummary]:
            return list(self._rows[offset : offset + limit])

    client = PagingClient(rows)
    service = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    loaded = service.load_all_open_invoice_summaries(limit_per_page=2, max_pages=5)

    assert [summary.id for summary in loaded] == ["open-1", "open-2", "open-3"]

    # Cancellation between pages must not publish a partial invoice scope.
    from concurrent.futures import CancelledError

    checks = 0

    def check_cancelled() -> None:
        nonlocal checks
        checks += 1
        if checks == 2:
            raise CancelledError

    with pytest.raises(CancelledError):
        service.load_all_open_invoice_summaries(
            limit_per_page=2, max_pages=5, check_cancelled=check_cancelled,
        )
    assert checks == 2


def test_start_fullflow_auto_books_paid_wix_payment() -> None:
    summary = InvoiceSummary(id="21", invoiceNumber="RE-TEST-21", order_reference="20519", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["21"] = {
        "id": "21",
        "invoiceNumber": "RE-TEST-21",
        "sumGross": "29.90",
        "customerInternalNote": "20519",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    wix.orders["20519"] = {
        "id": "wix-order-21",
        "buyerInfo": {"firstName": "Max", "lastName": "Mustermann", "email": "max@example.test"},
    }
    wix.payment_details["wix-order-21"] = {
        "paymentStatus": "PAID",
        "provider": "mollie",
        "providerTransactionId": "tr_123",
        "paymentCreatedDate": "2026-06-01T10:00:00Z",
        "amount": "29.90",
    }
    repo = _RepoStub({})
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        repo,
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False)

    assert result["successful"] == 1
    assert len(client.created_transactions) == 1
    assert len(client.booked_transactions) == 1
    assert client.created_transactions[0]["payee"] == "Max Mustermann [RE-TEST-21]"
    flags = svc.read_fulfillment_flags("21")
    assert flags.payment_applicable is True
    assert flags.payment_booked is True


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("failed_step", ["invoice", "label"])
@pytest.mark.parametrize("payment_status", ["PAID", "NOT_PAID"])
def test_start_books_confirmed_payment_even_when_printing_fails(
    monkeypatch: pytest.MonkeyPatch, resume: bool, failed_step: str, payment_status: str,
) -> None:
    summary = InvoiceSummary(
        id="210", invoiceNumber="RE-TEST-210", order_reference="20519",
        status=200 if resume else 100, sum_gross="29.90",
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id, "invoiceNumber": summary.invoice_number,
        "status": summary.status_code, "sumGross": "29.90",
        "customerInternalNote": summary.order_reference,
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    wix.orders[summary.order_reference] = {
        "id": "wix-order-210",
        "buyerInfo": {"firstName": "Max", "lastName": "Mustermann"},
    }
    wix.payment_details["wix-order-210"] = {
        "paymentStatus": payment_status, "provider": "stripe",
        "providerTransactionId": "pi_test210", "amount": "29.90",
        "paymentCreatedDate": "2026-12-08T08:00:00Z",
    }
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(
        AppConfig(), client, _RepoStub({}), wix, mailer,  # type: ignore[arg-type]
    )

    def finalize(invoice_id: str, **_kwargs: object) -> None:
        client.invoice_payloads[invoice_id]["status"] = 200

    def print_invoice(_summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
        if failed_step == "invoice":
            raise RuntimeError("printer offline")
        return service._next_flags(flags, invoice_printed=True)

    def print_label(_summary: InvoiceSummary, _flags: FulfillmentFlags, **_kwargs: object) -> FulfillmentFlags:
        raise RuntimeError("printer offline")

    book_transaction = client.book_invoice_with_transaction

    def book(invoice_id: int, amount: float, **kwargs: object) -> dict[str, object]:
        result = book_transaction(invoice_id, amount, **kwargs)  # type: ignore[arg-type]
        client.invoice_payloads[str(invoice_id)]["status"] = int(str(result["invoice_status"]))
        return result

    monkeypatch.setattr(client, "send_invoice_document", finalize)
    monkeypatch.setattr(client, "book_invoice_with_transaction", book)
    monkeypatch.setattr(service, "_run_invoice_print_step", print_invoice)
    monkeypatch.setattr(service, "_run_label_print_step", print_label)
    if resume:
        # Simulate the journal left behind by an older START with a failed printer.
        service.write_fulfillment_flags(summary.id, FulfillmentFlags(
            last_run_iso=datetime.now(timezone.utc).isoformat(),
            last_error="printer offline", payment_applicable=True,
            invoice_printed=failed_step == "label",
        ))
        first = service._resume_incomplete_fulfillment(
            should_abort=None, progress_callback=None, mail_recipient_override=None,
        )
    else:
        first = service.run_start_fullflow(full_mode=True, invoice_ids=[summary.id])

    paid = payment_status == "PAID"
    assert first["processed"] == first["failures"] == 1
    assert first["successful"] == 0
    flags = service.read_fulfillment_flags(summary.id)
    assert flags.last_error == "printer offline"
    assert flags.invoice_printed == (failed_step == "label")
    assert not flags.label_printed and not flags.mail_sent and not flags.wix_fulfilled
    assert flags.payment_applicable and flags.payment_booked == paid
    assert len(client.created_transactions) == len(client.booked_transactions) == int(paid)
    assert wix.create_fulfillment_calls == 0 and not mailer.calls
    assert service.load_invoice_summary_by_id(summary.id).status_color() == (
        "#22c55e" if paid else "#facc15"
    )
    if not paid:
        assert "NOT_PAID" in flags.payment_warning

    # A further retry while the printer is still offline must not book twice.
    second = service._resume_incomplete_fulfillment(
        should_abort=None, progress_callback=None, mail_recipient_override=None,
    )
    assert second["failures"] == 1
    assert len(client.created_transactions) == len(client.booked_transactions) == int(paid)
    assert service.read_fulfillment_flags(summary.id).last_error == "printer offline"


@pytest.mark.parametrize("failure", ["finalize", "cancelled"])
def test_start_never_books_unconfirmed_or_cancelled_invoice_after_failure(
    monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    summary = InvoiceSummary(id="211", invoiceNumber="RE-TEST-211", order_reference="20520", status=100)
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id, "invoiceNumber": summary.invoice_number,
        "status": 100, "customerInternalNote": summary.order_reference,
    }
    service = InvoiceProcessingService(
        AppConfig(), client, _RepoStub({}), _WixOrdersStub(), _MailServiceStub(),  # type: ignore[arg-type]
    )

    def finalize(invoice_id: str, **_kwargs: object) -> None:
        if failure == "finalize":
            raise RuntimeError("finalization failed")
        client.invoice_payloads[invoice_id]["status"] = 200

    def print_invoice(_summary: InvoiceSummary, _flags: FulfillmentFlags) -> FulfillmentFlags:
        client.invoice_payloads[summary.id]["status"] = 1001
        raise RuntimeError("printer offline")

    def book(*_args: object) -> FulfillmentFlags:
        pytest.fail("Payment booking must not run for a draft or cancelled invoice")

    monkeypatch.setattr(client, "send_invoice_document", finalize)
    monkeypatch.setattr(service, "_run_invoice_print_step", print_invoice)
    monkeypatch.setattr(service, "_run_payment_step", book)
    result = service.run_start_fullflow(full_mode=True, invoice_ids=[summary.id])
    assert result["failures"] == 1
    assert not service.read_fulfillment_flags(summary.id).payment_booked


@pytest.mark.parametrize("offline", [frozenset({"invoice"}), frozenset({"label"}), frozenset({"invoice", "label"})])
def test_start_explicitly_skips_offline_printers_and_recovers_only_missing_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path, offline: frozenset[str],
) -> None:
    from xw_office.services.invoice_processing.buyer_notes import BuyerNoteCase, BuyerNoteReviewSelection

    summary = InvoiceSummary(id="212", invoiceNumber="RE-TEST-212", order_reference="20519", status=100, sumGross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id, "invoiceNumber": summary.invoice_number, "status": 100,
        "sumGross": "29.90", "customerInternalNote": summary.order_reference,
    }
    wix = _WixOrdersStub()
    wix.orders[summary.order_reference] = {"id": "wix-212", "buyerInfo": {"firstName": "Test", "lastName": "Kunde"}}
    wix.payment_details["wix-212"] = {"paymentStatus": "PAID", "provider": "stripe", "providerTransactionId": "pi_test212", "amount": "29.90"}
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}), wix, _MailServiceStub())  # type: ignore[arg-type]
    events: list[str] = []
    note_contexts: list[object] = []
    note_pdf = tmp_path / "delivery-note.pdf"
    note_pdf.write_bytes(b"%PDF-1.4 synthetic note")
    with_note = offline == {"invoice", "label"}
    actions = {summary.id: (BuyerNoteCase(
        invoice_id=summary.id, invoice_number=summary.invoice_number, order_reference=summary.order_reference,
        customer_name="Testkunde", address_lines=("Testkunde", "Teststraße 2", "1010 Wien"),
    ), BuyerNoteReviewSelection(action="delivery_note", manual_note="Testhinweis"))} if with_note else {}

    def finalize(invoice_id: str, **_kwargs: object) -> None:
        client.invoice_payloads[invoice_id]["status"] = 200
        events.append("finalize")

    def product(_summary: InvoiceSummary, flags: FulfillmentFlags, **_kwargs: object) -> FulfillmentFlags:
        events.append("wix")
        return service._next_flags(flags, wix_fulfilled=True)

    def mail(_summary: InvoiceSummary, flags: FulfillmentFlags, **_kwargs: object) -> FulfillmentFlags:
        events.append("mail")
        return service._next_flags(flags, mail_sent=True)

    monkeypatch.setattr(client, "send_invoice_document", finalize)
    monkeypatch.setattr(service._invoice_printer, "print_pdf_bytes", lambda pdf, **_kw: events.append("note" if pdf == note_pdf.read_bytes() else "invoice"))
    monkeypatch.setattr(service._delivery_notes, "generate_pdf", lambda context: note_contexts.append(context) or note_pdf)
    monkeypatch.setattr(service._label_printer, "print_address", lambda *_a, **_kw: events.append("label"))
    monkeypatch.setattr(service, "_shipping_lines_from_invoice", lambda *_a: ["Testkunde", "Teststraße 1", "1010 Wien"])
    monkeypatch.setattr(service, "_run_product_step", product)
    monkeypatch.setattr(service, "_run_mail_step", mail)
    result = service.run_start_fullflow(full_mode=True, invoice_ids=[summary.id], unavailable_print_roles=offline, buyer_note_actions=actions)
    assert result["successful"] == 1 and result["failures"] == 0
    assert result["deferred_output_ids"] == [summary.id]
    assert [row.id for row in result["finalized_run_summaries"]] == [summary.id]
    flags = service.read_fulfillment_flags(summary.id)
    assert flags.payment_booked and flags.wix_fulfilled and flags.mail_sent
    assert flags.invoice_printed == ("invoice" not in offline)
    assert flags.label_printed == ("label" not in offline)
    assert flags.last_error.startswith("Druck nachholen:")
    assert bool(flags.pending_delivery_note) == with_note
    assert len(client.booked_transactions) == 1
    assert events == ["finalize", *[role for role in ("invoice", "label") if role not in offline], "wix", "mail"]

    # Retry with the same unavailable queues, then reconnect them. No repeated
    # payment, stock/finalization, fulfillment, or mail operations.
    second = service._resume_incomplete_fulfillment(
        should_abort=None, progress_callback=None, mail_recipient_override=None, unavailable_print_roles=offline,
    )
    assert second["deferred_output_ids"] == [summary.id]
    third = service._resume_incomplete_fulfillment(should_abort=None, progress_callback=None, mail_recipient_override=None)
    assert third["successful"] == 1
    flags = service.read_fulfillment_flags(summary.id)
    assert flags.invoice_printed and flags.label_printed and not flags.last_error
    assert flags.pending_delivery_note is None
    assert len(note_contexts) == events.count("note") == int(with_note)
    assert len(client.booked_transactions) == 1
    assert events.count("invoice") == events.count("label") == events.count("wix") == events.count("mail") == events.count("finalize") == 1


def test_start_fullflow_uses_same_payee_format_for_stripe() -> None:
    summary = InvoiceSummary(id="25", invoiceNumber="RE-TEST-25", order_reference="20519", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["25"] = {
        "id": "25",
        "invoiceNumber": "RE-TEST-25",
        "sumGross": "29.90",
        "customerInternalNote": "20519",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    wix.orders["20519"] = {
        "id": "wix-order-21s",
        "buyerInfo": {"firstName": "Max", "lastName": "Mustermann", "email": "max@example.test"},
    }
    wix.payment_details["wix-order-21s"] = {
        "paymentStatus": "PAID",
        "provider": "stripe",
        "providerTransactionId": "pi_123",
        "paymentCreatedDate": "2026-06-01T10:00:00Z",
        "amount": "29.90",
    }
    repo = _RepoStub({})
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        repo,
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False)

    assert result["successful"] == 1
    assert len(client.created_transactions) == 1
    assert client.created_transactions[0]["payee"] == "Max Mustermann [RE-TEST-25]"
    assert len(client.booked_transactions) == 1


def test_start_fullflow_uses_billing_contact_name_for_payment_payee() -> None:
    summary = InvoiceSummary(id="26", invoiceNumber="RE-TEST-26", order_reference="20812", sum_gross="30.80")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["26"] = {
        "id": "26",
        "invoiceNumber": "RE-TEST-26",
        "sumGross": "30.80",
        "customerInternalNote": "20812",
        "contact": {"emails": [{"value": "nina@example.test"}]},
    }
    wix = _WixOrdersStub()
    wix.orders["20812"] = {
        "id": "wix-order-26",
        "buyerInfo": {"email": "nina@example.test"},
        "billingInfo": {
            "contactDetails": {"firstName": "Nina", "lastName": "Buehler"},
        },
    }
    wix.payment_details["wix-order-26"] = {
        "paymentStatus": "APPROVED",
        "provider": "mollie",
        "providerTransactionId": "ord_example_token",
        "paymentCreatedDate": "2026-06-12T19:11:19Z",
        "amount": "30.80",
    }
    repo = _RepoStub({})
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        repo,
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False)

    assert result["successful"] == 1
    assert len(client.created_transactions) == 1
    assert client.created_transactions[0]["payee"] == "Nina Buehler [RE-TEST-26]"
    assert len(client.booked_transactions) == 1


def test_start_fullflow_auto_books_approved_wix_payment() -> None:
    summary = InvoiceSummary(id="221", invoiceNumber="RE-TEST-21A", order_reference="20525", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["221"] = {
        "id": "221",
        "invoiceNumber": "RE-TEST-21A",
        "sumGross": "29.90",
        "customerInternalNote": "20525",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    wix.orders["20525"] = {
        "id": "wix-order-21a",
        "buyerInfo": {"firstName": "Max", "lastName": "Mustermann", "email": "max@example.test"},
    }
    wix.payment_details["wix-order-21a"] = {
        "paymentStatus": "APPROVED",
        "provider": "mollie",
        "providerTransactionId": "tr_approved",
        "paymentCreatedDate": "2026-06-01T10:00:00Z",
        "amount": "29.90",
    }
    repo = _RepoStub({})
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        repo,
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    flags = svc.retry_fulfillment_step("221", "payment_booked")

    assert flags.payment_applicable is True
    assert flags.payment_booked is True
    assert len(client.created_transactions) == 1
    assert len(client.booked_transactions) == 1


def test_retry_fulfillment_step_books_existing_assigned_payment() -> None:
    summary = InvoiceSummary(id="22", invoiceNumber="RE-TEST-22", order_reference="20520", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["22"] = {
        "id": "22",
        "invoiceNumber": "RE-TEST-22",
        "sumGross": "29.90",
        "customerInternalNote": "20520",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    client.existing_transactions[12] = [
        {"id": 77, "paymtPurpose": "order:20520 | mollie:tr_retry | PAYMENT"}
    ]
    wix = _WixOrdersStub()
    wix.orders["20520"] = {
        "id": "wix-order-22",
        "buyerInfo": {"firstName": "Birgit", "lastName": "Mayr", "email": "birgit@example.test"},
    }
    wix.payment_details["wix-order-22"] = {
        "paymentStatus": "PAID",
        "provider": "mollie",
        "providerTransactionId": "tr_retry",
        "paymentCreatedDate": "2026-06-01T09:00:00Z",
        "amount": "29.90",
    }
    repo = _RepoStub(
        {
            "rechnungen.fulfillment_status": json.dumps(
                {"22": {"payment_applicable": True, "payment_booked": False}}
            )
        }
    )
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        repo,
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    flags = svc.retry_fulfillment_step("22", "payment_booked")

    assert flags.payment_booked is True
    assert client.created_transactions == []
    assert len(client.booked_transactions) == 1
    assert client.booked_transactions[0]["transaction_id"] == 77


@pytest.mark.parametrize("cached", [False, True])
def test_payment_rejects_foreign_invoice_before_transaction_lookup(monkeypatch, cached) -> None:
    summary = InvoiceSummary(id="23", invoiceNumber="RE-23", order_reference="20523")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["23"] = {"id": "24", "status": 200, "sumGross": "29.90"}
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}), _WixOrdersStub())
    if cached:
        service._put_invoice_detail_cache("23", client.invoice_payloads["23"])
    lookups = []
    monkeypatch.setattr(client, "get_invoice_check_account_transactions", lambda key: lookups.append(key) or [])
    with pytest.raises(RuntimeError, match="Abweichende Rechnungs-ID"):
        service._run_payment_step(summary, FulfillmentFlags())
    assert not lookups and not client.created_transactions and not client.booked_transactions
    assert "23" not in service._invoice_detail_cache


@pytest.mark.parametrize("lookup", ["get_invoice_check_account_transactions", "find_check_account_transactions"])
def test_payment_does_not_write_when_transaction_lookup_fails(monkeypatch, lookup) -> None:
    summary = InvoiceSummary(id="23", invoiceNumber="RE-23", order_reference="20523")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["23"] = {"status": 200, "sumGross": "29.90"}
    wix = _WixOrdersStub()
    wix.orders["20523"] = {"id": "order", "buyerInfo": {"firstName": "Anna", "lastName": "Mair"}}
    wix.payment_details["order"] = {
        "paymentStatus": "PAID", "provider": "mollie", "providerTransactionId": "tr_23",
    }
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}), wix)

    def unavailable(*args, **kwargs):
        raise TimeoutError("lookup offline")

    monkeypatch.setattr(client, lookup, unavailable)
    flags = service._run_payment_step(summary, FulfillmentFlags())
    assert not flags.payment_booked and "lookup offline" in flags.last_warning
    assert not client.created_transactions and not client.booked_transactions


@pytest.mark.parametrize("status", ["PARTIALLY_PAID", "PAID"])
def test_payment_missing_detail_id_uses_requested_id_and_reuses_transaction(status) -> None:
    summary = InvoiceSummary(id="23", invoiceNumber="RE-23", order_reference="20523")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["23"] = {"status": 200, "sumGross": "29.90"}
    client.book_result_status = ""
    wix = _WixOrdersStub()
    wix.orders["20523"] = {"id": "order", "buyerInfo": {"firstName": "Anna", "lastName": "Mair"}}
    wix.payment_details["order"] = {
        "paymentStatus": status, "provider": "mollie", "providerTransactionId": "tr_23",
    }
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}), wix)
    flags = service._run_payment_step(summary, FulfillmentFlags())
    assert not flags.payment_booked
    if status == "PARTIALLY_PAID":
        assert not client.created_transactions and not client.booked_transactions
        return
    assert "kein Status" in flags.last_warning
    client.book_result_status = "booked"
    assert service._run_payment_step(summary, flags).payment_booked
    assert len(client.created_transactions) == 1
    assert [row["invoice_id"] for row in client.booked_transactions] == [23, 23]
    assert [row["transaction_id"] for row in client.booked_transactions] == [900, 900]


def test_payment_step_does_not_short_circuit_on_linked_but_unpaid_invoice() -> None:
    summary = InvoiceSummary(id="23", invoiceNumber="RE-TEST-23", order_reference="20523", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["23"] = {
        "id": "23",
        "invoiceNumber": "RE-TEST-23",
        "status": 200,
        "sumOutstanding": "29.90",
        "sumGross": "29.90",
        "customerInternalNote": "20523",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    client.linked_transactions[23] = [{"id": 701}]
    wix = _WixOrdersStub()
    wix.orders["20523"] = {
        "id": "wix-order-23",
        "buyerInfo": {"firstName": "Anna", "lastName": "Mair", "email": "anna@example.test"},
    }
    wix.payment_details["wix-order-23"] = {
        "paymentStatus": "PAID",
        "provider": "mollie",
        "providerTransactionId": "tr_linked_retry",
        "paymentCreatedDate": "2026-06-01T11:00:00Z",
        "amount": "29.90",
    }
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False)

    assert result["successful"] == 1
    assert len(client.created_transactions) == 0
    assert len(client.booked_transactions) == 1
    assert client.booked_transactions[0]["transaction_id"] == 701
    flags = svc.read_fulfillment_flags("23")
    assert flags.payment_booked is True


def test_payment_step_surfaces_not_booked_status_as_warning() -> None:
    summary = InvoiceSummary(id="24", invoiceNumber="RE-TEST-24", order_reference="20524", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.book_result_status = "not_booked"
    client.invoice_payloads["24"] = {
        "id": "24",
        "invoiceNumber": "RE-TEST-24",
        "status": 200,
        "sumOutstanding": "29.90",
        "sumGross": "29.90",
        "customerInternalNote": "20524",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    wix.orders["20524"] = {
        "id": "wix-order-24",
        "buyerInfo": {"firstName": "Paul", "lastName": "Leitner", "email": "paul@example.test"},
    }
    wix.payment_details["wix-order-24"] = {
        "paymentStatus": "PAID",
        "provider": "mollie",
        "providerTransactionId": "tr_notbooked",
        "paymentCreatedDate": "2026-06-01T11:30:00Z",
        "amount": "29.90",
    }
    repo = _RepoStub(
        {
            "rechnungen.fulfillment_status": json.dumps(
                {"24": {"payment_applicable": True, "payment_booked": False}}
            )
        }
    )
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        repo,
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    flags = svc.retry_fulfillment_step("24", "payment_booked")

    assert len(client.booked_transactions) == 1
    assert flags.payment_booked is False
    assert "status=not_booked" in flags.last_warning


def test_payment_step_uses_order_status_when_transaction_list_is_empty() -> None:
    summary = InvoiceSummary(id="27", invoiceNumber="RE-TEST-27", order_reference="20527", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["27"] = {
        "id": "27",
        "invoiceNumber": "RE-TEST-27",
        "status": 200,
        "sumOutstanding": "29.90",
        "sumGross": "29.90",
        "customerInternalNote": "20527",
    }
    wix = _WixOrdersStub()
    wix.orders["20527"] = {
        "id": "wix-order-27",
        "paymentStatus": "NOT_PAID",
        "buyerInfo": {"firstName": "Max", "lastName": "Mustermann"},
    }
    wix.payment_details["wix-order-27"] = {
        "paymentStatus": "",
        "providerTransactionId": "",
    }
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    flags = svc.retry_fulfillment_step("27", "payment_booked")

    assert flags.payment_booked is False
    assert "Payment-Status nicht buchbar (NOT_PAID)" in flags.last_warning
    assert client.created_transactions == []


def test_start_preserves_payment_warning_after_later_successful_steps() -> None:
    summary = InvoiceSummary(id="28", invoiceNumber="RE-TEST-28", order_reference="20528", sum_gross="29.90")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["28"] = {
        "id": "28",
        "invoiceNumber": "RE-TEST-28",
        "status": 200,
        "sumOutstanding": "29.90",
        "sumGross": "29.90",
        "customerInternalNote": "20528",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    wix.orders["20528"] = {
        "id": "wix-order-28",
        "paymentStatus": "NOT_PAID",
        "buyerInfo": {"firstName": "Max", "lastName": "Mustermann"},
    }
    wix.payment_details["wix-order-28"] = {"paymentStatus": "", "providerTransactionId": ""}
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    result = svc.run_start_fullflow(full_mode=False)
    flags = svc.read_fulfillment_flags("28")

    assert result["successful"] == 1
    assert flags.mail_sent is True
    assert flags.payment_booked is False
    assert "Payment-Status nicht buchbar (NOT_PAID)" in flags.payment_warning


@pytest.mark.parametrize("failed_role", ["invoice", "label"])
def test_resume_keeps_printed_note_and_address_after_partial_output(
    monkeypatch: pytest.MonkeyPatch, failed_role: str,
) -> None:
    summary = InvoiceSummary(id="42", status=1000, order_reference="20528")
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([summary]), _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _: summary)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _: "physical")
    events = []
    address = ["Muster", "Hauptstrasse 1", "1010 Wien"]
    service.write_fulfillment_flags(summary.id, FulfillmentFlags(
        last_run_iso=datetime.now(timezone.utc).isoformat(), last_error="Druck nachholen:",
        mail_sent=True, payment_booked=True, wix_fulfilled=True,
        pending_delivery_note={"address_lines": address},
    ))
    monkeypatch.setattr(service, "_print_deferred_delivery_note", lambda _: events.append("note"))
    monkeypatch.setattr(service, "_run_optional_aftercare_delivery_note_step", lambda *_: pytest.fail("unexpected lookup"))

    def print_step(role, flags):
        events.append(role)
        if role == failed_role and events.count(role) == 1:
            raise RuntimeError("offline")
        return replace(flags, **{f"{role}_printed": True})

    def print_label(_row, flags, **kwargs):
        assert kwargs["shipping_lines_override"] == tuple(address)
        return print_step("label", flags)

    monkeypatch.setattr(service, "_run_invoice_print_step", lambda _, flags: print_step("invoice", flags))
    monkeypatch.setattr(service, "_run_label_print_step", print_label)
    options = dict(should_abort=None, progress_callback=None, mail_recipient_override=None)
    first = service._resume_incomplete_fulfillment(**options)
    assert first["failures"] == 1
    saved = service.read_fulfillment_flags(summary.id)
    assert saved.pending_delivery_note == {"address_lines": address, "printed": True}
    assert saved.invoice_printed == (failed_role == "label")
    assert service._resume_incomplete_fulfillment(**options)["successful"] == 1
    assert events.count("note") == 1
    assert events.count("invoice") == (2 if failed_role == "invoice" else 1)
    assert events.count("label") == (2 if failed_role == "label" else 1)
    assert service.read_fulfillment_flags(summary.id).pending_delivery_note is None


def test_start_resume_retries_stock_warning_after_other_steps_completed() -> None:
    summary = InvoiceSummary(
        id="stock-resume-1",
        invoiceNumber="RE-STOCK-RESUME",
        status_code=1000,
        order_reference="20528",
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": summary.invoice_number,
        "status": 1000,
        "customerInternalNote": summary.order_reference,
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    wix = _WixOrdersStub()
    repo = _RepoStub({})

    class StockBooking:
        def __init__(self) -> None:
            self.calls = 0

        def apply_invoice_context(self, **_kwargs: object) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary database outage")

    stock = StockBooking()
    service = InvoiceProcessingService(
        _stock_enabled_config(),
        client,  # type: ignore[arg-type]
        repo,  # type: ignore[arg-type]
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
        invoice_inventory=stock,  # type: ignore[arg-type]
    )
    service.write_fulfillment_flags(
        summary.id,
        FulfillmentFlags(
            invoice_printed=True,
            label_printed=True,
            mail_sent=True,
            payment_applicable=True,
            payment_booked=True,
            wix_applicable=True,
            wix_fulfilled=True,
            last_run_iso=datetime.now(timezone.utc).isoformat(),
            last_warning="Product-Hub-Bestandsbuchung fehlgeschlagen: temporary outage",
        ),
    )
    assert service.read_fulfillment_flags(summary.id).last_warning.startswith(
        "Product-Hub-Bestandsbuchung fehlgeschlagen:"
    )
    assert service._inventory_booking_retry_pending(  # noqa: SLF001
        service.read_fulfillment_flags(summary.id).last_warning
    )

    first = service._resume_incomplete_fulfillment(  # noqa: SLF001
        should_abort=None, progress_callback=None, mail_recipient_override=None
    )
    assert first["processed"] == 1
    assert stock.calls == 1
    assert "Product-Hub-Bestandsbuchung fehlgeschlagen" in service.read_fulfillment_flags(
        summary.id
    ).last_warning

    second = service._resume_incomplete_fulfillment(  # noqa: SLF001
        should_abort=None, progress_callback=None, mail_recipient_override=None
    )
    assert second["processed"] == 1
    assert stock.calls == 2
    assert service.read_fulfillment_flags(summary.id).last_warning == ""


@pytest.mark.parametrize(
    ("kind", "printed", "booked", "expected_resume"),
    [
        ("digital", False, True, False),
        ("physical", False, True, True),
        ("physical", True, False, True),
        ("physical", True, True, False),
    ],
)
def test_start_resume_blocks_uncertain_mail_only_when_other_steps_are_complete(
    monkeypatch: pytest.MonkeyPatch, kind: str, printed: bool, booked: bool, expected_resume: bool,
) -> None:
    summary = InvoiceSummary(id="resume", status=1000, order_reference="20530")
    service = InvoiceProcessingService(
        AppConfig(), _InvoiceClientStub([summary]), _ClaimRepoStub({})  # type: ignore[arg-type]
    )
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _: summary)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _: kind)
    service.write_fulfillment_flags(summary.id, FulfillmentFlags(
        last_run_iso=datetime.now(timezone.utc).isoformat(),
        invoice_printed=printed, label_printed=printed,
        payment_applicable=True, payment_booked=booked, mail_applicable=True,
    ))
    claim = service._operation_claims.acquire(summary.id, "invoice_mail")
    service._operation_claims.finish(claim, "unknown", error="Uncertain")
    _, pending, blocked, failures = service._prepare_start_resume(record_load_errors=False)
    assert pending == ([(summary, kind)] if expected_resume else [])
    assert blocked == ([] if expected_resume else [summary.id])
    assert failures == 0


@pytest.mark.parametrize("changed", ["order_reference", "invoice_number"])
def test_resume_stops_after_payment_when_reviewed_identity_changes(monkeypatch, changed) -> None:
    summary = InvoiceSummary(id="1", invoiceNumber="RE-1", status=1000, order_reference="20530")
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([summary]), _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _: summary)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _: "digital")
    monkeypatch.setattr(service, "_run_payment_step", lambda _, flags: replace(flags, payment_booked=True))
    monkeypatch.setattr(service, "_refresh_finalized_start_summary", lambda row: row.model_copy(update={changed: "other"}))
    monkeypatch.setattr(service, "_run_product_step_compat", lambda *_: pytest.fail("unexpected Wix output"))
    monkeypatch.setattr(service, "_run_mail_step", lambda *_a, **_kw: pytest.fail("unexpected mail"))
    service.write_fulfillment_flags(summary.id, FulfillmentFlags(
        last_run_iso=datetime.now(timezone.utc).isoformat(), payment_applicable=True, wix_applicable=True,
    ))
    result = service._resume_incomplete_fulfillment(
        should_abort=None, progress_callback=None, mail_recipient_override=None, reviewed_resumes=[summary],
    )
    assert result["changed_review_invoice_ids"] == [summary.id]
    assert result["successful"] == 0
    flags = service.read_fulfillment_flags(summary.id)
    assert flags.payment_booked and not flags.wix_fulfilled and not flags.mail_sent
    assert flags.last_error == "Rechnungsdaten geändert. START erneut prüfen."


@pytest.mark.parametrize(
    ("kind", "hours", "error", "eligible"),
    [
        ("digital", 23, "", True),
        ("digital", 25, "retry", False),
        ("physical", 25, "", False),
        ("physical", 25, "retry", True),
        ("physical", 169, "retry", False),
    ],
)
def test_resume_selects_wix_only_work_within_existing_time_limits(
    monkeypatch, kind, hours, error, eligible,
) -> None:
    summary = InvoiceSummary(id="1", status=1000, order_reference="20530")
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([summary]), _RepoStub({}))
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _: summary)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _: kind)
    service.write_fulfillment_flags(summary.id, FulfillmentFlags(
        last_run_iso=(datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(),
        last_error=error, invoice_printed=True, label_printed=True,
        payment_booked=True, mail_sent=True, wix_applicable=True,
    ))
    assert service.load_start_resume_review_scope() == ([summary] if eligible else [])


def test_resume_candidate_cutoffs_and_invalid_timestamps() -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), _RepoStub({}))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    states = {
        "day": FulfillmentFlags(last_run_iso=(now - timedelta(hours=24)).isoformat()),
        "older": FulfillmentFlags(last_run_iso=(now - timedelta(hours=24, seconds=1)).isoformat()),
        "week": FulfillmentFlags(last_run_iso=(now - timedelta(days=7)).isoformat(), last_error="retry"),
        "expired": FulfillmentFlags(last_run_iso=(now - timedelta(days=7, seconds=1)).isoformat(), last_error="retry"),
        "invalid": FulfillmentFlags(last_run_iso="invalid", last_error="retry"),
        "naive": FulfillmentFlags(last_run_iso="2026-12-28T11:00:00"),
    }
    assert service._resume_candidate_ids(states, [], now, {}) == ["naive", "day", "week"]


def test_resume_load_limit_counts_failed_reads_and_next_run_picks_up_remaining_work(monkeypatch) -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), _RepoStub({}))
    now = datetime.now(timezone.utc)
    service.write_fulfillment_flags_batch({
        str(index): FulfillmentFlags(last_run_iso=(now - timedelta(minutes=index)).isoformat())
        for index in range(101)
    })
    calls = []

    def read(key):
        calls.append(key)
        if key == "0":
            raise TimeoutError("offline")
        return InvoiceSummary(id=key, status=200, order_reference="20530")

    monkeypatch.setattr(service, "_load_summary_by_id", read)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _: "digital")
    monkeypatch.setattr(service, "_start_processing_priority", lambda row, **_: int(row.id))
    _, pending, _, failures = service._prepare_start_resume(record_load_errors=True)
    assert len(calls) == 100
    assert failures == 1
    assert len(pending) == 99
    assert "100" not in calls
    service.write_fulfillment_flags_batch({
        row.id: FulfillmentFlags(last_run_iso=now.isoformat(), mail_sent=True, wix_fulfilled=True)
        for row, _ in pending
    })
    calls.clear()
    _, pending, _, failures = service._prepare_start_resume(record_load_errors=True)
    assert calls == ["0", "100"]
    assert failures == 1
    assert [row.id for row, _ in pending] == ["100"]


def test_resume_rejects_mismatched_invoice_without_changing_review_journal(monkeypatch) -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), _RepoStub({}))
    flags = FulfillmentFlags(last_run_iso=datetime.now(timezone.utc).isoformat())
    service.write_fulfillment_flags("1", flags)
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _: InvoiceSummary(
        id="2", status=200, order_reference="20530",
    ))
    assert service.load_start_resume_review_scope() == []
    assert service.read_fulfillment_flags("1") == flags
    _, pending, _, failures = service._prepare_start_resume(record_load_errors=True)
    assert failures == 1 and not pending
    assert "Abweichende Rechnungs-ID" in service.read_fulfillment_flags("1").last_error
    assert not service.read_fulfillment_flags("2").last_error


def test_start_resume_reports_uncertain_mail_without_retry_or_refreshing_age() -> None:
    summary = InvoiceSummary(
        id="mail-resume-unknown",
        invoiceNumber="RE-MAIL-RESUME-UNKNOWN",
        status_code=1000,
        order_reference="20530",
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": summary.invoice_number,
        "status": 1000,
        "customerInternalNote": summary.order_reference,
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    mailer = _MailServiceStub()
    repo = _ClaimRepoStub({})
    service = InvoiceProcessingService(
        AppConfig(), client, repo, _WixOrdersStub(), mailer  # type: ignore[arg-type]
    )
    original_stamp = datetime.now(timezone.utc).isoformat()
    service.write_fulfillment_flags(
        summary.id,
        FulfillmentFlags(
            invoice_printed=True,
            label_printed=True,
            payment_applicable=True,
            payment_booked=True,
            wix_applicable=True,
            wix_fulfilled=True,
            mail_applicable=True,
            last_run_iso=original_stamp,
            last_error="Graph API Fehler 502; Mailausgang unklar",
        ),
    )
    claim = service._operation_claims.acquire(summary.id, "invoice_mail")  # noqa: SLF001
    service._operation_claims.finish(claim, "unknown", error="Graph API Fehler 502")  # noqa: SLF001

    for _ in range(2):
        result = service._resume_incomplete_fulfillment(  # noqa: SLF001
            should_abort=None, progress_callback=None, mail_recipient_override=None
        )
        assert result["processed"] == 0
        assert result["failures"] == 0
        assert result["blocked_mail_claim_ids"] == [summary.id]
        assert service.read_fulfillment_flags(summary.id).last_run_iso == original_stamp
        assert mailer.calls == []

    service._operation_claims.reconcile_unknown(  # noqa: SLF001
        summary.id, "invoice_mail", claim.operation_id, "succeeded",
        reconciled_by="Test", evidence="Im Postausgang bestätigt",
    )
    result = service._resume_incomplete_fulfillment(  # noqa: SLF001
        should_abort=None, progress_callback=None, mail_recipient_override=None
    )
    assert result["processed"] == 1
    assert result["successful"] == 1
    assert result["blocked_mail_claim_ids"] == []
    assert service.read_fulfillment_flags(summary.id).mail_sent is True
    assert mailer.calls == []


def test_start_resume_finishes_other_work_but_keeps_uncertain_mail_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary = InvoiceSummary(
        id="mail-blocked-with-wix", invoiceNumber="RE-MAIL-WIX",
        status_code=1000, order_reference="20531",
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id, "status": 1000,
        "customerInternalNote": summary.order_reference,
    }
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(
        AppConfig(), client, _ClaimRepoStub({}), _WixOrdersStub(), mailer  # type: ignore[arg-type]
    )
    service.write_fulfillment_flags(
        summary.id,
        FulfillmentFlags(
            invoice_printed=True, label_printed=True,
            payment_applicable=True, payment_booked=True,
            wix_applicable=True, wix_fulfilled=False,
            last_run_iso=datetime.now(timezone.utc).isoformat(),
            last_error="Graph 502; Mailausgang unklar",
        ),
    )
    claim = service._operation_claims.acquire(summary.id, "invoice_mail")  # noqa: SLF001
    service._operation_claims.finish(claim, "unknown")  # noqa: SLF001
    monkeypatch.setattr(
        service, "_run_product_step_compat", lambda _summary, flags: replace(flags, wix_fulfilled=True)
    )

    first = service._resume_incomplete_fulfillment(  # noqa: SLF001
        should_abort=None, progress_callback=None, mail_recipient_override=None
    )
    assert first["processed"] == 1
    assert first["successful"] == 0
    assert first["failures"] == 0
    assert first["blocked_mail_claim_ids"] == [summary.id]
    assert service.read_fulfillment_flags(summary.id).wix_fulfilled is True
    assert service.read_fulfillment_flags(summary.id).last_error
    assert mailer.calls == []

    second = service._resume_incomplete_fulfillment(  # noqa: SLF001
        should_abort=None, progress_callback=None, mail_recipient_override=None
    )
    assert second["processed"] == 0
    assert second["blocked_mail_claim_ids"] == [summary.id]


def test_finalize_books_product_hub_inventory_after_successful_sevdesk_release() -> None:
    summary = InvoiceSummary(
        id="release-hub-booking-1",
        invoiceNumber="RE-HUB-BOOKING-1",
        status_code=1000,
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": summary.invoice_number,
        "status": 1000,
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    client.invoice_positions[summary.id] = [
        {"part": {"id": "part-100", "partNumber": "XW-100"}, "quantity": "2"}
    ]

    class Booking:
        def __init__(self) -> None:
            self.validated: list[object] = []
            self.applied: list[tuple[str, object]] = []

        def validate_invoice_context(self, positions: object) -> None:
            self.validated.append(positions)

        def apply_invoice_context(self, *, document_id: str, positions: object) -> None:
            self.applied.append((document_id, positions))

    booking = Booking()
    service = InvoiceProcessingService(
        _stock_enabled_config(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        _MailServiceStub(),
        invoice_inventory=booking,  # type: ignore[arg-type]
    )

    flags = service._run_finalize_step(  # noqa: SLF001
        summary,
        service.read_fulfillment_flags(summary.id),
        digital_only=False,
        printed_copy=False,
    )

    assert client.send_invoice_document_calls == 1
    assert len(booking.validated) == 1
    assert booking.applied and booking.applied[0][0] == summary.id
    assert flags.last_warning == ""


def test_finalize_does_not_check_or_book_stock_while_start_switch_is_off() -> None:
    summary = InvoiceSummary(
        id="release-without-stock-1",
        invoiceNumber="RE-WITHOUT-STOCK-1",
        status_code=1000,
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": summary.invoice_number,
        "status": 1000,
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    client.invoice_positions[summary.id] = [
        {"part": {"id": "part-100", "partNumber": "XW-100"}, "quantity": "2"}
    ]

    class ForbiddenInventory:
        def validate_invoice_context(self, _positions: object) -> None:
            raise AssertionError("Hub stock validation ran with switch off")

        def apply_invoice_context(self, **_kwargs: object) -> None:
            raise AssertionError("Hub stock booking ran with switch off")

        def validate_invoice_stock(self, _requirements: object) -> None:
            raise AssertionError("Legacy stock validation ran with switch off")

        def execute_start_invoice_consumption(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("Legacy stock booking ran with switch off")

    forbidden = ForbiddenInventory()
    service = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        _MailServiceStub(),
        inventory_service=forbidden,  # type: ignore[arg-type]
        invoice_inventory=forbidden,  # type: ignore[arg-type]
    )

    flags = service._run_finalize_step(  # noqa: SLF001
        summary,
        service.read_fulfillment_flags(summary.id),
        digital_only=False,
        printed_copy=True,
    )

    assert client.send_invoice_document_calls == 1
    assert flags.last_warning == ""
    assert service.invoice_inventory_enabled is False
    assert service._inventory_booking_retry_pending(  # noqa: SLF001
        "START-Lagerbuchung fehlgeschlagen: older run"
    ) is False


@pytest.mark.parametrize("legacy_fails", [False, True])
def test_start_resume_keeps_hub_error_when_legacy_booking_also_runs(
    monkeypatch: pytest.MonkeyPatch, legacy_fails: bool,
) -> None:
    summary = InvoiceSummary(id="stock", status=1000, order_reference="20529")
    calls = []

    def book_hub(**kwargs):
        calls.append(kwargs["document_id"])
        raise RuntimeError("hub offline")

    def book_legacy(requirements, invoice_ids, **kwargs):
        calls.extend(invoice_ids)
        assert requirements == {"stock": {"XW-100": 1}}
        assert kwargs["mirror_sales_to_hub"] is False
        if legacy_fails:
            raise RuntimeError("warehouse offline")

    service = InvoiceProcessingService(
        _stock_enabled_config(), _InvoiceClientStub([summary]), _RepoStub({}),  # type: ignore[arg-type]
        invoice_inventory=SimpleNamespace(apply_invoice_context=book_hub),  # type: ignore[arg-type]
        inventory_service=SimpleNamespace(execute_start_invoice_consumption=book_legacy),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(service, "load_invoice_work_context", lambda *_a, **_kw: SimpleNamespace(
        positions_loaded=True, positions=(),
    ))
    monkeypatch.setattr(service, "_legacy_invoice_stock_requirements", lambda _: {"XW-100": 1})
    warning = service._resume_inventory_booking(summary)
    assert calls == ["stock", "stock"]
    assert "hub offline" in warning
    assert ("warehouse offline" in warning) is legacy_fails
    assert service._inventory_booking_retry_pending(warning)


def test_fulfillment_updates_preserve_pending_delivery_note_and_payment_warning() -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub([]), _RepoStub({}))  # type: ignore[arg-type]
    original = FulfillmentFlags(
        invoice_printed=True, payment_applicable=True, payment_warning="pending",
        pending_delivery_note={"printed": True}, last_warning="stock", last_error="output",
    )
    failed = service._with_error(original, RuntimeError("retry"))
    assert failed == replace(original, last_run_iso=failed.last_run_iso, last_error="retry")
    warned = service._with_warning(failed, " stock retry ")
    assert warned == replace(original, last_run_iso=warned.last_run_iso, last_error="", last_warning="stock retry")
    booked = service._next_flags(warned, payment_booked=True)
    assert booked == replace(
        original, last_run_iso=booked.last_run_iso, payment_booked=True,
        payment_warning="", last_error="", last_warning="",
    )


def test_start_resume_after_legacy_failure_replays_hub_booking_idempotently() -> None:
    summary = InvoiceSummary(
        id="split-stock-resume-1",
        invoiceNumber="RE-SPLIT-STOCK-RESUME",
        status_code=1000,
        order_reference="20529",
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": summary.invoice_number,
        "status": 1000,
        "customerInternalNote": summary.order_reference,
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    client.invoice_positions[summary.id] = [
        {"part": {"id": "part-100", "partNumber": "XW-100"}, "quantity": "1"}
    ]
    wix = _WixOrdersStub()
    repo = _RepoStub({})

    class IdempotentHubBooking:
        def __init__(self) -> None:
            self.attempts = 0
            self.booked_documents: set[str] = set()

        def apply_invoice_context(self, *, document_id: str, **_kwargs: object) -> None:
            self.attempts += 1
            self.booked_documents.add(document_id)

    class LegacyInventory:
        def __init__(self) -> None:
            self.attempts = 0
            self.booked_documents: set[str] = set()

        def execute_start_invoice_consumption(
            self, requirements: dict[str, dict[str, int]], invoice_ids: list[str], **_kwargs: object
        ) -> None:
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("temporary legacy database outage")
            assert requirements == {summary.id: {"XW-100": 1}}
            self.booked_documents.update(invoice_ids)

    hub = IdempotentHubBooking()
    legacy = LegacyInventory()
    service = InvoiceProcessingService(
        _stock_enabled_config(),
        client,  # type: ignore[arg-type]
        repo,  # type: ignore[arg-type]
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
        invoice_inventory=hub,  # type: ignore[arg-type]
        inventory_service=legacy,  # type: ignore[arg-type]
    )
    service.write_fulfillment_flags(
        summary.id,
        FulfillmentFlags(
            invoice_printed=True,
            label_printed=True,
            mail_sent=True,
            payment_applicable=True,
            payment_booked=True,
            wix_applicable=True,
            wix_fulfilled=True,
            last_run_iso=datetime.now(timezone.utc).isoformat(),
            last_warning="START-Lagerbuchung fehlgeschlagen: previous outage",
        ),
    )

    first = service._resume_incomplete_fulfillment(  # noqa: SLF001
        should_abort=None, progress_callback=None, mail_recipient_override=None
    )
    assert first["processed"] == 1
    assert hub.booked_documents == {summary.id}
    assert legacy.booked_documents == set()
    assert service.read_fulfillment_flags(summary.id).last_warning.startswith(
        "START-Lagerbuchung fehlgeschlagen:"
    )

    second = service._resume_incomplete_fulfillment(  # noqa: SLF001
        should_abort=None, progress_callback=None, mail_recipient_override=None
    )
    assert second["processed"] == 1
    assert hub.attempts == 2
    assert hub.booked_documents == {summary.id}
    assert legacy.booked_documents == {summary.id}
    assert service.read_fulfillment_flags(summary.id).last_warning == ""


def test_inventory_requirements_use_only_requested_invoice_ids() -> None:
    rows = [
        InvoiceSummary(id="11", invoiceNumber="RE-TEST-11", order_reference="ORDER-11"),
        InvoiceSummary(id="12", invoiceNumber="RE-TEST-12", order_reference="ORDER-12"),
    ]
    client = _InvoiceClientStub(rows)
    wix = _WixOrdersStub()
    wix.line_items = {
        "ORDER-11": [SimpleNamespace(sku="XW-100", qty=5)],
        "ORDER-12": [
            SimpleNamespace(sku="xw-200", qty=2),
            SimpleNamespace(sku="XW-200", qty=1),
        ],
    }
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        wix,  # type: ignore[arg-type]
        _MailServiceStub(),  # type: ignore[arg-type]
    )

    requirements = svc.build_inventory_requirements(invoice_ids=["12"])

    assert requirements == {"XW-200": 3}


def test_send_invoice_mail_fails_closed_when_graph_unconfigured() -> None:
    summary = InvoiceSummary(id="11", invoiceNumber="RE-TEST-11", order_reference="")
    client = _InvoiceClientStub([summary])
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        _MailServiceStub(configured=False),  # type: ignore[arg-type]
    )

    with pytest.raises(RuntimeError, match="Microsoft Graph ist nicht konfiguriert"):
        svc.send_invoice_mail_for_invoice(summary)

    assert client.mail_calls == []
    assert svc.read_fulfillment_flags(summary.id).mail_sent is False


def test_send_invoice_mail_uses_graph_without_calling_sevdesk() -> None:
    summary = InvoiceSummary(id="12", invoiceNumber="RE-TEST-12", order_reference="")
    client = _InvoiceClientStub([summary])
    client.fail_mail = True
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "invoiceNumber": summary.invoice_number,
        "sendType": "VPR",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    mailer = _MailServiceStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        mailer,  # type: ignore[arg-type]
    )

    _flags, recipient, _subject = svc.send_invoice_mail_for_invoice(summary)

    assert recipient == "max@example.test"
    assert client.mail_calls == []
    assert mailer.calls[0]["to_email"] == "max@example.test"
    assert len(mailer.calls[0]["attachments"]) == 1


def test_start_sends_one_graph_mail_after_sevdesk_marks_pdf_as_sent() -> None:
    summary = InvoiceSummary(id="one-mail", invoiceNumber="RE-ONE-MAIL")

    class FinalizingClient(_InvoiceClientStub):
        def send_invoice_document(
            self, invoice_id: str, *, send_type: str, send_draft: bool
        ) -> None:
            super().send_invoice_document(invoice_id, send_type=send_type, send_draft=send_draft)
            self.invoice_payloads[invoice_id] = {
                "id": invoice_id,
                "invoiceNumber": summary.invoice_number,
                "status": 200,
                "sendType": send_type,
                "sent": True,
                "sendDate": "2026-11-11T12:00:00+01:00",
                "contact": {"emails": [{"value": "max@example.test"}]},
            }

    client = FinalizingClient([summary])
    mailer = _MailServiceStub()
    service = InvoiceProcessingService(
        AppConfig(), client, _RepoStub({}), None, mailer  # type: ignore[arg-type]
    )

    result = service.run_start_fullflow(full_mode=False, invoice_ids=[summary.id])
    service.send_invoice_mail_for_invoice(summary)

    assert result["successful"] == 1
    assert client.last_send_document["send_type"] == "VPDF"
    assert client.send_invoice_document_calls == 1
    assert client.send_invoice_mail_calls == 0
    assert len(mailer.calls) == 1
    assert mailer.calls[0]["shared_sender_mailbox"] == "shop@xeisworks.at"


def test_invoice_finalization_rejects_sevdesk_mail_send_type() -> None:
    client = _InvoiceClientStub([])
    service = InvoiceProcessingService(
        AppConfig(), client, _RepoStub({}), None, _MailServiceStub()  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="keinen sevDesk-Mailversand"):
        service._send_invoice_document_once("invoice-1", send_type="VM")  # noqa: SLF001

    assert client.send_invoice_document_calls == 0
    assert client.send_invoice_mail_calls == 0


def test_send_invoice_mail_skips_graph_fallback_if_sevdesk_marked_sent_after_error() -> None:
    summary = InvoiceSummary(id="12b", invoiceNumber="RE-TEST-12B", order_reference="")
    client = _InvoiceClientStub([summary])
    client.fail_mail = True
    client.invoice_payloads["12b"] = {
        "id": "12b",
        "invoiceNumber": "RE-TEST-12B",
        "sendType": "VM",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    mailer = _MailServiceStub()
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        mailer,  # type: ignore[arg-type]
    )

    flags, recipient, _subject = svc.send_invoice_mail_for_invoice(summary)

    assert flags.mail_sent is True
    assert recipient == "max@example.test"
    assert client.mail_calls == []


def test_failed_invoice_positions_are_visible_and_retried() -> None:
    summary = InvoiceSummary(id="positions-retry", invoiceNumber="RE-POS-1")
    client = _InvoiceClientStub([summary])
    client.position_fetch_errors[summary.id] = TimeoutError("InvoicePos timeout")
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    failed = service.load_invoice_work_context(summary)
    assert failed.positions == ()
    assert failed.positions_loaded is False
    assert "timeout" in failed.positions_error.lower()
    assert service.get_cached_invoice_work_context(summary) is None
    with pytest.raises(RuntimeError, match="Rechnungspositionen"):
        service.load_invoice_piece_blocks(summary)
    with pytest.raises(RuntimeError, match="gesperrt"):
        service._run_finalize_step(summary, FulfillmentFlags())
    assert not hasattr(client, "last_send_document")

    client.position_fetch_errors.clear()
    retried = service.load_invoice_work_context(summary)
    assert retried.positions_loaded is True
    assert client.position_fetch_calls == [summary.id, summary.id, summary.id, summary.id]


def test_header_only_context_does_not_satisfy_full_context_load() -> None:
    summary = InvoiceSummary(id="positions-lazy", invoiceNumber="RE-POS-2")
    client = _InvoiceClientStub([summary])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    header = service.load_invoice_work_context(summary, load_positions=False)
    assert header.positions_loaded is False
    full = service.load_invoice_work_context(summary, load_positions=True)

    assert full.positions_loaded is True
    assert client.position_fetch_calls == [summary.id]


def test_invoice_header_cache_expires_and_refetches_remote_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import xw_office.services.invoice_processing.service as invoice_service_module

    summary = InvoiceSummary(id="header-ttl", invoiceNumber="RE-HEADER-TTL")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {"id": summary.id, "name": "Old Name"}
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(invoice_service_module, "_INVOICE_DETAIL_CACHE_TTL_SECONDS", 5.0)

    assert service._fetch_invoice_detail(summary.id)["name"] == "Old Name"  # noqa: SLF001
    client.invoice_payloads[summary.id] = {"id": summary.id, "name": "Updated Name"}
    assert service._fetch_invoice_detail(summary.id)["name"] == "Old Name"  # noqa: SLF001
    service._invoice_detail_cache_updated_at[summary.id] -= 5.01  # noqa: SLF001

    refreshed = service._fetch_invoice_detail(summary.id)  # noqa: SLF001

    assert refreshed["name"] == "Updated Name"
    assert client.invoice_fetch_calls == 2


def test_invoice_context_refreshes_after_remote_source_revision_changes() -> None:
    summary_v1 = InvoiceSummary(
        id="cross-pc-context",
        invoiceNumber="RE-CROSS-PC",
        sourceUpdatedAt="2026-11-12T09:00:00+01:00",
    )
    client = _InvoiceClientStub([summary_v1])
    client.invoice_payloads[summary_v1.id] = {
        "id": summary_v1.id,
        "update": summary_v1.source_updated_at,
        "name": "Alter Kunde",
        "deliveryName": "Alter Kunde",
        "deliveryStreet": "Altgasse 1",
        "deliveryZip": "1010",
        "deliveryCity": "Wien",
        "deliveryCountry": "AT",
    }
    client.invoice_positions[summary_v1.id] = [
        {
            "id": "old-position",
            "positionNumber": 1,
            "quantity": "1",
            "part": {"id": "old-part", "partNumber": "XW-OLD", "name": "Altes Produkt"},
        }
    ]
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    first = service.load_invoice_work_context(summary_v1)
    assert first.customer_name == "Alter Kunde"
    assert first.shipping_address_lines[1] == "Altgasse 1"

    summary_v2 = summary_v1.model_copy(update={"source_updated_at": "2026-11-12T09:05:00+01:00"})
    client.invoice_payloads[summary_v1.id] = {
        "id": summary_v1.id,
        "update": summary_v2.source_updated_at,
        "name": "Neuer Kunde",
        "deliveryName": "Neuer Kunde",
        "deliveryStreet": "Neugasse 8",
        "deliveryZip": "1020",
        "deliveryCity": "Wien",
        "deliveryCountry": "AT",
    }
    client.invoice_positions[summary_v1.id] = [
        {
            "id": "new-position",
            "positionNumber": 1,
            "quantity": "2",
            "part": {"id": "new-part", "partNumber": "XW-NEW", "name": "Neues Produkt"},
        }
    ]

    refreshed = service.load_invoice_work_context(summary_v2)

    assert refreshed is not first
    assert refreshed.customer_name == "Neuer Kunde"
    assert refreshed.shipping_address_lines[1] == "Neugasse 8"
    assert refreshed.source_updated_at == summary_v2.source_updated_at
    assert [(position.sku, position.quantity) for position in refreshed.positions] == [("XW-NEW", 2)]
    assert client.invoice_fetch_calls == 2


def test_invoice_context_rejects_detail_from_a_different_source_revision() -> None:
    summary = InvoiceSummary(
        id="cross-pc-race",
        invoiceNumber="RE-CROSS-PC-RACE",
        sourceUpdatedAt="2026-11-12T09:05:00+01:00",
    )
    client = _InvoiceClientStub([summary])
    client.invoice_payloads[summary.id] = {
        "id": summary.id,
        "update": "2026-11-12T09:00:00+01:00",
        "name": "Veraltete Antwort",
    }
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="zwischen Listen- und Detailabruf geändert"):
        service.load_invoice_work_context(summary)

    assert summary.id not in service._invoice_work_context_cache  # noqa: SLF001
    assert summary.id not in service._invoice_detail_cache  # noqa: SLF001


def test_revisionless_context_is_not_reused_after_summary_revision_appears() -> None:
    summary_v1 = InvoiceSummary(id="cross-pc-revision-arrives", invoiceNumber="RE-REVISION-ARRIVES")
    client = _InvoiceClientStub([summary_v1])
    client.invoice_payloads[summary_v1.id] = {"id": summary_v1.id, "name": "Unversioned name"}
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    first = service.load_invoice_work_context(summary_v1)
    assert first.source_updated_at == ""

    summary_v2 = summary_v1.model_copy(update={"source_updated_at": "2026-11-12T10:00:00+01:00"})
    client.invoice_payloads[summary_v1.id] = {
        "id": summary_v1.id,
        "update": summary_v2.source_updated_at,
        "name": "Versioned name",
    }

    refreshed = service.load_invoice_work_context(summary_v2)

    assert refreshed is not first
    assert refreshed.customer_name == "Versioned name"
    assert refreshed.source_updated_at == summary_v2.source_updated_at
    assert client.invoice_fetch_calls == 2


def test_work_context_cache_expires_and_reloads_positions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import xw_office.services.invoice_processing.service as invoice_service_module

    summary = InvoiceSummary(id="work-context-ttl", invoiceNumber="RE-CONTEXT-TTL")
    client = _InvoiceClientStub([summary])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(
        invoice_service_module, "_INVOICE_WORK_CONTEXT_CACHE_TTL_SECONDS", 5.0
    )
    monkeypatch.setattr(invoice_service_module, "_INVOICE_DETAIL_CACHE_TTL_SECONDS", 5.0)

    first = service.load_invoice_work_context(summary, load_positions=True)
    assert service.load_invoice_work_context(summary, load_positions=True) is first
    assert client.position_fetch_calls == [summary.id]
    service._invoice_work_context_cache_updated_at[summary.id] -= 5.01  # noqa: SLF001
    service._invoice_detail_cache_updated_at[summary.id] -= 5.01  # noqa: SLF001

    assert service.get_cached_invoice_work_context(summary) is None
    refreshed = service.load_invoice_work_context(summary, load_positions=True)

    assert refreshed.positions_loaded is True
    assert client.position_fetch_calls == [summary.id, summary.id]
    assert client.invoice_fetch_calls == 2


def test_piece_blocks_exclude_fractional_lines_and_keep_context_warnings() -> None:
    summary = InvoiceSummary(id="piece-integrity", invoiceNumber="RE-PIECE-1")
    client = _InvoiceClientStub([summary])
    client.invoice_positions[summary.id] = [
        {
            "id": "integer-line",
            "positionNumber": 1,
            "quantity": "2",
            "part": {"id": "part-1", "partNumber": "XW-010", "name": "Print"},
        },
        {
            "id": "fractional-line",
            "positionNumber": 2,
            "quantity": "1.5",
            "part": {"id": "part-2", "partNumber": "XW-020", "name": "Fractional"},
        },
        {"id": "text-line", "positionNumber": 3, "quantity": "1", "text": "Freitext"},
    ]
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    blocks = service.load_invoice_piece_blocks(summary)
    context = service.load_invoice_work_context(summary)

    assert [(block.sku, block.qty_needed) for block in blocks] == [("XW-010", 2)]
    assert any("Bruchmenge" in warning for warning in context.warnings)
    assert any("Keine physische Produktposition" in warning for warning in context.warnings)


def test_invoice_pdf_cache_checks_expected_number_and_obeys_byte_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import xw_office.services.invoice_processing.service as invoice_service_module

    summary = InvoiceSummary(id="pdf-cache", invoiceNumber="RE-PDF-NEW")
    client = _InvoiceClientStub([summary])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(invoice_service_module, "_INVOICE_PDF_CACHE_MAX_BYTES", 20)
    monkeypatch.setattr(invoice_service_module, "_INVOICE_CONTEXT_CACHE_MAX_ENTRIES", 2)
    monkeypatch.setattr(
        service,
        "_invoice_pdf_sanity_issue",
        lambda pdf, *, expected_invoice_number: "wrong invoice" if pdf == b"old" else "",
    )
    service._cache_invoice_pdf("pdf-cache", b"old")  # noqa: SLF001

    result = service._get_invoice_pdf_bytes(  # noqa: SLF001
        summary.id,
        expected_invoice_number=summary.invoice_number,
    )

    assert result == b"%PDF-1.4\nstub"
    assert client.render_calls == [summary.id]
    service._cache_invoice_pdf("next", b"12345678")  # noqa: SLF001
    assert "pdf-cache" not in service._invoice_pdf_cache  # noqa: SLF001
    assert "next" in service._invoice_pdf_cache  # noqa: SLF001
    service._cache_invoice_pdf("large", b"123456789012345678901")  # noqa: SLF001
    assert "large" not in service._invoice_pdf_cache  # noqa: SLF001
    assert service._invoice_pdf_cache_bytes == 8  # noqa: SLF001
    for key in ("one", "two", "three"):
        service._put_invoice_detail_cache(key, {"id": key})  # noqa: SLF001
    assert list(service._invoice_detail_cache) == ["two", "three"]  # noqa: SLF001


@pytest.mark.parametrize("valid_render", [True, False])
def test_invoice_pdf_only_caches_valid_document(
    monkeypatch: pytest.MonkeyPatch, valid_render: bool
) -> None:
    summary = InvoiceSummary(id="pdf-render", invoiceNumber="RE-PDF")
    client = _InvoiceClientStub([summary])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(client, "extract_pdf_from_payload", lambda _: bytearray(b"render"), raising=False)
    monkeypatch.setattr(
        service,
        "_invoice_pdf_sanity_issue",
        lambda pdf, *, expected_invoice_number: "wrong invoice" if pdf == b"render" and not valid_render else "",
    )
    expected = b"render" if valid_render else b"%PDF-1.4\nstub"
    for _ in range(2):
        assert service._get_invoice_pdf_bytes(summary.id, expected_invoice_number="RE-PDF") == expected
    assert client.render_calls == [summary.id]
    assert service._invoice_pdf_cache[summary.id] == expected


def test_invoice_pdf_refresh_during_fetch_prevents_stale_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    summary = InvoiceSummary(id="pdf-refresh", invoiceNumber="RE-PDF")
    client = _InvoiceClientStub([summary])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_invoice_pdf_sanity_issue", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(client, "render_invoice_pdf", service.invalidate_invoice_detail_cache)
    assert service._get_invoice_pdf_bytes(summary.id) == b"%PDF-1.4\nstub"
    assert summary.id not in service._invoice_pdf_cache


def test_invoice_pdf_cache_refreshes_after_remote_source_revision_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary = InvoiceSummary(
        id="pdf-cross-pc",
        invoiceNumber="RE-PDF-CROSS-PC",
        sourceUpdatedAt="2026-11-12T09:00:00+01:00",
    )
    client = _InvoiceClientStub([summary])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_invoice_pdf_sanity_issue", lambda *_args, **_kwargs: "")
    service._cache_invoice_pdf(  # noqa: SLF001
        summary.id,
        b"old revision",
        source_updated_at=summary.source_updated_at,
    )

    refreshed = service._get_invoice_pdf_bytes(  # noqa: SLF001
        summary.id,
        expected_invoice_number=summary.invoice_number,
        source_updated_at="2026-11-12T09:05:00+01:00",
    )

    assert refreshed == b"%PDF-1.4\nstub"
    assert client.render_calls == [summary.id]
    assert service._invoice_pdf_cache_revisions[summary.id] == "2026-11-12T09:05:00+01:00"  # noqa: SLF001


def test_send_invoice_mail_skips_when_sevdesk_invoice_already_sent() -> None:
    summary = InvoiceSummary(id="13", invoiceNumber="RE-TEST-13", order_reference="")
    client = _InvoiceClientStub([summary])
    client.invoice_payloads["13"] = {
        "id": "13",
        "invoiceNumber": "RE-TEST-13",
        "sendType": "VM",
        "contact": {"emails": [{"value": "max@example.test"}]},
    }
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        _RepoStub({}),
        None,
        _MailServiceStub(configured=False),  # type: ignore[arg-type]
    )

    flags, recipient, subject = svc.send_invoice_mail_for_invoice(summary)

    assert flags.mail_sent is True
    assert recipient == "max@example.test"
    assert subject == "Ihre Rechnung RE-TEST-13"
    assert client.mail_calls == []


def test_send_invoice_mail_skips_when_internal_mail_flag_already_set() -> None:
    summary = InvoiceSummary(id="14", invoiceNumber="RE-TEST-14", order_reference="")
    client = _InvoiceClientStub([summary])
    repo = _RepoStub(
        {
            "rechnungen.fulfillment_status": json.dumps(
                {
                    "14": {
                        "mail_sent": True,
                    }
                }
            )
        }
    )
    svc = InvoiceProcessingService(
        AppConfig(),
        client,  # type: ignore[arg-type]
        repo,
        None,
        _MailServiceStub(configured=False),  # type: ignore[arg-type]
    )

    flags, recipient, _subject = svc.send_invoice_mail_for_invoice(summary)

    assert flags.mail_sent is True
    assert recipient == "max@example.test"
    assert client.mail_calls == []


def test_ambiguous_graph_mail_failure_blocks_retry() -> None:
    summary = InvoiceSummary(id="mail-unknown", invoiceNumber="RE-MAIL-UNKNOWN")
    client = _InvoiceClientStub([summary])

    class FailingMailer(_MailServiceStub):
        def send_mail(self, **kwargs: object) -> None:
            self.calls.append(kwargs)
            raise TimeoutError("Graph send response timed out")

    mailer = FailingMailer()
    service = InvoiceProcessingService(
        AppConfig(), client, _RepoStub({}), None, mailer  # type: ignore[arg-type]
    )

    with pytest.raises(RuntimeError, match="Rechnungsmail-Status unklar"):
        service.send_invoice_mail_for_invoice(summary)
    with pytest.raises(RuntimeError, match="Claim-Status unknown"):
        service.send_invoice_mail_for_invoice(summary)

    assert client.send_invoice_mail_calls == 0
    assert len(mailer.calls) == 1


def test_ambiguous_invoice_finalize_failure_blocks_second_send() -> None:
    summary = InvoiceSummary(id="finalize-unknown", invoiceNumber="RE-FINALIZE-UNKNOWN")
    client = _InvoiceClientStub([summary])
    client.fail_send_invoice_document = True
    client.fail_invoice_fetch_call = 2  # readback after sendBy
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="unklar"):
        service._run_finalize_step(summary, FulfillmentFlags())
    with pytest.raises(RuntimeError, match="Claim-Status unknown"):
        service._run_finalize_step(summary, FulfillmentFlags())

    assert client.send_invoice_document_calls == 1


@pytest.mark.parametrize("confirmation", ["normal", "readback", "existing_claim"])
def test_confirmed_invoice_finalization_invalidates_all_caches(confirmation: str) -> None:
    summary = InvoiceSummary(id="finalize-cache", invoiceNumber="RE-FINALIZE-CACHE")
    client = _InvoiceClientStub([summary])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]
    if confirmation == "readback":
        client.fail_send_invoice_document = True
        client.invoice_payloads[summary.id] = {"id": summary.id, "status": "200"}
    elif confirmation == "existing_claim":
        service._send_invoice_document_once(summary.id, send_type="VPDF")  # noqa: SLF001

    service._cache_invoice_pdf(summary.id, b"%PDF stale draft")  # noqa: SLF001
    service._put_invoice_detail_cache(summary.id, {"invoiceNumber": "RE-FINALIZE-CACHE"})  # noqa: SLF001
    service._put_invoice_work_context_cache(  # noqa: SLF001
        summary.id,
        InvoiceWorkContext(summary=summary, origin="sevdesk_only"),
    )
    service._batch_cache[("draft", 50, 0)] = (0.0, [], [])  # noqa: SLF001

    service._send_invoice_document_once(summary.id, send_type="VPDF")  # noqa: SLF001

    assert client.send_invoice_document_calls == 1
    assert not service._invoice_pdf_cache  # noqa: SLF001
    assert not service._invoice_detail_cache  # noqa: SLF001
    assert not service._invoice_work_context_cache  # noqa: SLF001
    assert not service._batch_cache  # noqa: SLF001


def test_external_invoice_creation_can_invalidate_batch_snapshots() -> None:
    first = InvoiceSummary(id="batch-first", invoiceNumber="RE-BATCH-1")
    second = InvoiceSummary(id="batch-second", invoiceNumber="RE-BATCH-2")
    client = _InvoiceClientStub([first])
    service = InvoiceProcessingService(AppConfig(), client, _RepoStub({}))  # type: ignore[arg-type]

    _, initial = service.load_invoice_batch(status=100, limit=10, offset=0)
    client._rows.append(second)
    _, cached = service.load_invoice_batch(status=100, limit=10, offset=0)

    service.invalidate_invoice_batch_cache()
    _, refreshed = service.load_invoice_batch(status=100, limit=10, offset=0)

    assert [summary.id for summary in initial] == [first.id]
    assert [summary.id for summary in cached] == [first.id]
    assert [summary.id for summary in refreshed] == [first.id, second.id]


def test_explicit_detail_invalidation_drops_pdf_detail_and_context_caches() -> None:
    summary = InvoiceSummary(id="explicit-refresh", invoiceNumber="RE-EXPLICIT-REFRESH")
    service = InvoiceProcessingService(
        AppConfig(), _InvoiceClientStub([summary]), _RepoStub({})  # type: ignore[arg-type]
    )
    service._cache_invoice_pdf(summary.id, b"%PDF old")  # noqa: SLF001
    service._put_invoice_detail_cache(summary.id, {"invoiceNumber": "OLD"})  # noqa: SLF001
    service._put_invoice_work_context_cache(  # noqa: SLF001
        summary.id,
        InvoiceWorkContext(summary=summary, origin="sevdesk_only"),
    )

    service.invalidate_invoice_detail_cache(summary.id)

    assert not service._invoice_pdf_cache  # noqa: SLF001
    assert not service._invoice_detail_cache  # noqa: SLF001
    assert not service._invoice_work_context_cache  # noqa: SLF001


def test_invalidation_during_invoice_load_does_not_repopulate_stale_batch() -> None:
    from threading import Event, Thread

    started = Event()
    release = Event()

    class _BlockingInvoiceClientStub(_InvoiceClientStub):
        def list_invoice_summaries(self, **kwargs) -> list[InvoiceSummary]:
            started.set()
            release.wait(2)
            return super().list_invoice_summaries(**kwargs)

    summary = InvoiceSummary(id="batch-race", invoiceNumber="RE-BATCH-RACE")
    service = InvoiceProcessingService(
        AppConfig(), _BlockingInvoiceClientStub([summary]), _RepoStub({})  # type: ignore[arg-type]
    )
    worker = Thread(target=lambda: service.load_invoice_batch(status=100, limit=10, offset=0))
    worker.start()
    try:
        assert started.wait(1)
        service.invalidate_invoice_batch_cache()
        release.set()
        worker.join(1)

        assert not worker.is_alive()
        assert not service._batch_cache  # noqa: SLF001
    finally:
        release.set()
        worker.join(1)


def test_invalidation_during_invoice_detail_load_does_not_repopulate_stale_detail() -> None:
    from threading import Event, Thread

    started = Event()
    release = Event()

    class _BlockingInvoiceClientStub(_InvoiceClientStub):
        def fetch_invoice_by_id(self, invoice_id: str) -> dict[str, object]:
            started.set()
            release.wait(2)
            return super().fetch_invoice_by_id(invoice_id)

    summary = InvoiceSummary(id="detail-race", invoiceNumber="RE-DETAIL-RACE")
    client = _BlockingInvoiceClientStub([summary])
    service = InvoiceProcessingService(
        AppConfig(), client, _RepoStub({})  # type: ignore[arg-type]
    )
    worker = Thread(target=lambda: service._fetch_invoice_detail(summary.id))  # noqa: SLF001
    worker.start()
    try:
        assert started.wait(1)
        service.invalidate_invoice_detail_cache(summary.id)
        release.set()
        worker.join(1)

        assert not worker.is_alive()
        assert summary.id not in service._invoice_detail_cache  # noqa: SLF001
        service._fetch_invoice_detail(summary.id)  # noqa: SLF001
        assert client.invoice_fetch_calls == 2
        assert summary.id in service._invoice_detail_cache  # noqa: SLF001
    finally:
        release.set()
        worker.join(1)
