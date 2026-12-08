"""Steuern module — UVA and EU-OSS with non-blocking actions."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

import logging
import math
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable, ClassVar

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QPushButton,
    QSpinBox,
    QTableView,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from xw_office.core.signals import AppSignals
from xw_office.core.worker import BackgroundWorker
from xw_office.services.clearing.service import ClearingRow, PaymentClearingService
from xw_office.services.finanzonline import (
    FilingStatus,
    FinanzOnlineClient,
    OssQuarterResult,
    OssService,
    OssXmlExport,
    UvaService,
    UvaSubmitResult,
    ZmCalculationResult,
    render_data_quality_text,
)
from xw_office.services.finanzonline.amounts import tax_amount
from xw_office.services.finanzonline.tax_followup_models import (
    TAX_MAIL_SENDER,
    XW_FLOW_TRANSFER,
    TaxPayment,
    build_oss_payment_due_date,
    build_oss_allocation,
    build_oss_payment_reference,
    build_transfer_body,
    build_uva_payment_due_date,
    build_uva_payment_reference,
)
from xw_office.services.finanzonline.tax_followup_service import TaxFollowupService
from xw_office.services.finanzonline.tax_report_pdf import render_u13_report, render_uva_report
from xw_office.services.finanzonline.zm_service import is_valid_uid, normalize_uid
from xw_office.services.mailing.service import MailAttachment, MailDeliveryService
from xw_office.services.sevdesk.contact_client import ContactClient
from xw_office.ui.modules.taxes.oss_presentation import QuarterComboBox, oss_summary_html
from xw_office.ui.modules.taxes.presentation import (
    CollapsibleDetails,
    UvaPresentation,
    format_euro,
    validate_preview,
)
from xw_office.ui.modules.taxes.result_dialog import OperationResultDialog
from xw_office.ui.widgets.data_table import DataTable
from xw_office.ui.widgets.search_bar import SearchBar

if TYPE_CHECKING:
    from xw_office.core.container import Container

logger = logging.getLogger(__name__)

_UVA_WARNING_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Zahlung außerhalb UVA-Monat", ("Zahlung liegt außerhalb des UVA-Monats",)),
    ("Fehlender Zahlungsnachweis", ("Ohne Zahlungsnachweis im IST-Modus",)),
    ("Offen/Entwurf ignoriert", ("Offener/Entwurfs-Beleg",)),
    ("Storno ignoriert", ("Stornierter Beleg",)),
    ("Teilzahlungen", ("Teilzahlung anteilig",)),
    ("Gutschrift-Prüfung", ("Gutschrift ohne Referenzrechnung",)),
    ("Duplikate", ("Duplikat-Beleg",)),
    (
        "Nicht in AT-UVA übernommen",
        ("Nicht in AT-UVA übernommen", "Ausländische Vorsteuer nicht in AT-UVA übernommen"),
    ),
)


def _render_grouped_uva_warnings(warnings: list[str]) -> str:
    cleaned: list[str] = []
    seen: set[str] = set()
    for warning in warnings:
        text = str(warning).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)

    if not cleaned:
        return ""

    grouped: dict[str, list[str]] = {name: [] for name, _ in _UVA_WARNING_GROUPS}
    others: list[str] = []

    for warning in cleaned:
        assigned = False
        lowered = warning.lower()
        for group_name, markers in _UVA_WARNING_GROUPS:
            if any(marker.lower() in lowered for marker in markers):
                grouped[group_name].append(warning)
                assigned = True
                break
        if not assigned:
            others.append(warning)

    total = len(cleaned)
    lines = [f"Hinweise (gruppiert, {total}):"]
    for group_name, _markers in _UVA_WARNING_GROUPS:
        items = grouped[group_name]
        if not items:
            continue
        lines.append(f"- {group_name} ({len(items)}):")
        lines.extend(f"  - {item}" for item in items)
    if others:
        lines.append(f"- Sonstige ({len(others)}):")
        lines.extend(f"  - {item}" for item in others)
    return "\n".join(lines)


def _format_euro(value: str) -> str:
    return format_euro(value)


class TaxesView(QWidget):
    """UVA | EU-OSS — calls services off the UI thread."""

    _CLEARING_COLUMNS: ClassVar[list[str]] = ["Ref", "Kunde", "Betrag", "Status", "Hinweis"]
    _OSS_COLUMNS: ClassVar[list[str]] = ["Land", "Satz", "Art", "Brutto", "Netto", "Steuer", "Belege"]

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._uva_preview_worker: BackgroundWorker | None = None
        self._uva_submit_worker: BackgroundWorker | None = None
        self._zm_prepare_worker: BackgroundWorker | None = None
        self._oss_worker: BackgroundWorker | None = None
        self._clearing_worker: BackgroundWorker | None = None
        self._export_worker: BackgroundWorker | None = None
        self._oss_payment_worker: BackgroundWorker | None = None
        self._tax_followup_worker: BackgroundWorker | None = None
        self._clearing_rows: list[ClearingRow] = []
        self._uva_progress_bar: QProgressBar | None = None
        self._uva_progress_label: QLabel | None = None
        self._uva_preview_button: QPushButton | None = None
        self._uva_submit_button: QPushButton | None = None
        self._zm_submit_button: QPushButton | None = None
        self._uva_amount_label: QLabel | None = None
        self._uva_filing_status_label: QLabel | None = None
        self._uva_service: UvaService | None = None
        self._uva_output: QTextBrowser | None = None
        self._uva_presentation: UvaPresentation | None = None
        self._zm_output: QPlainTextEdit | None = None
        self._uva_progress_text = ""
        self._uva_progress_timer = QTimer(self)
        self._uva_progress_timer.setInterval(250)
        self._uva_progress_timer.timeout.connect(self._tick_uva_progress)
        self._uva_refresh_button: QPushButton | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        tabs = QTabWidget()
        tabs.setObjectName("taxTabs")
        tabs.setDocumentMode(True)
        tabs.setTabPosition(QTabWidget.TabPosition.North)
        tabs.tabBar().setExpanding(True)
        tabs.tabBar().setMinimumHeight(32)

        for page, label in ((self._build_uva_tab(), "UVA"), (self._build_oss_tab(), "EU-OSS")):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            tabs.addTab(scroll, label)
        outer.addWidget(tabs)

    def _build_uva_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(6)
        info = QPlainTextEdit()
        uva: UvaService = self._container.resolve(UvaService)
        self._uva_service = uva
        info.setPlainText(uva.describe_capabilities())
        info.setReadOnly(True)
        info.setMaximumHeight(68)
        info.setMinimumHeight(40)
        layout.addWidget(info)

        row = QHBoxLayout()
        row.addWidget(QLabel("Jahr:"))
        year = QSpinBox()
        year.setRange(2000, 2100)
        row.addWidget(year)
        row.addWidget(QLabel("Monat:"))
        month = QSpinBox()
        month.setRange(1, 12)
        row.addWidget(month)
        today = datetime.now().astimezone().date()
        previous_year = today.year if today.month > 1 else today.year - 1
        previous_month = today.month - 1 if today.month > 1 else 12
        year.setValue(previous_year)
        month.setValue(previous_month)
        row.addStretch()
        layout.addLayout(row)

        amount_frame = QFrame()
        amount_frame.setObjectName("uvaAmountFrame")
        amount_layout = QVBoxLayout(amount_frame)
        amount_layout.setContentsMargins(10, 6, 10, 6)
        amount_layout.setSpacing(2)
        amount_title = QLabel("Zu zahlender Betrag UVA")
        amount_title.setObjectName("uvaAmountTitle")
        self._uva_amount_label = QLabel("Noch nicht berechnet")
        self._uva_amount_label.setObjectName("uvaAmountValue")
        amount_layout.addWidget(amount_title)
        amount_layout.addWidget(self._uva_amount_label)
        self._uva_filing_status_label = QLabel(
            "Abgabestatus: für diese Berechnung nicht bestätigt"
        )
        self._uva_filing_status_label.setObjectName("uvaFilingStatus")
        self._uva_filing_status_label.setWordWrap(True)
        amount_layout.addWidget(self._uva_filing_status_label)
        layout.addWidget(amount_frame)

        result_row = QHBoxLayout()
        result_row.setSpacing(10)

        uva_box = QGroupBox("UVA / U30 Auswertung")
        uva_layout = QVBoxLayout(uva_box)
        self._uva_presentation = UvaPresentation()
        self._uva_output = self._uva_presentation.summary
        uva_layout.addWidget(self._uva_presentation)
        result_row.addWidget(uva_box, 3)

        zm_box = QGroupBox("Zusammenfassende Meldung / U13")
        zm_layout = QVBoxLayout(zm_box)
        self._zm_output = QPlainTextEdit()
        self._zm_output.setReadOnly(True)
        self._zm_output.setPlaceholderText("UVA berechnen, um ZM-Zeilen zu sehen.")
        zm_layout.addWidget(self._zm_output)
        result_row.addWidget(zm_box, 2)
        layout.addLayout(result_row, 1)

        self._uva_progress_label = QLabel("Bereit")
        self._uva_progress_label.setObjectName("desktopMuted")
        layout.addWidget(self._uva_progress_label)

        self._uva_progress_bar = QProgressBar()
        self._uva_progress_bar.setRange(0, 100)
        self._uva_progress_bar.setValue(0)
        self._uva_progress_bar.hide()
        layout.addWidget(self._uva_progress_bar)

        preview = ActionButton("UVA berechnen", "chart", role="primary")
        refresh = ActionButton("sevDesk laden", "refresh", role="secondary")
        submit_uva = ActionButton("UVA senden", "send", role="warning")
        submit_zm = ActionButton("ZM senden", "send", role="warning")
        submit_uva.setToolTip("UVA an FinanzOnline senden")
        submit_zm.setToolTip("Zusammenfassende Meldung an FinanzOnline senden")
        self._uva_preview_button = preview
        self._uva_refresh_button = refresh
        self._uva_submit_button = submit_uva
        self._zm_submit_button = submit_zm

        def on_progress(value: int, text: str) -> None:
            self._set_uva_progress(value, text)

        def start_preview(*, refresh_data: bool) -> None:
            if self._uva_preview_worker is not None and self._uva_preview_worker.isRunning():
                return
            if self._uva_submit_worker is not None and self._uva_submit_worker.isRunning():
                return

            self._set_uva_busy(True)
            self._set_uva_progress(5, "UVA-Berechnung wird vorbereitet...")
            selected_year = year.value()
            selected_month = month.value()

            def job() -> dict[str, object]:
                payload = uva.calculate_month(
                    selected_year,
                    selected_month,
                    refresh=refresh_data,
                    progress=self._emit_uva_preview_progress,
                )
                self._emit_uva_preview_progress(100, "UVA-Berechnung abgeschlossen")
                return payload

            self._uva_preview_worker = BackgroundWorker(job)

            def on_preview_result(payload: object) -> None:
                if not isinstance(payload, dict):
                    self._set_uva_result_text("Keine gueltige UVA-Antwort erhalten.", "")
                    return
                self._set_uva_payload(payload)

            self._uva_preview_worker.signals.progress.connect(on_progress)
            self._uva_preview_worker.signals.result.connect(on_preview_result)
            self._uva_preview_worker.signals.error.connect(
                lambda exc: QMessageBox.warning(self, "UVA", f"Fehler: {exc}")
            )

            def on_preview_finished() -> None:
                self._uva_preview_worker = None
                self._set_uva_busy(False)
                self._container.resolve(AppSignals).status_message.emit("UVA-Berechnung beendet", 3000)

            self._uva_preview_worker.signals.finished.connect(on_preview_finished)
            self._uva_preview_worker.start()

        def on_preview() -> None:
            start_preview(refresh_data=False)

        def on_refresh() -> None:
            start_preview(refresh_data=True)

        def on_submit_uva() -> None:
            if self._uva_submit_worker is not None and self._uva_submit_worker.isRunning():
                return
            if self._uva_preview_worker is not None and self._uva_preview_worker.isRunning():
                return
            if QMessageBox.question(
                self,
                "UVA an FinanzOnline senden",
                f"UVA/U30 fuer {year.value():04d}-{month.value():02d} jetzt verbindlich senden?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return

            self._set_uva_busy(True)
            self._set_uva_progress(5, "UVA wird vorbereitet...")
            selected_year = year.value()
            selected_month = month.value()

            def job() -> UvaSubmitResult:
                self._emit_uva_submit_progress(20, "UVA-Payload wird erstellt...")
                self._emit_uva_submit_progress(45, "UVA wird an FinanzOnline gesendet...")
                result = uva.submit_uva_month(selected_year, selected_month)
                self._emit_uva_submit_progress(100, "Sendevorgang abgeschlossen")
                return result

            self._uva_submit_worker = BackgroundWorker(job)

            def on_uva_result(res: object) -> None:
                if not isinstance(res, UvaSubmitResult):
                    QMessageBox.warning(self, "UVA", "Keine gueltige Antwort erhalten.")
                    return
                self._show_uva_submit_result(res)

            self._uva_submit_worker.signals.progress.connect(on_progress)
            self._uva_submit_worker.signals.result.connect(on_uva_result)
            self._uva_submit_worker.signals.error.connect(
                lambda exc: QMessageBox.warning(
                    self,
                    "UVA",
                    f"Fehler: {exc}",
                )
            )

            def on_submit_finished() -> None:
                self._uva_submit_worker = None
                self._set_uva_busy(False)
                self._container.resolve(AppSignals).status_message.emit("UVA-Job beendet", 3000)

            self._uva_submit_worker.signals.finished.connect(on_submit_finished)
            self._uva_submit_worker.start()

        def on_submit_zm() -> None:
            if self._zm_prepare_worker is not None and self._zm_prepare_worker.isRunning():
                return
            if self._uva_submit_worker is not None and self._uva_submit_worker.isRunning():
                return
            if self._uva_preview_worker is not None and self._uva_preview_worker.isRunning():
                return

            self._set_uva_busy(True)
            self._set_uva_progress(5, "Zusammenfassende Meldung wird vorbereitet...")
            selected_year = year.value()
            selected_month = month.value()

            def prepare_job() -> ZmCalculationResult:
                self._emit_uva_submit_progress(25, "ZM-Daten und UIDs werden geprueft...")
                return uva.prepare_zm_month(selected_year, selected_month)

            self._zm_prepare_worker = BackgroundWorker(prepare_job)

            def on_zm_prepared(prepared: object) -> None:
                if not isinstance(prepared, ZmCalculationResult):
                    QMessageBox.warning(self, "Zusammenfassende Meldung", "Keine gueltige ZM-Antwort erhalten.")
                    return
                corrections = self._ask_zm_uid_corrections(prepared)
                if corrections is None:
                    self._set_uva_progress(0, "ZS-Abgabe abgebrochen: UID-Eingabe fehlt.")
                    return
                if QMessageBox.question(
                    self,
                    "Zusammenfassende Meldung senden",
                    (
                        f"Zusammenfassende Meldung/U13 fuer {selected_year:04d}-{selected_month:02d} "
                        f"mit {len(prepared.rows)} UID-Zeilen jetzt verbindlich senden?"
                    ),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                ) != QMessageBox.StandardButton.Yes:
                    self._set_uva_progress(0, "ZS-Abgabe abgebrochen.")
                    return
                self._start_zm_submission(
                    uva,
                    selected_year,
                    selected_month,
                    prepared,
                    corrections,
                )

            self._zm_prepare_worker.signals.progress.connect(on_progress)
            self._zm_prepare_worker.signals.result.connect(on_zm_prepared)
            self._zm_prepare_worker.signals.error.connect(
                lambda exc: QMessageBox.warning(self, "Zusammenfassende Meldung", f"Fehler: {exc}")
            )

            def on_zm_prepare_finished() -> None:
                self._zm_prepare_worker = None
                sending = self._uva_submit_worker is not None
                self._set_uva_busy(sending)
                if not sending:
                    self._container.resolve(AppSignals).status_message.emit("ZS-Pruefung beendet", 3000)

            self._zm_prepare_worker.signals.finished.connect(on_zm_prepare_finished)
            self._zm_prepare_worker.start()

        preview.clicked.connect(on_preview)
        refresh.clicked.connect(on_refresh)
        submit_uva.clicked.connect(on_submit_uva)
        submit_zm.clicked.connect(on_submit_zm)
        buttons = QHBoxLayout()
        buttons.addWidget(preview)
        buttons.addWidget(refresh)
        buttons.addWidget(submit_uva)
        buttons.addWidget(submit_zm)
        buttons.addStretch()
        layout.insertLayout(2, buttons)
        return page

    def _ask_zm_uid_corrections(self, result: ZmCalculationResult) -> dict[str, str] | None:
        """Collect verified UIDs that will be saved to the sevDesk customer master."""
        if not result.invalid:
            return {}
        if not result.invalid_uid_details:
            QMessageBox.warning(
                self,
                "Zusammenfassende Meldung",
                "Ungültige UID-Daten konnten nicht eindeutig einer Rechnung zugeordnet werden. "
                "Bitte ZM neu aus sevDesk laden.",
            )
            return None

        corrections: dict[str, str] = {}
        for detail in result.invalid_uid_details:
            if not detail.contact_id:
                QMessageBox.warning(
                    self,
                    "Zusammenfassende Meldung",
                    "Der betroffene Beleg ist keinem sevDesk-Kontakt zugeordnet. "
                    "Bitte den Kunden beim Beleg in sevDesk korrigieren und die ZM neu laden.",
                )
                return None
            context = detail.customer or "Unbekannter Kunde"
            if detail.document_number:
                context += f"\nRechnung/Gutschrift: {detail.document_number}"
            original = detail.uid_raw or "leer"
            while True:
                value, accepted = QInputDialog.getText(
                    self,
                    "EU-UID im sevDesk-Kundenstamm",
                    f"Ungültige oder fehlende UID ({original}) fuer:\n{context}\n\n"
                    "Bitte korrekte EU-UID eingeben. Sie wird dauerhaft bei diesem Kunden gespeichert:",
                    text=detail.uid_raw,
                )
                if not accepted:
                    return None
                normalized = normalize_uid(value)
                if is_valid_uid(normalized):
                    corrections[detail.document_key] = normalized
                    break
                QMessageBox.warning(
                    self,
                    "UID ungültig",
                    "Die eingegebene UID ist weiterhin ungültig. Bitte prüfen oder Abbrechen.",
                )
        return corrections

    def _start_zm_submission(
        self,
        uva: UvaService,
        year: int,
        month: int,
        prepared: ZmCalculationResult,
        corrections: dict[str, str],
    ) -> None:
        self._set_uva_busy(True)
        self._set_uva_progress(45, "EU-UIDs werden in sevDesk gespeichert...")

        def job() -> UvaSubmitResult:
            uid_updates: dict[str, str] = {}
            for detail in prepared.invalid_uid_details:
                uid = corrections.get(detail.document_key)
                if not uid:
                    continue
                existing = uid_updates.setdefault(detail.contact_id, uid)
                if existing != uid:
                    raise ValueError(
                        "Fuer denselben sevDesk-Kontakt wurden unterschiedliche EU-UIDs eingegeben."
                    )
            contact_client = self._container.resolve(ContactClient)
            for contact_id, uid in uid_updates.items():
                contact_client.update_vat_number(contact_id, uid)
            self._emit_uva_submit_progress(70, "Zusammenfassende Meldung wird aus sevDesk neu berechnet...")
            result = uva.submit_zm_month(year, month, force_refresh=True)
            self._emit_uva_submit_progress(100, "ZS-Sendevorgang abgeschlossen")
            return result

        self._uva_submit_worker = BackgroundWorker(job)
        self._uva_submit_worker.signals.progress.connect(self._set_uva_progress)
        self._uva_submit_worker.signals.result.connect(
            lambda result: self._show_zm_submit_result(result)
            if isinstance(result, UvaSubmitResult)
            else QMessageBox.warning(self, "Zusammenfassende Meldung", "Keine gueltige Antwort erhalten.")
        )
        self._uva_submit_worker.signals.error.connect(
            lambda exc: QMessageBox.warning(self, "Zusammenfassende Meldung", f"Fehler: {exc}")
        )

        def on_finished() -> None:
            self._uva_submit_worker = None
            self._set_uva_busy(False)
            self._container.resolve(AppSignals).status_message.emit("ZS-Abgabe beendet", 3000)

        self._uva_submit_worker.signals.finished.connect(on_finished)
        self._uva_submit_worker.start()

    def _set_uva_payload(self, payload: dict[str, object]) -> None:
        zahlbetrag = str(payload.get("zahlbetrag") or "").strip()
        self._set_uva_amount(zahlbetrag)
        self._update_uva_filing_status(payload)

        preview = validate_preview(payload.get("preview"))
        kennzahlen_text = str(payload.get("kennzahlen_text") or "").strip()
        # Older snapshots append warnings to the raw KZ text. Show them only once.
        kennzahlen_body, _, kennzahlen_warnings = kennzahlen_text.partition("\nHinweise:")
        kennzahlen_text = kennzahlen_body.strip()
        warnings_value = payload.get("warnings")
        warning_lines = [
            str(item)
            for item in warnings_value
            if isinstance(item, str)
        ] if isinstance(warnings_value, list) else []
        if preview is not None:
            warning_lines.extend(preview.warnings)
        warning_lines.extend(
            line.strip().removeprefix("- ").strip()
            for line in kennzahlen_warnings.splitlines()
            if line.strip()
        )
        quality_value = payload.get("data_quality")
        if isinstance(quality_value, dict):
            quality_warnings = quality_value.get("warnings")
            if isinstance(quality_warnings, list):
                warning_lines.extend(item for item in quality_warnings if isinstance(item, str))
        warning_lines = list(dict.fromkeys(line.strip() for line in warning_lines if line.strip()))
        grouped_warnings_text = _render_grouped_uva_warnings(warning_lines)
        cache_text = ""
        cache_value = payload.get("cache")
        if isinstance(cache_value, dict):
            source = str(cache_value.get("source") or "").strip()
            elapsed = cache_value.get("elapsed_seconds")
            snapshot_hash = str(cache_value.get("snapshot_hash") or "").strip()
            if cache_value.get("hit"):
                if source == "persistent":
                    cache_text = "Datenstatus: aus persistentem Monats-Snapshot geladen"
                else:
                    cache_text = "Datenstatus: aus Monatscache geladen"
            elif source == "live" and elapsed is not None:
                cache_text = f"Datenstatus: live geladen in {elapsed} s"
                requests = cache_value.get("source_requests")
                reused = cache_value.get("reused_requests")
                if isinstance(requests, int) and isinstance(reused, int):
                    cache_text += f"\nsevDesk-Abfragen: {requests}; wiederverwendet: {reused}"
            if snapshot_hash:
                cache_text = f"{cache_text}\nSnapshot: {snapshot_hash[:12]}" if cache_text else f"Snapshot: {snapshot_hash[:12]}"
        data_quality_value = payload.get("data_quality")
        data_quality_text = (
            render_data_quality_text(data_quality_value)
            if isinstance(data_quality_value, dict)
            else ""
        )
        presentation = self._uva_presentation
        if presentation is not None:
            presentation.set_preview(preview, data_quality_value)
            presentation.details["warnings"].set_text(
                grouped_warnings_text, count=len(warning_lines)
            )
            presentation.details["data_quality"].set_text(data_quality_text)
            presentation.details["cache"].set_text(cache_text)
            presentation.details["kennzahlen"].set_text(kennzahlen_text)
        zm_text = str(payload.get("zm_text") or "").strip()
        if not zm_text:
            zm_text = "Keine ZM-Auswertung vorhanden oder ZM/U13 ist nicht aktiv."
        if self._zm_output is not None:
            self._zm_output.setPlainText(zm_text)

    def _set_uva_amount(self, value: str) -> None:
        if self._uva_amount_label is None:
            return
        if not value:
            self._uva_amount_label.setText("Noch nicht berechnet")
            return
        self._uva_amount_label.setText(f"EUR {_format_euro(value)}")

    def _set_uva_result_text(self, uva_text: str, zm_text: str) -> None:
        if self._uva_output is not None:
            self._uva_output.setPlainText(uva_text)
        if self._zm_output is not None:
            self._zm_output.setPlainText(zm_text)

    def _show_uva_submit_result(self, res: UvaSubmitResult) -> None:
        uva_state = "erfolgreich" if res.ok else "fehlgeschlagen"
        lines = [
            f"U30/UVA: {uva_state}",
            f"Antwort: {res.message or '-'}",
            f"Referenz: {res.reference_id or '-'}",
            f"Modus: {'Testuebermittlung' if res.test_mode else 'Produktivuebermittlung'}",
            f"XML validiert: {'ja' if res.xml_validated else 'nein'}",
        ]
        if res.uva_payload:
            amount = str(res.uva_payload.get("zahlbetrag") or "").strip()
            period = str(res.uva_payload.get("zeitraum") or "").strip()
            if period:
                lines.insert(0, f"Periode: {period}")
            if amount:
                lines.insert(1, f"UVA-Zahlbetrag: EUR {_format_euro(amount)}")
            if res.ok and not res.test_mode:
                lines.append(
                    "Lokaler Abgabestatus: "
                    + ("gespeichert" if res.filing_status_recorded else "nicht gespeichert")
                )
                if res.filing_status_error:
                    lines.append(f"Speicherhinweis: {res.filing_status_error}")
                self._update_uva_filing_status(res.uva_payload)

        if res.zm_ok is not None:
            zm_state = "erfolgreich" if res.zm_ok else "fehlgeschlagen"
            lines.extend(
                [
                    "",
                    f"U13/ZM: {zm_state}",
                    f"Antwort: {res.zm_message or '-'}",
                    f"Referenz: {res.zm_reference_id or '-'}",
                    f"ZM-Zeilen: {res.zm_rows}",
                    f"XML validiert: {'ja' if res.zm_xml_validated else 'nein'}",
                ]
            )

        detail_parts = []
        if res.uva_payload:
            detail_parts.append("Gesendeter U30-Payload:\n" + repr(res.uva_payload))
        if res.xml_payload:
            detail_parts.append("Gesendetes U30-XML:\n" + res.xml_payload)
        if res.zm_payload:
            detail_parts.append("Gesendeter U13/ZM-Payload:\n" + repr(res.zm_payload))
        if res.zm_xml_payload:
            detail_parts.append("Gesendetes U13/ZM-XML:\n" + res.zm_xml_payload)

        tone = "success" if res.ok and not res.test_mode else "neutral" if res.ok else "error"
        period = str(res.uva_payload.get("zeitraum") or "") if res.uva_payload else ""
        summary = "UVA erfolgreich übermittelt" if res.ok and not res.test_mode else "UVA-Test erfolgreich" if res.ok else "Meldung konnte nicht gesendet werden"
        context = " · ".join(item for item in (period, f"Zahlbetrag {_format_euro(str(res.uva_payload.get('zahlbetrag') or '0.00'))} EUR" if res.uva_payload else "") if item)
        if res.filing_status_error:
            context = (context + " · Lokaler Status nicht gespeichert").strip(" ·")
        actions: list[tuple[str, Callable[[], None]]] = []
        if res.ok and not res.test_mode and res.uva_payload:
            payment_amount = tax_amount(str(res.uva_payload.get("zahlbetrag") or "0.00"))
            actions.append(("Bericht + Zahlung weitergeben" if payment_amount > 0 else "Bericht an sevDesk senden", lambda: self._dispatch_uva_followup(res)))
        OperationResultDialog(self, tone=tone, title="UVA-Abgabe", summary=summary, context=context,
            details="\n".join(lines) + ("\n\n" + "\n\n".join(detail_parts) if detail_parts else ""),
            actions=actions).exec()

    def _dispatch_uva_followup(self, res: UvaSubmitResult) -> None:
        """Send report and optional positive-payment transfer independently."""
        payload = dict(res.uva_payload)
        year = int(payload.get("jahr") or 0)
        month = int(payload.get("monat") or 0)
        period = f"{month:02d}/{year}"
        calculation_hash = str(payload.get("calculation_hash") or "")
        if not calculation_hash:
            OperationResultDialog(self, tone="error", title="Weitergabe nicht möglich", summary="Berechnungsschlüssel fehlt").exec()
            return
        report = render_uva_report(payload, reference=res.reference_id or "", test_mode=False)
        mail_service = self._container.resolve(MailDeliveryService)
        followup = self._container.resolve(TaxFollowupService)
        report_recipient = "autobox@sevdesk.email"
        amount = tax_amount(str(payload.get("zahlbetrag") or "0.00"))
        recipient = (os.getenv("XW_UVA_PAYMENT_RECIPIENT", "").strip()
                     or os.getenv("TAX_PAYMENT_RECIPIENT", "").strip()
                     or "Finanzamt Österreich")
        iban = (os.getenv("XW_UVA_PAYMENT_IBAN", "").strip()
                or os.getenv("TAX_IBAN_UVA", "").strip())
        bic = (os.getenv("XW_UVA_PAYMENT_BIC", "").strip()
               or os.getenv("TAX_BIC_UVA", "").strip()
               or "BUNDATWW")
        reference = build_uva_payment_reference(
            year, month, self._container.resolve(FinanzOnlineClient).uva_payment_tax_number())
        due_date = (os.getenv("XW_UVA_PAYMENT_DUE_DATE", "").strip()
                    or build_uva_payment_due_date(year, month))
        payment = None
        payment_error = ""
        if amount > 0:
            if not all((recipient, iban, reference, due_date)):
                payment_error = "UVA-Zahlungsprofil unvollständig (Empfänger, IBAN, Steuernummer oder Fälligkeit)."
            else:
                try:
                    payment = TaxPayment("uva", period, calculation_hash, recipient, iban, bic, amount, reference, due_date)
                except ValueError:
                    payment_error = "UVA-Zahlungsprofil ungültig. IBAN, BIC und Betrag prüfen."

        def job() -> tuple[str, str, bool]:
            report_state, transfer_state = "", ""
            failed = False
            try:
                outcome = followup.send_once(
                    filing_kind="uva", period=period, calculation_hash=calculation_hash,
                    recipient_kind="sevdesk_autobox", attachment=report,
                    send=lambda: mail_service.send_mail(
                        to_email=report_recipient, subject=f"UVA U30 {period} – erfolgreich übermittelt",
                        text_body=f"UVA-Bericht für {period}.\nFinanzOnline-Übermittlung erfolgreich.\nReferenz: {res.reference_id or '-'}",
                        attachments=[MailAttachment(filename=f"UVA_U30_{year}-{month:02d}.pdf", content=report)],
                        sender_mailbox=TAX_MAIL_SENDER, require_exact_sender=True,
                    ),
                )
                report_state = "sevDesk: bereits gesendet" if outcome.status == "already_sent" else "sevDesk: gesendet"
            except Exception:
                failed = True
                report_state = "sevDesk: Versand nicht bestätigt"
            if payment_error:
                failed = True
                transfer_state = payment_error
            if payment is not None:
                try:
                    outcome = followup.send_once(
                        filing_kind="uva", period=period, calculation_hash=calculation_hash,
                        recipient_kind="xw_flow_transfer",
                        send=lambda: mail_service.send_mail(
                            to_email=XW_FLOW_TRANSFER, subject=f"[XW-PAYMENT] Zahlung UVA {period}",
                            text_body=build_transfer_body(payment),
                            sender_mailbox=TAX_MAIL_SENDER, require_exact_sender=True,
                        ),
                    )
                    transfer_state = ("transfer@: bereits gesendet" if outcome.status == "already_sent"
                                      else "transfer@: gesendet") + "; Import in XW-Flow erfolgt separat."
                except Exception:
                    failed = True
                    transfer_state = "transfer@: Versand nicht bestätigt"
            elif not payment_error:
                transfer_state = "Keine positive Zahllast; keine Überweisung erforderlich."
            return report_state, transfer_state, failed

        def show_outcome(value: tuple[str, str, bool]) -> None:
            report_state, transfer_state, failed = value
            OperationResultDialog(
                self, tone="warning" if failed else "success", title="UVA-Weitergabe",
                summary="Weitergabe nicht vollständig bestätigt" if failed else "Weitergabe abgeschlossen",
                context=f"{report_state}\n{transfer_state}",
                details="Erfolgreiche Empfänger werden nicht erneut versendet." if failed else "",
            ).exec()
        worker = BackgroundWorker(job)
        self._tax_followup_worker = worker
        worker.signals.result.connect(show_outcome)
        worker.signals.error.connect(lambda exc: OperationResultDialog(self, tone="error", title="Weitergabe teilweise oder nicht abgeschlossen",
            summary="Weitergabe konnte nicht vollständig abgeschlossen werden", context="Bereits erfolgreiche Empfänger werden beim nächsten Versuch nicht erneut versendet.", details=str(exc)).exec())
        worker.signals.finished.connect(lambda: setattr(self, "_tax_followup_worker", None))
        worker.start()

    def _update_uva_filing_status(self, payload: dict[str, object]) -> None:
        label = self._uva_filing_status_label
        if label is None:
            return
        year = payload.get("jahr")
        month = payload.get("monat")
        calculation_hash = payload.get("calculation_hash")
        if not isinstance(year, int) or not isinstance(month, int) or not isinstance(calculation_hash, str):
            label.setText("Abgabestatus: für diese Berechnung nicht bestätigt")
            return
        try:
            status = (
                self._uva_service.get_filing_status(year, month, calculation_hash)
                if self._uva_service is not None
                else None
            )
        except (OSError, sqlite3.Error) as exc:
            logger.exception("Could not load UVA filing status")
            label.setText(f"Abgabestatus konnte nicht geladen werden: {exc}")
            return
        if not isinstance(status, FilingStatus):
            label.setText("Abgabestatus: für diese Berechnung nicht bestätigt")
            return
        submitted_at = datetime.fromtimestamp(status.confirmed_at).astimezone().strftime("%d.%m.%Y %H:%M")
        label.setText(
            f"Abgabestatus: produktiv übermittelt am {submitted_at}"
            + (f" · Referenz {status.reference}" if status.reference else "")
        )

    def _show_zm_submit_result(self, res: UvaSubmitResult) -> None:
        state = "ZM erfolgreich übermittelt" if res.ok and not res.test_mode else "ZM-Test erfolgreich" if res.ok else "ZM konnte nicht gesendet werden"
        details = "\n".join([
            f"Antwort: {res.message or '-'}", f"Referenz: {res.reference_id or '-'}",
            f"ZM-Zeilen: {res.zm_rows}", f"XML validiert: {'ja' if res.xml_validated else 'nein'}",
            "Gesendeter Payload: " + repr(res.zm_payload) if res.zm_payload else "",
            "Gesendetes XML: " + res.xml_payload if res.xml_payload else "",
        ])
        actions = [("U13-Bericht an sevDesk senden", lambda: self._dispatch_zm_followup(res))] if res.ok and not res.test_mode and res.zm_rows else []
        OperationResultDialog(self, tone="success" if res.ok and not res.test_mode else "neutral" if res.ok else "error",
            title="Zusammenfassende Meldung", summary=state, context=f"{res.zm_rows} UID-Zeilen", details=details, actions=actions).exec()

    def _dispatch_zm_followup(self, res: UvaSubmitResult) -> None:
        payload = dict(res.zm_payload)
        year = int(payload.get("jahr") or 0)
        month = int(payload.get("monat") or 0)
        period = f"{month:02d}/{year}"
        calculation_hash = str(payload.get("calculation_hash") or "")
        if not calculation_hash:
            from xw_office.services.finanzonline.filing_status import uva_calculation_hash
            calculation_hash = uva_calculation_hash({"jahr": year, "monat": month, "kennzahlen": {}, "zahlbetrag": "0.00", "rule_version": "U13"})
        report = render_u13_report(payload, reference=res.reference_id or "", test_mode=False)
        mail_service = self._container.resolve(MailDeliveryService)
        followup = self._container.resolve(TaxFollowupService)

        def job() -> None:
            followup.send_once(
                filing_kind="u13", period=period, calculation_hash=calculation_hash,
                recipient_kind="sevdesk_autobox", attachment=report,
                send=lambda: mail_service.send_mail(
                    to_email="autobox@sevdesk.email", subject=f"U13/ZM {period} – erfolgreich übermittelt",
                    text_body=f"U13-/ZM-Bericht für {period}.\nFinanzOnline-Übermittlung erfolgreich.\nReferenz: {res.reference_id or '-'}",
                    attachments=[MailAttachment(filename=f"U13_ZM_{year}-{month:02d}.pdf", content=report)],
                    sender_mailbox=TAX_MAIL_SENDER, require_exact_sender=True,
                ),
            )
        worker = BackgroundWorker(job)
        self._tax_followup_worker = worker
        worker.signals.result.connect(lambda _value: OperationResultDialog(self, tone="success", title="Weitergabe abgeschlossen",
            summary="U13-/ZM-Bericht an sevDesk weitergegeben").exec())
        worker.signals.error.connect(lambda exc: OperationResultDialog(self, tone="error", title="Bericht konnte nicht gesendet werden",
            summary="U13-/ZM-Bericht konnte nicht gesendet werden", details=str(exc)).exec())
        worker.signals.finished.connect(lambda: setattr(self, "_tax_followup_worker", None))
        worker.start()

    def _set_uva_busy(self, busy: bool) -> None:
        for button in (
            self._uva_preview_button,
            self._uva_refresh_button,
            self._uva_submit_button,
            self._zm_submit_button,
        ):
            if button is not None:
                button.setEnabled(not busy)
        if self._uva_progress_bar is not None:
            self._uva_progress_bar.setVisible(busy)
            if busy:
                if not self._uva_progress_timer.isActive():
                    self._uva_progress_timer.start()
            else:
                self._uva_progress_timer.stop()
                self._uva_progress_bar.setRange(0, 100)
                self._uva_progress_bar.setValue(0)
        if not busy and self._uva_progress_label is not None:
            self._uva_progress_label.setText("Bereit")
            self._uva_progress_text = ""

    def _set_uva_progress(self, value: int, text: str) -> None:
        percent = max(0, min(100, int(value)))
        preview_busy = self._uva_preview_worker is not None and percent < 100
        if self._uva_progress_bar is not None:
            self._uva_progress_bar.setRange(0, 0 if preview_busy else 100)
            self._uva_progress_bar.setValue(percent)
        self._uva_progress_text = text or self._uva_progress_text
        display_text = text if preview_busy else f"{text} ({percent} %)"
        if self._uva_progress_label is not None and text:
            self._uva_progress_label.setText(display_text)
        if text:
            self._container.resolve(AppSignals).status_message.emit(display_text, 2500)

    def _tick_uva_progress(self) -> None:
        if self._uva_progress_bar is None:
            return
        if self._uva_preview_worker is not None and self._uva_preview_worker.isRunning():
            return
        running = (
            (self._uva_preview_worker is not None and self._uva_preview_worker.isRunning())
            or (self._uva_submit_worker is not None and self._uva_submit_worker.isRunning())
            or (self._zm_prepare_worker is not None and self._zm_prepare_worker.isRunning())
        )
        if not running:
            self._uva_progress_timer.stop()
            return
        current = self._uva_progress_bar.value()
        if current >= 90:
            return
        next_value = current + 1
        self._uva_progress_bar.setValue(next_value)
        if self._uva_progress_label is not None and self._uva_progress_text:
            self._uva_progress_label.setText(f"{self._uva_progress_text} ({next_value} %)")

    def _emit_uva_preview_progress(self, value: int, text: str) -> None:
        worker = self._uva_preview_worker
        if worker is not None:
            worker.signals.progress.emit(value, text)

    def _emit_uva_submit_progress(self, value: int, text: str) -> None:
        worker = self._uva_submit_worker or self._zm_prepare_worker
        if worker is not None:
            worker.signals.progress.emit(value, text)

    def _build_oss_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        oss: OssService = self._container.resolve(OssService)

        info = CollapsibleDetails("EU-OSS: Verfahren und Datenquelle")
        info.set_text(oss.describe_capabilities())

        row = QHBoxLayout()
        row.addWidget(QLabel("Jahr:"))
        year = QSpinBox()
        year.setRange(2021, 2100)
        today = datetime.now().astimezone().date()
        current_quarter = (today.month - 1) // 3 + 1
        year.setValue(today.year if current_quarter > 1 else today.year - 1)
        row.addWidget(year)
        row.addWidget(QLabel("Quartal:"))
        quarter = QuarterComboBox()
        quarter.setCurrentIndex(current_quarter - 2 if current_quarter > 1 else 3)
        row.addWidget(quarter)
        row.addStretch()
        layout.addLayout(row)

        form = QHBoxLayout()
        form.addWidget(QLabel("OSS-ID:"))
        oss_id = QLineEdit()
        oss_id.setPlaceholderText("z. B. ATU...")
        default_oss_id = str(self._container.config.finanzonline.hersteller_id or "").strip()
        if default_oss_id.upper().startswith("ATU"):
            oss_id.setText(default_oss_id)
        form.addWidget(oss_id)
        form.addWidget(QLabel("UID Fixed Est. (optional):"))
        uid_fixed_est = QLineEdit()
        uid_fixed_est.setPlaceholderText("optional")
        form.addWidget(uid_fixed_est)
        layout.addLayout(form)

        status = QLabel("EU-OSS noch nicht berechnet")
        status.setObjectName("ossStatus")
        status.setWordWrap(True)
        status.setStyleSheet("font-weight: 700;")
        layout.addWidget(status)
        filing_status = QLabel("Abgabestatus: für diese Berechnung nicht bestätigt")
        filing_status.setObjectName("ossFilingStatus")
        layout.addWidget(filing_status)
        progress = QProgressBar()
        progress.setRange(0, 0)
        progress.setTextVisible(False)
        progress.hide()
        layout.addWidget(progress)
        preview_box = QTextBrowser()
        preview_box.setObjectName("ossSummary")
        preview_box.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
        preview_box.setPlainText("EU-OSS\nNoch nicht berechnet.")

        def fit_summary_width() -> None:
            document = preview_box.document()
            document.setTextWidth(-1)
            margins = preview_box.contentsMargins()
            preview_box.setFixedWidth(
                math.ceil(document.idealWidth()) + margins.left() + margins.right()
                + 24
            )

        fit_summary_width()
        result_columns = QHBoxLayout()
        result_columns.setSpacing(12)
        result_columns.addWidget(preview_box)

        oss_table = DataTable(self._OSS_COLUMNS)
        oss_table.apply_compact_density()
        oss_table.setObjectName("ossTable")
        oss_table.setMinimumHeight(170)
        oss_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        oss_table.horizontalHeader().setStretchLastSection(True)
        result_columns.addWidget(oss_table, 1)
        layout.addLayout(result_columns, 1)

        drilldown = CollapsibleDetails("Belege zur ausgewählten Steuergruppe")
        drilldown_box = drilldown.content
        drilldown_box.setPlaceholderText("Zeile auswaehlen, um die Belege zu sehen.")
        drilldown_box.setMaximumHeight(140)
        warnings_detail = CollapsibleDetails("Hinweise")
        technical_detail = CollapsibleDetails("Technische Details / XML")
        layout.addWidget(warnings_detail)
        layout.addWidget(drilldown)
        layout.addWidget(technical_detail)
        layout.addWidget(info)

        buttons = QHBoxLayout()
        preview = ActionButton("EU-OSS berechnen", "chart", role="primary")
        refresh = ActionButton("sevDesk laden", "refresh", role="secondary")
        export = ActionButton("XML speichern", "save", role="secondary")
        payment_button = ActionButton("Zahlungsauftrag", "wallet", role="warning")
        payment_button.setToolTip("Erzeugt nur einen prüfbaren Zahlungsfall; keine Überweisung")
        payment_button.setEnabled(False)
        mark_submitted = ActionButton("Abgabe markieren", "check", role="secondary")
        mark_submitted.setEnabled(False)
        mark_submitted.setToolTip("Berechnung als im EU-OSS-Portal abgegeben markieren")
        portal = ActionButton("EU-OSS", "external", role="secondary")
        portal.setToolTip("EU-OSS-Portal im Browser öffnen")
        buttons.addWidget(preview)
        buttons.addWidget(refresh)
        buttons.addWidget(export)
        buttons.addWidget(payment_button)
        buttons.addWidget(mark_submitted)
        buttons.addWidget(portal)
        buttons.addStretch()
        layout.insertLayout(4, buttons)

        latest_result: OssQuarterResult | None = None
        latest_export: OssXmlExport | None = None

        def selected_quarter() -> int:
            value = quarter.currentData()
            return int(value) if value is not None else 1

        def result_rows(res: OssQuarterResult) -> list[dict[str, object]]:
            rows: list[dict[str, object]] = []
            for line in [*res.goods_lines, *res.service_lines]:
                rows.append(
                    {
                        "Land": f"{line.country_code} {line.country_name}",
                        "Satz": f"{line.vat_rate} %",
                        "Art": "Waren" if line.goods else "Leistungen",
                        "Brutto": _format_euro(str(tax_amount(line.taxable_amount) + tax_amount(line.tax_amount))),
                        "Netto": _format_euro(line.taxable_amount),
                        "Steuer": _format_euro(line.tax_amount),
                        "Belege": str(len(line.source_docs)),
                        "__docs": list(line.source_docs),
                        "__align__Brutto": "right",
                        "__align__Netto": "right",
                        "__align__Steuer": "right",
                        "__align__Belege": "right",
                        "__sort__Netto": float(str(line.taxable_amount).replace(",", ".")),
                        "__sort__Brutto": float(tax_amount(line.taxable_amount) + tax_amount(line.tax_amount)),
                        "__sort__Steuer": float(str(line.tax_amount).replace(",", ".")),
                        "__sort__Belege": len(line.source_docs),
                    }
                )
            return rows

        def apply_result(res: OssQuarterResult) -> None:
            nonlocal latest_result
            latest_result = res
            preview_box.setHtml(oss_summary_html(res))
            fit_summary_width()
            status.setText(
                f"XML-Export blockiert: {len(res.blocking)} fachliche Prüfungen erforderlich."
                if res.blocking else "Berechnet · keine blockierenden Datenfehler · Portalprüfung vor Abgabe erforderlich."
            )
            warnings_detail.set_text("\n".join([*res.blocking, *res.warnings]), count=len(res.warnings))
            technical_detail.set_text(oss.render_preview_text(res))
            oss_table.set_data(result_rows(res))
            drilldown_box.clear()
            export.setEnabled(not res.blocking)
            mark_submitted.setEnabled(not res.blocking)
            update_oss_filing_status(res)

        def update_oss_filing_status(res: OssQuarterResult | None) -> None:
            if res is None:
                filing_status.setText("Abgabestatus: für diese Berechnung nicht bestätigt")
                return
            try:
                recorded = oss.get_filing_status(res)
            except (OSError, sqlite3.Error, ValueError) as exc:
                logger.exception("Could not load EU-OSS filing status")
                filing_status.setText(f"Abgabestatus konnte nicht geladen werden: {exc}")
                return
            if not isinstance(recorded, FilingStatus):
                filing_status.setText("Abgabestatus: für diese Berechnung nicht bestätigt")
                return
            submitted_at = datetime.fromtimestamp(recorded.confirmed_at).astimezone().strftime("%d.%m.%Y %H:%M")
            filing_status.setText(f"Abgabestatus: im Portal abgegeben am {submitted_at}")

        def show_selected_drilldown() -> None:
            row = oss_table.selected_row_data()
            if not row:
                return
            docs = row.get("__docs")
            doc_lines = [str(item) for item in docs] if isinstance(docs, list) else []
            drilldown_box.setPlainText(
                "\n".join([
                    f"{row.get('Land', '')} / {row.get('Satz', '')} / {row.get('Art', '')}",
                    f"Netto: {row.get('Netto', '')}",
                    f"Steuer: {row.get('Steuer', '')}",
                    "",
                    "Belege:",
                    *(f"- {doc}" for doc in doc_lines),
                ]).strip()
            )

        def on_preview(*, refresh_data: bool = False) -> None:
            if self._oss_worker is not None and self._oss_worker.isRunning():
                return
            selected_year = year.value()
            selected_quarter_value = selected_quarter()
            preview.setEnabled(False)
            refresh.setEnabled(False)
            export.setEnabled(False)
            mark_submitted.setEnabled(False)
            preview.setText("Berechne..." if not refresh_data else "Lade...")
            year.setEnabled(False)
            quarter.setEnabled(False)
            status.setText("EU-OSS wird berechnet …")
            progress.show()

            def job() -> OssQuarterResult:
                return oss.calculate_quarter(selected_year, selected_quarter_value, refresh=refresh_data)

            self._oss_worker = BackgroundWorker(job)

            def on_result(res: object) -> None:
                if not isinstance(res, OssQuarterResult):
                    return
                apply_result(res)

            self._oss_worker.signals.result.connect(on_result)
            def on_error(exc: object) -> None:
                nonlocal latest_result
                latest_result = None
                status.setText("Berechnung fehlgeschlagen. Keine aktuelle Auswertung verfügbar.")
                preview_box.clear()
                oss_table.set_data([])
                QMessageBox.warning(self, "EU-OSS", f"Fehler: {exc}")

            self._oss_worker.signals.error.connect(on_error)
            self._oss_worker.signals.finished.connect(on_oss_finished)
            self._oss_worker.start()

        def on_export() -> None:
            if self._oss_worker is not None and self._oss_worker.isRunning():
                return
            current_oss_id = oss_id.text().strip()

            selected_path, _ = QFileDialog.getSaveFileName(
                self,
                "EU-OSS XML speichern",
                f"oss_{year.value()}_Q{selected_quarter()}.xml",
                "XML (*.xml);;Alle Dateien (*.*)",
            )
            if not selected_path:
                return
            selected_year = year.value()
            selected_quarter_value = selected_quarter()
            selected_uid = uid_fixed_est.text().strip()
            year.setEnabled(False)
            quarter.setEnabled(False)
            preview.setEnabled(False)
            refresh.setEnabled(False)
            export.setEnabled(False)
            mark_submitted.setEnabled(False)
            export.setText("Exportiere...")
            progress.show()

            def job() -> tuple[OssXmlExport, str]:
                if (
                    latest_result is not None
                    and latest_result.year == selected_year
                    and latest_result.quarter == selected_quarter_value
                ):
                    result = oss.build_xml_export_from_result(
                        latest_result,
                        oss_id=current_oss_id,
                        uid_fixed_est=selected_uid,
                    )
                else:
                    result = oss.build_xml_export(
                        selected_year,
                        selected_quarter_value,
                        oss_id=current_oss_id,
                        uid_fixed_est=selected_uid,
                    )
                Path(selected_path).write_text(result.xml_payload, encoding="utf-8")
                return result, selected_path

            self._oss_worker = BackgroundWorker(job)

            def on_result(payload: object) -> None:
                nonlocal latest_export
                if not isinstance(payload, tuple) or len(payload) != 2:
                    return
                res, saved_path = payload
                if not isinstance(res, OssXmlExport):
                    return
                latest_export = res
                payment_button.setEnabled(tax_amount(res.total_tax_amount) > 0)
                technical_detail.set_text(res.xml_payload)
                OperationResultDialog(self, tone="success", title="EU-OSS-XML gespeichert",
                    summary="EU-OSS-XML gespeichert", context=f"Q{res.quarter}/{res.year} · Steuerbetrag {res.total_tax_amount} EUR",
                    details=f"Datei: {saved_path}\nBerechnungsschlüssel: {res.calculation_hash}\n\nPortalabgabe muss separat bestätigt werden.").exec()

            self._oss_worker.signals.result.connect(on_result)
            self._oss_worker.signals.error.connect(
                lambda exc: QMessageBox.information(self, "EU-OSS", f"Fehler: {exc}")
            )
            self._oss_worker.signals.finished.connect(on_oss_finished)
            self._oss_worker.start()

        def on_send_payment() -> None:
            if latest_export is None:
                return
            export_snapshot = latest_export
            recipient = (os.getenv("XW_OSS_PAYMENT_RECIPIENT", "").strip()
                         or os.getenv("TAX_PAYMENT_RECIPIENT", "").strip()
                         or "Finanzamt Österreich")
            iban = (os.getenv("XW_OSS_PAYMENT_IBAN", "").strip()
                    or os.getenv("TAX_IBAN_EUOSS", "").strip())
            bic = (os.getenv("XW_OSS_PAYMENT_BIC", "").strip()
                   or os.getenv("TAX_BIC_EUOSS", "").strip()
                   or "BUNDATWW")
            reference = build_oss_payment_reference(
                export_snapshot.year, export_snapshot.quarter, os.getenv("TAX_NR_EUOSS", ""))
            amount = tax_amount(export_snapshot.total_tax_amount)
            allocation = build_oss_allocation(export_snapshot.year, export_snapshot.quarter, amount)
            portal_reference = os.getenv("XW_OSS_PAYMENT_REFERENCE", "").strip()
            due_date = (os.getenv("XW_OSS_PAYMENT_DUE_DATE", "").strip()
                        or build_oss_payment_due_date(export_snapshot.year, export_snapshot.quarter))
            if portal_reference and portal_reference not in {reference, allocation}:
                OperationResultDialog(self, tone="warning", title="EU-OSS-Portalreferenz prüfen",
                    summary="Abweichende Portalreferenz",
                    context="Bitte die im Portal ausgewiesenen Zahlungsdaten prüfen. Es wird kein Zahlungsauftrag erzeugt.").exec()
                return
            if not all((recipient, iban, reference, due_date, allocation)):
                OperationResultDialog(self, tone="warning", title="Zahlungsdaten fehlen",
                    summary="Zahlungsdaten sind noch unvollständig",
                    context="OSS-Empfänger, IBAN, separates Abgabenkonto und Fälligkeit müssen konfiguriert sein.").exec()
                return
            payment = TaxPayment("eu_oss", f"{export_snapshot.year}-Q{export_snapshot.quarter}", export_snapshot.calculation_hash,
                recipient, iban, bic, amount, reference, due_date)
            payment_button.setEnabled(False)
            mail_service = self._container.resolve(MailDeliveryService)
            followup_service = self._container.resolve(TaxFollowupService)
            def job() -> None:
                followup_service.send_once(
                    filing_kind="eu_oss",
                    period=f"{export_snapshot.year}-Q{export_snapshot.quarter}",
                    calculation_hash=export_snapshot.calculation_hash,
                    recipient_kind="xw_flow_transfer",
                    send=lambda: mail_service.send_mail(
                        to_email=XW_FLOW_TRANSFER,
                        subject=f"[XW-PAYMENT] Zahlung EU-OSS Q{export_snapshot.quarter}/{export_snapshot.year}",
                        text_body=build_transfer_body(payment),
                        sender_mailbox=TAX_MAIL_SENDER,
                        require_exact_sender=True,
                    ),
                )
            worker = BackgroundWorker(job)
            self._oss_payment_worker = worker
            worker.signals.result.connect(lambda _value: OperationResultDialog(self, tone="success", title="Weitergabe abgeschlossen",
                summary="Zahlungsauftrag an XW-Flow gesendet", context="XW-Flow prüft und dedupliziert den Zahlungsfall.").exec())
            worker.signals.error.connect(lambda exc: OperationResultDialog(self, tone="error", title="Nachricht konnte nicht gesendet werden",
                summary="Zahlungsauftrag konnte nicht gesendet werden", context="Mail-Einstellungen und Zahlungsprofil prüfen.", details=str(exc)).exec())
            def on_finished() -> None:
                self._oss_payment_worker = None
                payment_button.setEnabled(True)

            worker.signals.finished.connect(on_finished)
            worker.start()

        def on_mark_submitted() -> None:
            if latest_result is None or latest_result.blocking:
                return
            if QMessageBox.question(
                self,
                "EU-OSS-Abgabe bestätigen",
                f"Wurde EU-OSS Q{latest_result.quarter}/{latest_result.year} "
                "im Portal erfolgreich abgegeben?\n\n"
                "Nur bei bestätigter Annahme im Portal mit Ja fortfahren.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
            try:
                oss.mark_portal_submission(latest_result)
            except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
                logger.exception("Could not record EU-OSS portal filing confirmation")
                QMessageBox.warning(self, "EU-OSS", f"Abgabestatus konnte nicht gespeichert werden: {exc}")
                return
            update_oss_filing_status(latest_result)

        def on_oss_finished() -> None:
            self._oss_worker = None
            progress.hide()
            preview.setEnabled(True)
            preview.setText("EU-OSS berechnen")
            refresh.setEnabled(True)
            refresh.setText("sevDesk laden")
            export.setEnabled(latest_result is not None and not latest_result.blocking)
            export.setText("XML speichern")
            mark_submitted.setEnabled(latest_result is not None and not latest_result.blocking)
            year.setEnabled(True)
            quarter.setEnabled(True)

        def invalidate_selection() -> None:
            nonlocal latest_result, latest_export
            latest_result = None
            latest_export = None
            status.setText("Zeitraum geändert. Bitte EU-OSS neu berechnen.")
            preview_box.clear()
            oss_table.set_data([])
            export.setEnabled(False)
            payment_button.setEnabled(False)
            drilldown.set_text("")
            warnings_detail.set_text("")
            technical_detail.set_text("")
            mark_submitted.setEnabled(False)
            update_oss_filing_status(None)

        def on_portal() -> None:
            if not QDesktopServices.openUrl(QUrl(oss.portal_url(test_mode=False))):
                QMessageBox.warning(self, "EU-OSS", "EU-OSS konnte nicht geöffnet werden.")

        preview.clicked.connect(lambda _checked=False: on_preview(refresh_data=False))
        refresh.clicked.connect(lambda _checked=False: on_preview(refresh_data=True))
        export.clicked.connect(on_export)
        payment_button.clicked.connect(on_send_payment)
        mark_submitted.clicked.connect(on_mark_submitted)
        portal.clicked.connect(on_portal)
        oss_table.selectionModel().selectionChanged.connect(lambda *_: show_selected_drilldown())
        year.valueChanged.connect(invalidate_selection)
        quarter.currentIndexChanged.connect(invalidate_selection)
        export.setEnabled(False)
        return page

    def _build_clearing_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        svc: PaymentClearingService = self._container.resolve(PaymentClearingService)
        box = QGroupBox("Zahlungsclearing")
        bl = QVBoxLayout(box)
        bl.addWidget(QLabel(svc.describe()))

        filters = QHBoxLayout()
        self._clearing_search = SearchBar("Suchen (mind. 3 Zeichen)…")
        self._clearing_search.setPlaceholderText("Suchen (Ref, Kunde, Betrag, Hinweis)")
        self._clearing_search.search_changed.connect(lambda _t: self._apply_clearing_filter())
        self._clearing_search.set_suggestion_provider(self._clearing_search_suggestions)
        filters.addWidget(self._clearing_search)
        self._clearing_status_filter = QComboBox()
        self._clearing_status_filter.addItems(["", "offen", "authorized", "zugeordnet", "done"])
        self._clearing_status_filter.currentTextChanged.connect(lambda _t: self._apply_clearing_filter())
        filters.addWidget(self._clearing_status_filter)
        refresh = ActionButton("Aktualisieren", "refresh", role="secondary")
        refresh.clicked.connect(self._load_clearing_rows)
        filters.addWidget(refresh)
        export = ActionButton("CSV", "file", role="secondary")
        export.clicked.connect(self._export_clearing_csv)
        filters.addWidget(export)
        bl.addLayout(filters)

        self._clearing_table = DataTable(self._CLEARING_COLUMNS)
        self._clearing_table.apply_compact_density()
        self._clearing_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._clearing_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self._clearing_table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        bl.addWidget(self._clearing_table)

        self._clearing_status = QLabel("Noch nicht geladen.")
        bl.addWidget(self._clearing_status)
        layout.addWidget(box)
        layout.addStretch()
        self._load_clearing_rows()
        return page

    def _load_clearing_rows(self) -> None:
        if self._clearing_worker is not None and self._clearing_worker.isRunning():
            return
        svc: PaymentClearingService = self._container.resolve(PaymentClearingService)
        self._clearing_status.setText("Lade Clearing-Daten...")

        def job() -> list[ClearingRow]:
            return svc.list_pending()

        self._clearing_worker = BackgroundWorker(job)
        self._clearing_worker.signals.result.connect(self._on_clearing_loaded)
        self._clearing_worker.signals.error.connect(
            lambda exc: QMessageBox.warning(self, "Clearing", str(exc))
        )
        self._clearing_worker.start()

    def _on_clearing_loaded(self, rows: object) -> None:
        if not isinstance(rows, list):
            return
        self._clearing_rows = [row for row in rows if isinstance(row, ClearingRow)]
        self._clearing_search.refresh_suggestions()
        self._apply_clearing_filter()

    def _apply_clearing_filter(self) -> None:
        svc: PaymentClearingService = self._container.resolve(PaymentClearingService)
        filtered = svc.filter_rows(
            self._clearing_rows,
            needle=self._clearing_search.text(),
            status=self._clearing_status_filter.currentText(),
        )
        self._populate_clearing_table(filtered)
        self._clearing_status.setText(f"{len(filtered)} von {len(self._clearing_rows)} Eintraegen")

    def _populate_clearing_table(self, rows: list[ClearingRow]) -> None:
        payload = [
            {
                "Ref": row.ref,
                "Kunde": row.customer,
                "Betrag": row.amount,
                "Status": row.status,
                "Hinweis": row.note,
                "__align__Betrag": "right",
            }
            for row in rows
        ]
        self._clearing_table.set_data(payload)

    def _export_clearing_csv(self) -> None:
        if self._export_worker is not None and self._export_worker.isRunning():
            return
        svc: PaymentClearingService = self._container.resolve(PaymentClearingService)
        rows = svc.filter_rows(
            self._clearing_rows,
            needle=self._clearing_search.text(),
            status=self._clearing_status_filter.currentText(),
        )
        payload = svc.export_csv(rows)
        path, _ = QFileDialog.getSaveFileName(self, "Clearing CSV speichern", "clearing.csv", "CSV (*.csv)")
        if not path:
            return

        def job() -> str:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(payload)
            return path

        self._export_worker = BackgroundWorker(job)
        self._export_worker.signals.result.connect(lambda saved_path: QMessageBox.information(self, "Clearing", f"CSV exportiert:\n{saved_path}"))
        self._export_worker.signals.error.connect(lambda exc: QMessageBox.warning(self, "Clearing", f"CSV-Export fehlgeschlagen: {exc}"))
        self._export_worker.signals.finished.connect(lambda: setattr(self, "_export_worker", None))
        self._export_worker.start()

    def _clearing_search_suggestions(self, query: str) -> list[str]:
        q = query.lower().strip()
        if len(q) < 3:
            return []
        out: list[str] = []
        for row in self._clearing_rows:
            hay = f"{row.ref} {row.customer} {row.amount} {row.status} {row.note}".lower()
            if q in hay:
                out.append(f"{row.ref} - {row.customer}")
        return out
