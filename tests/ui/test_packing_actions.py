"""Invoice-local actions and the accessibility data for an editable packing draft."""
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt

from tests.ui.test_shipping_workspace import workspace
from tests.ui.test_shipping_keyboard import display as display


def test_pack_accessible_text_tracks_changed_cells(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    table = dialog._packing_table
    table.item(1, 2).setText("4")
    role = Qt.ItemDataRole.AccessibleTextRole
    assert "Bergklang 0" in table.item(1, 2).data(role)
    assert table.item(1, 2).data(role).endswith("Paket 1 4")
    assert "Offen 10" in table.item(1, 1).data(role)
    assert "Rest 6" in table.item(1, 4).data(role)


def test_late_context_preserves_existing_draft(qtbot, monkeypatch, tmp_path):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    table = dialog._packing_table
    table.item(1, 2).setText("4")
    dialog._weight_edit.setText("0,8")
    dialog._on_context_loaded(dialog._context)
    assert table.item(1, 2).text() == "4"
    assert table.item(1, 4).text() == "6"
    assert dialog._weight_edit.text() == "0,8"
    assert dialog._packing_print_btn.isEnabled()


@pytest.mark.parametrize("changes", [{"sku": "OTHER"}, {"name": "Alpenmarsch"}, {"custom_piece_titles": ["Titel"]}])
def test_t02_changed_position_needs_new_draft(qtbot, monkeypatch, tmp_path, changes):
    from PySide6.QtWidgets import QDialog
    from xw_office.ui.modules.rechnungen import shipping_workspace

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    table = dialog._packing_table
    table.item(1, 2).setText("4")
    monkeypatch.setattr(QDialog, "exec", lambda *_: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(shipping_workspace.QDesktopServices, "openUrl", lambda *_: True)
    shipping_workspace.output(dialog, True)
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)
    assert dialog._confirmed_split
    context = dialog._context
    updated = context.items[0].model_copy(update=changes)
    dialog._on_context_loaded(replace(context, items=[updated, *context.items[1:]]))
    assert dialog._confirmed_split is None
    assert table.item(1, 2).text() == "10"
    shipping_workspace.undo(dialog)
    assert table.item(1, 2).text() == "10"
    assert not list(tmp_path.rglob("*.pdf"))


def test_explicit_bonus_proposal(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    from xw_office.ui.widgets.actions import ActionButton

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=2, quantity=20)
    table = dialog._packing_table
    table.item(1, 2).setText("10+1")
    button = next(b for b in dialog.findChildren(ActionButton) if b.text() == "Gratisstücke vorschlagen")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Cancel)
    button.click()
    assert table.item(2, 2).text() == "20"
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    button.click()
    assert table.item(1, 2).text() == "10+1"
    assert table.item(2, 2).text() == "20+2"
    assert table.item(1, 4).text() == "10"
    assert dialog._packing_print_btn.isEnabled()
    dialog._customer_type_b2c.setChecked(True)
    assert not button.isEnabled()
    assert not list(tmp_path.rglob("*.pdf"))


def test_new_source_clears_undo_history(qtbot, monkeypatch, tmp_path):
    from dataclasses import replace
    from xw_office.ui.modules.rechnungen.shipping_workspace import undo

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    table = dialog._packing_table
    table.item(1, 2).setText("4")
    dialog._on_context_loaded(replace(dialog._context, blocked="Historie lückenhaft", open_quantities=[0, 0]))
    undo(dialog)
    assert table.item(1, 2).text() == "0"
    assert not dialog._packing_print_btn.isEnabled()
    assert not dialog._bonus_proposal.isEnabled()


def test_t14_article_details(qtbot, monkeypatch, tmp_path, display):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit

    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    dialog.resize(*display[1])
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    item = dialog._packing_items[0]
    item.name = "Bergklang · ÄÖÜ · Langer Titel " * 120 + "Schluss"
    dialog._rebuild_parcel_controls()
    table = dialog._packing_table
    table.setCurrentCell(1, 2)
    table.setFocus()
    findings = []

    def inspect():
        details = QApplication.activeModalWidget()
        if details is None:
            return
        try:
            text = details.findChild(QPlainTextEdit)
            if text is None:
                return
            bar = text.verticalScrollBar()
            for _ in range(5):
                qtbot.keyClick(text, Qt.Key.Key_PageDown)
            findings.append((text.toPlainText(), details.findChild(QLabel).text(), bar.value(), bar.maximum()))
            details.grab().save(f".tmp/shipping/article-{display[0]}-{display[1][0]}-{details.devicePixelRatioF()}.png")
            qtbot.keyClick(details, Qt.Key.Key_Escape)
        finally:
            details.reject()

    QTimer.singleShot(100, inspect)
    qtbot.keyClick(table, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier)
    description, summary, scroll, maximum = findings[0]
    assert description == table.item(1, 0).toolTip()
    assert "Schluss" in description and "Wix-Cache" in summary
    assert scroll == maximum and scroll > 0
    assert item.unit_weight_kg == 0.1
    assert dialog.isVisible() and not list(tmp_path.rglob("*.pdf"))
