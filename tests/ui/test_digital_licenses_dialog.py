from __future__ import annotations

from threading import Event
from pathlib import Path
import pytest
from pytest import MonkeyPatch
from pytestqt.qtbot import QtBot

from PySide6.QtCore import QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QMessageBox
import pymupdf

from xw_office.services.digital_licenses import (
    DigitalLicenseCase,
    DigitalLicenseLine,
    DigitalLicenseService,
)
from xw_office.services.wix.client import WixOrdersClient
from xw_office.ui.modules.rechnungen.digital_licenses_dialog import DigitalLicensesDialog


class _FakeDigitalLicenseService:
    def __init__(self) -> None:
        self.case = DigitalLicenseCase(
            invoice_id="inv-1",
            invoice_number="RE-1",
            order_reference="12345",
            customer_name="Anna Example",
            customer_email="anna@example.test",
            lines=[],
            state="DRAFT_READY",
        )
        self.mark_done_calls = 0

    def list_open_cases(self, *, limit: int = 100, use_cache: bool = False) -> list[DigitalLicenseCase]:
        del limit, use_cache
        return [self.case] if self.case is not None else []

    def open_count(self, *, limit: int = 30, use_cache: bool = True) -> int:
        del limit, use_cache
        return 1 if self.case is not None else 0

    def mark_done(self, case: DigitalLicenseCase) -> None:
        assert case is self.case
        self.mark_done_calls += 1
        self.case = None


class _FakeContainer:
    def __init__(self, service: _FakeDigitalLicenseService) -> None:
        self._service = service

    def resolve(self, service_type: object) -> object:
        if service_type is DigitalLicenseService:
            return self._service
        raise KeyError(str(service_type))


def test_fulfilled_order_to_print_destination_allows_source_and_wix_review(
    qtbot: QtBot, monkeypatch: MonkeyPatch, tmp_path: Path,
) -> None:
    service = _FakeDigitalLicenseService()
    case = service.case
    case.state = "PENDING_DECISION"
    case.wix_already_fulfilled = True
    case.blocked_reason = "In Wix ist Druckversand aktiviert (DE). Bitte Bestellung manuell klären."
    source = tmp_path / "source.pdf"
    with pymupdf.open() as document:
        document.new_page()
        document.save(source)
    case.lines = [DigitalLicenseLine("XW-4516", "Mnoschil", 1, print_file_path=str(source))]
    url = "https://manage.wix.com/dashboard/synthetic-site/ecom-platform/order-details/synthetic-order"

    class Wix:
        def resolve_order_dashboard_url(self, reference: str) -> str:
            assert reference == case.order_reference
            return url

    class Container(_FakeContainer):
        def resolve(self, service_type: object) -> object:
            if service_type is WixOrdersClient:
                return Wix()
            return super().resolve(service_type)

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda value: opened.append(value.toString()) or True)
    dialog = DigitalLicensesDialog(Container(service), initial_cases=[case])
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog._btn_open_wix.isEnabled)
    assert "Druckversand aktiviert (DE)" in dialog._meta.text()
    assert "Wix-Status: Erfüllt" in dialog._meta.text()
    assert dialog._preview._title.text() == "Quell-PDF ohne Lizenzwasserzeichen"
    assert dialog._preview.page_count == 1
    assert not dialog._btn_prepare.isEnabled()
    assert not dialog._btn_done.isEnabled()
    dialog._btn_open_wix.click()
    qtbot.waitUntil(lambda: dialog._action_worker is None)
    assert opened == [url]
    assert not dialog._btn_prepare.isEnabled()
    assert not dialog._previewed


def test_service_resolution_for_initial_load_runs_off_ui_thread(qtbot: object) -> None:
    entered = Event()
    release = Event()
    service = _FakeDigitalLicenseService()

    class SlowContainer(_FakeContainer):
        def resolve(self, service_type: object) -> object:
            if service_type is DigitalLicenseService:
                entered.set()
                release.wait(2)
            return super().resolve(service_type)

    dialog = DigitalLicensesDialog(SlowContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    heartbeats: list[bool] = []
    QTimer.singleShot(20, lambda: heartbeats.append(True))
    qtbot.waitUntil(entered.is_set, timeout=1000)
    qtbot.waitUntil(lambda: bool(heartbeats), timeout=1000)
    assert dialog._status.text() == "Lade externe Bestellungen..."  # noqa: SLF001
    release.set()
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=1000)  # noqa: SLF001


