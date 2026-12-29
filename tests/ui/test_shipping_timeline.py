"""Combined shipment, document and XML evidence for the synthetic DEMO-42 invoice."""
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from pytestqt.qtbot import QtBot
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QInputDialog

from tests.ui.test_shipping_workspace import workspace
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.services.plc import shipment_documents
from xw_office.services.plc.packing_list import PackingListContext, PackingListItem
from xw_office.ui.theme import apply_app_theme


if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


def reserve_delivery(repo, key, invoice, contents):
    reference, number = invoice
    snapshots = tuple({"contents": [asdict(item)]} for item in contents)
    repo.reserve(request_key=key, invoice_id="demo", invoice_number=number, reference=reference,
                 mode="LIVE", transport="webservice", product_code="10", country_iso2="AT", parcel_snapshots=snapshots)


def make_delivery(repo, archive, key, codes):
    suffix = "-2" if key == "two" else ""
    reference, number = "42" + suffix, "RE-DEMO-42" + suffix
    contents = [PackingListItem(3, "Bergklang", "BK-01", "3", "wix", "DEMO", "line-0", 4, 3), PackingListItem(2, "Alpenmarsch", "AM-02", "2", "wix", "DEMO", "line-1", 2, 2)]
    if suffix:
        contents = [PackingListItem(1, "Bergklang", "BK-01", "1", "wix", "DEMO", "line-0", 4, 1)]
    if key == "partial":
        contents[0] = replace(contents[0], ordered=10, base=4, quantity=4, display_quantity="4")
    if key == "long":
        contents[0] = replace(contents[0], name="Bergklang " * 150)
    reserve_delivery(repo, key, (reference, number), contents)
    scope = repo.scope("demo")
    label = archive.packing_lists_dir.parent / f"{reference} - {number}.pdf"
    label.write_bytes(b"%PDF-1.7 " + key.encode())
    doc = shipment_documents.archive(repo.ledger, scope, "label", key, label)
    repo.mark_created(key, tracking_codes=codes, label_sha256=doc.sha256)
    contexts = tuple(PackingListContext(reference, number, "", index, len(contents), None, (item,))
                     for index, item in enumerate(contents, 1))
    packing = shipment_documents.packing(repo.ledger, scope, archive.packing_lists_dir, contexts, key)
    repo.set_packing_pdf_sha256(key, packing.sha256)
    for original in (doc, packing):
        job = repo.ledger.queue(original, lambda _: original.id)
        repo.ledger.confirm(job)
    repo.mark_print_queued(key, doc.id)
    repo.mark_printed_by_job_id(doc.id)


def seed_deliveries(repo, archive):
    make_delivery(repo, archive, "one", ("B", "A"))
    first = repo.list_parcel_evidence(invoice_id="demo")[0]
    for index, code in enumerate(("A", "B"), 1):
        assert repo.confirm_parcel_code(shipment_id=first.shipment_id, package_number=index, tracking_code=code)
    make_delivery(repo, archive, "two", ("C",))


def timeline(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=2, quantities=[4, 2])
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    seed_deliveries(repo, dialog._label_archive)
    history.set_invoice_dates("2026-11-08", "2026-11-09")
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    assert dialog._tabs.currentIndex() == 1
    return dialog, repo


def xml_feed(path):
    events = [("A", "ZUS", "2026-11-12T13:00:00"), ("B", "ANI", "2026-11-10T09:00:00+02:00"),
              ("A", "ANA", "2026-11-10T08:00:00Z"), ("C", "ZUS", "2026-11-12T14:00:00"),
              ("A", "AVI", "2026-11-09T08:00:00"), ("X", "ANA", "2026-11-09T09:00:00")]
    rows = [f"<Event><ParcelEventId>{index}</ParcelEventId><IdentCode>{code}</IdentCode>"
            f"<EventTimestamp>{stamp}</EventTimestamp><ParcelEventTypeCode>{kind}</ParcelEventTypeCode></Event>"
            for index, (code, kind, stamp) in enumerate(events)]
    path.write_text("<TrackingData><TrackingEvents><Header><TrackingVersion>2</TrackingVersion></Header>"
                    + "".join(rows) + "</TrackingEvents></TrackingData>", encoding="utf8")


