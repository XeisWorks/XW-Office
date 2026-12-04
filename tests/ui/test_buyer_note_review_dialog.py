"""The START buyer-note decision dialog must preserve its execution meaning."""
from __future__ import annotations

from dataclasses import replace
from threading import Event

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QPushButton

from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.services.invoice_processing.buyer_notes import (
    BUYER_NOTE_ACK, BUYER_NOTE_DELIVERY_NOTE, BUYER_NOTE_SKIP,
    BuyerNoteCase, BuyerNoteProduct, BuyerNoteSource,
    OrderMailNotice,
)
from xw_office.ui.modules.rechnungen import buyer_note_review_dialog
from xw_office.ui.modules.rechnungen.buyer_note_review_dialog import BuyerNoteReviewDialog
from xw_office.ui.modules.rechnungen.buyer_note_delivery_dialog import BuyerNoteDeliveryDialog


class _Signal:
    def connect(self, _callback: object) -> None:
        pass


class _RunningWorker:
    def __init__(self, _job: object) -> None:
        self.job = _job
        self.running = True
        self.signals = type(
            "Signals", (), {"result": _Signal(), "error": _Signal(), "finished": _Signal()}
        )()

    def isRunning(self) -> bool:
        return self.running

    def start(self) -> None:
        pass


def _case(invoice_id: str) -> BuyerNoteCase:
    return BuyerNoteCase(
        invoice_id=invoice_id, invoice_number=f"RE-{invoice_id}", order_reference=invoice_id,
        customer_name="Kundin", sources=(BuyerNoteSource("wix_order", "Wix", "Bitte prüfen"),),
        physical_delivery=True, address_lines=("Kundin", "Hauptstraße 1"),
        products=(BuyerNoteProduct("2", "Trompete", "XW-1"),),
    )


def test_acknowledge_and_skip_complete_start_review(qtbot: object) -> None:
    dialog = BuyerNoteReviewDialog([_case("1"), _case("2")], allow_delivery_note=False)
    qtbot.addWidget(dialog)
    assert dialog._products.count() == 1  # noqa: SLF001
    assert dialog._products.item(0).text() == "2 × Trompete · XW-1"  # noqa: SLF001
    assert "Bitte prüfen" in dialog._note.toPlainText()  # noqa: SLF001
    dialog._ack.click()  # noqa: SLF001
    assert dialog._case_list.currentRow() == 1  # noqa: SLF001
    dialog._skip.click()  # noqa: SLF001
    assert dialog.result() == QDialog.DialogCode.Accepted
    selections = dialog.selections()
    assert selections["1"][1].action == BUYER_NOTE_ACK
    assert selections["2"][1].action == BUYER_NOTE_SKIP


def test_cancel_rejects_without_start_decision(qtbot: object) -> None:
    dialog = BuyerNoteReviewDialog([_case("1")], allow_delivery_note=False)
    qtbot.addWidget(dialog)
    dialog.reject()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.selections() == {}


def test_customer_mail_is_visible_only_in_the_internal_review_section(qtbot: object) -> None:
    case = replace(_case("1"), order_mail=(
        OrderMailNotice("match", 1, "<Bestellung>", preview="Interner Mailtext",
                        outlook_url="https://outlook.office.com/mail/deeplink/read/fixture"),
    ))
    dialog = BuyerNoteReviewDialog([case, _case("2")], allow_delivery_note=False)
    qtbot.addWidget(dialog)
    dialog.show()
    assert "<Bestellung>" in dialog._order_mail.toPlainText()  # noqa: SLF001
    assert "Original in Outlook öffnen" in dialog._order_mail.toPlainText()  # noqa: SLF001
    assert "Interner Mailtext" not in dialog._note.toPlainText()  # noqa: SLF001
    assert dialog._order_mail.isVisible()  # noqa: SLF001
    dialog._skip.click()  # noqa: SLF001
    assert not dialog._order_mail.isVisible()  # noqa: SLF001


def test_actions_share_one_row_with_cancel_before_done(qtbot: object) -> None:
    dialog = BuyerNoteReviewDialog([_case("1")], allow_delivery_note=False)
    qtbot.addWidget(dialog)
    row = dialog.layout().itemAt(dialog.layout().count() - 1).layout()
    assert isinstance(row, QHBoxLayout)
    buttons = [row.itemAt(index).widget() for index in range(row.count())]
    buttons = [button for button in buttons if isinstance(button, QPushButton)]
    assert [button.text() for button in buttons] == [
        "▤ LS", "✉ MAIL", "SEVDESK BEARBEITEN", "↷ SKIP", "⏸ ZURÜCKSTELLEN", "✕ CANCEL", "✓ ERLEDIGT",
    ]
    assert all(button.toolTip() for button in buttons)


