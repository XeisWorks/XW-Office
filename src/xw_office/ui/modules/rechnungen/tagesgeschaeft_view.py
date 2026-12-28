"""Tagesgeschäft — Rechnungen hub with start/reprint actions."""
from __future__ import annotations

import logging
from uuid import uuid4
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.invoice_inventory import InvoiceInventoryBookingService
from xw_office.services.product_hub.inventory_policy import START_LOCK
from xw_office.ui.modules.rechnungen.start_production import (
    Production, after_production, allocate_pack, approve, defer_unavailable, produce_shortages,
)
from concurrent.futures import ThreadPoolExecutor
from collections.abc import Callable
from dataclasses import dataclass, replace
import time
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QTimer, Qt, Signal, Slot, QUrl
from PySide6.QtGui import QCloseEvent, QHideEvent, QShowEvent, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QToolButton,
    QMenu,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QInputDialog,
    QVBoxLayout,
    QWidget,
)

from xw_office.core.signals import AppSignals
from xw_office.core.types import ModuleKey
from xw_office.core.worker import BackgroundWorker
from xw_office.services.background_jobs.service import BackgroundJobManager
from xw_office.services.daily_business.service import DailyBusinessService
from xw_office.services.draft_invoice.service import (
    DraftInvoiceService,
    ProductIssueDecision,
    ProductIssueTarget,
    ProductPreflightApplyResult,
    ProductPreflightPlan,
)
from xw_office.services.inventory.service import (
    InventoryService,
    ReprintExecutionReport,
    ReprintPreflight,
    StartExecutionReport,
    StartMode,
    StartPreflight,
)
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.printer_status.service import PrinterStatusService
from xw_office.services.invoice_processing.shipping_plan import ShippingCandidate, pending_abroad
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.services.invoice_processing.buyer_notes import BUYER_NOTE_SKIP, BuyerNoteCase, BuyerNoteReviewSelection
from xw_office.services.invoice_processing.order_mail import OrderMailService
from xw_office.services.b2b_credit import B2bCreditService
from xw_office.services.b2b_credit.prepayment import vienna_today
from xw_office.models.customer_aftercare import WRONG_ITEM_KEPT, CustomerAftercareCase, CustomerAftercareItem
from xw_office.services.customer_aftercare.service import CustomerAftercareService
from xw_office.services.customer_aftercare.wrong_delivery import is_retained_invoice
from xw_office.services.digital_licenses import DigitalLicenseCase, DigitalLicenseService
from xw_office.services.sendungen.service import OffeneSendungenService
from xw_office.services.drucke.service import OffeneDruckeService
from xw_office.ui.widgets.semantic_text import set_text_role
from xw_office.ui.modules.rechnungen.customer_aftercare_review_dialog import (
    CustomerAftercareReviewDialog,
    ReviewDialogOutcome,
)
from xw_office.services.transfers.service import OffeneUeberweisungenService
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.sevdesk.contact_client import ContactClient
from xw_office.services.sevdesk.urls import sevdesk_invoice_url
from xw_office.services.wix.client import WixOrdersClient
from xw_office.ui.modules.rechnungen.open_invoice_overview import (
    OpenInvoiceOverview,
    resolve_open_invoice_overview,
)
from xw_office.ui.modules.rechnungen.product_preflight_dialog import ProductPreflightDialog
from xw_office.ui.modules.rechnungen.reprint_dialog import ReprintPreviewDialog
from xw_office.ui.modules.rechnungen.buyer_note_review_dialog import BuyerNoteReviewDialog
from xw_office.ui.modules.rechnungen.shipping_date_dialog import ShippingDateDialog
from xw_office.ui.modules.rechnungen.start_printer_dialog import StartPrinterDialog
from xw_office.ui.modules.rechnungen.prepayment_action_dialog import PrepaymentActionDialog
from xw_office.ui.modules.rechnungen.view import RechnungenView
from xw_office.ui.modules.rechnungen.design import BORDER, SURFACE, action_icon, configure_button
from xw_office.ui.widgets.data_table import DataTable
from xw_office.ui.widgets.search_bar import SearchBar

if TYPE_CHECKING:
    from xw_office.core.container import Container

logger = logging.getLogger(__name__)

_QUEUE_COLUMNS = ["Ref", "Kunde", "Betrag", "Status", "Hinweis", "Mark."]
_BADGE_JOB_QUEUE = "badge-refresh"


