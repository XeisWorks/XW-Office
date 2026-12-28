from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from xw_office.services.b2b_credit.prepayment import PrepaymentService, PrepaymentStore, references


class Settings:
    def __init__(self):
        self.values = {}

    def get_value_json(self, key):
        return self.values.get(key)

    def mutate_value_json(self, key, mutate):
        self.values[key] = mutate(self.values.get(key))
        return self.values[key]

    def advisory_lock(self, key):
        return nullcontext()


def make_case(store):
    store.set_policy("c1", "Firma", True)
    case = store.ensure_case("1", "c1", "w1", "12345", "2026-12-01", "120.00", "EUR")
    assert case["due_date"] == "2026-12-08"
    store.transition("1", "REVIEW_REQUIRED", "PREPARING")
    store.transition("1", "PREPARING", "AWAITING_PAYMENT", invoice_number="RE-261234")


def test_exact_reference_and_case_persistence():
    store = PrepaymentStore(Settings())
    make_case(store)
    assert references("Überweisung RE-261234", "RE-261234", "12345")
    assert not references("123456", "RE-261234", "12345")
    store.set_policy("c1", "Firma", False)
    assert store.snapshot()["cases"]["1"]["state"] == "AWAITING_PAYMENT"
    with pytest.raises(RuntimeError):
        store.transition("1", "REVIEW_REQUIRED", "PREPARING")


def test_confirm_real_transaction_and_readback():
    store = PrepaymentStore(Settings())
    make_case(store)
    invoices = Mock()
    invoices.get_prepayment_bank_account.return_value = {"currency": "EUR", "iban": "TEST-IBAN"}
    raw = {"status": "200", "invoiceNumber": "RE-261234", "sumGross": "120.00", "currency": "EUR"}
    invoices.fetch_invoice_by_id.side_effect = [raw, {**raw, "status": "1000"}]
    invoices.get_check_account_transaction_by_id.return_value = {"id": 9, "amount": "120", "status": "100", "checkAccount": {"id": 5}, "paymtPurpose": "RE-261234", "valueDate": "2026-12-04T00:00:00+01:00"}
    invoices.get_invoice_check_account_transactions.side_effect = [[], [{"id": 9}]]
    service = PrepaymentService(store, invoices, Mock())
    service.confirm_payment("1", 9, 5)
    assert store.snapshot()["cases"]["1"]["state"] == "PAID_READY"
    invoices.book_invoice_with_transaction.assert_called_once()


def test_incomplete_payment_does_not_book():
    store = PrepaymentStore(Settings())
    make_case(store)
    invoices = Mock()
    invoices.get_prepayment_bank_account.return_value = {"currency": "EUR", "iban": "TEST-IBAN"}
    invoices.fetch_invoice_by_id.return_value = {"status": "200", "invoiceNumber": "RE-261234", "sumGross": "120.00", "currency": "EUR"}
    invoices.get_check_account_transaction_by_id.return_value = {"id": 9, "amount": "20", "status": "100", "checkAccount": {"id": 5}}
    invoices.get_invoice_check_account_transactions.return_value = []
    with pytest.raises(RuntimeError):
        PrepaymentService(store, invoices, Mock()).confirm_payment("1", 9, 5)
    invoices.book_invoice_with_transaction.assert_not_called()


def test_discovery_only_flags_the_configured_contact():
    from xw_office.services.sevdesk.invoice_client import InvoiceSummary

    store = PrepaymentStore(Settings())
    store.set_policy("c1", "Firma", True, wix_contact_id="buyer1")
    invoices = Mock()
    invoices.get_prepayment_bank_account.return_value = {"currency": "EUR", "iban": "TEST-IBAN"}
    invoices.fetch_invoice_by_id.side_effect = [
        {"contact": {"id": "c1"}, "sumGross": "120", "currency": "EUR"},
        {"contact": {"id": "c2"}, "sumGross": "120", "currency": "EUR"},
    ]
    wix = Mock()
    wix.resolve_order.return_value = {"id": "w1", "createdDate": "2026-12-01T23:30:00Z", "buyerInfo": {"contactId": "buyer1"}, "paymentStatus": "NOT_PAID"}
    wix.fetch_order_payment_details.return_value = {"paymentStatus": "NOT_PAID"}
    service = PrepaymentService(store, invoices, wix)
    found = service.discover([InvoiceSummary(id="1", order_reference="12345"), InvoiceSummary(id="2", order_reference="12346")])
    assert list(found) == ["1"]
    assert found["1"]["due_date"] == "2026-12-09"
    assert found["1"]["customer"] == "Firma"
    wix.resolve_order.assert_called_once()


