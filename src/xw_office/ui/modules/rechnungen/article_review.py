"""Review historical evidence independently of delivery approval."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.services.plc import documents
from xw_office.services.plc.reconciliation import Match, Review, section_text, totals
from xw_office.ui.modules.rechnungen.review_confirmation import ReviewConfirmation
from xw_office.ui.modules.rechnungen import shipping_release
from xw_office.ui.widgets.actions import ActionButton

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


class ArticleReview(QDialog):
    def __init__(self, owner: PlcLabelPrintDialog) -> None:
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("Pakete & Versand · Artikelabgleich")
        self.resize(1060, 620)
        self.items = [item for item in owner._packing_items if not item.is_digital]
        self.ordered = {item.line_item_id: item.qty for item in self.items}
        root = owner._label_archive.packing_lists_dir
        self.files = [(path, digest) for path, digest in owner._history._files if path.parent == root]
        self.store: Review | None = None
        self.entries: list[Match] = []
        self._layout()
        owner._history.write_state_changed.connect(self._set_writing)
        self.reload()

    def _layout(self) -> None:
        layout = QVBoxLayout(self)
        heading = QLabel(f"Rechnung {self.owner._summary.invoice_number} · Welche Artikel sind dokumentiert?")
        heading.setStyleSheet("font-weight: 700; font-size: 17px")
        layout.addWidget(heading)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Artikel", "Bestellt", "Auf Listen", "Gratis", "Ohne Zuordnung"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setFixedHeight(34)
        self.table.setColumnWidth(4, 176)
        self.table.setColumnWidth(2, 114)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        layout.addWidget(self.table, 1)
        self.status = QLabel("Belege werden geladen …")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.source = QComboBox()
        self.source.setPlaceholderText("Keine Archivdatei verfügbar")
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for path, _ in self.files:
            self.source.addItem(path.name)
        if self.files:
            self.source.setCurrentIndex(0)
        layout.addWidget(self.source)
        actions = QHBoxLayout()
        self.match = ActionButton("Dokumentstelle erfassen", "check")
        self.match.clicked.connect(self.assign)
        self.release = ActionButton("Weitere Lieferung freigeben", "ship")
        self.release.clicked.connect(self.approve)
        self.release.setVisible(bool(self.owner._context.blocked))
        self.close_action = ActionButton("Schließen", "close")
        self.close_action.clicked.connect(self.reject)
        actions.addWidget(self.close_action)
        actions.addStretch()
        actions.addWidget(self.release)
        actions.addWidget(self.match)
        layout.addLayout(actions)
        self.match.setEnabled(False)
        self.release.setEnabled(False)
        for button in self.findChildren(ActionButton):
            button.setAutoDefault(False)

    def _set_writing(self, busy: bool) -> None:
        self.table.setEnabled(not busy)
        self.source.setEnabled(not busy)
        self.close_action.setEnabled(not busy)
        self._update_actions(busy)
        if busy:
            self.status.setText("Änderung wird gespeichert …\nBitte warten.")
        else:
            self._show_totals(totals(self.entries, self.ordered))

    def reload(self) -> None:
        def load() -> tuple[list[Match], list[str]]:
            repo = self.owner._container.resolve(PlcShipmentRepository)
            scope = repo.scope(self.owner._summary.id)
            self.store = Review(self.owner._label_archive.packing_lists_dir, scope.invoice_id,
                                ledger=repo.ledger, scope=scope)
            hashes = [checksum or documents.digest(path) if path.is_file() else "" for path, checksum in self.files]
            return self.store.read(), hashes

        self.owner._history._start_worker(load, self._loaded)

    def _loaded(self, result: object) -> None:
        if not isinstance(result, tuple):
            return
        entries, hashes = result
        self.files = [(path, digest) for (path, _), digest in zip(self.files, hashes)]
        for index, (_, checksum) in enumerate(self.files):
            self.source.setItemData(index, checksum or "Datei fehlt", Qt.ItemDataRole.ToolTipRole)
        self.show_entries(entries)
        if self.table.currentRow() < 0:
            self.table.selectRow(0)

    def show_entries(self, result: object) -> None:
        if not isinstance(result, list):
            return
        self.entries = result
        counts = totals(self.entries, self.ordered)
        self.table.setRowCount(len(self.items))
        for index, item in enumerate(self.items):
            base, bonus, unknown = counts[item.line_item_id]
            values = [f"{item.sku}    {item.name}", str(item.qty), str(base), str(bonus), str(unknown)]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(f"{item.line_item_id} · {item.name}")
                if column:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(index, column, cell)
        self._show_history()
        self._show_totals(counts)
        self._update_actions(self.owner._history._write_worker is not None)

    def _update_actions(self, busy: bool) -> None:
        valid = not busy and len(self.items) == len(self.ordered) and all(self.ordered)
        self.match.setEnabled(valid and self._has_source())
        self.release.setEnabled(valid and self.owner._context.can_release)

    def _has_source(self) -> bool:
        return any(digest for _, digest in self.files)

    def _show_totals(self, counts: dict[str, tuple[int, int, int]]) -> None:
        base, bonus, remaining = map(sum, zip(*counts.values())) if counts else (0, 0, 0)
        self.status.setText(
            f"{sum(self.ordered.values())} bestellt · {base} Basis und {bonus} Gratis auf Listen · "
            f"{remaining} ohne Zuordnung\nFrühere Lieferungen sind möglich. Der Abgleich ändert keine Liefermengen."
        )

    def _show_history(self) -> None:
        for row, item in enumerate(self.items):
            notes = [f"{entry.recorded_at or 'Zeit unbekannt'} · {entry.filename or entry.document}\n"
                     f"Seite {entry.page} · Hälfte {entry.half} · Paket {entry.parcel} · "
                     f"{entry.base}+{entry.bonus} · {entry.reason or 'Erfassung'}"
                     for entry in self.entries if entry.line_id == item.line_item_id]
            evidence = self.table.item(row, 2)
            if evidence is not None and notes:
                evidence.setToolTip("\n".join(notes))

    def assign(self) -> None:
        index = self.source.currentIndex()
        row = self.table.currentRow()
        if index < 0 or row < 0 or self.store is None:
            return
        path, expected = self.files[index]
        if not expected:
            self.status.setText("Datei fehlt · Belege neu laden")
            return
        item = self.items[row]
        text, ok = QInputDialog.getText(self, item.name, "Seite, Hälfte, Paket, Basis, Gratis, Grund, Lieferungs-ID (optional)")
        if not ok:
            return
        fields = text.split(",", 6)
        try:
            page, half, parcel, base, bonus = map(int, fields[:5])
        except ValueError:
            self.status.setText("Bitte fünf Zahlen eingeben")
            return
        reason = fields[5] if len(fields) > 5 else ""
        delivery = fields[6].strip() if len(fields) > 6 else ""
        match = Match(expected, page, half, parcel, item.line_item_id, base, bonus, reason, delivery)
        assignment = f"{item.sku} · {item.name} · {item.line_item_id}\nSeite {page} · Hälfte {half} · Paket {parcel} · {base} Basis · {bonus} Gratis"
        if reason or delivery:
            assignment += f"\n{reason} · {delivery}"
        if not self._confirm(path, match, assignment):
            return
        store = self.store

        def job() -> list[Match]:
            store.append(path, match, self.ordered)
            return store.read()

        self.owner._history._start_worker(job, self.show_entries, blocks_close=True)

    def _confirm(self, path: Path, match: Match, assignment: str) -> bool:
        preview = ReviewConfirmation(self, path, match.document, assignment)
        history = self.owner._history
        history._start_worker(lambda: "\n".join(section_text(path, match)), preview.show_section)
        return preview.exec() == QDialog.DialogCode.Accepted and preview.confirm.isEnabled()

    def approve(self) -> None:
        if self.store is None:
            return
        selected = {}
        for row in self.table.selectionModel().selectedRows():
            item = self.items[row.row()]
            count, ok = QInputDialog.getInt(self, "Weitere Lieferung", item.name, 0, 0, item.qty)
            if not ok:
                return
            if count:
                selected[item.line_item_id] = count
        if not selected:
            return
        reason, ok = QInputDialog.getText(self, "Weitere Lieferung", "Begründung für die ausgewählten Mengen")
        if not ok or not reason.strip():
            return
        store = self.store

        def job() -> tuple[str, int]:
            repo = shipping_release.check_source(self.owner)
            context = self.owner._context
            count = repo.shipment_count(self.owner._summary.id)
            approval = store.approve(context.order_id, selected, self.ordered, reason)
            return approval, max(2, count + 1)

        def activate(result: object) -> None:
            if not isinstance(result, tuple):
                return
            self.owner._release_id, delivery_index = result
            self.owner._tab_selected = True
            context = self.owner._context
            quantities = [selected.get(item.line_item_id, 0) for item in context.items]
            self.owner._on_context_loaded(replace(context, blocked="", open_quantities=quantities,
                                                  delivery_index=delivery_index, bonus_limit=0))
            self.owner._tabs.setCurrentIndex(0)
            self.accept()

        self.owner._history._start_worker(job, activate, blocks_close=True)

    def reject(self) -> None:
        if self.owner._history._write_worker is None:
            super().reject()
