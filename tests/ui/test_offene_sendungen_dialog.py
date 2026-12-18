from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from threading import Event
from time import sleep

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QSplitter, QTabWidget

from xw_office.core.config import AppConfig, PrintingSection
from xw_office.core.worker import BackgroundWorker
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.sendungen.service import (
    OffeneSendungenService,
    SendungCase,
    SendungExtraction,
    SendungPdfAttachment,
    SendungProductLine,
)
from xw_office.ui.modules.rechnungen.offene_sendungen_dialog import OffeneSendungenDialog


class _FakeSendungenService:
    def __init__(self) -> None:
        self._cases = [
            SendungCase(
                id="m1",
                received_at="2026-07-10T09:00:00Z",
                sender="kunde@example.test",
                subject="Bestellung 20868",
                snippet="Bitte senden",
                body="Versandadresse:\nMax Muster\nHauptstrasse 1\n1010 Wien\n1x Musikbuch Alpen",
                thread_id="conv-1",
                order_number="20868",
            )
        ]
        self.refresh_called = 0
        self.mark_done_calls: list[tuple[str, bool]] = []
        self.saved_manual: list[dict[str, object]] = []

    def open_count(self) -> int:
        return len(self._cases)

    def refresh_from_graph(self, *, lookback_days: int = 20, max_items: int = 150, allow_interactive_auth: bool = True) -> list[SendungCase]:
        del lookback_days, max_items, allow_interactive_auth
        self.refresh_called += 1
        return list(self._cases)

    def load_open_cases(self) -> list[SendungCase]:
        return list(self._cases)

    def extract_case_details(self, case_id: str, *, force: bool = False) -> SendungExtraction:
        del case_id, force
        return SendungExtraction(
            summary="Ein Musikbuch an Max Muster senden.",
            short_note="Viel Freude mit dem Musikbuch!",
            address_lines=["Max Muster", "Hauptstrasse 1", "1010 Wien"],
            products=[SendungProductLine(quantity="1", name="Musikbuch Alpen", sku="XW-42")],
            order_number="20868",
            source="openai",
        )

    def load_manual_fields(self, case_id: str) -> dict[str, object]:
        del case_id
        return {}

    def save_manual_fields(
        self,
        case_id: str,
        *,
        address_lines: list[str],
        products: list[SendungProductLine],
        manual_text: str = "",
        baseline: SendungExtraction | None = None,
    ) -> None:
        self.saved_manual.append(
            {
                "case_id": case_id,
                "address_lines": address_lines,
                "products": products,
                "manual_text": manual_text,
                "baseline": baseline,
            }
        )

    def mark_done(self, case_id: str, *, done: bool) -> None:
        self.mark_done_calls.append((case_id, done))
        if done:
            self._cases = []

    def generate_delivery_note_pdf(self, *_args: object, **_kwargs: object) -> Path:
        return Path(__file__).resolve()


class _FakeContainer:
    config = AppConfig(printing=PrintingSection(invoice_printer="Rechnungen"))

    def __init__(self, service: _FakeSendungenService) -> None:
        self._service = service

    def resolve(self, typ: object) -> object:
        if typ is OffeneSendungenService:
            return self._service
        if typ is PrintQueueService:
            return PrintQueueService()
        raise KeyError(str(typ))


class _SlowExtractionService(_FakeSendungenService):
    def extract_case_details(self, case_id: str, *, force: bool = False) -> SendungExtraction:
        # The dialog starts its silent Graph refresh after 600 ms.  A real
        # OpenAI/Wix extraction can easily outlast that refresh.
        sleep(0.8)
        return super().extract_case_details(case_id, force=force)


class _NewCaseService(_FakeSendungenService):
    def load_open_cases(self) -> list[SendungCase]:
        return list(self._cases) if self.refresh_called else []


def _wait_dialog_loaded(qtbot: object, dialog: OffeneSendungenDialog) -> None:
    qtbot.waitUntil(lambda: "Max Muster" in dialog._address.toPlainText(), timeout=3000)  # noqa: SLF001