def test_sevdesk_opens_the_selected_invoice_and_keeps_start_review_open(
    qtbot: object, monkeypatch: object,
) -> None:
    container = Container(AppConfig())
    object.__setattr__(container.config.sevdesk, "base_url", "https://tenant.example/api/v1/")
    mail = (OrderMailNotice("match", 1, "Bitte Rechnungsadresse korrigieren"),)
    draft = replace(_case("123"), invoice_number="RE-456", order_reference="789", sources=(), order_mail=mail)
    resume = replace(_case("987"), order_mail=mail, resume_only=True)
    dialog = BuyerNoteReviewDialog([draft, resume], allow_delivery_note=False, container=container)
    qtbot.addWidget(dialog)
    opened: list[str] = []

    def open_url(url: QUrl) -> bool:
        opened.append(url.toString())
        return True

    monkeypatch.setattr(buyer_note_review_dialog.QDesktopServices, "openUrl", open_url)
    dialog.show()
    dialog._address.setPlainText("Geprüfte Lieferadresse")  # noqa: SLF001
    assert dialog._sevdesk.text() == "SEVDESK BEARBEITEN"  # noqa: SLF001
    dialog._sevdesk.click()  # noqa: SLF001

    assert opened == ["https://tenant.example/fi/edit/type/RE/id/123"]
    assert dialog.isVisible()
    assert dialog._case_list.currentRow() == 0  # noqa: SLF001
    assert dialog._address.toPlainText() == "Geprüfte Lieferadresse"  # noqa: SLF001
    assert dialog.selections() == {}

    dialog._ack.click()  # noqa: SLF001
    assert dialog._sevdesk.text() == "IN SEVDESK ÖFFNEN"  # noqa: SLF001
    dialog._sevdesk.click()  # noqa: SLF001
    assert opened[-1] == "https://tenant.example/fi/detail/type/RE/id/987"
    assert set(dialog.selections()) == {"123"}
    dialog._ack.click()  # noqa: SLF001
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_sevdesk_browser_failure_keeps_the_case_pending(
    qtbot: object, monkeypatch: object,
) -> None:
    dialog = BuyerNoteReviewDialog(
        [_case("1")], allow_delivery_note=False, container=Container(AppConfig())
    )
    qtbot.addWidget(dialog)
    warnings: list[str] = []
    monkeypatch.setattr(buyer_note_review_dialog.QDesktopServices, "openUrl", lambda _url: False)
    monkeypatch.setattr(
        buyer_note_review_dialog.QMessageBox, "warning",
        lambda _parent, _title, message: warnings.append(message),
    )
    dialog.show()
    dialog._sevdesk.click()  # noqa: SLF001
    assert warnings == ["Die Rechnung konnte nicht in sevDesk geöffnet werden."]
    assert dialog.isVisible()
    assert dialog.selections() == {}


def test_delivery_preview_can_schedule_without_printing(qtbot: object) -> None:
    dialog = BuyerNoteDeliveryDialog(_case("1"), ("Kundin", "Hauptstraße 1"), "Geprüft", object())
    qtbot.addWidget(dialog)
    assert any("2 × Trompete" in editor.toPlainText()
               for editor in dialog.findChildren(QPlainTextEdit))
    dialog._schedule.click()  # noqa: SLF001
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.output == "schedule"
    assert dialog.manual_note == "Geprüft"


def test_scheduled_delivery_note_is_passed_to_start(qtbot: object, monkeypatch: object) -> None:
    class _Preview:
        output = "schedule"
        manual_note = "Geprüfter Hinweis"

        def __init__(self, *_args: object) -> None:
            pass

        def exec(self) -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(buyer_note_review_dialog, "BuyerNoteDeliveryDialog", _Preview)  # type: ignore[attr-defined]
    dialog = BuyerNoteReviewDialog([_case("1")], allow_delivery_note=True, container=object())
    qtbot.addWidget(dialog)
    dialog._delivery.click()  # noqa: SLF001
    selection = dialog.selections()["1"][1]
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert selection.action == BUYER_NOTE_DELIVERY_NOTE
    assert selection.manual_note == "Geprüfter Hinweis"


