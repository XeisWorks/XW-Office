from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.models.base import Base
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.wix.client import WixOrderItem, WixOrdersClient
from xw_office.ui.modules.rechnungen import plc_label_dialog
from xw_office.ui.theme import apply_app_theme


def workspace(qtbot, monkeypatch, tmp_path, status="NOT_FULFILLED", size=3, quantity=3, *, order_id="DEMO", quantities=None, client=None):
    monkeypatch.setenv("PLC_LABEL_ARCHIVE_DIR", str(tmp_path))
    container = Container(AppConfig())
    engine = create_engine(f"sqlite:///{tmp_path}/demo.sqlite")
    Base.metadata.create_all(engine)
    repository = PlcShipmentRepository(sessionmaker(engine, expire_on_commit=False))
    container.register(PlcShipmentRepository, lambda _: repository)
    container.register(SettingKvRepository, lambda _: SimpleNamespace(get_value_json=lambda key: None))
    items = [
        WixOrderItem(line_item_id=f"line-{i}", sku="A-01", name=f"Bergklang {i}", qty=quantity, unit_weight_kg=0.1)
        for i in range(size)
    ]
    if quantities:
        for item, amount in zip(items, quantities, strict=True):
            item.qty = amount
    items.append(WixOrderItem(sku="DIG", name="Download", qty=1, is_digital=True))
    cache = {"meta": {"wix_order_id": order_id, "wix_order_number": "42", "wix_fulfillment_status": status},
             "items": items}
    container.register(WixOrdersClient, lambda _: client or SimpleNamespace(
        has_credentials=lambda: True, get_cached_plc_order_context=lambda ref: cache))
    summary = InvoiceSummary(id="demo", invoiceNumber="RE-DEMO-42", order_reference="42")
    dialog = plc_label_dialog.PlcLabelPrintDialog(container, summary, workspace=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._context.source == "cache", timeout=5000)
    return dialog


def test_t01_single_print(qtbot, tmp_path, monkeypatch):
    jobs = []
    monkeypatch.setattr(plc_label_dialog, "queue_packing_lists", lambda *args: jobs.append(args) or "job")
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1)
    assert dialog._packing_table.item(1, 2).text() == "3"
    assert dialog._packing_table.rowCount() == 2
    for _ in range(2):
        dialog._packing_print_btn.click()
        qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    assert len(jobs) == 1
    assert len(list(tmp_path.rglob("*.pdf"))) == 1


def test_t15_fulfilled(qtbot, tmp_path, monkeypatch):
    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=22)
    assert not dialog._packing_print_btn.isEnabled()
    assert not dialog._step.isEnabled()
    assert not any(dialog._packing_open_quantities)


@pytest.mark.parametrize("theme", ["dark_gold", "light_gold"])
@pytest.mark.parametrize("size", [(960, 600), (1180, 680)])
def test_t14_native(qtbot, tmp_path, monkeypatch, qapp, theme, size):
    apply_app_theme(qapp, theme)
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=100)
    dialog.resize(*size)
    table = dialog._packing_table
    for count in (1, 2, 6, 20):
        dialog._package_count.setValue(count)
        qtbot.wait(35)
        assert dialog.width() == size[0] and dialog.height() == size[1]
        assert table.columnCount() == count + 4
        assert all(not table.isColumnHidden(column) for column in range(2, count + 2))
        assert table.verticalScrollBar().maximum() > 0
        if count == 20:
            table.horizontalScrollBar().setValue(table.horizontalScrollBar().maximum())
            assert table.left.isVisible() and table.right.isVisible()
            assert table.left.columnViewportPosition(0) == 0
            assert table.right.columnViewportPosition(table.columnCount() - 1) == 0
            assert table.right.geometry().right() == table.viewport().geometry().right()
        if count == 2:
            assert table.columnViewportPosition(3) + table.columnWidth(3) <= table.viewport().width()
            screenshots = Path(".tmp/shipping")
            screenshots.mkdir(parents=True, exist_ok=True)
            dialog.grab().save(str(screenshots / f"{theme}-{size[0]}-{dialog.devicePixelRatioF()}.png"))
    qtbot.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert dialog._tabs.currentIndex() == 1


