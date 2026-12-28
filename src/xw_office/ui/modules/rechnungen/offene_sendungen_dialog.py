"""Dialog for OFFENE SENDUNGEN workflow."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import re
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QDialog,
    QCheckBox,
    QComboBox,
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QScrollArea,
    QTableView,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from xw_office.core.container import Container
from xw_office.core.worker import BackgroundWorker
from xw_office.models.customer_aftercare import CustomerAftercareCase
from xw_office.services.customer_aftercare.service import CustomerAftercareService
from xw_office.services.customer_aftercare.wrong_delivery import WrongDeliveryService
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.printing.label_printer import LabelPrinter
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.sendungen.service import (
    OffeneSendungenService,
    SendungCase,
    SendungExtraction,
    SendungPdfAttachment,
    SendungProductLine,
)
from xw_office.ui.design_tokens import ACCENT
from xw_office.ui.modules.rechnungen.customer_aftercare_tab import CustomerAftercareTab
from xw_office.ui.modules.rechnungen.shipment_overview import SupplementDetails, shipment_rows, supplement_details
from xw_office.ui.modules.rechnungen.wrong_delivery_dialog import WrongDeliveryDialog


class _SendungProductsModel(QAbstractTableModel):
    _headers = ["Anz.", "Produkt", "SKU", "Notiz", "Gratis", "Preis (€)", "Keine Retoure"]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[SendungProductLine] = []

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()
    ) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()
    ) -> int:
        return 0 if parent.isValid() else len(self._headers)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        if index.column() in (4, 6) and role == Qt.ItemDataRole.CheckStateRole:
            checked = row.free_delivery if index.column() == 4 else row.no_return_required
            return Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        values = [row.quantity, row.name, row.sku, row.note, "", row.delivery_price, ""]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return values[index.column()]
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() in (0, 4, 5, 6):
            return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def setData(
        self,
        index: QModelIndex | QPersistentModelIndex,
        value: object,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return False
        row = self._rows[index.row()]
        if role == Qt.ItemDataRole.CheckStateRole and index.column() in (4, 6):
            checked = value == Qt.CheckState.Checked or value == Qt.CheckState.Checked.value
            if index.column() == 4:
                self._rows[index.row()] = replace(row, free_delivery=checked)
                right = self.index(index.row(), 5)
                self.dataChanged.emit(index, right, [role, Qt.ItemDataRole.DisplayRole])
            else:
                self._rows[index.row()] = replace(row, no_return_required=checked)
                self.dataChanged.emit(index, index, [role])
            return True
        if role != Qt.ItemDataRole.EditRole or index.column() in (4, 6):
            return False
        values = [row.quantity, row.name, row.sku, row.note]
        if index.column() <= 3:
            values[index.column()] = str(value or "").strip()
            self._rows[index.row()] = replace(
                row,
                quantity=values[0] or "1",
                name=values[1],
                sku=values[2],
                note=values[3],
            )
        elif index.column() == 5 and not row.free_delivery:
            self._rows[index.row()] = replace(row, delivery_price=str(value or "").strip())
        else:
            return False
        self.dataChanged.emit(index, index, [role])
        return True

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() in (4, 6):
            return base | Qt.ItemFlag.ItemIsUserCheckable
        if index.column() == 5 and self._rows[index.row()].free_delivery:
            return base
        return base | Qt.ItemFlag.ItemIsEditable

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self._headers[section]
        return None

    def set_products(self, rows: list[SendungProductLine]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def add_product(self, product: SendungProductLine) -> None:
        row = len(self._rows)
        self.beginInsertRows(QModelIndex(), row, row)
        self._rows.append(product)
        self.endInsertRows()

    def remove_row(self, row: int) -> None:
        if not (0 <= row < len(self._rows)):
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        del self._rows[row]
        self.endRemoveRows()

    def products(self) -> list[SendungProductLine]:
        return [row for row in self._rows if str(row.name or "").strip()]


class OffeneSendungenDialog(QDialog):
    """Sendungen workflow based on legacy Daily-Business behavior, without UI blocking."""

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._service: OffeneSendungenService | None = None
        self._cases: list[SendungCase] = []
        self._shipments: list[SendungCase] = []
        self._linked: dict[str, CustomerAftercareCase] = {}
        self.start_invoice_id = ""
        self._open_case_count = 0
        self._initial_case_id = ""
        self._load_worker: BackgroundWorker | None = None
        self._detail_worker: BackgroundWorker | None = None
        self._detail_workers: list[BackgroundWorker] = []
        self._action_worker: BackgroundWorker | None = None
        self._allow_action_close = False
        self._closing = False
        self._load_seq = 0
        self._detail_seq = 0
        self._loaded_detail: tuple[str, SendungExtraction] | None = None
        self._recipient_names: dict[str, str] = {}
        self._silent_refresh_scheduled = False
        self._silent_refresh_pending = False
        self._silent_refresh_timer = QTimer(self)
        self._silent_refresh_timer.setSingleShot(True)
        self._silent_refresh_timer.timeout.connect(
            lambda: self._load_cases(refresh=True, preserve=True, silent=True)
        )
        self._wrong_delivery_locked = False
        self._supplement_id = ""
        self._products_model = _SendungProductsModel(self)
        self._build_ui()
        QTimer.singleShot(0, lambda: self._load_cases(refresh=False))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._action_worker is not None and not self._allow_action_close:
            event.ignore()
            return
        self._invalidate_dialog_callbacks()
        super().closeEvent(event)

    def accept(self) -> None:
        if self._action_worker is not None and not self._allow_action_close:
            return
        self._invalidate_dialog_callbacks()
        super().accept()

    def reject(self) -> None:
        if self._action_worker is not None and not self._allow_action_close:
            return
        self._invalidate_dialog_callbacks()
        super().reject()

    def _invalidate_dialog_callbacks(self) -> None:
        self._closing = True
        self._load_seq += 1
        self._detail_seq += 1

    def _build_ui(self) -> None:
        self.setWindowTitle("Rechnungen · Versand")
        self.setMinimumSize(1000, 620)
        self.resize(1500, 920)

        outer = QVBoxLayout(self)
        self._tabs = QTabBar()
        self._tabs.setExpanding(False)
        self._tabs.setDrawBase(False)
        self._tabs.setStyleSheet(
            "QTabBar::tab { padding: 8px 14px; }"
            f"QTabBar::tab:selected {{ border-bottom: 3px solid {ACCENT}; font-weight: 700; }}"
        )
        for label in ("OFFENE SENDUNGEN", "FALSCHLIEFERUNGEN", "NACHLIEFERUNGEN"):
            self._tabs.addTab(label)
        outer.addWidget(self._tabs)
        self._pages = QStackedWidget()
        outer.addWidget(self._pages)
        sendungen_tab = QWidget()
        root = QVBoxLayout(sendungen_tab)
        top = QHBoxLayout()
        self._status = QLabel("-")
        top.addWidget(self._status, stretch=1)
        self._btn_refresh = ActionButton("Aktualisieren", "refresh")
        self._btn_refresh.clicked.connect(
            lambda: self._load_cases(refresh=True, preserve=True)
        )
        top.addWidget(self._btn_refresh)
        self._btn_extract = ActionButton("KI auswerten", "refresh")
        self._btn_extract.clicked.connect(lambda: self._extract_selected(force=True))
        top.addWidget(self._btn_extract)
        root.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("shipments_columns")
        splitter.setChildrenCollapsible(False)
        left = QWidget()
        left.setMinimumWidth(190)
        left.setMaximumWidth(310)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        self._list_heading = QLabel("SENDUNGEN")
        left_lay.addWidget(self._list_heading)
        self._list = QListWidget()
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.currentRowChanged.connect(self._on_case_selected)
        left_lay.addWidget(self._list)
        splitter.addWidget(left)

        mail_panel = QWidget()
        mail_lay = QVBoxLayout(mail_panel)
        mail_lay.setContentsMargins(8, 0, 8, 0)
        mail_lay.setSpacing(7)
        self._summary_heading = QLabel("KI-ZUSAMMENFASSUNG")
        mail_lay.addWidget(self._summary_heading)

        self._summary = QLabel("Keine Sendung ausgewählt")
        self._summary.setWordWrap(True)
        self._summary.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._summary.setStyleSheet(
            "background-color: rgba(22, 163, 74, 0.16);"
            "border-left: 3px solid #22a75a; border-radius: 4px;"
            "font-size: 16px; font-weight: normal; padding: 12px;"
        )
        self._summary.setTextFormat(Qt.TextFormat.PlainText)
        summary_scroll = QScrollArea()
        summary_scroll.setWidgetResizable(True)
        summary_scroll.setFrameShape(QFrame.Shape.NoFrame)
        summary_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        summary_scroll.setMinimumHeight(170)
        summary_scroll.setMaximumHeight(240)
        summary_scroll.setWidget(self._summary)
        mail_lay.addWidget(summary_scroll, stretch=3)

        self._meta = QLabel("")
        self._meta.setTextFormat(Qt.TextFormat.PlainText)
        self._meta.setWordWrap(True)
        self._meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._meta.setObjectName("desktopMuted")
        mail_lay.addWidget(self._meta)

        mail_lay.addWidget(QLabel("MAILVERLAUF"))
        self._thread = QPlainTextEdit()
        self._thread.setReadOnly(True)
        self._thread.setPlaceholderText("Mailtext wird geladen…")
        self._thread.setMinimumHeight(90)
        mail_lay.addWidget(self._thread, stretch=2)

        self._pdf_label = QLabel("PDF-ANHÄNGE")
        mail_lay.addWidget(self._pdf_label)
        self._pdf_select = QComboBox()
        self._pdf_select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._pdf_select.currentTextChanged.connect(self._pdf_select.setToolTip)
        mail_lay.addWidget(self._pdf_select)
        pdf_actions = QHBoxLayout()
        self._btn_pdf_preview = ActionButton("Vorschau", "file")
        self._btn_pdf_open = ActionButton("PDF öffnen", "file")
        self._btn_pdf_preview.clicked.connect(lambda: self._open_pdf_attachment(preview=True))
        self._btn_pdf_open.clicked.connect(lambda: self._open_pdf_attachment(preview=False))
        pdf_actions.addWidget(self._btn_pdf_preview)
        pdf_actions.addWidget(self._btn_pdf_open)
        mail_lay.addLayout(pdf_actions)
        self._set_pdf_attachments(())

        self._detail_status = QLabel("")
        self._detail_status.setTextFormat(Qt.TextFormat.PlainText)
        self._detail_status.setWordWrap(True)
        self._detail_status.setObjectName("desktopMuted")
        mail_lay.addWidget(self._detail_status)
        splitter.addWidget(mail_panel)

        work_panel = self._build_shipping_panel()

        splitter.addWidget(work_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 1)
        splitter.setSizes([235, 570, 695])
        root.addWidget(splitter)
        self._pages.addWidget(sendungen_tab)
        try:
            aftercare_tab: QWidget = CustomerAftercareTab(self._container, self._pages)
        except KeyError:
            aftercare_tab = QWidget()
            fallback_layout = QVBoxLayout(aftercare_tab)
            fallback_layout.addWidget(
                QLabel("Nachlieferungen benötigen eine konfigurierte Datenbank.")
            )
        self._pages.addWidget(aftercare_tab)
        self._tabs.currentChanged.connect(self._change_tab)
        self._set_actions_enabled(False)

    def _build_shipping_panel(self) -> QWidget:
        work_panel = QWidget()
        work_lay = QVBoxLayout(work_panel)
        work_lay.setContentsMargins(8, 0, 0, 0)
        work_lay.setSpacing(7)
        work_scroll = QScrollArea()
        work_scroll.setWidgetResizable(True)
        work_scroll.setFrameShape(QFrame.Shape.NoFrame)
        work_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        work_content = QWidget()
        work_content_lay = QVBoxLayout(work_content)
        work_content_lay.setContentsMargins(0, 0, 6, 0)
        work_content_lay.setSpacing(8)
        self._retained = QLabel()
        self._retained.setTextFormat(Qt.TextFormat.PlainText)
        self._retained.setWordWrap(True)
        self._retained.setStyleSheet("padding: 10px; border-left: 3px solid #d6aa54; font-weight: 600;")
        work_content_lay.addWidget(self._retained)
        self._products_heading = QLabel("PRODUKTE")
        work_content_lay.addWidget(self._products_heading)

        self._products = QTableView()
        self._products.setModel(self._products_model)
        self._products.verticalHeader().setDefaultSectionSize(28)
        self._products.horizontalHeader().setFixedHeight(30)
        self._products.setAlternatingRowColors(True)
        self._products.setShowGrid(False)
        self._products.setMinimumHeight(150)
        self._products.setMaximumHeight(300)
        self._products.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        for column, width in enumerate((45, 190, 75, 120, 55, 70, 95)):
            self._products.setColumnWidth(column, width)
        work_content_lay.addWidget(self._products)

        product_row = QHBoxLayout()
        self._btn_add_product = ActionButton("Produkt", "draft")
        self._btn_add_product.clicked.connect(
            lambda: self._add_product_row(SendungProductLine())
        )
        product_row.addWidget(self._btn_add_product)
        self._btn_remove_product = ActionButton("Entfernen", "close")
        self._btn_remove_product.clicked.connect(self._remove_selected_product_row)
        product_row.addWidget(self._btn_remove_product)
        product_row.addStretch(1)
        work_content_lay.addLayout(product_row)

        work_content_lay.addWidget(QLabel("LIEFERANSCHRIFT"))
        self._address = QPlainTextEdit()
        self._address.setPlaceholderText("Eine Adresszeile pro Zeile")
        self._address.setMinimumHeight(105)
        self._address.setMaximumHeight(150)
        work_content_lay.addWidget(self._address)
        self._btn_label = ActionButton("Label drucken", "label")
        self._btn_label.clicked.connect(self._print_label)
        work_content_lay.addWidget(self._btn_label, alignment=Qt.AlignmentFlag.AlignLeft)

        self._note_heading = QLabel("KURZNOTIZ")
        work_content_lay.addWidget(self._note_heading)
        self._manual_text = QPlainTextEdit()
        self._manual_text.setPlaceholderText("Notiz für den Lieferschein")
        self._manual_text.setMinimumHeight(65)
        self._manual_text.setMaximumHeight(100)
        work_content_lay.addWidget(self._manual_text)

        self._delivery_heading = QLabel("LIEFERSCHEIN")
        work_content_lay.addWidget(self._delivery_heading)

        delivery_row = QHBoxLayout()
        self._btn_delivery_show = ActionButton("Lieferschein anzeigen", "eye")
        self._btn_delivery_show.clicked.connect(self._show_delivery_note)
        delivery_row.addWidget(self._btn_delivery_show)
        self._btn_delivery_print = ActionButton("Lieferschein drucken", "print")
        self._btn_delivery_print.clicked.connect(self._print_delivery_note)
        delivery_row.addWidget(self._btn_delivery_print)
        delivery_row.addStretch(1)
        work_content_lay.addLayout(delivery_row)
        work_content_lay.addStretch(1)
        work_scroll.setWidget(work_content)
        work_lay.addWidget(work_scroll, stretch=1)

        self._free_replacement = QCheckBox("Nur Ersatz versenden · keine Zusatzrechnung")
        self._free_replacement.toggled.connect(lambda: self._set_actions_enabled(self._current_detail() is not None))
        work_lay.addWidget(self._free_replacement)
        done_row = QHBoxLayout()
        self._btn_wrong_delivery = ActionButton("Zusatzrechnung prüfen", "exchange", role="primary")
        self._btn_wrong_delivery.setToolTip(
            "B2B · Behaltene Ausgabe verrechnen und kostenfreie Nachlieferung für START vorbereiten"
        )
        self._btn_wrong_delivery.clicked.connect(self._wrong_delivery)
        self._btn_start = ActionButton("Zusatzrechnung und Versand drucken", "print", role="primary")
        self._btn_start.clicked.connect(self._start_supplement)
        self._btn_start.setToolTip("Öffnet START für diese Zusatzrechnung mit Lieferschein und Label.")
        done_row.addWidget(self._btn_wrong_delivery)
        done_row.addWidget(self._btn_start)
        done_row.addStretch(1)
        self._btn_done = ActionButton("Erledigt", "check", role="primary")
        self._btn_done.setToolTip("Sendung erledigt")
        self._btn_done.setAccessibleName("Sendung erledigt")
        self._btn_done.clicked.connect(self._mark_done)
        done_row.addWidget(self._btn_done)
        work_lay.addLayout(done_row)
        return work_panel

    def focus_shipment(self, kind: str, case_id: str = "") -> None:
        if kind in {"aftercare", "redelivery"}:
            self._tabs.setCurrentIndex(2)
            tab = self._pages.currentWidget()
            if isinstance(tab, CustomerAftercareTab):
                tab.select_case(case_id)
            return
        self._initial_case_id = case_id
        index = 1 if kind == "wrong_delivery" else 0
        if self._tabs.currentIndex() != index:
            self._tabs.setCurrentIndex(index)
        elif self._service is not None:
            self._populate_shipments(preserve=False)

    def _change_tab(self, index: int) -> None:
        self._pages.setCurrentIndex(int(index == 2))
        if index != 2:
            self._populate_shipments(preserve=False)

    def open_count(self) -> int:
        return self._open_case_count

    def _load_cases(
        self,
        *,
        refresh: bool,
        preserve: bool = False,
        silent: bool = False,
    ) -> None:
        if self._load_worker is not None and self._load_worker.isRunning():
            return
        self._load_seq += 1
        # A preserving refresh is intentionally allowed to run alongside the
        # selected case's detail extraction. A Graph refresh must not discard
        # the result of an extraction that is still in progress.
        if not preserve:
            self._invalidate_detail_load()
        seq = self._load_seq
        selected = self._current_case()
        selected_id = selected.id if preserve and selected is not None else ""
        self._status.setText(
            "Aktualisiere offene Sendungen..." if preserve else "Lade offene Sendungen..."
        )
        if not preserve:
            self._list.setEnabled(False)
            self._list.clear()
            self._clear_detail("Lade offene Sendungen...")

        container = self._container
        current_service = self._service

        def job() -> tuple[
            OffeneSendungenService, list[SendungCase], dict[str, str], dict[str, str], dict[str, CustomerAftercareCase]
        ]:
            service = current_service or container.resolve(OffeneSendungenService)
            if refresh:
                service.refresh_from_graph(
                    lookback_days=20,
                    max_items=150,
                    allow_interactive_auth=not silent,
                )
            cases, linked = service.shipment_overview() if isinstance(service, OffeneSendungenService) else (
                service.load_open_cases(), {}
            )
            names_loader = getattr(service, "load_cached_recipient_names", None)
            names = names_loader(cases) if callable(names_loader) else {}
            summaries_loader = getattr(service, "load_cached_summaries", None)
            summaries = summaries_loader(cases) if callable(summaries_loader) else {}
            return (
                service,
                cases,
                names if isinstance(names, dict) else {},
                summaries if isinstance(summaries, dict) else {},
                linked,
            )

        self._load_worker = BackgroundWorker(job)
        self._load_worker.signals.result.connect(
            lambda result, token=seq, keep=preserve, cid=selected_id: self._on_cases_loaded(
                token, result, preserve=keep, selected_id=cid
            )
        )
        self._load_worker.signals.error.connect(
            lambda exc, token=seq, keep=preserve: self._on_cases_load_error(
                exc, seq=token, preserve=keep
            )
        )
        self._load_worker.signals.finished.connect(lambda: setattr(self, "_load_worker", None))
        self._load_worker.start()

    def _on_cases_loaded(
        self,
        seq: int,
        result: object,
        *,
        preserve: bool = False,
        selected_id: str = "",
    ) -> None:
        if self._closing or not isValid(self):
            return
        if seq != self._load_seq:
            return
        # The user may have selected another case while the refresh was running.
        # Preserve the selection at completion, together with its displayed details.
        if preserve:
            current = self._current_case()
            selected_id = current.id if current is not None else ""
        if not isinstance(result, tuple) or len(result) != 5:
            return
        self._service, self._shipments, names, self._cached_summaries, self._linked = result
        self._open_case_count = len(self._shipments)
        self._recipient_names = (self._recipient_names if preserve else {}) | dict(names)
        self._populate_shipments(preserve=preserve, selected_id=selected_id)
        if not preserve and not self._silent_refresh_scheduled:
            self._silent_refresh_pending = True
            self._schedule_silent_refresh()

    def _populate_shipments(self, *, preserve: bool, selected_id: str = "") -> None:
        wrong = self._tabs.currentIndex() == 1
        self._cases = shipment_rows(self._shipments, self._linked, wrong=wrong)
        self._list_heading.setText("FALSCHLIEFERUNGEN" if wrong else "SENDUNGEN")
        selected_id = self._initial_case_id or selected_id
        if self._service is not None:
            self._initial_case_id = ""
        selected_row = self._fill_list(selected_id)
        labels = ("Falschlieferung", "Falschlieferungen") if wrong else ("offene Sendung", "offene Sendungen")
        self._status.setText(f"{len(self._cases)} {labels[int(len(self._cases) != 1)]}")
        if not self._cases:
            self._invalidate_detail_load()
            self._clear_detail("Keine offenen Falschlieferungen." if wrong else "Keine offenen Sendungen.")
            return
        if preserve and self._selection_unchanged(selected_row, selected_id):
            return
        self._on_case_selected(selected_row)

    def _selection_unchanged(self, selected_row: int, selected_id: str) -> bool:
        if self._cases[selected_row].id != selected_id:
            return False
        return (selected_id in self._linked) == self._wrong_delivery_locked

    def _fill_list(self, selected_id: str) -> int:
        self._list.blockSignals(True)
        self._list.clear()
        selected_row = 0
        for row, case in enumerate(self._cases):
            item = QListWidgetItem(self._case_list_text(case))
            item.setToolTip(item.text())
            item.setData(Qt.ItemDataRole.UserRole, case.id)
            self._list.addItem(item)
            if case.id == selected_id:
                selected_row = row
        self._list.setCurrentRow(selected_row if self._cases else -1)
        self._list.blockSignals(False)
        self._list.setEnabled(self._action_worker is None)
        return selected_row

    def _schedule_silent_refresh(self) -> None:
        if not self._silent_refresh_pending or self._silent_refresh_scheduled:
            return
        self._silent_refresh_pending = False
        self._silent_refresh_scheduled = True
        self._silent_refresh_timer.start(600)

    def _case_list_text(self, case: SendungCase, *, recipient_name: str = "") -> str:
        raw_date = str(case.received_at or "").strip()
        short_date = raw_date[:10]
        try:
            short_date = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).strftime("%d.%m.")
        except ValueError:
            if len(raw_date) >= 10:
                short_date = f"{raw_date[8:10]}.{raw_date[5:7]}."
        display_name = (
            str(recipient_name or "").strip()
            or self._recipient_names.get(case.id, "").strip()
            or str(case.sender_name or "").strip()
            or str(case.sender or "").strip()
            or "Unbekannt"
        )
        linked = self._linked.get(case.id)
        if linked:
            return f"{linked.customer_name or display_name}\n{linked.sevdesk_invoice_number or 'Entwurf prüfen'}"
        return f"{short_date} {display_name}"

    def _on_cases_load_error(
        self, exc: Exception, *, seq: int | None = None, preserve: bool = False
    ) -> None:
        if self._closing or not isValid(self) or (seq is not None and seq != self._load_seq):
            return
        self._list.setEnabled(True)
        self._status.setText(
            f"{len(self._cases)} offene Sendungen · Aktualisierung fehlgeschlagen"
            if preserve else "Laden fehlgeschlagen"
        )
        if not preserve:
            self._clear_detail("Offene Sendungen konnten nicht geladen werden.")
        QMessageBox.warning(self, "OFFENE SENDUNGEN", f"Laden fehlgeschlagen:\n\n{exc}")

    def _current_case(self) -> SendungCase | None:
        idx = self._list.currentRow()
        if idx < 0 or idx >= len(self._cases):
            return None
        return self._cases[idx]

    def _require_service(self) -> OffeneSendungenService:
        service = self._service
        if service is None:
            raise RuntimeError("Sendungsservice ist noch nicht geladen")
        return service

    def _on_case_selected(self, _row: int) -> None:
        case = self._current_case()
        if case is None:
            return
        self._wrong_delivery_locked = case.id in self._linked
        self._supplement_id = ""
        self._free_replacement.setChecked(False)
        is_flow_share = case.source_type == "xw_flow_share"
        self._set_case_metadata(case)
        original_text = case.thread_text or case.body or case.snippet
        self._thread.setPlainText(
            (original_text if is_flow_share else self._compact_thread_text(original_text)) or "Kein Mailverlauf hinterlegt."
        )
        linked = self._linked.get(case.id)
        if linked is not None:
            self._show_linked(linked)
        else:
            self._extract_selected(force=False)

    def _show_linked(self, linked: CustomerAftercareCase) -> None:
        self._invalidate_detail_load()
        self._set_detail_loading("Zusatzrechnung wird geladen …")
        self._summary.setText(linked.note or "Behaltene Ware und kostenfreier Ersatz sind erfasst.")
        self._meta.setText(f"{linked.customer_name} · Originalrechnung {linked.source_invoice_number}")
        self._retained.setText("Zusatzrechnung wird geprüft …")
        seq = self._detail_seq

        def job() -> SupplementDetails:
            items = self._container.resolve(CustomerAftercareService).get_items(linked.id)
            return supplement_details(linked, items)

        def ready(details: SupplementDetails) -> None:
            if self._closing or seq != self._detail_seq:
                return
            self._set_products(details.replacements)
            self._address.setPlainText("\n".join(details.address))
            self._manual_text.setPlainText(details.note)
            self._retained.setText(f"BEHALTEN · ZUSATZRECHNUNG {linked.sevdesk_invoice_number}\n{details.retained}")
            self._supplement_id = details.invoice_id
            if self._supplement_id:
                self._detail_status.setText("START prüft und druckt Rechnung, Lieferschein und Label.")
            else:
                self._detail_status.setText("Entwurf in sevDesk prüfen. Druck gesperrt.")
            self._set_actions_enabled(True)
            self._schedule_silent_refresh()

        worker = BackgroundWorker(job)
        self._detail_worker = worker
        self._detail_workers.append(worker)
        worker.signals.result.connect(ready)
        worker.signals.error.connect(lambda exc: self._on_detail_error(seq, exc))
        worker.signals.finished.connect(lambda: self._on_detail_worker_finished(worker))
        worker.start()

    def _extract_selected(self, *, force: bool) -> None:
        case = self._current_case()
        if case is None or self._wrong_delivery_locked:
            return
        self._invalidate_detail_load()
        seq = self._detail_seq
        case_id = case.id
        self._set_detail_loading("Analysiere Mailverlauf..." if force else "Lade Details...")
        preview = getattr(self, "_cached_summaries", {}).get(case_id, "")
        self._summary.setText(
            preview or f"Mail-Vorschau: {(case.snippet or case.body or case.subject).strip()[:320]}"
        )

        def job() -> tuple[str, SendungExtraction, dict[str, object]]:
            service = self._require_service()
            if isinstance(service, OffeneSendungenService):
                previous_summary = service.load_cached_summary(case_id)
                extraction = service.extract_case_details(
                    case_id,
                    force=force,
                    on_thread_loaded=lambda text: worker.signals.progress.emit(0, text),
                )
            else:
                previous_summary = ""
                extraction = service.extract_case_details(case_id, force=force)
            manual = service.load_manual_fields(case_id)
            if isinstance(service, OffeneSendungenService):
                linked = service.linked_wrong_delivery(case_id)
                if linked:
                    manual = {**manual, "_wrong_delivery": linked.sevdesk_invoice_number or linked.invoice_status}
            if previous_summary:
                manual = {**manual, "_previous_summary": previous_summary}
            return case_id, extraction, manual

        worker = BackgroundWorker(job)
        self._detail_worker = worker
        self._detail_workers.append(worker)
        worker.signals.progress.connect(
            lambda _step, text, token=seq, cid=case_id: self._on_thread_loaded(token, cid, text)
        )
        worker.signals.result.connect(lambda result, token=seq: self._on_detail_loaded(token, result))
        worker.signals.error.connect(lambda exc, token=seq: self._on_detail_error(token, exc))
        worker.signals.finished.connect(lambda w=worker: self._on_detail_worker_finished(w))
        worker.start()

    def _on_thread_loaded(self, seq: int, case_id: str, text: str) -> None:
        if self._closing or not isValid(self) or seq != self._detail_seq:
            return
        case = self._current_case()
        if case is not None and case.id == case_id and text.strip():
            self._thread.setPlainText(self._compact_thread_text(text))

    def _invalidate_detail_load(self) -> None:
        """Ignore obsolete detail results and stop publishing redundant work."""
        self._detail_seq += 1
        self._loaded_detail = None
        worker = self._detail_worker
        if worker is not None and worker.isRunning():
            worker.cancel()

    def _on_detail_worker_finished(self, worker: BackgroundWorker) -> None:
        if self._detail_worker is worker:
            self._detail_worker = None
        try:
            self._detail_workers.remove(worker)
        except ValueError:
            pass

    def _on_detail_loaded(self, seq: int, result: object) -> None:
        if self._closing or not isValid(self):
            return
        if seq != self._detail_seq or not isinstance(result, tuple) or len(result) != 3:
            return
        case_id, extraction, manual = result
        case = self._current_case()
        if case is None or case.id != case_id or not isinstance(extraction, SendungExtraction):
            return
        self._summary.setText(extraction.summary)
        self._cached_summaries = getattr(self, "_cached_summaries", {})
        self._cached_summaries[case_id] = extraction.summary
        self._set_case_metadata(case, extraction)
        if extraction.thread_text and case.source_type != "xw_flow_share":
            self._thread.setPlainText(self._compact_thread_text(extraction.thread_text))
        address = extraction.address_lines
        products = extraction.products
        manual_text = ""
        if isinstance(manual, dict):
            manual_address = manual.get("address_lines")
            if isinstance(manual_address, list) and manual_address:
                address = [str(line).strip() for line in manual_address if str(line).strip()]
            manual_products = manual.get("products")
            if isinstance(manual_products, list) and (manual_products or manual.get("edits_only")):
                products = [
                    SendungProductLine(
                        quantity=str(item.get("quantity") or "1").strip(),
                        name=str(item.get("name") or "").strip(),
                        sku=str(item.get("sku") or "").strip(),
                        note=str(item.get("note") or "").strip(),
                        free_delivery=self._manual_bool(item.get("free_delivery"), default=True),
                        delivery_price=str(item.get("delivery_price") or "5,90").strip() or "5,90",
                        no_return_required=self._manual_bool(item.get("no_return_required"), default=True),
                    )
                    for item in manual_products
                    if isinstance(item, dict) and str(item.get("name") or "").strip()
                ]
            manual_text = str(manual.get("manual_text") or "").strip()
        self._address.setPlainText("\n".join(address))
        if address:
            row = self._list.currentRow()
            item = self._list.item(row)
            case = self._current_case()
            if item is not None and case is not None:
                recipient_name = str(address[0] or "").strip()
                self._recipient_names[case.id] = recipient_name
                item.setText(self._case_list_text(case, recipient_name=recipient_name))
        self._set_products(products)
        previous_summary = str(manual.get("_previous_summary") or "") if isinstance(manual, dict) else ""
        legacy_summary = manual_text == extraction.summary or (
            bool(previous_summary) and manual_text == previous_summary
        ) or (
            "Produkte:" in manual_text and "Lieferanschrift:" in manual_text
        ) or (
            manual_text.startswith("Betreff:") and "Inhalt (Kurzfassung):" in manual_text
        )
        explicit_note = (
            isinstance(manual, dict) and manual.get("edits_only") and "manual_text" in manual
        )
        self._manual_text.setPlainText(
            manual_text if (manual_text or explicit_note) and not legacy_summary else extraction.short_note
        )
        self._set_pdf_attachments(extraction.pdf_attachments)
        notes = "\n".join(extraction.confidence_notes or [])
        self._detail_status.setText(notes)
        self._loaded_detail = (case_id, extraction)
        if isinstance(manual, dict) and manual.get("_wrong_delivery"):
            self._wrong_delivery_locked = True
            self._detail_status.setText("Zusatzrechnung vorhanden. Bitte aktualisieren.")
        self._set_actions_enabled(True)
        self._schedule_silent_refresh()

    def _set_case_metadata(
        self,
        case: SendungCase,
        extraction: SendungExtraction | None = None,
    ) -> None:
        metadata = [f"Von: {case.sender}", f"Empfangen: {case.received_at}"]
        if case.id.startswith("nachlieferung-"):
            metadata.insert(0, "Typ: NACHLIEFERUNG")
        if case.source_type != "xw_flow_share":
            order_number = extraction.order_number if extraction is not None else ""
            invoice_number = (
                extraction.invoice_number if extraction is not None else case.invoice_number
            )
            references = [
                label
                for label in (
                    f"Rechnung {invoice_number}" if invoice_number else "",
                    f"Wix {order_number}" if order_number else "",
                )
                if label
            ]
            if case.subject:
                metadata.append(case.subject)
            if references:
                metadata.append(" · ".join(references))
        if case.source_type == "xw_flow_share":
            self._meta.setText("\n".join(metadata))
        else:
            self._meta.setText(
                "  ·  ".join(metadata[:2])
                + ("\n" + "  ·  ".join(metadata[2:]) if len(metadata) > 2 else "")
            )

    def _on_detail_error(self, seq: int, exc: Exception) -> None:
        if self._closing or not isValid(self):
            return
        if seq != self._detail_seq:
            return
        self._detail_status.setText("Laden fehlgeschlagen")
        self._btn_extract.setEnabled(not self._wrong_delivery_locked)
        self._schedule_silent_refresh()
        QMessageBox.warning(self, "OFFENE SENDUNGEN", f"Details konnten nicht geladen werden:\n\n{exc}")

    def _set_detail_loading(self, message: str) -> None:
        self._set_pdf_attachments(())
        self._summary.setText("Laden...")
        self._detail_status.setText(message)
        self._address.setPlainText("")
        self._products_model.set_products([])
        self._manual_text.setPlainText("")
        self._set_actions_enabled(False)

    def _clear_detail(self, message: str) -> None:
        self._wrong_delivery_locked = False
        self._supplement_id = ""
        self._free_replacement.setChecked(False)
        self._set_pdf_attachments(())
        self._summary.setText(message)
        self._meta.setText("")
        self._thread.setPlainText("")
        self._detail_status.setText("")
        self._address.setPlainText("")
        self._products_model.set_products([])
        self._manual_text.setPlainText("")
        self._set_actions_enabled(False)

    def _set_pdf_attachments(self, attachments: tuple[SendungPdfAttachment, ...]) -> None:
        self._pdf_select.clear()
        for attachment in attachments:
            self._pdf_select.addItem(attachment.name, attachment)
            self._pdf_select.setItemData(self._pdf_select.count() - 1, attachment.name, Qt.ItemDataRole.ToolTipRole)
        for widget in (self._pdf_label, self._pdf_select, self._btn_pdf_preview, self._btn_pdf_open):
            widget.setVisible(bool(attachments))
            widget.setEnabled(bool(attachments))

    def _open_pdf_attachment(self, *, preview: bool) -> None:
        case = self._current_case()
        attachment = self._pdf_select.currentData()
        if case is None or not isinstance(attachment, SendungPdfAttachment):
            return
        seq = self._detail_seq

        def loaded(payload: object) -> None:
            if not isinstance(payload, Path):
                return
            if seq != self._detail_seq:
                payload.unlink(missing_ok=True)
                return
            if preview:
                self._show_pdf_preview(payload, attachment.name)
            elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(payload))):
                QMessageBox.warning(self, "PDF", "PDF konnte nicht im Standardprogramm geöffnet werden.")

        self._start_action(
            self._btn_pdf_preview if preview else self._btn_pdf_open,
            "Lade PDF…",
            lambda: self._require_service().download_pdf_attachment(case.id, attachment),
            loaded,
        )

    def _show_pdf_preview(self, path: Path, name: str) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(f"PDF-Vorschau – {name}")
        dialog.resize(850, 750)
        layout = QVBoxLayout(dialog)
        document = QPdfDocument(dialog)
        view = QPdfView(dialog)
        view.setDocument(document)
        view.setPageMode(QPdfView.PageMode.MultiPage)
        view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        error = document.load(str(path))
        if error == QPdfDocument.Error.None_ and document.pageCount():
            layout.addWidget(view, stretch=1)
        else:
            layout.addWidget(QLabel("Vorschau nicht verfügbar. PDF im Standardprogramm öffnen."))
        open_button = ActionButton("Im Standardprogramm öffnen", "file")
        opened = False

        def open_external() -> None:
            nonlocal opened
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))) or opened
            if not opened:
                QMessageBox.warning(dialog, "PDF", "PDF konnte nicht geöffnet werden.")

        open_button.clicked.connect(open_external)
        layout.addWidget(open_button)
        dialog.exec()
        document.close()
        if not opened:
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                # Qt/Windows can retain a file handle until the preview is
                # destroyed. The service-owned temporary directory is cleaned
                # up when the process exits.
                pass
        dialog.deleteLater()

    @staticmethod
    def _compact_thread_text(value: str) -> str:
        text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"[ \t]+\n", "\n", text)
        return re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", text).strip()

    def _set_actions_enabled(self, enabled: bool) -> None:
        case = self._current_case()
        wrong = self._tabs.currentIndex() == 1
        locked = self._wrong_delivery_locked
        editable = enabled and not locked
        manual = not wrong or self._free_replacement.isChecked()
        self._summary_heading.setText("FALLÜBERSICHT" if locked else "KI-ZUSAMMENFASSUNG")
        self._products_heading.setText("INS PAKET · KOSTENFREIER ERSATZ" if wrong else "PRODUKTE")
        self._set_invoice_actions(enabled, wrong and case is not None, manual)
        self._btn_extract.setEnabled(editable)
        self._btn_extract.setVisible(not locked)
        for button in (self._btn_add_product, self._btn_remove_product):
            button.setVisible(not locked)
            button.setEnabled(editable)
        self._set_shipping_actions(manual and not locked, editable)
        self._manual_text.setVisible(manual or locked)
        self._note_heading.setVisible(manual or locked)
        self._manual_text.setReadOnly(locked)
        self._address.setReadOnly(locked)
        self._products.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers if locked else QAbstractItemView.EditTrigger.DoubleClicked
        )
        self._products.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch if wrong else QHeaderView.ResizeMode.Interactive
        )
        for column in range(3, self._products_model.columnCount()):
            self._products.setColumnHidden(column, wrong and not manual)

    def _set_invoice_actions(self, enabled: bool, wrong: bool, manual: bool) -> None:
        locked = self._wrong_delivery_locked
        editable = enabled and not locked
        self._retained.setVisible(wrong and not manual)
        if not locked:
            self._retained.setText("BEHALTEN · Artikel und Preis in der Zusatzrechnung prüfen")
        can_choose = wrong and not locked
        self._free_replacement.setVisible(can_choose)
        self._free_replacement.setEnabled(editable)
        self._btn_wrong_delivery.setVisible(can_choose and not manual)
        self._btn_wrong_delivery.setEnabled(editable and not manual)
        self._btn_start.setVisible(locked)
        self._btn_start.setEnabled(bool(enabled and self._supplement_id))

    def _set_shipping_actions(self, visible: bool, editable: bool) -> None:
        for button in (self._btn_label, self._btn_delivery_show, self._btn_delivery_print, self._btn_done):
            button.setVisible(visible)
            button.setEnabled(editable and visible)
        self._delivery_heading.setVisible(visible)

    def _start_supplement(self) -> None:
        if self._supplement_id and self._btn_start.isEnabled():
            self.start_invoice_id = self._supplement_id
            self.accept()

    def _wrong_delivery(self) -> None:
        case = self._current_case()
        detail = self._current_detail()
        if case is None or detail is None or not self._btn_wrong_delivery.isEnabled():
            return
        if case.source_type != "graph_mail":
            return
        extraction = detail[1]
        address = tuple(self._address_lines())
        products = tuple(self._products_from_table())

        def job() -> tuple[WrongDeliveryService, object]:
            service = self._container.resolve(WrongDeliveryService)
            origin = service.prepare(
                case, extraction.invoice_number or case.invoice_number,
                extraction.order_number or case.order_number, products, address,
            )
            return service, origin

        def ready(payload: object) -> None:
            if self._current_case() != case or not isinstance(payload, tuple):
                return
            service, origin = payload
            dialog = WrongDeliveryDialog(service, origin, self)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            if accepted and dialog.result_invoice:
                self._wrong_delivery_locked = True
                self._supplement_id = dialog.result_invoice.invoice_id
                self._set_actions_enabled(True)
                self._container.resolve(InvoiceProcessingService).invalidate_invoice_batch_cache()
                self._retained.setText(f"BEHALTEN · ZUSATZRECHNUNG {dialog.result_invoice.invoice_number}\n"
                                       + dialog.price.text())
                self._manual_text.setPlainText(dialog.delivery_note.text())
                self._set_products([
                    SendungProductLine(name=item.name, sku=item.sku, quantity=str(item.quantity))
                    for item in origin.replacements
                ])
                self._detail_status.setText("START prüft und druckt Rechnung, Lieferschein und Label.")
                if dialog.print_requested:
                    self._allow_action_close = True
                    self._start_supplement()
            elif dialog.creation_attempted:
                self._load_cases(refresh=False)

        self._start_action(self._btn_wrong_delivery, "Prüfen …", job, ready)

    def _set_products(self, products: list[SendungProductLine]) -> None:
        self._products_model.set_products(list(products))
        if not products:
            self._add_product_row(SendungProductLine())

    def _add_product_row(self, product: SendungProductLine) -> None:
        self._products_model.add_product(product)

    def _remove_selected_product_row(self) -> None:
        row = self._products.currentIndex().row()
        self._products_model.remove_row(row)

    def _address_lines(self) -> list[str]:
        return [line.strip() for line in self._address.toPlainText().splitlines() if line.strip()]

    def _products_from_table(self) -> list[SendungProductLine]:
        return self._products_model.products()

    @staticmethod
    def _manual_bool(value: object, *, default: bool) -> bool:
        if isinstance(value, bool):
            return value
        if value is None:
            return default
        return str(value).strip().casefold() not in {"", "0", "false", "no", "nein", "off"}

    def _validated_products(self) -> list[SendungProductLine] | None:
        products = self._products_from_table()
        if not products:
            QMessageBox.information(self, "Produkt fehlt", "Bitte mindestens ein Produkt eintragen.")
            self._products.setCurrentIndex(self._products_model.index(0, 1))
            return None
        for row, product in enumerate(products, start=1):
            if product.free_delivery:
                continue
            raw = str(product.delivery_price or "").strip().replace("€", "").replace(" ", "")
            try:
                amount = float(raw.replace(".", "").replace(",", "."))
            except ValueError:
                amount = 0.0
            if amount <= 0:
                QMessageBox.information(
                    self,
                    "Lieferpreis fehlt",
                    f"Bitte in Produktzeile {row} einen Lieferpreis eingeben (Standard: € 5,90).",
                )
                self._products.setCurrentIndex(self._products_model.index(row - 1, 5))
                self._products.edit(self._products_model.index(row - 1, 5))
                return None
        return products

    def _cell_text(self, row: int, column: int) -> str:
        index = self._products_model.index(row, column)
        value = index.data(Qt.ItemDataRole.DisplayRole) if index.isValid() else ""
        return str(value or "").strip()

    def _current_detail(self) -> tuple[str, SendungExtraction] | None:
        if self._wrong_delivery_locked:
            return None
        case = self._current_case()
        detail = self._loaded_detail
        return detail if case is not None and detail is not None and detail[0] == case.id else None

    def _print_label(self) -> None:
        detail = self._current_detail()
        if detail is None:
            return
        lines = self._address_lines()
        if not lines:
            QMessageBox.information(self, "Label", "Keine Adresszeilen vorhanden.")
            return
        case_id, baseline = detail
        products = self._products_from_table()
        manual_text = self._manual_text.toPlainText()

        def job() -> int:
            self._require_service().save_manual_fields(
                case_id,
                address_lines=lines,
                products=products,
                manual_text=manual_text,
                baseline=baseline,
            )
            printer = LabelPrinter(
                self._container.config.printing,
                print_queue=self._container.resolve(PrintQueueService),
            )
            printer.print_address(lines, wait=True)
            return True

        self._start_action(
            self._btn_label,
            "Drucke...",
            job,
            self._on_label_printed,
        )

    def _on_label_printed(self, _payload: object) -> None:
        QMessageBox.information(self, "Label", "Label erfolgreich an Drucker gesendet.")

    def _show_delivery_note(self) -> None:
        request = self._delivery_note_request()
        if request is None:
            return
        case_id, address, products, short_note, baseline = request

        def job() -> Path:
            return self._require_service().generate_delivery_note_pdf(
                case_id,
                address_lines=address,
                products=products,
                short_note=short_note,
                baseline=baseline,
            )

        self._start_action(
            self._btn_delivery_show,
            "Erstelle...",
            job,
            self._on_delivery_note_ready,
        )

    @staticmethod
    def _on_delivery_note_ready(payload: object) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(payload)))

    def _print_delivery_note(self) -> None:
        request = self._delivery_note_request()
        if request is None:
            return
        case_id, address, products, short_note, baseline = request

        def job() -> Path:
            service = self._require_service()
            path = service.generate_delivery_note_pdf(
                case_id,
                address_lines=address,
                products=products,
                short_note=short_note,
                baseline=baseline,
            )
            service.print_delivery_note(
                path,
                printing=self._container.config.printing,
                print_queue=self._container.resolve(PrintQueueService),
            )
            return path

        self._start_action(
            self._btn_delivery_print,
            "Drucke...",
            job,
            self._on_delivery_note_printed,
        )

    def _on_delivery_note_printed(self, _payload: object) -> None:
        QMessageBox.information(
            self, "Lieferschein", "Lieferschein erfolgreich an Rechnungen gesendet."
        )

    def _delivery_note_request(
        self,
    ) -> tuple[str, list[str], list[SendungProductLine], str, SendungExtraction] | None:
        detail = self._current_detail()
        if detail is None:
            return None
        case_id, baseline = detail
        products = self._validated_products()
        if products is None:
            return None
        address = self._address_lines()
        if not address:
            QMessageBox.information(self, "Lieferanschrift fehlt", "Bitte Lieferanschrift eintragen.")
            self._address.setFocus()
            return None
        return (
            case_id,
            address,
            products,
            self._manual_text.toPlainText(),
            baseline,
        )

    def _mark_done(self) -> None:
        detail = self._current_detail()
        if detail is None:
            return
        case_id, baseline = detail
        address = self._address_lines()
        products = self._products_from_table()
        manual_text = self._manual_text.toPlainText()

        def job() -> int:
            self._require_service().save_manual_fields(
                case_id,
                address_lines=address,
                products=products,
                manual_text=manual_text,
                baseline=baseline,
            )
            service = self._require_service()
            service.mark_done(case_id, done=True)
            return service.open_count()

        self._start_action(
            self._btn_done,
            "Erledige...",
            job,
            self._on_mark_done_finished,
        )

    def _on_mark_done_finished(self, payload: object) -> None:
        if type(payload) is not int:
            self._status.setText("Erledigt-Status unklar – offene Sendungen werden neu geladen…")
            self._load_cases(refresh=False)
            return
        remaining = payload
        self._open_case_count = remaining
        if remaining <= 0:
            self._allow_action_close = True
            QTimer.singleShot(0, self.accept)
            return
        self._load_cases(refresh=False)

    def _start_action(
        self,
        button: QPushButton,
        busy_text: str,
        job: Callable[[], Any],
        on_result: Callable[[object], None],
    ) -> None:
        if self._action_worker is not None and self._action_worker.isRunning():
            return
        idle_text = button.text()
        button.setEnabled(False)
        button.setText(busy_text)
        self._detail_status.setText(busy_text)
        self._action_worker = BackgroundWorker(job)
        self._tabs.setEnabled(False)
        self._list.setEnabled(False)
        self._free_replacement.setEnabled(False)
        worker = self._action_worker
        worker.signals.result.connect(
            lambda payload: on_result(payload)
            if not self._closing and isValid(self)
            else None
        )
        worker.signals.error.connect(
            lambda exc: QMessageBox.warning(self, "Aktion fehlgeschlagen", str(exc))
            if not self._closing and isValid(self)
            else None
        )
        worker.signals.finished.connect(
            lambda current=worker, target=button, text=idle_text: self._finish_action(
                current, target, text
            )
        )
        worker.start()

    def _finish_action(
        self,
        worker: BackgroundWorker,
        button: QPushButton,
        idle_text: str,
    ) -> None:
        if self._action_worker is worker:
            self._action_worker = None
        if self._closing or not isValid(self) or not isValid(button):
            return
        self._tabs.setEnabled(True)
        self._list.setEnabled(True)
        self._set_actions_enabled(self._current_detail() is not None or bool(self._supplement_id))
        button.setText(idle_text)
        detail = self._current_detail()
        if detail is not None:
            self._detail_status.setText("\n".join(detail[1].confidence_notes or []))