def test_mark_done_closes_dialog_when_queue_is_empty(qtbot: object, monkeypatch) -> None:
    service = _FakeDigitalLicenseService()
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(dialog._btn_done.isEnabled, timeout=2000)  # noqa: SLF001

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    dialog._mark_selected_done()  # noqa: SLF001

    qtbot.waitUntil(lambda: service.mark_done_calls == 1, timeout=2000)
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted, timeout=2000)
    assert dialog.open_count() == 0


def test_unknown_draft_allows_explicit_outlook_readback(qtbot: QtBot, monkeypatch: MonkeyPatch) -> None:
    service = _FakeDigitalLicenseService()
    case = service.case
    case.state = "PENDING_DECISION"
    case.outlook_draft_uncertain = True
    calls = []

    def reconcile(selected: DigitalLicenseCase) -> dict[str, str]:
        calls.append(selected)
        selected.outlook_draft_uncertain = False
        return {"delivery_status": "draft", "entry_id": "existing-draft", "store_id": "store"}

    monkeypatch.setattr(service, "reconcile_outlook_draft", reconcile, raising=False)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    dialog = DigitalLicensesDialog(_FakeContainer(service), initial_cases=[case])
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog._btn_prepare.isEnabled)
    assert dialog._btn_prepare.text() == "Outlook-Entwurf prüfen"
    assert calls == []
    dialog._btn_prepare.click()
    qtbot.waitUntil(lambda: dialog._btn_done.isEnabled())
    assert calls == [case]
    assert case.outlook_entry_id == "existing-draft"


def test_dialog_stays_open_until_fulfillment_write_finishes(qtbot: QtBot, monkeypatch) -> None:
    service = _FakeDigitalLicenseService()
    entered, release = Event(), Event()
    mark_done = service.mark_done

    def blocked_mark_done(case: DigitalLicenseCase) -> None:
        entered.set()
        assert release.wait(3)
        mark_done(case)

    monkeypatch.setattr(service, "mark_done", blocked_mark_done)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=2000)  # noqa: SLF001
    try:
        dialog._mark_selected_done()  # noqa: SLF001
        qtbot.waitUntil(entered.is_set, timeout=2000)

        dialog.reject()
        dialog.close()
        assert dialog.isVisible()

        release.set()
        qtbot.waitUntil(
            lambda: dialog.result() == QDialog.DialogCode.Accepted,
            timeout=2000,
        )
    finally:
        release.set()

    assert service.mark_done_calls == 1
    assert dialog.open_count() == 0


def test_late_case_load_is_ignored_after_dialog_close(qtbot: QtBot) -> None:
    service = _FakeDigitalLicenseService()
    entered, release = Event(), Event()

    def blocked_list_open_cases(**_kwargs: object) -> list[DigitalLicenseCase]:
        entered.set()
        assert release.wait(3)
        return [service.case]

    service.list_open_cases = blocked_list_open_cases  # type: ignore[method-assign]
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    try:
        qtbot.waitUntil(entered.is_set, timeout=2000)
        dialog.reject()
        assert not dialog.isVisible()

        release.set()
        qtbot.waitUntil(lambda: dialog._load_worker is None, timeout=2000)  # noqa: SLF001
    finally:
        release.set()

    assert dialog._cases == []  # noqa: SLF001


def test_unknown_mark_done_payload_reloads_without_synchronous_count(
    qtbot: object, monkeypatch: MonkeyPatch
) -> None:
    service = _FakeDigitalLicenseService()
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=2000)  # noqa: SLF001


