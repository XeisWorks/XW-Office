"""Editable invoice-driven Nachlieferung dialog."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

from dataclasses import dataclass
from typing import Literal
import uuid
import json

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from xw_office.services.sendungen.service import OffeneSendungenService, SendungProductLine
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from xw_office.models.customer_aftercare import CustomerAftercareCase, CustomerAftercareItem
from xw_office.repositories.customer_aftercare import CustomerAftercareItemInput


@dataclass(frozen=True)
class RedeliveryDialogOutcome:
    action: Literal["save", "cancel"]
    shipping_mode: str
    address_lines: tuple[str, ...]
    note: str
    items: tuple[CustomerAftercareItemInput, ...]


class RedeliveryDialog(QDialog):
    """Popup for selecting invoice products and activating a redelivery case."""

    def __init__(
        self,
        case: CustomerAftercareCase,
        items: list[CustomerAftercareItem],
        *,
        address_lines: list[str] | tuple[str, ...] = (),
        address_source: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nachlieferung · Positionen und Versand")
        self.setMinimumSize(620, 460)
        self.resize(880, 750)
        self._case = case
        self._items = list(items)
        self._address_source = str(address_source or "").strip()
        self._outcome: RedeliveryDialogOutcome | None = None
        self._build_ui(address_lines)

    def outcome(self) -> RedeliveryDialogOutcome | None:
        return self._outcome

    def _build_ui(self, address_lines: list[str] | tuple[str, ...]) -> None:
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)
        body = QWidget()
        root = QVBoxLayout(body)
        scroll.setWidget(body)
        reference = QLabel(
            f"{self._case.customer_name or self._case.customer_email or '—'}\n"
            f"Originalrechnung {self._case.source_invoice_number or '—'} · "
            f"Wix #{self._case.source_wix_order_number or '—'}"
        )
        reference.setTextFormat(Qt.TextFormat.PlainText)
        reference.setWordWrap(True)
        root.addWidget(reference)
        if self._case.source_mail_body:
            self._add_mail(root)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._mode = QComboBox()
        self._mode.addItem("Mit nächster Bestellung dieses Kunden", "WAIT_NEXT_ORDER")
        self._mode.addItem("Nächste Bestellung oder nach 20 Tagen", "WAIT_NEXT_ORDER_OR_DEADLINE")
        self._mode.addItem("Sofort separat versenden", "IMMEDIATE")
        current = str(self._case.shipping_mode or "WAIT_NEXT_ORDER").strip()
        if self._case.status == "PENDING_REVIEW":
            current = "WAIT_NEXT_ORDER"
        index = self._mode.findData(current)
        self._mode.setCurrentIndex(index if index >= 0 else 0)
        form.addRow("Versandmodus", self._mode)

        self._address = QPlainTextEdit()
        self._address.setPlaceholderText("Name\nStraße\nPLZ Ort\nLand")
        self._address.setPlainText("\n".join(address_lines) or self._decode_address(self._case))
        self._address.setFixedHeight(100)
        form.addRow("Lieferanschrift", self._address)
        self._address.setToolTip(self._address_source)

        self._note = QPlainTextEdit()
        self._note.setPlainText(self._case.note or "")
        self._note.setFixedHeight(90)
        form.addRow("Lieferschein-Notiz", self._note)
        root.addLayout(form)

        root.addWidget(QLabel("INS PAKET · POSITIONEN AUSWÄHLEN"))
        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(
            ["", "Produkt / Stimme", "SKU", "Menge", "Quelle"]
        )
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setMinimumHeight(190)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 38), (2, 135), (3, 86), (4, 125)):
            self._table.setColumnWidth(column, width)
        root.addWidget(self._table, stretch=1)
        for item in self._items:
            if item.role != "WRONG_DELIVERED":
                self._add_item_row(item, checked=item.role in {"MISSING_TO_SEND", "CORRECTED_ORDER_ITEM"})

        self._add_position_actions(root)

        buttons = QDialogButtonBox()
        save = ActionButton("Speichern", "save", role="primary")
        cancel = ActionButton("Abbrechen", "close")
        buttons.addButton(save, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(cancel, QDialogButtonBox.ButtonRole.RejectRole)
        save.clicked.connect(self._save)
        cancel.clicked.connect(self.reject)
        layout.addWidget(buttons)

    def _add_position_actions(self, root: QVBoxLayout) -> None:
        actions = QHBoxLayout()
        add_button = ActionButton("Position hinzufügen", "draft")
        add_button.clicked.connect(self._add_manual_item)
        actions.addWidget(add_button)

        remove_button = ActionButton("Entfernen", "close")
        remove_button.clicked.connect(self._remove_selected_items)
        actions.addWidget(remove_button)

        actions.addStretch()
        preview_button = ActionButton("Lieferschein anzeigen", "eye")
        preview_button.clicked.connect(self._preview)
        actions.addWidget(preview_button)
        root.addLayout(actions)

    def _add_mail(self, root: QVBoxLayout) -> None:
        source = QPlainTextEdit()
        source.setReadOnly(True)
        source.setMaximumHeight(130)
        source.setPlainText(self._case.source_mail_body)
        root.addWidget(QLabel("MAILVERLAUF"))
        root.addWidget(source)
        try:
            ai_payload = json.loads(self._case.ai_payload_json or "{}")
        except (TypeError, ValueError):
            ai_payload = {}
        evidence = str(ai_payload.get("evidence_quote") or "").strip()
        if evidence:
            hint = QLabel(f"KI-Belegstelle · „{evidence}“")
            hint.setTextFormat(Qt.TextFormat.PlainText)
            hint.setWordWrap(True)
            root.addWidget(hint)

    def _preview(self) -> None:
        products: list[SendungProductLine] = []
        for row in range(self._table.rowCount()):
            check = self._table.item(row, 0)
            if check is None or check.checkState() != Qt.CheckState.Checked:
                continue
            name = self._cell_text(row, 1, "Position")
            sku = self._cell_text(row, 2)
            qty = self._cell_text(row, 3, "1")
            products.append(SendungProductLine(quantity=qty, name=name, sku=sku))
        address = self._address.toPlainText().strip().splitlines()
        if not address or not products:
            QMessageBox.warning(self, "Lieferschein", "Bitte Lieferanschrift und Positionen prüfen.")
            return
        try:
            content = OffeneSendungenService.delivery_note_bytes(
                invoice_number=self._case.source_invoice_number,
                order_number=self._case.source_wix_order_number,
                address_lines=address, products=products,
                short_note="Kostenlose Nachlieferung – nicht verrechnen.\n" + self._note.toPlainText().strip(),
                show_conditions=False,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Lieferschein", str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Lieferschein – Vorschau")
        dialog.resize(780, 720)
        buffer = QBuffer(dialog)
        buffer.setData(content)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        document = QPdfDocument(dialog)
        document.load(buffer)
        view = QPdfView(dialog)
        view.setDocument(document)
        view.setPageMode(QPdfView.PageMode.MultiPage)
        view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        QVBoxLayout(dialog).addWidget(view)
        dialog.exec()
        document.close()
        dialog.deleteLater()

    def _cell_text(self, row: int, column: int, default: str = "") -> str:
        if column == 3:
            editor = self._table.cellWidget(row, column)
            if isinstance(editor, QSpinBox):
                return str(editor.value())
        item = self._table.item(row, column)
        return item.text().strip() if item is not None else default

    def _remove_selected_items(self) -> None:
        rows = sorted(
            {index.row() for index in self._table.selectionModel().selectedRows()},
            reverse=True,
        )
        for row in rows:
            self._table.removeRow(row)

    @staticmethod
    def _decode_address(case: CustomerAftercareCase) -> str:
        import json

        try:
            value = json.loads(case.address_lines_json or "[]")
        except (TypeError, ValueError):
            return ""
        return "\n".join(str(item).strip() for item in value if str(item).strip()) if isinstance(value, list) else ""

    def _add_item_row(self, item: CustomerAftercareItem, *, checked: bool) -> None:
        row = self._table.rowCount()
        self._table.insertRow(row)
        check = QTableWidgetItem()
        check.setFlags(check.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        check.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        check.setData(Qt.ItemDataRole.UserRole, item)
        self._table.setItem(row, 0, check)
        self._table.setItem(row, 1, QTableWidgetItem(item.name or item.sku or "Position"))
        self._table.setItem(row, 2, QTableWidgetItem(" / ".join(part for part in (item.sku, item.component_id) if part)))
        quantity = QSpinBox()
        original_quantity = max(1, int(item.quantity or 1))
        maximum = (
            999
            if str(item.source_kind or "") == "manual"
            else min(999, original_quantity)
        )
        quantity.setRange(1, maximum)
        quantity.setValue(min(original_quantity, maximum))
        self._table.setCellWidget(row, 3, quantity)
        source = "Manuell"
        if item.source_kind == "product_hub_component":
            source = f"Stimme aus {item.parent_sku or 'Product Hub'}"
        elif item.source_kind == "sevdesk_invoice_position":
            source = "Originalrechnung"
        self._table.setItem(row, 4, QTableWidgetItem(source))

    def _add_manual_item(self) -> None:
        name, ok = QInputDialog.getText(self, "Manuelle Position", "Produktbezeichnung:")
        if not ok or not name.strip():
            return
        sku, ok = QInputDialog.getText(self, "Manuelle Position", "SKU (optional):")
        if not ok:
            return
        quantity, ok = QInputDialog.getInt(self, "Manuelle Position", "Menge:", 1, 1, 999)
        if not ok:
            return
        item = CustomerAftercareItem(
            id=uuid.uuid4(),
            case_id=self._case.id,
            role="MISSING_TO_SEND",
            name=name.strip(),
            sku=sku.strip(),
            quantity=quantity,
            source_kind="manual",
            note="Manuelle Nachlieferposition",
        )
        self._add_item_row(item, checked=True)

    def _quantity(self, row: int, original: CustomerAftercareItem | None) -> int | None:
        try:
            quantity = int(self._cell_text(row, 3, ""))
        except ValueError:
            quantity = 0
        if not 1 <= quantity <= 999:
            QMessageBox.warning(
                self, "Menge ungültig",
                f"Bitte für Zeile {row + 1} eine ganze Zahl zwischen 1 und 999 eingeben.",
            )
            self._table.setCurrentCell(row, 3)
            return None
        if original is not None and original.source_kind != "manual":
            return min(quantity, max(1, int(original.quantity or 1)))
        return quantity

    def _save(self) -> None:
        selected: list[CustomerAftercareItemInput] = []
        selected_count = 0
        for row in range(self._table.rowCount()):
            check = self._table.item(row, 0)
            if check is None:
                continue
            is_selected = check.checkState() == Qt.CheckState.Checked
            original = check.data(Qt.ItemDataRole.UserRole)
            original = original if isinstance(original, CustomerAftercareItem) else None
            name = self._cell_text(row, 1)
            sku = self._cell_text(row, 2)
            sku = sku.split(" / ", 1)[0].strip()
            quantity = self._quantity(row, original)
            if quantity is None:
                return
            if is_selected:
                selected_count += 1
            selected.append(
                CustomerAftercareItemInput(
                    role="MISSING_TO_SEND" if is_selected else "ORIGINAL_CANDIDATE",
                    name=name,
                    sku=sku,
                    quantity=quantity,
                    sevdesk_part_id=str(getattr(original, "sevdesk_part_id", "") or ""),
                    source_unit_price=getattr(original, "source_unit_price", None),
                    source_tax_rate=getattr(original, "source_tax_rate", None),
                    source_discount_percent=getattr(original, "source_discount_percent", None),
                    source_kind=str(getattr(original, "source_kind", "manual") or "manual"),
                    source_item_id=str(getattr(original, "source_item_id", "") or ""),
                    parent_sku=str(getattr(original, "parent_sku", "") or ""),
                    component_id=str(getattr(original, "component_id", "") or ""),
                    origin_invoice_number=str(getattr(original, "origin_invoice_number", "") or self._case.source_invoice_number),
                    origin_order_number=str(getattr(original, "origin_order_number", "") or self._case.source_wix_order_number),
                    note=str(getattr(original, "note", "") or "Nachlieferung – nicht verrechnen"),
                )
            )
        if not selected_count:
            QMessageBox.information(self, "Nachlieferung", "Bitte mindestens eine Position auswählen.")
            self._table.setFocus()
            return
        address = tuple(line.strip() for line in self._address.toPlainText().splitlines() if line.strip())
        if self._mode.currentData() == "IMMEDIATE" and not address:
            QMessageBox.information(self, "Nachlieferung", "Bitte die Lieferanschrift für den Sofortversand eintragen.")
            self._address.setFocus()
            return
        self._outcome = RedeliveryDialogOutcome(
            action="save",
            shipping_mode=str(self._mode.currentData() or "WAIT_NEXT_ORDER_OR_DEADLINE"),
            address_lines=address,
            note=self._note.toPlainText().strip(),
            items=tuple(selected),
        )
        self.accept()
