"""Invoice-local packing and shipment history using the existing PLC editor."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QBoxLayout, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QTabWidget, QVBoxLayout, QWidget,
)

from xw_office.core.worker import BackgroundWorker
from xw_office.services.plc import allocation, documents, shipment_documents
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.ui.modules.rechnungen.plc_evidence_dialog import PlcEvidenceDialog
from xw_office.ui.modules.rechnungen import packing_actions, shipping_remainder
from xw_office.ui.modules.rechnungen.packing_actions import article
from xw_office.ui.modules.rechnungen.packing_draft import remember, undo
from xw_office.ui.widgets.actions import ActionButton

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


def setup_workspace(dialog: PlcLabelPrintDialog) -> None:
    dialog.setWindowTitle("Pakete & Versand")
    root = dialog.layout()
    assert isinstance(root, QVBoxLayout)
    tabs = dialog._tabs = QTabWidget(dialog)
    page = dialog._packing_page = QWidget()
    layout = QVBoxLayout(page)
    tabs.addTab(page, "Packen")
    history = dialog._history = PlcEvidenceDialog(
        dialog._container, invoice_id=dialog._summary.id, invoice_number=dialog._summary.invoice_number,
        parent=dialog, mode="LIVE", reference=dialog._summary.wix_order_number() or dialog._summary.invoice_number,
        archive=dialog._label_archive,
    )
    history.setWindowFlags(Qt.WindowType.Widget)
    dialog.finished.connect(lambda: _stop_reads(dialog))
    _setup_header(dialog, root)
    root.insertWidget(1, tabs, 1)
    history._review.clicked.connect(lambda: review(dialog))
    history._resume.clicked.connect(dialog._resume_pending)
    history.print_reconciled.connect(dialog._load_context)
    dialog._rest = shipping_remainder.action(dialog)
    history.allocation_changed.connect(lambda: tabs.setTabEnabled(0, False))
    history_layout = history.layout()
    assert history_layout is not None
    history_layout.addWidget(dialog._rest)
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
    QShortcut(QKeySequence("Ctrl+I"), page, lambda: article(dialog, dialog._packing_table.currentRow(), 0))
    dialog._undo = []
    QShortcut(QKeySequence("Ctrl+Z"), page, lambda: undo(dialog))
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
    dialog._print_status = PrintStatus(dialog)
    _configure_keyboard(dialog)
    dialog._customer_type_b2b.toggled.connect(lambda: update_totals(dialog))
    tabs.currentChanged.connect(lambda index: set_page(dialog, index))
    tabs.currentChanged.connect(lambda index: shipping_remainder.enter(dialog, index))


def _stop_reads(dialog: PlcLabelPrintDialog) -> None:
    history = dialog._history
    history._closing = True
    if history._worker is not None and history._write_worker is None:
        history._worker.cancel()
    if dialog._load_worker is not None and dialog._load_worker.isRunning():
        dialog._load_worker.cancel()


def _setup_header(dialog: PlcLabelPrintDialog, root: QVBoxLayout) -> None:
    title = f"Pakete & Versand    ·    Rechnung {dialog._summary.invoice_number or dialog._summary.id}"
    header = QLabel(title)
    header.setObjectName("shippingHeader")
    header.setStyleSheet("font-size: 18px; font-weight: 700")
    root.insertWidget(0, header)
    dialog._history.write_state_changed.connect(
        lambda busy: header.setText(f"{title}    ·    Änderung wird gespeichert …" if busy else title)
    )


def _configure_keyboard(dialog: PlcLabelPrintDialog) -> None:
    QShortcut(QKeySequence("Ctrl+F"), dialog, lambda: focus_search(dialog))
    for button in dialog.findChildren(ActionButton):
        button.setAutoDefault(False)
        button.setDefault(False)
    dialog._packing_table.setTabKeyNavigation(False)
    dialog._packing_table.setToolTip("Artikeldetails mit Strg+I oder Doppelklick auf den Artikel")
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
    dialog._bonus_proposal = ActionButton("Gratisstücke vorschlagen", "draft")
    dialog._bonus_proposal.setEnabled(False)
    dialog._bonus_proposal.clicked.connect(lambda: packing_actions.propose_bonus(dialog))
    toolbar.addWidget(dialog._bonus_proposal)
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


def set_writing(dialog: PlcLabelPrintDialog, active: bool) -> None:
    dialog._tabs.setEnabled(not active)
    if active:
        dialog._step.setEnabled(False)
        dialog._packing_print_btn.setEnabled(False)
        return
    dialog._update_parcel_summaries()


def set_page(dialog: PlcLabelPrintDialog, index: int) -> None:
    dialog._step.setVisible(index == 0)
    dialog._send_btn.setVisible(index == 0 and not dialog._packing_only)
    dialog._packing_print_btn.setVisible(index == 0 and dialog._packing_only)


def focus_search(dialog: PlcLabelPrintDialog) -> None:
    if not dialog._tabs.isEnabled():
        return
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
    dialog._packing_page.setEnabled(True)
    shipping_remainder.update(dialog)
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
    dialog._print_status.set_step(active)


class PrintStatus(QTimer):
    """Only show a print check for the current label draft."""

    def __init__(self, dialog: PlcLabelPrintDialog) -> None:
        super().__init__(dialog)
        self.dialog = dialog
        self.worker: BackgroundWorker | None = None
        self.previous = ""
        self.setSingleShot(True)
        self.setInterval(150)
        self.timeout.connect(self.check)
        dialog.finished.connect(self.cancel)
        for edit in (dialog._weight_edit, dialog._primary_order_number, dialog._secondary_order_number):
            edit.textChanged.connect(self.request)
        dialog._packing_table.itemChanged.connect(self.request)
        dialog._customer_type_b2b.toggled.connect(self.request)

    def set_step(self, active: bool) -> None:
        if active:
            self.previous = self.dialog._status.text()
            self.request()
            return
        self.cancel()
        if not self.dialog._has_active_write_worker():
            self.dialog._status.setText(self.previous)

    def cancel(self) -> None:
        self.stop()
        if self.worker:
            self.worker.cancel()
            self.worker = None

    def request(self) -> None:
        self.cancel()
        if self.dialog._packing_only or self.dialog._has_active_write_worker():
            return
        self.dialog._status.setText("Packliste wird geprüft …")
        self.start()

    def check(self) -> None:
        dialog = self.dialog
        if dialog._packing_only or dialog._has_active_write_worker():
            return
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
            if self.worker is worker and dialog._status.text() == status:
                dialog._status.setText(str(result or default))

        self.worker = worker = BackgroundWorker(job)
        worker.signals.result.connect(display)
        worker.signals.error.connect(display)
        worker.start()


def _print_notice(packages: int) -> str:
    if packages == 1:
        return "Einzelpaket · Packliste optional · nur PLC-Marke drucken"
    return "Mehrpaket · fehlende Packlisten automatisch einreihen"


def update_totals(dialog: PlcLabelPrintDialog) -> None:
    remember(dialog)
    dialog._bonus_proposal.setEnabled(False)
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
    dialog._bonus_proposal.setEnabled(enabled and dialog._is_b2b_packing_order() and bool(dialog._context.bonus_limit))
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
        packing_actions.accessible_cells(dialog, rows)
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
        dialog._verify_current_draft(contexts)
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
    dialog._update_send_button_state()
    worker.start()

def review(dialog: PlcLabelPrintDialog) -> None:
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    ArticleReview(dialog).exec()