def test_open_count_uses_loaded_cases(qtbot: object, monkeypatch: MonkeyPatch) -> None:
    service = _FakeDigitalLicenseService()
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=2000)  # noqa: SLF001
    monkeypatch.setattr(
        service,
        "open_count",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("sync read")),
    )

    assert dialog.open_count() == 1
    monkeypatch.setattr(
        service,
        "open_count",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("sync read")),
    )

    dialog._on_mark_done_finished(object())  # noqa: SLF001

    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=2000)  # noqa: SLF001


def test_print_path_persistence_runs_in_worker_and_updates_captured_line(
    qtbot: QtBot, monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    from threading import Event

    service = _FakeDigitalLicenseService()
    line = DigitalLicenseLine(
        sku="SKU-1", name="Noten", quantity=1, missing_print_file=True
    )
    service.case.lines = [line]
    service.case.state = "PENDING_DECISION"
    path = tmp_path / "noten.pdf"
    path.write_bytes(b"%PDF-test")
    entered, release = Event(), Event()
    saved: list[tuple[str, str]] = []

    def save_print_path(sku: str, print_path: str) -> None:
        saved.append((sku, print_path))
        entered.set()
        assert release.wait(3)

    monkeypatch.setattr(service, "apply_print_path", save_print_path, raising=False)
    monkeypatch.setattr(
        "xw_office.ui.modules.rechnungen.digital_licenses_dialog.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(path), "PDF (*.pdf)"),
    )
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=2000)  # noqa: SLF001
    try:
        dialog._pick_missing_pdf()  # noqa: SLF001
        qtbot.waitUntil(entered.is_set, timeout=2000)
        assert dialog._draft_worker is not None  # noqa: SLF001
        assert dialog._draft_worker.isRunning()  # noqa: SLF001
        assert not dialog._list.isEnabled()  # noqa: SLF001
        assert line.missing_print_file
        release.set()
        qtbot.waitUntil(lambda: dialog._draft_worker is None, timeout=2000)  # noqa: SLF001
    finally:
        release.set()

    assert saved == [("SKU-1", str(path))]
    assert line.print_file_path == str(path)
    assert not line.missing_print_file


def test_print_path_file_check_runs_in_worker_without_blocking_ui(
    qtbot: QtBot, monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    from threading import Event
    from PySide6.QtCore import QTimer

    service = _FakeDigitalLicenseService()
    line = DigitalLicenseLine(
        sku="SKU-1", name="Noten", quantity=1, missing_print_file=True
    )
    service.case.lines = [line]
    service.case.state = "PENDING_DECISION"
    path = tmp_path / "noten.pdf"
    entered, release = Event(), Event()
    saved: list[tuple[str, str]] = []

    def save_print_path(sku: str, print_path: str) -> None:
        saved.append((sku, print_path))

    monkeypatch.setattr(service, "apply_print_path", save_print_path, raising=False)
    monkeypatch.setattr(
        "xw_office.ui.modules.rechnungen.digital_licenses_dialog.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(path), "PDF (*.pdf)"),
    )
    original_is_file = Path.is_file

    def blocked_is_file(candidate: Path) -> bool:
        if candidate == path:
            entered.set()
            assert release.wait(3)
            return True
        return original_is_file(candidate)

    monkeypatch.setattr(Path, "is_file", blocked_is_file)
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=2000)  # noqa: SLF001
    heartbeat: list[bool] = []
    timer = QTimer(dialog)
    timer.timeout.connect(lambda: heartbeat.append(True))
    timer.start(5)
    try:
        dialog._pick_missing_pdf()  # noqa: SLF001
        qtbot.waitUntil(entered.is_set, timeout=2000)
        qtbot.waitUntil(lambda: bool(heartbeat), timeout=1000)
        assert dialog._draft_worker is not None  # noqa: SLF001
        assert dialog._draft_worker.isRunning()  # noqa: SLF001
        assert saved == []
        assert line.missing_print_file
        release.set()
        qtbot.waitUntil(lambda: dialog._draft_worker is None, timeout=2000)  # noqa: SLF001
    finally:
        release.set()
        timer.stop()

    assert saved == [("SKU-1", str(path))]
    assert line.print_file_path == str(path)
    assert not line.missing_print_file


