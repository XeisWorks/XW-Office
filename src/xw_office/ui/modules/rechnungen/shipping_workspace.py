"""Invoice-local packing and shipment history using the existing PLC editor."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QBoxLayout, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QTabWidget, QVBoxLayout, QWidget,
)

from xw_office.core.worker import BackgroundWorker
from xw_office.services.plc import allocation, documents, shipment_documents
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.ui.modules.rechnungen.plc_evidence_dialog import PlcEvidenceDialog
from xw_office.ui.widgets.actions import ActionButton

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


def setup_workspace(dialog: PlcLabelPrintDialog) -> None:
    dialog.setWindowTitle("Pakete & Versand")
    root = dialog.layout()
    assert isinstance(root, QVBoxLayout)
    tabs = dialog._tabs = QTabWidget(dialog)
    header = QLabel(f"Pakete & Versand    ·    Rechnung {dialog._summary.invoice_number or dialog._summary.id}")
    header.setStyleSheet("font-size: 18px; font-weight: 700")
    root.insertWidget(0, header)
    root.insertWidget(1, tabs, 1)
    page = QWidget()
    layout = QVBoxLayout(page)
    tabs.addTab(page, "Packen")
    history = dialog._history = PlcEvidenceDialog(
        dialog._container, invoice_id=dialog._summary.id, invoice_number=dialog._summary.invoice_number,
        parent=dialog, mode="LIVE", reference=dialog._summary.wix_order_number() or dialog._summary.invoice_number,
        archive=dialog._label_archive,
    )
    history.setWindowFlags(Qt.WindowType.Widget)
    history._review.clicked.connect(lambda: review(dialog))
    history._resume.clicked.connect(dialog._resume_pending)
    rest = ActionButton("Rest packen", "draft")
    rest.clicked.connect(lambda: tabs.setCurrentIndex(0))
    history.allocation_changed.connect(lambda: tabs.setTabEnabled(0, False))
    history.allocation_changed.connect(lambda: rest.setText("Rechnung neu öffnen · Versandmengen geändert"))
    history.allocation_changed.connect(lambda: rest.setEnabled(False))
    history_layout = history.layout()
    assert history_layout is not None
    history_layout.addWidget(rest)
    tabs.addTab(history, "Verlauf")
    dialog._tab_selected = False
    tabs.tabBarClicked.connect(lambda _: setattr(dialog, "_tab_selected", True))
    for widget in (dialog._form_scroll, dialog._customs_print_options):
        layout.addWidget(widget)
    root.removeItem(dialog._print_actions)
    layout.addLayout(dialog._print_actions)
    dialog._form_scroll.viewport().installEventFilter(ShippingColumns(dialog))
    _setup_toolbar(dialog, layout)
    _setup_tools(dialog, layout)
    dialog._plc_panel.hide()
    dialog._weight_label.setText("Brutto kg")
    dialog._packing_table.horizontalHeader().setFixedHeight(34)
    dialog._packing_table.setMinimumHeight(170)
    dialog._packing_table.setAlternatingRowColors(True)
    dialog._packing_table.cellDoubleClicked.connect(lambda row, col: article(dialog, row, col))

    dialog._packing_table.itemChanged.connect(lambda _: setattr(dialog, "_tab_selected", True))
    dialog._undo = []
    QShortcut(QKeySequence("Ctrl+Z"), dialog, lambda: undo(dialog))
    dialog._price_label.hide()
    dialog._parcel_group.setTitle("Diese Sendung")
    group = dialog._parcel_group.layout()
    assert group is not None
    first = group.itemAt(0)
    assert first is not None
    hint = first.widget()
    assert hint is not None
    hint.hide()
    dialog._send_btn.hide()
    dialog._step = ActionButton("Weiter zum PLC-Label", "ship")
    dialog._step.clicked.connect(lambda: toggle_step(dialog))
    dialog._print_actions.insertWidget(1, dialog._step)
    dialog._auto_distribute_btn.setText("Nach Gewicht verteilen")
    dialog._auto_distribute_btn.show()
    dialog._packing_print_btn.show()
    dialog._packing_print_btn.setEnabled(False)
    dialog._preview_dir = TemporaryDirectory()
    _configure_keyboard(dialog)
    dialog._customer_type_b2b.toggled.connect(lambda: update_totals(dialog))
    tabs.currentChanged.connect(lambda index: set_page(dialog, index))


def _configure_keyboard(dialog: PlcLabelPrintDialog) -> None:
    QShortcut(QKeySequence("Ctrl+F"), dialog, lambda: focus_search(dialog))
    for button in dialog.findChildren(ActionButton):
        button.setAutoDefault(False)
        button.setDefault(False)
    dialog._packing_table.setTabKeyNavigation(False)
    dialog._address_edit.setTabChangesFocus(True)
    dialog._customs_edit.setTabChangesFocus(True)
    dialog._customs_table.setTabKeyNavigation(False)


class ShippingColumns(QObject):
    def __init__(self, dialog: PlcLabelPrintDialog) -> None:
        super().__init__(dialog)
        self.dialog = dialog

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.arrange()
        return super().eventFilter(watched, event)

    def arrange(self) -> None:
        narrow = self.dialog._form_scroll.viewport().width() < 1040
        direction = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        self.dialog._main_columns.setDirection(direction)
        self.dialog._plc_panel.setMaximumWidth(16777215 if narrow else 530)


def _setup_toolbar(dialog: PlcLabelPrintDialog, layout: QVBoxLayout) -> None:
    toolbar = QHBoxLayout()
    layout.insertLayout(0, toolbar)
    for widget in (dialog._package_count, dialog._weight_edit, dialog._auto_distribute_btn, dialog._status):
        row = dialog._plc_form.takeRow(widget)
        if row.labelItem and widget is not dialog._weight_edit:
            label = row.labelItem.widget()
            if label is not None:
                label.deleteLater()
    toolbar.addWidget(QLabel("Pakete"))
    toolbar.addWidget(dialog._package_count)
    add = ActionButton("+ Paket", "draft")
    add.clicked.connect(dialog._add_parcel)
    toolbar.addWidget(add)
    remove = ActionButton("Paket entfernen", "close")
    remove.clicked.connect(lambda: dialog._delete_parcel(dialog._package_count.value() - 1))
    toolbar.addWidget(remove)
    toolbar.addWidget(dialog._weight_label)
    dialog._package_count.setFixedWidth(72)
    dialog._weight_edit.setFixedWidth(85)
    toolbar.addWidget(dialog._weight_edit)
    toolbar.addWidget(dialog._auto_distribute_btn)
    toolbar.addStretch()
    dialog._totals = QLabel()
    dialog._totals.setWordWrap(True)
    layout.insertWidget(1, dialog._totals)
    dialog._status.setWordWrap(True)
    layout.insertWidget(3, dialog._status)
    dialog._retry = ActionButton("Erneut laden", "refresh")
    dialog._retry.clicked.connect(dialog._load_context)
    dialog._retry.hide()
    toolbar.addWidget(dialog._retry)


def _setup_tools(dialog: PlcLabelPrintDialog, layout: QVBoxLayout) -> None:
    tools = QHBoxLayout()
    layout.insertLayout(1, tools)
    customer_type = dialog._customer_type_b2b.parentWidget()
    assert customer_type is not None
    row = dialog._plc_form.takeRow(customer_type)
    assert row.labelItem is not None
    label = row.labelItem.widget()
    assert label is not None
    label.hide()
    label.deleteLater()
    tools.addWidget(customer_type)
    tools.addStretch()
    for title, action in (
        ("Verschieben", lambda: move(dialog)),
        ("Rest in Paket 1", lambda: fill(dialog)),
        ("Vorschau", lambda: output(dialog, True)),
        ("PDF speichern", lambda: output(dialog, False)),
    ):
        button = ActionButton(title, "file")
        button.clicked.connect(action)
        tools.addWidget(button)


def set_page(dialog: PlcLabelPrintDialog, index: int) -> None:
    dialog._step.setVisible(index == 0)
    dialog._send_btn.setVisible(index == 0 and not dialog._packing_only)
    dialog._packing_print_btn.setVisible(index == 0 and dialog._packing_only)


def article(dialog: PlcLabelPrintDialog, row: int, column: int) -> None:
    if column != 0 or row < 1:
        return
    cell = dialog._packing_table.item(row, 0)
    assert cell is not None
    item = cell.data(Qt.ItemDataRole.UserRole)
    available = dialog._packing_open_quantities[row - 1]
    text = f"{cell.toolTip()}\nBestellt {item.qty} · bisher zugeteilt {item.qty - available} · {dialog._context.source}"
    box = QMessageBox(dialog)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    change = box.addButton("Stückgewicht ändern", QMessageBox.ButtonRole.ActionRole)
    box.addButton(QMessageBox.StandardButton.Close)
    box.exec()
    if box.clickedButton() is change:
        value, ok = QInputDialog.getDouble(dialog, "Stückgewicht", "kg", item.unit_weight_kg or 0, 0.001, 50, 3)
        if ok:
            item.unit_weight_kg = value
            update_totals(dialog)


def remember(dialog: PlcLabelPrintDialog) -> None:
    current = dialog._snapshot_parcel_state()
    if current and (not dialog._undo or dialog._undo[-1] != current):
        dialog._undo.append(current)
        del dialog._undo[:-50]


def undo(dialog: PlcLabelPrintDialog) -> None:
    if len(dialog._undo) > 1:
        dialog._undo.pop()
        quantities, weights = dialog._undo[-1]
        dialog._set_package_count(len(quantities[0]), state=([row[:] for row in quantities], weights[:]))


def focus_search(dialog: PlcLabelPrintDialog) -> None:
    dialog._tabs.setCurrentIndex(1)
    dialog._history._search.setFocus()


def show_context(dialog: PlcLabelPrintDialog) -> None:
    history = dialog._history
    if dialog._context.order_number and history._reference != dialog._context.order_number:
        history._reference = dialog._context.order_number
        history._reload_pending = True
        if history._worker is None:
            history._reload_pending = False
            history._reload()
    dialog._retry.setVisible(dialog._context.source == "none")
    dialog._step.setEnabled(dialog._packing_print_btn.isEnabled())
    dialog._packing_table.setEnabled(not dialog._context.blocked)
    dialog._auto_distribute_btn.setEnabled(not dialog._context.blocked)
    dialog._auto_distribute_btn.show()
    set_page(dialog, dialog._tabs.currentIndex())
    update_totals(dialog)
    remember(dialog)


def toggle_step(dialog: PlcLabelPrintDialog) -> None:
    dialog._packing_only = not dialog._packing_only
    active = not dialog._packing_only
    dialog._plc_panel.setVisible(active)
    dialog._form_scroll.verticalScrollBar().setValue(0)
    dialog._price_label.setVisible(active)
    dialog._send_btn.setVisible(active)
    dialog._packing_print_btn.setVisible(not active)
    dialog._step.setText("Zurück zum Packen" if active else "Weiter zum PLC-Label")
    dialog._update_customs_visibility()
    if active:
        show_print_status(dialog)


def show_print_status(dialog: PlcLabelPrintDialog) -> None:
    try:
        _, contexts = dialog._build_parcels_and_packing_lists(
            reference=dialog._build_reference(), package_type="PC", allow_partial=True, list_only=True
        )
    except ValueError as exc:
        dialog._status.setText(str(exc))
        return

    def job() -> str:
        repo = dialog._container.resolve(PlcShipmentRepository)
        return shipment_documents.check_printed(repo.ledger, repo.scope(dialog._summary.id), contexts,
                                                dialog._label_archive.packing_lists_dir)

    default = _print_notice(len(contexts))
    status = dialog._status.text()

    def display(result: object) -> None:
        if dialog._status.text() == status and not dialog._packing_only:
            dialog._status.setText(str(result or default))

    worker = BackgroundWorker(job)
    worker.signals.result.connect(display)
    worker.signals.error.connect(display)
    worker.start()


def _print_notice(packages: int) -> str:
    if packages == 1:
        return "Einzelpaket · Packliste optional · nur PLC-Marke drucken"
    return "Mehrpaket · fehlende Packlisten automatisch einreihen"


def update_totals(dialog: PlcLabelPrintDialog) -> None:
    remember(dialog)
    if dialog._context.blocked:
        dialog._totals.setText("Historie lückenhaft · Automatische Restverteilung pausiert")
        return
    state = dialog._snapshot_parcel_state()
    if not state or not state[0]:
        return
    try:
        rows = [[allocation.parse(value) for value in row] for row in state[0]]
        update_remaining(dialog, rows)
        rest = allocation.validate(rows, dialog._packing_open_quantities, dialog._is_b2b_packing_order(),
                                   dialog._context.bonus_limit)
    except ValueError as exc:
        dialog._totals.setText(str(exc))
        if isinstance(exc, allocation.AllocationError):
            dialog._packing_table.setCurrentCell(exc.row + 1, exc.package + 2)
        dialog._packing_print_btn.setEnabled(False)
        dialog._send_btn.setEnabled(False)
        dialog._step.setEnabled(not dialog._packing_only)
        return
    enabled = not dialog._has_active_write_worker()
    dialog._packing_print_btn.setEnabled(enabled)
    dialog._send_btn.setEnabled(enabled)
    dialog._step.setEnabled(True)
    show_totals(dialog, rows, rest)


def show_totals(dialog: PlcLabelPrintDialog, rows: list[list[allocation.Allocation]], rest: list[int]) -> None:
    physical = sum(cell.physical for row in rows for cell in row)
    assigned = sum(dialog._packing_open_quantities) - sum(rest)
    items = [item for item in dialog._packing_items if not item.is_digital]
    net = sum(cell.physical * float(item.unit_weight_kg or 0) for item, row in zip(items, rows) for cell in row)
    weight = f"{net:.3f} kg Ware" if all(item.unit_weight_kg for item in items) else "Stückgewicht fehlt"
    packages = "Paket" if len(rows[0]) == 1 else "Pakete"
    dialog._totals.setText(
        f"{assigned} von {sum(dialog._packing_open_quantities)} Basisstücken · {physical} physisch"
        f" · {weight} · Rest {sum(rest)} · {len(rows[0])} {packages} · mindestens {(len(rows[0]) + 1) // 2} Blatt A5"
    )


def update_remaining(dialog: PlcLabelPrintDialog, rows: list[list[allocation.Allocation]]) -> None:
    table = dialog._packing_table
    table.blockSignals(True)
    try:
        for index, row in enumerate(rows):
            remaining = dialog._packing_open_quantities[index] - sum(cell.base for cell in row)
            field = table.item(index + 1, table.columnCount() - 1)
            if field is not None:
                field.setText(str(remaining))
                field.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    finally:
        table.blockSignals(False)


def fill(dialog: PlcLabelPrintDialog) -> None:
    state = dialog._snapshot_parcel_state()
    if not state or dialog._context.blocked:
        return
    try:
        for index, row in enumerate(state[0]):
            cells = [allocation.parse(value) for value in row]
            remaining = dialog._packing_open_quantities[index] - sum(cell.base for cell in cells)
            if remaining > 0:
                row[0] = str(allocation.Allocation(cells[0].base + remaining, cells[0].bonus))
    except ValueError as exc:
        dialog._status.setText(str(exc))
        return
    dialog._rebuild_parcel_controls(state=state)


def move(dialog: PlcLabelPrintDialog) -> None:
    table = dialog._packing_table
    row, col = table.currentRow(), table.currentColumn()
    count = dialog._package_count.value()
    if dialog._context.blocked or row < 1 or not 2 <= col < count + 2 or count < 2:
        dialog._status.setText("Menge in einer Paketspalte auswählen")
        return
    try:
        source_cell = table.item(row, col)
        assert source_cell is not None
        source = allocation.parse(source_cell.text())
        target, ok = QInputDialog.getInt(dialog, "Verschieben", "Zielpaket", 2 if col == 2 else 1, 1, count)
        if not ok or target + 1 == col:
            return
        dest_cell = table.item(row, target + 1)
        assert dest_cell is not None
        dest = allocation.parse(dest_cell.text())
        amount, ok = QInputDialog.getText(dialog, "Verschieben", "Basis + Gratis", text=str(source))
        if not ok:
            return
        value = allocation.parse(amount)
        if value.base > source.base or value.bonus > source.bonus:
            raise ValueError("Menge übersteigt Paketinhalt")
        table.blockSignals(True)
        try:
            source_cell.setText(str(allocation.Allocation(source.base - value.base, source.bonus - value.bonus)))
            dest_cell.setText(str(allocation.Allocation(dest.base + value.base, dest.bonus + value.bonus)))
        finally:
            table.blockSignals(False)
        dialog._update_parcel_summaries()
    except ValueError as exc:
        dialog._status.setText(str(exc))


def confirm_distribution(dialog: PlcLabelPrintDialog, weights: list[float]) -> bool:
    text = "\n".join(f"Paket {number} · {weight:.2f} kg Warengewicht" for number, weight in enumerate(weights, 1))
    box = QMessageBox(dialog)
    box.setWindowTitle("Verteilung prüfen")
    box.setText(text + "\n\nJe Paket 0,8 kg Reserve. Bruttogewichte nach dem Packen eintragen.")
    accept = box.addButton("Übernehmen", QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
    box.exec()
    return box.clickedButton() is accept


def output(dialog: PlcLabelPrintDialog, preview: bool) -> None:
    if dialog._has_active_write_worker() or not dialog._packing_print_btn.isEnabled():
        return
    try:
        _, contexts = dialog._build_parcels_and_packing_lists(
            reference=dialog._build_reference(), package_type="PC", allow_partial=True, list_only=True
        )
        if not dialog._confirm_allocation_warnings(action="Packliste"):
            return
    except ValueError as exc:
        dialog._status.setText(str(exc))
        return

    def job() -> Path:
        if preview:
            path = Path(dialog._preview_dir.name) / "Vorschau.pdf"
            path.write_bytes(documents.preview(contexts))
            return path
        repo = dialog._container.resolve(PlcShipmentRepository)
        return shipment_documents.packing(
            repo.ledger, repo.scope(dialog._summary.id), dialog._label_archive.packing_lists_dir, contexts
        ).path

    def display(path: Path) -> None:
        dialog._status.setText("Vorschau" if preview else f"Gespeichert · {path.name}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    worker = BackgroundWorker(job)
    worker.signals.result.connect(display)
    worker.signals.error.connect(dialog._on_packing_lists_print_error)
    worker.signals.finished.connect(lambda: dialog._on_packing_lists_print_finished(worker))
    dialog._packing_print_worker = worker
    worker.start()

def review(dialog: PlcLabelPrintDialog) -> None:
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    ArticleReview(dialog).exec()
