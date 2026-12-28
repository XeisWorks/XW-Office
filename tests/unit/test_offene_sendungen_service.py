from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from xw_office.services.sendungen.service import (
    OffeneSendungenService,
    SendungCase,
    SendungExtraction,
    SendungProductLine,
    _SendungBusinessContext,
)
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.sendungen.xw_flow_client import FlowShippingEmailCase, FlowShipmentCase

from xw_office.services.customer_aftercare import fulfillment as aftercare_fulfillment
from xw_office.models.customer_aftercare import CustomerAftercareCase, CustomerAftercareItem


class _Repo:
    def __init__(self) -> None:
        # A test cache belongs to the dedicated shipping mailbox unless a
        # test explicitly exercises migration from the former shop@ queue.
        self.values: dict[str, str] = {
            "daily_business.offene_sendungen.source_mailbox": json.dumps("shipping@xeisworks.at")
        }

    def get_value_json(self, key: str) -> str | None:
        return self.values.get(key)

    def set_value_json(self, key: str, value: str) -> None:
        self.values[key] = value

    def mutate_value_json(self, key: str, mutator: Callable[[str | None], str]) -> str:
        value = mutator(self.get_value_json(key))
        self.set_value_json(key, value)
        return value


class _Secrets:
    def __init__(self) -> None:
        self.values = {
            "MS_GRAPH_TENANT_ID": "tenant",
            "MS_GRAPH_CLIENT_ID": "client",
            "MS_GRAPH_MAILBOX": "mailbox@example.test",
        }

    def get_secret(self, key: str) -> str:
        return self.values.get(key, "")


def test_prefetch_cancellation_skips_second_extraction(monkeypatch) -> None:
    from concurrent.futures import CancelledError
    from types import SimpleNamespace

    secrets = _Secrets()
    secrets.values["OPENAI_API_KEY"] = "synthetic-test-value"
    service = OffeneSendungenService(_Repo(), secrets)  # type: ignore[arg-type]
    calls = []
    monkeypatch.setattr(service, "load_open_cases", lambda: [SimpleNamespace(id="1"), SimpleNamespace(id="2")])
    monkeypatch.setattr(service, "_load_saved_extraction", lambda _: None)
    monkeypatch.setattr(service, "extract_case_details", lambda case_id: calls.append(case_id))

    def check_cancelled():
        if calls:
            raise CancelledError

    with pytest.raises(CancelledError):
        service.prefetch_open_case_details(limit=2, check_cancelled=check_cancelled)
    assert calls == ["1"]


def _message(
    msg_id: str,
    subject: str,
    preview: str = "",
    *,
    flag_status: str = "notFlagged",
    sender: str = "kunde@example.test",
) -> dict[str, Any]:
    return {
        "id": msg_id,
        "receivedDateTime": "2026-06-30T10:00:00Z",
        "subject": subject,
        "bodyPreview": preview,
        "body": {"content": preview, "contentType": "text"},
        "from": {"emailAddress": {"address": sender}},
        "conversationId": f"thread-{msg_id}",
        "flag": {"flagStatus": flag_status},
    }


def test_refresh_count_from_graph_silent_uses_cache_without_silent_token(monkeypatch) -> None:
    class _GraphClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def has_silent_token(self) -> bool:
            return False

        def list_inbox_messages(self, **_kwargs: object) -> list[dict[str, Any]]:
            raise AssertionError("silent refresh must not start Graph reads without silent token")

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases.raw_graph"] = json.dumps(
        [_message("m1", "Versand bitte an neue Adresse", "Bestellung 20868")]
    )

    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]

    assert service.refresh_count_from_graph_silent() == 1
    assert service.open_count() == 1


def test_refresh_count_from_graph_silent_uses_legacy_inbox_scope_and_outlook_flag(
    monkeypatch,
) -> None:
    class _GraphClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def has_silent_token(self) -> bool:
            return True

        def list_inbox_messages(self, **_kwargs: object) -> list[dict[str, Any]]:
            return [
                _message("m1", "Versand bitte prüfen", "Bestellung 20868"),
                _message("m2", "Normale Rückfrage", "ohne Lieferhinweis"),
                _message("m3", "Shipment vorbereiten", flag_status="complete"),
            ]

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    service = OffeneSendungenService(_Repo(), _Secrets())  # type: ignore[arg-type]

    assert service.refresh_count_from_graph_silent() == 2
    cases = service.load_open_cases()
    assert [case.id for case in cases] == ["m1", "m2"]


def test_refresh_loads_queue_metadata_and_fetches_selected_mail_body_on_demand(monkeypatch) -> None:
    calls: list[object] = []

    class _GraphClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def list_inbox_messages(self, **kwargs: object) -> list[dict[str, Any]]:
            calls.append(kwargs)
            message = _message("m1", "Bestellung 20868", "Bitte an neue Adresse senden")
            message.pop("body")
            return [message]

        def get_conversation_thread_text(self, *_args: object, **_kwargs: object) -> str:
            calls.append("thread")
            return ""

        def get_message_body(self, message_id: str) -> str:
            calls.append(message_id)
            return (
                "Versandadresse:\nMax Muster\nHauptstrasse 1\n1010 Wien\nAT\n\n2x Musikbuch Alpen"
            )

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    service = OffeneSendungenService(_Repo(), _Secrets())  # type: ignore[arg-type]
    service._secrets.values["OPENAI_API_KEY"] = ""  # noqa: SLF001

    service.refresh_from_graph()
    case = service.load_open_cases()[0]
    early_text: list[str] = []
    details = service.extract_case_details(
        case.id,
        on_thread_loaded=lambda text: (calls.append("body ready"), early_text.append(text)),
    )

    assert calls[0]["include_body"] is False  # type: ignore[index]
    assert case.body == ""
    assert calls[-3:] == ["m1", "body ready", "thread"]
    assert early_text == [
        "Versandadresse:\nMax Muster\nHauptstrasse 1\n1010 Wien\nAT\n\n2x Musikbuch Alpen"
    ]
    assert details.address_lines == ["Max Muster", "Hauptstrasse 1", "1010 Wien", "AT"]


def test_refresh_count_from_graph_silent_accepts_every_unresolved_shipping_mail(
    monkeypatch,
) -> None:
    class _GraphClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def has_silent_token(self) -> bool:
            return True

        def list_inbox_messages(self, **_kwargs: object) -> list[dict[str, Any]]:
            return [
                _message("m1", "Neue Bestellung 21029", sender="office@xeisworks.at"),
                _message("m2", "Your order was placed", sender="no-reply@mystore.wix.com"),
                _message("m3", "AW: Ihre Rechnung RE-262067", sender="office@xeisworks.at"),
                _message("m4", "Bereits erledigt", flag_status="complete"),
            ]

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    service = OffeneSendungenService(_Repo(), _Secrets())  # type: ignore[arg-type]

    assert service.refresh_count_from_graph_silent() == 3
    assert [case.id for case in service.load_open_cases()] == ["m1", "m2", "m3"]