def test_missing_print_path_is_rejected_in_worker(
    qtbot: QtBot, monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    service = _FakeDigitalLicenseService()
    line = DigitalLicenseLine(
        sku="SKU-1", name="Noten", quantity=1, missing_print_file=True
    )
    service.case.lines = [line]
    service.case.state = "PENDING_DECISION"
    path = tmp_path / "missing.pdf"
    saved: list[tuple[str, str]] = []
    warnings: list[str] = []

    def save_print_path(sku: str, print_path: str) -> None:
        saved.append((sku, print_path))

    monkeypatch.setattr(service, "apply_print_path", save_print_path, raising=False)
    monkeypatch.setattr(
        "xw_office.ui.modules.rechnungen.digital_licenses_dialog.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(path), "PDF (*.pdf)"),
    )
    monkeypatch.setattr(
        "xw_office.ui.modules.rechnungen.digital_licenses_dialog.QMessageBox.warning",
        lambda _parent, _title, message: warnings.append(str(message)),
    )
    dialog = DigitalLicensesDialog(_FakeContainer(service))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._list.count() == 1, timeout=2000)  # noqa: SLF001

    dialog._pick_missing_pdf()  # noqa: SLF001
    qtbot.waitUntil(lambda: dialog._draft_worker is None, timeout=2000)  # noqa: SLF001

    assert saved == []
    assert warnings == ["Die ausgewaehlte Druck-PDF wurde nicht gefunden."]
    assert line.missing_print_file

def test_license_pipeline_keeps_original_customer_and_second_worker(
    qtbot: QtBot, monkeypatch: MonkeyPatch, tmp_path: Path,
) -> None:
    from threading import Event
    import fitz

    service = _FakeDigitalLicenseService()
    first = service.case
    first.state = 'PENDING_DECISION'
    first.lines = [DigitalLicenseLine('SKU-1', 'Noten', 1)]
    second = DigitalLicenseCase(
        invoice_id='inv-2', invoice_number='RE-2', order_reference='54321',
        customer_name='Other Customer', customer_email='other@example.test', lines=[],
    )
    monkeypatch.setattr(service, 'list_open_cases', lambda **kwargs: [first, second])
    prepare_entered, prepare_release = Event(), Event()
    draft_entered, draft_release = Event(), Event()
    prepared = tmp_path / 'customer-a.pdf'
    with fitz.open() as doc:
        doc.new_page()
        doc.save(prepared)
    prepare_calls, drafts = [], []

    def prepare(case: DigitalLicenseCase) -> list[Path]:
        prepare_calls.append(case)
        prepare_entered.set()
        assert prepare_release.wait(3)
        case.lines[0].output_path = str(prepared)
        return [prepared]

    def create(case: DigitalLicenseCase, files: list[Path]) -> None:
        drafts.append((case, files))
        draft_entered.set()
        assert draft_release.wait(3)

    monkeypatch.setattr(service, 'prepare_license_files', prepare, raising=False)
    monkeypatch.setattr(service, 'create_outlook_draft', create, raising=False)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: None)
    dialog = DigitalLicensesDialog(_FakeContainer(service))
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._list.count() == 2)
    try:
        dialog._prepare_selected()
        qtbot.waitUntil(prepare_entered.is_set)
        assert not dialog._list.isEnabled()
        # Programmatic selection changes must also preserve the captured case.
        dialog._list.setCurrentRow(1)
        prepare_release.set()
        qtbot.waitUntil(lambda: dialog._draft_worker is None)
        assert not drafts
        dialog._list.setCurrentRow(0)
        qtbot.waitUntil(dialog._btn_prepare.isEnabled)
        dialog._prepare_selected()
        qtbot.waitUntil(draft_entered.is_set)
        dialog._list.setCurrentRow(1)
        qtbot.wait(30)
        assert dialog._draft_worker is not None
        assert dialog._draft_worker.isRunning()
        assert not dialog._btn_prepare.isEnabled()
        dialog._prepare_selected()
        assert prepare_calls == [first]
        assert drafts == [(first, [prepared])]
    finally:
        prepare_release.set()
        draft_release.set()
        qtbot.waitUntil(lambda: dialog._draft_worker is None)
    assert first.state == 'DRAFT_READY'
    assert second.state == 'PENDING_DECISION'
    assert not dialog._btn_done.isEnabled()


