from __future__ import annotations

from datetime import datetime, timezone
from threading import Event

import pytest

from PySide6.QtCore import QTimer, Qt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.models.base import Base
from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.repositories.plc_shipment import PlcParcelEvidence, PlcShipmentRepository
from xw_office.ui.modules.rechnungen.plc_evidence_dialog import PlcEvidenceDialog


def test_evidence_dialog_confirms_scanned_code_for_specific_package(qtbot: object) -> None:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    repo = PlcShipmentRepository(sessionmaker(bind=engine, expire_on_commit=False))
    key = "3" * 64
    repo.reserve(
        request_key=key, invoice_id="invoice-5", reference="20860",
        invoice_number="RE-5", mode="TEST", transport="webservice",
        product_code="10", country_iso2="AT",
        parcel_snapshots=(
            {"reference": "20860-P1", "weight_kg": "0.5", "contents": [
                {"quantity": 2, "name": "Alpenmarsch", "sku": "XW-400"}
            ]},
            {"reference": "20860-P2", "weight_kg": "0.5", "contents": [
                {"quantity": 1, "name": "Bergklang", "sku": "XW-401"}
            ]},
        ),
    )
    repo.mark_created(key, tracking_codes=("CODE-1", "CODE-2"), label_sha256="4" * 64)
    dialog = PlcEvidenceDialog(repo, invoice_id="invoice-5")
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: "Alpenmarsch" in dialog._details.toPlainText(), timeout=3000)  # noqa: SLF001
    assert "Alpenmarsch" in dialog._details.toPlainText()  # noqa: SLF001
    assert dialog._package.count() == 2  # noqa: SLF001
    dialog._package.setCurrentIndex(1)  # noqa: SLF001
    dialog._code.setText("CODE-2")  # noqa: SLF001
    dialog._confirm.click()  # noqa: SLF001
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=3000)  # noqa: SLF001
    qtbot.waitUntil(lambda: "CODE-2" in dialog._details.toPlainText(), timeout=3000)  # noqa: SLF001
    evidence = repo.list_parcel_evidence(invoice_id="invoice-5")
    assert [entry.tracking_code for entry in evidence] == ["", "CODE-2"]
    assert "CODE-2" in dialog._details.toPlainText()  # noqa: SLF001
    raw = b"""<TrackingData><TrackingEvents>
      <Header><TrackingVersion>2</TrackingVersion><EventCount>2</EventCount></Header>
      <Event><ParcelEventId>1</ParcelEventId><IdentCode>CODE-2</IdentCode>
        <EventTimestamp>2026-11-10T10:00:00</EventTimestamp><ParcelEventTypeCode>ANA</ParcelEventTypeCode>
      </Event>
      <Event><ParcelEventId>2</ParcelEventId><IdentCode>CODE-2</IdentCode>
        <EventTimestamp>2026-11-11T11:00:00</EventTimestamp><ParcelEventTypeCode>ZUS</ParcelEventTypeCode>
      </Event>
    </TrackingEvents></TrackingData>"""
    assert repo.import_post_tracking_xml(raw, invoice_id="invoice-5") == 2
    dialog._reload()  # noqa: SLF001
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=3000)  # noqa: SLF001
    details = dialog._details.toPlainText()  # noqa: SLF001
    assert "Post-Annahme: 10.11.2026 10:00 · ohne Zeitzone · XML" in details
    assert "Zustellung: 11.11.2026 11:00 · ohne Zeitzone · XML" in details


def _entry() -> PlcParcelEvidence:
    return PlcParcelEvidence(
        shipment_id="shipment-1",
        reference="PLC-1",
        status="created",
        created_at=datetime.now(timezone.utc),
        package_number=1,
        package_count=2,
        weight_kg=None,
        contents=(),
        tracking_code="",
        available_codes=("CODE-1", "CODE-2"),
        code_assignment="",
        confirmed_at=None,
        packing_pdf_sha256="",
    )


class _Repository:
    def __init__(self) -> None:
        self.entered, self.release = Event(), Event()
        self.confirm_calls: list[tuple[str, int, str]] = []
        self.import_calls: list[bytes] = []

    def list_parcel_evidence(self, *, invoice_id: str, invoice_number: str):
        assert (invoice_id, invoice_number) == ("invoice-1", "RE-1")
        return [_entry()]

    def confirm_parcel_code(self, *, shipment_id: str, package_number: int, tracking_code: str) -> bool:
        self.confirm_calls.append((shipment_id, package_number, tracking_code))
        self.entered.set()
        assert self.release.wait(3)
        return True

    def import_post_tracking_xml(self, raw: bytes, *, invoice_id: str, invoice_number: str) -> int:
        assert (invoice_id, invoice_number) == ("invoice-1", "RE-1")
        self.import_calls.append(raw)
        self.entered.set()
        assert self.release.wait(3)
        return 1


def _assert_event_loop_responds(qtbot, entered: Event) -> None:
    qtbot.waitUntil(entered.is_set)
    beats: list[bool] = []
    QTimer.singleShot(20, lambda: beats.append(True))
    qtbot.waitUntil(lambda: bool(beats))