def test_already_booked_invoice_can_be_confirmed_without_second_booking():
    store = PrepaymentStore(Settings())
    make_case(store)
    invoices = Mock()
    invoices.get_prepayment_bank_account.return_value = {"currency": "EUR", "iban": "TEST-IBAN"}
    invoices.fetch_invoice_by_id.return_value = {"status": "1000", "invoiceNumber": "RE-261234", "sumGross": "120", "currency": "EUR"}
    invoices.get_invoice_check_account_transactions.return_value = [{"id": 9}]
    invoices.get_check_account_transaction_by_id.return_value = {"id": 9, "amount": "120", "status": "400", "checkAccount": {"id": 5}, "paymtPurpose": "SEPA"}
    service = PrepaymentService(store, invoices, Mock())
    service.confirm_payment("1", 9, 5)
    invoices.book_invoice_with_transaction.assert_not_called()
    assert store.snapshot()["cases"]["1"]["state"] == "PAID_READY"


def test_ambiguous_bank_transactions_remain_review_only():
    store = PrepaymentStore(Settings())
    make_case(store)
    invoices = Mock()
    invoices.get_prepayment_bank_account.return_value = {"currency": "EUR", "iban": "TEST-IBAN"}
    invoices.fetch_invoice_by_id.return_value = {"status": "200"}
    invoices.list_prepayment_transactions.return_value = [
        {"id": 9, "amount": "120", "paymtPurpose": "RE-261234"},
        {"id": 10, "amount": "120", "paymtPurpose": "Wix 12345"},
    ]
    candidates = PrepaymentService(store, invoices, Mock()).payment_candidates(5)
    assert len(candidates) == 2
    assert not any(row["unique"] for row in candidates)
    assert store.snapshot()["last_scan_at"]


def test_pending_row_is_decorated_and_not_start_selectable():
    from xw_office.services.invoice_processing.service import InvoiceProcessingService, FulfillmentFlags
    from xw_office.services.sevdesk.invoice_client import InvoiceSummary

    repo = Settings()
    store = PrepaymentStore(repo)
    make_case(store)
    service = object.__new__(InvoiceProcessingService)
    service._settings_repo = repo
    service.prepayment = PrepaymentService(store, Mock(), Mock())
    service._load_fulfillment_flags_map = lambda: {"1": FulfillmentFlags()}
    row, = service._rows_with_fulfillment([InvoiceSummary(id="1", invoiceNumber="RE-261234", status=200)])
    assert row["__prepayment__"] == "AWAITING_PAYMENT"
    assert row["sevDesk"].endswith("RE-261234")
    assert not row["__start_selectable__"]


def test_prepayment_send_only_finalizes_and_sends_once(monkeypatch):
    from dataclasses import replace
    from datetime import timedelta
    from xw_office.core.config import AppConfig
    from xw_office.services.b2b_credit.prepayment import vienna_today
    from xw_office.services.invoice_processing.service import InvoiceProcessingService

    repo = Settings()
    store = PrepaymentStore(repo)
    today = vienna_today()
    store.ensure_case("1", "c1", "w1", "12345", today.isoformat(), "120", "EUR")
    invoice = {"id": "1", "status": 100, "invoiceDate": today.isoformat(), "sumGross": "120", "currency": "EUR", "contact": {"id": "c1"}, "customerInternalNote": "12345"}
    checked = {**invoice, "paymentMethod": {"id": 77}, "timeToPay": 7}
    final = {**checked, "status": 200, "invoiceNumber": "RE-261234"}
    invoices = Mock()
    invoices.get_prepayment_bank_account.return_value = {"currency": "EUR", "iban": "TEST-IBAN"}
    invoices.fetch_invoice_by_id.side_effect = [invoice, invoice, invoice, checked, final]
    invoices.fetch_invoice_positions.return_value = [{"id": "p1", "quantity": 1, "price": "100", "taxRate": "20"}]
    wix = Mock()
    wix.resolve_order.return_value = {"id": "w1", "paymentStatus": "NOT_PAID"}
    wix.fetch_order_payment_details.return_value = {"paymentStatus": "NOT_PAID"}
    mail = Mock()
    config = AppConfig()
    config = replace(config, b2b_credit=replace(config.b2b_credit, prepayment_invoice_approved=True, prepayment_method_id=77, prepayment_bank_account_id=5))
    service = InvoiceProcessingService(config, invoices, repo, wix, mail, prepayment=PrepaymentService(store, invoices, wix))
    monkeypatch.setattr(service, "_resolve_customer_email", lambda *_: "test@example.invalid")
    monkeypatch.setattr(service, "load_invoice_work_context", lambda *_, **__: Mock(positions_loaded=True, positions=[]))
    monkeypatch.setattr(service, "_send_invoice_document_once", Mock())
    monkeypatch.setattr(service, "_build_invoice_attachment", Mock())
    _, recipient, body = service.prepare_prepayment("1")
    assert (today + timedelta(days=7)).isoformat() in body
    service.send_prepayment("1", recipient, body)
    assert store.snapshot()["cases"]["1"]["state"] == "AWAITING_PAYMENT"
    service._send_invoice_document_once.assert_called_once_with("1", send_type="VPDF")
    mail.send_mail.assert_called_once()
    assert service.read_fulfillment_flags("1").mail_sent
    with pytest.raises(RuntimeError):
        service.send_prepayment("1", recipient, body)
    mail.send_mail.assert_called_once()