def test_t09_t13_combined_timeline(qtbot, monkeypatch, tmp_path, qapp):
    apply_app_theme(qapp, "dark_gold")
    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    dialog.resize(960, 600)
    history = dialog._history
    xml = tmp_path / "events.xml"
    xml_feed(xml)
    messages = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(xml), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args[2]))
    history._search.setText("Bergklang")
    assert history._list.count() == 2
    assert "1 × Bergklang" in history._list.item(0).text()
    assert "3 × Bergklang" in history._list.item(1).text()
    history._list.setCurrentRow(1)
    for _ in range(2):
        history._import_button.click()
        qtbot.waitUntil(lambda: history._worker is None)
    assert messages == ["5 neu · 0 bereits bekannt · 1 nicht zugehörig", "0 neu · 5 bereits bekannt · 1 nicht zugehörig"]
    assert history._current_entry().tracking_code == "A"
    assert "Versanddatum laut Rechnung" in history._dates.text()
    detail = history._details.toPlainText()
    for source in ("Reservierung", "PLC-Antwort", "Druck bestätigt", "eingereiht", "AVI", "ANA", "ZUS",
                   "2026-11-10T08:00:00Z"):
        assert source in detail
    assert "Post-Annahme: 10.11.2026 09:00 · Wien" in detail
    assert "Zustellung: 12.11.2026 13:00 · ohne Zeitzone · XML" in detail
    assert "ANI" not in detail
    bar = history._details.verticalScrollBar()
    bar.setValue(bar.maximum())
    scroll = bar.value()
    assert scroll > 0
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._search.text() == "Bergklang"
    assert history._current_entry().tracking_code == "A"
    assert bar.value() == scroll
    history._list.setCurrentRow(0)
    assert "Annahmezeit unbekannt" in history._details.toPlainText()
    history._search.setText("AM-02")
    assert "Annahme im Ausland" in history._details.toPlainText()
    assert "2026-11-10T09:00:00+02:00" in history._details.toPlainText()
    assert not repo.list_parcel_evidence(invoice_id="another")
    history._search.clear()
    history._filter.setCurrentIndex(2)
    assert history._list.count() == 0
    history._filter.setCurrentIndex(3)
    assert history._list.count() == 2
    assert history._current_entry().tracking_code == "C"
    history._filter.setCurrentIndex(0)
    history._search.setText("Bergklang")
    Path(".tmp/shipping").mkdir(parents=True, exist_ok=True)
    dialog.grab().save(".tmp/shipping/timeline.png")


