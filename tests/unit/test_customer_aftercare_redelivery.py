from __future__ import annotations

import datetime
from decimal import Decimal
import uuid
from unittest.mock import Mock

import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.repositories.customer_aftercare import (
    CustomerAftercareItemInput,
    CustomerAftercareRepository,
)
from xw_office.services.customer_aftercare.redelivery import (
    CustomerAftercareRedeliveryService,
)
from xw_office.core.config import AppConfig
from xw_office.services.customer_aftercare.service import CustomerAftercareService


def _repo() -> CustomerAftercareRepository:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return CustomerAftercareRepository(
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    )


def test_copilot_partial_redelivery_is_atomic_and_dispatches_once() -> None:
    repo = _repo()
    inputs = dict(message_key="a" * 64, order_id="order-1", order_number="00123",
                  customer_email="customer@example.test", address_lines=["Test", "Street 1", "1010 Vienna"],
                  item=CustomerAftercareItemInput(role="MISSING_TO_SEND", sku="DEMO", name="Heft",
                                                 quantity=2, source_item_id="line-1"), note="Missing copies")
    waiting = repo.create_copilot_redelivery(
        **{**inputs, "message_key": "b" * 64}, wait_for_next_order=True, wix_contact_id="wix-customer"
    )
    assert waiting.status == "WAITING" and waiting.wait_for_next_order and waiting.due_at is None
    assert waiting.wix_contact_id == "wix-customer"
    case = repo.create_copilot_redelivery(**inputs)
    assert case.status == "TRIGGERED" and not case.invoice_required
    assert repo.create_copilot_redelivery(**inputs).id == case.id
    assert len(repo.get_items(case.id)) == 1
    with pytest.raises(ValueError):
        repo.create_copilot_redelivery(**{**inputs, "note": "Different reason"})
    sendungen = Mock()
    service = CustomerAftercareService(repo, Mock(), Mock(), AppConfig(), sendungen=sendungen)
    with pytest.raises(ValueError, match="separaten Versand"):
        service.prepare_redelivery_dispatch(waiting.id)
    service.prepare_redelivery_dispatch(case.id)
    service.prepare_redelivery_dispatch(case.id)
    assert service.ensure_asap_dispatches() == 0
    sendungen.create_manual_case.assert_called_once()
    assert sendungen.create_manual_case.call_args.kwargs["products"][0].quantity == "2"
    assert repo.get_case(case.id).dispatch_id == f"nachlieferung-{case.id}"


def _waiting_case(repo: CustomerAftercareRepository, *, case_type: str = "MANUAL_REDELIVERY"):
    reservation = repo.create_invoice_case(
        invoice_id=str(uuid.uuid4()),
        invoice_number="RE-260001",
        order_number="21842",
        sevdesk_contact_id="contact-1",
        wix_contact_id="wix-contact-1",
        customer_email="kunde@example.test",
        address_lines=["Kunde", "Musterstraße 1", "8912 Admont"],
        items=[
            CustomerAftercareItemInput(
                role="MISSING_TO_SEND", sku="XW-1", name="Notenheft", quantity=1
            )
        ],
    )
    case = repo.confirm_classification(
        reservation.case.id,
        case_type=case_type,
        courtesy=True,
        customer_type="",
        wait_for_next_order=True,
        due_at=None,
        trigger_now=False,
    )
    assert case is not None
    return case


def _bind(repo, case):
    assert repo.try_transition_waiting_to_triggered(
        case.id, reason="NEW_ORDER", trigger_wix_order_number="21900", trigger_wix_order_id="next"
    )


def test_only_bound_order_can_claim() -> None:
    repo = _repo()
    case = _waiting_case(repo)
    inputs = dict(invoice_id="target", invoice_number="RE-260010", sevdesk_contact_id="contact-1",
                  wix_contact_id="wix-contact-1", wix_order_id="next", wix_order_number="21900")
    assert repo.claim_for_invoice(**inputs) == []
    _bind(repo, case)
    for change in ({"wix_order_id": "other"}, {"wix_order_number": "21901"}, {"wix_contact_id": "other"},
                   {"sevdesk_contact_id": "other"}):
        assert repo.claim_for_invoice(**{**inputs, **change}) == []
    assert [row.id for row in repo.claim_for_invoice(**inputs)] == [case.id]


