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


def workspace(qtbot, monkeypatch, tmp_path, status="NOT_FULFILLED", size=3):
    monkeypatch.setenv("PLC_LABEL_ARCHIVE_DIR", str(tmp_path))
    container = Container(AppConfig())
    engine = create_engine(f"sqlite:///{tmp_path}/demo.sqlite")
    Base.metadata.create_all(engine)
    repository = PlcShipmentRepository(sessionmaker(engine, expire_on_commit=False))
    container.register(PlcShipmentRepository, lambda _: repository)
    container.register(SettingKvRepository, lambda _: SimpleNamespace(get_value_json=lambda key: None))
    items = [
        WixOrderItem(line_item_id=f"line-{i}", sku="A-01", name=f"Bergklang {i}", qty=3, unit_weight_kg=0.1)
        for i in range(size)
    ]
    items.append(WixOrderItem(sku="DIG", name="Download", qty=1, is_digital=True))
    cache = {"meta": {"wix_order_id": "DEMO", "wix_order_number": "42", "wix_fulfillment_status": status},
             "items": items}
    container.register(WixOrdersClient, lambda _: SimpleNamespace(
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