def test_refresh_keeps_selection_changed_while_loading(qtbot: object) -> None:
    service = _FakeSendungenService()
    service._cases.append(replace(service._cases[0], id="m2", subject="Zweiter Fall"))
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)
    dialog._silent_refresh_timer.stop()  # noqa: SLF001
    dialog._list.setCurrentRow(1)  # noqa: SLF001
    qtbot.waitUntil(lambda: dialog._detail_worker is None, timeout=3000)  # noqa: SLF001

    # The refresh started with m1 selected, but m2 is selected when it completes.
    dialog._on_cases_loaded(  # noqa: SLF001
        dialog._load_seq, (service, list(service._cases), {}, {}),  # noqa: SLF001
        preserve=True, selected_id="m1",
    )

    assert dialog._current_case().id == "m2"  # noqa: SLF001
    assert dialog._list.currentRow() == 1  # noqa: SLF001


def test_dialog_constructor_does_not_refresh_graph_synchronously(qtbot: object) -> None:
    service = _FakeSendungenService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)

    assert service.refresh_called == 0


def test_service_resolution_for_initial_load_runs_off_ui_thread(qtbot: object) -> None:
    entered = Event()
    release = Event()
    service = _FakeSendungenService()

    class SlowContainer(_FakeContainer):
        def resolve(self, typ: object) -> object:
            if typ is OffeneSendungenService:
                entered.set()
                release.wait(2)
            return super().resolve(typ)

    dialog = OffeneSendungenDialog(SlowContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    heartbeats: list[bool] = []
    QTimer.singleShot(20, lambda: heartbeats.append(True))
    qtbot.waitUntil(entered.is_set, timeout=1000)
    qtbot.waitUntil(lambda: bool(heartbeats), timeout=1000)
    assert dialog._status.text() == "Lade offene Sendungen..."  # noqa: SLF001
    release.set()
    qtbot.waitUntil(
        lambda: dialog._status.text() == "1 offene Sendungen",
        timeout=2000,
    )


def test_dialog_has_separate_open_shipments_and_redelivery_tabs(qtbot: object) -> None:
    dialog = OffeneSendungenDialog(_FakeContainer(_FakeSendungenService()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)

    tabs = dialog.findChild(QTabWidget)

    assert tabs is not None
    assert [tabs.tabText(index) for index in range(tabs.count())] == [
        "OFFENE SENDUNGEN",
        "NACHLIEFERUNGEN",
    ]
    columns = dialog.findChild(QSplitter, "shipments_columns")
    assert columns is not None and columns.count() == 3
    assert columns.widget(0).maximumWidth() == 310


def test_dialog_loads_cases_and_prefills_shipping_fields(qtbot: object) -> None:
    service = _FakeSendungenService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)

    # The worker increments the fake before its result signal updates the UI.
    # Wait for the rendered completion state instead of racing that side effect.
    qtbot.waitUntil(
        lambda: service.refresh_called == 1 and dialog._status.text() == "1 offene Sendungen",  # noqa: SLF001
        timeout=3000,
    )
    assert dialog._status.text() == "1 offene Sendungen"  # noqa: SLF001
    assert "Ein Musikbuch" in dialog._summary.text()  # noqa: SLF001
    assert dialog._list.item(0).text() == "10.07. Max Muster"  # noqa: SLF001
    assert dialog._manual_text.toPlainText() == "Viel Freude mit dem Musikbuch!"  # noqa: SLF001
    assert dialog._cell_text(0, 1) == "Musikbuch Alpen"  # noqa: SLF001
    free_index = dialog._products_model.index(0, 4)  # noqa: SLF001
    return_index = dialog._products_model.index(0, 6)  # noqa: SLF001
    assert free_index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert return_index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked


def test_legacy_ai_summary_is_not_reused_as_delivery_note(qtbot: object) -> None:
    class LegacySummaryService(_FakeSendungenService):
        def load_manual_fields(self, _case_id: str) -> dict[str, object]:
            return {
                "manual_text": (
                    "Kunde: Max Muster\nProdukte: 1 x Musikbuch Alpen\n"
                    "Lieferanschrift: Max Muster, Hauptstrasse 1, 1010 Wien"
                )
            }

    dialog = OffeneSendungenDialog(_FakeContainer(LegacySummaryService()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)
    assert dialog._manual_text.toPlainText() == "Viel Freude mit dem Musikbuch!"  # noqa: SLF001


def test_old_cached_summary_is_replaced_after_reanalysis(qtbot: object) -> None:
    class MigratingService(OffeneSendungenService):
        def __init__(self) -> None:
            self._cases = _FakeSendungenService()._cases

        def load_open_cases(self) -> list[SendungCase]:
            return list(self._cases)

        def load_cached_recipient_names(self, _cases: list[SendungCase]) -> dict[str, str]:
            return {}

        def refresh_from_graph(self, **_kwargs: object) -> list[SendungCase]:
            return list(self._cases)

        def load_cached_summary(self, _case_id: str) -> str:
            return "Alte KI-Zusammenfassung"

        def extract_case_details(self, case_id: str, *, force: bool = False, on_thread_loaded=None) -> SendungExtraction:
            return _FakeSendungenService.extract_case_details(self, case_id, force=force)

        def load_manual_fields(self, _case_id: str) -> dict[str, object]:
            return {"manual_text": "Alte KI-Zusammenfassung"}

    dialog = OffeneSendungenDialog(_FakeContainer(MigratingService()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)
    assert dialog._manual_text.toPlainText() == "Viel Freude mit dem Musikbuch!"  # noqa: SLF001


def test_initial_detail_load_survives_silent_refresh(qtbot: object) -> None:
    service = _SlowExtractionService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)

    qtbot.waitUntil(lambda: service.refresh_called == 1, timeout=3000)
    qtbot.waitUntil(lambda: "Ein Musikbuch" in dialog._summary.text(), timeout=3000)  # noqa: SLF001
    assert "Quelle:" not in dialog._detail_status.text()  # noqa: SLF001


def test_cached_summary_is_visible_while_details_are_still_loading(qtbot: object) -> None:
    release = Event()

    class CachedService(_FakeSendungenService):
        def load_cached_summaries(self, _cases: list[SendungCase]) -> dict[str, str]:
            return {"m1": "Gespeicherte Versandaktion"}

        def extract_case_details(self, case_id: str, *, force: bool = False) -> SendungExtraction:
            release.wait(2)
            return super().extract_case_details(case_id, force=force)

    dialog = OffeneSendungenDialog(_FakeContainer(CachedService()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    try:
        qtbot.waitUntil(lambda: dialog._summary.text() == "Gespeicherte Versandaktion", timeout=2000)  # noqa: SLF001
    finally:
        release.set()


def test_new_case_appears_on_first_open_after_silent_refresh(qtbot: object) -> None:
    service = _NewCaseService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)

    qtbot.waitUntil(lambda: dialog._status.text() == "0 offene Sendungen", timeout=2000)  # noqa: SLF001
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=3000)  # noqa: SLF001
    _wait_dialog_loaded(qtbot, dialog)
    assert service.refresh_called == 1
    assert "Ein Musikbuch" in dialog._summary.text()  # noqa: SLF001


def test_dialog_uses_compact_case_label_and_mail_spacing(qtbot: object) -> None:
    service = _FakeSendungenService()
    service._cases[0] = replace(  # type: ignore[index]
        service._cases[0],
        thread_text="Erste Zeile\n\n\n\nZweite Zeile",
    )
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)

    assert dialog._list.item(0).text() == "10.07. Max Muster"  # noqa: SLF001
    assert dialog._thread.toPlainText() == "Erste Zeile\n\nZweite Zeile"  # noqa: SLF001
    assert dialog._btn_done.text() == "Erledigt"  # noqa: SLF001
    assert not dialog._btn_done.icon().isNull()  # noqa: SLF001


def test_flow_share_shows_only_sender_and_received_and_preserves_original_text(qtbot: object) -> None:
    service = _FakeSendungenService()
    original_text = "Super!\nBitte senden\n\n\nZusatzwunsch 👍"
    service._cases[0] = replace(  # type: ignore[index]
        service._cases[0],
        sender="XW-Flow Share",
        thread_text=original_text,
        source_type="xw_flow_share",
    )
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.show()
    _wait_dialog_loaded(qtbot, dialog)

    assert dialog._meta.text() == "Von: XW-Flow Share\nEmpfangen: 2026-07-10T09:00:00Z"  # noqa: SLF001
    assert dialog._thread.toPlainText() == original_text  # noqa: SLF001
    assert dialog._thread.height() >= dialog._thread.minimumHeight()  # noqa: SLF001
    longer_text = "\n".join(f"Zeile {line}" for line in range(30))
    dialog._thread.setPlainText(longer_text)  # noqa: SLF001
    assert dialog._thread.toPlainText() == longer_text  # noqa: SLF001
    qtbot.waitUntil(lambda: dialog._thread.verticalScrollBar().maximum() > 0)  # noqa: SLF001


def test_full_mail_arrives_before_extraction_finishes_and_ignores_stale_case(qtbot: object) -> None:
    release = Event()

    class ProgressService(OffeneSendungenService):
        def __init__(self) -> None:
            self._cases = _FakeSendungenService()._cases
            self.refresh_called = 0

        def load_open_cases(self) -> list[SendungCase]:
            return list(self._cases)

        def load_cached_recipient_names(self, _cases: list[SendungCase]) -> dict[str, str]:
            return {}

        def load_cached_summary(self, _case_id: str) -> str:
            return ""

        def refresh_from_graph(self, **_kwargs: object) -> list[SendungCase]:
            self.refresh_called += 1
            return list(self._cases)

        def load_manual_fields(self, _case_id: str) -> dict[str, object]:
            return {}

        def extract_case_details(self, case_id: str, *, force: bool = False, on_thread_loaded=None) -> SendungExtraction:
            on_thread_loaded("Vollständiger Mailtext")
            release.wait(2)
            return _FakeSendungenService.extract_case_details(self, case_id, force=force)

    dialog = OffeneSendungenDialog(_FakeContainer(ProgressService()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._thread.toPlainText() == "Vollständiger Mailtext", timeout=2000)  # noqa: SLF001
    seq = dialog._detail_seq  # noqa: SLF001
    dialog._on_thread_loaded(seq - 1, "m1", "Veralteter Text")  # noqa: SLF001
    assert dialog._thread.toPlainText() == "Vollständiger Mailtext"  # noqa: SLF001
    assert "Ein Musikbuch" not in dialog._summary.text()  # noqa: SLF001
    release.set()
    qtbot.waitUntil(lambda: "Ein Musikbuch" in dialog._summary.text(), timeout=3000)  # noqa: SLF001


def test_dialog_product_options_are_individually_editable(qtbot: object) -> None:
    service = _FakeSendungenService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)

    free_index = dialog._products_model.index(0, 4)  # noqa: SLF001
    price_index = dialog._products_model.index(0, 5)  # noqa: SLF001
    assert not bool(dialog._products_model.flags(price_index) & Qt.ItemFlag.ItemIsEditable)  # noqa: SLF001

    assert dialog._products_model.setData(free_index, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)  # noqa: SLF001
    assert bool(dialog._products_model.flags(price_index) & Qt.ItemFlag.ItemIsEditable)  # noqa: SLF001
    assert dialog._cell_text(0, 5) == "5,90"  # noqa: SLF001


def test_dialog_mark_done_saves_manual_fields_and_removes_case(qtbot: object) -> None:
    service = _FakeSendungenService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)

    dialog._manual_text.setPlainText("Bitte schnell senden")  # noqa: SLF001
    dialog._mark_done()  # noqa: SLF001

    qtbot.waitUntil(lambda: bool(service.mark_done_calls), timeout=2000)
    assert service.mark_done_calls == [("m1", True)]
    assert service.saved_manual[-1]["manual_text"] == "Bitte schnell senden"
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted, timeout=2000)
    assert dialog.open_count() == 0


