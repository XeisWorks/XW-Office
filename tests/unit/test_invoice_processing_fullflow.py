"""Tests for invoice processing fullflow orchestration and persistence."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from xw_office.core.config import AppConfig
from xw_office.services.invoice_processing.buyer_notes import (
    BUYER_NOTE_ACK, BUYER_NOTE_SKIP, BuyerNoteCase, BuyerNoteReviewSelection, OrderMailNotice,
)
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.invoice_processing.service import FulfillmentFlags
from xw_office.services.sevdesk.invoice_client import InvoiceSummary


class _RepoStub:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get_value_json(self, key: str) -> str | None:
        return self.values.get(key)

    def set_value_json(self, key: str, value_json: str) -> None:
        self.values[key] = value_json


class _InvoiceClientStub:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def list_invoice_summaries(self, *, limit: int, offset: int, status: int | None = None):
        if offset > 0:
            return []
        if status != 100:
            return []
        return []


def test_fulfillment_flags_roundtrip_payload() -> None:
    flags = FulfillmentFlags(
        label_printed=True,
        invoice_printed=True,
        product_ready=False,
        mail_sent=True,
        wix_fulfilled=False,
        payment_applicable=True,
        payment_booked=False,
        last_run_iso="2026-04-04T08:00:00",
        last_error="",
    )
    payload = flags.as_row_payload()
    restored = FulfillmentFlags.from_payload(payload)
    assert restored.label_printed is True
    assert restored.mail_sent is True
    assert restored.payment_applicable is True
    assert restored.last_run_iso == "2026-04-04T08:00:00"


def test_write_and_read_fulfillment_flags() -> None:
    repo = _RepoStub()
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(), repo, None)
    flags = FulfillmentFlags(invoice_printed=True, last_run_iso="2026-04-04T09:00:00")

    service.write_fulfillment_flags("123", flags)
    loaded = service.read_fulfillment_flags("123")

    assert loaded.invoice_printed is True
    assert loaded.last_run_iso == "2026-04-04T09:00:00"
    stored = json.loads(repo.values["rechnungen.fulfillment_status"])
    assert "123" in stored


def test_recovery_rows_do_not_enter_new_start_history(monkeypatch) -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(), _RepoStub(), None)
    old = InvoiceSummary(id="old", contact_name="Alter Lauf")
    current = InvoiceSummary(id="new", contact_name="Neuer Lauf")
    monkeypatch.setattr(service, "_load_start_target_summaries", lambda **_kw: [current])
    monkeypatch.setattr(service, "filter_start_ready", lambda rows: rows)
    monkeypatch.setattr(service, "_resume_incomplete_fulfillment", lambda **_kw: {
        "processed": 1, "failures": 0, "successful": 1, "aborted": False,
        "run_summaries": [old], "blocked_mail_claim_ids": ["uncertain-mail"],
    })
    monkeypatch.setattr(service, "_prefetch_wix_order_context", lambda _rows: None)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _row: "physical")
    monkeypatch.setattr(service, "_start_processing_priority", lambda _row, **_kw: (0,))
    monkeypatch.setattr(service, "_run_start_fullflow_print_first", lambda **_kw: {
        "processed": 1, "failures": 0, "successful": 1, "aborted": False,
        "run_summaries": [current], "successful_invoice_ids": ["new"],
    })

    result = service.run_start_fullflow(full_mode=True)
    assert [row.id for row in result["run_summaries"]] == ["new"]
    assert [row.id for row in result["resumed_summaries"]] == ["old"]
    assert result["blocked_mail_claim_ids"] == ["uncertain-mail"]


@pytest.mark.parametrize("full_mode", [False, True])
def test_start_skip_survives_a_recreated_sevdesk_draft(monkeypatch, full_mode) -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(), _RepoStub(), None)
    original = InvoiceSummary(id="1", invoiceNumber="RE-262433", order_reference="21427", status=100)
    replacement = original.model_copy(update={"id": "2"})
    case = BuyerNoteCase("1", "RE-262433", "21427", "Kundin")
    monkeypatch.setattr(service, "_load_start_target_summaries", lambda **_kwargs: [original])
    monkeypatch.setattr(service, "_resolve_current_start_summary", lambda _row: replacement)
    monkeypatch.setattr(service, "_prefetch_wix_order_context", lambda _rows: None)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _row: "physical")
    monkeypatch.setattr(service, "_start_processing_priority", lambda _row, **_kwargs: (0,))
    attempted = []
    monkeypatch.setattr(service, "_repair_draft_products", lambda row: attempted.append(row.id))
    result = service.run_start_fullflow(
        full_mode=full_mode, invoice_ids=["1"],
        buyer_note_actions={"1": (case, BuyerNoteReviewSelection(BUYER_NOTE_SKIP))},
    )
    assert attempted == []
    assert result["skipped_invoice_ids"] == ["1"]


@pytest.mark.parametrize("full_mode", [False, True])
@pytest.mark.parametrize("changes", [{"id": "2"}, {"order_reference": "21428"}, {"status_code": 200}])
def test_start_rechecks_draft_identity_after_mail_review(monkeypatch, full_mode, changes) -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(), _RepoStub(), None)
    original = InvoiceSummary(id="1", invoiceNumber="RE-262433", order_reference="21427", status=100)
    monkeypatch.setattr(service, "_load_start_target_summaries", lambda **_kwargs: [original])
    monkeypatch.setattr(service, "_resolve_current_start_summary", lambda _row: original.model_copy(update=changes))
    monkeypatch.setattr(service, "_prefetch_wix_order_context", lambda _rows: None)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _row: "physical")
    monkeypatch.setattr(service, "_start_processing_priority", lambda _row, **_kwargs: (0,))
    attempted = []
    monkeypatch.setattr(service, "_repair_draft_products", lambda row: attempted.append(row.id))
    result = service.run_start_fullflow(
        full_mode=full_mode, invoice_ids=["1"], reviewed_drafts=(original,),
    )
    assert attempted == []
    assert result["changed_review_invoice_ids"] == ["1"]


def test_customer_mail_is_reviewed_before_resuming_finalized_order(monkeypatch) -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(), _RepoStub(), None)
    summary = InvoiceSummary(id="1", invoiceNumber="RE-262433", order_reference="21427", status=200)
    flags = FulfillmentFlags(
        invoice_printed=True, label_printed=True, mail_sent=True, wix_fulfilled=True,
        payment_applicable=True, last_run_iso=datetime.now(timezone.utc).isoformat(),
    )
    monkeypatch.setattr(service, "_load_fulfillment_flags_map", lambda: {summary.id: flags})
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _invoice_id: summary)
    monkeypatch.setattr(service, "_prefetch_wix_order_context", lambda _rows: None)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _row: "digital")
    monkeypatch.setattr(service, "_start_processing_priority", lambda _row, **_kwargs: (0,))
    monkeypatch.setattr(service, "_refresh_finalized_start_summary", lambda row: row)
    payments = []

    def book_payment(row, state):
        payments.append(row.id)
        return replace(state, payment_booked=True)

    monkeypatch.setattr(service, "_run_payment_step", book_payment)
    resuming = service.load_start_resume_review_scope()
    assert resuming == [summary]
    (case,) = service.load_buyer_note_cases(
        [], resuming=resuming,
        order_mail={"1": (OrderMailNotice("fixture", 1, "Bitte warten"),)},
    )
    assert case.resume_only

    result = service.run_start_fullflow(full_mode=True, reviewed_drafts=(), reviewed_resumes=())
    assert payments == []
    assert result["changed_review_invoice_ids"] == ["1"]

    result = service.run_start_fullflow(
        full_mode=True, reviewed_drafts=(), reviewed_resumes=resuming,
        buyer_note_actions={"1": (case, BuyerNoteReviewSelection(BUYER_NOTE_SKIP))},
    )
    assert payments == []
    assert result["successful_resume_ids"] == []

    result = service.run_start_fullflow(
        full_mode=True, reviewed_drafts=(), reviewed_resumes=resuming,
        buyer_note_actions={"1": (case, BuyerNoteReviewSelection(BUYER_NOTE_ACK))},
    )
    assert payments == ["1"]
    assert result["successful_resume_ids"] == ["1"]
    assert result["successful_invoice_ids"] == []


def test_start_refresh_preserves_embedded_contact_name(monkeypatch) -> None:
    service = InvoiceProcessingService(AppConfig(), _InvoiceClientStub(), _RepoStub(), None)
    service._invoices.fetch_invoice_by_id = lambda _invoice_id: {"id": "42", "status": 200}
    monkeypatch.setattr(service, "_apply_sensitive_country_flags", lambda _rows: None)
    monkeypatch.setattr(service, "_apply_unreleased_sku_flags", lambda _rows: None)
    original = InvoiceSummary(id="42", contact_name="Anna Versand", invoiceDate="2026-11-17")

    refreshed = service._resolve_current_start_summary(original)
    finalized = service._refresh_finalized_start_summary(refreshed)
    assert finalized.contact_name == "Anna Versand"
    assert finalized.invoice_date == "2026-11-17"


def test_exact_invoice_load_resolves_name_from_contact_id(monkeypatch) -> None:
    invoice_client = _InvoiceClientStub()
    invoice_client.fetch_invoice_by_id = lambda _invoice_id: {
        "id": "42", "contact": {"id": "7"}, "invoiceDate": "2026-11-17",
    }
    invoice_client.fetch_contact_name = lambda contact_id: (
        "Muster GmbH | Anna Muster" if contact_id == "7" else ""
    )
    service = InvoiceProcessingService(AppConfig(), invoice_client, _RepoStub(), None)
    monkeypatch.setattr(service, "_apply_sensitive_country_flags", lambda _rows: None)
    monkeypatch.setattr(service, "_apply_unreleased_sku_flags", lambda _rows: None)
    assert service.load_invoice_summary_by_id("42").contact_name == "Muster GmbH | Anna Muster"
