"""Dialog for external paid digital order fulfillment."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton, style_dialog_buttons

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QAbstractItemView,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from xw_office.core.container import Container
from xw_office.core.onedrive_paths import resolve_account_path
from xw_office.ui.modules.layout.sample_page_preview import SamplePagePreview
from xw_office.core.worker import BackgroundWorker
from xw_office.services.digital_licenses import (
    DigitalLicenseCase,
    DigitalLicenseLine,
    DigitalLicenseService,
)
from xw_office.services.wix.client import WixOrdersClient


class DigitalLicensesDialog(QDialog):
    """Paid digital sheet-music license fulfillment queue."""

    def __init__(self, container: Container, parent: QWidget | None = None, *,
                 initial_cases: list[DigitalLicenseCase] | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._initial_cases = initial_cases
        self._auto_prepare = initial_cases is not None
        self._open_case_count = len(initial_cases or [])
        self._service: DigitalLicenseService | None = None
        self._cases: list[DigitalLicenseCase] = []
        self._load_worker: BackgroundWorker | None = None
        self._action_worker: BackgroundWorker | None = None
        self._prepared_files: dict[str, list[Path]] = {}
        self._previewed: dict[str, set[int]] = {}
        self._draft_worker: BackgroundWorker | None = None
        self._license_preparing = False
        self._prepare_after_mapping = False
        self._closing = False
        self._loading = True
        self._build_ui()
        QTimer.singleShot(0, self._load_cases)

    def reject(self) -> None:
        if self._has_active_write():
            return
        self._closing = True
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._has_active_write():
            event.ignore()
            return
        self._closing = True
        super().closeEvent(event)

    def _has_active_write(self) -> bool:
        return self._license_preparing or (
            self._action_worker is not None and self._action_worker.isRunning()
        )

    def _build_ui(self) -> None:
        self.setWindowTitle("Digitale Lieferung")
        self.setMinimumSize(850, 620)
        self.resize(1120, 700)

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self._status = QLabel("Digitale Bestellungen werden geladen …")
        self._status.setWordWrap(True)
        top.addWidget(self._status, stretch=1)
        self._btn_refresh = ActionButton("Aktualisieren", "refresh")
        self._btn_refresh.clicked.connect(self._load_cases)
        top.addWidget(self._btn_refresh)
        root.addLayout(top)

        splitter = QSplitter()
        left = QWidget()
        left_lay = QVBoxLayout(left)
        self._list = QListWidget()
        self._list.currentRowChanged.connect(self._on_case_selection_changed)
        left_lay.addWidget(QLabel("Offene Bestellungen"))
        self._list.setWordWrap(True)
        self._list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        left_lay.addWidget(self._list)
        splitter.addWidget(left)

        right = QWidget()
        right_lay = QVBoxLayout(right)
        self._meta = QLabel("Keine Bestellung ausgewählt")
        self._meta.setWordWrap(True)
        right_lay.addWidget(self._meta)
        self._details = QListWidget()
        self._details.setWordWrap(True)
        self._details.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._details.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._details.setMaximumHeight(145)
        self._details.setMinimumHeight(96)
        self._details.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._details.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._details.currentRowChanged.connect(self._show_selected_pdf)
        right_lay.addWidget(self._details)
        self._preview = SamplePagePreview(
            show_selection_actions=False,
            empty_text="Für die ausgewählte Position ist keine PDF-Vorschau verfügbar.",
            minimum_view_height=200,
        )
        right_lay.addWidget(self._preview, stretch=1)

        row = QHBoxLayout()
        self._btn_pick_missing = ActionButton("PDF zuordnen", "file")
        self._btn_pick_missing.clicked.connect(self._pick_missing_pdf)
        row.addWidget(self._btn_pick_missing)
        self._btn_prepare = ActionButton("PDFs prüfen", "eye")
        self._btn_prepare.clicked.connect(self._prepare_selected)
        row.addWidget(self._btn_prepare, stretch=1)
        right_lay.addLayout(row)
        self._btn_done = ActionButton("Versand bestätigen · Wix abschließen", "check")
        self._btn_done.clicked.connect(self._mark_selected_done)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        style_dialog_buttons(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Später / Schließen")
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        self._btn_open_wix = ActionButton("Wix-Bestellung öffnen", "wix")
        self._btn_open_wix.clicked.connect(self._open_selected_wix_order)
        footer.addWidget(self._btn_open_wix)
        footer.addStretch(1)
        footer.addWidget(self._btn_done)
        footer.addWidget(buttons)
        root.addLayout(footer)
        self._show_selected_case(-1)

    def open_count(self) -> int:
        return self._open_case_count

    def _load_cases(self) -> None:
        if self._load_worker is not None and self._load_worker.isRunning():
            return
        self._loading = True
        self._btn_refresh.setEnabled(False)
        self._show_selected_case(self._list.currentRow())
        self._status.setText("Lade externe Bestellungen...")
        container = self._container
        current_service = self._service
        initial_cases = self._initial_cases
        self._initial_cases = None

        def job() -> tuple[DigitalLicenseService, list[DigitalLicenseCase]]:
            service = current_service or container.resolve(DigitalLicenseService)
            return service, initial_cases if initial_cases is not None else service.list_open_cases()

        worker = BackgroundWorker(job)
        self._load_worker = worker
        worker.signals.result.connect(self._on_cases_loaded)
        worker.signals.error.connect(self._on_error)
        worker.signals.finished.connect(lambda current=worker: self._on_load_worker_finished(current))
        worker.start()

    def _on_load_worker_finished(self, worker: BackgroundWorker) -> None:
        if self._load_worker is not worker:
            return
        self._load_worker = None
        self._loading = False
        if self._closing or not isValid(self):
            return
        self._btn_refresh.setEnabled(not self._has_active_write())
        self._update_case_hint()
        self._show_selected_case(self._list.currentRow())
        QTimer.singleShot(0, self, self._auto_prepare_selected)

    def _auto_prepare_selected(self) -> None:
        """Prepare PDFs after START or when opening an explicitly approved legacy case."""
        case = self._selected_case()
        if (
            not self._closing
            and not self._loading
            and not self._has_active_write()
            and case is not None
            and (self._auto_prepare or case.legacy_delivery_approved)
            and not case.outlook_draft_uncertain
            and case.state not in {"DRAFT_READY", "COMPLETING", "COMPLETED"}
            and case.invoice_id not in self._prepared_files
            and self._btn_prepare.isEnabled()
        ):
            self._prepare_selected()

    def _on_cases_loaded(self, payload: object) -> None:
        if self._closing:
            return
        if not isinstance(payload, tuple) or len(payload) != 2:
            return
        service, cases = payload
        if not isinstance(cases, list):
            return
        self._service = service
        self._cases = cases
        self._prepared_files.clear()
        self._previewed.clear()
        self._open_case_count = len(self._cases)
        self._list.clear()
        for case in self._cases:
            item = QListWidgetItem(f"{case.order_reference or '-'} | {case.customer_name or '-'}")
            item.setToolTip(f"{case.customer_name}\n{case.invoice_number or case.invoice_id}")
            self._list.addItem(item)
        self._status.setText(f"Offen: {len(self._cases)}")
        if self._cases:
            self._list.setCurrentRow(0)
        else:
            self._show_selected_case(-1)

    def _selected_case(self) -> DigitalLicenseCase | None:
        row = self._list.currentRow()
        if 0 <= row < len(self._cases):
            return self._cases[row]
        return None

    def _require_service(self) -> DigitalLicenseService:
        service = self._service
        if service is None:
            raise RuntimeError("Service fuer digitale Lieferungen ist noch nicht geladen")
        return service

    def _on_case_selection_changed(self, row: int) -> None:
        self._show_selected_case(row)
        if not self._loading and not self._has_active_write():
            self._update_case_hint()
            QTimer.singleShot(0, self, self._auto_prepare_selected)

    def _update_case_hint(self) -> None:
        case = self._selected_case()
        prefix = f"Offen: {self._open_case_count} · "
        if case is None:
            return
        if case.blocked_reason:
            hint = "Fall kann noch nicht bearbeitet werden."
        elif case.state == "DRAFT_READY":
            hint = (
                "Entwurf gespeichert. In Outlook unter Entwürfe öffnen oder erneut anzeigen."
                if case.outlook_display_failed else "Outlook-Entwurf prüfen und senden, danach Versand bestätigen."
            )
        elif case.state == "COMPLETING":
            hint = "Mailversand bestätigt · nur Wix-Abschluss noch offen."
        elif case.outlook_draft_uncertain:
            hint = "Letzter Outlook-Versuch unklar. Bitte Outlook-Entwurf prüfen."
        elif any(line.missing_print_file for line in case.lines):
            hint = "Fehlende Noten auswählen und PDF zuordnen."
        elif case.invoice_id in self._prepared_files:
            viewed = len(self._previewed.get(case.invoice_id, set()))
            hint = f"{viewed}/{len(case.lines)} PDF-Vorschauen geöffnet · Noten und Wasserzeichen prüfen."
        else:
            hint = "Lizenz-PDFs erstellen und kontrollieren."
        self._status.setText(prefix + hint)

    def _show_selected_case(self, _row: int) -> None:
        case = self._selected_case()
        enabled = case is not None and not self._loading and not self._has_active_write()
        self._list.setEnabled(not self._loading and not self._has_active_write())
        self._btn_pick_missing.setEnabled(False)
        self._btn_prepare.setEnabled(False)
        self._btn_done.setEnabled(False)
        self._btn_open_wix.setEnabled(bool(enabled and case and case.order_reference))
        self._details.blockSignals(True)
        self._details.clear()
        self._preview.clear()
        if case is None:
            self._meta.setText("Keine Bestellung ausgewählt")
            self._details.blockSignals(False)
            return
        self._meta.setTextFormat(Qt.TextFormat.PlainText)
        self._meta.setText(
            f"Bestellung {case.order_reference or '-'} · Rechnung {case.invoice_number or case.invoice_id}\n"
            f"Lizenz: {case.customer_name or '-'}\nAn: {case.customer_email or '-'}"
            + ("\nWix-Status: Erfüllt" if case.wix_already_fulfilled else "")
            + ("\nAltfall für digitale Lieferung freigegeben" if case.legacy_delivery_approved else "")
            + (f"\n{case.blocked_reason}" if case.blocked_reason else "")
            + ("\nKundenname oder E-Mail fehlt." if not case.customer_name or not case.customer_email else "")
        )
        draft = case.state == "DRAFT_READY"
        completing = case.state == "COMPLETING"
        ready = bool(self._prepared_files.get(case.invoice_id))
        can_prepare = enabled and not case.blocked_reason and bool(case.customer_name and case.customer_email)
        missing = any(line.missing_print_file for line in case.lines)
        self._btn_prepare.setText(
            "Mailversand bereits bestätigt" if completing else
            "Outlook-Entwurf erneut öffnen" if draft else
            "Outlook-Entwurf prüfen" if case.outlook_draft_uncertain else
            "Geprüft · Outlook-Entwurf erstellen" if ready else "Lizenz-PDFs erstellen"
        )
        self._btn_prepare.setEnabled(bool(
            can_prepare and not completing and (draft or case.outlook_draft_uncertain or (case.lines and not missing and (
                not ready or len(self._previewed.get(case.invoice_id, set())) == len(case.lines)
            )))
        ))
        if completing:
            self._btn_done.setText("Wix-Abschluss erneut prüfen")
        elif case.wix_already_fulfilled:
            self._btn_done.setText("Mailversand bestätigen")
        else:
            self._btn_done.setText("Versand bestätigen · Wix abschließen")
        self._btn_done.setEnabled(bool(enabled and (draft or completing) and not case.blocked_reason))
        self._btn_pick_missing.setEnabled(bool(enabled and not draft and not completing and case.lines))
        for line in case.lines:
            status = "PDF fehlt" if line.missing_print_file else ("Lizenz-PDF" if ready or draft or completing else "Quelle gefunden")
            item = QListWidgetItem(f"{status} · {line.quantity}× {line.name} ({line.sku or 'ohne SKU'})")
            item.setToolTip(line.output_path or line.print_file_path or "PDF zuordnen")
            self._details.addItem(item)
        self._details.blockSignals(False)
        if case.lines:
            self._details.setCurrentRow(next((i for i, line in enumerate(case.lines) if line.missing_print_file), 0))

    def _show_selected_pdf(self, row: int) -> None:
        case = self._selected_case()
        if case is None or not 0 <= row < len(case.lines):
            self._preview.clear()
            return
        line = case.lines[row]
        licensed_preview = case.state in {"DRAFT_READY", "COMPLETING"} or case.invoice_id in self._prepared_files
        path = line.output_path if licensed_preview else line.print_file_path
        if path:
            loaded = self._preview.load(
                path, title="Lizenz-PDF" if licensed_preview else "Quell-PDF ohne Lizenzwasserzeichen"
            )
            if loaded and case.invoice_id in self._prepared_files:
                self._previewed.setdefault(case.invoice_id, set()).add(row)
                if not self._has_active_write() and not self._loading and not case.blocked_reason:
                    self._btn_prepare.setEnabled(len(self._previewed[case.invoice_id]) == len(case.lines))
                    self._update_case_hint()
            elif not loaded and not self._has_active_write() and not case.blocked_reason:
                if licensed_preview and case.state != "DRAFT_READY":
                    self._btn_prepare.setEnabled(False)
                self._status.setText("PDF-Vorschau fehlgeschlagen. Bitte PDF erneut zuordnen oder aktualisieren.")
        else:
            self._preview.clear()

    def _pick_missing_pdf(self) -> None:
        case = self._selected_case()
        if case is None:
            return
        if self._loading or self._has_active_write() or case.state in {"DRAFT_READY", "COMPLETING", "COMPLETED"}:
            return
        row = self._details.currentRow()
        if not 0 <= row < len(case.lines):
            return
        missing = case.lines[row]
        try:
            directory = resolve_account_path(r"OneDrive - XeisWorks\02 XeisWorks\05 Noten")
        except ValueError:
            directory = str(Path.home())
        if missing.print_file_path:
            directory = str(Path(missing.print_file_path).parent)
        path, _ = QFileDialog.getOpenFileName(self, f"PDF zuordnen – {missing.name}", directory, "PDF (*.pdf)")
        if not path:
            return
        self._status.setText("Druck-PDF-Zuordnung wird gespeichert...")

        def save_print_path() -> None:
            if not Path(path).is_file():
                raise FileNotFoundError("Die ausgewaehlte Druck-PDF wurde nicht gefunden.")
            if missing.case_specific_source or not missing.sku or not missing.missing_print_file:
                self._require_service().assign_case_pdf(case, missing, path)
            else:
                self._require_service().apply_print_path(missing.sku, path)

        self._start_draft_job(
            save_print_path,
            lambda _payload: self._on_print_path_applied(missing, path),
        )

    def _open_selected_wix_order(self) -> None:
        case = self._selected_case()
        if case is None or not case.order_reference or not self._btn_open_wix.isEnabled():
            return
        reference = case.order_reference

        def job() -> str:
            client = self._container.resolve(WixOrdersClient)
            return client.resolve_order_dashboard_url(reference)

        def open_in_browser(payload: object) -> None:
            if self._closing:
                return
            if not isinstance(payload, str) or not payload:
                QMessageBox.warning(self, "Wix-Bestellung", "Die Bestellung konnte in Wix nicht gefunden werden.")
            elif not QDesktopServices.openUrl(QUrl(payload)):
                QMessageBox.warning(self, "Wix-Bestellung", "Der Standardbrowser konnte nicht geöffnet werden.")
            self._update_case_hint()

        self._run_action(job, "Wix-Bestellung wird gesucht …", open_in_browser)

    def _on_print_path_applied(
        self,
        line: DigitalLicenseLine,
        path: str,
    ) -> None:
        line.print_file_path = path
        line.missing_print_file = False
        line.output_path = line.source_sha256 = line.output_sha256 = line.licensed_to = ""
        case = self._selected_case()
        if case is not None:
            self._prepared_files.pop(case.invoice_id, None)
            self._previewed.pop(case.invoice_id, None)
        self._status.setText("Druck-PDF-Zuordnung gespeichert.")
        self._prepare_after_mapping = self._auto_prepare or bool(case and case.legacy_delivery_approved)

    def _prepare_selected(self) -> None:
        if self._loading or self._has_active_write():
            return
        case = self._selected_case()
        if case is None:
            return
        if case.blocked_reason or not case.customer_email or not case.customer_name:
            return
        if case.state in {"COMPLETING", "COMPLETED"}:
            return
        if case.state == "DRAFT_READY":
            self._run_action(
                lambda: self._require_service().reopen_outlook_draft(case),
                "Outlook-Entwurf wird geöffnet...",
                lambda _result: self._status.setText("Entwurf in Outlook prüfen und senden."),
            )
            return
        if case.outlook_draft_uncertain:
            self._reconcile_selected_draft(case)
            return
        files = self._prepared_files.get(case.invoice_id)
        if files:
            if len(self._previewed.get(case.invoice_id, set())) != len(case.lines):
                return
            self._status.setText("Outlook-Entwurf mit Rechnung und Lizenz-PDFs wird erstellt …")
            self._start_draft_job(
                lambda: self._require_service().create_outlook_draft(case, files),
                lambda payload: self._on_draft_created(payload, case),
            )
            return
        missing = [line for line in case.lines if line.missing_print_file]
        if missing:
            QMessageBox.warning(self, "Externe Bestellung", "Bitte zuerst alle fehlenden Druck-PDFs zuordnen.")
            return
        if self._draft_worker is not None and self._draft_worker.isRunning():
            return
        self._status.setText("Personalisierte PDFs werden erstellt...")
        self._start_draft_job(
            lambda: self._require_service().prepare_license_files(case),
            lambda payload: self._on_files_prepared(payload, case),
        )

    def _on_files_prepared(self, payload: object, case: DigitalLicenseCase) -> None:
        files = [Path(item) for item in payload] if isinstance(payload, list) else []
        if not files:
            self._on_error(RuntimeError("Keine Lizenz-PDF erzeugt"))
            return
        self._prepared_files[case.invoice_id] = files
        self._previewed[case.invoice_id] = set()
        self._status.setText(
            f"{len(files)} Lizenz-PDF(s) erstellt. Bitte alle Noten, Seiten und Wasserzeichen kontrollieren."
        )

    def _start_draft_job(
        self,
        job: Callable[[], object],
        on_result: Callable[[object], None],
    ) -> None:
        self._license_preparing = True
        self._list.setEnabled(False)
        self._btn_refresh.setEnabled(False)
        self._show_selected_case(self._list.currentRow())
        worker = BackgroundWorker(job)
        worker.signals.result.connect(on_result)
        worker.signals.error.connect(self._on_error)
        worker.signals.finished.connect(lambda: self._on_draft_worker_finished(worker))
        self._draft_worker = worker
        worker.start()

    def _on_draft_worker_finished(self, worker: BackgroundWorker) -> None:
        if self._draft_worker is not worker:
            return
        self._draft_worker = None
        self._license_preparing = False
        self._list.setEnabled(True)
        self._btn_refresh.setEnabled(True)
        self._show_selected_case(self._list.currentRow())
        if self._prepare_after_mapping:
            self._prepare_after_mapping = False
            QTimer.singleShot(0, self, self._auto_prepare_selected)

    def _on_draft_created(self, _payload: object, case: DigitalLicenseCase) -> None:
        case.state = "DRAFT_READY"
        self._status.setText("Outlook-Entwurf gespeichert. Bitte in Outlook prüfen und senden.")
        if isinstance(_payload, dict):
            case.outlook_entry_id = str(_payload.get("entry_id") or "")
            case.outlook_store_id = str(_payload.get("store_id") or "")
            if _payload.get("display_error"):
                case.outlook_display_failed = True
                self._update_case_hint()

    def _reconcile_selected_draft(self, case: DigitalLicenseCase) -> None:
        if QMessageBox.question(
            self,
            "Outlook-Entwurf prüfen",
            "Outlook sucht nach dem Bestellbetreff in Entwürfe, Postausgang und Gesendet.\n\n"
            "Soll die Vorbereitung wieder freigegeben werden, falls Outlook keinen Treffer findet?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return

        def checked(payload: object) -> None:
            if isinstance(payload, dict) and payload.get("delivery_status") == "draft":
                self._on_draft_created(payload, case)
            else:
                self._status.setText("Kein Outlook-Treffer. Lizenz-PDFs prüfen und Entwurf erneut vorbereiten.")

        self._run_action(
            lambda: self._require_service().reconcile_outlook_draft(case),
            "Outlook prüft Entwürfe, Postausgang und Gesendet …",
            checked,
        )

    def _mark_selected_done(self) -> None:
        if self._loading or self._has_active_write():
            return
        case = self._selected_case()
        if case is None:
            return
        if case.blocked_reason:
            return
        if case.state not in {"DRAFT_READY", "COMPLETING"}:
            QMessageBox.warning(
                self,
                "Externe Bestellung",
                "Bitte zuerst die PDFs kontrollieren und den Outlook-Entwurf speichern.",
            )
            return
        confirmation = "Hast du die E-Mail mit Rechnung und allen Noten-PDFs gesendet?"
        if not case.wix_already_fulfilled:
            confirmation += "\n\nDanach wird die Bestellung in Wix als erfüllt markiert."
        if case.state == "DRAFT_READY" and QMessageBox.question(
            self,
            "Externe Bestellung",
            confirmation,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return

        def job() -> int:
            service = self._require_service()
            service.mark_done(case)
            return service.open_count()

        self._run_action(job, "Markiere Versand als erledigt...", self._on_mark_done_finished)

    def _on_mark_done_finished(self, payload: object) -> None:
        if type(payload) is not int:
            self._status.setText("Abschlussstatus unklar – offene Bestellungen werden neu geladen…")
            self._load_cases()
            return
        remaining = payload
        self._open_case_count = remaining
        if remaining <= 0:
            QTimer.singleShot(0, self.accept)
            return
        self._load_cases()

    def _run_action(
        self,
        job: object,
        message: str,
        on_result: Callable[[object], None] | None = None,
    ) -> None:
        if self._license_preparing or (
            self._action_worker is not None and self._action_worker.isRunning()
        ):
            return
        self._status.setText(message)
        worker = BackgroundWorker(job)  # type: ignore[arg-type]
        self._action_worker = worker
        self._list.setEnabled(False)
        self._btn_refresh.setEnabled(False)
        self._btn_pick_missing.setEnabled(False)
        self._btn_prepare.setEnabled(False)
        self._btn_done.setEnabled(False)
        self._btn_open_wix.setEnabled(False)
        result_handler = on_result or (lambda _payload: self._load_cases())
        worker.signals.result.connect(result_handler)
        worker.signals.error.connect(self._on_error)
        worker.signals.finished.connect(lambda current=worker: self._on_action_worker_finished(current))
        worker.start()

    def _on_action_worker_finished(self, worker: BackgroundWorker) -> None:
        if self._action_worker is not worker:
            return
        self._action_worker = None
        self._btn_refresh.setEnabled(not self._loading)
        self._show_selected_case(self._list.currentRow())

    def _on_error(self, exc: Exception) -> None:
        if self._closing:
            return
        if self._loading:
            self._cases = []
            self._list.clear()
        case = self._selected_case()
        if case is not None and case.state != "DRAFT_READY":
            self._prepared_files.pop(case.invoice_id, None)
            self._previewed.pop(case.invoice_id, None)
        self._status.setText("Fehler – Fall bleibt offen.")
        QMessageBox.warning(self, "Externe Bestellung", str(exc))
