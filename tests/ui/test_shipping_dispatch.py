"""Native invoice dispatch checks using synthetic PLC and printer responses."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from tests.ui.test_shipping_workspace import workspace
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.ui.modules.rechnungen import plc_label_dialog


def simulated_dispatch(dialog, monkeypatch, output, *, customs=b""):
    calls, jobs = output
    from PySide6.QtWidgets import QMessageBox
    from xw_office.services.plc.webservice import PlcWebserviceResult
    from xw_office.ui.modules.rechnungen import shipping_workspace

    repo = dialog._container.resolve(PlcShipmentRepository)
    def submit(settings, shipment):
        calls.append(shipment)
        return PlcWebserviceResult(b"%PDF-1.7 demo " + shipment.reference.encode(), (f"CODE-{len(calls)}",), customs)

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
    monkeypatch.setattr(dialog, "_queue_customs_document", lambda path, ref: queue("customs", path, ref))
    monkeypatch.setattr(plc_label_dialog, "load_customs_signature", lambda: None)
    monkeypatch.setattr(shipping_workspace, "QDesktopServices", SimpleNamespace(openUrl=lambda *_: True))
    monkeypatch.setattr(dialog, "_show_success_overlay", lambda *_: None)
    for method in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, method, lambda *args: pytest.fail(str(args[2])))
    if dialog._manual_entry:
        dialog._name_edit.setText("Beispiel")
        dialog._street_edit.setText("Teststraße 1")
        dialog._postal_city_edit.setText("1010 Wien")
        dialog._country_combo.setEditText("Österreich")
    else:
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
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    dialog._packing_table.item(1, 2).setText("4")
    monkeypatch.setattr(QDialog, "exec", lambda box: accepted.append(box.windowTitle()) or QDialog.DialogCode.Accepted)
    shipping_workspace.output(dialog, False)
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    assert len(accepted) == 1
    assert not repo.progress("demo")[0] and not jobs and not calls
    assert dialog._packing_table.item(1, 1).text() == "10"
    assert dialog._packing_table.item(1, 4).text() == "6"
    assert len(repo.ledger.originals(repo.scope("demo"))) == 1
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    send_label(qtbot, dialog)
    assert len(accepted) == 1
    assert repo.progress("demo")[0]["line-0"] == 4
    first, = repo.list_parcel_evidence(invoice_id="demo")
    assert first.package_count == 1 and first.contents[0]["base"] == 4
    assert [job[0] for job in jobs] == ["list", "label"]
    dialog.reject()
    followup = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    simulated_dispatch(followup, monkeypatch, (calls, jobs))
    assert followup._packing_table.item(1, 2).text() == "6"
    assert followup._package_count.value() == 1
    send_label(qtbot, followup)
    assert [call.reference for call in calls] == ["42", "42-2"]
    assert len(calls[0].parcels) == len(calls[1].parcels) == 1
    entries = repo.list_parcel_evidence(invoice_id="demo")
    assert entries[0].shipment_id != entries[1].shipment_id
    assert repo.progress("demo")[0]["line-0"] == 10
    assert [job[0] for job in jobs] == ["list", "label", "label"]


def test_t03_b2b_live_manifest(qtbot, monkeypatch, tmp_path):
    import fitz

    calls, jobs = [], []
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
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
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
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
    repo.reserve(request_key="foreign", invoice_id="foreign", invoice_number="RE-DEMO-42",
                 reference="42", mode="TEST", transport="webservice", product_code="10", country_iso2="AT",
                 parcel_snapshots=({"contents": []},))
    repo.mark_created("foreign", tracking_codes=("B",), label_sha256="hash")
    xml = tmp_path / "events.xml"
    xml.write_text("""<TrackingData><TrackingEvents><Header><TrackingVersion>2</TrackingVersion></Header>
    <Event><ParcelEventId>1</ParcelEventId><IdentCode>A</IdentCode>
    <EventTimestamp>2026-11-09T12:00:00</EventTimestamp><ParcelEventTypeCode>ANA</ParcelEventTypeCode></Event>
    <Event><ParcelEventId>2</ParcelEventId><IdentCode>B</IdentCode>
    <EventTimestamp>2026-11-09T12:00:00</EventTimestamp><ParcelEventTypeCode>ANA</ParcelEventTypeCode></Event>
    </TrackingEvents></TrackingData>""", encoding="utf8")
    messages = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(xml), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args[2]))
    dialog._tabs.setCurrentIndex(1)
    history._mode_picker.setCurrentText("TEST")
    qtbot.waitUntil(lambda: history._worker is None)
    assert not history._files
    assert [entry.tracking_code for entry in history._entries] == ["A"]
    assert not history._review.isVisible()
    assert not dialog._rest.isVisible()
    for _ in range(2):
        history._import_button.click()
        qtbot.waitUntil(lambda: history._worker is None)
    assert len(history._entries[0].events) == 1
    assert messages == ["1 neu · 0 bereits bekannt · 1 nicht zugehörig",
                        "0 neu · 1 bereits bekannt · 1 nicht zugehörig"]
    assert not repo.list_parcel_evidence(invoice_id="foreign", mode="TEST")[0].events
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



def test_t12_live_customs_partial(qtbot, monkeypatch, tmp_path, synthetic_plc_customs_pdf_bytes):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs), customs=synthetic_plc_customs_pdf_bytes)
    dialog._address_edit.setPlainText("Beispiel\nTeststraße 1\n8000 Zürich\nSchweiz")
    dialog._packing_table.item(1, 2).setText("4")
    dialog._customs_table.item(0, 4).setText("20")
    dialog._customs_table.item(0, 2).setText("4")
    monkeypatch.setattr(dialog, "_confirm_allocation_warnings", lambda **kwargs: True)
    send_label(qtbot, dialog)
    assert len(calls) == 1
    assert calls[0].country_group == "NON_EU"
    assert [job[0] for job in jobs] == ["label", "customs"]
    assert repo.progress("demo")[0]["line-0"] == 4
    archive = dialog._label_archive
    assert archive.customs_path_for(calls[0]).read_bytes() == synthetic_plc_customs_pdf_bytes
    assert jobs[1][1] == archive.customs_print_path_for(calls[0])
    assert jobs[1][1].is_file()
    assert not repo.pending("demo")


def test_t12_polling_import_only(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    (tmp_path / "import").mkdir()
    monkeypatch.setenv("PLC_IMPORT_DIR", str(tmp_path / "import"))
    dialog._step.click()
    dialog._transport_combo.setCurrentIndex(1)
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert "Importdatei abgelegt" in dialog._status.text()
    assert len(list((tmp_path / "import").iterdir())) == 1
    assert not calls and not jobs
    assert not repo.progress("demo")[0]
    assert not repo.ledger.originals(repo.scope("demo"))
    assert not list(tmp_path.rglob("*.pdf"))


def test_t12_download_only(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=0)
    assert not dialog._step.isEnabled()
    assert not dialog._packing_print_btn.isEnabled()
    assert not dialog._send_btn.isEnabled()
    assert not list(tmp_path.rglob("*.pdf"))


def test_t12_manual_label_without_invoice(qtbot, monkeypatch, tmp_path):
    owner = workspace(qtbot, monkeypatch, tmp_path)
    qtbot.waitUntil(lambda: owner._history._worker is None)
    dialog = plc_label_dialog.PlcLabelPrintDialog(owner._container, None)
    qtbot.addWidget(dialog)
    dialog.show()
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    dialog._primary_order_number.setText("DEMO-MANUAL")
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert len(calls) == 1
    assert [job[0] for job in jobs] == ["label"]
    assert not repo.progress("demo")[0]
    assert not repo.ledger.originals(repo.scope("demo"))
    assert not list(tmp_path.rglob("*Packlisten*.pdf"))


def test_t10_authorized_followup_from_historical_label(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QInputDialog
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    first = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=2, quantity=10)
    qtbot.waitUntil(lambda: first._history._worker is None)
    repo = first._container.resolve(PlcShipmentRepository)
    for index in range(3):
        key = f"old-{index}"
        repo.reserve(request_key=key, invoice_id="demo", invoice_number="RE-DEMO-42",
                     reference="42", mode="LIVE", transport="webservice", product_code="10", country_iso2="AT",
                     parcel_snapshots=({"contents": []},))
        repo.mark_created(key, tracking_codes=(key,), label_sha256="hash")
    first.reject()
    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=2, quantity=10)
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: review.release.isEnabled())
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_: (4, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("Belegter Ersatz", True))
    review.release.click()
    qtbot.waitUntil(lambda: bool(dialog._release_id))
    assert dialog._packing_open_quantities == [4, 0]
    assert dialog._build_reference() == "42-4"
    assert not repo.ledger.jobs(repo.scope("demo"))
    assert repo.shipment_count("demo") == 3
    calls, jobs = [], []
    simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    send_label(qtbot, dialog)
    assert [job[0] for job in jobs] == ["label"]
    assert calls[0].reference == "42-4"
    assert repo.shipment_count("demo") == 4
    entry = repo.list_parcel_evidence(invoice_id="demo")[-1]
    assert entry.contents[0]["base"] == 4
    assert entry.contents[0]["release_id"] == dialog._release_id
    dialog.reject()
    reopened = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=2, quantity=10)
    assert not any(reopened._packing_open_quantities)
    assert not reopened._step.isEnabled()


@pytest.mark.parametrize("change", ["missing", "tampered", "weight", "quantity"])
def test_t05_stale_document_before_label(qtbot, monkeypatch, tmp_path, change):
    from PySide6.QtWidgets import QMessageBox

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    monkeypatch.setattr(dialog, "_confirm_allocation_warnings", lambda **kwargs: True)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[2]))
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    original = jobs[0][1]
    if change == "missing":
        original.unlink()
    elif change == "tampered":
        original.write_bytes(b"synthetic changed")
    elif change == "weight":
        dialog._weight_edit.setText("1,5")
    else:
        dialog._packing_table.item(1, 2).setText("4")
    dialog._step.click()
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert not calls
    assert len(jobs) == 1
    assert not repo.progress("demo")[0]
    assert not repo.pending("demo")
    assert not repo.list_parcel_evidence(invoice_id="demo")


def test_t05_preview_and_revised_list(qtbot, monkeypatch, tmp_path):
    from xw_office.ui.modules.rechnungen import shipping_workspace

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    monkeypatch.setattr(dialog, "_confirm_allocation_warnings", lambda **kwargs: True)
    shipping_workspace.output(dialog, True)
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    scope = repo.scope("demo")
    assert not repo.ledger.originals(scope)
    assert not list(tmp_path.rglob("*.pdf"))
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    original = repo.ledger.originals(scope)[0]
    dialog._packing_table.item(1, 2).setText("4")
    shipping_workspace.output(dialog, False)
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    revised = repo.ledger.originals(scope)[0]
    assert revised.version == original.version + 1
    dialog._step.click()
    qtbot.waitUntil(lambda: "veraltet" in dialog._status.text())
    assert "Version 1" in dialog._status.text()
    assert "Version 2" in dialog._status.text()
    dialog._step.click()
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    send_label(qtbot, dialog)
    assert len(calls) == 1
    assert [job[0] for job in jobs] == ["list", "list", "label"]
    assert repo.list_parcel_evidence(invoice_id="demo")[0].packing_pdf_sha256 == revised.sha256
    assert original.shipment_key is None
    assert jobs[0][1].exists()


def test_t02_multiple_label_print_policy(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    dialog._package_count.setValue(2)
    for column in (2, 3):
        dialog._packing_table.item(1, column).setText("5")
    for edit in dialog._parcel_weight_edits:
        edit.setText("0,6")
    dialog._step.click()
    assert "Packlisten" in dialog._send_btn.text()
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert len(calls) == 1
    assert [job[0] for job in jobs] == ["label", "list"]
    assert repo.progress("demo")[0]["line-0"] == 10
    assert len(repo.list_parcel_evidence(invoice_id="demo")) == 2


@pytest.mark.parametrize("theme", ["dark_gold", "light_gold"])
def test_t06_reopen_reconcile_and_resume(qtbot, monkeypatch, tmp_path, theme):
    from xw_office.ui.theme import apply_app_theme

    from PySide6.QtWidgets import QApplication
    apply_app_theme(QApplication.instance(), theme)
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    calls, jobs = [], []
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))

    def ambiguous(path, reference):
        jobs.append(("label", path, reference))
        raise TimeoutError("Druckantwort verloren")

    monkeypatch.setattr(dialog, "_queue_webservice_label", ambiguous)
    dialog._package_count.setValue(2)
    for column in (2, 3):
        dialog._packing_table.item(1, column).setText("5")
    for edit in dialog._parcel_weight_edits:
        edit.setText("0,6")
    dialog._step.click()
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert len(calls) == len(jobs) == len(warnings) == 1
    assert repo.progress("demo")[0]["line-0"] == 10
    assert len(repo.pending("demo")) == 1
    dialog.reject()

    reopened = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    simulated_dispatch(reopened, monkeypatch, (calls, jobs))
    history = reopened._history
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._resume.isVisible()
    history._documents.setCurrentIndex(next(i for i, (path, _) in enumerate(history._files) if path == jobs[0][1]))
    assert history._print_review.isVisible()
    reopened.resize(960, 600)
    qtbot.waitUntil(lambda: reopened.width() == 960 and reopened.height() == 600)
    for button in (history._print_review, history._resume):
        assert button.width() >= button.sizeHint().width()
    screenshots = Path(".tmp/shipping")
    screenshots.mkdir(parents=True, exist_ok=True)
    reopened.grab().save(str(screenshots / f"print-review-{theme}-{reopened.devicePixelRatioF()}.png"))
    answers = iter(("job-1", "Spooler-Beleg"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: (next(answers), True))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    history._print_review.click()
    qtbot.waitUntil(lambda: history._worker is None)
    history._resume.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert len(calls) == 1
    assert [job[0] for job in jobs] == ["label", "list"]
    assert not repo.pending("demo")
    assert repo.progress("demo")[0]["line-0"] == 10
    assert not history._resume.isVisible()


@pytest.mark.parametrize("source", ["local", "shared", "archive"])
def test_changed_history_cannot_submit_stale_draft(qtbot, monkeypatch, tmp_path, source):
    from PySide6.QtWidgets import QMessageBox

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: warnings.append(args[2]))
    if source == "archive":
        (tmp_path / "42 - RE-DEMO-42.pdf").write_bytes(b"%PDF-1.7 old")
    else:
        store = dialog._partial_fulfillments
        payload = '{"orders":{"42":{"line:line-0":4}}}'
        if source == "local":
            monkeypatch.setattr(store, "_read_local", lambda: payload)
        else:
            monkeypatch.setattr(store._settings_repo, "get_value_json", lambda _: payload)
    dialog._step.click()
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert warnings and not calls and not jobs
    assert not repo.progress("demo")[0] and not repo.pending("demo")
    assert not repo.shipment_count("demo")


def test_direct_invoice_label_checks_gross_weight(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    owner = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    dialog = plc_label_dialog.PlcLabelPrintDialog(owner._container, owner._summary, archive=owner._label_archive)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._context.source == "cache")
    calls, jobs, warnings = [], [], []
    simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    from xw_office.ui.modules.rechnungen import shipping_workspace

    monkeypatch.setattr(shipping_workspace, "confirm_distribution", lambda *_: True)
    dialog._auto_distribute_by_weight()
    assert not dialog._weight_edit.text()
    dialog._send_btn.click()
    assert not calls and not jobs
    warnings.clear()
    dialog._weight_edit.setText("0,5")
    dialog._send_btn.click()
    assert "Warengewicht" in warnings[0]
    assert not calls and not jobs
    dialog._weight_edit.setText("1,2")
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert len(calls) == 1
    assert [job[0] for job in jobs] == ["label"]
