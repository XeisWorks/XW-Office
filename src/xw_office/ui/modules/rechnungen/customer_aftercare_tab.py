"""Embedded Nachlieferungen tab for the OFFENE SENDUNGEN dashboard."""

from __future__ import annotations

from collections.abc import Callable
import datetime
import json
import logging
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from xw_office.models.customer_aftercare import WRONG_ITEM_KEPT, CustomerAftercareCase, CustomerAftercareItem
from xw_office.repositories.customer_aftercare import CustomerAftercareRepository
from xw_office.services.customer_aftercare.service import CustomerAftercareService
from xw_office.services.printing.label_printer import LabelPrinter
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.sevdesk.invoice_client import InvoiceClient
from xw_office.services.sendungen.service import OffeneSendungenService, SendungProductLine
from xw_office.core.worker import BackgroundWorker
from xw_office.ui.modules.rechnungen.redelivery_dialog import RedeliveryDialog
from xw_office.ui.modules.rechnungen.shipment_overview import redelivery_cases
from xw_office.ui.widgets.actions import ActionButton


_STATUS_LABELS = {
    "PENDING_REVIEW": "ZU PRÜFEN",
    "WAITING": "WARTET",
    "TRIGGERED": "FÄLLIG",
    "SNOOZED": "GESNOOZT",
    "RESOLVED": "ERLEDIGT",
    "CANCELLED": "STORNIERT",
    "IGNORED": "IGNORIERT",
}

logger = logging.getLogger(__name__)