def test_delivery_dialog_reject_and_window_close_wait_for_worker_without_blocking(
    qtbot: object, monkeypatch: object
) -> None:
    monkeypatch.setattr(
        "xw_office.ui.modules.rechnungen.buyer_note_delivery_dialog.BackgroundWorker",
        _RunningWorker,
    )
    dialog = BuyerNoteDeliveryDialog(
        _case("1"), ("Kundin", "Hauptstraße 1"), "Vorhandener Text", object()
    )
    qtbot.addWidget(dialog)
    dialog.show()

    dialog._prepare("open")  # noqa: SLF001
    dialog.reject()
    assert dialog.isVisible()
    dialog.close()
    assert dialog.isVisible()
    assert "läuft noch" in dialog._status.text()  # noqa: SLF001

    dialog._worker.running = False  # type: ignore[union-attr]  # noqa: SLF001
    dialog._on_finished()  # noqa: SLF001
    dialog.close()
    assert not dialog.isVisible()


def test_buyer_note_review_window_close_waits_for_outlook_worker(
    qtbot: object, monkeypatch: object
) -> None:
    monkeypatch.setattr(buyer_note_review_dialog, "BackgroundWorker", _RunningWorker)
    case = replace(_case("1"), customer_email="customer@example.test")
    dialog = BuyerNoteReviewDialog([case], allow_delivery_note=False, container=object())
    qtbot.addWidget(dialog)
    dialog.show()

    dialog._open_customer_mail()  # noqa: SLF001
    dialog.reject()
    assert dialog.isVisible()
    dialog.close()
    assert dialog.isVisible()

    dialog._mail_worker.running = False  # type: ignore[union-attr]  # noqa: SLF001
    dialog._mail_finished()  # noqa: SLF001
    dialog.close()
    assert not dialog.isVisible()


def test_customer_reply_puts_original_note_after_outlook_signature(
    qtbot: object, monkeypatch: object
) -> None:
    monkeypatch.setattr(buyer_note_review_dialog, "BackgroundWorker", _RunningWorker)
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        buyer_note_review_dialog, "open_classic_outlook_draft",
        lambda **kwargs: calls.append(kwargs),
    )

    class _Container:
        def resolve(self, _service: object) -> object:
            return type("Secrets", (), {"get_secret": lambda _self, _name: "office@xeisworks.at"})()

    case = replace(_case("1"), customer_email="customer@example.test")
    dialog = BuyerNoteReviewDialog([case], allow_delivery_note=False, container=_Container())
    qtbot.addWidget(dialog)
    dialog._open_customer_mail()  # noqa: SLF001
    dialog._mail_worker.job()  # type: ignore[union-attr]  # noqa: SLF001

    assert calls[0]["to_email"] == "customer@example.test"
    assert "[Antwort hier eingeben]" in str(calls[0]["body"])
    assert "> Bitte prüfen" in str(calls[0]["body_after_signature"])
    assert "Ursprüngliche Käufernotiz" not in str(calls[0]["body"])


def test_order_mail_only_opens_reply_to_actual_sender_and_keeps_case_pending(
    qtbot: object, monkeypatch: object,
) -> None:
    monkeypatch.setattr(buyer_note_review_dialog, "BackgroundWorker", _RunningWorker)
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(buyer_note_review_dialog, "open_classic_outlook_draft", lambda **kwargs: calls.append(kwargs))

    class _Container:
        def resolve(self, _service: object) -> object:
            return type("Secrets", (), {"get_secret": lambda _self, _name: "office@example.test"})()

    mail = OrderMailNotice(
        "match", 1, "Re: Bestellung bestätigt (#12345)", sender="sender@example.test",
        preview="Kann ich die Ausgabe digital haben?\nDanke", note="Nur intern sichtbar",
    )
    case = replace(_case("1"), sources=(), order_mail=(mail,))
    dialog = BuyerNoteReviewDialog([case, _case("2")], allow_delivery_note=False, container=_Container())
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog._mail.isEnabled()
    dialog._address.setPlainText("Geprüfte Lieferadresse")
    dialog._mail.click()
    assert not dialog._mail.isEnabled()
    assert not dialog._ack.isEnabled()
    assert not dialog._case_list.isEnabled()
    dialog._mail_worker.job()
    assert calls[0]["to_email"] == "sender@example.test"
    assert calls[0]["sender_smtp"] == "office@example.test"
    assert calls[0]["subject"] == mail.subject
    assert "> Kann ich die Ausgabe digital haben?\n> Danke" in str(calls[0]["body_after_signature"])
    assert "Nur intern sichtbar" not in str(calls[0])

    dialog._mail_worker.running = False
    dialog._mail_finished()
    assert dialog._mail.isEnabled()
    assert dialog._ack.isEnabled()
    assert not dialog._delivery.isEnabled()
    assert dialog._address.toPlainText() == "Geprüfte Lieferadresse"
    assert dialog._case_list.currentRow() == 0
    assert dialog.selections() == {}
    dialog._case_list.setCurrentRow(1)
    assert not dialog._mail.isEnabled()