def test_t07_correct_assigned_pair(qtbot, monkeypatch, tmp_path):
    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    history._search.setText("Bergklang")
    history._list.setCurrentRow(1)
    entry = history._current_entry()
    assert entry.tracking_code == "A"
    answers = iter([("B", True), ("Vertauschte Etiketten", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: next(answers))
    errors = []
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    history._correct.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert not errors
    assert history._current_entry().tracking_code == "B"
    assert "Vertauschte Etiketten" in history._details.toPlainText()
    assert repo.confirm_parcel_code(shipment_id=entry.shipment_id, package_number=1, tracking_code="B")
    assert repo.confirm_parcel_code(shipment_id=entry.shipment_id, package_number=2, tracking_code="A")
    assert not repo.confirm_parcel_code(shipment_id=entry.shipment_id, package_number=1, tracking_code="A")
    changes = repo.ledger.changes(repo.scope("demo"), "code_correction")
    assert [(change["before"], change["after"]) for change in changes] == [("B", "A"), ("A", "B")]


@pytest.fixture(params=[("dark_gold", (960, 600)), ("dark_gold", (1180, 680)),
                        ("light_gold", (960, 600)), ("light_gold", (1180, 680))])
def display(request, qapp):
    apply_app_theme(qapp, request.param[0])
    return request.param


def test_t14_history_keyboard(qtbot, monkeypatch, tmp_path, display):
    theme, size = display
    from xw_office.ui.modules.rechnungen import plc_evidence_dialog

    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance()
    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    dialog.resize(*size)
    dialog.activateWindow()
    history = dialog._history
    xml = tmp_path / "events.xml"
    xml_feed(xml)
    repo.import_tracking_counts(xml.read_bytes(), invoice_id="demo", mode="LIVE")
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    qtbot.waitUntil(dialog.isActiveWindow)
    qtbot.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert history._search.hasFocus()
    qtbot.keyClicks(history._search, "Bergklang")
    assert history._list.count() == 2
    for _ in range(3):
        qtbot.keyClick(qapp.focusWidget(), Qt.Key.Key_Tab)
    assert history._list.hasFocus()
    qtbot.keyClick(history._list, Qt.Key.Key_Down)
    assert history._current_entry().tracking_code == "A"
    qtbot.keyClick(history._list, Qt.Key.Key_Tab)
    assert history._details.hasFocus()
    qtbot.keyClick(history._details, Qt.Key.Key_PageDown)
    assert history._details.verticalScrollBar().value() > 0
    assert history._documents.currentText().startswith("Packliste")
    assert history._mode_picker.isVisible()
    screenshots = Path(".tmp/shipping")
    screenshots.mkdir(parents=True, exist_ok=True)
    dialog.grab().save(str(screenshots / f"timeline-{theme}-{size[0]}-{dialog.devicePixelRatioF()}.png"))
    opened = []
    monkeypatch.setattr(plc_evidence_dialog.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    for _ in range(12):
        if history._open.hasFocus():
            break
        qtbot.keyClick(qapp.focusWidget(), Qt.Key.Key_Tab)
    assert history._open.hasFocus()
    qtbot.keyClick(history._open, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: history._worker is None)
    assert len(opened) == 1
    assert "Packlisten" in opened[0]
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    assert len(repo.ledger.jobs(repo.scope("demo"))) == 4


def test_t05_missing_original_reissue(qtbot, monkeypatch, tmp_path):
    import fitz

    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    scope = repo.scope("demo")
    originals = repo.ledger.originals(scope)
    original = next(row for row in originals if row.kind == "packing_list")
    path = dialog._label_archive.packing_lists_dir / original.archive_key
    path.unlink()
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    index = next(i for i, (file, _) in enumerate(history._files) if file == path)
    history._documents.setCurrentIndex(index)
    assert "nicht verfügbar" in history._documents.currentText().lower()
    assert not history._open.isEnabled()
    assert history._reissue.isVisible()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    history._reissue.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert not path.exists()
    assert len(repo.ledger.jobs(scope)) == 4
    rows = repo.ledger.originals(scope)
    assert len(rows) == len(originals) + 1
    assert rows[0].kind == "packing_reissue"
    assert rows[0].sha256 != original.sha256
    assert not rows[0].shipment_key
    assert "Neuausgabe" in history._documents.currentText()
    with fitz.open(dialog._label_archive.packing_lists_dir / rows[0].archive_key) as pdf:
        assert "NEUAUSGABE" in pdf[0].get_text()
    assert repo.list_parcel_evidence(invoice_id="demo")[-1].packing_pdf_sha256 == original.sha256


def test_legacy_candidate_keeps_live_lock(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    folder = dialog._label_archive.packing_lists_dir.parent
    candidate = folder / "42 - RE-DEMO-42.pdf"
    candidate.write_bytes(b"%PDF-1.7 old")
    (folder / "42-2 - RE-DEMO-42-2.pdf").write_bytes(b"%PDF-1.7 other")
    for key, invoice_id in (("legacy", ""), ("conflict", "other")):
        repo.reserve(request_key=key, invoice_id=invoice_id, invoice_number="RE-DEMO-42",
                     reference="42", mode="LIVE", transport="webservice", product_code="10",
                     country_iso2="AT", parcel_snapshots=({"contents": []},))
        repo.mark_created(key, tracking_codes=(key,), label_sha256="")
        with pytest.raises(ValueError):
            repo.check_identity("demo", "RE-DEMO-42", "42")
        history._reload()
        qtbot.waitUntil(lambda: history._worker is None)
        assert history._files == ([(candidate, "")] if key == "legacy" else [])


def test_switch_package_clears_foreign_document(qtbot, monkeypatch, tmp_path):
    dialog, _ = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    entries = list(history._entries)
    entries[1] = replace(entries[1], packing_pdf_sha256="", label_sha256="")
    history._render((entries, history._files))
    history._list.setCurrentRow(0)
    assert history._open.isEnabled()
    history._list.setCurrentRow(1)
    assert history._documents.currentIndex() == -1
    assert not history._open.isEnabled()
    assert history._label.isHidden()


def prepare_reversal(monkeypatch):
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("Beleg 17", True))


def test_reverse_allocation_from_history(qtbot, monkeypatch, tmp_path):
    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    history._list.setCurrentRow(0)
    assert history._reverse.isVisible()
    prepare_reversal(monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Cancel)
    history._reverse.click()
    assert repo.progress("demo")[0]["line-0"] == 4
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    history._reverse.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert repo.progress("demo")[0] == {"line-0": 3, "line-1": 2}
    assert "Gegenbuchung" in history._details.toPlainText()
    assert "Beleg 17" in history._details.toPlainText()
    assert "Bergklang" in history._details.toPlainText()
    assert not dialog._tabs.isTabEnabled(0)
    assert sum(map(len, repo.ledger.jobs(repo.scope("demo")).values())) == 4


def test_t06_reconcile_print_from_history(qtbot, monkeypatch, tmp_path):
    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    entry = history._current_entry()
    scope = repo.scope("demo")
    path = next(path for path, digest in history._files if digest == entry.packing_pdf_sha256)
    original = shipment_documents.original_for_print(repo.ledger, scope, path)
    with pytest.raises(TimeoutError):
        repo.ledger.queue(original, lambda _: (_ for _ in ()).throw(TimeoutError()), reprint=True)
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._print_review.isVisible()
    answers = iter(("job-17", "Spooler-Beleg 17"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: (next(answers), True))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    history._print_review.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._print_review.isHidden()
    assert "Spooler-Beleg 17" in history._details.toPlainText()
    jobs = repo.ledger.jobs(scope)[original.id]
    assert len(jobs) == 2
    assert jobs[-1].job_id == "job-17" and jobs[-1].confirmed is None


def test_t09_mixed_time_sources_and_later_exception(qtbot, monkeypatch, tmp_path):
    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    raw = """<TrackingData><TrackingEvents><Header><TrackingVersion>2</TrackingVersion></Header>
    <Event><ParcelEventId>1</ParcelEventId><IdentCode>A</IdentCode>
    <EventTimestamp>2026-11-09T10:00:00</EventTimestamp><ParcelEventTypeCode>ANA</ParcelEventTypeCode></Event>
    <Event><ParcelEventId>2</ParcelEventId><IdentCode>A</IdentCode>
    <EventTimestamp>2026-11-09T10:00:00Z</EventTimestamp><ParcelEventTypeCode>ANA</ParcelEventTypeCode></Event>
    <Event><ParcelEventId>3</ParcelEventId><IdentCode>A</IdentCode>
    <EventTimestamp>2026-11-11T12:00:00Z</EventTimestamp><ParcelEventTypeCode>XYZ</ParcelEventTypeCode>
    <ParcelEventReasonCode>R1</ParcelEventReasonCode><EventCity>Wien</EventCity></Event>
    </TrackingEvents></TrackingData>""".encode()
    assert repo.import_tracking_counts(raw, invoice_id="demo", mode="LIVE") == (3, 0, 0)
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    history._search.setText("BK-01")
    history._list.setCurrentRow(1)
    detail = history._details.toPlainText()
    assert "09.11.2026 10:00 · ohne Zeitzone" in detail
    assert "09.11.2026 11:00 · Wien" in detail
    assert "XYZ / R1 · Wien" in detail
    assert detail.index("Mit Zeitzone") < detail.index("2026-11-09T10:00:00Z")
    assert detail.index("XYZ / R1") < detail.index("Ohne Zeitzone") < detail.rindex("2026-11-09T10:00:00")
    assert "2026-11-09T10:00:00Z" in detail
    assert "2026-11-09T10:00:00" in detail
    history._list.setCurrentRow(0)
    assert "XYZ" not in history._details.toPlainText()


def test_t09_dst_fallback_in_history(qtbot, monkeypatch, tmp_path):
    dialog, repo = timeline(qtbot, monkeypatch, tmp_path)
    xml = tmp_path / "events.xml"
    xml_feed(xml)
    raw = xml.read_bytes().replace(b"2026-11-10T08:00:00Z", b"2026-10-25T02:55:00+02:00")
    raw = raw.replace(b"2026-11-12T13:00:00", b"2026-10-25T02:05:00+01:00")
    repo.import_tracking_counts(raw, invoice_id="demo", mode="LIVE")
    history = dialog._history
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    history._search.setText("BK-01")
    history._list.setCurrentRow(1)
    detail = history._details.toPlainText()
    assert "Post-Annahme: 25.10.2026 02:55 · Wien (CEST) · XML" in detail
    assert "Zustellung: 25.10.2026 02:05 · Wien (CET) · XML" in detail
    assert detail.index("02:55:00+02:00") < detail.index("02:05:00+01:00")


def test_t13_invoice_button_uses_selected_archive(qtbot, monkeypatch, tmp_path):
    from tests.ui.test_rechnungen_view_smoke import RechnungenView, _build_rechnungen_test_container
    from types import SimpleNamespace
    from xw_office.services.wix.client import WixOrdersClient, WixOrderItem
    from tests.unit.test_shipping_evidence import repository
    from xw_office.services.plc.label_archive import PlcLabelArchive
    from xw_office.services.sevdesk.invoice_client import InvoiceSummary
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog

    container, _ = _build_rechnungen_test_container()
    cache = {"meta": {"wix_order_id": "DEMO", "wix_order_number": "42", "wix_fulfillment_status": "NOT_FULFILLED"},
             "items": [WixOrderItem(sku="BK-01", line_item_id="line-0", name="Bergklang", qty=4),
                       WixOrderItem(sku="AM-02", line_item_id="line-1", name="Alpenmarsch", qty=2)]}
    container.register(WixOrdersClient, lambda _: SimpleNamespace(
        has_credentials=lambda: True, get_cached_plc_order_context=lambda _: cache))
    repo = repository(tmp_path)
    container.register(PlcShipmentRepository, lambda _: repo)
    monkeypatch.setenv("PLC_LABEL_ARCHIVE_DIR", str(tmp_path / "other"))
    monkeypatch.setattr(RechnungenView, "_prime_plc_archive_index", lambda *_: None)
    view = RechnungenView(container)
    qtbot.addWidget(view)
    archive = view._plc_label_archive = PlcLabelArchive(tmp_path)
    seed_deliveries(repo, archive)
    summary = InvoiceSummary(id="demo", invoiceNumber="RE-DEMO-42", order_reference="42")
    view._summaries = [summary]
    view._table.set_data([summary.as_table_row()])
    view._table.select_source_row(0)
    view._update_plc_controls()
    observed = []

    def inspect(dialog):
        dialog.show()
        history = dialog._history
        qtbot.waitUntil(lambda: history._worker is None and dialog._load_worker is not None)
        qtbot.waitUntil(lambda: not dialog._load_worker.isRunning())
        history._search.setText("Bergklang")
        observed.append((dialog._tabs.currentIndex(), [path for path, _ in history._files],
                         [history._list.item(i).text() for i in range(history._list.count())]))
        dialog.reject()

    monkeypatch.setattr(PlcLabelPrintDialog, "exec", inspect)
    view._btn_multi_shipments.click()
    tab, files, hits = observed[0]
    assert tab == 1
    assert len(files) == 4
    assert all(map(Path.is_file, files))
    assert len(hits) == 2 and "C ·" in hits[0] and "A ·" in hits[1]


def test_archive_filter_opens_selected_original(qtbot, monkeypatch, tmp_path):
    from xw_office.ui.modules.rechnungen import plc_evidence_dialog

    dialog, _ = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    opened = []
    monkeypatch.setattr(plc_evidence_dialog.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    history._filter.setCurrentIndex(4)
    assert history._documents.currentIndex() >= 0
    assert history._open.isEnabled()
    history._documents.setCurrentIndex(1)
    selected = history._files[history._documents.currentIndex()][0]
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._files[history._documents.currentIndex()][0] == selected
    history._open.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert opened == [str(selected).replace("\\", "/")]


def test_original_page_with_archive_copy(qtbot, monkeypatch, tmp_path):
    from xw_office.ui.modules.rechnungen import plc_evidence_dialog

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=2, quantities=[4, 2])
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    archive = dialog._label_archive
    make_delivery(repo, archive, "long", ("B", "A"))
    original = next(archive.packing_lists_dir.glob("*.pdf"))
    copy = original.with_name("42 - RE-DEMO-42.pdf")
    copy.write_bytes(original.read_bytes())
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    history._list.setCurrentRow(1)
    assert history._current_entry().package_number == 2
    opened = []
    monkeypatch.setattr(plc_evidence_dialog.QDesktopServices, "openUrl", opened.append)
    history._open.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert Path(opened[0].toLocalFile()) == original
    assert opened[0].fragment() == "page=2"


def test_t09_legacy_record_without_response_time(qtbot, monkeypatch, tmp_path):
    dialog, _ = timeline(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    legacy = replace(history._entries[0], responded_at=None)
    history._render(([legacy], []))
    text = history._details.toPlainText()
    assert "Anlage des Datensatzes" in text
    assert "Reservierung" not in text
    assert "PLC-Antwort" not in text


def partial_delivery_workspace(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, size: tuple[int, int]
) -> tuple["PlcLabelPrintDialog", PlcShipmentRepository]:
    from types import SimpleNamespace
    from xw_office.services.wix.client import WixOrderItem

    meta = {"wix_order_id": "DEMO", "wix_order_number": "42", "wix_fulfillment_status": "NOT_FULFILLED"}
    items = [WixOrderItem(sku="BK-01", line_item_id="line-0", name="Bergklang", qty=10, unit_weight_kg=0.1),
             WixOrderItem(sku="AM-02", line_item_id="line-1", name="Alpenmarsch", qty=2, unit_weight_kg=0.1)]
    client = SimpleNamespace(has_credentials=lambda: True, get_cached_plc_order_context=lambda _: {
        "meta": meta, "items": items
    })
    dialog = workspace(qtbot, monkeypatch, tmp_path, client=client)
    dialog.resize(*size)
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    make_delivery(repo, dialog._label_archive, "partial", ("B", "A"))
    first = repo.list_parcel_evidence(invoice_id="demo")[0]
    assert repo.confirm_parcel_code(shipment_id=first.shipment_id, package_number=1, tracking_code="A")
    assert repo.confirm_parcel_code(shipment_id=first.shipment_id, package_number=2, tracking_code="B")
    xml = tmp_path / "events.xml"
    xml_feed(xml)
    repo.import_tracking_counts(xml.read_bytes(), invoice_id="demo", mode="LIVE")
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    return dialog, repo


def test_t13_rest_after_sku_search(qtbot, monkeypatch, tmp_path, display):
    from PySide6.QtWidgets import QApplication, QLineEdit
    from tests.ui.test_shipping_keyboard import capture, focus
    from tests.ui.shipping_practice import observe_search

    dialog, repo = partial_delivery_workspace(qtbot, monkeypatch, tmp_path, display[1])
    history = dialog._history
    qtbot.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClicks(history._search, "BK-01")
    assert history._list.count() == 1
    assert "Paket 1/2" in history._list.item(0).text()
    assert "Post-Annahme: 10.11.2026 09:00 · Wien" in history._details.toPlainText()
    assert "2026-11-10T08:00:00Z" in history._details.toPlainText()
    observed = observe_search(dialog)
    rest = dialog._rest
    focus(qtbot, rest)
    qtbot.keyClick(rest, Qt.Key.Key_Space)
    assert observed == [("BK-01", 1, 1, True, True)]
    qtbot.waitUntil(lambda: dialog._packing_open_quantities == [6, 0])
    assert dialog._tabs.currentIndex() == 0
    assert dialog._build_reference() == "42-2"
    table = dialog._packing_table
    assert "BK-01" in table.item(1, 0).text()
    assert table.hasFocus()
    assert table.currentColumn() == 2
    qtbot.keyClick(table, Qt.Key.Key_F2)
    editor = QApplication.focusWidget()
    assert isinstance(editor, QLineEdit)
    editor.selectAll()
    qtbot.keyClicks(editor, "4")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: table.item(1, 4).text() == "2")
    assert repo.progress("demo")[0] == {"line-0": 4, "line-1": 2}
    assert len(repo.ledger.jobs(repo.scope("demo"))) == 2
    capture(dialog, display, "partial-followup")
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)


def test_t13_failed_remainder_refresh_blocks_stale_draft(qtbot, monkeypatch, tmp_path):
    from xw_office.ui.modules.rechnungen import plc_label_dialog

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    dialog._tabs.setCurrentIndex(1)
    monkeypatch.setattr(plc_label_dialog, "load_context", lambda *_: (_ for _ in ()).throw(OSError("offline")))
    dialog._rest.click()
    assert not dialog._packing_print_btn.isEnabled()
    qtbot.waitUntil(dialog._retry.isVisible)
    assert not dialog._packing_table.isEnabled()
    assert not dialog._send_btn.isEnabled() and not dialog._step.isEnabled()
    assert not any(dialog._packing_open_quantities)
    assert not dialog._rest.isEnabled()
    assert "offline" in dialog._status.text()
    assert not list(tmp_path.rglob("*.pdf"))


def test_t13_reopen_fully_shipped_invoice_has_no_remainder(qtbot, monkeypatch, tmp_path):
    dialog, _ = timeline(qtbot, monkeypatch, tmp_path)
    dialog.reject()
    reopened = workspace(qtbot, monkeypatch, tmp_path, size=2, quantities=[4, 2])
    qtbot.waitUntil(lambda: reopened._history._worker is None)
    assert reopened._tabs.currentIndex() == 1
    assert not reopened._rest.isEnabled()
    assert not any(reopened._packing_open_quantities)
    assert not reopened._send_btn.isEnabled()
    assert not reopened._packing_print_btn.isEnabled()


def test_t13_pack_tab_rechecks_shared_progress(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=2, quantities=[10, 2])
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    dialog._tabs.setCurrentIndex(1)
    repo = dialog._container.resolve(PlcShipmentRepository)
    make_delivery(repo, dialog._label_archive, "partial", ("B", "A"))
    tabs = dialog._tabs.tabBar()
    qtbot.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(0).center())
    qtbot.waitUntil(lambda: dialog._packing_open_quantities == [6, 0])
    assert dialog._packing_table.item(1, 2).text() == "6"
    assert dialog._build_reference() == "42-2"
    assert dialog._packing_print_btn.isEnabled()
    dialog._packing_table.item(1, 2).setText("4")
    dialog._tabs.setCurrentIndex(1)
    dialog._tabs.setCurrentIndex(0)
    qtbot.waitUntil(lambda: dialog._packing_print_btn.isEnabled())
    assert dialog._packing_table.item(1, 2).text() == "4"
    assert dialog._packing_table.item(1, 4).text() == "2"
    assert len(repo.ledger.jobs(repo.scope("demo"))) == 2


def test_t07_unassigned_code_opens_only_collective_label(qtbot, monkeypatch, tmp_path):
    from xw_office.ui.modules.rechnungen import plc_evidence_dialog

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=2, quantities=[4, 2])
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    make_delivery(repo, dialog._label_archive, "one", ("B", "A"))
    first = repo.list_parcel_evidence(invoice_id="demo")[0]
    assert repo.confirm_parcel_code(shipment_id=first.shipment_id, package_number=1, tracking_code="A")
    make_delivery(repo, dialog._label_archive, "two", ("C",))
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    history._filter.setCurrentIndex(1)
    history._search.setText("B")
    assert history._list.count() == 1
    assert "Code ohne Paketzuordnung" in history._list.item(0).text()
    assert history._current_entry() is None
    assert history._label.isVisible() and history._label.text() == "Sammellabel"
    history._documents.setCurrentIndex(next(i for i, (path, _) in enumerate(history._files)
                                            if path.name == "42-2 - RE-DEMO-42-2.pdf"))
    assert not history._code.isVisible() and not history._confirm.isVisible()
    opened = []
    monkeypatch.setattr(plc_evidence_dialog.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    history._label.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert [Path(path).name for path in opened] == ["42 - RE-DEMO-42.pdf"]
    assert [entry.tracking_code for entry in repo.list_parcel_evidence(invoice_id="demo")] == ["A", "", "C"]
    history._search.setText("XYZ")
    assert not history._list.count()
    assert not history._code.isVisible() and not history._confirm.isVisible()


@pytest.mark.parametrize("search", ["Bergklang", "DEMO-CODE"])
def test_t13_refresh_preserves_list_position(qtbot, monkeypatch, tmp_path, search):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=2, quantity=30)
    dialog.resize(960, 600)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)

    def add_shipment(number):
        key = f"demo-{number}"
        items = [PackingListItem(1, "Bergklang", "BK-01", "1", "wix", "DEMO", "line-0", 30, 1),
                 PackingListItem(1, "Alpenmarsch", "AM-02", "1", "wix", "DEMO", "line-1", 30, 1)]
        reserve_delivery(repo, key, (key, "RE-DEMO-42"), items)
        repo.mark_created(key, tracking_codes=(f"DEMO-CODE-{number}", f"OTHER-{number}"), label_sha256=key)

    for number in range(20):
        add_shipment(number)
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    history._search.setText(search)
    rows = history._list
    assert rows.count() == 20
    rows.setCurrentRow(9)
    rows.verticalScrollBar().setValue(7)
    selected = rows.currentItem().text()
    visible = rows.itemAt(1, 1).text()
    add_shipment(20)
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    assert rows.count() == 21 and history._search.text() == search
    assert rows.currentItem().text() == selected
    assert rows.itemAt(1, 1).text() == visible
    assert selected.split(" · ")[0] in history._details.toPlainText()
    assert not repo.ledger.jobs(repo.scope("demo"))