def test_old_shop_mail_cache_is_not_shown_in_shipping_queue() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.source_mailbox"] = json.dumps("shop@xeisworks.at")
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "old-shop-mail",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "office@xeisworks.at",
                "subject": "Neue Bestellung 21029",
                "snippet": "",
                "body": "",
                "thread_id": "thread-old",
                "order_number": "21029",
            }
        ]
    )

    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]

    assert service.load_open_cases() == []


def test_refresh_merges_flow_cases_and_mirrors_open_shipping_mail_metadata(monkeypatch) -> None:
    class _GraphClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def has_silent_token(self) -> bool:
            return True

        def list_inbox_messages(self, **_kwargs: object) -> list[dict[str, Any]]:
            return [_message("synthetic-mail-id", "Synthetic Versandauftrag")]

        def mark_message_followup_complete(self, _message_id: str) -> None:
            pass

    class _FlowClient:
        def __init__(self) -> None:
            self.snapshot: list[FlowShippingEmailCase] | None = None

        def is_configured(self) -> bool:
            return True

        def fetch_open_cases(self) -> list[FlowShipmentCase]:
            return [
                FlowShipmentCase(
                    id="synthetic-flow-id",
                    title="Synthetic Share-Auftrag",
                    body_text="Bitte an Testadresse versenden.",
                    source_url="",
                    created_at="2026-10-05T09:15:00Z",
                )
            ]

        def sync_shipping_email_cases(self, cases: list[FlowShippingEmailCase]) -> None:
            self.snapshot = cases

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    flow = _FlowClient()
    service = OffeneSendungenService(_Repo(), _Secrets(), flow_shipments=flow)  # type: ignore[arg-type]

    cases = service.refresh_from_graph()

    assert {case.source_type for case in cases} == {"graph_mail", "xw_flow_share"}
    assert flow.snapshot is not None
    assert len(flow.snapshot) == 1
    assert flow.snapshot[0].external_id == "synthetic-mail-id"
    assert flow.snapshot[0].title == "Synthetic Versandauftrag"

    service.mark_done("synthetic-mail-id", done=True)

    assert flow.snapshot == []


def test_mark_done_sets_outlook_flag_before_local_done(monkeypatch) -> None:
    patched: list[str] = []

    class _GraphClient:
        def __init__(self, **kwargs: object) -> None:
            assert "Mail.ReadWrite" in kwargs["scopes"]  # type: ignore[operator]

        def mark_message_followup_complete(self, message_id: str) -> None:
            patched.append(message_id)

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "m1",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "kunde@example.test",
                "subject": "Versand Bestellung 20868",
                "snippet": "",
                "body": "",
                "thread_id": "thread-m1",
                "order_number": "20868",
            }
        ]
    )
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]

    service.mark_done("m1", done=True)

    assert patched == ["m1"]
    assert service.open_count() == 0


def test_mark_done_keeps_case_open_when_outlook_flag_fails(monkeypatch) -> None:
    class _GraphClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def mark_message_followup_complete(self, _message_id: str) -> None:
            raise RuntimeError("Graph PATCH failed")

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "m1",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "kunde@example.test",
                "subject": "Versand Bestellung 20868",
                "snippet": "",
                "body": "",
                "thread_id": "thread-m1",
                "order_number": "20868",
            }
        ]
    )
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="Graph PATCH failed"):
        service.mark_done("m1", done=True)

    assert service.open_count() == 1


def test_extract_case_details_fallback_reads_address_and_products() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "m1",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "kunde@example.test",
                "subject": "Bestellung 20868",
                "snippet": "",
                "body": (
                    "Versandadresse:\n"
                    "Max Muster\n"
                    "Hauptstrasse 1\n"
                    "1010 Wien\n"
                    "AT\n\n"
                    "2x Musikbuch Alpen\n"
                    "SKU: XW-42"
                ),
                "thread_id": "thread-m1",
                "order_number": "20868",
            }
        ]
    )
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]
    service._secrets.values["OPENAI_API_KEY"] = ""  # noqa: SLF001
    service._secrets.values["MS_GRAPH_TENANT_ID"] = ""  # noqa: SLF001

    details = service.extract_case_details("m1")

    assert details.address_lines == ["Max Muster", "Hauptstrasse 1", "1010 Wien", "AT"]
    assert details.products[0].quantity == "2"
    assert details.products[0].name == "Musikbuch Alpen"


def test_complaint_summary_is_not_described_as_a_new_order() -> None:
    summary = OffeneSendungenService._normalize_case_summary(  # noqa: SLF001
        "Fabian Taschler bestellt das Hochzeitsblech mit der Ergänzung der 3. Stimme.",
        "complaint",
        "Ich reklamiere eine fehlende Stimme meines Stimmensatzes und bitte um Nachsendung.",
    )

    assert summary.startswith("Reklamation:")
    assert "bestellt" not in summary.casefold()
    assert "reklamiert" in summary.casefold()

    historical = OffeneSendungenService._normalize_case_summary(  # noqa: SLF001
        "Bei der letzten Bestellung fehlten zwei Stimmen; bitte nachsenden.",
        "complaint",
        "Reklamation zu einer früheren Bestellung.",
    )
    assert "bei der letzten bestellung" in historical.casefold()
    assert "letzten reklamiert" not in historical


def test_restore_street_details_keeps_house_number_and_unit() -> None:
    repaired = OffeneSendungenService._restore_street_details(  # noqa: SLF001
        ["Marienbergstraße", "6263 Fügen", "AUSTRIA"],
        "Meine Adresse Marienbergstraße 8 Top 11 6263 Fügen .",
    )

    assert repaired == ["Marienbergstraße 8 Top 11", "6263 Fügen", "AUSTRIA"]

    partial = OffeneSendungenService._restore_street_details(  # noqa: SLF001
        ["Rafael Huber", "Marienbergstraße 8", "6263 Fügen", "AUSTRIA"],
        "Rafael Huber, Meine Adresse Marienbergstraße 8 Top 11 6263 Fügen.",
    )
    assert partial == [
        "Rafael Huber",
        "Marienbergstraße 8 Top 11",
        "6263 Fügen",
        "AUSTRIA",
    ]


