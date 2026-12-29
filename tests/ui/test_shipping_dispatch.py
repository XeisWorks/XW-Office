"""Native invoice dispatch checks using synthetic PLC and printer responses."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from tests.ui.test_shipping_workspace import workspace
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.ui.modules.rechnungen import plc_label_dialog


def simulated_dispatch(dialog, monkeypatch, calls, jobs):
    from PySide6.QtWidgets import QMessageBox
    from xw_office.services.plc.webservice import PlcWebserviceResult
    from xw_office.ui.modules.rechnungen import shipping_workspace

    repo = dialog._container.resolve(PlcShipmentRepository)
    def submit(settings, shipment):
        calls.append(shipment)
        return PlcWebserviceResult(b"%PDF-1.7 demo " + shipment.reference.encode(), (f"CODE-{len(calls)}",))

    def queue(kind, path, reference):
        jobs.append((kind, Path(path), reference))
        return f"job-{len(jobs)}"

    container = dialog._container
    container.register(plc_label_dialog.PlcShipmentService,
                       lambda _: plc_label_dialog.PlcShipmentService(SimpleNamespace(submit=submit), repo))
    container.register(plc_label_dialog.SecretService, lambda _: SimpleNamespace())
    container.register(plc_label_dialog.InvoiceProcessingService,
                       lambda _: SimpleNamespace(mark_plc_shipping_lane=lambda *_: None))
    monkeypatch.setattr(plc_label_dialog, "webservice_settings_from_secrets", lambda *_, mode: SimpleNamespace(mode=mode))
    monkeypatch.setattr(plc_label_dialog, "queue_packing_lists", lambda _, path, ref: queue("list", path, ref))
    monkeypatch.setattr(dialog, "_queue_webservice_label", lambda path, ref: queue("label", path, ref))
    monkeypatch.setattr(shipping_workspace, "QDesktopServices", SimpleNamespace(openUrl=lambda *_: True))
    monkeypatch.setattr(dialog, "_show_success_overlay", lambda *_: None)
    for method in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, method, lambda *args: pytest.fail(str(args[2])))
    dialog._address_edit.setPlainText("Beispiel\nTeststraße 1\n1010 Wien\nÖsterreich")
    dialog._recipient_email.setText("demo@example.invalid")
    dialog._weight_edit.setText("1,2")
    return repo


def send_label(qtbot, dialog):
    dialog._step.click()
    assert dialog._send_btn.isEnabled()
    dialog._send_btn.click()
    assert dialog._has_active_write_worker()
    dialog.reject()
    assert dialog.isVisible()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker(), timeout=5000)
    assert "archiviert" in dialog._status.text(), dialog._status.text()


def test_t02_partial_live_workflow(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QDialog
    from xw_office.ui.modules.rechnungen import shipping_workspace

    calls, jobs, accepted = [], [], []
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    repo = simulated_dispatch(dialog, monkeypatch, calls, jobs)
    dialog._packing_table.item(1, 2).setText("4")
    monkeypatch.setattr(QDialog, "exec", lambda box: accepted.append(box.windowTitle()) or QDialog.DialogCode.Accepted)
    shipping_workspace.output(dialog, False)
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    assert len(accepted) == 1
    assert not repo.progress("demo")[0] and not jobs and not calls
    assert len(repo.ledger.originals(repo.scope("demo"))) == 1
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    send_label(qtbot, dialog)
    assert len(accepted) == 1
    assert repo.progress("demo")[0]["line-0"] == 4
    assert [job[0] for job in jobs] == ["list", "label"]
    dialog.reject()
    followup = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    simulated_dispatch(followup, monkeypatch, calls, jobs)
    assert followup._packing_table.item(1, 2).text() == "6"
    assert followup._package_count.value() == 1
    send_label(qtbot, followup)
    assert [call.reference for call in calls] == ["42", "42-2"]
    assert repo.progress("demo")[0]["line-0"] == 10
    assert [job[0] for job in jobs] == ["list", "label", "label"]


def test_t03_b2b_live_manifest(qtbot, monkeypatch, tmp_path):
    import fitz

    calls, jobs = [], []
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    repo = simulated_dispatch(dialog, monkeypatch, calls, jobs)
    dialog._packing_table.item(1, 2).setText("10+1")
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    with fitz.open(jobs[0][1]) as pdf:
        assert "10+1" in pdf[0].get_text()
    send_label(qtbot, dialog)
    assert len(calls) == 1
    assert [job[0] for job in jobs] == ["list", "label"]
    assert repo.progress("demo") == ({"line-0": 10}, 1)
    entry = repo.list_parcel_evidence(invoice_id="demo")[0]
    assert entry.packing_pdf_sha256
    assert entry.contents[0]["quantity"] == 11
    assert entry.contents[0]["base"] == 10
    assert entry.contents[0]["bonus"] == 1


def test_t03_consumed_bonus_blocks_followup(qtbot, monkeypatch, tmp_path):
    from dataclasses import asdict
    from xw_office.services.plc.packing_list import PackingListItem

    first = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=20)
    repo = first._container.resolve(PlcShipmentRepository)
    item = PackingListItem(12, "Bergklang", "A-01", "10+2", "wix", "DEMO", "line-0", 20, 10, 2)
    repo.reserve(request_key="first", invoice_id="demo", invoice_number="RE-DEMO-42",
                 reference="42", mode="LIVE", transport="webservice", product_code="10", country_iso2="AT",
                 parcel_snapshots=({"contents": [asdict(item)]},))
    repo.mark_created("first", tracking_codes=("A",), label_sha256="hash")
    first.reject()
    followup = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=20)
    qtbot.waitUntil(lambda: followup._history._worker is None)
    followup._tabs.setCurrentIndex(0)
    assert followup._customer_type_b2b.isVisible()
    assert followup._packing_table.item(1, 2).text() == "10"
    followup._packing_table.item(1, 2).setText("10+1")
    assert not followup._packing_print_btn.isEnabled()
    assert not followup._step.isEnabled()
    assert "Maximal 0" in followup._totals.text()
    followup._packing_table.item(1, 2).setText("10")
    assert followup._packing_print_btn.isEnabled()


def test_t02_confirmation_per_draft(qtbot, monkeypatch, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialog
    from xw_office.ui.modules.rechnungen import shipping_workspace

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, calls, jobs)
    dialog._packing_table.item(1, 2).setText("4")

    def enter():
        active = QApplication.activeModalWidget()
        if active:
            qtbot.keyClick(active, Qt.Key.Key_Return)
            if active.isVisible():
                active.reject()

    QTimer.singleShot(20, enter)
    shipping_workspace.output(dialog, False)
    assert not repo.ledger.originals(repo.scope("demo"))
    assert not calls and not jobs
    assert dialog._confirmed_split is None
    accepted = []
    monkeypatch.setattr(QDialog, "exec", lambda box: accepted.append(box.windowTitle()) or QDialog.DialogCode.Accepted)
    for count in ("4", "4", "5"):
        dialog._packing_table.item(1, 2).setText(count)
        shipping_workspace.output(dialog, False)
        qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    assert len(accepted) == 2
    assert len(repo.ledger.originals(repo.scope("demo"))) == 2
    assert not calls and not jobs


def test_t08_mode_switch_and_xml(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    repo = dialog._container.resolve(PlcShipmentRepository)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    for mode in ("LIVE", "TEST"):
        repo.reserve(request_key=mode, invoice_id="demo", invoice_number="RE-DEMO-42",
                     reference="42", mode=mode, transport="webservice", product_code="10", country_iso2="AT",
                     parcel_snapshots=({"contents": []},))
        repo.mark_created(mode, tracking_codes=("A",), label_sha256="hash")
        root = dialog._label_archive.for_mode(mode).packing_lists_dir.parent
        root.mkdir(exist_ok=True)
        (root / "42 - RE-DEMO-42.pdf").write_bytes(mode.encode())
    xml = tmp_path / "events.xml"
    xml.write_text("""<TrackingData><TrackingEvents><Header><TrackingVersion>2</TrackingVersion></Header>
    <Event><ParcelEventId>1</ParcelEventId><IdentCode>A</IdentCode>
    <EventTimestamp>2026-11-09T12:00:00</EventTimestamp><ParcelEventTypeCode>ANA</ParcelEventTypeCode></Event>
    </TrackingEvents></TrackingData>""", encoding="utf8")
    messages = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(xml), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args[2]))
    dialog._tabs.setCurrentIndex(1)
    history._mode_picker.setCurrentText("TEST")
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._files[0][0].read_bytes() == b"TEST"
    assert not history._review.isVisible()
    for _ in range(2):
        history._import_button.click()
        qtbot.waitUntil(lambda: history._worker is None)
    assert len(history._entries[0].events) == 1
    assert messages[0].startswith("1 neu") and messages[1].startswith("0 neu")
    history._mode_picker.setCurrentText("LIVE")
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._files[0][0].read_bytes() == b"LIVE"
    assert history._review.isVisible()
    assert not history._entries[0].events
    assert history._entries[0].mode == "LIVE"


def test_t08_mode_change_while_loading(qtbot, monkeypatch, tmp_path):
    from threading import Event

    dialog = workspace(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    original = repo.list_parcel_evidence
    started, release = Event(), Event()

    def delayed(**args):
        started.set()
        assert release.wait(5)
        return original(**args)

    monkeypatch.setattr(repo, "list_parcel_evidence", delayed)
    history._reload()
    qtbot.waitUntil(started.is_set)
    try:
        assert not history._mode_picker.isEnabled()
        history._mode_picker.setCurrentText("TEST")
        assert history._mode_picker.currentText() == "LIVE"
    finally:
        release.set()
    qtbot.waitUntil(lambda: history._worker is None)
    history._mode_picker.setCurrentText("TEST")
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._mode == "TEST"
    assert not history._review.isEnabled()
