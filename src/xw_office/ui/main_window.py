"""Main application window with sidebar navigation and lazy module loading."""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QWidget,
)

from xw_office.core.signals import AppSignals
from xw_office.core.types import ModuleKey
from xw_office.core.worker import BackgroundWorker
from xw_office.services.background_jobs import BackgroundJobManager
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.plc.service import PlcShipmentService
from xw_office.services.printer_status.service import PrinterStatusService, PrinterStatusSnapshot
from xw_office.services.wix.client import WixOrdersClient
from xw_office.services.wix.product_details_client import WixProductDetailsClient
from xw_office.core.performance_metrics import performance_metrics
from xw_office.ui.performance import EventLoopGap, EventLoopWatchdog
from xw_office.ui.sidebar import SIDEBAR_ENTRIES, Sidebar
from xw_office.ui.status_bar import OfficeStatusBar
from xw_office.ui.theme import apply_app_theme
from xw_office.ui.widgets.actions import ActionButton
from xw_office.ui.widgets.semantic_text import set_text_role

if TYPE_CHECKING:
    from xw_office.core.container import Container

logger = logging.getLogger(__name__)

_SHUTDOWN_POLL_INTERVAL_MS = 75
_PRINTER_STATUS_REFRESH_INTERVAL_MS = 60_000