def test_create_manual_case_is_idempotent_and_stores_manual_fields() -> None:
    repo = _Repo()
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]

    first = service.create_manual_case(
        case_id="lieferkorrektur-abc",
        subject="Lieferkorrektur 21842",
        note="Kostenlose Nachlieferung zu Bestellung 21842 — Lieferkorrektur, nicht verrechnen.",
        address_lines=["Max Muster", "Hauptstrasse 1", "1010 Wien"],
        products=[SendungProductLine(quantity="1", name="Notenheft B", sku="XW-2")],
    )
    again = service.create_manual_case(
        case_id="lieferkorrektur-abc", subject="anderer titel", note="anderer text"
    )

    assert first.id == again.id == "lieferkorrektur-abc"
    assert again.subject == "Lieferkorrektur 21842"  # first call wins, no overwrite
    manual = service.load_manual_fields("lieferkorrektur-abc")
    assert manual["address_lines"] == ["Max Muster", "Hauptstrasse 1", "1010 Wien"]
    assert manual["products"][0]["name"] == "Notenheft B"
    assert service.open_count() == 1


def test_refresh_from_graph_preserves_manual_cases(monkeypatch) -> None:
    class _GraphClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def has_silent_token(self) -> bool:
            return True

        def list_inbox_messages(self, **_kwargs: object) -> list[dict[str, Any]]:
            return [_message("m1", "Versand bitte prüfen", "Bestellung 20868")]

    monkeypatch.setattr("xw_office.services.sendungen.service.GraphMailClient", _GraphClient)
    repo = _Repo()
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]
    service.create_manual_case(
        case_id="lieferkorrektur-xyz", subject="Lieferkorrektur", note="note"
    )

    service.refresh_from_graph()

    cases = service.load_open_cases()
    assert {case.id for case in cases} == {"m1", "lieferkorrektur-xyz"}

    # Refreshing again must not duplicate the manual case.
    service.refresh_from_graph()
    assert [case.id for case in service.load_open_cases()].count("lieferkorrektur-xyz") == 1


def test_customer_aftercare_fulfillment_helpers_build_expected_note_and_lines() -> None:
    case = CustomerAftercareCase(case_type="B2B_MISSING_ITEMS", source_wix_order_number="21842")
    items = [
        CustomerAftercareItem(role="MISSING_TO_SEND", name="Notenheft B", sku="XW-2", quantity=1),
        CustomerAftercareItem(role="WRONG_DELIVERED", name="Notenheft A", sku="XW-1", quantity=2),
    ]

    note = aftercare_fulfillment.replacement_shipment_note(case)
    lines = aftercare_fulfillment.missing_items_as_product_lines(items)

    assert "Kostenlose Nachlieferung zu Bestellung 21842" in note
    assert "nicht verrechnen" in note
    assert len(lines) == 1
    assert lines[0].name == "Notenheft B"
    assert lines[0].free_delivery is True
    assert lines[0].no_return_required is True


def test_manual_fields_are_used_for_label_lines() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "m1",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "kunde@example.test",
                "subject": "Bestellung 20868",
                "snippet": "",
                "body": "alte adresse",
                "thread_id": "thread-m1",
                "order_number": "20868",
            }
        ]
    )
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]
    service._secrets.values["MS_GRAPH_TENANT_ID"] = ""  # noqa: SLF001
    case = service.load_open_cases()[0]

    service.save_manual_fields(
        "m1",
        address_lines=["Neue Person", "Neue Strasse 2", "8010 Graz"],
        products=[SendungProductLine(quantity="1", name="Buch")],
        manual_text="Bitte beilegen",
    )

    assert service.create_label_lines(case) == ["Neue Person", "Neue Strasse 2", "8010 Graz"]


def test_generate_delivery_note_pdf_contains_lieferschein_text(tmp_path, monkeypatch) -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "m1",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "kunde@example.test",
                "subject": "Bestellung 20868",
                "snippet": "",
                "body": "body",
                "thread_id": "thread-m1",
                "order_number": "20868",
                "invoice_number": "RE-262222",
            }
        ]
    )
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]
    service._secrets.values["MS_GRAPH_TENANT_ID"] = ""  # noqa: SLF001
    monkeypatch.setattr(service, "_repo_root", lambda: tmp_path)
    (tmp_path / "icons").mkdir()
    shutil.copyfile(
        Path(__file__).resolve().parents[2] / "icons" / "logo NEU.png",
        tmp_path / "icons" / "logo NEU.png",
    )

    path = service.generate_delivery_note_pdf(
        "m1",
        address_lines=["Max Muster", "Hauptstrasse 1", "1010 Wien"],
        products=[
            SendungProductLine(
                quantity="1",
                name="Musikbuch Alpen",
                sku="XW-42",
                note="Bitte stabil verpacken",
                free_delivery=False,
                delivery_price="5,90",
                no_return_required=False,
            ),
            *[
                SendungProductLine(quantity="1", name=f"Zusatzprodukt {index}")
                for index in range(1, 11)
            ],
        ],
        manual_text="Danke fuer die Bestellung.",
        summary="Kurzfassung",
    )

    import fitz

    with fitz.open(path) as doc:
        text = "\n".join(page.get_text() for page in doc)
        assert doc.page_count == 2
        images = doc[0].get_images(full=True)
        assert images and doc[0].get_image_rects(images[0][0])[0].width > 175
    assert "LIEFERSCHEIN" in text
    assert "Musikbuch Alpen" in text
    assert "Zusatzprodukt 10" in text
    assert "Bitte stabil verpacken" in text
    assert "Danke fuer die Bestellung." in text
    assert "Kurzfassung" not in text
    assert "Betreff:" not in text
    assert "Wix-Bestellung: 20868" in text
    assert "sevDesk-Rechnung: RE-262222" in text
    assert "XeisWorks" in text
    assert "Lieferkosten:" in text
    assert "5,90" in text
    assert "Rücksendung erforderlich" in text


def test_delivery_note_requires_address_and_named_product() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [{"id": "m1", "subject": "Versand", "sender": "kunde@example.test"}]
    )
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Lieferanschrift"):
        service.generate_delivery_note_pdf(
            "m1", address_lines=[], products=[SendungProductLine(name="Musikbuch")]
        )
    with pytest.raises(ValueError, match="Produkt"):
        service.generate_delivery_note_pdf(
            "m1", address_lines=["Max Muster", "Hauptstrasse 1", "1010 Wien"], products=[]
        )


