from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from xw_office.services.product_hub.print_rules import Rule
from xw_office.ui.modules.products.print_rules_dialog import PrintRulesDialog


def test_classification_filters_keep_unknown_rows_visible_without_guessing(qtbot, monkeypatch) -> None:
    monkeypatch.setattr(PrintRulesDialog, "_reload", lambda self: None)
    dialog = PrintRulesDialog(object())
    qtbot.addWidget(dialog)
    dialog.show()
    common = dict(minimum=1, locked=False, balance=0, suggestion={}, stale=False, version=1, kind="", review=True)
    dialog._show([
        Rule(uuid4(), "ONE", "Lange Ausgabe für die erste Stimme", **common, print_configured=True),
        Rule(uuid4(), "TWO", "Zweite Stimme", **common, legacy_evidence="Altbestand 17 · ALT"),
    ])
    dialog._filter.setCurrentText("Druckprofil")
    assert dialog._table.isRowHidden(1)
    assert "Druckprofil vorhanden" in dialog._details.text()
    dialog._filter.setCurrentText("Altbestand")
    assert dialog._table.isRowHidden(0)
    assert "Altbestand 17 · ALT" in dialog._details.text()
    dialog._filter.setCurrentText("Prüfen")
    dialog._table.setFocus()
    qtbot.keyClick(dialog._table, Qt.Key.Key_A, modifier=Qt.KeyboardModifier.ControlModifier)
    preview = []

    def reject(parent, title, text):
        preview.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", reject)
    dialog._classify()
    assert preview[0][0].endswith("2 Ausgaben")
    assert "Druckprofil vorhanden" in preview[0][1] and "Altbestand 17" in preview[0][1]
    assert all(not row.kind for row in dialog._rows)
