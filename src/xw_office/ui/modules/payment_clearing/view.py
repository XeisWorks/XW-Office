"""PySide6 payment-clearing workflow."""
from __future__ import annotations

import calendar
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QDate, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDateEdit,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from xw_office.core.worker import BackgroundWorker
from xw_office.services.commission.service import format_euro_amount
from xw_office.services.clearing import (
    BookingBatchResult,
    ClearingAnalysis,
    ClearingCandidate,
    MatchStatus,
    PaymentClearingService,
    ResetBatchResult,
)
from xw_office.ui.widgets.actions import ActionButton, style_dialog_buttons
from xw_office.ui.widgets.data_table import DataTable
from xw_office.ui.widgets.search_bar import SearchBar

if TYPE_CHECKING:
    from xw_office.core.container import Container


_GERMAN_MONTH_NAMES = (
    "",
    "Januar",
    "Februar",
    "Maerz",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
)
_OPEN_PROBLEM_STATUSES = {
    MatchStatus.MANUAL, MatchStatus.ERROR, MatchStatus.REFUND_REVIEW, MatchStatus.CANCELLED
}


class PaymentClearingView(QWidget):
    """Analyze many payments, review exceptions, and confirm one booking batch."""

    COL_SELECT = 0
    COL_PROVIDER = 1
    COL_KIND = 2
    COL_DATE = 3
    COL_REF = 4
    COL_ORDER = 5
    COL_INVOICE = 6
    COL_CUSTOMER = 7
    COL_AMOUNT = 8
    COL_STATUS = 9
    COL_REASON = 10
    MONTH_PRESET_COUNT = 5
    DEFAULT_MONTH_PRESET_INDEX = 1

    _TABLE_COLUMNS = [
        "",
        "Provider",
        "Art",
        "Datum",
        "Provider-Ref",
        "Wix",
        "sevDesk",
        "Kunde",
        "Betrag",
        "Status",
        "Hinweis",
    ]

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._service = container.resolve(PaymentClearingService)
        self._worker: BackgroundWorker | None = None
        self._candidates: list[ClearingCandidate] = []
        self._visible_ids: list[str] = []
        self._warning_count = 0
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        title = QLabel("Zahlungsclearing")
        title.setObjectName("desktopPageTitle")
        layout.addWidget(title)
        layout.addWidget(QLabel(self._service.describe()))

        controls = QHBoxLayout()
        today = date.today()
        first_this_month = today.replace(day=1)
        previous_end = first_this_month.fromordinal(first_this_month.toordinal() - 1)
        previous_start = previous_end.replace(day=1)

        controls.addWidget(QLabel("Monat:"))
        self._month_preset = QComboBox()
        self._month_preset.setToolTip(
            "Den laufenden Monat oder einen der letzten fuenf abgeschlossenen Monate direkt auswaehlen."
        )
        for month_start in self._recent_month_starts(today):
            self._month_preset.addItem(self._month_label(month_start), month_start.isoformat())
        self._month_preset.currentIndexChanged.connect(self._apply_month_preset)
        controls.addWidget(self._month_preset)

        controls.addWidget(QLabel("Von:"))
        self._start = QDateEdit()
        self._start.setCalendarPopup(True)
        controls.addWidget(self._start)
        controls.addWidget(QLabel("Bis:"))
        self._end = QDateEdit()
        self._end.setCalendarPopup(True)
        controls.addWidget(self._end)
        self._start.setDate(QDate(previous_start.year, previous_start.month, previous_start.day))
        self._end.setDate(QDate(previous_end.year, previous_end.month, previous_end.day))
        self._month_preset.setCurrentIndex(self.DEFAULT_MONTH_PRESET_INDEX)

        self._analyze_btn = ActionButton("Analyse", "search", role="primary")
        self._analyze_btn.setToolTip("Zahlungen im gewaehlten Zeitraum mit Wix und sevDesk abgleichen.")
        self._analyze_btn.clicked.connect(self._analyze)
        controls.addWidget(self._analyze_btn)
        self._stop_btn = ActionButton("STOP", "stop", role="secondary")
        self._stop_btn.setToolTip("Laufende Analyse, Buchung oder Reset abbrechen.")
        self._stop_btn.clicked.connect(self._stop_worker)
        controls.addWidget(self._stop_btn)
        booking_row = QHBoxLayout()
        self._select_all_btn = ActionButton("Buchbare markieren", "check", role="secondary")
        self._select_all_btn.setToolTip("Alle automatisch buchbaren Zeilen markieren.")
        self._select_all_btn.clicked.connect(lambda: self._set_all_bookable(True))
        booking_row.addWidget(self._select_all_btn)
        self._clear_selection_btn = ActionButton("Auswahl löschen", "close", role="secondary")
        self._clear_selection_btn.setToolTip("Alle Markierungen in der aktuellen Analyse entfernen.")
        self._clear_selection_btn.clicked.connect(lambda: self._set_all_bookable(False))
        booking_row.addWidget(self._clear_selection_btn)
        self._reset_month_btn = ActionButton("Monat zurücksetzen", "refund", role="danger")
        self._reset_month_btn.setToolTip(
            "Korrekturwerkzeug: Clearing-Banktransaktionen eines Monats von Status 200 auf 100 zuruecksetzen. "
            "Das ist nicht der Rechnungsstatus."
        )
        self._reset_month_btn.clicked.connect(self._reset_month_transactions)
        booking_row.addWidget(self._reset_month_btn)
        self._book_btn = ActionButton("Auswahl buchen", "wallet", role="primary")
        self._book_btn.setToolTip("Markierte buchbare Zeilen gesammelt in sevDesk buchen/importieren.")
        self._book_btn.clicked.connect(self._book)
        booking_row.addStretch()
        booking_row.addWidget(self._book_btn)
        controls.addStretch()
        layout.addLayout(controls)
        layout.addLayout(booking_row)

        filter_row = QHBoxLayout()
        self._search = SearchBar("Provider, Referenz, Bestellung, Rechnung oder Kunde")
        self._search.search_changed.connect(lambda _text: self._refresh_table(update_summary=True))
        filter_row.addWidget(self._search)
        self._status_filter = QComboBox()
        self._status_filter.addItem("Alle Vorgaenge", "all")
        self._status_filter.addItem("Offene Probleme", "open")
        self._status_filter.addItem("Buchbar", "bookable")
        self._status_filter.addItem("Erledigt", "done")
        self._status_filter.setToolTip("Alle Vorgaenge anzeigen oder gezielt nach Status filtern.")
        self._status_filter.currentIndexChanged.connect(lambda _index: self._refresh_table(update_summary=True))
        filter_row.addWidget(self._status_filter)
        self._manual_btn = ActionButton("Rechnung zuordnen", "file", role="secondary")
        self._manual_btn.setToolTip("Dem markierten offenen Fall manuell eine sevDesk-Rechnung zuordnen.")
        self._manual_btn.clicked.connect(self._assign_invoice)
        filter_row.addWidget(self._manual_btn)
        self._open_invoice_btn = ActionButton("sevDesk", "external", role="secondary")
        self._open_invoice_btn.setToolTip("Die bereits gefundene Rechnung zur Korrektur in sevDesk oeffnen.")
        self._open_invoice_btn.clicked.connect(self._open_invoice_in_sevdesk)
        filter_row.addWidget(self._open_invoice_btn)
        self._recheck_btn = ActionButton("Erneut prüfen", "refresh", role="secondary")
        self._recheck_btn.setToolTip(
            "Die markierte Zahlung nach einer Rechnungskorrektur erneut gegen sevDesk pruefen."
        )
        self._recheck_btn.clicked.connect(self._recheck_invoice)
        filter_row.addWidget(self._recheck_btn)
        layout.addLayout(filter_row)

        self._table = DataTable(self._TABLE_COLUMNS)
        self._table.apply_compact_density()
        self._table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self._table.clicked.connect(self._on_table_clicked)
        header = self._table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(self.COL_SELECT, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(self.COL_SELECT, 30)
        for column, width in ((1, 80), (2, 78), (3, 104), (4, 108), (5, 65), (6, 92), (8, 110), (9, 128)):
            header.resizeSection(column, width)
        header.setSectionResizeMode(self.COL_CUSTOMER, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_REASON, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._table)

        self._summary = QLabel("Noch keine Analyse ausgefuehrt.")
        layout.addWidget(self._summary)
        self._set_running(False)

    @classmethod
    def _recent_month_starts(cls, today: date) -> list[date]:
        first_this_month = today.replace(day=1)
        return [
            cls._shift_month(first_this_month, -offset)
            for offset in range(cls.MONTH_PRESET_COUNT + 1)
        ]

    @staticmethod
    def _shift_month(month_start: date, offset: int) -> date:
        month_index = month_start.year * 12 + month_start.month - 1 + offset
        year, zero_based_month = divmod(month_index, 12)
        return date(year, zero_based_month + 1, 1)

    @staticmethod
    def _month_label(month_start: date) -> str:
        return f"{_GERMAN_MONTH_NAMES[month_start.month]} {month_start.year}"

    def _apply_month_preset(self) -> None:
        month_value = self._month_preset.currentData()
        if not isinstance(month_value, str):
            return
        month_start = date.fromisoformat(month_value)
        month_last_day = calendar.monthrange(month_start.year, month_start.month)[1]
        month_end = date(month_start.year, month_start.month, month_last_day)
        self._start.setDate(QDate(month_start.year, month_start.month, month_start.day))
        self._end.setDate(QDate(month_end.year, month_end.month, month_end.day))

    def _set_running(self, running: bool) -> None:
        self._analyze_btn.setEnabled(not running)
        self._stop_btn.setEnabled(running)
        self._book_btn.setEnabled(not running and bool(self._candidates))
        self._reset_month_btn.setEnabled(not running)
        self._manual_btn.setEnabled(not running and bool(self._candidates))
        self._open_invoice_btn.setEnabled(not running and bool(self._candidates))
        self._recheck_btn.setEnabled(not running and bool(self._candidates))
        self._select_all_btn.setEnabled(not running and bool(self._candidates))
        self._clear_selection_btn.setEnabled(not running and bool(self._candidates))

    def _stop_worker(self) -> None:
        if self._worker is None or not self._worker.isRunning():
            return
        self._worker.cancel()
        self._summary.setText("STOP angefordert. Laufende Aktion wird beendet...")

    def _emit_worker_progress(self, value: int, text: str) -> None:
        worker = self._worker
        if worker is not None:
            worker.signals.progress.emit(value, text)

    def _is_cancelled(self) -> bool:
        return self._worker is not None and self._worker.cancelled

    def _analyze(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        start = cast(date, self._start.date().toPython())
        end = cast(date, self._end.date().toPython())
        if start > end:
            QMessageBox.warning(self, "Zahlungsclearing", "Das Startdatum liegt nach dem Enddatum.")
            return
        self._set_running(True)
        self._summary.setText("Analyse wird vorbereitet...")

        def job() -> ClearingAnalysis:
            return self._service.analyze(
                start,
                end,
                progress=self._emit_worker_progress,
                cancelled=self._is_cancelled,
            )

        self._worker = BackgroundWorker(job)
        self._worker.signals.progress.connect(
            lambda value, text: self._summary.setText(f"{text} ({value} %)")
        )
        self._worker.signals.result.connect(self._on_analysis)
        self._worker.signals.error.connect(
            lambda exc: QMessageBox.critical(self, "Zahlungsclearing", str(exc))
        )
        self._worker.signals.finished.connect(lambda: self._set_running(False))
        self._worker.start()

    def _on_analysis(self, result: object) -> None:
        if not isinstance(result, ClearingAnalysis):
            return
        self._candidates = list(result.candidates)
        self._warning_count = len(result.warnings)
        self._summary.setToolTip("\n".join(result.warnings))
        self._refresh_table(update_summary=True)

    def _update_analysis_summary(self) -> None:
        ready_count = sum(row.status == MatchStatus.READY for row in self._candidates)
        open_count = sum(row.status in _OPEN_PROBLEM_STATUSES for row in self._candidates)
        warning = f" | Warnungen: {self._warning_count}" if self._warning_count else ""
        self._summary.setText(
            f"{len(self._visible_ids)} sichtbar von {len(self._candidates)} Vorgangen | "
            f"{ready_count} automatisch buchbar | {open_count} offen | "
            f"Filter: {self._status_filter.currentText()}{warning}"
        )

    def _filtered(self) -> list[ClearingCandidate]:
        mode = str(self._status_filter.currentData() or "open")
        if mode == "open":
            candidates = [row for row in self._candidates if row.status in _OPEN_PROBLEM_STATUSES]
        elif mode == "bookable":
            candidates = [row for row in self._candidates if row.is_bookable]
        elif mode == "done":
            candidates = [
                row
                for row in self._candidates
                if row.status in {MatchStatus.ALREADY_BOOKED, MatchStatus.BOOKED}
            ]
        else:
            candidates = list(self._candidates)
        needle = self._search.text().casefold().strip()
        if not needle:
            return candidates
        return [
            row
            for row in candidates
            if needle
            in " ".join(
                (
                    row.provider,
                    row.kind.value,
                    row.provider_ref,
                    row.order_number,
                    row.invoice_number,
                    row.customer,
                    row.status.value,
                    row.reason,
                )
            ).casefold()
        ]

    def _refresh_table(self, *, update_summary: bool = False) -> None:
        rows = self._filtered()
        self._visible_ids = [row.candidate_id for row in rows]
        table_rows: list[dict[str, object]] = []
        for row in rows:
            table_rows.append(
                {
                    "": "☑" if row.selected else ("☐" if row.is_bookable else "·"),
                    "Provider": row.provider.title(),
                    "Art": row.kind.value,
                    "Datum": row.payment_date.strftime("%d.%m.%Y"),
                    "Provider-Ref": row.provider_ref,
                    "Wix": row.order_number,
                    "sevDesk": row.invoice_number,
                    "Kunde": row.customer,
                    "Betrag": format_euro_amount(row.amount),
                    "Status": row.status.value,
                    "Hinweis": row.reason,
                    "__candidate_id__": row.candidate_id,
                    "__bookable__": row.is_bookable,
                    "__align__": "center",
                    "__align__Betrag": "right",
                    "__sort__Betrag": row.amount,
                    "__tooltip__Provider-Ref": row.provider_ref,
                    "__tooltip__Kunde": row.customer,
                    "__tooltip__Status": row.status.value,
                    "__tooltip__Hinweis": row.reason,
                }
            )
            if row.status in {MatchStatus.READY, MatchStatus.BOOKED, MatchStatus.ALREADY_BOOKED}:
                table_rows[-1]["__semantic__Status"] = "success"
            if row.status in {MatchStatus.MANUAL, MatchStatus.ERROR, MatchStatus.REFUND_REVIEW}:
                tone = "danger" if row.status == MatchStatus.ERROR else "warning"
                table_rows[-1]["__semantic__Status"] = tone
                table_rows[-1]["__semantic__Betrag"] = tone
                table_rows[-1]["__tooltip__Hinweis"] = (
                    f"{row.reason}\n\nRechnung in sevDesk korrigieren und danach Erneut pruefen ausfuehren."
                    if row.invoice_id is not None
                    else row.reason
                )
        self._table.set_data(table_rows)
        if update_summary:
            self._update_analysis_summary()

    def _on_table_clicked(self, index: object) -> None:
        if not hasattr(index, "column") or int(index.column()) != self.COL_SELECT:
            return
        row_data = self._table.selected_row_data() or {}
        candidate_id = str(row_data.get("__candidate_id__") or "")
        if not candidate_id or not bool(row_data.get("__bookable__")):
            return
        self._candidates = [
            replace(row, selected=not row.selected) if row.candidate_id == candidate_id and row.is_bookable else row
            for row in self._candidates
        ]
        self._refresh_table()

    def _set_all_bookable(self, selected: bool) -> None:
        self._candidates = [
            replace(row, selected=selected) if row.is_bookable else replace(row, selected=False)
            for row in self._candidates
        ]
        self._refresh_table()

    def _selected_candidate(self) -> ClearingCandidate | None:
        row_index = self._table.selected_source_row()
        if row_index is None or row_index < 0 or row_index >= len(self._visible_ids):
            return None
        candidate_id = self._visible_ids[row_index]
        return next((row for row in self._candidates if row.candidate_id == candidate_id), None)

    def _assign_invoice(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            QMessageBox.information(self, "Zahlungsclearing", "Bitte zuerst eine Zeile markieren.")
            return
        invoice_number, accepted = QInputDialog.getText(
            self,
            "Rechnung zuordnen",
            "sevDesk-Rechnungsnummer:",
            text=candidate.invoice_number,
        )
        if not accepted or not invoice_number.strip():
            return
        if self._worker is not None and self._worker.isRunning():
            return
        normalized_invoice = invoice_number.strip()
        self._set_running(True)
        self._summary.setText("Rechnung wird zugeordnet...")

        def job() -> ClearingCandidate:
            return self._service.assign_invoice(candidate, normalized_invoice)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_invoice_assigned)
        self._worker.signals.error.connect(
            lambda exc: QMessageBox.warning(self, "Zahlungsclearing", str(exc))
        )
        self._worker.signals.finished.connect(lambda: self._set_running(False))
        self._worker.start()

    def _on_invoice_assigned(self, payload: object) -> None:
        if not isinstance(payload, ClearingCandidate):
            return
        updated = payload
        candidate_id = updated.candidate_id
        self._candidates = [
            updated if row.candidate_id == candidate_id else row for row in self._candidates
        ]
        bookable_index = self._status_filter.findData("bookable")
        if bookable_index >= 0:
            self._status_filter.setCurrentIndex(bookable_index)
        self._refresh_table()
        self._summary.setText(f"Rechnung {updated.invoice_number} wurde zugeordnet.")

    def _open_invoice_in_sevdesk(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            QMessageBox.information(self, "Zahlungsclearing", "Bitte zuerst eine Zeile markieren.")
            return
        if candidate.invoice_id is None:
            QMessageBox.information(
                self,
                "Zahlungsclearing",
                "Zu diesem Fall wurde noch keine sevDesk-Rechnung gefunden. Bitte ASSIGN: Rechnung verwenden.",
            )
            return
        base = str(
            self._container.config.sevdesk.base_url or "https://my.sevdesk.de/api/v1"
        ).strip().rstrip("/")
        if base.endswith("/api/v1"):
            base = base[:-7]
        QDesktopServices.openUrl(QUrl(f"{base}/#/invoices/{candidate.invoice_id}"))

    def _recheck_invoice(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            QMessageBox.information(self, "Zahlungsclearing", "Bitte zuerst eine Zeile markieren.")
            return
        if not candidate.invoice_number.strip():
            QMessageBox.information(
                self,
                "Zahlungsclearing",
                "Es ist noch keine Rechnung zugeordnet. Bitte zuerst ASSIGN: Rechnung verwenden.",
            )
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._set_running(True)
        self._summary.setText(f"Rechnung {candidate.invoice_number} wird erneut geprueft...")

        def job() -> ClearingCandidate:
            return self._service.assign_invoice(candidate, candidate.invoice_number)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_invoice_rechecked)
        self._worker.signals.error.connect(
            lambda exc: QMessageBox.warning(
                self,
                "Zahlungsclearing",
                f"Rechnung ist noch nicht buchbar:\n\n{exc}",
            )
        )
        self._worker.signals.finished.connect(lambda: self._set_running(False))
        self._worker.start()

    def _on_invoice_rechecked(self, payload: object) -> None:
        if not isinstance(payload, ClearingCandidate):
            return
        updated = payload
        self._candidates = [
            updated if row.candidate_id == updated.candidate_id else row for row in self._candidates
        ]
        bookable_index = self._status_filter.findData("bookable")
        if bookable_index >= 0:
            self._status_filter.setCurrentIndex(bookable_index)
        self._refresh_table()
        self._summary.setText(
            f"Rechnung {updated.invoice_number} passt jetzt zur Zahlung und ist zur Buchung markiert."
        )

    def _pick_month(self) -> date | None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Monat waehlen")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Bitte den Monat fuer den Reset waehlen."))
        picker = QDateEdit()
        picker.setCalendarPopup(True)
        picker.setDisplayFormat("MMMM yyyy")
        today = date.today()
        picker.setDate(QDate(today.year, today.month, 1))
        layout.addWidget(picker)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        style_dialog_buttons(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        selected = cast(date, picker.date().toPython())
        return date(selected.year, selected.month, 1)

    def _reset_month_transactions(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        month_start = self._pick_month()
        if month_start is None:
            return
        month_last_day = calendar.monthrange(month_start.year, month_start.month)[1]
        month_end = date(month_start.year, month_start.month, month_last_day)
        answer = QMessageBox.question(
            self,
            "RESET: Month",
            (
                "Alle eindeutig als Zahlungsclearing markierten sevDesk-Banktransaktionen "
                f"mit Transaktionsstatus 200 im {month_start:%m.%Y} auf 100 zuruecksetzen?\n\n"
                "Hinweis: Das betrifft CheckAccountTransaction, nicht den Rechnungsstatus."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_running(True)
        self._summary.setText("Monats-Reset wird vorbereitet...")

        def job() -> ResetBatchResult:
            return self._service.reset_transactions_in_range(
                month_start,
                month_end,
                progress=self._emit_worker_progress,
                cancelled=self._is_cancelled,
            )

        self._worker = BackgroundWorker(job, publish_result_on_cancel=True)
        self._worker.signals.progress.connect(
            lambda value, text: self._summary.setText(f"{text} ({value} %)")
        )
        self._worker.signals.result.connect(self._on_reset_result)
        self._worker.signals.error.connect(
            lambda exc: QMessageBox.critical(self, "Zahlungsclearing", str(exc))
        )
        self._worker.signals.finished.connect(lambda: self._set_running(False))
        self._worker.start()

    def _book(self) -> None:
        selected = [row for row in self._candidates if row.selected and row.is_bookable]
        if not selected:
            QMessageBox.information(self, "Zahlungsclearing", "Es sind keine buchbaren Zeilen ausgewaehlt.")
            return
        answer = QMessageBox.question(
            self,
            "Zahlungen gesammelt buchen",
            f"{len(selected)} Vorgange jetzt verbindlich in sevDesk buchen/importieren?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_running(True)

        def job() -> BookingBatchResult:
            return self._service.book_selected(
                self._candidates,
                progress=self._emit_worker_progress,
                cancelled=self._is_cancelled,
            )

        self._worker = BackgroundWorker(job, publish_result_on_cancel=True)
        self._worker.signals.progress.connect(
            lambda value, text: self._summary.setText(f"{text} ({value} %)")
        )
        self._worker.signals.result.connect(self._on_booking_result)
        self._worker.signals.error.connect(
            lambda exc: QMessageBox.critical(self, "Zahlungsclearing", str(exc))
        )
        self._worker.signals.finished.connect(lambda: self._set_running(False))
        self._worker.start()

    def _on_booking_result(self, result: object) -> None:
        if not isinstance(result, BookingBatchResult):
            return
        by_id = {item.candidate_id: item for item in result.items}
        self._candidates = [
            replace(
                row,
                selected=False,
                status=by_id[row.candidate_id].status,
                reason=by_id[row.candidate_id].message,
                transaction_id=by_id[row.candidate_id].transaction_id,
            )
            if row.candidate_id in by_id
            else row
            for row in self._candidates
        ]
        self._refresh_table()
        self._summary.setText(
            f"Buchung {'abgebrochen' if result.cancelled else 'abgeschlossen'}: "
            f"{result.success_count} erfolgreich, {result.failure_count} fehlgeschlagen, "
            f"{result.cancelled_count} nicht ausgefuehrt."
        )
        if result.warnings:
            QMessageBox.warning(self, "Zahlungsclearing", "\n".join(result.warnings))
        QMessageBox.information(self, "Zahlungsclearing", self._summary.text())

    def _on_reset_result(self, result: object) -> None:
        if not isinstance(result, ResetBatchResult):
            return
        if result.cancelled:
            QMessageBox.information(
                self, "Zahlungsclearing",
                f"Reset abgebrochen. {len(result.items)} Vorgange bereits bearbeitet.",
            )
        failures = [item for item in result.items if not item.success]
        if failures:
            message = "\n".join(f"{item.transaction_id}: {item.message}" for item in failures[:20])
            self._summary.setText(
                f"Monats-Reset abgeschlossen: {result.success_count} erfolgreich, {result.failure_count} fehlgeschlagen."
            )
            QMessageBox.warning(self, "Zahlungsclearing", self._summary.text() + ("\n\n" + message if message else ""))
            return
        self._summary.setText(
            f"Clearing-Reset abgeschlossen: {result.success_count} Transaktionen auf 100 gesetzt."
        )
        QMessageBox.information(self, "Zahlungsclearing", self._summary.text())

    def has_active_flow(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def request_shutdown(self) -> None:
        """Cancel an active operation; the main window waits asynchronously."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()

    def shutdown_complete(self) -> bool:
        return self._worker is None or not self._worker.isRunning()