def test_claim_is_atomic_and_retryable_after_release() -> None:
    repo = _repo()
    case = _waiting_case(repo)
    _bind(repo, case)

    first = repo.claim_for_invoice(
        invoice_id="target-1",
        invoice_number="RE-260002",
        wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1",
        wix_contact_id="wix-contact-1",
        customer_email="kunde@example.test",
    )
    assert [row.id for row in first] == [case.id]
    assert first[0].dispatch_status == "PRINTING"

    # A concurrent/repeated START must not claim the same printing case again.
    assert (
        repo.claim_for_invoice(
            invoice_id="target-1",
            invoice_number="RE-260002",
            wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1",
            wix_contact_id="wix-contact-1",
            customer_email="kunde@example.test",
        )
        == []
    )

    repo.release_invoice_claim_for_invoice("target-1")
    retry = repo.claim_for_invoice(
        invoice_id="target-1",
        invoice_number="RE-260002",
        wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1",
        wix_contact_id="wix-contact-1",
        customer_email="kunde@example.test",
    )
    assert [row.id for row in retry] == [case.id]


def test_confirmed_mail_case_is_eligible_for_redelivery_claim() -> None:
    repo = _repo()
    case = _waiting_case(repo, case_type="B2B_MISSING_ITEMS")
    _bind(repo, case)
    claimed = repo.claim_for_invoice(
        invoice_id="target-2",
        invoice_number="RE-260003",
        wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1", wix_contact_id="wix-contact-1",
    )
    assert [row.id for row in claimed] == [case.id]


def test_timed_snooze_is_respected_even_when_customer_has_new_invoice() -> None:
    repo = _repo()
    case = _waiting_case(repo)
    _bind(repo, case)
    now = datetime.datetime.now(datetime.timezone.utc)
    repo.snooze_case(
        case.id,
        mode="UNTIL_DATE",
        until=now + datetime.timedelta(days=2),
        reason="Kunde wartet",
    )

    assert (
        repo.claim_for_invoice(
            invoice_id="target-snoozed",
            invoice_number="RE-260010",
            wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1",
        )
        == []
    )

    assert repo.release_snoozes(now=now + datetime.timedelta(days=3))[0].id == case.id
    claimed = repo.claim_for_invoice(
        invoice_id="target-after-snooze",
        invoice_number="RE-260011",
        wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1", wix_contact_id="wix-contact-1",
    )
    assert [row.id for row in claimed] == [case.id]


def test_next_start_snooze_is_released_only_for_following_start() -> None:
    repo = _repo()
    case = _waiting_case(repo)
    _bind(repo, case)
    repo.snooze_case(case.id, mode="NEXT_START", reason="Dieser Lauf nicht")

    assert repo.claim_for_invoice(
        invoice_id="same-run",
        invoice_number="RE-260020",
        wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1", wix_contact_id="wix-contact-1",
    ) == []

    released = repo.release_snoozes(mode="NEXT_START")
    assert [row.id for row in released] == [case.id]
    claimed = repo.claim_for_invoice(
        invoice_id="next-run",
        invoice_number="RE-260021",
        wix_order_id="next", wix_order_number="21900",
        sevdesk_contact_id="contact-1", wix_contact_id="wix-contact-1",
    )
    assert [row.id for row in claimed] == [case.id]


def test_stable_id_conflict_does_not_fall_back_to_matching_email() -> None:
    repo = _repo()
    _waiting_case(repo)

    claimed = repo.claim_for_invoice(
        invoice_id="target-conflict",
        invoice_number="RE-260012",
        sevdesk_contact_id="different-contact",
        customer_email="kunde@example.test",
    )

    assert claimed == []


def test_historic_invoice_is_not_treated_as_next_order() -> None:
    repo = _repo()
    _waiting_case(repo)
    yesterday = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)).date()

    claimed = repo.claim_for_invoice(
        invoice_id="historic-target",
        invoice_number="RE-250001",
        invoice_date=yesterday.isoformat(),
        sevdesk_contact_id="contact-1",
    )

    assert claimed == []