def test_tracking_import_and_code_confirmation_run_in_workers(qtbot, monkeypatch, tmp_path) -> None:
    repository = _Repository()
    dialog = PlcEvidenceDialog(repository, invoice_id="invoice-1", invoice_number="RE-1")  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._worker is None and dialog._package.count() == 1)  # noqa: SLF001

    dialog._code.setText("CODE-2")  # noqa: SLF001
    dialog._confirm_code()  # noqa: SLF001
    _assert_event_loop_responds(qtbot, repository.entered)
    assert not dialog._confirm.isEnabled()  # noqa: SLF001
    dialog.accept()
    dialog.reject()
    dialog.close()
    assert dialog.isVisible()
    repository.release.set()
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=2000)  # noqa: SLF001
    assert repository.confirm_calls == [("shipment-1", 1, "CODE-2")]

    repository.entered.clear()
    repository.release.clear()
    xml_path = tmp_path / "tracking.xml"
    xml_path.write_bytes(b"<tracking />")
    monkeypatch.setattr(
        "xw_office.ui.modules.rechnungen.plc_evidence_dialog.QFileDialog.getOpenFileName",
        lambda *_args: (str(xml_path), ""),
    )
    monkeypatch.setattr(
        "xw_office.ui.modules.rechnungen.plc_evidence_dialog.QMessageBox.information",
        lambda *_args: None,
    )
    dialog._import_tracking()  # noqa: SLF001
    _assert_event_loop_responds(qtbot, repository.entered)
    assert not dialog._import_button.isEnabled()  # noqa: SLF001
    dialog.accept()
    dialog.reject()
    dialog.close()
    assert dialog.isVisible()
    repository.release.set()
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=2000)  # noqa: SLF001
    assert repository.import_calls == [b"<tracking />"]


def test_evidence_repository_resolution_does_not_block_dialog_creation(qtbot) -> None:
    repository = _Repository()

    class SlowContainer(Container):
        def resolve(self, service_type):
            assert service_type is PlcShipmentRepository
            repository.entered.set()
            assert repository.release.wait(3)
            return repository

    container = SlowContainer(AppConfig())
    dialog = PlcEvidenceDialog(container, invoice_id="invoice-1", invoice_number="RE-1")
    qtbot.addWidget(dialog)
    _assert_event_loop_responds(qtbot, repository.entered)
    assert dialog._details.toPlainText() == ""  # noqa: SLF001
    repository.release.set()
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=2000)  # noqa: SLF001
    assert "PLC-1" in dialog._details.toPlainText()  # noqa: SLF001


def scan_first_package(qtbot, history, shipment):
    history._search.setText("BK-01")
    assert history._current_entry().package_number == 1
    assert history._package.currentData() == (shipment, 1)
    history._search.setText("XYZ")
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    history._search.clear()
    assert history._confirm.isEnabled()
    history._code.setFocus()
    qtbot.keyClicks(history._code, "A")
    qtbot.keyClick(history._package, Qt.Key.Key_Down)
    assert history._current_entry().package_number == 2
    assert not history._code.text()
    qtbot.keyClicks(history._code, "B")
    history._search.setText("BK-01")
    assert not history._code.text()
    history._search.clear()
    history._code.setFocus()
    qtbot.keyClicks(history._code, "A")
    qtbot.keyClick(history._code, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._current_entry().package_number == 2
    assert history._code.hasFocus()


def scan_remaining_codes(qtbot, history, repo):
    for code in ("FOREIGN", "A", "B"):
        assert history._code.hasFocus()
        qtbot.keyClicks(history._code, code)
        qtbot.keyClick(history._code, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda: history._worker is None)
        if code != "B":
            assert history._code.selectedText() == code
            assigned = repo.list_parcel_evidence(invoice_id="demo", mode="LIVE")
            assert [entry.tracking_code for entry in assigned] == ["A", ""]



@pytest.mark.parametrize("change", ["search", "same_pdf", "close"])
def test_t13_stale_original_after_parcel_switch(qtbot, monkeypatch, tmp_path, change):
    from tests.ui.test_shipping_timeline import timeline
    from xw_office.ui.modules.rechnungen import plc_evidence_dialog

    dialog, _ = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    opened = []
    entered, release = Event(), Event()
    verify = plc_evidence_dialog.document_url

    def delayed(*args):
        entered.set()
        assert release.wait(5)
        return verify(*args)

    monkeypatch.setattr(plc_evidence_dialog, "document_url", delayed)
    monkeypatch.setattr(plc_evidence_dialog.QDesktopServices, "openUrl", opened.append)
    if change == "same_pdf":
        history._list.setCurrentRow(1)
    history._open.click()
    _assert_event_loop_responds(qtbot, entered)
    if change == "close":
        dialog.close()
    else:
        history._search.setText("AM-02")
        assert history._current_entry().tracking_code == "B"
    release.set()
    qtbot.waitUntil(lambda: history._worker is None)
    assert not opened
    if change == "close":
        return
    history._open.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert len(opened) == 1
    assert "RE-DEMO-42 - Packlisten" in opened[0].toLocalFile()



def test_t13_close_during_pending_reads(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    from tests.ui.test_shipping_workspace import workspace
    from xw_office.ui.modules.rechnungen import plc_label_dialog

    dialog = workspace(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    entered, loading, release = Event(), Event(), Event()
    warnings = []

    def delayed_archive():
        entered.set()
        assert release.wait(5)
        raise OSError("Archiv offline")

    def delayed_order(*args):
        loading.set()
        assert release.wait(5)
        raise OSError("Bestellung offline")

    monkeypatch.setattr(history, "_load", delayed_archive)
    monkeypatch.setattr(plc_label_dialog, "load_context", delayed_order)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    history._reload()
    dialog._load_context()
    qtbot.waitUntil(lambda: entered.is_set() and loading.is_set())
    status = dialog._status.text()
    dialog.reject()
    assert not dialog.isVisible()
    release.set()
    qtbot.waitUntil(lambda: history._worker is None and not dialog._load_worker.isRunning())
    assert not warnings
    assert dialog._status.text() == status