def _count_or_zero(value: object) -> int:
    try:
        return max(0, int(str(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _string_items(value: object) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return [text for item in value if (text := str(item).strip())]


@dataclass(frozen=True)
class _PrepaymentReview:
    cases: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    error: str
    paid_ids: set[str]


class _QueueTabView(QWidget):
    """Generic queue tab for Mollie/Gutscheine/Downloads/Refunds."""

    def __init__(self, container: Container, queue_name: str, title: str) -> None:
        super().__init__()
        self._container = container
        self._queue_name = queue_name
        self._title = title
        self._worker: BackgroundWorker | None = None
        self._rows: list[dict[str, str]] = []
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._caption = QLabel(self._title)
        self._caption.setStyleSheet("font-size: 14px; font-weight: bold;")
        layout.addWidget(self._caption)

        row = QHBoxLayout()
        self._search = SearchBar("Suchen…")
        self._search.search_changed.connect(self._on_search)
        self._search.set_suggestion_provider(self._queue_search_suggestions)
        row.addWidget(self._search, stretch=1)
        self._count_lbl = QLabel("0 Eintraege")
        row.addWidget(self._count_lbl)
        self._btn_refresh = QPushButton("Aktualisieren")
        self._btn_refresh.clicked.connect(lambda: self.reload())
        row.addWidget(self._btn_refresh)
        layout.addLayout(row)

        self._table = DataTable(_QUEUE_COLUMNS)
        layout.addWidget(self._table, stretch=1)
        self._detail = QLabel("Zeile waehlen fuer Details …")
        self._detail.setWordWrap(True)
        self._detail.setStyleSheet("color: #9e9e9e; padding: 6px 2px;")
        layout.addWidget(self._detail)

        sel = self._table.selectionModel()
        if sel is not None:
            sel.selectionChanged.connect(self._on_selection_changed)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)

    def reload(self, fallback_count: int = 0) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._btn_refresh.setEnabled(False)

        def job() -> list[dict[str, str]]:
            service: DailyBusinessService = self._container.resolve(DailyBusinessService)
            return service.load_queue_rows(self._queue_name, fallback_count=fallback_count)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_load_result)
        self._worker.signals.error.connect(self._on_load_error)
        self._worker.signals.finished.connect(lambda: self._btn_refresh.setEnabled(True))
        self._worker.start()

    def _on_load_result(self, result: object) -> None:
        rows = result if isinstance(result, list) else []
        norm_rows = [r for r in rows if isinstance(r, dict)]
        self._rows = norm_rows
        self._table.set_data(norm_rows)
        self._search.refresh_suggestions()
        self._count_lbl.setText(f"{len(norm_rows)} Eintraege")
        self._detail.setText("Zeile waehlen fuer Details …")

    def _on_load_error(self, exc: Exception) -> None:
        logger.warning("Queue '%s' load failed: %s", self._queue_name, exc)
        self._count_lbl.setText("Fehler")

    def _on_search(self, text: str) -> None:
        self._table.set_filter(text, column=0)

    def _queue_search_suggestions(self, query: str) -> list[str]:
        q = query.lower().strip()
        if len(q) < 3:
            return []
        items: list[str] = []
        for row in self._rows:
            hay = f"{row.get('Ref', '')} {row.get('Kunde', '')} {row.get('Status', '')} {row.get('Hinweis', '')}".lower()
            if q in hay:
                items.append(f"{row.get('Ref', '—')} - {row.get('Kunde', '—')}")
        return items

    def _on_selection_changed(self, _selected: object, _deselected: object) -> None:
        row = self._table.selected_row_data() or {}
        if not row:
            self._detail.setText("Zeile waehlen fuer Details …")
            return
        self._detail.setText(
            f"Ref: {row.get('Ref', '—')}\n"
            f"Kunde: {row.get('Kunde', '—')}\n"
            f"Betrag: {row.get('Betrag', '—')}\n"
            f"Status: {row.get('Status', '—')}\n"
            f"Hinweis: {row.get('Hinweis', '—')}"
        )


class QueuePopupDialog(QDialog):
    """Popup wrapper for the Daily-Business queue views."""

    def __init__(
        self,
        container: Container,
        *,
        queue_name: str,
        title: str,
        fallback_count: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(940, 560)
        layout = QVBoxLayout(self)
        self._view = _QueueTabView(container, queue_name, title)
        layout.addWidget(self._view, stretch=1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self._view.reload(fallback_count=fallback_count)


class _StartDialog(QDialog):
    """Pre-flight dialog for the ▶ START workflow."""

    def __init__(
        self,
        preflight: StartPreflight,
        initial_mode: StartMode = StartMode.INVOICES_AND_PRINT,
        *,
        allow_mode_selection: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._preflight = preflight
        self.setWindowTitle("Tagesgeschäft starten")
        self.setMinimumWidth(640)
        self.setMinimumHeight(520)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        intro = QLabel(
            "Wähle den gewünschten Modus für den Tagesstart.\n"
            "Die Rückmeldungen aus dem Lager und aus Mollie werden danach automatisch geladen."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        gb = QGroupBox("Modus")
        gb_lay = QVBoxLayout(gb)
        self._mode_invoices = QPushButton("📄  Nur Rechnungen")
        self._mode_invoices.setCheckable(True)
        self._mode_invoices.setMinimumHeight(40)
        self._mode_full = QPushButton("📄 + 🖨  Rechnungen + Druck (Noten & Labels vorbereiten)")
        self._mode_full.setCheckable(True)
        self._mode_full.setMinimumHeight(40)
        # Full mode (invoice + label printing) remains available even when
        # inventory preflight data is missing; only stock updates are skipped.
        self._mode_full.setEnabled(True)
        self._mode_invoices.setChecked(initial_mode != StartMode.INVOICES_AND_PRINT)
        self._mode_full.setChecked(initial_mode == StartMode.INVOICES_AND_PRINT)
        if not allow_mode_selection:
            self._mode_invoices.setEnabled(False)
            self._mode_full.setEnabled(False)
        gb_lay.addWidget(self._mode_invoices)
        gb_lay.addWidget(self._mode_full)
        layout.addWidget(gb)

        gb_preview = QGroupBox("Pre-Flight (Bestand vs. Bedarf)")
        preview_layout = QVBoxLayout(gb_preview)
        self._preview_text = QPlainTextEdit()
        self._preview_text.setReadOnly(True)
        self._preview_text.setMinimumHeight(260)
        self._preview_text.setPlainText(self._format_preflight())
        preview_layout.addWidget(self._preview_text)
        layout.addWidget(gb_preview)

        # Mutual exclusion
        self._mode_invoices.toggled.connect(lambda c: self._mode_full.setChecked(not c) if c else None)
        self._mode_full.toggled.connect(lambda c: self._mode_invoices.setChecked(not c) if c else None)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def full_mode(self) -> bool:
        return bool(self._mode_full.isChecked())

    @property
    def selected_mode(self) -> StartMode:
        return StartMode.INVOICES_AND_PRINT if self.full_mode else StartMode.INVOICES_ONLY

    def _format_preflight(self) -> str:
        lines: list[str] = [
            f"Entwürfe zur Abarbeitung: {self._preflight.open_invoice_count}",
            "",
        ]
        if self._preflight.missing_position_data:
            lines.extend(
                [
                    "Noch keine Artikel-Positionsdaten für den Druckplan vorhanden.",
                    "Lege für die nächste Ausbaustufe die Queue als JSON in der DB an:",
                    "Key: daily_business.pending_requirements",
                    "Beispiel: {\"XW-4-001\": 7, \"XW-6-003\": 2}",
                ]
            )
            return "\n".join(lines)

        if not self._preflight.decisions:
            lines.append("Keine Druckjobs für den aktuellen Queue-Stand.")
            return "\n".join(lines)

        lines.append("SKU | Bedarf | Lager | Fehlmenge | Druck inkl. Puffer | Aktion")
        lines.append("-" * 72)
        for decision in self._preflight.decisions:
            action = "DRUCK" if decision.will_print else "OK"
            lines.append(
                f"{decision.sku} | {decision.required_qty} | {decision.on_hand_qty} | "
                f"{decision.missing_qty} | {decision.final_print_qty} | {action}"
            )
        return "\n".join(lines)


class TagesgeschaeftView(QWidget):
    """Daily-Business hub for Rechnungen with top action bar."""

    _start_shipments_ready = Signal(object, object, object)

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._background_jobs = container.resolve(BackgroundJobManager)
        self._rechnungen_view: RechnungenView | None = None
        self._badge_worker: BackgroundWorker | None = None
        self._start_worker: BackgroundWorker | None = None
        self._start_printer_worker: BackgroundWorker | None = None
        self._start_printer_dialog: StartPrinterDialog | None = None
        self._start_unavailable_print_roles: frozenset[str] = frozenset()
        self._start_product_worker: BackgroundWorker | None = None
        self._start_exec_worker: BackgroundWorker | None = None
        self._digital_license_offer_worker: BackgroundWorker | None = None
        self._reprint_worker: BackgroundWorker | None = None
        self._reprint_exec_worker: BackgroundWorker | None = None
        self._b2b_credit_check_worker: BackgroundWorker | None = None
        self._b2b_credit_action_worker: BackgroundWorker | None = None
        self._shutdown_requested = False
        self._start_requested_mode: StartMode = StartMode.INVOICES_AND_PRINT
        self._start_selected_mode: StartMode = StartMode.INVOICES_AND_PRINT
        self._start_include_product_print = False
        self._start_selected_invoice_ids: list[str] = []
        self._start_selected_summaries: list[InvoiceSummary] = []
        self._start_selected_only = False
        self._supplement_id = ""
        self._start_buyer_note_actions: dict[str, tuple[BuyerNoteCase, BuyerNoteReviewSelection]] = {}
        self._sendungen_count = 0
        self._drucke_count = 0
        self._digital_licenses_count = 0
        self._transfer_count = 0
        self._mollie_count = 0
        self._b2b_credit_count = 0
        self._lieferkorrektur_review_count = 0
        self._lieferkorrektur_due_count = 0
        self._lieferkorrektur_due_check_ts = 0.0
        self._lieferkorrektur_wix_check_ts = 0.0
        self._lieferkorrektur_inbox_poll_ts = 0.0
        self._lieferkorrektur_review_popup_open = False
        self._lieferkorrektur_deferred_case_ids: set[object] = set()
        self._lieferkorrektur_popup_fetch_worker: BackgroundWorker | None = None
        self._lieferkorrektur_popup_apply_worker: BackgroundWorker | None = None
        self._sendungen_live_refresh_ts = 0.0
        self._drucke_live_refresh_ts = 0.0
        self._pending_start_preflight: StartPreflight | None = None
        self._start_shipping_dialog: ShippingDateDialog | None = None
        self._start_shipping_candidates: list[ShippingCandidate] = []
        self._start_shipping_pending: list[dict[str, str]] = []
        self._start_shipping_dates: tuple[str, str] | None = None
        self._start_shipments_ready.connect(
            self._on_start_shipments_ready, Qt.ConnectionType.QueuedConnection,
        )
        self._shipping_save_worker: BackgroundWorker | None = None
        self._start_product_preflight_started_at = 0.0
        self._start_abort_requested = False
        self._close_ready = False
        self._badge_timer = QTimer(self)
        self._badge_timer.setInterval(60000)
        self._badge_timer.timeout.connect(self._refresh_badges)
        self._close_timer = QTimer(self)
        self._close_timer.setInterval(50)
        self._close_timer.timeout.connect(self._finish_pending_close)
        self._build_ui()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._refresh_badges()
        self._badge_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._badge_timer.stop()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._close_ready:
            self._close_timer.stop()
            super().closeEvent(event)
            return
        self._badge_timer.stop()
        self.request_shutdown()
        if not self.shutdown_complete():
            logger.info("Tagesgeschaeft close deferred until background jobs finish")
            event.ignore()
            self._close_timer.start()
            return
        self._close_ready = True
        super().closeEvent(event)

    def has_active_flow(self) -> bool:
        return self._start_printer_dialog is not None or any(
            worker is not None and worker.isRunning()
            for worker in (
                self._start_worker,
                self._start_printer_worker,
                self._start_product_worker,
                self._start_exec_worker,
                self._shipping_save_worker,
                self._digital_license_offer_worker,
                self._reprint_worker,
                self._reprint_exec_worker,
            )
        )

    def prepare_shutdown(self) -> bool:
        self.request_shutdown()
        return self.shutdown_complete()

    def request_shutdown(self) -> None:
        """Ask all page workers to stop without blocking the GUI thread."""
        self._badge_timer.stop()
        self._shutdown_requested = True
        self._start_abort_requested = True
        if self._start_printer_dialog is not None:
            self._start_printer_dialog.reject()
        self._close_start_shipping_dialog()
        if self._rechnungen_view is not None:
            request_shutdown = getattr(self._rechnungen_view, "request_shutdown", None)
            if callable(request_shutdown):
                request_shutdown()
        for worker in self._shutdown_workers():
            if worker.isRunning():
                worker.cancel()

    def shutdown_complete(self) -> bool:
        if self._rechnungen_view is not None:
            shutdown_complete = getattr(self._rechnungen_view, "shutdown_complete", None)
            if callable(shutdown_complete) and not shutdown_complete():
                return False
        return not any(worker.isRunning() for worker in self._shutdown_workers())

    def _shutdown_workers(self) -> tuple[BackgroundWorker, ...]:
        return tuple(
            worker
            for worker in (
                self._badge_worker,
                self._start_worker,
                self._start_printer_worker,
                self._start_product_worker,
                self._start_exec_worker,
                self._shipping_save_worker,
                self._digital_license_offer_worker,
                self._reprint_worker,
                self._reprint_exec_worker,
                self._b2b_credit_check_worker,
                self._b2b_credit_action_worker,
                self._lieferkorrektur_popup_fetch_worker,
                self._lieferkorrektur_popup_apply_worker,
            )
            if worker is not None
        )

    def _finish_pending_close(self) -> None:
        if not self.shutdown_complete():
            return
        self._close_timer.stop()
        self._close_ready = True
        self.close()

    def _build_ui(self) -> None:
        self._main_layout = QVBoxLayout(self)
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(0)

        action_bar = QWidget()
        bar_lay = QHBoxLayout(action_bar)
        bar_lay.setContentsMargins(8, 5, 8, 5)
        bar_lay.setSpacing(5)
        action_bar.setObjectName("invoiceActionBar")
        action_bar.setStyleSheet(f"#invoiceActionBar {{ background: {SURFACE}; border-bottom: 1px solid {BORDER}; }}")

        self._btn_refresh = QToolButton()
        self._btn_refresh.setText("Aktualisieren")
        self._btn_refresh.setToolTip("Rechnungen aktualisieren")
        self._btn_refresh.setAccessibleName("Rechnungen aktualisieren")
        configure_button(self._btn_refresh, "refresh")
        self._btn_refresh.clicked.connect(self._reload_invoice_view)
        bar_lay.addWidget(self._btn_refresh)

        self._btn_draft = QPushButton("Entwurf")
        self._btn_draft.setToolTip("Neuen sevDesk-Rechnungsentwurf aus Wix-Order-Nr erstellen")
        configure_button(self._btn_draft, "draft")
        self._btn_draft.clicked.connect(self._create_invoice_draft)
        bar_lay.addWidget(self._btn_draft)

        self._btn_label_menu = QToolButton()
        self._btn_label_menu.setText("Labels")
        self._btn_label_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._btn_label_menu.setToolTip("Label drucken: Custom-Label oder PLC-Label")
        self._btn_label_menu.setAccessibleName("Label drucken")
        configure_button(self._btn_label_menu, "label")
        label_menu = QMenu(self._btn_label_menu)
        label_menu.setStyleSheet(
            "QMenu { background: #272b32; color: #eef0f3; border: 1px solid #363c45; padding: 4px; }"
            "QMenu::item { padding: 5px 20px 5px 8px; }"
            "QMenu::item:selected { background: #3e3d3a; }"
        )
        label_menu.addAction(action_icon("label"), "Custom-Label …").triggered.connect(self._open_custom_label)
        label_menu.addAction(action_icon("ship"), "PLC-Label …").triggered.connect(self._open_manual_plc_label)
        self._btn_label_menu.setMenu(label_menu)
        bar_lay.addWidget(self._btn_label_menu)

        self._btn_statistics = QToolButton()
        self._btn_statistics.setText("Statistik")
        self._btn_statistics.setToolTip("Statistik-Zentrale öffnen")
        self._btn_statistics.setAccessibleName("Statistik-Zentrale öffnen")
        configure_button(self._btn_statistics, "chart")
        self._btn_statistics.clicked.connect(self._open_statistics)
        bar_lay.addWidget(self._btn_statistics)

        self._btn_special_order = QPushButton("Sonderauftrag")
        self._btn_special_order.setToolTip("Wix Payment Link fuer Sonderauftrag erstellen")
        configure_button(self._btn_special_order, "order")
        self._btn_special_order.clicked.connect(self._open_special_order)
        bar_lay.addWidget(self._btn_special_order)

        self._btn_start = QToolButton()
        self._btn_start.setText("START")
        self._btn_start.setToolTip("START: Rechnungen + Labels + Fulfillment + Mail")
        configure_button(self._btn_start, "play", role="primary")
        self._btn_start.setMinimumWidth(100)
        self._btn_start.clicked.connect(
            lambda: self._on_start_clicked(StartMode.INVOICES_AND_PRINT, include_product_print=False)
        )
        self._start_button_idle_text = self._btn_start.text()

        self._btn_stop = QPushButton("STOP")
        self._btn_stop.setToolTip("Laufenden START nach der aktuellen Rechnung anhalten")
        configure_button(self._btn_stop, "stop", role="danger")
        self._btn_stop.setEnabled(False)
        self._btn_stop.clicked.connect(self._on_start_stop_clicked)

        alerts_bar = QWidget()
        alerts_bar.setObjectName("invoiceAlertsBar")
        alerts_bar.setStyleSheet(f"#invoiceAlertsBar {{ background: {SURFACE}; }}")
        alerts_lay = QHBoxLayout(alerts_bar)
        alerts_lay.setContentsMargins(8, 0, 8, 5)
        alerts_lay.setSpacing(5)

        self._btn_sendungen_alert = self._build_alert_button("Lieferung")
        self._btn_sendungen_alert.clicked.connect(self._on_sendungen_alert_clicked)
        self._btn_sendungen_alert.hide()
        alerts_lay.addWidget(self._btn_sendungen_alert)
        self._btn_wrong_alert = self._build_alert_button("Falschlieferung")
        self._btn_wrong_alert.clicked.connect(lambda: self._open_shipment("wrong_delivery"))
        self._btn_wrong_alert.hide()
        alerts_lay.addWidget(self._btn_wrong_alert)

        self._btn_drucke_alert = self._build_alert_button("Drucke")
        self._btn_drucke_alert.clicked.connect(self._on_drucke_alert_clicked)
        self._btn_drucke_alert.hide()
        alerts_lay.addWidget(self._btn_drucke_alert)

        self._btn_digital_licenses_alert = self._build_alert_button("Digital")
        self._btn_digital_licenses_alert.clicked.connect(self._on_digital_licenses_alert_clicked)
        self._btn_digital_licenses_alert.hide()
        alerts_lay.addWidget(self._btn_digital_licenses_alert)

        self._btn_transfer_alert = self._build_alert_button("Überweisungen")
        self._btn_transfer_alert.clicked.connect(self._on_transfer_alert_clicked)
        self._btn_transfer_alert.hide()
        alerts_lay.addWidget(self._btn_transfer_alert)

        self._btn_mollie_alert = self._build_alert_button("Mollie")
        self._btn_mollie_alert.clicked.connect(self._on_mollie_alert_clicked)
        self._btn_mollie_alert.hide()
        alerts_lay.addWidget(self._btn_mollie_alert)

        self._btn_lieferkorrektur_review_alert = self._build_alert_button("Korrekturen")
        self._btn_lieferkorrektur_review_alert.clicked.connect(
            self._on_lieferkorrektur_review_alert_clicked
        )
        self._btn_lieferkorrektur_review_alert.hide()
        alerts_lay.addWidget(self._btn_lieferkorrektur_review_alert)

        self._btn_lieferkorrektur_due_alert = self._build_alert_button("Nachlieferung")
        self._btn_lieferkorrektur_due_alert.clicked.connect(self._on_lieferkorrektur_due_alert_clicked)
        self._btn_lieferkorrektur_due_alert.hide()
        alerts_lay.addWidget(self._btn_lieferkorrektur_due_alert)

        self._btn_b2b_credit_alert = self._build_alert_button("B2B")
        self._btn_b2b_credit_alert.clicked.connect(self._on_b2b_credit_alert_clicked)
        self._btn_b2b_credit_alert.hide()
        alerts_lay.addWidget(self._btn_b2b_credit_alert)

        self._btn_prepayment = self._build_alert_button("Vorkasse")
        self._btn_prepayment.clicked.connect(self._open_prepayment_rules)
        alerts_lay.addWidget(self._btn_prepayment)

        bar_lay.addStretch()
        bar_lay.addWidget(self._btn_start)
        bar_lay.addWidget(self._btn_stop)

        alerts_lay.addStretch()
        self._main_layout.addWidget(action_bar)
        self._main_layout.addWidget(alerts_bar)

        self._invoice_loading = QLabel("Rechnungen-Oberflaeche wird vorbereitet...")
        self._invoice_loading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._invoice_loading.setStyleSheet("font-size: 16px;")
        set_text_role(self._invoice_loading, "muted")
        self._main_layout.addWidget(self._invoice_loading, stretch=1)
        self._set_invoice_ui_ready(False)
        QTimer.singleShot(0, self._materialize_rechnungen_view)

    def _materialize_rechnungen_view(self) -> None:
        if self._shutdown_requested or self._rechnungen_view is not None:
            return
        view = RechnungenView(self._container)
        view.supplement_start_requested.connect(self._start_supplement)
        view.set_badge_refresh_managed_externally(True)
        view.set_top_actions_managed_externally(True)
        self._rechnungen_view = view
        self._main_layout.replaceWidget(self._invoice_loading, view)
        self._invoice_loading.deleteLater()
        self._set_invoice_ui_ready(True)

    def _set_invoice_ui_ready(self, ready: bool) -> None:
        for button in (
            self._btn_refresh,
            self._btn_draft,
            self._btn_label_menu,
            self._btn_statistics,
            self._btn_special_order,
            self._btn_start,
            self._btn_b2b_credit_alert,
            self._btn_prepayment,
        ):
            button.setEnabled(ready)

    def _reload_invoice_view(self) -> None:
        if self._rechnungen_view is not None:
            self._rechnungen_view.reload_first_page()

    def _create_invoice_draft(self) -> None:
        if self._rechnungen_view is not None:
            self._rechnungen_view.create_draft_from_wix_order()

    def _open_custom_label(self) -> None:
        if self._rechnungen_view is not None:
            self._rechnungen_view.open_custom_label_dialog()

    def _open_manual_plc_label(self) -> None:
        if self._rechnungen_view is not None:
            self._rechnungen_view.open_manual_plc_label_dialog()

    def _open_plc_statistics(self) -> None:
        if self._rechnungen_view is not None:
            self._rechnungen_view.open_plc_statistics_dialog()

    def _open_statistics(self) -> None:
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.navigate_to_module.emit(ModuleKey.STATISTICS.value)

    def _open_special_order(self) -> None:
        if self._rechnungen_view is not None:
            self._rechnungen_view.open_special_order_dialog()

    def _build_alert_button(self, label: str) -> QPushButton:
        button = QPushButton(label)
        icon = {
            "Lieferung": "ship", "Falschlieferung": "exchange", "Nachlieferung": "redelivery", "Drucke": "print",
            "Digital": "file", "Überweisungen": "wallet",
            "Mollie": "wallet", "B2B": "wallet", "Vorkasse": "wallet",
        }.get(label, "alert")
        configure_button(button, icon, role="secondary" if label == "Vorkasse" else "warning")
        button.setToolTip({
            "Lieferung": "Offene Versandaufträge",
            "Falschlieferung": "Ersatz und eventuell Zusatzrechnung prüfen",
            "Drucke": "Offene Druckaufträge",
            "Digital": "Offene digitale Lieferungen",
            "Überweisungen": "Offene Überweisungen / Bank-Verbindung",
            "Mollie": "Offene Mollie-Autorisierungen",
            "Korrekturen": "Zu prüfende Lieferkorrekturen",
            "Nachlieferung": "Fällige Lieferkorrekturen / Nachlieferungen",
            "B2B": "B2B-Zahlungen prüfen",
            "Vorkasse": "Vorkasse-Regeln und Freigaben",
        }.get(label, label))
        return button

    def _refresh_badges(self) -> None:
        if self._shutdown_requested:
            return
        self._background_jobs.submit(
            queue=_BADGE_JOB_QUEUE,
            priority=10,
            coalesce_key="tagesgeschaeft-badges",
            start_fn=self._create_badge_refresh_worker,
            can_start=lambda: self._badge_worker is None or not self._badge_worker.isRunning(),
        )

    def _create_badge_refresh_worker(self) -> BackgroundWorker | None:
        if self._badge_worker is not None and self._badge_worker.isRunning():
            return None

        def job() -> dict[str, int]:
            worker.raise_if_cancelled()
            invoice_service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            open_count = invoice_service.count_invoices(status=100)
            worker.raise_if_cancelled()
            service: DailyBusinessService = self._container.resolve(DailyBusinessService)
            counts = service.load_counts(open_invoice_count=open_count)
            worker.raise_if_cancelled()
            sendungen_service: OffeneSendungenService = self._container.resolve(OffeneSendungenService)
            drucke_service: OffeneDruckeService = self._container.resolve(OffeneDruckeService)
            now = time.monotonic()
            if now - self._sendungen_live_refresh_ts >= 300.0:
                counts["sendungen"] = max(
                    0,
                    int(sendungen_service.refresh_count_from_graph_silent(lookback_days=20, max_items=150)),
                )
                self._sendungen_live_refresh_ts = now
            else:
                counts["sendungen"] = max(0, int(sendungen_service.open_count()))
            worker.raise_if_cancelled()
            if now - self._drucke_live_refresh_ts >= 300.0:
                counts["drucke"] = max(0, int(drucke_service.refresh_count_from_graph_silent()))
                self._drucke_live_refresh_ts = now
            else:
                counts["drucke"] = max(0, int(drucke_service.open_count()))
            worker.raise_if_cancelled()
            digital_licenses: DigitalLicenseService = self._container.resolve(DigitalLicenseService)
            counts["digital_licenses"] = max(0, int(digital_licenses.open_count(limit=30, use_cache=True)))
            worker.raise_if_cancelled()
            if not self._container.config.transfers.alarm_enabled:
                # Deactivated in favor of XW-Flow's "ÜBERWEISUNG:"-Task
                # (config/default.yaml: transfers.alarm_enabled) — no Graph
                # call, no badge, no ALARM button. Service/dialog code is
                # untouched, so flipping the flag brings it back instantly.
                counts["transfer"] = 0
                counts["transfer_login_required"] = 0
            else:
                transfer_service: OffeneUeberweisungenService = self._container.resolve(OffeneUeberweisungenService)
                try:
                    counts["transfer"] = max(
                        0,
                        int(transfer_service.refresh_count_from_graph_silent(lookback_days=60, max_items=150)),
                    )
                    counts["transfer_login_required"] = (
                        1
                        if counts["transfer"] == 0 and transfer_service.needs_interactive_graph_login()
                        else 0
                    )
                except Exception:  # noqa: BLE001
                    counts["transfer"] = max(0, int(counts.get("transfers", 0)))
                    counts["transfer_login_required"] = 0
            worker.raise_if_cancelled()
            aftercare_service: CustomerAftercareService = self._container.resolve(CustomerAftercareService)
            aftercare_config = self._container.config.customer_aftercare.polling
            aftercare_now = time.monotonic()
            if aftercare_now - self._lieferkorrektur_due_check_ts >= aftercare_config.due_check_seconds:
                aftercare_service.check_due_cases()
                self._lieferkorrektur_due_check_ts = aftercare_now
            worker.raise_if_cancelled()
            if aftercare_now - self._lieferkorrektur_wix_check_ts >= aftercare_config.wix_order_check_seconds:
                aftercare_service.check_new_orders_for_waiting_cases()
                self._lieferkorrektur_wix_check_ts = aftercare_now
            worker.raise_if_cancelled()
            new_review_cases = 0
            if aftercare_now - self._lieferkorrektur_inbox_poll_ts >= aftercare_config.inbox_seconds:
                poll_result = aftercare_service.poll_inbox(allow_interactive_auth=False)
                new_review_cases = poll_result.new_cases
                self._lieferkorrektur_inbox_poll_ts = aftercare_now
            worker.raise_if_cancelled()
            counts["lieferkorrektur_review"] = max(0, int(aftercare_service.count_pending_review()))
            counts.update(sendungen_service.shipment_alert_counts())
            counts["lieferkorrektur_new_review_cases"] = new_review_cases
            worker.raise_if_cancelled()
            try:
                b2b_service: B2bCreditService = self._container.resolve(B2bCreditService)
                b2b_summaries = invoice_service.load_invoice_summaries(status=100, limit=1000, offset=0)
                counts["b2b_credit"] = (
                    len(b2b_service.evaluate(b2b_summaries)) + b2b_service.count_due_plans()
                )
                if invoice_service.prepayment:
                    counts["prepayment"] = sum(c["state"] not in {"COMPLETED", "CANCELLED"} for c in invoice_service.prepayment.store.snapshot()["cases"].values())
            except Exception as exc:  # noqa: BLE001
                logger.warning("B2B credit badge refresh failed: %s", exc)
                counts["b2b_credit"] = 0
            return counts

        worker = BackgroundWorker(job)
        self._badge_worker = worker
        self._badge_worker.signals.result.connect(self._on_badges_result)
        self._badge_worker.signals.error.connect(self._on_badges_error)
        self._badge_worker.signals.finished.connect(lambda: setattr(self, "_badge_worker", None))
        return self._badge_worker

    def _on_badges_result(self, result: object) -> None:
        if self._shutdown_requested:
            return
        counts = result if isinstance(result, dict) else {}
        open_count = _count_or_zero(counts.get("rechnungen", 0))
        mollie_count = _count_or_zero(counts.get("mollie", 0))
        gutscheine_count = _count_or_zero(counts.get("gutscheine", 0))
        sendungen_count = _count_or_zero(counts.get("sendungen", 0))
        self._update_alert_button(
            self._btn_wrong_alert, "Falschlieferung", _count_or_zero(counts.get("wrong_delivery", 0))
        )
        drucke_count = _count_or_zero(counts.get("drucke", 0))
        digital_licenses_count = _count_or_zero(counts.get("digital_licenses", 0))
        transfer_count = _count_or_zero(counts.get("transfer", counts.get("refunds", 0)))
        transfer_login_required = bool(counts.get("transfer_login_required"))
        self._b2b_credit_count = _count_or_zero(counts.get("b2b_credit", 0))
        pending_prepayment = _count_or_zero(counts.get("prepayment", 0))
        self._btn_prepayment.setText(f"Vorkasse ({pending_prepayment})" if pending_prepayment else "Vorkasse")
        prepayment_role = "warning" if pending_prepayment else "secondary"
        if self._btn_prepayment.property("invoiceRole") != prepayment_role:
            configure_button(self._btn_prepayment, "wallet", role=prepayment_role)

        self._sendungen_count = sendungen_count
        self._drucke_count = drucke_count
        self._digital_licenses_count = digital_licenses_count
        self._transfer_count = transfer_count
        self._mollie_count = mollie_count
        self._update_alert_button(self._btn_sendungen_alert, "Lieferung", sendungen_count)
        self._update_alert_button(self._btn_drucke_alert, "Drucke", drucke_count)
        self._update_alert_button(
            self._btn_digital_licenses_alert,
            "Digital",
            digital_licenses_count,
        )
        if transfer_count > 0:
            self._update_alert_button(self._btn_transfer_alert, "Überweisungen", transfer_count)
        elif transfer_login_required:
            self._btn_transfer_alert.setText("Bank-Login")
            self._btn_transfer_alert.show()
        else:
            self._update_alert_button(self._btn_transfer_alert, "Überweisungen", 0)
        self._update_alert_button(self._btn_mollie_alert, "Mollie", mollie_count)

        lieferkorrektur_review_count = max(0, int(counts.get("lieferkorrektur_review", 0)))
        lieferkorrektur_due_count = max(0, int(counts.get("lieferkorrektur_due", 0)))
        self._lieferkorrektur_review_count = lieferkorrektur_review_count
        self._lieferkorrektur_due_count = lieferkorrektur_due_count
        self._update_alert_button(
            self._btn_lieferkorrektur_review_alert, "Korrekturen", lieferkorrektur_review_count
        )
        self._update_alert_button(
            self._btn_lieferkorrektur_due_alert, "Nachlieferung", lieferkorrektur_due_count
        )
        self._update_alert_button(
            self._btn_b2b_credit_alert, "B2B", self._b2b_credit_count
        )
        if int(counts.get("lieferkorrektur_new_review_cases", 0)) > 0:
            self._lieferkorrektur_deferred_case_ids.clear()
            self._maybe_show_next_lieferkorrektur_review_popup()

        signals: AppSignals = self._container.resolve(AppSignals)
        signals.badge_updated.emit(ModuleKey.RECHNUNGEN.value, open_count)
        signals.badge_updated.emit(ModuleKey.GUTSCHEINE.value, gutscheine_count)
        signals.badge_updated.emit(ModuleKey.MOLLIE.value, mollie_count)

    def _on_badges_error(self, exc: Exception) -> None:
        logger.warning("Badge refresh failed: %s", exc)

    @staticmethod
    def _update_alert_button(button: QPushButton, label: str, count: int) -> None:
        if count > 0:
            button.setText(f"{label} ({count})")
            button.show()
            return
        button.hide()

    def _on_sendungen_alert_clicked(self) -> None:
        if self._rechnungen_view is None:
            return
        self._open_shipment("delivery")

    def _open_shipment(self, kind: str, case_id: str = "") -> None:
        if self._rechnungen_view is not None:
            self._rechnungen_view.open_sendungen_dialog(kind=kind, case_id=case_id)
            self._refresh_badges()

    def _on_drucke_alert_clicked(self) -> None:
        if self._rechnungen_view is None:
            return
        count = self._rechnungen_view.open_drucke_dialog()
        self._drucke_count = max(0, int(count))
        self._update_alert_button(self._btn_drucke_alert, "Drucke", self._drucke_count)

    def _on_digital_licenses_alert_clicked(self) -> None:
        if self._rechnungen_view is None:
            return
        count = self._rechnungen_view.open_digital_licenses_dialog()
        self._digital_licenses_count = max(0, int(count))
        self._update_alert_button(
            self._btn_digital_licenses_alert,
            "Digital",
            self._digital_licenses_count,
        )

    def _on_transfer_alert_clicked(self) -> None:
        if self._rechnungen_view is None:
            return
        count = self._rechnungen_view.open_ueberweisungen_dialog()
        self._transfer_count = max(0, int(count))
        self._update_alert_button(self._btn_transfer_alert, "Überweisungen", self._transfer_count)

    def _on_mollie_alert_clicked(self) -> None:
        if self._rechnungen_view is None:
            return
        self._rechnungen_view.open_queue_dialog(
            "mollie",
            "MOLLIE AUTHORIZATION",
            fallback_count=self._mollie_count,
        )
        self._refresh_badges()

    def _open_prepayment_rules(self) -> None:
        service = self._container.resolve(InvoiceProcessingService)
        prepayment = getattr(service, "prepayment", None)
        if prepayment is None:
            QMessageBox.warning(self, "Vorkasse", "Zentrale Datenbank fehlt.")
            return
        def show(payload: object) -> None:
            data, selected, contacts = cast(tuple[dict[str, Any], tuple[str, str, str] | None, list[tuple[str, str, str]]], payload)
            lines = [f"{key}: {row['name']} · {'Vorkasse' if row['required'] else 'Auf Rechnung'}" for key, row in data["policies"].items()]
            lines.extend(f"{c['order_number']} / {c.get('invoice_number', 'Entwurf')}: {c['state']} · {c['due_date']}" for c in data["cases"].values() if c["state"] != "COMPLETED")
            last_scan = data.get("last_scan_at") or "noch nicht erfolgt"
            lines.append(f"Letzte erfolgreiche sevdesk-Umsatzabfrage: {last_scan}")
            recovery_cases = {f"{c['order_number']} / {key}": c for key, c in data["cases"].items() if c["state"] in {"PREPARING", "SEND_UNKNOWN"}}
            dialog = PrepaymentActionDialog(self, "B2B-Zahlungsregeln", "\n".join(lines))
            dialog.add_action("edit", "Kundenregel bearbeiten", enabled=bool(selected or data["policies"] or contacts))
            dialog.add_action("recovery", "Unklaren Versand abgleichen", enabled=bool(recovery_cases))
            dialog.add_action("config", "Vorkasse konfigurieren")
            dialog.add_action("bank", "sevDesk - Bank")
            dialog.add_action("check", "Zahlungen erneut prüfen (START)")
            dialog.add_action("close", "Schließen")
            dialog.exec()
            if dialog.selected_action == "recovery":
                chosen, ok = QInputDialog.getItem(self, "Versandabgleich", "Vorkasse-Fall", list(recovery_cases), 0, False)
                if not ok:
                    return
                case = recovery_cases[chosen]
                QMessageBox.information(self, "Versandnachweis", f"Empfaenger: {case.get('mail_recipient', '')}\n\n{case.get('mail_text', '')}\n\nBitte den Graph-Postausgang und den sevdesk-Beleg kontrollieren.")
                outcome, ok = QInputDialog.getItem(self, "Versandabgleich", "Tatsaechlich versendet?", ["Versand nachgewiesen", "Nicht versendet"], 0, False)
                if not ok:
                    return
                evidence, ok = QInputDialog.getText(self, "Nachweis", "Nachweis aus Postausgang/Beleg (mindestens 8 Zeichen):")
                if not ok:
                    return
                inactive = QMessageBox.question(self, "Workstations", "Ist ausgeschlossen, dass noch ein anderer PC diese Aktion ausfuehrt?") == QMessageBox.StandardButton.Yes
                if not inactive:
                    return
                def reconciled(_: object) -> None:
                    QMessageBox.information(self, "Vorkasse", "Versandabgleich gespeichert.")
                QTimer.singleShot(100, self, lambda: self._start_b2b_credit_action(lambda: service.reconcile_prepayment_mail(case["invoice_id"], sent=outcome == "Versand nachgewiesen", evidence=evidence, no_active_processes=inactive), reconciled, busy_text="Versandabgleich", error_title="Vorkasse"))
                return
            if dialog.selected_action == "config":
                sample, ok = QInputDialog.getText(self, "Vorkasse-Methode", "sevdesk-ID eines Belegs mit der Zahlungsmethode Vorkasse:")
                if not ok:
                    return
                verified_id, ok = QInputDialog.getInt(self, "Zahlungsmethoden-ID", "Optional: manuell verifizierte Vorkasse-ID (0 = automatische Namenspruefung):", 0, 0, 2147483647)
                if not ok:
                    return
                account, ok = QInputDialog.getInt(self, "Bankkonto", "sevdesk-ID des echten Geschaeftsbankkontos:", 1, 1, 2147483647)
                if not ok:
                    return
                approved = QMessageBox.question(self, "Buchhalterische Freigabe", "Ist die Belegart fuer Vorkasse vor Lieferung buchhalterisch freigegeben? Bei Nein bleibt der Versand gesperrt.") == QMessageBox.StandardButton.Yes
                def configured(_: object) -> None:
                    QMessageBox.information(self, "Vorkasse", "Zentrale Konfiguration gespeichert.")
                QTimer.singleShot(100, self, lambda: self._start_b2b_credit_action(lambda: service.configure_prepayment(sample.strip(), account, approved, verified_method_id=verified_id or None), configured, busy_text="Konfiguration pruefen", error_title="Vorkasse"))
                return
            if dialog.selected_action == "bank":
                QDesktopServices.openUrl(QUrl(self._container.config.sevdesk.base_url.rstrip("/").removesuffix("/api/v1")))
                return
            if dialog.selected_action == "check":
                QTimer.singleShot(100, self, lambda: self._on_start_clicked())
                return
            if dialog.selected_action != "edit":
                return
            options = {f"{name} ({key})": (key, name, wix_id) for key, name, wix_id in contacts}
            options.update({f"{row['name']} ({key})": (key, str(row['name']), str(row.get('wix_contact_id') or '')) for key, row in data["policies"].items()})
            if selected:
                options[f"{selected[1]} ({selected[0]})"] = (selected[0], selected[1], selected[2] or str(data["policies"].get(selected[0], {}).get("wix_contact_id") or ""))
            if not options:
                return
            chosen, ok = QInputDialog.getItem(self, "B2B-Kunde", "Kunde", list(options), 0, False)
            if not ok:
                return
            contact_id, name, wix_contact_id = options[chosen]
            choice, ok = QInputDialog.getItem(self, "Zahlungsregel", name, ["Vorkasse", "Auf Rechnung"], 0, False)
            if not ok:
                return
            reason, ok = QInputDialog.getText(self, "Interner Grund", "Grund (optional):")
            if ok:
                def saved(_: object) -> None:
                    QMessageBox.information(self, "Vorkasse", "Zahlungsregel gespeichert.")
                QTimer.singleShot(100, self, lambda: self._start_b2b_credit_action(
                    lambda: prepayment.store.set_policy(contact_id, name, choice == "Vorkasse", wix_contact_id=wix_contact_id, reason=reason),
                    saved, busy_text="Regel speichern", error_title="Vorkasse"))
        selected = self._rechnungen_view.selected_summaries() if self._rechnungen_view is not None else []
        def job() -> object:
            data = prepayment.store.snapshot()
            contact = None
            if len(selected) == 1:
                raw = prepayment.invoices.fetch_invoice_by_id(selected[0].id)
                cid = str((raw.get("contact") or {}).get("id") or "")
                if cid:
                    wix_id = ""
                    if selected[0].order_reference:
                        order = prepayment.wix.resolve_order(selected[0].order_reference)
                        if isinstance(order, dict):
                            wix_id = str((order.get("buyerInfo") or {}).get("contactId") or "")
                    contact = (cid, selected[0].contact_name or cid, wix_id)
            contacts = [(c.id, c.name or c.id, "") for c in self._container.resolve(ContactClient).list_contacts() if c.id]
            return data, contact, contacts
        self._start_b2b_credit_action(job, show, busy_text="Vorkasse-Regeln laden", error_title="Vorkasse")

    def _confirm_prepayment_bank_dialog(self, case: dict[str, Any], text: str, *, linked: bool) -> bool:
        dialog = PrepaymentActionDialog(self, "Vorkasse - Zahlung gefunden", text)
        dialog.add_action("confirm", "Gebuchte Zahlung bestätigen und freigeben" if linked else "Zahlung buchen und für START freigeben")
        dialog.add_action("open", "sevDesk")
        dialog.add_action("later", "Später prüfen")
        dialog.exec()
        if dialog.selected_action == "open":
            QDesktopServices.openUrl(QUrl(sevdesk_invoice_url(self._container.config.sevdesk.base_url, case["invoice_id"])))
        return dialog.selected_action == "confirm"

    def _review_prepayment(self, result: StartPreflight) -> bool:
        """Show explicit actions; no external write on dismiss/skip."""
        if result.prepayment_error:
            QMessageBox.warning(self, "Vorkasse – Bankabgleich", "Umsätze nicht aktualisiert. Fälle bleiben gesperrt.\n" + result.prepayment_error)
        service = self._container.resolve(InvoiceProcessingService)
        prepayment = service.prepayment
        if prepayment is None:
            return False
        for item in result.prepayment_candidates:
            case, tx = item["case"], item["transaction"]
            if not item.get("unique") or not item.get("exact"):
                QMessageBox.warning(self, "Vorkasse – Klärung", f"{case['order_number']}: {tx.get('amount')} / {case['amount']} {case['currency']} – nicht eindeutig oder abweichend.")
                continue
            if item.get("transactions"):
                details = "\n".join(f"{row.get('valueDate')} | {row.get('amount')} | {row.get('paymtPurpose', '')}" for row in item["transactions"])
                if self._confirm_prepayment_bank_dialog(case, f"Rechnung {case.get('invoice_number')} / Wix {case['order_number']}\n{details}\n\nVollstaendige Zahlung bestaetigen und freigeben?", linked=True):
                    self._execute_prepayment_review(lambda: prepayment.confirm_linked_payments(case["invoice_id"], [int(row["id"]) for row in item["transactions"]], service.prepayment_configuration()[1]))
                    return True
                continue
            prompt = (f"Rechnung {case.get('invoice_number')} / Wix {case['order_number']}\n"
                f"Erwartet: {case['amount']} {case['currency']}\n"
                f"Kunde: {case.get('customer', '')} | faellig: {case.get('due_date', '')}\n"
                f"Zahlung: {tx.get('amount')} | Buchung: {tx.get('entryDate')} | Wertstellung: {tx.get('valueDate')}\n"
                f"Konto: {(tx.get('checkAccount') or {}).get('id', '')}\n"
                f"Zahler: {tx.get('payeePayerName', '')}\nZweck: {tx.get('paymtPurpose', '')}\n"
                f"Transaktion: {tx.get('id')}\nBereits verbucht: {'Ja' if item.get('already_linked') else 'Nein'}\n\nZahlung buchen bzw. bestaetigen und freigeben?")
            if self._confirm_prepayment_bank_dialog(case, prompt, linked=bool(item.get("already_linked"))):
                self._execute_prepayment_review(lambda: prepayment.confirm_payment(
                    case["invoice_id"], int(tx["id"]), service.prepayment_configuration()[1]))
                return True
        for case in result.prepayment_cases:
            if str(case["invoice_id"]) in self._prepayment_skips:
                continue
            dialog = PrepaymentActionDialog(self, "Vorkasse erforderlich", f"{case.get('customer', '')}\nWix {case['order_number']} | {case['amount']} {case['currency']}\n"
                f"Bestellt: {case['order_date']} | fällig: {case['due_date']}\n"
                f"Grund: {case.get('reason', '')}\nKäufernotiz: {case.get('buyer_note', '')}")
            dialog.add_action("send", "Vorkasse-Rechnung vorbereiten")
            dialog.add_action("open", "Rechnung öffnen")
            dialog.add_action("later", "Später bearbeiten")
            dialog.exec()
            if dialog.selected_action == "open":
                QDesktopServices.openUrl(QUrl(sevdesk_invoice_url(self._container.config.sevdesk.base_url, case["invoice_id"], edit=True)))
                continue
            if dialog.selected_action == "send":
                if date.fromisoformat(case["due_date"]) < vienna_today():
                    suggested = (vienna_today() + timedelta(days=7)).isoformat()
                    new_date, ok = QInputDialog.getText(self, "Frist abgelaufen", "Neue Zahlungsfrist (JJJJ-MM-TT):", text=suggested)
                    if not ok:
                        continue
                    self._execute_prepayment_review(lambda: prepayment.store.extend_expired_deadline(case["invoice_id"], new_date))
                    return True
                service = self._container.resolve(InvoiceProcessingService)
                self._set_start_running(False)
                self._pending_start_preflight = None
                def preview(payload: object, invoice_id: str = str(case["invoice_id"])) -> None:
                    _, recipient, body = cast(tuple[InvoiceSummary, str, str], payload)
                    if QMessageBox.question(self, "Vorkasse-Rechnung & Zahlungsaufforderung senden", f"An: {recipient}\n\n{body}\n\nRechnung finalisieren und senden?") == QMessageBox.StandardButton.Yes:
                        QTimer.singleShot(100, self, lambda: self._execute_prepayment_review(lambda: service.send_prepayment(invoice_id, recipient, body)))
                    else:
                        self._prepayment_skips.add(invoice_id)
                        self._restart_after_prepayment()
                self._start_b2b_credit_action(lambda: service.prepare_prepayment(case["invoice_id"]), preview,
                    busy_text="Vorkasse-Vorschau", error_title="Vorkasse")
                return True
            self._prepayment_skips.add(str(case["invoice_id"]))
        return False

    def _execute_prepayment_review(self, job: Callable[[], object]) -> None:
        if self._b2b_credit_action_worker is not None and self._b2b_credit_action_worker.isRunning():
            QTimer.singleShot(100, self, lambda: self._execute_prepayment_review(job))
            return
        self._set_start_running(False)
        self._pending_start_preflight = None
        self._start_b2b_credit_action(job, lambda _: QTimer.singleShot(0, self, self._restart_after_prepayment),
            busy_text="Vorkasse-Aktion", error_title="Vorkasse")

    def _restart_after_prepayment(self) -> None:
        if self._b2b_credit_action_worker is not None and self._b2b_credit_action_worker.isRunning():
            QTimer.singleShot(100, self, self._restart_after_prepayment)
            return
        self._on_start_clicked(
            self._start_requested_mode, selected_only=self._start_selected_only,
            supplement_id=self._supplement_id, include_product_print=self._start_include_product_print,
            _prepayment_skips=self._prepayment_skips,
        )

    def _on_b2b_credit_alert_clicked(self) -> None:
        """Re-run the read-only gate in a worker and show its result on the UI thread."""
        if self._rechnungen_view is None or self._shutdown_requested:
            return
        if self._b2b_credit_check_worker is not None and self._b2b_credit_check_worker.isRunning():
            return

        self._btn_b2b_credit_alert.setEnabled(False)
        self._btn_b2b_credit_alert.setText("B2B · Prüfen…")
        self._btn_b2b_credit_alert.setToolTip("B2B-Zahlungen werden geprüft")

        def job() -> tuple[list[dict[str, str]], int]:
            invoice_service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            summaries = invoice_service.load_invoice_summaries(status=100, limit=1000, offset=0)
            service: B2bCreditService = self._container.resolve(B2bCreditService)
            holds = [hold.as_dict() for hold in service.evaluate(summaries)]
            return holds, service.count_due_plans()

        worker = BackgroundWorker(job)
        self._b2b_credit_check_worker = worker
        worker.signals.result.connect(self._on_b2b_credit_check_result)
        worker.signals.error.connect(self._on_b2b_credit_check_error)
        worker.signals.finished.connect(lambda current=worker: self._on_b2b_credit_check_finished(current))
        worker.start()

    def _on_b2b_credit_check_result(self, payload: object) -> None:
        if self._shutdown_requested:
            return
        if (
            not isinstance(payload, tuple)
            or len(payload) != 2
            or not isinstance(payload[0], list)
            or type(payload[1]) is not int
            or not all(isinstance(hold, dict) for hold in payload[0])
        ):
            QMessageBox.warning(self, "B2B-Zahlungen", "Die Pruefung lieferte ein ungueltiges Ergebnis.")
            return
        holds, due_count = payload
        if holds:
            self._show_b2b_credit_holds(holds)
        elif due_count > 0:
            QMessageBox.information(
                self,
                "B2B-Zahlungsplan",
                "Mindestens eine Rate ist faellig. Bitte in sevDesk die naechste Teilrechnung "
                "pruefen/erstellen und nach Zahlung den Zahlungseingang kontrollieren.",
            )
        else:
            QMessageBox.information(self, "B2B-Zahlungen", "Aktuell keine B2B-Kreditfreigabe offen.")

    def _on_b2b_credit_check_error(self, exc: Exception) -> None:
        if not self._shutdown_requested:
            QMessageBox.warning(self, "B2B-Zahlungen", f"Pruefung fehlgeschlagen:\r\n{exc}")

    def _on_b2b_credit_check_finished(self, worker: BackgroundWorker) -> None:
        if self._b2b_credit_check_worker is worker:
            self._b2b_credit_check_worker = None
        if self._shutdown_requested:
            return
        if self._b2b_credit_action_worker is None or not self._b2b_credit_action_worker.isRunning():
            self._btn_b2b_credit_alert.setEnabled(True)
            self._btn_b2b_credit_alert.setToolTip("B2B-Zahlungen prüfen")
            self._update_alert_button(self._btn_b2b_credit_alert, "B2B", self._b2b_credit_count)
        self._refresh_badges()

    def _start_b2b_credit_action(
        self,
        job: Callable[[], object],
        on_success: Callable[[object], None],
        *,
        busy_text: str,
        error_title: str,
    ) -> None:
        if self._shutdown_requested:
            return
        if self._b2b_credit_action_worker is not None and self._b2b_credit_action_worker.isRunning():
            QMessageBox.information(self, "B2B-Zahlungen", "Eine B2B-Aktion wird bereits gespeichert.")
            return
        self._btn_b2b_credit_alert.setEnabled(False)
        self._btn_b2b_credit_alert.setText("B2B · Läuft…")
        self._btn_b2b_credit_alert.setToolTip(busy_text)
        worker = BackgroundWorker(job)
        self._b2b_credit_action_worker = worker
        worker.signals.result.connect(
            lambda payload: on_success(payload) if not self._shutdown_requested else None
        )
        worker.signals.error.connect(
            lambda exc: self._on_b2b_credit_action_error(error_title, exc)
        )
        worker.signals.finished.connect(
            lambda current=worker: self._on_b2b_credit_action_finished(current)
        )
        worker.start()

    def _on_b2b_credit_action_error(self, title: str, exc: Exception) -> None:
        if not self._shutdown_requested:
            QMessageBox.critical(self, title, f"Speichern fehlgeschlagen:\n{exc}")

    def _on_b2b_credit_action_finished(self, worker: BackgroundWorker) -> None:
        if self._b2b_credit_action_worker is worker:
            self._b2b_credit_action_worker = None
        if self._shutdown_requested:
            return
        if self._b2b_credit_check_worker is None or not self._b2b_credit_check_worker.isRunning():
            self._btn_b2b_credit_alert.setEnabled(True)
            self._btn_b2b_credit_alert.setToolTip("B2B-Zahlungen prüfen")
            self._update_alert_button(self._btn_b2b_credit_alert, "B2B", self._b2b_credit_count)
        self._refresh_badges()

    def _on_lieferkorrektur_review_alert_clicked(self) -> None:
        self._open_lieferkorrekturen_dialog(initial_filter="zu_pruefen")

    def _on_lieferkorrektur_due_alert_clicked(self) -> None:
        self._open_shipment("redelivery")

    def _open_lieferkorrekturen_dialog(self, *, initial_filter: str) -> None:
        if self._rechnungen_view is None:
            return
        self._rechnungen_view.open_lieferkorrekturen_dialog(initial_filter=initial_filter)
        self._refresh_badges()

    def _maybe_show_next_lieferkorrektur_review_popup(self) -> None:
        """Hybrid review-popup (spec §4, user-confirmed behavior).

        Auto-opens the next PENDING_REVIEW case's review popup only while
        XW-Office is the active foreground window, one popup at a time,
        never stacked. If the app isn't active, newly detected cases simply
        stay behind the "ZU PRUEFEN" badge for manual opening.
        """
        if self._lieferkorrektur_review_popup_open:
            return
        if QApplication.activeWindow() is None:
            return
        if (
            self._lieferkorrektur_popup_fetch_worker is not None
            and self._lieferkorrektur_popup_fetch_worker.isRunning()
        ):
            return
        container = self._container
        skip_ids = set(self._lieferkorrektur_deferred_case_ids)

        def job() -> tuple[CustomerAftercareCase, list[CustomerAftercareItem]] | None:
            aftercare_service: CustomerAftercareService = container.resolve(
                CustomerAftercareService
            )
            candidates = [
                case
                for case in aftercare_service.list_cases_for_filter("zu_pruefen")
                if case.id not in skip_ids
            ]
            if not candidates:
                return None
            case = candidates[-1]
            return case, aftercare_service.get_items(case.id)

        def on_result(result: object) -> None:
            if (
                not isinstance(result, tuple)
                or len(result) != 2
                or not isinstance(result[0], CustomerAftercareCase)
                or not isinstance(result[1], list)
            ):
                return
            case, items = result
            if not all(isinstance(item, CustomerAftercareItem) for item in items):
                return
            self._show_lieferkorrektur_review_popup(case, items)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(on_result)
        worker.signals.finished.connect(lambda: setattr(self, "_lieferkorrektur_popup_fetch_worker", None))
        self._lieferkorrektur_popup_fetch_worker = worker
        worker.start()

    def _show_lieferkorrektur_review_popup(
        self, case: CustomerAftercareCase, items: list[CustomerAftercareItem]
    ) -> None:
        self._lieferkorrektur_review_popup_open = True
        dialog = CustomerAftercareReviewDialog(case, items, config=self._container.config, parent=self)
        dialog.exec()
        self._apply_lieferkorrektur_review_outcome(case, dialog.outcome())

    def _apply_lieferkorrektur_review_outcome(
        self, case: CustomerAftercareCase, outcome: ReviewDialogOutcome | None
    ) -> None:
        if outcome is not None and outcome.action == "defer":
            self._lieferkorrektur_deferred_case_ids.add(case.id)

        def job() -> None:
            if outcome is None or outcome.action == "defer":
                return
            aftercare_service: CustomerAftercareService = self._container.resolve(
                CustomerAftercareService
            )
            if outcome.action == "confirm":
                if outcome.selected_items:
                    aftercare_service.confirm_case(
                        case.id,
                        case_type=outcome.case_type,
                        courtesy=outcome.courtesy,
                        note=outcome.note,
                        selected_items=outcome.selected_items,
                    )
                else:
                    aftercare_service.confirm_case(
                        case.id,
                        case_type=outcome.case_type,
                        courtesy=outcome.courtesy,
                        note=outcome.note,
                    )
            elif outcome.action == "ignore":
                aftercare_service.ignore_case(case.id)

        def on_done(_result: object) -> None:
            self._lieferkorrektur_review_popup_open = False
            self._refresh_badges()
            self._maybe_show_next_lieferkorrektur_review_popup()

        def on_error(exc: Exception) -> None:
            self._on_badges_error(exc)
            on_done(None)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(on_done)
        worker.signals.error.connect(on_error)
        worker.signals.finished.connect(lambda: setattr(self, "_lieferkorrektur_popup_apply_worker", None))
        self._lieferkorrektur_popup_apply_worker = worker
        worker.start()

    def _start_supplement(self, invoice_id: str) -> None:
        if self._start_shipping_dialog is not None or self.has_active_flow():
            QMessageBox.information(self, "Zusatzrechnung", "Bitte START beenden und den Entwurf erneut öffnen.")
            return
        if invoice_id.strip():
            self._on_start_clicked(supplement_id=invoice_id.strip())

    def _on_start_clicked(
        self,
        requested_mode: StartMode = StartMode.INVOICES_AND_PRINT,
        *,
        selected_only: bool = False,
        supplement_id: str = "",
        include_product_print: bool = False,
        _prepayment_skips: set[str] | None = None,
    ) -> None:
        if self._shutdown_requested or self._start_shipping_dialog is not None or self.has_active_flow():
            return
        self._prepayment_skips = set(_prepayment_skips or ())
        self._start_requested_mode = requested_mode
        self._start_include_product_print = bool(include_product_print)
        if not self._select_start_scope(selected_only, supplement_id):
            return
        self._start_buyer_note_actions = {}
        self._pending_start_preflight = None
        self._start_shipping_candidates = []
        self._start_shipping_pending = []
        self._start_shipping_dates = None
        self._start_unavailable_print_roles = frozenset()
        self._start_abort_requested = False
        self._set_start_running(True, allow_stop=True)
        scope = (
            f"{len(self._start_selected_invoice_ids)} markierte Rechnung(en)"
            if self._start_selected_only
            else "alle offenen Entwuerfe"
        )
        if self._rechnungen_view is not None:
            self._rechnungen_view.show_start_summary(
                [
                    "START wird vorbereitet.",
                    f"Umfang: {scope}",
                ]
            )
        printer_service: PrinterStatusService = self._container.resolve(PrinterStatusService)
        if any(printer_service.start_printer_targets().values()):
            self._check_start_printers()
        else:
            self._begin_start_preflight()

    def _select_start_scope(self, selected_only: bool, supplement_id: str) -> bool:
        self._supplement_id = supplement_id
        self._start_selected_only = selected_only or bool(supplement_id)
        self._start_selected_invoice_ids = []
        self._start_selected_summaries = []
        if supplement_id:
            self._start_selected_invoice_ids = [supplement_id]
            return True
        if not selected_only:
            return True
        if self._rechnungen_view is None:
            return False
        selected = self._rechnungen_view.selected_summaries()
        self._start_selected_summaries = list(selected)
        self._start_selected_invoice_ids = [
            str(summary.id).strip() for summary in selected if str(summary.id).strip()
        ]
        if not self._start_selected_invoice_ids:
            QMessageBox.information(self, "START SELECTED", "Bitte zuerst eine oder mehrere Rechnungen markieren.")
            return False
        return True

    def _check_start_printers(self) -> None:
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit("Drucker werden geprüft…", 2500)
        service: PrinterStatusService = self._container.resolve(PrinterStatusService)
        worker = BackgroundWorker(service.unavailable_start_printers)
        self._start_printer_worker = worker
        worker.signals.result.connect(self._on_start_printers_checked)
        worker.signals.error.connect(self._on_initial_start_preflight_error)
        worker.start()

    @Slot(object)
    def _on_start_printers_checked(self, unavailable: object) -> None:
        if self._shutdown_requested or self._start_abort_requested:
            self._set_start_running(False)
            return
        if not isinstance(unavailable, dict):
            self._set_start_running(False)
            return
        self._set_start_running(True, allow_stop=True)
        if not unavailable:
            self._start_unavailable_print_roles = frozenset()
            self._begin_start_preflight()
            return
        dialog = StartPrinterDialog(unavailable, self)
        self._start_printer_dialog = dialog

        def finished(_result: int) -> None:
            self._start_printer_dialog = None
            action = dialog.action
            dialog.deleteLater()
            if self._shutdown_requested or self._start_abort_requested or not action:
                self._set_start_running(False)
            elif action == "retry":
                self._check_start_printers()
            else:
                self._start_unavailable_print_roles = frozenset(unavailable)
                self._begin_start_preflight()

        dialog.finished.connect(finished)
        dialog.open()

    def _load_start_invoices(
        self, service: InvoiceProcessingService, order_mail: OrderMailService | None,
    ) -> list[InvoiceSummary]:
        if self._supplement_id:
            return self._load_supplement(service)
        if order_mail is not None:
            ids = self._start_selected_invoice_ids if self._start_selected_only else None
            return service.load_start_review_scope(invoice_ids=ids)
        if self._start_selected_only:
            summaries = list(self._start_selected_summaries)
        else:
            summaries = service.load_invoice_summaries(status=100, limit=1000, offset=0)
        return service.filter_start_ready(summaries)

    def _load_supplement(self, service: InvoiceProcessingService) -> list[InvoiceSummary]:
        summaries = service.load_start_review_scope(invoice_ids=[self._supplement_id])
        if [row.id for row in summaries] != [self._supplement_id]:
            raise ValueError("Die Zusatzrechnung ist nicht als freigegebener Entwurf verfügbar.")
        if not is_retained_invoice(summaries[0]):
            raise ValueError("Die Zusatzrechnung ist kein freigegebener Entwurf. Bitte den Status prüfen.")
        return summaries

    def _load_prepayment_review(self, service: InvoiceProcessingService) -> _PrepaymentReview:
        prepayment = getattr(service, "prepayment", None)
        if prepayment is None:
            return _PrepaymentReview([], [], "", set())
        cases = prepayment.store.snapshot()["cases"]
        scope = set(self._start_selected_invoice_ids) if self._start_selected_only else None
        review = [
            case for case in cases.values()
            if case["state"] == "REVIEW_REQUIRED" and (scope is None or case["invoice_id"] in scope)
        ]
        paid_ids = {key for key, case in cases.items() if case["state"] in {"PAID_READY", "FULFILLING"}}
        try:
            candidates = prepayment.payment_candidates(service.prepayment_configuration()[1])
            if scope is not None:
                candidates = [item for item in candidates if item["case"]["invoice_id"] in scope]
        except Exception as exc:
            return _PrepaymentReview(review, [], str(exc), paid_ids)
        return _PrepaymentReview(review, candidates, "", paid_ids)

    def _load_resume_scope(
        self, service: InvoiceProcessingService, order_mail: OrderMailService | None,
    ) -> tuple[InvoiceSummary, ...] | None:
        if getattr(service, "prepayment", None) is None and (order_mail is None or self._start_selected_only):
            return None
        resumes = service.load_start_resume_review_scope()
        if self._start_selected_only:
            return tuple(row for row in resumes if row.id in self._start_selected_invoice_ids)
        return tuple(resumes)

    def _begin_start_preflight(self) -> None:
        signals: AppSignals = self._container.resolve(AppSignals)
        shipping_dialog = ShippingDateDialog(self)
        self._start_shipping_dialog = shipping_dialog
        shipping_dialog.dates_chosen.connect(self._on_shipping_dates_chosen)
        shipping_dialog.shipment_requested.connect(self._open_shipment)
        shipping_dialog.rejected.connect(self._on_shipping_dialog_rejected)
        shipping_dialog.open()
        signals.status_message.emit("Pre-Flight wird erstellt…", 2500)

        def job() -> StartPreflight | None:
            invoice_service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            order_mail = self._configured_order_mail()
            summaries = self._load_start_invoices(invoice_service, order_mail)
            review = self._load_prepayment_review(invoice_service)
            resume_scope = self._load_resume_scope(invoice_service, order_mail)
            paid_resumes = [summary for summary in (resume_scope or ()) if summary.id in review.paid_ids]
            shipping_scope = [*summaries, *paid_resumes]
            if self._start_abort_requested:
                return None
            plc_repository: PlcShipmentRepository | None = None
            if (self._container.config.database_url or "").strip():
                try:
                    plc_repository = self._container.resolve(PlcShipmentRepository)
                except KeyError:
                    pass

            def classify(summary: InvoiceSummary) -> ShippingCandidate:
                candidate = invoice_service.classify_shipping_candidate(summary)
                if candidate.lane == "abroad" and plc_repository is not None:
                    try:
                        evidence = plc_repository.list_parcel_evidence(
                            invoice_id=candidate.invoice_id,
                            invoice_number=summary.invoice_number,
                        )
                        if evidence:
                            candidate = replace(candidate, lane="at", plc=True)
                    except Exception as exc:  # noqa: BLE001 - retain country-based fallback.
                        logger.warning("PLC evidence check failed invoice=%s: %s", summary.id, exc)
                return candidate

            with ThreadPoolExecutor(max_workers=min(4, max(1, len(shipping_scope)))) as executor:
                shipping_candidates = list(executor.map(classify, shipping_scope))
            pending = self._pending_abroad_shipments(invoice_service, shipping_scope)
            if self._start_abort_requested:
                return None
            alerts = self._delivery_alerts(shipping_scope)
            self._start_shipments_ready.emit(shipping_candidates, pending, alerts)

            open_count = len(summaries)
            credit_service: B2bCreditService = self._container.resolve(B2bCreditService)
            b2b_holds = [hold.as_dict() for hold in credit_service.evaluate(summaries)]
            if self._start_abort_requested:
                return None
            mail_check = order_mail.check([*summaries, *(resume_scope or ())]) if order_mail else None
            buyer_note_cases = (
                invoice_service.load_buyer_note_cases(
                    summaries, order_mail=mail_check.by_invoice, resuming=resume_scope or (),
                )
                if mail_check and mail_check.by_invoice
                else invoice_service.load_buyer_note_cases(summaries, resuming=resume_scope)
                if resume_scope else invoice_service.load_buyer_note_cases(summaries)
            )
            mail_scope = tuple(summaries) if order_mail is not None or self._supplement_id else None
            mail_scan_failed = bool(mail_check and mail_check.scan_failed)
            if mail_scope is not None or not self._container.config.inventory.start_stock_booking_enabled:
                return StartPreflight(
                    open_invoice_count=open_count,
                    decisions=[],
                    missing_position_data=True,
                    b2b_holds=b2b_holds,
                    buyer_note_cases=buyer_note_cases,
                    order_mail_scope=mail_scope,
                    order_mail_resume_scope=resume_scope,
                    order_mail_scan_failed=mail_scan_failed,
                    prepayment_cases=review.cases,
                    prepayment_candidates=review.candidates,
                    prepayment_error=review.error,
                )
            inventory_service: InventoryService = self._container.resolve(InventoryService)
            invoice_requirements = invoice_service.build_invoice_inventory_requirements(
                invoice_ids=(
                    list(self._start_selected_invoice_ids)
                    if self._start_selected_only
                    else None
                )
            )
            requirements: dict[str, int] = {}
            for per_invoice in invoice_requirements.values():
                for sku, quantity in per_invoice.items():
                    requirements[sku] = requirements.get(sku, 0) + quantity
            inventory_preflight = inventory_service.build_start_preflight(
                open_count,
                requirements=requirements,
                allow_review=inventory_service.master_enabled,
            )
            return StartPreflight(
                open_invoice_count=inventory_preflight.open_invoice_count,
                decisions=inventory_preflight.decisions,
                review_skus=inventory_preflight.review_skus,
                missing_position_data=inventory_preflight.missing_position_data,
                b2b_holds=b2b_holds,
                buyer_note_cases=buyer_note_cases,
                invoice_requirements=invoice_requirements,
                order_mail_scope=mail_scope,
                order_mail_resume_scope=resume_scope,
                order_mail_scan_failed=mail_scan_failed,
                prepayment_cases=review.cases,
                prepayment_candidates=review.candidates,
                prepayment_error=review.error,
            )

        self._start_worker = BackgroundWorker(job)
        self._start_worker.signals.result.connect(self._on_start_preflight_ready)
        self._start_worker.signals.error.connect(self._on_initial_start_preflight_error)
        self._start_worker.start()

    def _pending_abroad_shipments(
        self, service: InvoiceProcessingService, shipping_scope: list[InvoiceSummary],
    ) -> list[dict[str, str]]:
        if self._supplement_id:
            return []
        current_ids = {str(summary.id) for summary in shipping_scope}
        remaining = {
            invoice_id: {**row, "invoice_id": invoice_id}
            for invoice_id, row in service.read_shipping_dates().items()
            if invoice_id not in current_ids
        }
        return pending_abroad(remaining)

    def _configured_order_mail(self) -> OrderMailService | None:
        try:
            service = self._container.resolve(OrderMailService)
        except KeyError:
            return None
        return service if service.mailbox() else None

    def _confirm_order_mail_scan_failure(self, preflight: StartPreflight) -> bool:
        warning = QMessageBox(QMessageBox.Icon.Warning, "START – Mail-Check", (
            "Der Posteingang konnte nicht vollständig geprüft werden. "
            "Bereits gespeicherte Kundenmails werden weiterhin berücksichtigt."
        ), parent=self)
        retry = warning.addButton("Erneut prüfen", QMessageBox.ButtonRole.AcceptRole)
        proceed = warning.addButton("Ohne aktuellen Check fortfahren", QMessageBox.ButtonRole.DestructiveRole)
        cancel = warning.addButton(QMessageBox.StandardButton.Cancel)
        warning.setDefaultButton(cancel)
        warning.setEscapeButton(cancel)
        warning.exec()
        if warning.clickedButton() is proceed:
            return True
        if warning.clickedButton() is retry:
            summaries = list(preflight.order_mail_scope or ())

            def job() -> StartPreflight:
                service = self._container.resolve(OrderMailService)
                resuming = preflight.order_mail_resume_scope or ()
                check = service.check([*summaries, *resuming])
                invoices = self._container.resolve(InvoiceProcessingService)
                cases = invoices.load_buyer_note_cases(
                    summaries, order_mail=check.by_invoice, resuming=resuming,
                )
                return replace(preflight, buyer_note_cases=cases, order_mail_scan_failed=check.scan_failed)

            self._start_worker = BackgroundWorker(job)
            self._start_worker.signals.result.connect(self._on_start_preflight_ready)
            self._start_worker.signals.error.connect(self._on_start_preflight_error)
            self._start_worker.start()
        else:
            self._pending_start_preflight = None
            self._set_start_running(False)
        return False

    @Slot(object, object)
    def _on_start_shipments_ready(
        self, candidates: list[ShippingCandidate], pending: list[dict[str, str]],
        alerts: list[tuple[str, str, str]],
    ) -> None:
        dialog = self._start_shipping_dialog
        if self._start_abort_requested or dialog is None:
            return
        self._start_shipping_candidates = candidates
        self._start_shipping_pending = pending
        dialog.set_delivery_alerts(alerts)
        dialog.set_shipments(candidates, pending)

    def _delivery_alerts(self, summaries: list[InvoiceSummary]) -> list[tuple[str, str, str]]:
        """Build the START checklist on the worker, using cached mail and current case data."""
        alerts: list[tuple[str, str, str]] = []
        try:
            sendungen = self._container.resolve(OffeneSendungenService)
            aftercare = self._container.resolve(CustomerAftercareService)
            aftercare.check_new_orders_for_waiting_cases()
            shipments = sendungen.load_open_cases()
            names = sendungen.load_cached_recipient_names(shipments)
            texts = sendungen.load_cached_summaries(shipments)
            cases = aftercare.list_cases_for_filter("faellig") + aftercare.list_cases_for_filter("zu_pruefen")
            linked = {case.dispatch_id for case in cases if case.dispatch_id}
            orders = {summary.order_reference for summary in summaries}
            for case in cases:
                wrong = case.shipping_mode == WRONG_ITEM_KEPT
                label = "Falschlieferung" if wrong else "Nachlieferung"
                action = "Prüfen" if case.status == "PENDING_REVIEW" else "Separat versenden"
                if wrong:
                    action = f"START · Zusatzrechnung {case.sevdesk_invoice_number or 'prüfen'}"
                elif case.trigger_wix_order_number:
                    prefix = "START" if case.trigger_wix_order_number in orders else "Wartet"
                    action = f"{prefix} · mit Wix #{case.trigger_wix_order_number}"
                items = aftercare.get_items(case.id)
                products = ", ".join(
                    f"{item.quantity} × {item.name or item.sku}" for item in items if item.role != "WRONG_DELIVERED"
                )
                name = case.customer_name or case.customer_email or case.source_invoice_number
                text = f"{label} · {name} · {action}\n{products or case.note or case.source_subject}"
                kind = "wrong_delivery" if wrong else "aftercare"
                case_id = case.dispatch_id if wrong and case.dispatch_id else str(case.id)
                alerts.append((kind, case_id, text))
            for shipment in shipments:
                if shipment.id in linked:
                    continue
                kind = shipment.delivery_kind
                label = {"delivery": "Lieferung", "wrong_delivery": "Falschlieferung", "redelivery": "Nachlieferung"}[kind]
                name = names.get(shipment.id) or shipment.sender_name or shipment.sender
                refs = " · ".join(filter(None, (shipment.order_number, shipment.invoice_number)))
                action = "Ersatz und Übernahme prüfen" if kind == "wrong_delivery" else "Separat bearbeiten"
                summary = texts.get(shipment.id) or shipment.subject
                alerts.append((kind, shipment.id, f"{label} · {name} · {refs} · {action}\n{summary[:220]}"))
        except KeyError:
            logger.debug("Versanddienste nicht konfiguriert.")
        except Exception:
            logger.exception("START: Versandhinweise unvollständig")
            alerts.append(("delivery", "", "Versandhinweise unvollständig. Offene Sendungen prüfen."))
        return alerts

    def _close_start_shipping_dialog(self) -> None:
        dialog = self._start_shipping_dialog
        if dialog is not None:
            self._start_shipping_dialog = None
            dialog.accept()

    def _stop_for_missing_stock(self, preflight: StartPreflight) -> bool:
        if not self._legacy_stock_check_required(preflight):
            return False
        missing_skus = sorted(decision.sku for decision in preflight.decisions if decision.will_print)
        if not missing_skus:
            return False
        self._close_start_shipping_dialog()
        self._pending_start_preflight = None
        self._set_start_running(False)
        shown = ", ".join(missing_skus[:10])
        if len(missing_skus) > 10:
            shown += f" und {len(missing_skus) - 10} weitere"
        message = (
            "START wurde vor der Rechnungsfreigabe angehalten. "
            f"Fuer diese Produkte fehlt Bestand: {shown}. "
            "Bitte unter PRINT-PRODUKTE drucken oder den Bestand korrigieren "
            "und START danach erneut ausfuehren."
        )
        if self._rechnungen_view is not None:
            self._rechnungen_view.show_start_summary([message])
        QMessageBox.warning(self, "START: Bestand fehlt", message)
        return True

    @Slot(object)
    def _legacy_stock_check_required(self, preflight: StartPreflight) -> bool:
        if self._start_include_product_print or not self._container.config.inventory.start_stock_booking_enabled:
            return False
        return not any(decision.article_kind for decision in preflight.decisions)

    def _on_start_preflight_ready(self, result: object) -> None:
        if self._shutdown_requested:
            return
        if self._start_abort_requested:
            self._close_start_shipping_dialog()
            self._pending_start_preflight = None
            self._set_start_running(False)
            stop_signals: AppSignals = self._container.resolve(AppSignals)
            stop_signals.status_message.emit("START gestoppt", 2500)
            return
        if not isinstance(result, StartPreflight):
            self._close_start_shipping_dialog()
            self._set_start_running(False)
            return
        if self._start_shipping_dialog is None and self._review_prepayment(result):
            return
        if result.b2b_holds:
            self._close_start_shipping_dialog()
            self._set_start_running(False)
            self._show_b2b_credit_holds(result.b2b_holds)
            return
        if result.order_mail_scope is None and self._stop_for_missing_stock(result):
            return
        if self._start_shipping_dialog is not None:
            self._pending_start_preflight = result
            return
        signals: AppSignals = self._container.resolve(AppSignals)
        self._start_selected_mode = StartMode.INVOICES_AND_PRINT
        self._pending_start_preflight = result
        if result.order_mail_scan_failed and not self._confirm_order_mail_scan_failure(result):
            return
        if result.buyer_note_cases:
            review = BuyerNoteReviewDialog(
                result.buyer_note_cases,
                allow_delivery_note=self._start_requested_mode == StartMode.INVOICES_AND_PRINT,
                container=self._container,
                parent=self,
            )
            review_result = review.exec()
            if self._rechnungen_view is not None:
                try:
                    self._rechnungen_view.refresh_start_holds()
                except Exception as exc:
                    self._set_start_running(False)
                    QMessageBox.warning(self, "START-Freigabe", str(exc))
                    return
            if review_result != QDialog.DialogCode.Accepted:
                self._set_start_running(False)
                signals.status_message.emit("START abgebrochen – Käufernotizen nicht bestätigt", 3500)
                return
            self._start_buyer_note_actions = review.selections()
        skipped_ids = {
            invoice_id for invoice_id, (_, selection) in self._start_buyer_note_actions.items()
            if selection.action == BUYER_NOTE_SKIP
        }
        if self._needs_stock_replan(result):
            self._plan_stock_after_review(result, skipped_ids)
            return
        self._continue_after_note_review(result)

    def _needs_stock_replan(self, preflight: StartPreflight) -> bool:
        if not self._container.config.inventory.start_stock_booking_enabled:
            return False
        if preflight.order_mail_scope is not None or preflight.review_skus:
            return True
        return any(d.article_kind for d in preflight.decisions)

    def _plan_stock_after_review(self, preflight: StartPreflight, skipped_ids: set[str]) -> None:
        def job() -> StartPreflight:
            summaries = [
                summary for summary in preflight.order_mail_scope or ()
                if summary.id not in skipped_ids
            ]
            invoices = self._container.resolve(InvoiceProcessingService)
            if preflight.order_mail_scope is None:
                per_invoice = {
                    key: items for key, items in preflight.invoice_requirements.items() if key not in skipped_ids
                }
            else:
                per_invoice = invoices.build_invoice_inventory_requirements(summaries=summaries)
            requirements: dict[str, int] = {}
            for positions in per_invoice.values():
                for sku, qty in positions.items():
                    requirements[sku] = requirements.get(sku, 0) + qty
            inventory = self._container.resolve(InventoryService)
            plan = inventory.build_start_preflight(
                len(summaries) if preflight.order_mail_scope is not None else preflight.open_invoice_count,
                requirements=requirements,
                allow_review=inventory.master_enabled,
            )
            reviewed = replace(
                preflight, open_invoice_count=plan.open_invoice_count, decisions=plan.decisions,
                review_skus=plan.review_skus,
                missing_position_data=plan.missing_position_data, invoice_requirements=per_invoice,
            )
            return defer_unavailable(reviewed, inventory) if inventory.master_enabled else reviewed

        self._start_worker = BackgroundWorker(job)
        self._start_worker.signals.result.connect(self._continue_after_note_review)
        self._start_worker.signals.error.connect(self._on_start_preflight_error)
        self._start_worker.start()

    def _continue_after_note_review(self, result: StartPreflight) -> None:
        if self._start_abort_requested:
            self._pending_start_preflight = None
            self._set_start_running(False)
            return
        self._pending_start_preflight = result
        if result.order_mail_scope is not None and self._stop_for_missing_stock(result):
            return
        if result.deferred_stock_ids or any(decision.article_kind for decision in result.decisions):
            if not approve(self, result):
                self._set_start_running(False)
                return
            self._start_include_product_print = any(d.will_print for d in result.decisions)
            self._start_missing_product_check()
            return
        signals: AppSignals = self._container.resolve(AppSignals)
        if not self._start_include_product_print:
            logger.info(
                "Tagesgeschaeft START: direct invoice flow selected_only=%s",
                self._start_selected_only,
            )
            self._start_missing_product_check()
            return
        dlg = _StartDialog(
            result,
            initial_mode=StartMode.INVOICES_AND_PRINT,
            allow_mode_selection=False,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            self._set_start_running(False)
            signals.status_message.emit("START abgebrochen", 2500)
            return
        logger.info(
            "Tagesgeschäft START: mode=%s include_product_print=%s selected_only=%s",
            self._start_selected_mode.value,
            self._start_include_product_print,
            self._start_selected_only,
        )

        if (
            (self._start_product_worker is not None and self._start_product_worker.isRunning())
            or (self._start_exec_worker is not None and self._start_exec_worker.isRunning())
        ):
            return

        signals.status_message.emit("Produktprüfung wird vorbereitet…", 2500)

        self._start_missing_product_check()

    def _on_shipping_dates_chosen(self, at_date: str, abroad_date: str) -> None:
        self._start_shipping_dates = (at_date, abroad_date)
        self._start_shipping_dialog = None
        preflight = self._pending_start_preflight
        if preflight is not None:
            self._pending_start_preflight = None
            QTimer.singleShot(0, self, lambda: self._on_start_preflight_ready(preflight))
        else:
            signals: AppSignals = self._container.resolve(AppSignals)
            signals.status_message.emit("Versandtermin vorgemerkt. START-Prüfung läuft …", 4000)

    def _on_shipping_dialog_rejected(self) -> None:
        self._start_shipping_dialog = None
        self._start_abort_requested = True
        if self._pending_start_preflight is None:
            self._btn_stop.setEnabled(False)
        else:
            self._pending_start_preflight = None
            self._set_start_running(False)

    def _on_initial_start_preflight_error(self, exc: Exception) -> None:
        if self._start_abort_requested:
            self._on_start_preflight_ready(None)
            return
        self._on_start_preflight_error(exc)

    def _start_missing_product_check(self) -> None:
        if (
            (self._start_product_worker is not None and self._start_product_worker.isRunning())
            or (self._start_exec_worker is not None and self._start_exec_worker.isRunning())
        ):
            self._btn_start.setEnabled(False)
            return

        self._start_product_preflight_started_at = time.perf_counter()

        def job() -> ProductPreflightPlan:
            invoice_service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            draft_service: DraftInvoiceService = self._container.resolve(DraftInvoiceService)
            preflight = self._pending_start_preflight
            if preflight is not None and preflight.order_mail_scope is not None:
                summaries = [
                    summary for summary in preflight.order_mail_scope
                    if self._start_buyer_note_actions.get(summary.id) is None
                    or self._start_buyer_note_actions[summary.id][1].action != BUYER_NOTE_SKIP
                ]
            elif self._start_selected_only:
                summaries = list(self._start_selected_summaries)
            else:
                summaries = invoice_service.load_invoice_summaries(status=100, limit=1000, offset=0)
            if preflight is not None and invoice_service.prepayment is not None:
                cases = invoice_service.prepayment.store.snapshot()["cases"]
                known = {summary.id for summary in summaries}
                summaries.extend(summary for summary in (preflight.order_mail_resume_scope or ())
                    if summary.id not in known and cases.get(summary.id, {}).get("state") in {"PAID_READY", "FULFILLING"}
                    and (self._start_buyer_note_actions.get(summary.id) is None or self._start_buyer_note_actions[summary.id][1].action != BUYER_NOTE_SKIP))
            summaries = invoice_service.filter_start_ready(summaries)
            targets_by_reference: dict[str, list[ProductIssueTarget]] = {}
            refs: list[str] = []
            for summary in summaries:
                reference = str(summary.order_reference or "").strip()
                if not reference:
                    continue
                # Manual paid digital-license orders have no physical product
                # mapping/print path.  They are handed to the guided wizard
                # after START and must not create pre-flight interruptions.
                if invoice_service.is_manual_licensed_delivery(summary):
                    continue
                refs.append(reference)
                targets_by_reference.setdefault(reference, []).append(
                    ProductIssueTarget(
                        invoice_id=str(summary.id or "").strip(),
                        invoice_number=str(summary.invoice_number or "").strip(),
                        wix_order_number=reference,
                        customer_name=str(summary.contact_name or "").strip(),
                    )
                )
            return draft_service.build_missing_product_plan(refs, targets_by_reference=targets_by_reference)

        self._start_product_worker = BackgroundWorker(job)
        self._start_product_worker.signals.result.connect(self._on_start_product_preflight_ready)
        self._start_product_worker.signals.error.connect(self._on_start_preflight_error)
        self._start_product_worker.signals.finished.connect(lambda: setattr(self, "_start_product_worker", None))
        self._start_product_worker.start()

    def _show_b2b_credit_holds(self, holds: list[dict[str, str]]) -> None:
        """Explain the hard stop and offer a controlled per-customer limit edit."""
        lines = [
            "START wurde sicher angehalten. Es wurden keine Rechnungen finalisiert,"
            " gedruckt, versendet oder erfüllt.",
            "",
        ]
        for hold in holds:
            customer = hold.get("customer_name") or "Unbekannter Kunde"
            invoice = hold.get("invoice_number") or hold.get("invoice_id") or "-"
            amount = hold.get("net_amount") or "-"
            limit = hold.get("limit") or "-"
            status = hold.get("payment_status") or "UNKNOWN"
            lines.append(f"{invoice} / Auftrag {hold.get('order_reference') or '-'} — {customer}")
            lines.append(f"  Netto {amount} EUR | Limit {limit} EUR | Wix: {status}")
            lines.append(f"  {hold.get('reason') or ''}")
        lines.extend(
            [
                "",
                "Für eine vertrauenswürdige Firma kann das Limit jetzt angepasst werden."
                " Danach START bitte bewusst erneut ausführen.",
                "Alternativ den Kunden zuerst eine 30/35/35-Zahlungsvereinbarung anbieten;"
                " die Rechnungen werden dabei nicht automatisch erstellt.",
            ]
        )
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("B2B-Kreditfreigabe erforderlich")
        dialog.setText("\n".join(lines))
        plan_button = dialog.addButton("30/35/35-Plan speichern", QMessageBox.ButtonRole.ActionRole)
        edit_button = dialog.addButton("Kundenlimit bearbeiten", QMessageBox.ButtonRole.ActionRole)
        dialog.addButton(QMessageBox.StandardButton.Close)
        dialog.exec()
        clicked = dialog.clickedButton()
        if clicked is plan_button:
            hold_payloads = tuple(dict(payload) for payload in holds)

            def job() -> int:
                service = self._container.resolve(B2bCreditService)
                for payload in hold_payloads:
                    credit_hold = service.hold_from_dict(payload)
                    service.save_plan(
                        service.create_installment_plan(credit_hold, accepted_on=date.today())
                    )
                return len(hold_payloads)

            def on_saved(payload: object) -> None:
                if type(payload) is not int:
                    QMessageBox.warning(self, "Zahlungsplan", "Der Speicherstatus ist unklar.")
                    return
                QMessageBox.information(
                    self,
                    "Zahlungsplan gespeichert",
                    f"{payload} Zahlungsplan/Pläne wurden gespeichert.\n"
                    "Die sevDesk-Anzahlungs-/Teilrechnungen bitte manuell erstellen; "
                    "Fällige Schritte erscheinen danach als B2B-Alarm.",
                )

            self._start_b2b_credit_action(
                job,
                on_saved,
                busy_text="B2B-Plan wird gespeichert...",
                error_title="Zahlungsplan",
            )
            return
        if clicked is not edit_button:
            return
        hold = holds[0]
        customer = str(hold.get("customer_name") or "").strip()
        if not customer:
            QMessageBox.warning(self, "Kundenlimit", "Für diesen Datensatz ist kein Kundenname verfügbar.")
            return
        current = float(hold.get("limit") or self._container.config.b2b_credit.default_net_limit)
        value, accepted = QInputDialog.getDouble(
            self,
            "Kundenlimit",
            f"Neues Netto-Limit für {customer} (EUR):",
            current,
            0.0,
            100000000.0,
            2,
        )
        if not accepted:
            return

        def save_limit() -> tuple[str, float]:
            self._container.resolve(B2bCreditService).set_customer_limit(customer, value)
            return customer, value

        def on_limit_saved(payload: object) -> None:
            if (
                not isinstance(payload, tuple)
                or len(payload) != 2
                or not isinstance(payload[0], str)
                or type(payload[1]) not in (int, float)
            ):
                QMessageBox.warning(self, "Kundenlimit", "Der Speicherstatus ist unklar.")
                return
            QMessageBox.information(
                self,
                "Kundenlimit gespeichert",
                "Das Limit wurde gespeichert. Bitte START erneut anklicken; die Freigabe wird dann neu geprüft.",
            )

        self._start_b2b_credit_action(
            save_limit,
            on_limit_saved,
            busy_text="Kundenlimit wird gespeichert...",
            error_title="Kundenlimit",
        )

    def _on_start_product_preflight_ready(self, result: object) -> None:
        if self._start_abort_requested:
            self._pending_start_preflight = None
            self._set_start_running(False)
            stop_signals: AppSignals = self._container.resolve(AppSignals)
            stop_signals.status_message.emit("START gestoppt", 2500)
            return
        plan = result if isinstance(result, ProductPreflightPlan) else ProductPreflightPlan(issues=[], part_categories=[])
        preflight_elapsed_ms = int(
            (time.perf_counter() - self._start_product_preflight_started_at) * 1000
        ) if self._start_product_preflight_started_at else 0
        self._start_product_preflight_started_at = 0.0
        # XW-010 uses the Wix line title as the actual work name.  Resolve an
        # unknown alias before any product/invoice action, just as selection
        # in the Rechnungen panel does.
        if self._rechnungen_view is not None and plan.unreleased_titles:
            self._rechnungen_view.clarify_unreleased_start_issues(
                plan.unreleased_titles,
                on_complete=lambda ok, error: self._on_start_unreleased_clarification_complete(
                    ok,
                    error,
                    plan,
                    preflight_elapsed_ms,
                ),
                should_abort=lambda: self._start_abort_requested,
            )
            return
        self._continue_start_product_preflight(plan, preflight_elapsed_ms)

    def _on_start_unreleased_clarification_complete(
        self,
        ok: bool,
        error: str,
        plan: ProductPreflightPlan,
        preflight_elapsed_ms: int,
    ) -> None:
        if self._start_abort_requested or not ok:
            self._pending_start_preflight = None
            self._set_start_running(False)
            signals: AppSignals = self._container.resolve(AppSignals)
            if self._start_abort_requested:
                signals.status_message.emit("START gestoppt", 2500)
            else:
                signals.status_message.emit("START wegen nicht gespeicherter Unreleased-Zuordnung gestoppt", 5000)
                logger.warning("START alias clarification stopped: %s", error)
            return
        self._continue_start_product_preflight(plan, preflight_elapsed_ms)

    def _stop_product_preflight_if_requested(self, signals: AppSignals) -> bool:
        if not self._start_abort_requested:
            return False
        self._pending_start_preflight = None
        self._set_start_running(False)
        signals.status_message.emit("START gestoppt", 2500)
        return True

    def _continue_start_product_preflight(
        self,
        plan: ProductPreflightPlan,
        preflight_elapsed_ms: int,
    ) -> None:
        signals: AppSignals = self._container.resolve(AppSignals)
        if self._stop_product_preflight_if_requested(signals):
            return
        dialog_started = time.perf_counter()
        decisions = self._run_product_preflight_dialogs(plan)
        logger.info(
            "START metric product_preflight_ms=%s product_dialog_ms=%s issues=%s selected_only=%s",
            preflight_elapsed_ms,
            int((time.perf_counter() - dialog_started) * 1000),
            len(plan.issues),
            self._start_selected_only,
        )
        if self._stop_product_preflight_if_requested(signals):
            return
        preflight = self._pending_start_preflight
        mode = self._start_selected_mode
        if preflight is None:
            self._set_start_running(False)
            QMessageBox.warning(self, "START", "START-Preflight ist nicht mehr verfuegbar.")
            return
        if self._start_exec_worker is not None and self._start_exec_worker.isRunning():
            self._btn_start.setEnabled(False)
            return

        self._set_start_running(True, allow_stop=True)
        signals.status_message.emit("START wird ausgefuehrt…", 2500)

        run_id = uuid4().hex

        def job() -> dict[str, object]:
            if not self._container.config.product_hub.inventory_master_enabled:
                return execute()
            settings = self._container.resolve(SettingKvRepository)
            # Serialize the second preflight through invoice release, including a retry on another PC.
            with settings.advisory_lock(START_LOCK):
                return execute()

        def execute() -> dict[str, object]:
            order_mail = None
            if preflight.order_mail_scope is not None:
                order_mail = self._container.resolve(OrderMailService)
                summaries = [*preflight.order_mail_scope, *(preflight.order_mail_resume_scope or ())]
                pending = order_mail.pending(summaries)
                for invoice_id, notices in pending.items():
                    selection = self._start_buyer_note_actions.get(invoice_id)
                    reviewed = {(mail.id, mail.revision) for mail in selection[0].order_mail} if selection else set()
                    if any((mail.id, mail.revision) not in reviewed for mail in notices):
                        raise RuntimeError("Seit der START-Prüfung wurde eine Kundenmail zugeordnet. Bitte START erneut starten.")
            draft_service: DraftInvoiceService = self._container.resolve(DraftInvoiceService)
            product_apply_started = time.perf_counter()
            apply_result = (
                draft_service.apply_missing_product_plan(plan, decisions)
                if plan.issues
                else ProductPreflightApplyResult()
            )
            logger.info(
                "START metric product_apply_ms=%s issues=%s created=%s skipped=%s warnings=%s",
                int((time.perf_counter() - product_apply_started) * 1000),
                len(plan.issues),
                len(apply_result.created_skus),
                len(apply_result.skipped_skus),
                len(apply_result.warnings),
            )
            inventory_service: InventoryService = self._container.resolve(InventoryService)
            print_report: StartExecutionReport | None = None
            hub_plan, output = self._hub_output(inventory_service, preflight, run_id)
            printed = output.printed
            pack_plan = replace(preflight, review_skus={**preflight.review_skus, **output.issues})
            release_plan = after_production(pack_plan, printed) if hub_plan else preflight
            if release_plan.deferred_stock_ids and not release_plan.invoice_requirements:
                return {
                    "run_id": run_id, "run_summaries": [],
                    "pack_rows": allocate_pack([], pack_plan, printed),
                    "batch": {"processed": 0, "failures": len(release_plan.deferred_stock_ids)},
                    "inventory_warning": "Druck oder Bestand prüfen. Belege bleiben offen.",
                    "product_apply": apply_result,
                }
            required_print_skus = {
                decision.sku for decision in preflight.decisions if decision.will_print
            }
            if (
                mode == StartMode.INVOICES_AND_PRINT
                and not self._start_include_product_print
                and required_print_skus
            ):
                return {
                    "batch": {
                        "processed": 0,
                        "failures": 1,
                        "successful": 0,
                        "full_mode": True,
                        "print_products": False,
                        "aborted": False,
                    },
                    "inventory_report": None,
                    "inventory_warning": (
                        "START wurde vor der Rechnungsfinalisierung gestoppt, weil Bestand "
                        "fehlt. Bitte unter PRINT-PRODUKTE drucken und START wiederholen: "
                        + ", ".join(sorted(required_print_skus))
                    ),
                    "product_apply": apply_result,
                }
            if (
                self._container.config.inventory.start_stock_booking_enabled
                and mode == StartMode.INVOICES_AND_PRINT
                and self._start_include_product_print
                and not hub_plan
            ):
                print_report = inventory_service.execute_start_workflow(
                    preflight,
                    StartMode.PRINT_ONLY,
                )
                missing_prints = required_print_skus.difference(print_report.printed_skus)
                if missing_prints:
                    return {
                        "batch": {
                            "processed": 0,
                            "failures": 1,
                            "successful": 0,
                            "full_mode": True,
                            "print_products": True,
                            "aborted": False,
                        },
                        "inventory_report": print_report,
                        "inventory_warning": (
                            "START wurde vor der Rechnungsfinalisierung gestoppt, weil "
                            "erforderlicher Notendruck fehlgeschlagen ist: "
                            + ", ".join(sorted(missing_prints))
                        ),
                        "product_apply": apply_result,
                    }
            invoice_service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            selected_ids = self._selected_start_ids(release_plan)
            batch_result = invoice_service.run_start_fullflow(
                full_mode=(mode == StartMode.INVOICES_AND_PRINT),
                print_products=self._start_include_product_print,
                should_abort=lambda: self._start_abort_requested,
                progress_callback=lambda message: signals.status_message.emit(message, 5000),
                invoice_ids=selected_ids,
                buyer_note_actions=dict(self._start_buyer_note_actions),
                reviewed_drafts=(
                    tuple(row for row in preflight.order_mail_scope if row.id not in release_plan.deferred_stock_ids)
                    if preflight.order_mail_scope is not None else None
                ),
                reviewed_resumes=preflight.order_mail_resume_scope,
                unavailable_print_roles=self._start_unavailable_print_roles,
            )
            inventory_report, inventory_warning = self._book_start_inventory(
                mode, preflight, inventory_service, invoice_service, batch_result, print_report,
            )
            successful_ids = set(_string_items(batch_result.get("successful_invoice_ids", [])))
            if order_mail is not None:
                reviewed_successes = successful_ids.union(_string_items(batch_result.get("successful_resume_ids", [])))
                reviewed_notices = {
                    (mail.id, mail.revision)
                    for invoice_id, (case, selection) in self._start_buyer_note_actions.items()
                    if invoice_id in reviewed_successes and selection.action != BUYER_NOTE_SKIP
                    for mail in case.order_mail
                }
                try:
                    order_mail.mark_reviewed(reviewed_notices)
                except Exception:
                    logger.warning("START customer mail review status could not be saved")
                    signals.status_message.emit("Mail-Prüfstatus konnte nicht gespeichert werden.", 6000)
            raw_run_summaries = batch_result.get("run_summaries", [])
            completed = batch_result.get("finalized_run_summaries", [])
            run_summaries = [
                summary for summary in (raw_run_summaries if isinstance(raw_run_summaries, list) else [])
                if isinstance(summary, InvoiceSummary) and str(summary.id) in successful_ids
            ]
            # A finalized invoice belongs to the original run even when a
            # subsequent printer or other fulfillment step failed. Recovery
            # invoices from earlier runs remain deliberately excluded.
            if isinstance(completed, list):
                run_summaries = list({str(row.id): row for row in [*run_summaries, *completed]
                                      if isinstance(row, InvoiceSummary)}.values())
            finalized_summaries: list[InvoiceSummary] = []
            for summary in run_summaries:
                try:
                    refreshed = invoice_service.load_invoice_summary_by_id(str(summary.id))
                except Exception as exc:  # noqa: BLE001 - retain the successful run row.
                    logger.warning("START history invoice refresh failed id=%s: %s", summary.id, exc)
                    refreshed = summary
                if summary.contact_name and not refreshed.contact_name:
                    refreshed = refreshed.model_copy(update={"contact_name": summary.contact_name})
                if summary.order_reference and not refreshed.order_reference:
                    refreshed = refreshed.model_copy(update={"order_reference": summary.order_reference})
                finalized_summaries.append(refreshed)
            run_summaries = finalized_summaries
            run_overview: OpenInvoiceOverview | None = None
            if run_summaries:
                try:
                    run_overview = resolve_open_invoice_overview(
                        run_summaries,
                        seq=0,
                        invoice_service=invoice_service,
                        wix_client=self._container.resolve(WixOrdersClient),
                        sku_filter=invoice_service.is_flagged_sku,
                    )
                except Exception:
                    logger.exception("START run overview could not be resolved")
            pack_rows, inventory_warning = self._pack_rows(
                invoice_service, run_summaries, pack_plan, printed, inventory_warning
            )
            return {
                "run_id": run_id,
                "pack_rows": pack_rows,
                "batch": batch_result,
                "run_overview": run_overview,
                "run_summaries": run_summaries,
                "inventory_report": inventory_report,
                "inventory_warning": inventory_warning,
                "product_apply": apply_result,
            }

        self._start_exec_worker = BackgroundWorker(job)
        self._start_exec_worker.signals.result.connect(self._on_start_executed)
        self._start_exec_worker.signals.error.connect(self._on_start_preflight_error)
        self._start_exec_worker.signals.finished.connect(lambda: self._set_start_running(False))
        self._start_exec_worker.start()

    def _pack_rows(
        self, invoice_service: InvoiceProcessingService, run_summaries: list[InvoiceSummary],
        preflight: StartPreflight, printed: dict[str, int], inventory_warning: str,
    ) -> tuple[list[dict[str, object]], str]:
        if not getattr(invoice_service, "invoice_inventory_enabled", False):
            return [], inventory_warning
        try:
            booking = self._container.resolve(InvoiceInventoryBookingService)
            booked = booking.booked_pack_rows([str(row.id) for row in run_summaries])
            return allocate_pack(booked, preflight, printed), inventory_warning
        except Exception:
            logger.exception("START: Packliste konnte nicht geladen werden")
            return [], "Packliste unvollständig. Buchungen prüfen."

    def _selected_start_ids(self, preflight: StartPreflight) -> list[str] | None:
        selected_ids = list(self._start_selected_invoice_ids) if self._start_selected_only else None
        if preflight.deferred_stock_ids and preflight.order_mail_scope is None:
            if selected_ids is None:
                selected_ids = list(preflight.invoice_requirements)
            else:
                selected_ids = [key for key in selected_ids if key not in preflight.deferred_stock_ids]
            if not selected_ids:
                raise ValueError("Keine versorgten Belege vorhanden")
        return selected_ids

    def _hub_output(
        self, inventory_service: InventoryService, preflight: StartPreflight, run_id: str
    ) -> tuple[bool, Production]:
        hub_plan = any(decision.article_kind for decision in preflight.decisions)
        output = Production()
        if hub_plan:
            output = produce_shortages(
                self._container, inventory_service, preflight, run_id,
                self._start_include_product_print, lambda: self._start_abort_requested,
            )
        return hub_plan, output

    def _book_start_inventory(
        self,
        mode: StartMode,
        preflight: StartPreflight,
        inventory_service: InventoryService,
        invoice_service: InvoiceProcessingService,
        batch_result: dict[str, object],
        print_report: StartExecutionReport | None,
    ) -> tuple[StartExecutionReport | None, str]:
        if mode != StartMode.INVOICES_AND_PRINT:
            return None, ""
        if not self._container.config.inventory.start_stock_booking_enabled:
            return None, "Bestandsbuchung ist derzeit deaktiviert."
        if preflight.missing_position_data:
            return None, "Inventar wurde nicht aktualisiert, weil kein Druckplan vorlag."
        finalized_ids = _string_items(batch_result.get("stock_consumed_invoice_ids", []))
        try:
            report = inventory_service.execute_start_invoice_consumption(
                preflight.invoice_requirements,
                finalized_ids,
                mirror_sales_to_hub=not invoice_service.invoice_inventory_enabled,
            )
        except Exception as exc:
            return None, f"START-Lagerbuchung fehlgeschlagen: {exc}"
        if print_report is None or report is None:
            return report, ""
        return StartExecutionReport(
            mode=report.mode,
            open_invoice_count=report.open_invoice_count,
            decisions_count=report.decisions_count,
            printed_skus=list(print_report.printed_skus),
            consumed_skus=list(report.consumed_skus),
            stock_updated=print_report.stock_updated or report.stock_updated,
            warnings=[*print_report.warnings, *report.warnings],
        ), ""

    def _run_product_preflight_dialogs(self, plan: ProductPreflightPlan) -> dict[str, ProductIssueDecision]:
        decisions: dict[str, ProductIssueDecision] = {}
        for issue in plan.issues:
            dialog = ProductPreflightDialog(issue, part_categories=plan.part_categories, parent=self)
            decision = dialog.show_dialog()
            if decision is None:
                decision = ProductIssueDecision(action="skip", draft=issue.draft)
            decisions[issue.sku] = decision
        return decisions

    def _on_start_executed(self, result: object) -> None:
        if not isinstance(result, dict):
            return
        self._pending_start_preflight = None
        batch: dict[str, object] = result
        batch_payload = result.get("batch")
        if isinstance(batch_payload, dict):
            batch = batch_payload
        inventory_report = result.get("inventory_report")
        inventory_warning = str(result.get("inventory_warning") or "")
        product_apply = result.get("product_apply")

        processed = _count_or_zero(batch.get("processed"))
        failures = _count_or_zero(batch.get("failures"))
        successful = (
            _count_or_zero(batch.get("successful"))
            if "successful" in batch else max(0, processed - failures)
        )
        blocked_mail_claim_ids = _string_items(batch.get("blocked_mail_claim_ids", []))
        changed_review_ids = _string_items(batch.get("changed_review_invoice_ids", []))
        full_mode = bool(batch.get("full_mode"))
        print_products = bool(batch.get("print_products"))
        aborted = bool(batch.get("aborted"))
        pending_license_ids = _string_items(batch.get("pending_digital_license_case_ids", []))
        deferred_ids = set(_string_items(batch.get("deferred_output_ids", [])))
        deferred_total = len(deferred_ids.union(_string_items(batch.get("resumed_deferred_output_ids", []))))
        mode_label = StartMode.INVOICES_AND_PRINT.value if full_mode else StartMode.INVOICES_ONLY.value

        signals: AppSignals = self._container.resolve(AppSignals)
        blocked_suffix = (
            f", ungeklärte Mails: {len(blocked_mail_claim_ids)}"
            if blocked_mail_claim_ids else ""
        )
        if aborted:
            signals.status_message.emit(
                f"START gestoppt: {successful}/{processed} Rechnungen verarbeitet, "
                f"Fehler: {failures}{blocked_suffix}",
                5000,
            )
        else:
            signals.status_message.emit(
                f"START ausgefuehrt: {processed} Rechnungen ({mode_label}), "
                f"Fehler: {failures}{blocked_suffix}",
                5000,
            )

        lines = [
            f"Modus: {mode_label}",
            f"Notendruck: {'ja' if print_products else 'nein'}",
            f"Verarbeitete Rechnungen: {processed}",
            f"Erfolgreich: {successful}",
            f"Fehler: {failures}",
        ]
        if blocked_mail_claim_ids:
            lines.append(
                "Ungeklärte Rechnungs-Mails: "
                + ", ".join(blocked_mail_claim_ids)
                + " (Postausgang prüfen und Claims manuell abgleichen)"
            )
        if changed_review_ids:
            lines.append(
                "Seit der Mail-Prüfung hinzugekommene oder geänderte Rechnungen wurden übersprungen. "
                "Bitte START für diese Rechnungen erneut ausführen (" + ", ".join(changed_review_ids) + ")."
            )
        if pending_license_ids:
            lines.append(f"Digitale Lieferungen offen: {len(pending_license_ids)}")
        if deferred_total:
            lines.append(f"Drucke nachholen: {deferred_total} Rechnung(en)")
        if aborted:
            lines.append("Laufstatus: manuell gestoppt")
        if isinstance(inventory_report, StartExecutionReport):
            lines.append(
                f"Inventar aktualisiert: {'ja' if inventory_report.stock_updated else 'nein'}"
            )
            lines.append(
                f"Inventar-Druckjobs: {len(inventory_report.printed_skus)}"
            )
            if inventory_report.warnings:
                lines.append("Inventar-/Druck-Hinweise:")
                lines.extend(f"- {warning}" for warning in inventory_report.warnings)
        elif inventory_warning:
            lines.append(inventory_warning)
        if isinstance(product_apply, ProductPreflightApplyResult):
            if product_apply.created_skus:
                lines.append(f"Neue sevDesk-Produkte: {', '.join(product_apply.created_skus)}")
            if product_apply.warnings:
                lines.append("Produkt-Hinweise:")
                lines.extend(f"- {warning}" for warning in product_apply.warnings)

        if self._rechnungen_view is not None:
            self._rechnungen_view.show_start_summary(lines)

        if self._start_include_product_print and not pending_license_ids:
            QMessageBox.information(
                self,
                "START abgeschlossen",
                "\n".join(lines),
            )

        if self._rechnungen_view is not None:
            run_summaries = result.get("run_summaries")
            if isinstance(run_summaries, list) and (run_summaries or result.get("pack_rows")):
                mode_label = "START SELECTED" if self._start_selected_only else "START"
                run_ids = {str(row.id) for row in run_summaries}
                self._rechnungen_view.mark_print_products_last_run(
                    run_id=str(result.get("run_id") or ""),
                    pack_rows=cast(list[dict[str, Any]], result.get("pack_rows") or []),
                    processed=len(run_summaries),
                    failures=len(run_ids.difference(_string_items(batch.get("successful_invoice_ids", [])))),
                    blocked_mail_claims=len(run_ids.intersection(blocked_mail_claim_ids)),
                    deferred_outputs=len(run_ids.intersection(deferred_ids)),
                    selected_only=self._start_selected_only,
                    mode_label=mode_label,
                    invoice_print_ids=[
                        invoice_id for invoice_id in _string_items(batch.get("invoice_print_ids", []))
                        if invoice_id in run_ids
                    ],
                    label_print_ids=[
                        invoice_id for invoice_id in _string_items(batch.get("label_print_ids", []))
                        if invoice_id in run_ids
                    ],
                    run_overview=result.get("run_overview"),
                    run_summaries=result.get("run_summaries"),
                    customer_names={
                        item.invoice_id: item.customer_name
                        for item in self._start_shipping_candidates
                    },
                    shipping_dates={
                        item.invoice_id: (
                            self._start_shipping_dates[0]
                            if item.lane == "at" else self._start_shipping_dates[1]
                        )
                        for item in self._start_shipping_candidates
                        if item.lane != "digital" and self._start_shipping_dates is not None
                    },
                )
            self._rechnungen_view._reload_first_page(preserve_print_tab=True)
        self._refresh_badges()
        if isinstance(result.get("run_summaries"), list) and result["run_summaries"]:
            self._persist_start_shipping_dates(result["run_summaries"])
        if pending_license_ids or not aborted:
            self._offer_digital_license_delivery(pending_license_ids, show_dialog=not aborted)

    def _persist_start_shipping_dates(self, run_summaries: list[InvoiceSummary]) -> None:
        if self._start_shipping_dates is None:
            return
        at_date, abroad_date = self._start_shipping_dates
        current = {str(row.id): row for row in run_summaries}
        updates: dict[str, dict[str, str]] = {}
        for row in self._start_shipping_candidates:
            if row.invoice_id not in current or row.lane == "digital":
                continue
            updates[row.invoice_id] = {
                "invoice_date": str(current[row.invoice_id].invoice_date or row.invoice_date),
                "customer_name": row.customer_name,
                "order_reference": row.order_reference,
                "lane": row.lane,
                "eu_ch": "1" if row.eu_ch else "0",
                "plc": "1" if row.plc else "0",
                "planned_date": at_date if row.lane == "at" else abroad_date,
                "at_planned_date": at_date,
            }
        # An unsent foreign shipment remains visible and is rescheduled when
        # the next run also cannot make up a batch of three.
        for pending in self._start_shipping_pending:
            invoice_id = str(pending.get("invoice_id") or "").strip()
            if invoice_id and invoice_id not in current:
                updates[invoice_id] = {"planned_date": abroad_date}
        if not updates:
            return

        def job() -> dict[str, dict[str, str]]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            service.update_shipping_dates(updates)
            return service.read_shipping_dates()

        worker = BackgroundWorker(job)
        self._shipping_save_worker = worker
        worker.signals.result.connect(
            lambda ledger: self._rechnungen_view._apply_history_shipping_dates(ledger)
            if self._rechnungen_view is not None else None
        )
        worker.signals.error.connect(lambda exc: QMessageBox.warning(
            self, "Versanddatum", f"Versandplanung konnte nicht gespeichert werden:\n{exc}"
        ))
        worker.signals.finished.connect(lambda: setattr(self, "_shipping_save_worker", None))
        worker.start()

    def _offer_digital_license_delivery(self, invoice_ids: list[str], *, show_dialog: bool = True) -> None:
        """Persist exact START cases, then open the queue directly."""
        if self._digital_license_offer_worker is not None and self._digital_license_offer_worker.isRunning():
            return

        def job() -> list[DigitalLicenseCase]:
            service: DigitalLicenseService = self._container.resolve(DigitalLicenseService)
            candidates = service.reconcile_candidates(invoice_ids=invoice_ids) if invoice_ids else []
            if not show_dialog:
                return []
            count = service.open_count()
            if not candidates and count == 0:
                return []
            if count == len(candidates) and candidates and not any(case.blocked_reason for case in candidates):
                return candidates
            # Include deferred cases and saved drafts, even with no new orders.
            open_cases = service.list_open_cases()
            by_id = {case.invoice_id: case for case in open_cases}
            for case in candidates:
                by_id.setdefault(case.invoice_id, case)
            return sorted(by_id.values(), key=lambda case: case.invoice_id not in invoice_ids)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_digital_license_candidates_ready)
        worker.signals.error.connect(self._on_digital_license_error)
        worker.signals.finished.connect(lambda: setattr(self, "_digital_license_offer_worker", None))
        self._digital_license_offer_worker = worker
        worker.start()

    def _on_digital_license_error(self, exc: Exception) -> None:
        logger.warning("Digital-license reconcile failed: %s", exc)
        if not self._shutdown_requested:
            QMessageBox.warning(self, "Digitale Lieferung",
                                "Digitale Lieferungen konnten nicht geladen werden:\n" + str(exc))

    def _on_digital_license_candidates_ready(self, payload: object) -> None:
        if self._shutdown_requested:
            return
        cases = (
            [case for case in payload if isinstance(case, DigitalLicenseCase)]
            if isinstance(payload, list)
            else []
        )
        if cases and self._rechnungen_view is not None:
            self._rechnungen_view.open_digital_licenses_dialog(initial_cases=cases)
        self._refresh_badges()

    def _on_start_preflight_error(self, exc: Exception) -> None:
        self._close_start_shipping_dialog()
        self._set_start_running(False)
        logger.error("Preflight failed: %s", exc)
        self._pending_start_preflight = None
        QMessageBox.warning(
            self,
            "Fehler",
            f"Pre-Flight konnte nicht erstellt werden:\n\n{exc}",
        )

    def _set_start_running(self, running: bool, *, allow_stop: bool = True) -> None:
        self._btn_start.setEnabled(not running)
        self._btn_start.setText("START..." if running else self._start_button_idle_text)
        self._btn_stop.setEnabled(bool(running and allow_stop))
        if self._rechnungen_view is not None:
            self._rechnungen_view.set_start_workflow_running(
                running,
                product_print=bool(running and self._start_include_product_print),
            )

    def _on_start_stop_clicked(self) -> None:
        running = any(
            worker is not None and worker.isRunning()
            for worker in (
                self._start_worker,
                self._start_product_worker,
                self._start_exec_worker,
            )
        )
        if not running and not self._btn_start.isEnabled():
            running = True
        if not running:
            return
        self._start_abort_requested = True
        self._btn_stop.setEnabled(False)
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit("STOP angefordert – aktueller Datensatz wird noch beendet…", 4000)

    def _on_reprints_clicked(self) -> None:
        """Trigger reprint preflight job for stock-up workflow."""
        if self._reprint_worker is not None and self._reprint_worker.isRunning():
            return

        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit("Nachdrucke Pre-Flight wird erstellt…", 2500)

        def job() -> ReprintPreflight:
            inventory_service: InventoryService = self._container.resolve(InventoryService)
            requirements = inventory_service.load_pending_requirements()
            return inventory_service.build_reprint_preflight(requirements)

        self._reprint_worker = BackgroundWorker(job)
        self._reprint_worker.signals.result.connect(self._on_reprint_preflight_ready)
        self._reprint_worker.signals.error.connect(self._on_reprint_error)
        self._reprint_worker.start()

    def _on_reprint_preflight_ready(self, result: object) -> None:
        """Show reprint preview dialog after preflight job completes."""
        if not isinstance(result, ReprintPreflight):
            return

        dlg = ReprintPreviewDialog(result, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        if self._reprint_exec_worker is not None and self._reprint_exec_worker.isRunning():
            return

        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit("Nachdrucke werden ausgefuehrt…", 2500)

        def job() -> object:
            inventory_service: InventoryService = self._container.resolve(InventoryService)
            return inventory_service.execute_reprint_workflow(result)

        self._reprint_exec_worker = BackgroundWorker(job)
        self._reprint_exec_worker.signals.result.connect(self._on_reprint_executed)
        self._reprint_exec_worker.signals.error.connect(self._on_reprint_error)
        self._reprint_exec_worker.start()

    def _on_reprint_executed(self, result: object) -> None:
        """Show reprint execution summary and refresh UI."""
        if not isinstance(result, ReprintExecutionReport):
            return

        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit(
            f"Nachdrucke ausgefuehrt: {result.decisions_count} Positionen geprüft, "
            f"{len(result.printed_skus)} SKUs zum Druck gegeben",
            5000,
        )

        QMessageBox.information(
            self,
            "Nachdrucke abgeschlossen",
            (
                f"Positionen geprüft: {result.decisions_count}\n"
                f"Druckjobs: {len(result.printed_skus)}\n"
                f"SKU: {', '.join(result.printed_skus) if result.printed_skus else 'keine'}\n"
                f"Bestand aktualisiert: {result.stock_updated}"
                + (
                    "\n\nHinweise:\n" + "\n".join(f"- {warning}" for warning in result.warnings)
                    if result.warnings
                    else ""
                )
            ),
        )

        self._refresh_badges()

    def _on_reprint_error(self, exc: Exception) -> None:
        """Handle reprint workflow errors."""
        logger.error("Reprint workflow failed: %s", exc)
        QMessageBox.warning(
            self,
            "Fehler",
            f"Nachdrucke-Workflow konnte nicht ausgefuehrt werden:\n\n{exc}",
        )