def test_resume_excludes_blocked_prepayment_and_held_paid_case(monkeypatch):
    from datetime import datetime, timezone
    from xw_office.core.config import AppConfig
    from xw_office.services.invoice_processing.service import FulfillmentFlags, InvoiceProcessingService

    repo = Settings()
    store = PrepaymentStore(repo)
    make_case(store)
    service = InvoiceProcessingService(AppConfig(), Mock(), repo, prepayment=PrepaymentService(store, Mock(), Mock()))
    service.write_fulfillment_flags("1", FulfillmentFlags(last_run_iso=datetime.now(timezone.utc).isoformat()))
    read = Mock()
    monkeypatch.setattr(service, "_load_summary_by_id", read)
    assert service.load_start_resume_review_scope() == []
    store.transition("1", "AWAITING_PAYMENT", "PAID_READY", transaction_id=9)
    service.defer_invoice_from_start("1", "customer_question")
    assert service.load_start_resume_review_scope() == []
    read.assert_not_called()


def test_paid_pending_is_resumed_without_recent_fulfillment_flags(monkeypatch):
    from xw_office.core.config import AppConfig
    from xw_office.services.invoice_processing.service import InvoiceProcessingService
    from xw_office.services.sevdesk.invoice_client import InvoiceSummary

    repo = Settings()
    store = PrepaymentStore(repo)
    make_case(store)
    store.transition("1", "AWAITING_PAYMENT", "PAID_READY", transaction_id=9)
    invoices = Mock()
    service = InvoiceProcessingService(AppConfig(), invoices, repo, prepayment=PrepaymentService(store, invoices, Mock()))
    summary = InvoiceSummary(id="1", invoiceNumber="RE-261234", status=1000, order_reference="12345")
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _: summary)
    monkeypatch.setattr(service, "_prefetch_wix_order_context", lambda _: None)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _: "physical")
    monkeypatch.setattr(service, "_start_processing_priority", lambda *_a, **_kw: (0,))
    states, resumes, _, failures = service._prepare_start_resume(record_load_errors=False)
    assert failures == 0
    assert resumes == [(summary, "physical")]
    assert states["1"].mail_sent and states["1"].payment_booked


def test_unknown_mail_can_be_reconciled_only_after_explicit_evidence():
    from xw_office.core.config import AppConfig
    from xw_office.services.invoice_processing.service import InvoiceProcessingService

    repo = Settings()
    store = PrepaymentStore(repo)
    store.ensure_case("1", "c1", "w1", "12345", "2026-12-01", "120", "EUR")
    store.transition("1", "REVIEW_REQUIRED", "PREPARING")
    store.transition("1", "PREPARING", "SEND_UNKNOWN")
    invoices = Mock()
    invoices.fetch_invoice_by_id.return_value = {"status": 200, "invoiceNumber": "RE-261234", "sumGross": "120", "currency": "EUR"}
    service = InvoiceProcessingService(AppConfig(), invoices, repo, prepayment=PrepaymentService(store, invoices, Mock()))
    claim = service._operation_claims.acquire("1", "invoice_mail")
    service._operation_claims.finish(claim, "unknown")
    with pytest.raises(ValueError):
        service.reconcile_prepayment_mail("1", sent=True, evidence="Nachweis", no_active_processes=False)
    service.reconcile_prepayment_mail("1", sent=True, evidence="Postausgang kontrolliert", no_active_processes=True)
    assert store.snapshot()["cases"]["1"]["state"] == "AWAITING_PAYMENT"
    assert service.read_fulfillment_flags("1").mail_sent