def test_explicit_mail_shipping_address_is_preferred_over_wix_and_cached() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "m1",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "kunde@example.test",
                "subject": "Bestellung 20868",
                "snippet": "",
                "body": "Lieferadresse:\nFalsche Adresse\nAltweg 1\n1000 Altstadt",
                "thread_id": "thread-m1",
                "order_number": "20868",
            }
        ]
    )

    class _Wix:
        def __init__(self) -> None:
            self.calls = 0

        def resolve_latest_shipping_address(self, **kwargs: object) -> dict[str, object]:
            self.calls += 1
            assert kwargs["reference"] == "20868"
            return {
                "address_lines": ["Max Muster", "Neuweg 2", "1010 Wien", "Österreich"],
                "order_number": "20868",
                "source": "wix-order",
            }

    wix = _Wix()
    service = OffeneSendungenService(repo, _Secrets(), wix)  # type: ignore[arg-type]
    service._secrets.values["OPENAI_API_KEY"] = ""  # noqa: SLF001
    service._secrets.values["MS_GRAPH_TENANT_ID"] = ""  # noqa: SLF001

    first = service.extract_case_details("m1")
    second = service.extract_case_details("m1")

    assert first.address_lines[1] == "Altweg 1"
    assert second.address_lines == first.address_lines
    assert "wix-order" in first.source
    assert wix.calls == 1


def test_wix_shipping_address_fills_missing_mail_address() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [
            {
                "id": "m1",
                "received_at": "2026-06-30T10:00:00Z",
                "sender": "kunde@example.test",
                "subject": "Bestellung 20868",
                "snippet": "Bitte versenden, Adresse steht in der Bestellung.",
                "body": "Bitte für Max Muster versenden, Adresse steht in der Bestellung.",
                "thread_id": "thread-m1",
                "order_number": "20868",
            }
        ]
    )

    class _Wix:
        def resolve_latest_shipping_address(self, **kwargs: object) -> dict[str, object]:
            assert kwargs["reference"] == "20868"
            return {
                "address_lines": ["Max Muster", "Neuweg 2", "1010 Wien", "Österreich"],
                "order_number": "20868",
                "source": "wix-order",
            }

    service = OffeneSendungenService(repo, _Secrets(), _Wix())  # type: ignore[arg-type]
    service._secrets.values["OPENAI_API_KEY"] = ""  # noqa: SLF001
    service._secrets.values["MS_GRAPH_TENANT_ID"] = ""  # noqa: SLF001

    details = service.extract_case_details("m1")

    assert details.address_lines == ["Max Muster", "Neuweg 2", "1010 Wien", "Österreich"]
    assert details.order_number == "20868"
    assert "address-fallback" in details.source


def test_order_address_needs_matching_name_and_exact_order_number() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps(
        [{
            "id": "m1",
            "received_at": "2026-06-30T10:00:00Z",
            "sender": "office@example.test",
            "subject": "Wix-Bestellung 20868",
            "snippet": "Bitte für Anna Beispiel versenden.",
            "body": "Bitte für Anna Beispiel versenden.",
            "thread_id": "",
            "order_number": "20868",
        }]
    )

    class _Wix:
        def __init__(self, order_number: str) -> None:
            self.order_number = order_number

        def resolve_latest_shipping_address(self, **_kwargs: object) -> dict[str, object]:
            return {
                "address_lines": ["Max Muster", "Neuweg 2", "1010 Wien"],
                "order_number": self.order_number,
            }

        def resolve_order_summary(self, _order_number: str) -> dict[str, str]:
            return {"wix_customer_name": "Anna Beispiel", "wix_shipping_name": "Anna Beispiel"}

    for resolved_order in ("20868", "99999"):
        service = OffeneSendungenService(repo, _Secrets(), _Wix(resolved_order))  # type: ignore[arg-type]
        service._secrets.values["OPENAI_API_KEY"] = ""  # noqa: SLF001
        service._secrets.values["MS_GRAPH_TENANT_ID"] = ""  # noqa: SLF001
        details = service.extract_case_details("m1", force=True)
        assert details.address_lines == []
        assert "address-fallback" not in details.source
        assert details.confidence_notes


def test_sender_name_confirms_order_shipping_address() -> None:
    case = SendungCase(
        id="m1",
        received_at="",
        sender="kunde@example.test",
        sender_name="Max Muster",
        subject="Bestellung 20868",
        snippet="Bitte versenden",
        body="",
        thread_id="",
        order_number="20868",
    )
    assert OffeneSendungenService._name_matches_case(  # noqa: SLF001
        "Max Muster", case, "Bitte versenden"
    )
    assert not OffeneSendungenService._name_matches_case(  # noqa: SLF001
        "Anna Beispiel", case, "Bitte versenden"
    )
    assert OffeneSendungenService._name_matches_case(  # noqa: SLF001
        "Hans Stroeber", case, "Hallo Herr Stroeber, bitte versenden."
    )
    assert OffeneSendungenService._name_matches_case(  # noqa: SLF001
        "Thorsten Ströher", case, "Hallo Herr Stroeher, bitte versenden."
    )


def test_matching_sevdesk_and_wix_names_confirm_order_address() -> None:
    class _Invoices:
        def search_invoice_summaries(self, _query: str) -> tuple[list[InvoiceSummary], int]:
            return ([InvoiceSummary(
                id="99", invoiceNumber="RE-262363", contact_name="Max Muster",
                order_reference="20868",
            )], 20)

        def fetch_invoice_by_id(self, _invoice_id: str) -> dict[str, object]:
            return {"address": "Max Muster\nAltweg 1\n1010 Wien"}

        def fetch_invoice_positions(self, _invoice_id: str) -> list[dict[str, object]]:
            return []

    class _Wix:
        def resolve_latest_shipping_address(self, **_kwargs: object) -> dict[str, object]:
            return {
                "address_lines": ["Max Muster", "Neuweg 2", "1010 Wien"],
                "order_number": "20868",
            }

    service = OffeneSendungenService(
        _Repo(), _Secrets(), _Wix(), invoice_client=_Invoices()  # type: ignore[arg-type]
    )
    case = SendungCase(
        id="m1", received_at="", sender="office@example.test", subject="RE-262363",
        snippet="", body="", thread_id="", order_number="",
    )
    context = service._resolve_business_context(  # noqa: SLF001
        case, "Bitte an die Adresse aus der Bestellung senden."
    )
    assert context.address_lines == ("Max Muster", "Neuweg 2", "1010 Wien")