def test_resolved_redelivery_does_not_prevent_a_later_case_for_same_invoice() -> None:
    repo = _repo()
    first = _waiting_case(repo)
    repo.mark_resolved(first.id)

    second = repo.create_invoice_case(
        invoice_id=first.source_invoice_id,
        invoice_number=first.source_invoice_number,
        sevdesk_contact_id="contact-1",
        items=[
            CustomerAftercareItemInput(
                role="MISSING_TO_SEND", sku="XW-2", name="Neue Nachlieferung", quantity=1
            )
        ],
    )

    assert second.state == "created"
    assert second.case.id != first.id


def test_redelivery_normalization_accepts_null_optional_json_objects() -> None:
    class FakeInvoiceClient:
        def fetch_invoice_positions(self, _invoice_id: str) -> list[dict[str, object]]:
            return [
                {
                    "id": "position-1",
                    "name": "Notenheft",
                    "sku": "XW-400",
                    "part": None,
                    "quantity": 2,
                    "price": "12.50",
                    "taxRate": None,
                }
            ]

    service = CustomerAftercareRedeliveryService(
        repo=None,
        invoices=FakeInvoiceClient(),  # type: ignore[arg-type]
        wix_orders=None,
    )

    items = service._invoice_items("invoice-1", "RE-1", "20842")  # noqa: SLF001

    assert len(items) == 1
    assert items[0].name == "Notenheft"
    assert items[0].sku == "XW-400"
    assert items[0].sevdesk_part_id == ""
    assert items[0].source_unit_price == Decimal("12.50")
    assert items[0].source_tax_rate is None
    assert CustomerAftercareRedeliveryService._invoice_email(  # noqa: SLF001
        {"contact": None, "email": "kunde@example.test"}
    ) == "kunde@example.test"
    assert CustomerAftercareRedeliveryService._invoice_address_lines(  # noqa: SLF001
        {"contact": None, "shippingAddress": None, "deliveryAddress": "Stiege 2"}
    ) == ["Stiege 2"]


def test_followup_print_checks_current_address_and_customer_before_output(tmp_path):
    import fitz

    from xw_office.services.invoice_processing.service import FulfillmentFlags, InvoiceProcessingService
    from xw_office.services.sevdesk.invoice_client import InvoiceSummary

    repo = _repo()
    case = _waiting_case(repo)
    _bind(repo, case)
    invoices, wix, settings = Mock(), Mock(), Mock()
    settings.get_value_json.return_value = None
    address = ["Kunde", "Musterstraße 1", "8912 Admont"]
    wix.search_exact_orders.return_value = [{
        "id": "next", "number": "21900", "status": "APPROVED", "buyerInfo": {"contactId": "wix-contact-1"}
    }]
    wix.best_address_lines_from_order.return_value = ["Kunde", "Andere Straße 1", "8912 Admont"]
    customer = CustomerAftercareService(repo, Mock(), Mock(), AppConfig())
    start = InvoiceProcessingService(AppConfig(), invoices, settings, wix, Mock(), customer_aftercare=customer)
    start._fetch_invoice_detail = Mock(return_value={"contact": {"id": "contact-1"}, "customerInternalNote": "PO | 21900"})
    start._invoice_printer = Mock()
    start._print_document_once = lambda _id, _operation, action: action()
    summary = InvoiceSummary(id="target", invoice_number="RE-260002", order_reference="21900")
    flags = FulfillmentFlags()
    with pytest.raises(RuntimeError, match="Lieferadresse"):
        start._run_aftercare_delivery_note_step(summary, flags)
    wix.best_address_lines_from_order.return_value = address
    invoices.contact_matches_wix.return_value = False
    with pytest.raises(RuntimeError, match="Kunden-ID"):
        start._run_aftercare_delivery_note_step(summary, flags)
    start._invoice_printer.print_pdf_bytes.assert_not_called()
    invoices.contact_matches_wix.return_value = True
    result = start._run_aftercare_delivery_note_step(summary, flags)
    assert result.pending_delivery_note["address_lines"] == address
    with fitz.open(stream=start._invoice_printer.print_pdf_bytes.call_args.args[0], filetype="pdf") as doc:
        note = doc[0].get_text()
    assert "Notenheft" in note and "Musterstraße 1" in note and "RE-260001" in note
    assert repo.get_case(case.id).status == "RESOLVED"
    start._run_aftercare_delivery_note_step(summary, result)
    start._invoice_printer.print_pdf_bytes.assert_called_once()