def test_unknown_mark_done_payload_reloads_without_synchronous_count(qtbot: object, monkeypatch: object) -> None:
    service = _FakeSendungenService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)
    monkeypatch.setattr(service, "open_count", lambda: (_ for _ in ()).throw(AssertionError("sync read")))

    dialog._on_mark_done_finished(object())  # noqa: SLF001

    qtbot.waitUntil(lambda: dialog._status.text() == "1 offene Sendungen", timeout=2000)  # noqa: SLF001


def test_open_count_uses_loaded_cases(qtbot: object, monkeypatch: object) -> None:
    service = _FakeSendungenService()
    dialog = OffeneSendungenDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    _wait_dialog_loaded(qtbot, dialog)
    monkeypatch.setattr(service, "open_count", lambda: (_ for _ in ()).throw(AssertionError("sync read")))

    assert dialog.open_count() == 1


def test_dialog_stays_open_until_action_worker_finishes(qtbot: object, monkeypatch) -> None:
    dialog = OffeneSendungenDialog(_FakeContainer(_FakeSendungenService()))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    release = Event()
    worker = BackgroundWorker(lambda: release.wait(2))
    dialog._action_worker = worker  # noqa: SLF001
    worker.signals.finished.connect(
        lambda current=worker: dialog._finish_action(current, dialog._btn_done, "Erledigen")  # noqa: SLF001
    )
    wait_calls: list[bool] = []
    monkeypatch.setattr(BackgroundWorker, "wait", lambda *_args: wait_calls.append(True))
    worker.start()
    dialog.show()

    dialog.reject()
    dialog.close()

    assert dialog._closing is False  # noqa: SLF001
    assert dialog.isVisible()
    assert wait_calls == []
    release.set()
    qtbot.waitUntil(lambda: dialog._action_worker is None, timeout=2000)  # noqa: SLF001
    dialog.close()
    assert dialog._closing is True  # noqa: SLF001
    assert not dialog.isVisible()