def test_t11_merged_bonus(qtbot, tmp_path, monkeypatch):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=100)
    dialog._package_count.setValue(20)
    table = dialog._packing_table
    table.item(1, 2).setText("1+1")
    table.item(1, 21).setText("2+1")
    dialog._package_count.setValue(1)
    assert table.item(1, 2).text() == "3+2"
    assert table.item(100, 2).text() == "3"
    dialog._weight_edit.setText("nan")
    with pytest.raises(ValueError):
        dialog._build_parcels_and_packing_lists(reference="DEMO", package_type="PC")


def test_t13_search(qtbot, tmp_path, monkeypatch):
    from datetime import datetime
    from xw_office.repositories.plc_shipment import PlcParcelEvidence

    from PySide6.QtWidgets import QApplication
    apply_app_theme(QApplication.instance(), "dark_gold")
    dialog = workspace(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    entries = []
    for index, name in enumerate(("Bergklang", "Alpenmarsch", "Bergklang")):
        entries.append(PlcParcelEvidence(
            shipment_id="one" if index < 2 else "two", reference="DEMO-42",
            status="created", created_at=datetime(2026, 11, 9 + index),
            package_number=2 if index == 1 else 1, package_count=2 if index < 2 else 1,
            weight_kg=None, contents=({"name": name, "quantity": 1},),
            tracking_code=f"CODE-{index}", available_codes=(), code_assignment="operator_confirmed",
            confirmed_at=None, packing_pdf_sha256="",
        ))
    history._render((entries, []))
    assert dialog._tabs.currentIndex() == 1
    history._search.setText("Bergklang")
    assert history._list.count() == 2
    assert "CODE-2" in history._details.toPlainText()
    history._list.setCurrentRow(1)
    assert "CODE-0" in history._details.toPlainText()
    dialog.resize(1180, 680)
    qtbot.wait(50)
    dialog.grab().save(".tmp/shipping/history.png")


def test_t12_sevdesk(qtbot, tmp_path, monkeypatch):
    from decimal import Decimal
    from xw_office.services.invoice_processing.context import InvoiceWorkContext, InvoiceWorkPosition

    monkeypatch.setenv("PLC_LABEL_ARCHIVE_DIR", str(tmp_path))
    container = Container(AppConfig())
    engine = create_engine(f"sqlite:///{tmp_path}/demo.sqlite")
    Base.metadata.create_all(engine)
    container.register(PlcShipmentRepository, lambda _: PlcShipmentRepository(sessionmaker(engine)))
    container.register(SettingKvRepository, lambda _: SimpleNamespace(get_value_json=lambda key: None))
    summary = InvoiceSummary(id="manual", invoiceNumber="RE-DEMO")
    positions = tuple(InvoiceWorkPosition(
        str(index), index, "part", "A-01", "part", name, "", Decimal(3), kind, True,
    ) for index, (name, kind) in enumerate([("Bergklang", "product"), ("Service", "service")]))
    context = InvoiceWorkContext(summary, "sevdesk_only", positions=positions, positions_loaded=True)
    container.register(plc_label_dialog.InvoiceProcessingService,
                       lambda _: SimpleNamespace(load_invoice_work_context=lambda *args, **kwargs: context))
    dialog = plc_label_dialog.PlcLabelPrintDialog(container, summary, workspace=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._context.source == "sevdesk")
    _, contexts = dialog._build_parcels_and_packing_lists(reference="RE-DEMO", package_type="PC", list_only=True)
    assert [item.name for item in contexts[0].items] == ["Bergklang"]
    assert contexts[0].weight_kg is None
    import fitz
    jobs = []
    monkeypatch.setattr(plc_label_dialog, "queue_packing_lists", lambda *args: jobs.append(args) or "job")
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    with fitz.open(jobs[0][1]) as pdf:
        text = pdf[0].get_text()
        assert "3\nBergklang · A-01" in text
        assert "Service" not in text
    with pytest.raises(ValueError):
        dialog._build_parcels_and_packing_lists(reference="RE-DEMO", package_type="PC")


def test_t10_review_separate_approval(qtbot, monkeypatch, tmp_path, qapp):
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview
    from PySide6.QtWidgets import QInputDialog

    apply_app_theme(qapp, "dark_gold")
    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=4)
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: review.release.isEnabled())
    assert review.table.item(0, 4).text() == "3"
    assert not dialog._packing_print_btn.isEnabled()
    review.grab().save(".tmp/shipping/review.png")
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args: (2, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("Nachlieferung bestätigt", True))
    review.release.click()
    qtbot.waitUntil(lambda: bool(dialog._release_id))
    assert dialog._packing_open_quantities == [2, 0, 0, 0]
    assert dialog._packing_print_btn.isEnabled()
    assert not dialog._container.resolve(PlcShipmentRepository).progress("demo")[0]


