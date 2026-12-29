"""Draft-only actions for the invoice packing table."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QTableWidget, QVBoxLayout,
)

from xw_office.services.plc import allocation
from xw_office.ui.widgets.actions import ActionButton

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


def accessible_cells(dialog: PlcLabelPrintDialog, quantities: list[list[allocation.Allocation]]) -> None:
    table = dialog._packing_table
    role = Qt.ItemDataRole.AccessibleTextRole
    for index, row in enumerate(quantities, 1):
        product = table.item(index, 0)
        if product is None:
            continue
        name = product.toolTip()
        product.setData(role, name)
        for column in (1, *range(2, 2 + len(row)), table.columnCount() - 1):
            _describe_cell(table, index, column, name)


def _describe_cell(table: QTableWidget, row: int, column: int, name: str) -> None:
    cell = table.item(row, column)
    header = table.horizontalHeaderItem(column)
    if cell is not None and header is not None:
        role = Qt.ItemDataRole.AccessibleTextRole
        description = f"{name} {header.text()} {cell.text()}"
        if cell.data(role) != description:
            cell.setData(role, description)


def propose_bonus(dialog: PlcLabelPrintDialog) -> None:
    state = dialog._snapshot_parcel_state()
    if not state or not dialog._bonus_proposal.isEnabled():
        return
    rows = [[allocation.parse(value) for value in row] for row in state[0]]
    proposed = allocation.propose_bonus(rows, dialog._packing_open_quantities, dialog._context.bonus_limit)
    if not _confirm_bonus(dialog, rows, proposed):
        return
    for row, col, value in proposed:
        state[0][row][col] = str(value)
    dialog._rebuild_parcel_controls(state=state)


def _confirm_bonus(dialog: PlcLabelPrintDialog, rows: list[list[allocation.Allocation]],
                   proposed: list[tuple[int, int, allocation.Allocation]]) -> bool:
    if not proposed:
        dialog._status.setText("Keine weiteren Gratisstücke verfügbar")
        return False
    items = [item for item in dialog._packing_items if not item.is_digital]
    changes = [f"Paket {col + 1} · {items[row].name} · {rows[row][col]} → {value}"
               for row, col, value in proposed]
    answer = QMessageBox.question(dialog, "Gratisstücke vorschlagen", "\n".join(changes),
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                  QMessageBox.StandardButton.Cancel)
    return answer == QMessageBox.StandardButton.Yes


def article(dialog: PlcLabelPrintDialog, row: int, column: int) -> None:
    if column != 0 or row < 1:
        return
    cell = dialog._packing_table.item(row, 0)
    assert cell is not None
    item = cell.data(Qt.ItemDataRole.UserRole)
    available = dialog._packing_open_quantities[row - 1]
    source = {"cache": "Wix-Cache", "wix": "Wix", "sevdesk": "sevDesk"}.get(dialog._context.source, "Quelle unbekannt")
    summary = f"Bestellt {item.qty} · bisher zugeteilt {item.qty - available} · {source}"
    if _article_details(dialog, cell.toolTip(), summary):
        value, ok = QInputDialog.getDouble(dialog, "Stückgewicht", "kg", item.unit_weight_kg or 0, 0.001, 50, 3)
        if ok:
            item.unit_weight_kg = value
            dialog._update_parcel_summaries()


def _article_details(dialog: PlcLabelPrintDialog, description: str, summary: str) -> bool:
    details = QDialog(dialog)
    details.setWindowTitle("Pakete & Versand · Artikeldetails")
    details.resize(680, 420)
    layout = QVBoxLayout(details)
    text = QPlainTextEdit(description)
    text.setReadOnly(True)
    text.setAccessibleName("Artikel, SKU und Zeilen-ID")
    layout.addWidget(text, 1)
    layout.addWidget(QLabel(summary))
    actions = QHBoxLayout()
    close = ActionButton("Schließen", "close")
    change = ActionButton("Stückgewicht ändern", "check")
    close.clicked.connect(details.reject)
    change.clicked.connect(details.accept)
    for button in (close, change):
        button.setAutoDefault(False)
        button.setDefault(False)
        actions.addWidget(button)
    layout.addLayout(actions)
    text.setFocus()
    result = details.exec()
    details.deleteLater()
    return result == QDialog.DialogCode.Accepted