def test_shipping_pdf_preview_and_external_viewer(qtbot, monkeypatch, tmp_path):
    import fitz
    from PySide6.QtGui import QDesktopServices

    path = tmp_path / "synthetic.pdf"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((30, 50), "Synthetic print object")
        pdf.save(path)

    class PdfService(_FakeSendungenService):
        def extract_case_details(self, case_id, *, force=False):
            return replace(super().extract_case_details(case_id, force=force),
                           pdf_attachments=(SendungPdfAttachment("pdf1", "Noten.pdf", 100),))

        def download_pdf_attachment(self, case_id, attachment):
            assert case_id == "m1" and attachment.id == "pdf1"
            return path

    dialog = OffeneSendungenDialog(_FakeContainer(PdfService()))
    qtbot.addWidget(dialog)
    dialog.show()
    _wait_dialog_loaded(qtbot, dialog)
    assert dialog._pdf_select.currentText() == "Noten.pdf"
    previewed = []
    opened = []
    monkeypatch.setattr(dialog, "_show_pdf_preview", lambda path, name: previewed.append((path, name)))
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    qtbot.mouseClick(dialog._btn_pdf_preview, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(previewed))
    qtbot.waitUntil(lambda: dialog._action_worker is None)
    qtbot.mouseClick(dialog._btn_pdf_open, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(opened))
    assert previewed == [(path, "Noten.pdf")]
    assert Path(opened[0]) == path
    qtbot.waitUntil(lambda: dialog._action_worker is None)