def test_stroeher_order_address_matches_umlaut_spelling_in_mail() -> None:
    class _Wix:
        def resolve_latest_shipping_address(self, **kwargs: object) -> dict[str, object]:
            assert kwargs["reference"] == "21694"
            return {
                "address_lines": ["Thorsten Ströher", "Hugo-Herrmann-Straße 15", "72766 Reutlingen", "DE"],
                "order_number": "21694",
            }

    service = OffeneSendungenService(_Repo(), _Secrets(), _Wix())  # type: ignore[arg-type]
    case = SendungCase(
        id="stroeher", received_at="", sender="office@xeisworks.at",
        subject="Kontakt hat eine neue Einreichung", snippet="", body="", thread_id="",
        order_number="93012",
    )
    context = service._resolve_business_context(  # noqa: SLF001
        case, "Hallo Herr Stroeher, zu Wix-Order-Nr.: 21694 bitte versenden."
    )
    assert context.order_number == "21694"
    assert context.address_lines[0] == "Thorsten Ströher"


def test_stroeher_email_finds_order_when_only_postal_code_is_in_mail() -> None:
    class _Wix:
        def resolve_latest_shipping_address(self, **kwargs: object) -> dict[str, object]:
            assert kwargs == {"reference": "", "email": "stroeher@example.test"}
            return {
                "address_lines": ["Thorsten Ströher", "Hugo-Herrmann-Straße 15", "72766 Reutlingen", "DE"],
                "order_number": "21694",
            }

    service = OffeneSendungenService(_Repo(), _Secrets(), _Wix())  # type: ignore[arg-type]
    case = SendungCase(
        id="stroeher", received_at="", sender="office@xeisworks.at",
        subject="Kontakt hat eine neue Einreichung", snippet="", body="", thread_id="",
        order_number="93012",
    )
    context = service._resolve_business_context(  # noqa: SLF001
        case, "Hallo Herr Stroeher, bitte an stroeher@example.test. PLZ: 93012."
    )
    assert context.order_number == "21694"
    assert context.address_lines[0] == "Thorsten Ströher"


def test_unsubstantiated_ai_address_is_replaced_by_resolved_order_address() -> None:
    service = OffeneSendungenService(_Repo(), _Secrets())  # type: ignore[arg-type]
    case = SendungCase(
        id="m1",
        received_at="",
        sender="kunde@example.test",
        subject="Versand RE-262363",
        snippet="",
        body="",
        thread_id="",
        order_number="",
    )
    extraction = SendungExtraction(
        summary="Bitte versenden.",
        address_lines=["Erfundene Person", "Fantasieweg 9", "99999 Nirgendwo"],
        products=[],
        case_type="shipment",
        source="openai",
        thread_text="Bitte an die in der Bestellung gespeicherte Adresse senden.",
    )
    context = _SendungBusinessContext(
        invoice_number="RE-262363",
        order_number="21343",
        customer_name="Franz Kronsteiner",
        address_lines=("Franz Kronsteiner", "Dorfstraße 1", "93012 Hagelstadt", "Deutschland"),
        source="sevdesk-invoice+wix-order",
    )

    result = service._apply_business_context(case, extraction, context)  # noqa: SLF001

    assert result.address_lines == list(context.address_lines)
    assert "address-fallback" in result.source


def test_stroeher_case_ignores_cached_and_manual_dilly_address() -> None:
    repo = _Repo()
    repo.values["daily_business.offene_sendungen.cases"] = json.dumps([{
        "id": "stroeher", "received_at": "2026-11-16T09:43:59Z",
        "sender": "office@xeisworks.at", "subject": "Kontakt hat eine neue Einreichung",
        "snippet": "Hallo Herr Stroeher, zu Wix-Order-Nr.: 21694",
        "body": "Hallo Herr Stroeher, zu Wix-Order-Nr.: 21694 bitte versenden.",
        "thread_id": "", "order_number": "21694",
    }])
    repo.values["daily_business.offene_sendungen.extractions"] = json.dumps({
        "stroeher": {
            "schema_version": 4,
            "summary": "Kunde: Thorsten Ströher | Bezug: Wix 21694",
            "customer_name": "Thorsten Ströher",
            "address_lines": ["Carsten Dilly", "Groß-Zimmerner Straße 12j", "64807 Dieburg"],
            "thread_text": "Hallo Herr Stroeher, zu Wix-Order-Nr.: 21694 bitte versenden.",
        },
    })
    repo.values["daily_business.offene_sendungen.manual"] = json.dumps({
        "stroeher": {"address_lines": ["Carsten Dilly", "Groß-Zimmerner Straße 12j",
                                       "64807 Dieburg"],
                     "products": [{"name": "Fremdes Produkt"}], "manual_text": "Fremde Notiz"},
    })

    class _Wix:
        def resolve_latest_shipping_address(self, **_kwargs: object) -> dict[str, object]:
            return {"address_lines": ["Thorsten Ströher", "Hugo-Herrmann-Straße 15",
                                      "72766 Reutlingen", "DE"], "order_number": "21694"}

    service = OffeneSendungenService(repo, _Secrets(), _Wix())  # type: ignore[arg-type]
    service._secrets.values["OPENAI_API_KEY"] = ""  # noqa: SLF001
    service._secrets.values["MS_GRAPH_TENANT_ID"] = ""  # noqa: SLF001
    names = service.load_cached_recipient_names(service.load_open_cases())
    assert names["stroeher"] == "Thorsten Ströher"
    assert service._load_saved_extraction("stroeher") is None  # noqa: SLF001

    details = service.extract_case_details("stroeher")
    assert details.address_lines[0] == "Thorsten Ströher"
    assert service.load_manual_fields("stroeher") == {}
    assert service.create_label_lines(service.load_open_cases()[0])[0] == "Thorsten Ströher"