@pytest.mark.parametrize("defer_label", [True, False])
def test_paid_case_full_resume_does_not_finalize_mail_or_book_again(monkeypatch, defer_label):
    from xw_office.core.config import AppConfig
    from xw_office.services.invoice_processing.service import InvoiceProcessingService
    from xw_office.services.sevdesk.invoice_client import InvoiceSummary

    repo = Settings()
    store = PrepaymentStore(repo)
    make_case(store)
    store.transition("1", "AWAITING_PAYMENT", "PAID_READY", transaction_id=9)
    invoices = Mock()
    invoices.fetch_invoice_by_id.return_value = {"status": 1000, "invoiceNumber": "RE-261234", "sumGross": "120", "currency": "EUR"}
    invoices.get_invoice_check_account_transactions.return_value = [{"id": 9}]
    service = InvoiceProcessingService(AppConfig(), invoices, repo, prepayment=PrepaymentService(store, invoices, Mock()))
    summary = InvoiceSummary(id="1", invoiceNumber="RE-261234", status=1000, order_reference="12345")
    monkeypatch.setattr(service, "_load_summary_by_id", lambda _: summary)
    monkeypatch.setattr(service, "_prefetch_wix_order_context", lambda _: None)
    monkeypatch.setattr(service, "_start_delivery_kind", lambda _: "physical")
    monkeypatch.setattr(service, "_start_processing_priority", lambda *_a, **_kw: (0,))
    monkeypatch.setattr(service, "_run_optional_aftercare_delivery_note_step", lambda _, flags: flags)
    monkeypatch.setattr(service, "_run_invoice_print_step", Mock(side_effect=lambda _, flags: service._next_flags(flags, invoice_printed=True)))
    monkeypatch.setattr(service, "_run_label_print_step_compat", Mock(side_effect=lambda _, flags: service._next_flags(flags, label_printed=True)))
    monkeypatch.setattr(service, "_run_product_step_compat", Mock(side_effect=lambda _, flags: service._next_flags(flags, wix_fulfilled=True, product_ready=True)))
    monkeypatch.setattr(service, "_run_payment_step", Mock(side_effect=AssertionError("payment repeated")))
    monkeypatch.setattr(service, "_run_mail_step", Mock(side_effect=AssertionError("mail repeated")))
    options = dict(should_abort=None, progress_callback=None, mail_recipient_override=None,
                   reviewed_resumes=[summary], selected_prepayment_ids=["1"])
    if defer_label:
        partial = service._resume_incomplete_fulfillment(**options, unavailable_print_roles=frozenset({"label"}))
        assert partial["successful"] == 0
        assert store.snapshot()["cases"]["1"]["state"] == "FULFILLING"
        service._run_label_print_step_compat.assert_not_called()
    result = service._resume_incomplete_fulfillment(**options)
    assert result["successful"] == 1
    assert store.snapshot()["cases"]["1"]["state"] == "COMPLETED"
    service._run_invoice_print_step.assert_called_once()
    service._run_label_print_step_compat.assert_called_once()
    service._run_product_step_compat.assert_called_once()
    invoices.send_invoice_document.assert_not_called()
    service._run_payment_step.assert_not_called()
    service._run_mail_step.assert_not_called()


def test_fully_paid_linked_installments_release_without_any_new_booking():
    store = PrepaymentStore(Settings())
    make_case(store)
    invoices = Mock()
    invoices.get_prepayment_bank_account.return_value = {"currency": "EUR", "iban": "TEST-IBAN"}
    invoices.fetch_invoice_by_id.return_value = {"status": "1000", "invoiceNumber": "RE-261234", "sumGross": "120", "currency": "EUR"}
    invoices.get_invoice_check_account_transactions.return_value = [{"id": 9}, {"id": 10}]
    rows = {9: {"id": 9, "amount": "50", "status": "400", "checkAccount": {"id": 5}}, 10: {"id": 10, "amount": "70", "status": "400", "checkAccount": {"id": 5}}}
    invoices.get_check_account_transaction_by_id.side_effect = lambda tx_id: rows[tx_id]
    invoices.list_prepayment_transactions.return_value = list(rows.values())
    service = PrepaymentService(store, invoices, Mock())
    candidate, = service.payment_candidates(5)
    assert candidate["exact"] and candidate["already_linked"] and candidate["unique"]
    service.confirm_linked_payments("1", [9, 10], 5)
    stored = store.snapshot()["cases"]["1"]
    assert stored["state"] == "PAID_READY"
    service.verify_paid_case(stored)
    invoices.book_invoice_with_transaction.assert_not_called()


def test_corrupt_policy_or_case_fails_closed():
    from xw_office.services.b2b_credit.prepayment import KEY
    from xw_office.services.sevdesk.invoice_client import InvoiceSummary

    repo = Settings()
    repo.values[KEY] = '{"policies":{"c1":{"required":"false"}},"cases":{}}'
    with pytest.raises(RuntimeError):
        PrepaymentService(PrepaymentStore(repo), Mock(), Mock()).discover([InvoiceSummary(id="1")])
    repo.values[KEY] = '{"policies":{},"cases":{"1":{"state":"not-a-state"}}}'
    with pytest.raises(RuntimeError):
        PrepaymentService(PrepaymentStore(repo), Mock(), Mock()).discover([InvoiceSummary(id="1")])
