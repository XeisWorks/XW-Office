"""Native keyboard paths in the packing and historical review dialogs."""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit

from tests.ui.test_shipping_workspace import workspace
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.ui.modules.rechnungen.article_review import ArticleReview
from xw_office.ui.theme import apply_app_theme


@pytest.fixture(params=[("dark_gold", (960, 600)), ("dark_gold", (1180, 680)),
                        ("light_gold", (960, 600)), ("light_gold", (1180, 680))])
def display(request, qapp):
    apply_app_theme(qapp, request.param[0])
    return request.param


def focus(qtbot, target):
    for _ in range(40):
        current = QApplication.focusWidget()
        if current == target:
            return
        assert current is not None
        qtbot.keyClick(current, Qt.Key.Key_Tab)
        qtbot.wait(2)
    pytest.fail(f"Cannot reach {target} with Tab")


def capture(dialog, display, name):
    theme, size = display
    assert (dialog.width(), dialog.height()) == size
    assert dialog.devicePixelRatioF() in (1, 1.25, 1.5)
    root = Path(".tmp/shipping")
    root.mkdir(exist_ok=True, parents=True)
    dialog.grab().save(str(root / f"{name}-{theme}-{size[0]}-{dialog.devicePixelRatioF()}.png"))


def test_t14_pack_keyboard(qtbot, monkeypatch, tmp_path, display):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=100)
    dialog.resize(*display[1])
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    table = dialog._packing_table
    item = dialog._packing_items[0]
    item.name = "ÄÖÜ · Langer Artikelname " * 12
    dialog._rebuild_parcel_controls()
    assert item.name.strip() in table.item(1, 0).toolTip()
    assert "Paket 1" in table.item(1, 2).data(Qt.ItemDataRole.AccessibleTextRole)
    focus(qtbot, dialog._package_count)
    for count in (2, 6, 20):
        qtbot.keyClick(dialog._package_count, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        qtbot.keyClicks(dialog._package_count, str(count))
        qtbot.keyClick(dialog._package_count, Qt.Key.Key_Return)
        assert dialog._package_count.value() == count
        assert dialog.isVisible()
        if count == 2:
            assert table.columnViewportPosition(3) + table.columnWidth(3) <= table.viewport().width()
            capture(dialog, display, "pack-two")
    focus(qtbot, table)
    assert table.currentRow() == 1
    assert table.currentColumn() == 3
    for _ in range(18):
        qtbot.keyClick(table, Qt.Key.Key_Right)
    assert table.currentColumn() == 21
    assert table.horizontalScrollBar().value() > 0
    assert table.visualRect(table.currentIndex()).right() < table.viewport().width() - table.right.width()
    assert table.left.isVisible() and table.right.isVisible()
    qtbot.keyClick(table, Qt.Key.Key_F2)
    editor = QApplication.focusWidget()
    assert isinstance(editor, QLineEdit)
    editor.selectAll()
    qtbot.keyClicks(editor, "1")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: table.item(1, 21).text() == "1")
    qtbot.keyClick(table, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert table.item(1, 21).text() == "0"
    qtbot.keyClick(table, Qt.Key.Key_PageDown)
    assert table.verticalScrollBar().value() > 0
    capture(dialog, display, "pack-keyboard")
    focus(qtbot, dialog._package_count)
    qtbot.keyClick(dialog._package_count, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClicks(dialog._package_count, "1")
    qtbot.keyClick(dialog._package_count, Qt.Key.Key_Return)
    assert dialog._package_count.value() == 1
    assert table.item(1, 2).text() == "3"
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    assert not list(tmp_path.rglob("*.pdf"))


def test_t14_review_keyboard(qtbot, monkeypatch, tmp_path, display):
    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=22)
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    # Keep logical test dimensions independent of the Windows desktop resolution.
    review.setFixedSize(*display[1])
    review.show()
    review.activateWindow()
    qtbot.waitUntil(review.isActiveWindow)
    qtbot.waitUntil(lambda: review.table.rowCount() == 22)
    focus(qtbot, review.table)
    qtbot.keyClick(review.table, Qt.Key.Key_Down)
    assert review.table.currentRow() == 1
    qtbot.keyClick(review.table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert len(review.table.selectionModel().selectedRows()) == 2
    qtbot.keyClick(review.table, Qt.Key.Key_PageDown)
    assert review.table.verticalScrollBar().value() > 0
    assert review.release.isEnabled() and review.release.isVisible()
    focus(qtbot, review.release)
    qtbot.keyClick(review.release, Qt.Key.Key_Return)
    assert review.isVisible()
    assert not dialog._release_id
    capture(review, display, "review-keyboard")
    qtbot.keyClick(review, Qt.Key.Key_Escape)
    assert not review.isVisible()
    repo = dialog._container.resolve(PlcShipmentRepository)
    assert not repo.ledger.changes(repo.scope("demo"), "release")
    assert not repo.ledger.jobs(repo.scope("demo"))


def test_t14_dispatch_keyboard(qtbot, monkeypatch, tmp_path, display):
    from tests.ui.test_shipping_dispatch import simulated_dispatch

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    calls, jobs = [], []
    simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    dialog.resize(*display[1])
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    focus(qtbot, dialog._weight_edit)
    qtbot.keyClick(dialog._weight_edit, Qt.Key.Key_Return)
    assert not calls and not jobs
    focus(qtbot, dialog._packing_print_btn)
    qtbot.keyClick(dialog._packing_print_btn, Qt.Key.Key_Return)
    assert not calls and not jobs
    focus(qtbot, dialog._step)
    qtbot.keyClick(dialog._step, Qt.Key.Key_Space)
    assert dialog._send_btn.isVisible()
    qtbot.wait(50)
    table = dialog._packing_table
    assert table.columnViewportPosition(2) + table.columnWidth(2) <= table.viewport().width() - table.right.width()
    assert not any(label.text() == "Kundentyp:" for label in dialog._plc_panel.findChildren(QLabel))
    focus(qtbot, dialog._send_btn)
    qtbot.keyClick(dialog._send_btn, Qt.Key.Key_Return)
    assert not calls and not jobs
    capture(dialog, display, "dispatch-keyboard")
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    assert not list(tmp_path.rglob("*.pdf"))


def test_t13_highlights_each_matching_article(qtbot, monkeypatch, tmp_path, display):
    from dataclasses import replace
    from tests.ui.test_shipping_timeline import partial_delivery_workspace

    dialog, _ = partial_delivery_workspace(qtbot, monkeypatch, tmp_path, display[1])
    history = dialog._history
    entry = history._entries[0]
    article = entry.contents[0]
    second = {**article, "name": "Bergklang · zweite Zeile", "line_item_id": "line-2"}
    history._render(([replace(entry, contents=(article, second))], []))
    qtbot.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClicks(history._search, "BK-01")
    details = history._details
    assert "Zugestellt · XML" in details.toPlainText()
    assert details.verticalScrollBar().value() == 0
    assert [mark.cursor.selectedText() for mark in details.extraSelections()] == ["BK-01", "BK-01"]
    assert history._search.hasFocus()
    capture(dialog, display, "sku-matches")
    history._search.setText("zweite Zeile")
    assert [mark.cursor.selectedText() for mark in details.extraSelections()] == ["zweite Zeile"]
    history._search.clear()
    assert not details.extraSelections()
