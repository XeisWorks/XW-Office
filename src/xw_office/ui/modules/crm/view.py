"""CRM module — live contacts from sevDesk with duplicate scan."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xw_office.core.worker import BackgroundWorker
from xw_office.services.crm import ContactRecord, CrmService, MergeResult
from xw_office.services.crm.types import DuplicateCandidate
from xw_office.services.finanzonline.zm_service import is_valid_uid, normalize_uid
from xw_office.ui.widgets.actions import ActionButton, style_dialog_buttons
from xw_office.ui.widgets.data_table import DataTable
from xw_office.ui.widgets.search_bar import SearchBar

if TYPE_CHECKING:
    from xw_office.core.container import Container

logger = logging.getLogger(__name__)

_HEADERS = ["Score", "Kontakt A", "Kontakt B", "E-Mail A", "E-Mail B"]

_DEMO_CONTACTS: list[ContactRecord] = [
    ContactRecord(id="1", name="Musik Verlag Nord", email="kontakt@mv-nord.test"),
    ContactRecord(id="2", name="Verlags Nord GmbH", email="kontakt@mv-nord.test"),
    ContactRecord(id="3", name="Klavierschule Sued", email="info@klavier-sued.test"),
    ContactRecord(id="4", name="Klavierschule Süd", email="info@klavier-sued.test"),
]


class _MergeWizardDialog(QDialog):
    """Simple master/duplicate chooser for CRM merge."""

    def __init__(self, candidate: DuplicateCandidate, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._candidate = candidate
        self.setWindowTitle("Duplikat zusammenfuehren")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        intro = QLabel("Waehle den Hauptkontakt (Master), der erhalten bleiben soll.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        group = QGroupBox("Master-Auswahl")
        g_lay = QVBoxLayout(group)
        self._a_btn = QPushButton(self._label_for(candidate.a))
        self._a_btn.setCheckable(True)
        self._a_btn.setChecked(True)
        self._b_btn = QPushButton(self._label_for(candidate.b))
        self._b_btn.setCheckable(True)
        self._a_btn.toggled.connect(lambda checked: self._b_btn.setChecked(not checked) if checked else None)
        self._b_btn.toggled.connect(lambda checked: self._a_btn.setChecked(not checked) if checked else None)
        g_lay.addWidget(self._a_btn)
        g_lay.addWidget(self._b_btn)
        layout.addWidget(group)

        note = QLabel(
            "Feldregel: Name/E-Mail/Telefon/Stadt bleiben beim Master, "
            "fehlende Felder werden vom Duplikat ergaenzt."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        style_dialog_buttons(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _label_for(row: ContactRecord) -> str:
        return f"{row.name}  ({row.email or 'keine E-Mail'})"

    @property
    def master(self) -> ContactRecord:
        return self._candidate.a if self._a_btn.isChecked() else self._candidate.b

    @property
    def duplicate(self) -> ContactRecord:
        return self._candidate.b if self._a_btn.isChecked() else self._candidate.a


class CrmView(QWidget):
    """Customer maintenance with live sevDesk contact sync and duplicate detection."""

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._contacts: list[ContactRecord] = []
        self._dup_candidates: list[DuplicateCandidate] = []
        self._worker: BackgroundWorker | None = None
        self._uid_edit_worker: BackgroundWorker | None = None
        self._pending_merge_pair: tuple[ContactRecord, ContactRecord] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # --- header bar ---
        bar = QHBoxLayout()
        crm: CrmService = container.resolve(CrmService)
        self._status_lbl = QLabel(
            "Live: sevDesk verbunden — Kontakte laden…"
            if crm.has_live_connection()
            else "Demo-Modus (kein sevDesk-Token). Ergebnisse sind Testdaten."
        )
        self._status_lbl.setObjectName("crmStatusLabel")
        bar.addWidget(self._status_lbl)
        bar.addStretch()
        self._sync_btn = ActionButton("Aktualisieren", "refresh")
        self._sync_btn.clicked.connect(self._load_contacts)
        bar.addWidget(self._sync_btn)
        self._edit_uid_btn = ActionButton("EU-UID", "file")
        self._edit_uid_btn.setToolTip("EU-UID des ausgewaehlten sevDesk-Kontakts dauerhaft speichern")
        self._edit_uid_btn.clicked.connect(self._edit_selected_vat_number)
        bar.addWidget(self._edit_uid_btn)
        root.addLayout(bar)

        # --- search bar ---
        search_row = QHBoxLayout()
        self._search = SearchBar("Kontakte filtern (mind. 3 Zeichen)…")
        self._search.setPlaceholderText("Kontakte filtern…")
        self._search.search_changed.connect(self._apply_filter)
        self._search.set_suggestion_provider(self._contact_search_suggestions)
        search_row.addWidget(self._search)
        self._scan_btn = ActionButton("Duplikat-Scan", "search")
        self._scan_btn.clicked.connect(self._run_scan)
        search_row.addWidget(self._scan_btn)
        self._merge_btn = ActionButton("Zusammenführen", "order")
        self._merge_btn.clicked.connect(self._open_merge_wizard)
        self._merge_btn.setEnabled(False)
        search_row.addWidget(self._merge_btn)
        root.addLayout(search_row)

        # --- contacts table ---
        contact_lbl = QLabel("Kontakte")
        contact_lbl.setObjectName("sectionLabel")
        root.addWidget(contact_lbl)

        self._contacts_table = DataTable(["ID", "Name", "E-Mail", "Telefon", "EU-UID"])
        self._contacts_table.apply_compact_density()
        self._contacts_table.horizontalHeader().setStretchLastSection(False)
        self._contacts_table.setColumnWidth(0, 82)
        self._contacts_table.setColumnWidth(3, 132)
        self._contacts_table.setColumnWidth(4, 120)
        self._contacts_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._contacts_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._contacts_table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        root.addWidget(self._contacts_table, stretch=3)

        # --- duplicates table ---
        dup_lbl = QLabel("Mögliche Duplikate")
        dup_lbl.setObjectName("sectionLabel")
        root.addWidget(dup_lbl)

        self._dup_table = DataTable(_HEADERS)
        self._dup_table.apply_compact_density()
        self._dup_table.horizontalHeader().setStretchLastSection(False)
        self._dup_table.setColumnWidth(0, 70)
        self._dup_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._dup_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._dup_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._dup_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self._dup_table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        root.addWidget(self._dup_table, stretch=2)

        # --- auto-load contacts on show ---
        self._load_contacts()

    # ------------------------------------------------------------------
    # Contact loading
    # ------------------------------------------------------------------

    def _load_contacts(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        crm: CrmService = self._container.resolve(CrmService)
        self._sync_btn.setEnabled(False)
        self._status_lbl.setText("Laden…")

        def job() -> list[ContactRecord]:
            if crm.has_live_connection():
                return crm.fetch_live_contacts()
            return list(_DEMO_CONTACTS)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_contacts_loaded)
        self._worker.signals.error.connect(self._on_load_error)
        self._worker.start()

    def _on_contacts_loaded(self, contacts: object) -> None:
        if not isinstance(contacts, list):
            return
        self._contacts = [row for row in contacts if isinstance(row, ContactRecord)]
        crm: CrmService = self._container.resolve(CrmService)
        src = "sevDesk" if crm.has_live_connection() else "Demo"
        self._status_lbl.setText(f"{len(self._contacts)} Kontakte geladen ({src})")
        self._sync_btn.setEnabled(True)
        self._search.refresh_suggestions()
        self._populate_contacts_table(self._contacts)

    def _on_load_error(self, exc: BaseException) -> None:
        self._sync_btn.setEnabled(True)
        self._status_lbl.setText(f"Fehler: {exc}")
        logger.exception("CRM contact load failed: %s", exc)

    # ------------------------------------------------------------------
    # Contacts table population & filtering
    # ------------------------------------------------------------------

    def _populate_contacts_table(self, rows: list[ContactRecord]) -> None:
        self._contacts_table.set_data(
            [
                {
                    "ID": rec.id,
                    "Name": rec.name,
                    "E-Mail": rec.email or "",
                    "Telefon": rec.phone or "",
                    "EU-UID": rec.vat_number or "",
                    "__record__": rec,
                    "__tooltip__Name": rec.name,
                    "__tooltip__E-Mail": rec.email or "",
                }
                for rec in rows
            ]
        )

    def _apply_filter(self, text: str) -> None:
        needle = text.lower()
        filtered = [
            r for r in self._contacts
            if needle in (r.name or "").lower()
            or needle in (r.email or "").lower()
            or needle in (r.vat_number or "").lower()
        ]
        self._populate_contacts_table(filtered)

    def _contact_search_suggestions(self, query: str) -> list[str]:
        q = query.lower().strip()
        if len(q) < 3:
            return []
        out: list[str] = []
        for row in self._contacts:
            hay = f"{row.name} {row.email or ''} {row.phone or ''} {row.vat_number or ''}".lower()
            if q in hay:
                out.append(f"{row.name} ({row.email or 'keine E-Mail'})")
        return out

    def _edit_selected_vat_number(self) -> None:
        if self._uid_edit_worker is not None and self._uid_edit_worker.isRunning():
            return
        row = self._contacts_table.selected_row_data() or {}
        contact = row.get("__record__")
        if not isinstance(contact, ContactRecord):
            QMessageBox.information(self, "EU-UID", "Bitte zuerst einen Kontakt auswaehlen.")
            return
        crm: CrmService = self._container.resolve(CrmService)
        if not crm.has_live_connection():
            QMessageBox.warning(
                self,
                "EU-UID",
                "Ohne sevDesk-Verbindung kann keine UID dauerhaft gespeichert werden.",
            )
            return

        while True:
            value, accepted = QInputDialog.getText(
                self,
                "EU-UID im sevDesk-Kundenstamm",
                f"Kunde: {contact.name or contact.id}\n\nEU-UID:",
                text=contact.vat_number or "",
            )
            if not accepted:
                return
            normalized = normalize_uid(value)
            if is_valid_uid(normalized):
                break
            QMessageBox.warning(
                self,
                "EU-UID ungueltig",
                "Bitte eine gueltige EU-UID eingeben. Oesterreichische UIDs sind keine U13-Kunden-UIDs.",
            )

        self._edit_uid_btn.setEnabled(False)
        self._status_lbl.setText(f"EU-UID fuer {contact.name or contact.id} wird in sevDesk gespeichert...")

        def job() -> ContactRecord:
            return crm.update_vat_number(contact, normalized)

        self._uid_edit_worker = BackgroundWorker(job)
        self._uid_edit_worker.signals.result.connect(self._on_vat_number_saved)
        self._uid_edit_worker.signals.error.connect(self._on_vat_number_save_error)
        self._uid_edit_worker.signals.finished.connect(
            lambda: setattr(self, "_uid_edit_worker", None)
        )
        self._uid_edit_worker.start()

    def _on_vat_number_saved(self, updated: object) -> None:
        if not isinstance(updated, ContactRecord):
            return
        self._contacts = [updated if item.id == updated.id else item for item in self._contacts]
        self._populate_contacts_table(self._contacts)
        self._edit_uid_btn.setEnabled(True)
        self._status_lbl.setText(f"EU-UID fuer {updated.name or updated.id} in sevDesk gespeichert")

    def _on_vat_number_save_error(self, exc: BaseException) -> None:
        self._edit_uid_btn.setEnabled(True)
        self._status_lbl.setText(f"EU-UID konnte nicht gespeichert werden: {exc}")
        logger.exception("CRM EU-UID update failed: %s", exc)
        QMessageBox.warning(self, "EU-UID", f"Speichern in sevDesk fehlgeschlagen:\n{exc}")

    # ------------------------------------------------------------------
    # Duplicate scan
    # ------------------------------------------------------------------

    def _run_scan(self) -> None:
        if not self._contacts:
            QMessageBox.information(self, "CRM", "Bitte zuerst Kontakte laden.")
            return
        crm: CrmService = self._container.resolve(CrmService)
        self._scan_btn.setEnabled(False)

        contacts_snapshot = list(self._contacts)

        def job() -> list[DuplicateCandidate]:
            return crm.find_duplicates_in_memory(contacts_snapshot)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_scan_done)
        self._worker.signals.error.connect(self._on_scan_error)
        self._worker.start()

    def _on_scan_done(self, dups: object) -> None:
        self._scan_btn.setEnabled(True)
        if not isinstance(dups, list):
            return
        self._dup_candidates = [d for d in dups if isinstance(d, DuplicateCandidate)]
        self._merge_btn.setEnabled(bool(self._dup_candidates))
        table_rows: list[dict[str, object]] = []
        for dup in dups:
            if not isinstance(dup, DuplicateCandidate):
                continue
            table_rows.append(
                {
                    "Score": str(dup.score),
                    "Kontakt A": dup.a.name,
                    "Kontakt B": dup.b.name,
                    "E-Mail A": dup.a.email or "",
                    "E-Mail B": dup.b.email or "",
                    "__sort__Score": dup.score,
                    "__align__Score": "center",
                    "__candidate__": dup,
                }
            )
        self._dup_table.set_data(table_rows)
        if not dups:
            QMessageBox.information(
                self, "CRM", "Keine Duplikate über dem Schwellwert gefunden."
            )

    def _on_scan_error(self, exc: Exception) -> None:
        self._scan_btn.setEnabled(True)
        self._status_lbl.setText(f"Duplikat-Scan fehlgeschlagen: {exc}")
        QMessageBox.warning(self, "CRM", str(exc))

    def _open_merge_wizard(self) -> None:
        row = self._dup_table.selected_row_data() or {}
        candidate = row.get("__candidate__")
        if not isinstance(candidate, DuplicateCandidate):
            QMessageBox.information(self, "CRM", "Bitte zuerst ein Duplikat in der Tabelle waehlen.")
            return
        dlg = _MergeWizardDialog(candidate, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        crm: CrmService = self._container.resolve(CrmService)
        self._merge_btn.setEnabled(False)
        self._scan_btn.setEnabled(False)
        self._sync_btn.setEnabled(False)
        self._status_lbl.setText("Merge wird ausgefuehrt...")
        self._pending_merge_pair = (dlg.master, dlg.duplicate)

        def job() -> MergeResult:
            return crm.merge_contacts(dlg.master, dlg.duplicate)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_merge_done)
        self._worker.signals.error.connect(self._on_merge_error)
        self._worker.start()

    def _on_merge_done(self, result: object) -> None:
        if not isinstance(result, MergeResult):
            return
        updated: list[ContactRecord] = []
        for row in self._contacts:
            if row.id in (result.master_id, result.duplicate_id):
                continue
            updated.append(row)
        updated.append(result.merged)
        self._contacts = updated
        self._populate_contacts_table(self._contacts)
        self._status_lbl.setText("Merge abgeschlossen")
        self._sync_btn.setEnabled(True)
        self._scan_btn.setEnabled(True)
        self._run_scan()

        QMessageBox.information(
            self,
            "CRM Merge",
            (
                f"Duplikat zusammengefuehrt.\n"
                f"Master: {result.master_id}\n"
                f"Entfernt: {result.duplicate_id}\n"
                "Aenderungen wurden bei Live-Verbindung zu sevDesk geschrieben."
            ),
        )

    def _on_merge_error(self, exc: BaseException) -> None:
        self._status_lbl.setText(f"Merge-Fehler: {exc}")
        self._sync_btn.setEnabled(True)
        self._scan_btn.setEnabled(True)
        self._merge_btn.setEnabled(bool(self._dup_candidates))
        logger.exception("CRM merge failed: %s", exc)
        QMessageBox.warning(self, "CRM Merge", str(exc))