def test_copied_shipment_fields_do_not_override_correct_analysis_or_pdf(
    tmp_path, monkeypatch
) -> None:
    import fitz

    repo = _Repo()
    prefix = "daily_business.offene_sendungen."
    repo.values[prefix + "cases"] = json.dumps([
        {"id": "replacement", "subject": "Bestellung 21694", "body": "Bitte Die Waldhütte senden."},
    ])
    service = OffeneSendungenService(repo, _Secrets())  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_repo_root", lambda: tmp_path)
    correct = SendungExtraction(
        summary="Die Waldhütte statt Glück auf senden.",
        products=[SendungProductLine(name="Die Waldhütte")],
        address_lines=["Max Muster", "Hauptstraße 1", "1010 Wien"],
        short_note="Die richtigen Noten werden kostenlos nachgesendet.",
        order_number="21694",
    )
    service._save_extraction("replacement", correct)  # noqa: SLF001
    copied = {
        "address_lines": correct.address_lines,
        "products": [{"name": 'CD "Well Done"', "sku": "XW-810", "quantity": "1"}],
        "manual_text": 'Die korrekte CD "Well Done" wird als Ersatz versendet.',
    }
    repo.values[prefix + "manual"] = json.dumps({
        "replacement": copied,
        "other-case": {**copied, "address_lines": ["Andere Person", "Nebenweg 1", "1010 Wien"]},
    })

    details = service.extract_case_details("replacement")
    manual = service.load_manual_fields("replacement")
    assert manual["address_lines"] == correct.address_lines
    assert "products" not in manual
    assert "manual_text" not in manual
    mirrored = service._flow_shipping_details(service.load_open_cases()[0])  # noqa: SLF001
    assert mirrored is not None
    assert mirrored["products"][0]["name"] == "Die Waldhütte"

    path = service.generate_delivery_note_pdf(
        "replacement",
        address_lines=manual["address_lines"],
        products=details.products,
        short_note=details.short_note,
        baseline=details,
    )
    with fitz.open(path) as doc:
        pdf_text = doc[0].get_text()
    assert "Die Waldhütte" in pdf_text
    assert correct.short_note in pdf_text
    assert "Well Done" not in pdf_text
    assert service.load_manual_fields("replacement") == {}
    assert service.load_manual_fields("other-case")["products"] == copied["products"]

    # Explicit edits stay in place when the generated fields are refreshed.
    service.save_manual_fields(
        "replacement",
        address_lines=details.address_lines,
        products=details.products,
        manual_text="",
        baseline=details,
    )
    service._save_extraction(  # noqa: SLF001
        "replacement", replace(details, products=[SendungProductLine(name="Die Waldhütte (Noten)")])
    )
    manual = service.load_manual_fields("replacement")
    assert manual["manual_text"] == ""
    assert "products" not in manual
    assert service.extract_case_details("replacement").products[0].name == "Die Waldhütte (Noten)"


def test_other_customer_address_in_mail_and_system_is_not_used() -> None:
    service = OffeneSendungenService(_Repo(), _Secrets())  # type: ignore[arg-type]
    case = SendungCase(
        id="stroeher", received_at="", sender="office@xeisworks.at",
        subject="Versand", snippet="", body="", thread_id="", order_number="21694",
    )
    extraction = SendungExtraction(
        summary="Kunde: Thorsten Ströher", customer_name="Thorsten Ströher",
        address_lines=["Carsten Dilly", "Groß-Zimmerner Straße 12j", "64807 Dieburg"],
        products=[], thread_text=(
            "Hallo Herr Stroeher, bitte senden. Frühere Adresse: Carsten Dilly, "
            "Groß-Zimmerner Straße 12j, 64807 Dieburg."
        ),
    )
    context = _SendungBusinessContext(
        customer_name="Carsten Dilly",
        address_lines=("Carsten Dilly", "Groß-Zimmerner Straße 12j", "64807 Dieburg"),
    )
    result = service._apply_business_context(case, extraction, context)  # noqa: SLF001
    assert result.customer_name == "Thorsten Ströher"
    assert result.address_lines == []
    assert any("anderen Kunden" in note for note in result.confidence_notes or [])


def test_outgoing_stroeher_salutation_rejects_dilly_wix_address_without_ai() -> None:
    class _Invoices:
        def search_invoice_summaries(self, _query: str) -> tuple[list[InvoiceSummary], int]:
            return ([InvoiceSummary(
                id="99", invoiceNumber="RE-262363", contact_name="Carsten Dilly",
                order_reference="21694",
            )], 20)

        def fetch_invoice_by_id(self, _invoice_id: str) -> dict[str, object]:
            return {"address": "Carsten Dilly\nAltweg 1\n64807 Dieburg"}

        def fetch_invoice_positions(self, _invoice_id: str) -> list[dict[str, object]]:
            return []

    class _Wix:
        def resolve_latest_shipping_address(self, **_kwargs: object) -> dict[str, object]:
            return {
                "address_lines": ["Carsten Dilly", "Groß-Zimmerner Straße 12j", "64807 Dieburg"],
                "order_number": "21694",
            }

    service = OffeneSendungenService(  # type: ignore[arg-type]
        _Repo(), _Secrets(), _Wix(), invoice_client=_Invoices()
    )
    case = SendungCase(
        id="stroeher", received_at="", sender="office@xeisworks.at",
        subject="Kontakt hat eine neue Einreichung", snippet="", body="", thread_id="",
        order_number="21694",
    )
    context = service._resolve_business_context(  # noqa: SLF001
        case, "Hallo Herr Stroeher, zu Wix-Order-Nr.: 21694 bitte versenden."
    )
    assert context.address_lines == ()
    assert context.customer_name == ""
    assert any("Anrede" in note for note in context.confidence_notes)


def test_reference_extraction_distinguishes_invoice_order_and_postal_code() -> None:
    text = (
        "Bei der letzten Bestellung (RE-262363) fehlten zwei Stimmen.\n"
        "Franz Kronsteiner\nDorfstraße 1\n93012 Hagelstadt\n"
    )

    assert OffeneSendungenService._extract_invoice_number(text) == "RE-262363"  # noqa: SLF001
    assert OffeneSendungenService._extract_order_number(text) == ""  # noqa: SLF001
    assert (
        OffeneSendungenService._extract_order_number("Wix-Order-Nr.: 21343")  # noqa: SLF001
        == "21343"
    )
    assert OffeneSendungenService._extract_order_number("93012") == ""  # noqa: SLF001


def test_shipping_context_discards_partial_invoice_when_positions_fail() -> None:
    class Invoices:
        def search_invoice_summaries(self, query):
            return [InvoiceSummary(id="99", invoiceNumber=query, contact_name="Test Kunde")], 100

        def fetch_invoice_by_id(self, invoice_id):
            return {"id": invoice_id, "address": "Test Kunde\nMusterweg 1\n12345 Musterstadt\nDE"}

        def fetch_invoice_positions(self, invoice_id):
            raise RuntimeError("positions unavailable")

    service = OffeneSendungenService(_Repo(), _Secrets(), invoice_client=Invoices())  # type: ignore[arg-type]
    case = SendungCase(
        id="demo", received_at="2026-10-14T06:22:18Z", sender="kunde@example.test",
        subject="RE-262363", snippet="", body="", thread_id="", order_number="", invoice_number="RE-262363",
    )
    context = service._resolve_business_context(case, "Test Kunde")
    assert not context.invoice_id
    assert not context.billing_address_lines
    assert not context.address_lines
    assert not context.products