def test_t14_keyboard_edit(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QLineEdit

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1)
    table = dialog._packing_table
    table.setCurrentCell(1, 2)
    table.setFocus()
    qtbot.keyClick(table, Qt.Key.Key_F2)
    editor = table.findChild(QLineEdit)
    assert editor is not None
    editor.setText("2")
    qtbot.keyClick(editor, Qt.Key.Key_Escape)
    qtbot.wait(30)
    assert table.item(1, 2).text() == "3"
    qtbot.keyClick(table, Qt.Key.Key_F2)
    editor = table.findChild(QLineEdit)
    editor.setText("2")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.wait(30)
    assert table.item(1, 2).text() == "2"
    assert not list(tmp_path.rglob("*.pdf"))
    assert dialog.isVisible()


def scan_first_package(qtbot, history, shipment):
    history._search.setText("BK-01")
    assert history._current_entry().package_number == 1
    assert history._package.count() == 1
    assert history._package.currentData() == (shipment, 1)
    history._search.setText("XYZ")
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    history._search.clear()
    assert history._package.count() == 2
    assert history._confirm.isEnabled()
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


@pytest.mark.parametrize("confirmed", [True, False])
def test_t14_scanner_reopen(qtbot, monkeypatch, tmp_path, confirmed):
    from dataclasses import asdict
    from PySide6.QtWidgets import QMessageBox
    from xw_office.services.plc.packing_list import PackingListItem
    from xw_office.ui.modules.rechnungen.plc_evidence_dialog import PlcEvidenceDialog

    dialog = workspace(qtbot, monkeypatch, tmp_path)
    repo = dialog._container.resolve(PlcShipmentRepository)
    items = [PackingListItem(1, name, sku, "1", "wix", "DEMO", f"line-{i}", 3, 1)
             for i, (name, sku) in enumerate((("Bergklang", "BK-01"), ("Alpenmarsch", "AM-02")))]
    repo.reserve(request_key="demo", invoice_id="demo", invoice_number="RE-DEMO-42",
                 reference="42", mode="LIVE", transport="webservice", product_code="10", country_iso2="AT",
                 parcel_snapshots=tuple({"contents": [asdict(item)]} for item in items))
    repo.mark_created("demo", tracking_codes=("B", "A"), label_sha256="hash")
    initial = repo.list_parcel_evidence(invoice_id="demo", mode="LIVE")
    assert [entry.tracking_code for entry in initial] == ["", ""]
    shipment = initial[0].shipment_id
    if confirmed:
        repo.confirm_parcel_code(shipment_id=shipment, package_number=1, tracking_code="A")
    history = PlcEvidenceDialog(repo, invoice_id="demo", invoice_number="RE-DEMO-42",
                                mode="LIVE", archive=dialog._label_archive, reference="42")
    qtbot.addWidget(history)
    history.show()
    history.activateWindow()
    qtbot.waitUntil(history.isActiveWindow)
    qtbot.waitUntil(lambda: history._worker is None)
    assert history._current_entry().package_number == (2 if confirmed else 1)
    assert history._package.count() == (1 if confirmed else 2)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args))
    if not confirmed:
        scan_first_package(qtbot, history, shipment)
    else:
        history._code.setFocus()
    scan_remaining_codes(qtbot, history, repo)
    assert len(errors) == 2
    before = repo.list_parcel_evidence(invoice_id="demo", mode="LIVE")
    assert repo.confirm_parcel_code(shipment_id=shipment, package_number=2, tracking_code="B")
    assert repo.list_parcel_evidence(invoice_id="demo", mode="LIVE") == before
    assert history._package.count() == 0
    assert [entry.tracking_code for entry in repo.list_parcel_evidence(invoice_id="demo")] == ["A", "B"]
    assert not list(tmp_path.rglob("*.pdf"))