def test_pdf_preview_renders_and_closes_at_native_window_size(qtbot, qapp, tmp_path):
    import fitz
    from PySide6.QtPdfWidgets import QPdfView
    from xw_office.ui.theme import apply_app_theme

    path = tmp_path / "synthetic-preview.pdf"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((30, 50), "Synthetic print object")
        pdf.new_page().insert_text((30, 50), "Page 2")
        pdf.save(path)

    apply_app_theme(qapp, "dark_gold")
    dialog = OffeneSendungenDialog(_FakeContainer(_FakeSendungenService()))
    qtbot.addWidget(dialog)
    dialog.resize(1100, 700)
    dialog.show()
    _wait_dialog_loaded(qtbot, dialog)
    inspected = []

    def inspect_and_close():
        preview = qapp.activeModalWidget()
        if not isinstance(preview, QDialog) or preview is dialog:
            QTimer.singleShot(50, inspect_and_close)
            return
        view = preview.findChild(QPdfView)
        inspected.append((view.document().pageCount(), view.isVisible(), preview.width()))
        preview.accept()

    QTimer.singleShot(100, inspect_and_close)
    dialog._show_pdf_preview(path, "Langes synthetisches Druckdokument.pdf")
    assert inspected[0][0:2] == (2, True)
    assert inspected[0][2] >= 600