@pytest.mark.parametrize(("from_start", "legacy"), [(True, False), (True, True), (False, True)])
def test_digital_popup_automatically_prepares_and_requires_each_pdf_preview(
    qtbot: QtBot, monkeypatch: MonkeyPatch, tmp_path: Path, from_start: bool, legacy: bool,
) -> None:
    import pymupdf
    service = _FakeDigitalLicenseService()
    case = service.case
    case.state = "PENDING_DECISION"
    case.wix_already_fulfilled = legacy
    case.legacy_delivery_approved = legacy
    case.lines = [DigitalLicenseLine("XW-1", "Piece One", 1),
                  DigitalLicenseLine("XW-010", "Piece Two", 1, case_specific_source=True)]
    files = []
    for index, line in enumerate(case.lines):
        path = tmp_path / f"license-{index}.pdf"
        with pymupdf.open() as document:
            document.new_page()
            document.new_page()
            document.save(path)
        line.output_path = str(path)
        files.append(path)
    calls = []
    drafts = []
    monkeypatch.setattr(service, "prepare_license_files", lambda selected: calls.append(selected) or files, raising=False)
    monkeypatch.setattr(service, "create_outlook_draft",
                        lambda selected, paths: drafts.append((selected, paths)) or
                        {"entry_id": "entry", "store_id": "store"}, raising=False)
    dialog = DigitalLicensesDialog(_FakeContainer(service), initial_cases=[case] if from_start else None)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: bool(calls) and dialog._draft_worker is None)
    assert calls == [case]
    assert ("Altfall für digitale Lieferung freigegeben" in dialog._meta.text()) == legacy
    assert dialog._preview.page_count == 2
    assert not dialog._btn_prepare.isEnabled()
    assert not dialog._btn_done.isEnabled()
    dialog._details.setCurrentRow(1)
    assert dialog._btn_prepare.isEnabled()
    dialog._preview._next.click()
    assert dialog._preview.page_number == 2
    dialog._btn_prepare.click()
    qtbot.waitUntil(lambda: case.state == "DRAFT_READY" and dialog._draft_worker is None)
    assert drafts == [(case, files)]
    assert dialog._btn_done.isEnabled()
    assert dialog._btn_done.text() == ("Mailversand bestätigen" if legacy else "Versand bestätigen · Wix abschließen")
    assert not dialog._btn_pick_missing.isEnabled()


def test_wix_failure_after_mail_confirmation_does_not_offer_resending(
    qtbot: QtBot, monkeypatch: MonkeyPatch,
) -> None:
    service = _FakeDigitalLicenseService()
    case = service.case
    attempts = []
    questions = []

    def mark_done(selected: DigitalLicenseCase) -> None:
        attempts.append(selected)
        if len(attempts) == 1:
            selected.state = "COMPLETING"
            raise RuntimeError("Wix unavailable")
        service.case = None

    monkeypatch.setattr(service, "mark_done", mark_done)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_k: None)
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *_a, **_k: questions.append(True) or QMessageBox.StandardButton.Yes)
    dialog = DigitalLicensesDialog(_FakeContainer(service))
    qtbot.addWidget(dialog)
    qtbot.waitUntil(dialog._btn_done.isEnabled)
    dialog._btn_done.click()
    qtbot.waitUntil(lambda: case.state == "COMPLETING" and dialog._action_worker is None)
    assert not dialog._btn_prepare.isEnabled()
    assert "Wix-Abschluss" in dialog._btn_done.text()
    dialog._btn_done.click()
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted)
    assert len(attempts) == 2
    assert len(questions) == 1