def test_sevdesk_invoice_context_resolves_customer_order_address_and_exact_products() -> None:
    class _Invoices:
        def search_invoice_summaries(self, query: str) -> tuple[list[InvoiceSummary], int]:
            assert query == "RE-262363"
            return (
                [
                    InvoiceSummary(
                        id="99",
                        invoiceNumber="RE-262363",
                        contact_name="Franz Kronsteiner",
                        order_reference="21343",
                    )
                ],
                100,
            )

        def fetch_invoice_by_id(self, invoice_id: str) -> dict[str, object]:
            assert invoice_id == "99"
            return {"address": "Franz Kronsteiner\nDorfstraße 1\n93012 Hagelstadt\nDE"}

        def fetch_invoice_positions(self, invoice_id: str) -> list[dict[str, object]]:
            assert invoice_id == "99"
            return [
                {
                    "name": "ZST OW#1_2B-hoch",
                    "quantity": "1.00",
                    "part": {"partNumber": "XW-511.13-P"},
                },
                {
                    "name": "ZST T&G#1_2B-hoch",
                    "quantity": "1",
                    "part": {"partNumber": "XW-521.13-P"},
                },
                {"name": "Express-Versand", "quantity": "1"},
            ]

    service = OffeneSendungenService(
        _Repo(),
        _Secrets(),
        invoice_client=_Invoices(),  # type: ignore[arg-type]
    )
    case = SendungCase(
        id="kronsteiner",
        received_at="2026-10-14T06:22:18Z",
        sender="kunde@example.test",
        subject="WG: Kontakt hat eine neue Einreichung",
        snippet="",
        body="",
        thread_id="",
        order_number="",
        invoice_number="RE-262363",
    )

    context = service._resolve_business_context(  # noqa: SLF001
        case,
        "Bei der letzten Bestellung (RE-262363) von Franz Kronsteiner fehlten zwei Print-Versionen.",
    )

    assert context.customer_name == "Franz Kronsteiner"
    assert context.invoice_number == "RE-262363"
    assert context.order_number == "21343"
    assert context.address_lines[:3] == (
        "Franz Kronsteiner",
        "Dorfstraße 1",
        "93012 Hagelstadt",
    )
    assert [product.name for product in context.products] == [
        "ZST OW#1_2B-hoch",
        "ZST T&G#1_2B-hoch",
    ]

    mapped = service._normalize_products(  # noqa: SLF001
        [
            {
                "quantity": "1",
                "name": "Ohrwürmer 1, zweite Stimme",
                "sku": "",
                "note": "nachsenden",
                "source_product_index": 1,
            }
        ],
        authoritative_products=context.products,
    )
    assert mapped[0].name == "ZST OW#1_2B-hoch"
    assert mapped[0].sku == "XW-511.13-P"


def test_openai_extract_uses_strict_schema_and_authoritative_product_index(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {
                "output_text": json.dumps(
                    {
                        "case_type": "complaint",
                        "summary": "Reklamation: Zwei fehlende Stimmen nachsenden.",
                        "short_note": "Die fehlende Stimme liegt dieser Sendung bei.",
                        "customer_name": "Franz Kronsteiner",
                        "invoice_number": "RE-262363",
                        "order_number": "21343",
                        "address_lines": [],
                        "products": [
                            {
                                "quantity": "1",
                                "name": "freie Modellbezeichnung",
                                "sku": "",
                                "note": "kostenlos nachsenden",
                                "source_product_index": 2,
                            }
                        ],
                        "confidence_notes": [],
                    }
                )
            }

    class _HttpClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> _HttpClient:
            return self

        def __exit__(self, *_args: object) -> None:
            pass

        def post(self, _url: str, **kwargs: object) -> _Response:
            captured.update(kwargs)
            return _Response()

    monkeypatch.setattr("xw_office.services.sendungen.service.httpx.Client", _HttpClient)
    service = OffeneSendungenService(_Repo(), _Secrets())  # type: ignore[arg-type]
    case = SendungCase(
        id="m1",
        received_at="",
        sender="kunde@example.test",
        subject="Reklamation RE-262363",
        snippet="",
        body="",
        thread_id="",
        order_number="",
    )
    context = _SendungBusinessContext(
        invoice_number="RE-262363",
        order_number="21343",
        customer_name="Franz Kronsteiner",
        products=(
            SendungProductLine(name="ZST OW#1_2B-hoch", sku="XW-511.13-P"),
            SendungProductLine(name="ZST T&G#1_2B-hoch", sku="XW-521.13-P"),
        ),
    )

    extraction = service._openai_extract(  # noqa: SLF001
        case,
        "test-key",
        thread_text="Bitte fehlende Stimmen nachsenden.",
        context=context,
    )

    request = captured["json"]
    assert isinstance(request, dict)
    assert request["text"]["format"]["strict"] is True  # type: ignore[index]
    assert "short_note" in request["text"]["format"]["schema"]["required"]  # type: ignore[index]
    assert request["store"] is False
    assert "IMMER auf Deutsch" in request["input"][1]["content"]
    assert "zu druckende und zu versendende Objekt" in request["input"][1]["content"]
    assert extraction.short_note == "Die fehlende Stimme liegt dieser Sendung bei."
    assert extraction.products[0].name == "ZST T&G#1_2B-hoch"
    assert extraction.products[0].sku == "XW-521.13-P"

def test_unlabelled_compact_address_and_print_object_pdf(monkeypatch, tmp_path):
    import fitz
    mail = "Hallo,\n\nAnna Beispiel\n\nMusterweg 42, 4020 Linz\nÖsterreich\n\nBitte PDF ausdrucken und versenden."
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 50), "Lieferadresse: Andere Person, Fremdweg 9, 1010 Wien")
        raw = pdf.tobytes()

    downloads = []

    class Graph:
        def list_inbox_messages(self, **kwargs):
            return [{**_message("pdfmail", "Bitte drucken"), "hasAttachments": True}]
        def get_message_body(self, _id):
            return mail
        def get_conversation_thread_text(self, *_args, **_kwargs):
            return "Älterer Verlauf ohne Versandauftrag."
        def list_pdf_attachments(self, _id):
            return [{"id": "pdf1", "name": "Noten.pdf", "size": len(raw)}]
        def download_attachment_bytes(self, _id, _attachment_id):
            downloads.append(_attachment_id)
            return raw

    service = OffeneSendungenService(_Repo(), _Secrets())
    monkeypatch.setattr(service, "_graph_client", lambda **kwargs: Graph())
    service.refresh_from_graph()
    extraction = service.extract_case_details("pdfmail")
    assert extraction.address_lines == ["Anna Beispiel", "Musterweg 42", "4020 Linz", "Österreich"]
    assert extraction.pdf_attachments[0].name == "Noten.pdf"
    assert "PDF-Anhang vorhanden" in extraction.summary
    assert "Andere Person" not in extraction.thread_text
    assert service.extract_case_details("pdfmail").pdf_attachments == extraction.pdf_attachments
    assert downloads == []  # No PDF parsing for a pure print object.
    path = service.download_pdf_attachment("pdfmail", extraction.pdf_attachments[0])
    try:
        assert path.read_bytes() == raw
        assert downloads == ["pdf1"]
    finally:
        path.unlink()

    # A successful AI response with no address must not lose the explicit
    # current address, even when a product was already identified.
    service._secrets.values["OPENAI_API_KEY"] = "synthetic-test-key"
    def mocked_ai(case, _key, *, thread_text, context):
        assert "Noten.pdf" in thread_text
        assert "Andere Person" not in thread_text  # print object is not shipping instructions
        return SendungExtraction(
            summary="PDF ausdrucken und versenden.",
            address_lines=[],
            products=[SendungProductLine(name="Noten.pdf")],
            thread_text=thread_text,
            source="openai",
        )
    monkeypatch.setattr(service, "_openai_extract", mocked_ai)
    ai_extraction = service.extract_case_details("pdfmail", force=True)
    assert ai_extraction.address_lines == extraction.address_lines
    assert ai_extraction.summary.startswith("Versandaktion: PDF ausdrucken")
    assert ai_extraction.products[0].name == "Noten.pdf"
    # Customer-facing note must not overwrite the main information in Flow.
    service.save_manual_fields("pdfmail", address_lines=ai_extraction.address_lines,
                               products=ai_extraction.products, manual_text="Vielen Dank!",
                               baseline=ai_extraction)
    mirrored = service._flow_shipping_details(service.load_open_cases()[0])
    assert mirrored["summary"] == ai_extraction.summary
    assert mirrored["pdf_attachment_names"] == ["Noten.pdf"]