def test_multiple_order_mail_targets_can_be_selected_even_with_different_invoice_email(
    qtbot: object, monkeypatch: object,
) -> None:
    monkeypatch.setattr(buyer_note_review_dialog, "BackgroundWorker", _RunningWorker)
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(buyer_note_review_dialog, "open_classic_outlook_draft", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(
        buyer_note_review_dialog.QInputDialog, "getItem",
        lambda _parent, _title, _label, labels, *_args: (labels[1], True),
    )

    class _Container:
        def resolve(self, _service: object) -> object:
            return type("Secrets", (), {"get_secret": lambda _self, _name: "office@example.test"})()

    case = replace(_case("1"), customer_email="invoice@example.test", order_mail=(
        OrderMailNotice("first", 1, "AW: Alte Frage", sender="first@example.test"),
        OrderMailNotice("second", 1, "Neue Frage", sender="second@example.test", preview="Zweite Mail"),
    ))
    dialog = BuyerNoteReviewDialog([case], allow_delivery_note=False, container=_Container())
    qtbot.addWidget(dialog)
    dialog._mail.click()
    dialog._mail_worker.job()
    assert calls[0]["to_email"] == "second@example.test"
    assert calls[0]["subject"] == "Re: Neue Frage"
    assert "> Zweite Mail" in str(calls[0]["body_after_signature"])
    assert "Bitte prüfen" not in str(calls[0])


def test_order_mail_without_sender_opens_original_instead_of_guessing_recipient(
    qtbot: object, monkeypatch: object,
) -> None:
    url = "https://outlook.office.com/mail/deeplink/read/fixture"
    case = replace(_case("1"), sources=(), customer_email="invoice@example.test", order_mail=(
        OrderMailNotice("match", 1, "Kundenmail", outlook_url=url),
    ))
    opened: list[str] = []
    monkeypatch.setattr(buyer_note_review_dialog.QDesktopServices, "openUrl", lambda value: opened.append(value.toString()) or True)
    dialog = BuyerNoteReviewDialog([case], allow_delivery_note=False, container=object())
    qtbot.addWidget(dialog)
    assert dialog._mail.isEnabled()
    dialog._mail.click()
    assert opened == [url]
    assert dialog._mail_worker is None
    assert dialog.selections() == {}


def test_order_mail_without_reply_target_does_not_use_unrelated_invoice_address(qtbot: object) -> None:
    case = replace(_case("1"), sources=(), customer_email="invoice@example.test", order_mail=(
        OrderMailNotice("match", 1, "Kundenmail", sender="invalid", outlook_url="https://example.test/"),
    ))
    dialog = BuyerNoteReviewDialog([case], allow_delivery_note=False, container=object())
    qtbot.addWidget(dialog)
    assert not dialog._mail.isEnabled()


def test_defer_one_buyer_note_persists_hold_and_continues_with_next_case(
    qtbot: object, monkeypatch: object,
) -> None:
    calls: list[str] = []
    entered = Event()
    release = Event()

    class _Service:
        def get_start_hold(self, _invoice_id: str) -> None:
            return None

        def defer_invoice_from_start(self, invoice_id: str, _reason: str, **_kwargs: object) -> None:
            calls.append(invoice_id)
            entered.set()
            release.wait(timeout=2)

    class _Container:
        def resolve(self, _service: object) -> _Service:
            return _Service()

    class _HoldDialog:
        reason = "customer_question"
        note = "Kundenantwort offen"
        review_on = ""

        def __init__(self, **_kwargs: object) -> None:
            pass

        def exec(self) -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(buyer_note_review_dialog, "StartHoldDialog", _HoldDialog)  # type: ignore[attr-defined]
    dialog = BuyerNoteReviewDialog(
        [_case("1"), _case("2")], allow_delivery_note=False, container=_Container()
    )
    qtbot.addWidget(dialog)
    dialog._defer.click()  # noqa: SLF001
    qtbot.waitUntil(entered.is_set)
    assert not dialog._skip.isEnabled()  # noqa: SLF001
    release.set()
    qtbot.waitUntil(lambda: dialog._case_list.currentRow() == 1)  # noqa: SLF001
    assert calls == ["1"]
    assert dialog.selections()["1"][1].action == BUYER_NOTE_SKIP
    dialog._ack.click()  # noqa: SLF001
    assert dialog.result() == QDialog.DialogCode.Accepted
