"""Invoice-local actions and the accessibility data for an editable packing draft."""
from PySide6.QtCore import Qt

from tests.ui.test_shipping_workspace import workspace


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