class MainWindow(QMainWindow):
    """XeisWorks Office main window: sidebar + content area."""

    def __init__(self, container: Container) -> None:
        super().__init__()
        self._container = container
        self._pages: dict[str, QWidget] = {}
        self._page_factories: dict[str, Callable[[], QWidget]] = {}
        self._loading_pages: set[str] = set()
        self._failed_pages: set[str] = set()
        self._startup_preload_worker: BackgroundWorker | None = None
        self._printer_status_worker: BackgroundWorker | None = None
        self._shutdown_in_progress = False
        self._shutdown_finished = False
        self._last_shutdown_log = 0.0
        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setSingleShot(True)
        self._shutdown_timer.timeout.connect(self._continue_background_shutdown)
        self._printer_status_timer = QTimer(self)
        self._printer_status_timer.setInterval(_PRINTER_STATUS_REFRESH_INTERVAL_MS)
        self._printer_status_timer.timeout.connect(self._refresh_printer_status_async)
        self._eventloop_watchdog = EventLoopWatchdog(
            self,
            context_provider=self._active_print_job_context,
        )
        self._setup_window()
        self._build_ui()
        self._connect_signals()
        self._open_initial_module()
        self._apply_printer_status()
        self._refresh_printer_status_async()
        self._printer_status_timer.start()
        self._eventloop_watchdog.start()

    def performance_snapshot(self) -> list[EventLoopGap]:
        """Return recent event-loop gaps for diagnostics/tests."""
        return self._eventloop_watchdog.snapshot()

    def performance_metrics_snapshot(self) -> dict[str, object]:
        """Return request/cache counters and named timings for support analysis."""
        return performance_metrics.snapshot()

    def _active_print_job_context(self) -> str | None:
        queue = self._container.get_if_resolved(PrintQueueService)
        return queue.active_job_context() if queue is not None else None

    def _setup_window(self) -> None:
        cfg = self._container.config.app.window
        self.setWindowTitle(self._container.config.app.name)
        self.resize(cfg.width, cfg.height)
        self.setMinimumSize(1024, 700)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._sidebar = Sidebar(self._container)
        self._sidebar.module_selected.connect(self._navigate_to)
        layout.addWidget(self._sidebar)

        self._stack = QStackedWidget()
        layout.addWidget(self._stack, stretch=1)

        self._status_bar = OfficeStatusBar()
        self.setStatusBar(self._status_bar)
        self._status_bar.showMessage("Bereit", 5000)

        from xw_office.ui.home_view import HomeView

        self._register_page(ModuleKey.HOME, HomeView(self._container))
        self._register_lazy_pages()
        self._stack.setCurrentWidget(self._pages[ModuleKey.HOME.value])

    def _connect_signals(self) -> None:
        signals = self._container.resolve(AppSignals)
        signals.navigate_to_module.connect(self._navigate_to)
        signals.show_home.connect(lambda: self._navigate_to(ModuleKey.HOME.value))
        signals.status_message.connect(self._status_bar.showMessage)
        signals.theme_changed.connect(self._apply_theme)
        print_queue = self._container.resolve(PrintQueueService)
        print_queue.job_queued.connect(self._on_print_job_queued)
        print_queue.job_started.connect(self._on_print_job_started)
        print_queue.job_finished.connect(self._on_print_job_finished)
        print_queue.job_failed.connect(self._on_print_job_failed)

    def _on_print_job_queued(self, job: object) -> None:
        printer = str(getattr(job, "printer_name", "") or "Drucker")
        self._status_bar.showMessage(f"Druckauftrag eingereiht: {printer}", 5000)
        self._container.resolve(AppSignals).print_job_queued.emit(str(getattr(job, "id", "")))

    def _on_print_job_started(self, job: object) -> None:
        printer = str(getattr(job, "printer_name", "") or "Drucker")
        self._status_bar.showMessage(f"Druckauftrag wird uebergeben: {printer}", 0)

    def _on_print_job_finished(self, result: object) -> None:
        if self._shutdown_in_progress:
            return
        printer = str(getattr(result, "printer_name", "") or "Drucker")
        job_id = str(getattr(result, "job_id", "") or "")
        self._status_bar.showMessage(f"Druckauftrag vom Windows-Spooler bestaetigt: {printer}", 8000)
        self._container.resolve(AppSignals).print_job_completed.emit(job_id)
        if job_id and (self._container.config.database_url or "").strip():
            jobs = self._container.resolve(BackgroundJobManager)
            jobs.submit_callable(
                queue="database",
                priority=10,
                key=f"plc-print-success:{job_id}",
                fn=lambda _token: self._container.resolve(PlcShipmentService).mark_printed_by_job_id(
                    job_id
                ),
                on_error=lambda exc: logger.warning(
                    "PLC print success could not be persisted job_id=%s: %s", job_id, exc
                ),
                owner=self,
                replace="coalesce_pending",
            )

    def _on_print_job_failed(self, result: object) -> None:
        if self._shutdown_in_progress:
            return
        printer = str(getattr(result, "printer_name", "") or "Drucker")
        message = str(getattr(result, "message", "") or "Unbekannter Druckfehler")
        self._status_bar.showMessage(f"Druck fehlgeschlagen: {printer}", 12000)
        QMessageBox.critical(
            self,
            "Druck fehlgeschlagen",
            f"Der Auftrag fuer '{printer}' wurde nicht bestaetigt.\n\n{message}",
        )

    def _open_initial_module(self) -> None:
        signals = self._container.resolve(AppSignals)
        # Keep first paint responsive, then preload Rechnungen in background.
        signals.navigate_to_module.emit(ModuleKey.HOME.value)
        self._start_startup_preload()

    def _start_startup_preload(self) -> None:
        if self._startup_preload_worker is not None and self._startup_preload_worker.isRunning():
            return

        def job() -> tuple[int, int]:
            from xw_office.services.secrets.service import SecretService
            from xw_office.services.invoice_processing.service import InvoiceProcessingService

            worker.raise_if_cancelled()
            secret_service = self._container.resolve(SecretService)
            preload_secrets = getattr(secret_service, "preload", None)
            if callable(preload_secrets):
                preload_secrets()
            worker.raise_if_cancelled()
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            warm = getattr(service, "warm_startup_batches", None)
            if callable(warm):
                result = warm(draft_limit=5, open_limit=5, check_cancelled=worker.raise_if_cancelled)
                if (
                    isinstance(result, tuple)
                    and len(result) == 2
                    and type(result[0]) is int
                    and type(result[1]) is int
                ):
                    return result[0], result[1]
            return (0, 0)

        worker = BackgroundWorker(job)
        self._startup_preload_worker = worker
        self._startup_preload_worker.signals.result.connect(self._on_startup_preload_result)
        self._startup_preload_worker.signals.error.connect(self._on_startup_preload_error)
        self._startup_preload_worker.signals.finished.connect(lambda: setattr(self, "_startup_preload_worker", None))
        self._startup_preload_worker.start()

    def _on_startup_preload_result(self, payload: object) -> None:
        if (
            not isinstance(payload, tuple)
            or len(payload) != 2
            or type(payload[0]) is not int
            or type(payload[1]) is not int
        ):
            return
        draft_count = max(0, payload[0])
        open_count = max(0, payload[1])
        self._status_bar.showMessage(
            f"Rechnungen vorab geladen: {draft_count} Entwuerfe, {open_count} offen",
            4000,
        )

    def _on_startup_preload_error(self, exc: Exception) -> None:
        logger.debug("Startup invoice preload skipped/failed: %s", exc)

    def _apply_theme(self, theme_name: str) -> None:
        try:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if isinstance(app, QApplication):
                apply_app_theme(app, theme_name)
                logger.info("Theme switched to %s", theme_name)
        except Exception as exc:
            logger.warning("Theme switch failed: %s", exc)

    def _apply_printer_status(self) -> None:
        service: PrinterStatusService = self._container.resolve(PrinterStatusService)
        self._apply_printer_status_snapshot(service.snapshot())

    def _apply_printer_status_snapshot(self, snapshot: PrinterStatusSnapshot) -> None:
        self._status_bar.set_printer_status(snapshot.color, snapshot.tooltip)
        signals = self._container.resolve(AppSignals)
        signals.printer_status_changed.emit(snapshot.printing_allowed)

    def _refresh_printer_status_async(self) -> None:
        if self._shutdown_in_progress:
            return
        if self._printer_status_worker is not None and self._printer_status_worker.isRunning():
            return

        def job() -> PrinterStatusSnapshot:
            service: PrinterStatusService = self._container.resolve(PrinterStatusService)
            return service.refresh(force=True)

        self._printer_status_worker = BackgroundWorker(job)
        self._printer_status_worker.signals.result.connect(self._on_printer_status_result)
        self._printer_status_worker.signals.error.connect(self._on_printer_status_error)
        self._printer_status_worker.signals.finished.connect(lambda: setattr(self, "_printer_status_worker", None))
        self._printer_status_worker.start()

    def _on_printer_status_result(self, payload: object) -> None:
        if isinstance(payload, PrinterStatusSnapshot):
            self._apply_printer_status_snapshot(payload)

    def _on_printer_status_error(self, exc: Exception) -> None:
        logger.debug("Printer status refresh failed: %s", exc)

    def _register_page(self, key: str | ModuleKey, widget: QWidget) -> None:
        key_str = key.value if isinstance(key, ModuleKey) else key
        self._pages[key_str] = widget
        self._stack.addWidget(widget)

    def _register_page_factory(self, key: str | ModuleKey, factory: Callable[[], QWidget]) -> None:
        key_str = key.value if isinstance(key, ModuleKey) else key
        self._page_factories[key_str] = factory

    def _register_lazy_pages(self) -> None:
        self._register_page_factory(ModuleKey.RECHNUNGEN, self._build_rechnungen_page)
        self._register_page_factory(ModuleKey.GUTSCHEINE, self._build_gutscheine_page)
        self._register_page_factory(ModuleKey.MOLLIE, self._build_mollie_page)
        self._register_page_factory(ModuleKey.PRODUCTS, self._build_products_page)
        self._register_page_factory(ModuleKey.CRM, self._build_crm_page)
        self._register_page_factory(ModuleKey.TAXES, self._build_taxes_page)
        self._register_page_factory(ModuleKey.EXPENSE_REVIEW, self._build_expense_review_page)
        self._register_page_factory(ModuleKey.CLEARING, self._build_clearing_page)
        self._register_page_factory(ModuleKey.STATISTICS, self._build_statistics_page)
        self._register_page_factory(ModuleKey.CALCULATION, self._build_calculation_page)
        self._register_page_factory(ModuleKey.LAYOUT, self._build_layout_page)
        self._register_page_factory(ModuleKey.WUEDARAMUSI, self._build_wuedaramusi_page)
        self._register_page_factory(ModuleKey.MARKETING, self._build_marketing_page)
        self._register_page_factory(ModuleKey.NOTATION, self._build_notation_page)
        self._register_page_factory(ModuleKey.XW_COPILOT, self._build_xw_copilot_page)
        self._register_page_factory(ModuleKey.SETTINGS, self._build_settings_page)

    def _navigate_to(self, module_key: str) -> None:
        if self._shutdown_in_progress:
            return
        if module_key in self._page_factories and module_key not in self._pages:
            placeholder = self._create_placeholder(module_key)
            self._register_page(module_key, placeholder)
            self._stack.setCurrentWidget(placeholder)
            self._build_page_async(module_key, placeholder)
            logger.debug("Navigated to %s (placeholder)", module_key)
            return
        if module_key in self._pages:
            self._stack.setCurrentWidget(self._pages[module_key])
            logger.debug("Navigated to %s", module_key)
            return

        placeholder = self._create_placeholder(module_key)
        self._register_page(module_key, placeholder)
        self._stack.setCurrentWidget(placeholder)

    def _build_page_async(self, module_key: str, placeholder: QWidget) -> None:
        if module_key in self._loading_pages:
            return
        factory = self._page_factories.get(module_key)
        if factory is None:
            return
        self._loading_pages.add(module_key)
        self._failed_pages.discard(module_key)
        self._set_placeholder_state(placeholder, module_key, failed=False)

        def materialize() -> None:
            try:
                if self._shutdown_in_progress:
                    return
                widget = factory()
                self._pages[module_key] = widget
                self._stack.addWidget(widget)
                if self._stack.currentWidget() is placeholder:
                    self._stack.setCurrentWidget(widget)
                self._stack.removeWidget(placeholder)
                placeholder.deleteLater()
            except Exception:
                logger.exception("Failed to build module page: %s", module_key)
                self._failed_pages.add(module_key)
                self._set_placeholder_state(placeholder, module_key, failed=True)
            finally:
                self._loading_pages.discard(module_key)

        QTimer.singleShot(0, materialize)

    def page(self, module_key: str | ModuleKey) -> QWidget | None:
        """Return a materialized page, excluding temporary loading shells."""
        key = module_key.value if isinstance(module_key, ModuleKey) else module_key
        if key in self._loading_pages or key in self._failed_pages:
            return None
        return self._pages.get(key)

    def _create_placeholder(self, module_key: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label = QLabel()
        label.setObjectName("moduleLoadStatus")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        label.setStyleSheet("font-size: 16px;")
        layout.addWidget(label)
        retry = ActionButton("Erneut versuchen", "refresh", role="primary")
        retry.setObjectName("moduleLoadRetry")
        retry.clicked.connect(lambda: self._build_page_async(module_key, page))
        layout.addWidget(retry, alignment=Qt.AlignmentFlag.AlignHCenter)
        retry.hide()
        self._set_placeholder_state(page, module_key, failed=False)
        return page

    def _set_placeholder_state(self, page: QWidget, module_key: str, *, failed: bool) -> None:
        label = page.findChild(QLabel, "moduleLoadStatus")
        retry = page.findChild(ActionButton, "moduleLoadRetry")
        module_label = next((entry.label for entry in SIDEBAR_ENTRIES if entry.key.value == module_key),
                            {ModuleKey.SETTINGS.value: "Einstellungen", ModuleKey.MOLLIE.value: "Mollie"}.get(module_key, module_key))
        if label is not None:
            if failed:
                label.setText(f"Modul „{module_label}“ konnte nicht geladen werden.")
                set_text_role(label, "danger")
            else:
                label.setText(f"Modul „{module_label}“ wird geladen...")
                set_text_role(label, "muted")
        if retry is not None:
            retry.setVisible(failed)

    def _build_rechnungen_page(self) -> QWidget:
        from xw_office.ui.modules.rechnungen.tagesgeschaeft_view import TagesgeschaeftView

        return TagesgeschaeftView(self._container)

    def _build_gutscheine_page(self) -> QWidget:
        from xw_office.ui.modules.gutscheine.view import GutscheineView

        return GutscheineView(self._container)

    def _build_mollie_page(self) -> QWidget:
        from xw_office.ui.modules.mollie.view import MollieView

        return MollieView(self._container)

    def _build_products_page(self) -> QWidget:
        hub = self._container.config.product_hub
        if hub.catalog_read_enabled and hub.desktop_api_url.strip():
            from xw_office.ui.modules.products.hub_launcher import ProductHubLauncherView
            from xw_office.services.product_hub.desktop_client import ProductHubDesktopClient

            client = ProductHubDesktopClient(base_url=hub.desktop_api_url, token=hub.desktop_api_token) if hub.desktop_api_token.strip() else None
            return ProductHubLauncherView(hub_base_url=hub.desktop_api_url, hub_client=client)
        from xw_office.ui.modules.products.view import ProductsView

        return ProductsView(self._container)

    def _build_crm_page(self) -> QWidget:
        from xw_office.ui.modules.crm.view import CrmView

        return CrmView(self._container)

    def _build_taxes_page(self) -> QWidget:
        from xw_office.ui.modules.taxes.view import TaxesView

        return TaxesView(self._container)

    def _build_expense_review_page(self) -> QWidget:
        from xw_office.ui.modules.expense_review.view import ExpenseReviewView

        return ExpenseReviewView(self._container)

    def _build_clearing_page(self) -> QWidget:
        from xw_office.ui.modules.payment_clearing.view import PaymentClearingView

        return PaymentClearingView(self._container)

    def _build_statistics_page(self) -> QWidget:
        from xw_office.ui.modules.statistics.view import StatisticsView

        return StatisticsView(self._container)

    def _build_calculation_page(self) -> QWidget:
        from xw_office.ui.modules.calculation.view import CalculationView

        return CalculationView(self._container)

    def _build_layout_page(self) -> QWidget:
        from xw_office.ui.modules.layout.view import LayoutView

        return LayoutView(self._container)

    def _build_wuedaramusi_page(self) -> QWidget:
        from xw_office.ui.modules.wuedaramusi.view import WuedaraMusiView

        return WuedaraMusiView(self._container)

    def _build_marketing_page(self) -> QWidget:
        from xw_office.ui.modules.marketing.view import MarketingView

        return MarketingView(self._container)

    def _build_notation_page(self) -> QWidget:
        from xw_office.ui.modules.notation.view import NotationView

        return NotationView(self._container)

    def _build_xw_copilot_page(self) -> QWidget:
        from xw_office.ui.modules.xw_copilot.view import XWCopilotView

        return XWCopilotView(self._container)

    def _build_settings_page(self) -> QWidget:
        from xw_office.ui.modules.settings.view import SettingsView

        return SettingsView(self._container)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._shutdown_finished:
            super().closeEvent(event)
            return

        self._begin_background_shutdown()
        # A Python QThread cannot be stopped safely in the middle of arbitrary
        # work.  Keep the event loop alive while the cancellation request drains
        # the workers. Keep the shutdown state visible until the lock is freed.
        event.ignore()

    def _begin_background_shutdown(self) -> None:
        if self._shutdown_in_progress:
            return
        self._shutdown_in_progress = True
        logger.info("Application shutdown requested; cancelling background work")
        self._eventloop_watchdog.stop()
        BackgroundWorker.cancel_running()
        background_jobs = self._container.get_if_resolved(BackgroundJobManager)
        if background_jobs is not None:
            background_jobs.shutdown(0)
        self._printer_status_timer.stop()

        for widget in self._pages.values():
            request_shutdown = getattr(widget, "request_shutdown", None)
            if callable(request_shutdown):
                request_shutdown()

        for worker in (self._startup_preload_worker, self._printer_status_worker):
            if worker is not None and worker.isRunning():
                worker.cancel()

        # Hide the active page (stopping its visibility-based refresh timers),
        # not the application. An invisible process looks like a failed restart.
        self._sidebar.setEnabled(False)
        shutdown_page = QLabel(
            "Office wird beendet ...\n\n"
            "Laufende Hintergrundarbeiten werden gestoppt.\n"
            "Bitte warten, bis sich dieses Fenster automatisch schließt."
        )
        shutdown_page.setObjectName("shutdownStatus")
        shutdown_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        shutdown_page.setWordWrap(True)
        shutdown_page.setStyleSheet("font-size: 18px; padding: 24px;")
        self._stack.addWidget(shutdown_page)
        self._stack.setCurrentWidget(shutdown_page)
        self._status_bar.showMessage("Office wird beendet ...")
        self._shutdown_timer.start(0)

    def _continue_background_shutdown(self) -> None:
        if not self._shutdown_in_progress:
            return

        BackgroundWorker.cancel_running()
        background_jobs = self._container.get_if_resolved(BackgroundJobManager)
        background_jobs_stopped = background_jobs is None or background_jobs.shutdown(0)
        print_queue = self._container.get_if_resolved(PrintQueueService)
        print_queue_stopped = print_queue is None or print_queue.shutdown(0)
        window_workers_stopped = all(
            worker is None or not worker.isRunning()
            for worker in (self._startup_preload_worker, self._printer_status_worker)
        )
        pages_stopped = True
        for widget in self._pages.values():
            shutdown_complete = getattr(widget, "shutdown_complete", None)
            if callable(shutdown_complete) and not bool(shutdown_complete()):
                pages_stopped = False
                break
        all_workers_stopped = not BackgroundWorker.has_running_workers()
        if not all((background_jobs_stopped, print_queue_stopped, window_workers_stopped,
                    pages_stopped, all_workers_stopped)):
            now = time.monotonic()
            if now - self._last_shutdown_log >= 5:
                logger.info(
                    "Shutdown waiting: jobs=%s printing=%s pages=%s workers=%s",
                    not background_jobs_stopped, not print_queue_stopped, not pages_stopped,
                    ", ".join(BackgroundWorker.running_worker_names()),
                )
                self._last_shutdown_log = now
            self._shutdown_timer.start(_SHUTDOWN_POLL_INTERVAL_MS)
            return

        for service_type in (WixOrdersClient, WixProductDetailsClient):
            service = self._container.get_if_resolved(service_type)
            close = getattr(service, "close", None)
            if callable(close):
                close()
        self._shutdown_finished = True
        logger.info("All background work stopped; closing application window")
        self.close()
        # quit() is a request that QApplication can reject (e.g. another
        # top-level window vetoes QEvent.Quit). We have drained every managed
        # operation and closed the window; end the event loop explicitly.
        QCoreApplication.exit(0)