def _address_lines(case: CustomerAftercareCase) -> list[str]:
    try:
        raw = json.loads(case.address_lines_json or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    return [str(line).strip() for line in raw if str(line).strip()]


class CustomerAftercareTab(QWidget):
    """All aftercare cases with source context, item editing and snooze actions."""

    def __init__(self, container: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ui_alive = True
        self.destroyed.connect(lambda *_args: setattr(self, "_ui_alive", False))
        self._container = container
        self._service: CustomerAftercareService | None = None
        self._cases: list[CustomerAftercareCase] = []
        self._items: list[CustomerAftercareItem] = []
        self._items_loaded_case_id = ""
        self._initial_case_id = ""
        self._selection_seq = 0
        self._read_workers: list[BackgroundWorker] = []
        self._refresh_worker: BackgroundWorker | None = None
        self._refresh_pending = False
        self._case_action_worker: BackgroundWorker | None = None
        self._case_action_succeeded = False
        self._invoice_worker: BackgroundWorker | None = None
        self._dispatch_worker: BackgroundWorker | None = None
        self._build_ui()
        self._set_case_actions_enabled(False)
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self._count = QLabel("-")
        top.addWidget(self._count, stretch=1)
        self._refresh_button = ActionButton("Aktualisieren", "refresh")
        self._refresh_button.clicked.connect(self.refresh)
        top.addWidget(self._refresh_button)
        root.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self._list = QListWidget()
        self._list.setObjectName("customerAftercareList")
        self._list.setMinimumWidth(210)
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.currentRowChanged.connect(self._select)
        splitter.addWidget(self._list)

        detail = QWidget()
        detail_lay = QVBoxLayout(detail)
        self._meta = QLabel("Keine Nachlieferung ausgewählt")
        self._meta.setTextFormat(Qt.TextFormat.PlainText)
        self._meta.setWordWrap(True)
        self._meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        facts = QScrollArea()
        facts.setWidgetResizable(True)
        facts.setMaximumHeight(175)
        facts.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        facts.setWidget(self._meta)
        detail_lay.addWidget(facts)
        detail_lay.addWidget(QLabel("INS PAKET · NACHLIEFERUNG"))
        self._positions = QPlainTextEdit()
        self._positions.setReadOnly(True)
        self._positions.setMaximumHeight(180)
        detail_lay.addWidget(self._positions)
        detail_lay.addWidget(QLabel("MAILVERLAUF"))
        self._mail = QPlainTextEdit()
        self._mail.setReadOnly(True)
        detail_lay.addWidget(self._mail, stretch=1)
        self._ai = QLabel("")
        self._ai.setTextFormat(Qt.TextFormat.PlainText)
        self._ai.setMaximumHeight(48)
        self._ai.setWordWrap(True)
        detail_lay.addWidget(self._ai)

        self._add_actions(detail_lay)
        splitter.addWidget(detail)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 5)
        root.addWidget(splitter)

    def _add_actions(self, detail_lay: QVBoxLayout) -> None:
        actions = QHBoxLayout()
        self._btn_edit = ActionButton("Versand bearbeiten", "settings", role="primary")
        self._btn_invoice = ActionButton("Originalrechnung", "eye")
        self._btn_later = ActionButton("Später", "next")
        self._btn_immediate = ActionButton("Sofort aktivieren", "send", role="warning")
        for button, callback in (
            (self._btn_edit, self._edit),
            (self._btn_invoice, self._show_invoice),
            (self._btn_later, self._snooze),
            (self._btn_immediate, self._immediate),
        ):
            button.clicked.connect(callback)
            actions.addWidget(button)
        actions.addStretch(1)
        detail_lay.addLayout(actions)

        dispatch_actions = QHBoxLayout()
        self._btn_delivery_show = ActionButton("Lieferschein anzeigen", "eye")
        self._btn_delivery_show.setToolTip(
            "Erstellt den Lieferschein im selben Layout wie OFFENE SENDUNGEN"
        )
        self._btn_delivery_show.clicked.connect(self._show_delivery_note)
        dispatch_actions.addWidget(self._btn_delivery_show)
        self._btn_delivery_print = ActionButton("Lieferschein drucken", "print")
        self._btn_delivery_print.setToolTip(
            "Druckt den Lieferschein über den Rechnungsdrucker"
        )
        self._btn_delivery_print.clicked.connect(self._print_delivery_note)
        dispatch_actions.addWidget(self._btn_delivery_print)
        self._btn_label_print = ActionButton("Label drucken", "print")
        self._btn_label_print.setToolTip("Druckt ein Versandlabel mit der bestätigten Lieferadresse")
        self._btn_label_print.clicked.connect(self._print_label)
        dispatch_actions.addWidget(self._btn_label_print)
        dispatch_actions.addStretch(1)
        self._btn_resolve = ActionButton("Erledigt", "check")
        self._btn_resolve.clicked.connect(self._resolve)
        dispatch_actions.addWidget(self._btn_resolve)
        self._btn_cancel = ActionButton("Stornieren", "close", role="danger")
        self._btn_cancel.clicked.connect(self._cancel)
        dispatch_actions.addWidget(self._btn_cancel)
        detail_lay.addLayout(dispatch_actions)

    def select_case(self, case_id: str) -> None:
        self._initial_case_id = case_id
        for row, case in enumerate(self._cases):
            if case_id in (str(case.id), case.dispatch_id):
                self._list.setCurrentRow(row)
                self._initial_case_id = ""
                break

    def refresh(self) -> None:
        current = self._current()
        selected_id = str(current.id) if current is not None else ""
        if self._case_action_worker is not None and self._case_action_worker.isRunning():
            self._refresh_pending = True
            return
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        self._refresh_button.setEnabled(False)
        self._count.setText("Lade Nachlieferungen…")

        container = self._container
        current_service = self._service

        def job() -> tuple[CustomerAftercareService, list[CustomerAftercareCase]]:
            service: CustomerAftercareService = current_service or container.resolve(  # type: ignore[attr-defined]
                CustomerAftercareService
            )
            return service, redelivery_cases(service.list_cases_for_filter("alle"))

        worker = BackgroundWorker(job)
        worker.signals.result.connect(
            lambda payload: self._on_cases_loaded(payload, selected_id)
            if self._ui_alive
            else None
        )
        worker.signals.error.connect(
            lambda exc: self._on_refresh_error(exc) if self._ui_alive else None
        )

        def finished(current_worker: BackgroundWorker = worker) -> None:
            if not self._ui_alive:
                return
            if self._refresh_worker is current_worker:
                self._refresh_worker = None
            self._refresh_button.setEnabled(True)
            if self._refresh_pending:
                self._refresh_pending = False
                self.refresh()

        worker.signals.finished.connect(finished)
        self._refresh_worker = worker
        self._track_read_worker(worker)
        worker.start()

    def _on_cases_loaded(self, payload: object, selected_id: str) -> None:
        if not self._ui_alive:
            return
        if not isinstance(payload, tuple) or len(payload) != 2:
            self._count.setText("Fehler: unerwartete Nachlieferungsdaten")
            self._set_case_actions_enabled(False)
            return
        service, cases = payload
        if not isinstance(cases, list) or not all(
            isinstance(case, CustomerAftercareCase) for case in cases
        ):
            self._count.setText("Fehler: unerwartete Nachlieferungsdaten")
            logger.error("Aftercare list worker returned invalid payload: %s", type(payload).__name__)
            self._set_case_actions_enabled(False)
            return
        self._service = service
        self._cases = cases
        selected_id = self._initial_case_id or selected_id
        self._initial_case_id = ""
        self._fill_case_list(selected_id)
        self._count.setText("1 Nachlieferung" if len(self._cases) == 1 else f"{len(self._cases)} Nachlieferungen")
        if not self._cases:
            self._select(-1)

    def _fill_case_list(self, selected_id: str) -> None:
        self._list.clear()
        selected_row = -1
        for row, case in enumerate(self._cases):
            status = _STATUS_LABELS.get(case.status, case.status)
            refs = " / ".join(
                value
                for value in (case.source_invoice_number, case.source_wix_order_number)
                if value
            )
            label = f"[{status}] {case.customer_name or case.customer_email or 'Unbekannt'}"
            if refs:
                label += f" — {refs}"
            if case.trigger_wix_order_number:
                label += f" → Wix #{case.trigger_wix_order_number}"
            item = QListWidgetItem(label)
            item.setToolTip(label)
            item.setData(Qt.ItemDataRole.UserRole, str(case.id))
            self._list.addItem(item)
            if selected_id and selected_id in (str(case.id), case.dispatch_id):
                selected_row = row
        if self._cases:
            self._list.setCurrentRow(selected_row if selected_row >= 0 else 0)

    def _on_refresh_error(self, exc: Exception) -> None:
        if not self._ui_alive:
            return
        self._count.setText(f"Laden fehlgeschlagen: {exc}")
        self._set_case_actions_enabled(False)

    def _track_read_worker(self, worker: BackgroundWorker) -> None:
        self._read_workers.append(worker)
        worker.signals.finished.connect(
            lambda current=worker: self._forget_read_worker(current)
        )

    def _require_service(self) -> CustomerAftercareService:
        service = self._service
        if service is None:
            raise RuntimeError("Lieferkorrektur-Service ist noch nicht geladen")
        return service

    def _forget_read_worker(self, worker: BackgroundWorker) -> None:
        if worker in self._read_workers:
            self._read_workers.remove(worker)

    def _set_case_actions_enabled(self, enabled: bool) -> None:
        action_enabled = enabled and self._case_action_worker is None
        case = self._current()
        status = case.status if case else ""
        active = action_enabled and status in {"PENDING_REVIEW", "WAITING", "SNOOZED", "TRIGGERED"}
        self._btn_edit.setEnabled(active)
        self._btn_cancel.setEnabled(active)
        self._btn_invoice.setEnabled(bool(action_enabled and case and case.source_invoice_id))
        self._btn_later.setEnabled(active and status != "PENDING_REVIEW")
        self._set_activation_buttons(case, active)
        self._update_dispatch_actions(case)

    def _set_activation_buttons(self, case: CustomerAftercareCase | None, active: bool) -> None:
        status = case.status if case else ""
        separate = case is not None and status == "TRIGGERED" and not case.trigger_wix_order_number
        prepared = bool(case and case.dispatch_id)
        needs_dispatch = separate and not prepared
        self._btn_immediate.setText("Versand vorbereiten" if needs_dispatch else "Sofort aktivieren")
        self._btn_immediate.setEnabled(active and (status == "WAITING" or needs_dispatch))
        self._btn_resolve.setEnabled(active and separate and prepared)

    def _run_case_action(self, label: str, job: Callable[[], object]) -> None:
        if self._case_action_worker is not None and self._case_action_worker.isRunning():
            return
        self._case_action_succeeded = False
        self._set_case_actions_enabled(False)
        self._refresh_button.setEnabled(False)
        self._count.setText(label)
        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_case_action_result)
        worker.signals.error.connect(self._on_case_action_error)
        worker.signals.finished.connect(
            lambda current=worker: self._on_case_action_finished(current)
        )
        self._case_action_worker = worker
        self._track_read_worker(worker)
        worker.start()

    def _on_case_action_result(self, _payload: object) -> None:
        self._case_action_succeeded = True

    def _on_case_action_error(self, exc: Exception) -> None:
        if not self._ui_alive:
            return
        QMessageBox.warning(self, "Nachlieferung", f"Aktion fehlgeschlagen:\n\n{exc}")

    def _on_case_action_finished(self, worker: BackgroundWorker) -> None:
        if not self._ui_alive:
            return
        if self._case_action_worker is worker:
            self._case_action_worker = None
        self._refresh_button.setEnabled(
            self._refresh_worker is None or not self._refresh_worker.isRunning()
        )
        self._set_case_actions_enabled(self._items_loaded_case_id != "")
        if self._case_action_succeeded or self._refresh_pending:
            self._refresh_pending = False
            self.refresh()

    def _current(self) -> CustomerAftercareCase | None:
        row = self._list.currentRow()
        return self._cases[row] if 0 <= row < len(self._cases) else None

    def _select(self, row: int) -> None:
        self._selection_seq += 1
        seq = self._selection_seq
        case = self._cases[row] if 0 <= row < len(self._cases) else None
        if case is None:
            self._items = []
            self._items_loaded_case_id = ""
            self._meta.setText("Keine Nachlieferung ausgewählt")
            self._positions.clear()
            self._mail.clear()
            self._ai.clear()
            self._set_case_actions_enabled(False)
            return
        self._items = []
        self._items_loaded_case_id = ""
        self._positions.setPlainText("Positionen werden geladen…")
        self._set_case_actions_enabled(False)
        self._show_case_facts(case)
        case_id = case.id
        service = self._require_service()
        worker = BackgroundWorker(lambda: service.get_items(case_id))
        worker.signals.result.connect(
            lambda payload, selected_case_id=str(case_id), current_seq=seq: self._on_items_loaded(
                selected_case_id, current_seq, payload
            )
        )
        worker.signals.error.connect(
            lambda exc, current_seq=seq: self._on_items_error(current_seq, exc)
        )
        self._track_read_worker(worker)
        worker.start()

    def _show_case_facts(self, case: CustomerAftercareCase) -> None:
        snooze = case.snooze_mode or "—"
        if case.snoozed_until:
            snoozed_until = case.snoozed_until
            if snoozed_until.tzinfo is None:
                snoozed_until = snoozed_until.replace(tzinfo=datetime.timezone.utc)
            snooze += (
                " bis "
                + snoozed_until.astimezone(ZoneInfo("Europe/Vienna")).strftime(
                    "%d.%m.%Y %H:%M"
                )
            )
        created_at = (
            case.created_at.strftime("%d.%m.%Y %H:%M") if case.created_at is not None else "—"
        )
        status = _STATUS_LABELS.get(case.status, case.status)
        facts = [f"{status} · {case.customer_name or case.customer_email or '—'}"]
        refs = [f"Originalrechnung {case.source_invoice_number}" if case.source_invoice_number else "",
                f"Wix #{case.source_wix_order_number}" if case.source_wix_order_number else ""]
        if any(refs):
            facts.append(" · ".join(filter(None, refs)))
        if case.trigger_wix_order_number:
            facts.append(f"START · zusammen mit Wix #{case.trigger_wix_order_number}")
        elif case.status == "TRIGGERED":
            facts.append("Separater Versand · Lieferschein und Label drucken")
        elif case.status == "WAITING":
            facts.append("Wartet auf die nächste Bestellung")
        if case.due_at:
            facts.append(f"Fällig am {case.due_at:%d.%m.%Y %H:%M}")
        if case.snooze_mode:
            facts.append(f"Zurückgestellt · {snooze}")
        address = _address_lines(case)
        if address:
            facts.append("Lieferanschrift · " + " · ".join(address))
        facts.append(case.snooze_reason or case.note or "")
        self._meta.setText("\n".join(filter(None, facts)))
        self._meta.setToolTip(f"Angelegt am {created_at} · Rechnungsdatum {case.source_invoice_date or '—'}")
        self._mail.setPlainText(
            case.source_mail_body or "Kein Mailverlauf hinterlegt."
        )
        try:
            payload = json.loads(case.ai_payload_json or "{}")
        except (TypeError, ValueError):
            payload = {}
        evidence = str(payload.get("evidence_quote") or "").strip()
        confidence = payload.get("confidence")
        self._ai.setText(f"KI-Vorschlag {confidence or ''} · „{evidence}“" if evidence else "")
        self._ai.setToolTip(self._ai.text())
        self._ai.setVisible(bool(evidence))

    def _on_items_loaded(self, case_id: str, seq: int, payload: object) -> None:
        if not self._ui_alive:
            return
        current = self._current()
        if (
            seq != self._selection_seq
            or current is None
            or str(current.id) != case_id
        ):
            return
        if not isinstance(payload, list) or not all(
            isinstance(item, CustomerAftercareItem) for item in payload
        ):
            self._items = []
            self._positions.setPlainText("Fehler: unerwartete Positionsdaten")
            logger.error("Aftercare items worker returned invalid payload: %s", type(payload).__name__)
            self._set_case_actions_enabled(False)
            return
        self._items = payload
        self._items_loaded_case_id = case_id
        self._show_package_items()
        self._set_case_actions_enabled(True)

    def _show_package_items(self) -> None:
        lines = []
        for item in self._items:
            if item.role not in {"MISSING_TO_SEND", "CORRECTED_ORDER_ITEM"}:
                continue
            component = f" · Stimme/Komponente aus {item.parent_sku}" if item.parent_sku else ""
            lines.append(
                f"{item.quantity} × {item.name or item.sku} [{item.sku or 'ohne SKU'}]{component}"
            )
        self._positions.setPlainText("\n".join(lines) or "Bitte Positionen unter „Versand bearbeiten“ auswählen.")

    def _on_items_error(self, seq: int, exc: Exception) -> None:
        if not self._ui_alive:
            return
        if seq != self._selection_seq:
            return
        self._positions.setPlainText(f"Positionen konnten nicht geladen werden:\n{exc}")
        self._set_case_actions_enabled(False)

    def _update_dispatch_actions(self, case: CustomerAftercareCase | None) -> None:
        """Keep dispatch prints available only for a confirmed, active shipment."""
        enabled = bool(
            case is not None
            and case.status == "TRIGGERED"
            and not case.trigger_wix_order_number
            and case.shipping_mode != WRONG_ITEM_KEPT
            and str(case.dispatch_id or "").strip()
            and self._dispatch_worker is None
            and self._items_loaded_case_id == str(case.id)
            and not (
                self._case_action_worker is not None
                and self._case_action_worker.isRunning()
            )
        )
        for button in (
            self._btn_delivery_show,
            self._btn_delivery_print,
            self._btn_label_print,
        ):
            button.setEnabled(enabled)
        if case is None:
            tip = "Bitte zuerst eine Nachlieferung auswählen."
        elif case.trigger_wix_order_number:
            tip = f"START druckt den Lieferschein mit Wix #{case.trigger_wix_order_number}."
        elif case.status == "TRIGGERED" and not case.dispatch_id:
            tip = "Bitte zuerst „Versand vorbereiten“ wählen."
        elif case.status != "TRIGGERED":
            tip = (
                "Zum Drucken die Positionen bestätigen und „Sofort aktivieren“ wählen "
                "bzw. die fällige Nachlieferung auslösen."
            )
        else:
            tip = ""
        for button in (
            self._btn_delivery_show,
            self._btn_delivery_print,
            self._btn_label_print,
        ):
            if tip:
                button.setToolTip(tip)
        if not tip:
            self._btn_delivery_show.setToolTip(
                "Erstellt den Lieferschein im selben Layout wie OFFENE SENDUNGEN"
            )
            self._btn_delivery_print.setToolTip(
                "Druckt den Lieferschein über den Rechnungsdrucker"
            )
            self._btn_label_print.setToolTip(
                "Druckt ein Versandlabel mit der bestätigten Lieferadresse"
            )

    def _dispatch_print_request(
        self,
    ) -> tuple[str, list[str], list[SendungProductLine], str] | None:
        """Build the current print payload from the confirmed aftercare case.

        The manual fields of the generated shipment are updated immediately
        before PDF/label generation.  Thus a later edit of the positions,
        address or note is reflected in the exact same print pipeline used by
        the OFFENE-SENDUNGEN tab.
        """
        case = self._current()
        if (
            case is None
            or case.status != "TRIGGERED"
            or case.trigger_wix_order_number
            or case.shipping_mode == WRONG_ITEM_KEPT
            or not case.dispatch_id
            or self._items_loaded_case_id != str(case.id)
        ):
            QMessageBox.information(
                self,
                "Nachlieferung drucken",
                "Für den separaten Druck muss die Nachlieferung aktiviert und vorbereitet sein.",
            )
            return None
        address = _address_lines(case)
        if not address:
            QMessageBox.information(
                self, "Nachlieferung drucken", "Keine zustellfähige Lieferadresse vorhanden."
            )
            return None
        products = [
            SendungProductLine(
                quantity=str(max(1, int(item.quantity or 1))),
                name=item.name or item.sku or "Nachlieferposition",
                sku=item.sku,
                note=item.note or "Nachlieferung – nicht verrechnen",
                free_delivery=True,
                no_return_required=True,
            )
            for item in self._items
            if item.role in {"MISSING_TO_SEND", "CORRECTED_ORDER_ITEM"}
        ]
        if not products:
            QMessageBox.information(
                self,
                "Nachlieferung drucken",
                "Bitte in „Bearbeiten…“ mindestens eine nachzuliefernde Position auswählen.",
            )
            return None
        return str(case.dispatch_id), address, products, case.note or ""

    def _run_dispatch_action(
        self,
        button: QPushButton,
        running_text: str,
        job: Callable[[], object],
        on_result: Callable[[object], object],
    ) -> None:
        if self._dispatch_worker is not None and self._dispatch_worker.isRunning():
            return
        original_text = button.text()
        for action in (
            self._btn_delivery_show,
            self._btn_delivery_print,
            self._btn_label_print,
        ):
            action.setEnabled(False)
        button.setText(running_text)
        worker = BackgroundWorker(job)
        worker.signals.result.connect(
            lambda payload: on_result(payload) if self._ui_alive else None
        )
        worker.signals.error.connect(
            lambda exc: self._on_dispatch_error(exc) if self._ui_alive else None
        )

        def finished() -> None:
            if not self._ui_alive:
                return
            button.setText(original_text)
            self._dispatch_worker = None
            self._update_dispatch_actions(self._current())

        worker.signals.finished.connect(finished)
        self._dispatch_worker = worker
        worker.start()

    def _on_dispatch_error(self, exc: Exception) -> None:
        if not self._ui_alive:
            return
        QMessageBox.warning(
            self, "Nachlieferung drucken", f"Druck konnte nicht vorbereitet werden:\n\n{exc}"
        )

    def _show_delivery_note(self) -> None:
        request = self._dispatch_print_request()
        if request is None:
            return
        dispatch_id, address, products, note = request
        self._run_dispatch_action(
            self._btn_delivery_show,
            "Erstelle…",
            lambda: self._container.resolve(OffeneSendungenService).generate_delivery_note_pdf(  # type: ignore[attr-defined]
                dispatch_id, address_lines=address, products=products, short_note=note
            ),
            lambda path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))),
        )

    def _print_delivery_note(self) -> None:
        request = self._dispatch_print_request()
        if request is None:
            return
        dispatch_id, address, products, note = request

        def job() -> Path:
            sendungen: OffeneSendungenService = self._container.resolve(  # type: ignore[attr-defined]
                OffeneSendungenService
            )
            path = sendungen.generate_delivery_note_pdf(
                dispatch_id, address_lines=address, products=products, short_note=note
            )
            sendungen.print_delivery_note(
                path,
                printing=self._container.config.printing,  # type: ignore[attr-defined]
                print_queue=self._container.resolve(PrintQueueService),  # type: ignore[attr-defined]
            )
            return path

        self._run_dispatch_action(
            self._btn_delivery_print,
            "Drucke…",
            job,
            lambda _path: QMessageBox.information(
                self, "Lieferschein", "Lieferschein erfolgreich an Rechnungen gesendet."
            ),
        )

    def _print_label(self) -> None:
        request = self._dispatch_print_request()
        if request is None:
            return
        dispatch_id, address, products, note = request

        def job() -> bool:
            sendungen: OffeneSendungenService = self._container.resolve(  # type: ignore[attr-defined]
                OffeneSendungenService
            )
            sendungen.save_manual_fields(
                dispatch_id, address_lines=address, products=products, manual_text=note
            )
            printer = LabelPrinter(
                self._container.config.printing,  # type: ignore[attr-defined]
                print_queue=self._container.resolve(PrintQueueService),  # type: ignore[attr-defined]
            )
            printer.print_address(address)
            return True

        self._run_dispatch_action(
            self._btn_label_print,
            "Drucke…",
            job,
            lambda _payload: QMessageBox.information(
                self, "Label", "Label erfolgreich an Drucker gesendet."
            ),
        )

    def _edit(self) -> None:
        case = self._current()
        if case is None or self._items_loaded_case_id != str(case.id):
            return
        dialog = RedeliveryDialog(
            case,
            self._items,
            address_lines=_address_lines(case),
            address_source=case.address_source,
            parent=self,
        )
        dialog.exec()
        outcome = dialog.outcome()
        if outcome is None:
            return
        case_id = case.id
        container = self._container

        def save() -> object:
            repo: CustomerAftercareRepository = container.resolve(  # type: ignore[attr-defined]
                CustomerAftercareRepository
            )
            repo.replace_items(case_id, outcome.items)
            repo.update_case_details(
                case_id,
                note=outcome.note,
                address_lines=outcome.address_lines,
                address_source="manual",
                shipping_mode=outcome.shipping_mode,
            )
            return self._require_service().confirm_manual_redelivery(
                case_id, shipping_mode=outcome.shipping_mode, note=outcome.note
            )

        self._run_case_action("Speichere Nachlieferung…", save)

    def _snooze(self) -> None:
        case = self._current()
        if case is None:
            return
        labels = [
            "Bis zum nächsten START-Lauf",
            "Bis zur nächsten Bestellung dieses Kunden",
            "Bis Datum/Uhrzeit",
        ]
        choice, ok = QInputDialog.getItem(
            self, "Nachlieferung zurückstellen", "Bis wann?", labels, 0, False
        )
        if not ok:
            return
        mode = "NEXT_START"
        until = None
        if choice == labels[1]:
            mode = "NEXT_ORDER"
        elif choice == labels[2]:
            mode = "UNTIL_DATE"
            default = (datetime.datetime.now() + datetime.timedelta(days=1)).strftime(
                "%d.%m.%Y %H:%M"
            )
            value, accepted = QInputDialog.getText(
                self, "Nachlieferung zurückstellen", "Datum/Uhrzeit (TT.MM.JJJJ HH:MM):", text=default
            )
            if not accepted:
                return
            try:
                local = datetime.datetime.strptime(value.strip(), "%d.%m.%Y %H:%M").replace(
                    tzinfo=ZoneInfo("Europe/Vienna")
                )
                until = local.astimezone(datetime.timezone.utc)
            except ValueError:
                QMessageBox.warning(self, "Nachlieferung", "Bitte Datum als TT.MM.JJJJ HH:MM eingeben.")
                return
        reason, accepted = QInputDialog.getText(self, "Nachlieferung zurückstellen", "Grund (optional)")
        if not accepted:
            return
        case_id = case.id
        self._run_case_action(
            "Nachlieferung wird zurückgestellt…",
            lambda: self._require_service().snooze_case(
                case_id, mode=mode, until=until, reason=reason
            ),
        )

    def _show_invoice(self) -> None:
        case = self._current()
        if case is None or not case.source_invoice_id:
            QMessageBox.information(self, "Originalrechnung", "Keine sevDesk-Rechnung verknüpft.")
            return
        if self._invoice_worker is not None and self._invoice_worker.isRunning():
            return
        invoice_id = case.source_invoice_id
        invoice_number = case.source_invoice_number or invoice_id

        def job() -> Path:
            client: InvoiceClient = self._container.resolve(InvoiceClient)  # type: ignore[attr-defined]
            payload = client.get_invoice_pdf(invoice_id)
            safe_number = re.sub(r"[^A-Za-z0-9._-]+", "-", invoice_number)
            target = Path(tempfile.gettempdir()) / f"xw-originalrechnung-{safe_number}.pdf"
            target.write_bytes(payload)
            return target

        def done(path: object) -> None:
            if self._ui_alive and isinstance(path, Path):
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

        worker = BackgroundWorker(job)
        worker.signals.result.connect(done)
        worker.signals.error.connect(
            lambda exc: self._on_invoice_error(exc) if self._ui_alive else None
        )
        worker.signals.finished.connect(lambda: setattr(self, "_invoice_worker", None))
        self._invoice_worker = worker
        worker.start()

    def _on_invoice_error(self, exc: Exception) -> None:
        if not self._ui_alive:
            return
        QMessageBox.warning(
            self, "Originalrechnung", f"Rechnung konnte nicht geladen werden:\n\n{exc}"
        )

    def _immediate(self) -> None:
        case = self._current()
        if case is None:
            return
        case_id = case.id
        service = self._require_service()
        if case.status == "TRIGGERED":
            self._run_case_action("Versand wird vorbereitet…", lambda: service.prepare_redelivery_dispatch(case_id))
        else:
            self._run_case_action("Nachlieferung wird aktiviert…", lambda: service.make_immediate(case_id))

    def _resolve(self) -> None:
        case = self._current()
        if case is not None:
            case_id = case.id
            self._run_case_action(
                "Erledigung wird gespeichert…",
                lambda: self._require_service().mark_resolved(case_id),
            )

    def _cancel(self) -> None:
        case = self._current()
        if case is not None:
            case_id = case.id
            self._run_case_action(
                "Stornierung wird gespeichert…",
                lambda: self._require_service().mark_cancelled(case_id),
            )