def test_copilot_reference_prefers_verified_order_over_mail_history() -> None:
    class _Wix:
        def resolve_latest_shipping_address(self, **kwargs: object) -> dict[str, object]:
            assert kwargs["reference"] == "22058"
            return {"address_lines": ["Testkunde GmbH", "Testweg 2", "1010 Wien"], "order_number": "22058"}

    service = OffeneSendungenService(_Repo(), _Secrets(), _Wix())  # type: ignore[arg-type]
    case = SendungCase(
        id="copilot", received_at="", sender="office@xeisworks.at",
        subject="[XWC:" + "a" * 32 + "] [WIX:22058][RE:] Bestellung #99999",
        snippet="", body="", thread_id="", order_number="99999",
    )
    context = service._resolve_business_context(  # noqa: SLF001
        case, "Hallo Herr Holl, bitte nachliefern. Alte Bestellung #99999 RE-123456."
    )
    assert context.order_number == "22058"
    assert context.invoice_number == ""
    assert context.address_lines == ("Testkunde GmbH", "Testweg 2", "1010 Wien")
    assert service._copilot_shipment_reference(case.subject, "external@example.test") is None  # noqa: SLF001


def test_copilot_refresh_publishes_references_before_enrichment_and_keeps_billing_separate(monkeypatch):
    from unittest.mock import Mock

    flow = Mock()
    flow.is_configured.return_value = True
    flow.fetch_open_cases.return_value = []
    invoices = Mock()
    invoices.search_invoice_summaries.return_value = ([
        InvoiceSummary(id="123", invoiceNumber="RE-123456", order_reference="22058", contact_name="Test Kunde")
    ], 30)
    invoices.fetch_invoice_by_id.return_value = {
        "invoiceNumber": "RE-123456", "address": "Test GmbH\nRechnungsweg 9\n1010 Wien",
    }
    invoices.fetch_invoice_positions.return_value = [{"name": "Bier-Polka", "quantity": 2}]
    wix = Mock()
    wix.resolve_latest_shipping_address.return_value = {
        "address_lines": ["Test Kunde", "Lieferweg 3", "4020 Linz"], "order_number": "22058",
    }
    service = OffeneSendungenService(_Repo(), _Secrets(), wix, flow, invoices)  # type: ignore[arg-type]
    subject = "[XWC:" + "a" * 32 + "] [WIX:22058][RE:RE-123456] Ersatz"
    message = _message("synthetic-id", subject, "Bitte nachliefern. Alte Bestellung #99999.",
                       sender="office@xeisworks.at")
    monkeypatch.setattr(service, "_fetch_graph_messages", lambda **kwargs: [message])
    monkeypatch.setattr(service, "_graph_client", lambda **kwargs: None)
    service.refresh_from_graph()
    snapshots = [call.args[0][0].details for call in flow.sync_shipping_email_cases.call_args_list]
    assert snapshots[0]["source"] == "copilot-pending"
    assert snapshots[0]["order_number"] == "22058" and snapshots[0]["invoice_number"] == "RE-123456"
    assert snapshots[-1]["invoice_id"] == "123"
    assert "Rechnungsweg 9" in snapshots[-1]["billing_address_lines"]
    assert "Lieferweg 3" in snapshots[-1]["address_lines"]
    assert snapshots[-1]["products"] == []
    service.refresh_from_graph()
    invoices.fetch_invoice_by_id.assert_called_once_with("123")


def test_wrong_delivery_reads_only_the_matching_copilot_shipment():
    from unittest.mock import Mock

    flow = Mock()
    service = OffeneSendungenService(_Repo(), _Secrets(), flow_shipments=flow)  # type: ignore[arg-type]
    subject = "[XWC:" + "a" * 32 + "] [WIX:22058][RE:RE-123456] Ersatz"
    case = service._to_case(_message("synthetic-id", subject, sender="office@xeisworks.at"))
    flow.read_copilot_shipment.return_value = {
        "order_number": "22058", "invoice_number": "RE-123456",
        "products": [{"name": "Bier-Polka", "quantity": "2", "sku": "DEMO-BIER"}],
    }
    selected = service.copilot_replacement_products(case, order_number="22058", invoice_number="RE-123456")
    assert len(selected) == 1 and selected[0].sku == "DEMO-BIER"
    flow.read_copilot_shipment.assert_called_once_with("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    assert not service.copilot_replacement_products(case, order_number="22058", invoice_number="RE-111111")
    external = service._to_case(_message("synthetic-id", subject, sender="buyer@example.test"))
    assert not service.copilot_replacement_products(external, order_number="22058", invoice_number="RE-123456")


def test_wrong_delivery_marker_requires_trusted_copilot_source():
    from dataclasses import replace

    subject = "[XWC:" + "a" * 32 + "] [WIX:22058][RE:RE-262995] [FALSCHLIEFERUNG] Bestellung"
    case = SendungCase("test", "", "office@xeisworks.at", subject, "", "", "", "22058")
    assert case.delivery_kind == "wrong_delivery"
    assert replace(case, sender="outside@example.test").delivery_kind == "delivery"
    assert replace(case, id="nachlieferung-1").delivery_kind == "redelivery"