def test_t11_move_undo(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QInputDialog
    from xw_office.ui.modules.rechnungen.shipping_workspace import move

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=10)
    table = dialog._packing_table
    dialog._package_count.setValue(2)
    table.item(1, 2).setText("3+1")
    table.setCurrentCell(1, 2)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args: (2, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("2+1", True))
    move(dialog)
    assert [table.item(1, column).text() for column in (2, 3)] == ["1", "2+1"]
    qtbot.keyClick(dialog, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert [table.item(1, column).text() for column in (2, 3)] == ["3+1", "0"]
    dialog._delete_parcel(1)
    assert dialog._package_count.value() == 1
    qtbot.keyClick(dialog, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert dialog._package_count.value() == 2
    assert table.item(1, 2).text() == "3+1"


def test_t03_bonus_weight(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1)
    dialog._packing_items[0].qty = 10
    dialog._packing_open_quantities = [10]
    dialog._context.bonus_limit = 1
    dialog._rebuild_parcel_controls()
    dialog._packing_table.item(1, 2).setText("10+1")
    dialog._weight_edit.setText("1,0")
    with pytest.raises(ValueError, match="Warengewicht"):
        dialog._build_parcels_and_packing_lists(reference="42", package_type="PC")
    dialog._weight_edit.setText("1,2")
    _, contexts = dialog._build_parcels_and_packing_lists(reference="42", package_type="PC")
    assert contexts[0].items[0].quantity == 11
    assert contexts[0].items[0].base == 10
    dialog._customer_type_b2c.setChecked(True)
    assert not dialog._packing_print_btn.isEnabled()
    dialog._customer_type_b2b.setChecked(True)
    dialog._packing_table.item(1, 2).setText("10+2")
    assert not dialog._packing_print_btn.isEnabled()


def pause_first_call(monkeypatch, target, name):
    from threading import Event

    callback = getattr(target, name)
    started, release = Event(), Event()

    def delayed(*args, **kwargs):
        result = callback(*args, **kwargs)
        if not started.is_set():
            started.set()
            assert release.wait(5)
        return result

    monkeypatch.setattr(target, name, delayed)
    return started, release


@pytest.mark.parametrize("packages", [1, 2])
def test_t05_changed_weight_while_checking_printed_list(qtbot, monkeypatch, tmp_path, packages):
    from xw_office.services.plc import shipment_documents

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    jobs = []
    monkeypatch.setattr(plc_label_dialog, "queue_packing_lists", lambda *args: jobs.append(args) or "job")
    dialog._weight_edit.setText("1,2")
    weight = dialog._weight_edit
    if packages == 2:
        dialog._package_count.setValue(2)
        for column in (2, 3):
            dialog._packing_table.item(1, column).setText("5")
        for edit in dialog._parcel_weight_edits:
            edit.setText("1,2")
        weight = dialog._parcel_weight_edits[0]
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    previous = dialog._status.text()
    started, release = pause_first_call(monkeypatch, shipment_documents, "check_printed")
    dialog._step.click()
    qtbot.waitUntil(started.is_set)
    weight.setText("1,5")
    try:
        assert "bereits eingereiht" not in dialog._status.text()
    finally:
        release.set()
    qtbot.waitUntil(lambda: "veraltet" in dialog._status.text(), timeout=2000)
    weight.setText("1,2")
    qtbot.waitUntil(lambda: "bereits eingereiht" in dialog._status.text())
    weight.setText("1,5")
    assert "bereits eingereiht" not in dialog._status.text()
    qtbot.waitUntil(lambda: "veraltet" in dialog._status.text())
    weight.setText("1,2")
    qtbot.waitUntil(lambda: "bereits eingereiht" in dialog._status.text())
    dialog._primary_order_number.setText("DEMO-2")
    assert "bereits eingereiht" not in dialog._status.text()
    qtbot.waitUntil(lambda: "veraltet" in dialog._status.text())
    weight.setText("1,2")
    dialog._step.click()
    assert dialog._status.text() == previous
    assert len(jobs) == 1
    repo = dialog._container.resolve(PlcShipmentRepository)
    assert not repo.list_parcel_evidence(invoice_id="demo")


@pytest.mark.parametrize("operation", ["print", "label", "save", "preview", "finalize"])
def test_t06_edit_during_output(qtbot, monkeypatch, tmp_path, operation):
    from tests.ui.test_shipping_dispatch import simulated_dispatch
    from xw_office.ui.modules.rechnungen import shipping_workspace

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    table = dialog._packing_table
    table.item(1, 2).setText("9")
    table.item(1, 2).setText("10")
    target, method = {
        "preview": (shipping_workspace.documents, "preview"),
        "finalize": (dialog, "_finalize_shipment"),
    }.get(operation, (dialog, "_verify_current_draft"))
    started, release = pause_first_call(monkeypatch, target, method)
    if operation == "print":
        dialog._packing_print_btn.click()
    elif operation in ("preview", "save"):
        shipping_workspace.output(dialog, operation == "preview")
    else:
        dialog._step.click()
        dialog._send_btn.click()
    qtbot.waitUntil(started.is_set)
    try:
        table.setCurrentCell(1, 2)
        qtbot.keyClick(table, Qt.Key.Key_F2)
        qtbot.keyClick(dialog, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        qtbot.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert dialog._tabs.currentIndex() == 0
        assert not table.isEnabled()
        assert not dialog._step.isEnabled()
        assert not dialog._weight_edit.isEnabled()
        assert not dialog._send_btn.isEnabled()
        assert not dialog._packing_print_btn.isEnabled()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert table.item(1, 2).text() == "10"
    assert len(jobs) == int(operation in ("label", "print", "finalize"))
    assert len(calls) == int(operation in ("label", "finalize"))
    assert repo.progress("demo")[0] == ({"line-0": 10} if calls else {})
    assert table.isEnabled() and dialog._step.isEnabled()


def test_t13_switch_while_loading(qtbot, monkeypatch, tmp_path):
    from xw_office.ui.modules.rechnungen.plc_evidence_dialog import PlcEvidenceDialog

    first = workspace(qtbot, monkeypatch, tmp_path)
    qtbot.waitUntil(lambda: first._history._worker is None)
    repo = first._container.resolve(PlcShipmentRepository)
    entered, release = pause_first_call(monkeypatch, repo, "list_parcel_evidence")
    first._history._reload()
    qtbot.waitUntil(entered.is_set)
    first.reject()
    other = PlcEvidenceDialog(repo, invoice_id="other", invoice_number="RE-OTHER", mode="LIVE",
                              archive=first._label_archive, reference="OTHER")
    qtbot.addWidget(other)
    other.show()
    qtbot.waitUntil(lambda: other._worker is None)
    release.set()
    qtbot.waitUntil(lambda: first._history._worker is None)
    assert other._invoice_id == "other"
    assert not other._files and not other._entries
    assert not other._open.isEnabled()


def test_t02_followup_dialog(qtbot, monkeypatch, tmp_path):
    from dataclasses import asdict
    from xw_office.services.plc.packing_list import PackingListItem

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1)
    repo = dialog._container.resolve(PlcShipmentRepository)
    item = PackingListItem(4, "Bergklang", "A-01", "4", "wix", "DEMO", "line-0", 10, 4)
    repo.reserve(request_key="first", invoice_id="demo", invoice_number="RE-DEMO-42",
                 reference="42", mode="LIVE", transport="webservice", product_code="10", country_iso2="AT",
                 parcel_snapshots=({"contents": [asdict(item)]},))
    repo.mark_created("first", tracking_codes=("A",), label_sha256="hash")
    dialog.reject()
    second = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    assert second._packing_table.item(1, 2).text() == "6"
    assert second._package_count.value() == 1
    assert second._build_reference() == "42-2"
    assert second._packing_invoice_number() == "RE-DEMO-42-2"
    second.reject()
    for order_id, quantity in (("OTHER", 10), ("DEMO", 12)):
        changed = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=quantity, order_id=order_id)
        assert not any(changed._packing_open_quantities)
        assert not changed._step.isEnabled()
        changed.reject()
    (tmp_path / "42 - RE-DEMO-42.pdf").write_bytes(b"early label")
    conflict = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    assert not any(conflict._packing_open_quantities)
    assert not conflict._packing_print_btn.isEnabled()
    assert not conflict._step.isEnabled()


def test_t12_non_eu_partial_checks(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    dialog._address_edit.setPlainText("Beispiel\nTeststraße 1\n8000 Zürich\nSchweiz")
    dialog._step.click()
    dialog._recipient_email.setText("demo@example.invalid")
    dialog._packing_table.item(1, 2).setText("4")
    dialog._weight_edit.setText("1,0")
    dialog._customs_table.item(0, 4).setText("20")
    warnings, sent = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(dialog, "_confirm_allocation_warnings", lambda **kwargs: True)
    monkeypatch.setattr(dialog, "_start_send", lambda *args: sent.append(args))
    dialog._send_to_plc()
    assert not sent and warnings
    dialog._customs_table.item(0, 2).setText("4")
    dialog._send_to_plc()
    assert len(sent) == 1, warnings
    assert sent[0][0].country_group == "NON_EU"
    dialog._package_count.setValue(2)
    dialog._send_to_plc()
    assert len(sent) == 1


def test_t09_timeline_sources(qtbot, monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from xw_office.repositories.plc_shipment import PlcParcelEvidence
    from xw_office.services.post_tracking import PostTrackingEvent

    dialog = workspace(qtbot, monkeypatch, tmp_path)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    history.set_invoice_dates("2026-11-08", "2026-11-09")
    entries = []
    for number, codes in enumerate([("AVI",), ("ANI", "ANA", "ZUS", "XYZ"), ("ZUS",)], 1):
        events = tuple(PostTrackingEvent(
            f"CODE-{number}", str(index), datetime(2026, 11, 9 + index, 10), code, "",
            "", "", "", "digest", f"2026-11-{9 + index:02}T10:00:00",
        ) for index, code in enumerate(codes))
        entries.append(PlcParcelEvidence(
            "shipment", "DEMO-42", "created", datetime(2026, 11, 8), number, 3, None,
            (), f"CODE-{number}", (), "operator_confirmed", None, "", events,
            responded_at=datetime(2026, 11, 9, 7, tzinfo=timezone.utc),
        ))
    history._render((entries, []))
    assert "2026-11-08" in history._dates.text() and "2026-11-09" in history._dates.text()
    assert "Angekündigt" in history._details.toPlainText()
    assert "08:00 · Wien" in history._details.toPlainText()
    history._list.setCurrentRow(1)
    assert "Annahme im Ausland" in history._details.toPlainText()
    assert "XYZ" in history._details.toPlainText()
    history._list.setCurrentRow(2)
    assert "Annahmezeit unbekannt" in history._details.toPlainText()
    assert "XYZ" not in history._details.toPlainText()
    assert "2026-11-09T10:00:00" in history._details.toPlainText()


def test_t11_long_names_and_missing_weight(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    from xw_office.ui.modules.rechnungen import shipping_workspace

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=100)
    item = dialog._packing_items[0]
    item.name = "Langer Titel · " * 18
    item.unit_weight_kg = 0
    dialog._rebuild_parcel_controls()
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog._auto_distribute_by_weight()
    assert item.name.strip() in warnings[-1]
    from PySide6.QtWidgets import QDialog, QInputDialog
    monkeypatch.setattr(QDialog, "exec", lambda *_: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *_: (0.1, True))
    shipping_workspace.article(dialog, 1, 0)
    assert item.unit_weight_kg == 0.1
    for index, row in enumerate(dialog._packing_items[:-1]):
        row.sku = f"SKU-{index // 2}"
    monkeypatch.setattr(shipping_workspace, "confirm_distribution", lambda *_: False)
    dialog._auto_distribute_by_weight()
    assert dialog._package_count.value() == 1
    monkeypatch.setattr(shipping_workspace, "confirm_distribution", lambda *_: True)
    dialog._auto_distribute_by_weight()
    assert dialog._package_count.value() > 1
    table = dialog._packing_table
    for row in range(1, 101):
        assert sum(int(table.item(row, col).text()) for col in range(2, 2 + dialog._package_count.value())) == 3
    table.item(1, 2).setText("4")
    assert not dialog._packing_print_btn.isEnabled()
    assert table.currentRow() == 1


def test_t03_distribution_preserves_partial_and_bonus(qtbot, monkeypatch, tmp_path):
    from xw_office.ui.modules.rechnungen import shipping_workspace

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=2, quantity=10)
    table = dialog._packing_table
    dialog._packing_items[0].unit_weight_kg = 1.0
    dialog._packing_items[1].unit_weight_kg = 1.0
    dialog._packing_items[1].sku = "A-02"
    table.item(1, 2).setText("4+1")
    proposals = []
    monkeypatch.setattr(shipping_workspace, "confirm_distribution", lambda _, weights: proposals.append(weights) or True)
    dialog._auto_distribute_by_weight()
    assert proposals == [[10.0, 5.0]]
    assert dialog._package_count.value() == 2
    assert [table.item(1, col).text() for col in (2, 3)] == ["0", "4+1"]
    assert table.item(1, 5).text() == "6"
    assert [edit.text() for edit in dialog._parcel_weight_edits] == ["", ""]
    with pytest.raises(ValueError, match="Gewicht"):
        dialog._build_parcels_and_packing_lists(reference="42", package_type="PC", allow_partial=True)
    for edit, value in zip(dialog._parcel_weight_edits, ("10,8", "5,8")):
        edit.setText(value)
    _, contexts = dialog._build_parcels_and_packing_lists(reference="42", package_type="PC", allow_partial=True)
    assert [context.items[0].quantity for context in contexts] == [10, 5]
    assert contexts[1].items[0].bonus == 1


def test_t15_foreign_cache_reference_stays_blocked(qtbot, monkeypatch, tmp_path):
    client = SimpleNamespace(
        has_credentials=lambda: True,
        get_cached_plc_order_context=lambda _: {
            "meta": {"wix_order_number": "OTHER", "wix_order_id": "foreign", "wix_fulfillment_status": "NOT_FULFILLED"},
            "items": [WixOrderItem(sku="A-01", line_item_id="one", name="Bergklang", qty=10)],
        },
    )
    dialog = workspace(qtbot, monkeypatch, tmp_path, client=client)
    assert not any(dialog._packing_open_quantities)
    assert not dialog._packing_print_btn.isEnabled()
    assert not dialog._step.isEnabled()
    assert not dialog._send_btn.isEnabled()
    assert not dialog._release_id


def test_t11_full_edit_cycle(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QInputDialog
    from xw_office.ui.modules.rechnungen import shipping_workspace

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=100, quantity=10)
    table = dialog._packing_table
    for index, row in enumerate(dialog._packing_items[:-1]):
        row.sku = f"SKU-{index // 2}"
        row.unit_weight_kg = 0.1
    dialog._packing_items[0].name = "ÄÖÜ · Langer Titel " * 18
    dialog._rebuild_parcel_controls()
    dialog._package_count.setValue(20)
    assert not dialog._packing_print_btn.isEnabled()
    for row in range(1, 101):
        table.item(row, 2).setText("0")
        table.item(row, 2 + (row - 1) // 5).setText("10")
    table.item(1, 2).setText("10+1")
    assert dialog._packing_print_btn.isEnabled()
    table.setCurrentCell(1, 2)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args: (20, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("4+1", True))
    shipping_workspace.move(dialog)
    assert table.item(1, 21).text() == "4+1"
    dialog._delete_parcel(19)
    assert dialog._package_count.value() == 19
    assert table.item(1, 2).text() == "10+1"
    shipping_workspace.undo(dialog)
    assert dialog._package_count.value() == 20
    assert table.item(1, 21).text() == "4+1"
    for edit in dialog._parcel_weight_edits:
        edit.setText("6")
    dialog._parcel_weight_edits[-1].setText("12,01")
    with pytest.raises(ValueError, match="12-kg"):
        dialog._build_parcels_and_packing_lists(reference="42", package_type="PC")
    dialog._package_count.setValue(1)
    assert table.item(1, 2).text() == "10+1"
    assert all(table.item(row, 2).text() == "10" for row in range(2, 101))
    assert not dialog._weight_edit.text()
    assert len({item.line_item_id for item in dialog._packing_items[:-1]}) == 100
    assert not list(tmp_path.rglob("*.pdf"))


@pytest.mark.parametrize("raw", ["{", '{"orders":{"42":{"line:line-0":-1}}}', '{"orders":{"42":null}}'])
def test_unreadable_progress_blocks_packing(qtbot, monkeypatch, tmp_path, raw):
    from xw_office.services.plc.partial_fulfillment import PartialFulfillmentStore

    monkeypatch.setattr(PartialFulfillmentStore, "_read_local", lambda _: raw)
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    assert not any(dialog._packing_open_quantities)
    assert not dialog._packing_print_btn.isEnabled()
    assert not dialog._step.isEnabled()
    assert not dialog._send_btn.isEnabled()
