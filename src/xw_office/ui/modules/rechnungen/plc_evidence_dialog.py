"""Read-only shipment evidence with explicit multi-parcel code confirmation."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

import html
from collections.abc import Callable
from datetime import timezone
from pathlib import Path
from urllib.parse import quote
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtCore import QUrl
from xw_office.services.plc import documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QMessageBox,
    QTextBrowser, QVBoxLayout, QListWidget,
    QWidget,
)

from xw_office.core.container import Container
from xw_office.repositories.plc_shipment import PlcParcelEvidence, PlcShipmentRepository
from xw_office.core.worker import BackgroundWorker


class PlcEvidenceDialog(QDialog):
    def __init__(
        self, repository: PlcShipmentRepository | Container, *, invoice_id: str,
        invoice_number: str = "", parent: QWidget | None = None, mode: str = "",
        reference: str = "", archive: PlcLabelArchive | None = None,
    ) -> None:
        super().__init__(parent)
        self._repository_source = repository
        self._invoice_id = invoice_id
        self._invoice_number = invoice_number
        self._mode = mode
        self._reference = reference
        self._archive = archive
        self._entries: list[PlcParcelEvidence] = []
        self._files: list[tuple[Path, str]] = []
        self._worker: BackgroundWorker | None = None
        self._write_worker: BackgroundWorker | None = None
        self._closing = False
        self._reload_pending = False
        self.setWindowTitle("PLC: Paketinhalt und Sendungsnachweis")
        self.resize(780, 610)
        layout = QVBoxLayout(self)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Artikel, SKU, Referenz oder Code suchen")
        self._filter = QComboBox()
        self._filter.addItems(["Alle", "Zuordnung offen", "Annahme offen", "Zugestellt", "Nur Archiv"])
        search_row = QHBoxLayout()
        search_row.addWidget(self._search, 1)
        search_row.addWidget(self._filter)
        layout.addLayout(search_row)
        columns = QHBoxLayout()
        self._list = QListWidget()
        self._list.setWordWrap(True)
        columns.addWidget(self._list, 2)
        layout.addLayout(columns, 1)
        self._search.textChanged.connect(self._filter_entries)
        self._filter.currentIndexChanged.connect(self._filter_entries)
        self._list.currentRowChanged.connect(self._detail)
        self._details = QTextBrowser(self)
        self._details.setOpenExternalLinks(True)
        columns.addWidget(self._details, 3)
        row = QHBoxLayout()
        self._package = QComboBox(self)
        self._package.setMinimumWidth(280)
        self._code = QLineEdit(self)
        self._code.setPlaceholderText("Barcode vom Paketlabel scannen/eingeben")
        self._confirm = ActionButton("Code zuordnen", "check", role="primary")
        self._confirm.clicked.connect(self._confirm_code)
        self._code.returnPressed.connect(self._confirm_code)
        self._confirm.setAutoDefault(False)
        row.addWidget(self._package)
        row.addWidget(self._code, 1)
        row.addWidget(self._confirm)
        layout.addLayout(row)
        self._import_button = ActionButton("Tracking-XML", "file")
        self._import_button.clicked.connect(self._import_tracking)
        actions = QHBoxLayout()
        actions.addWidget(self._import_button)
        self._documents = QComboBox()
        self._documents.setMinimumWidth(210)
        self._documents.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        actions.addWidget(self._documents, 1)
        self._open = ActionButton("Original öffnen", "eye")
        self._review = ActionButton("Belege prüfen", "check")
        self._review.setVisible(archive is not None)
        actions.addWidget(self._review)
        self._open.clicked.connect(self._open_document)
        actions.addWidget(self._open)
        layout.addLayout(actions)
        close = ActionButton("Schließen", "close")
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        close.setVisible(archive is None)
        self._reload()

    def accept(self) -> None:
        if self._write_worker is not None:
            return
        self._closing = True
        super().accept()

    def reject(self) -> None:
        if self._write_worker is not None:
            return
        self._closing = True
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._write_worker is not None:
            event.ignore()
            return
        self._closing = True
        super().closeEvent(event)

    def _reload(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._set_busy(True)
        self._start_worker(self._load, self._render)

    def _load(self) -> tuple[list[PlcParcelEvidence], list[tuple[Path, str]]]:
        args = {"invoice_id": self._invoice_id, "invoice_number": self._invoice_number}
        if self._mode:
            args["mode"] = self._mode
        entries = self._repository().list_parcel_evidence(**args)
        files = []
        if self._archive and self._reference:
            paths = self._archive.find_all_for_invoice(order_reference=self._reference, invoice_number=self._invoice_number)
            paths += self._archive.find_packing_lists_for_invoice(order_reference=self._reference, invoice_number=self._invoice_number)
            known = {value for entry in entries for value in (entry.label_sha256, entry.packing_pdf_sha256)}
            versions = documents.checksums(self._archive.packing_lists_dir, self._invoice_id)
            for path in paths:
                checksum = documents.digest(path)
                expected = versions.get(path.name, checksum if checksum in known else "")
                files.append((path, expected))
        return entries, files

    def _open_document(self) -> None:
        index = self._documents.currentIndex()
        if index < 0:
            return
        path, checksum = self._files[index]
        def job() -> Path:
            if checksum:
                return documents.verify(path, checksum)
            if not path.is_file():
                raise ValueError("Original nicht verfügbar")
            return path
        def display(result: object) -> None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(result)))

        self._start_worker(job, display)

    def _repository(self) -> PlcShipmentRepository:
        source = self._repository_source
        return source.resolve(PlcShipmentRepository) if isinstance(source, Container) else source

    def _render(self, result: object) -> None:
        if self._closing:
            return
        if not isinstance(result, tuple):
            return
        entries, self._files = result
        self._entries = sorted(entries, key=lambda e: (e.created_at, e.shipment_id, -e.package_number), reverse=True)
        self._documents.clear()
        for path, checksum in self._files:
            self._documents.addItem(f"{path.name} · {'geprüft' if checksum else 'Archivkandidat'}")
        self._open.setEnabled(bool(self._files))
        self._package.clear()
        for entry in self._entries:
            if entry.available_codes and not entry.tracking_code:
                self._package.addItem(
                    f"{entry.reference} · Paket {entry.package_number}",
                    (entry.shipment_id, entry.package_number),
                )
        enabled = self._package.count() > 0
        self._package.setVisible(enabled)
        self._code.setVisible(enabled)
        self._confirm.setVisible(enabled)
        self._filter_entries()
        if self._archive is not None and (self._entries or self._files):
            owner = self.parentWidget()
            while owner is not None and not hasattr(owner, "_tabs"):
                owner = owner.parentWidget()
            if owner is not None and not getattr(owner, "_tab_selected", False):
                owner._tabs.setCurrentIndex(1)

    def _filter_entries(self) -> None:
        search = self._search.text().casefold().strip()
        mode = self._filter.currentIndex()
        selected = self._list.currentItem()
        key = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        self._list.clear()
        for index, entry in enumerate(self._entries):
            if not self._matches_filter(entry, mode):
                continue
            contents = " · ".join(f"{item.get('quantity')} × {item.get('name')}" for item in entry.contents)
            if not self._matches_text(entry, search, contents):
                self._unassigned_result(entry, search)
                continue
            types = {event.event_type for event in entry.events}
            status = "Zugestellt" if "ZUS" in types else "Post-Annahme" if "ANA" in types else "Annahme offen"
            self._list.addItem(
                f"{entry.reference} · {entry.created_at:%d.%m.%Y} · Paket {entry.package_number}/{entry.package_count}"
                f"\n{contents or 'Inhalt unbekannt'}\n{entry.tracking_code or 'Zuordnung offen'} · {status}"
            )
            item = self._list.item(self._list.count() - 1)
            item.setData(Qt.ItemDataRole.UserRole, index)
            if key == index:
                self._list.setCurrentItem(item)
        if self._list.currentRow() < 0:
            self._list.setCurrentRow(0)
        if not self._list.count():
            self._details.setPlainText("Keine passenden Pakete · Archivkandidaten unten prüfen")
        if self._archive is None:
            self._details.setHtml("".join(
                f"<h3>{html.escape(entry.reference)}</h3>" + self._parcel_html(entry)
                for entry in self._entries
            ))

    @staticmethod
    def _matches_filter(entry: PlcParcelEvidence, mode: int) -> bool:
        types = {event.event_type for event in entry.events}
        return (True, not entry.tracking_code, "ANA" not in types, "ZUS" in types, False)[mode]

    @staticmethod
    def _matches_text(entry: PlcParcelEvidence, search: str, contents: str) -> bool:
        fields = [entry.reference, entry.tracking_code, contents, *(str(i.get("sku")) for i in entry.contents)]
        return any(search in field.casefold() for field in fields)

    def _unassigned_result(self, entry: PlcParcelEvidence, search: str) -> None:
        if entry.package_number != 1 or not any(search in code.casefold() for code in entry.available_codes):
            return
        if any(e.tracking_code and search in e.tracking_code.casefold() for e in self._entries):
            return
        self._list.addItem(f"{entry.reference} · Code ohne Paketzuordnung")
        self._list.item(self._list.count() - 1).setData(Qt.ItemDataRole.UserRole, -1)

    def _detail(self, row: int) -> None:
        if row < 0:
            return
        index = self._list.item(row).data(Qt.ItemDataRole.UserRole)
        if index < 0:
            self._details.setPlainText("Code ohne Paketzuordnung · Sammeldokument prüfen")
            return
        entry = self._entries[index]
        title = f"<h3>{html.escape(entry.reference)} · Paket {entry.package_number}</h3>"
        title += f"Anlage im System · {entry.created_at:%d.%m.%Y %H:%M}"
        if entry.responded_at:
            title += f"<br>PLC-Antwort · {entry.responded_at.isoformat()}"
        if entry.printed_at:
            title += f"<br>Druck bestätigt · {entry.printed_at.isoformat()}"
        self._details.setHtml(title + self._parcel_html(entry))
        if self._search.text():
            self._details.find(self._search.text())
        selection = self._package.findData((entry.shipment_id, entry.package_number))
        if selection >= 0:
            self._package.setCurrentIndex(selection)
        for index, (_, checksum) in enumerate(self._files):
            if checksum and checksum == entry.packing_pdf_sha256:
                self._documents.setCurrentIndex(index)
                break

    def _set_busy(self, busy: bool) -> None:
        self._import_button.setEnabled(not busy)
        self._open.setEnabled(not busy and bool(self._files))
        self._review.setEnabled(not busy and bool(self._files))
        self._confirm.setEnabled(not busy and self._package.count() > 0)
        self._package.setEnabled(not busy)
        self._code.setEnabled(not busy)

    def _show_error(self, exc: Exception) -> None:
        if not self._closing:
            QMessageBox.warning(self, "PLC-Paketnachweis", str(exc))

    def _worker_finished(self, worker: BackgroundWorker) -> None:
        if self._worker is worker:
            self._worker = None
        if self._write_worker is worker:
            self._write_worker = None
        if self._reload_pending and not self._closing:
            self._reload_pending = False
            self._reload()
            return
        if not self._closing:
            self._set_busy(False)

    def _start_worker(
        self,
        job: Callable[[], Any],
        on_result: Callable[[object], None],
        *,
        blocks_close: bool = False,
    ) -> None:
        if self._closing:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._set_busy(True)
        worker = BackgroundWorker(job)
        self._worker = worker
        if blocks_close:
            self._write_worker = worker
        worker.signals.result.connect(on_result)
        worker.signals.error.connect(self._show_error)
        worker.signals.finished.connect(lambda current=worker: self._worker_finished(current))
        worker.start()

    @staticmethod
    def _parcel_html(entry: PlcParcelEvidence) -> str:
        title = f"Paket {entry.package_number}/{entry.package_count}"
        if entry.weight_kg is not None:
            title += f" · {entry.weight_kg} kg"
        contents = "".join(
            "<li>" + html.escape(str(item.get("display_quantity") or item.get("quantity") or "?"))
            + " × " + html.escape(str(item.get("name") or "Unbekannt"))
            + (f" ({html.escape(str(item.get('sku')))})" if item.get("sku") else "")
            + "</li>"
            for item in entry.contents
        ) or "<li>Kein Produktinhalt erfasst</li>"
        if entry.tracking_code:
            code = html.escape(entry.tracking_code)
            url = "https://www.post.at/v2/tnt/sendungssuche?snr=" + quote(entry.tracking_code)
            confirmed_at = entry.confirmed_at
            if confirmed_at is not None and confirmed_at.tzinfo is not None:
                confirmed_at = confirmed_at.astimezone(timezone.utc)
            assignment = (
                " (vom Bediener bestätigt am "
                + html.escape(confirmed_at.strftime("%d.%m.%Y %H:%M UTC")) + ")"
                if confirmed_at else " (eindeutig: ein Paket)" if entry.code_assignment == "single_parcel" else " (bestätigt)"
            )
            tracking = f'<a href="{html.escape(url, quote=True)}">{code}</a>{assignment}'
        else:
            tracking = "Noch nicht zugeordnet"
            if entry.available_codes:
                tracking += "; PLC-Codes dieser Sendung: " + ", ".join(
                    html.escape(code) for code in entry.available_codes
                )
        pdf_note = "Packlisten-Prüfsumme hinterlegt" if entry.packing_pdf_sha256 else "Kein Packlisten-PDF nachgewiesen"
        accepted = min((event.occurred_at for event in entry.events if event.event_type == "ANA"), default=None)
        accepted_abroad = min((event.occurred_at for event in entry.events if event.event_type == "ANI"), default=None)
        delivered = max((event.occurred_at for event in entry.events if event.event_type == "ZUS"), default=None)
        acceptance_note = (
            "Post-Annahme: " + accepted.strftime("%d.%m.%Y %H:%M")
            if accepted else "Post-Annahme: nicht aus importierten Ereignissen belegt"
        )
        if accepted_abroad:
            acceptance_note += "; Annahme im Ausland: " + accepted_abroad.strftime("%d.%m.%Y %H:%M")
        delivery_note = (
            "Zustellung: " + delivered.strftime("%d.%m.%Y %H:%M")
            if delivered else "Zustellung: nicht aus importierten Ereignissen belegt"
        )
        events = "".join(
            "<li>" + html.escape(event.source_time or event.occurred_at.isoformat())
            + " · " + html.escape(
                "Elektronisch angekündigt (AVI)" if event.event_type == "AVI"
                else "Post-Annahme (ANA)" if event.event_type == "ANA"
                else "Annahme im Ausland (ANI)" if event.event_type == "ANI"
                else "Zustellung (ZUS)" if event.event_type == "ZUS"
                else event.event_type
            )
            + (" / " + html.escape(event.event_reason) if event.event_reason else "")
            + (" · " + html.escape(event.event_city or event.event_postal_code)
               if event.event_city or event.event_postal_code else "")
            + " · XML-SHA-256 " + html.escape(event.source_sha256[:12]) + "…</li>"
            for event in entry.events
        )
        event_note = (
            "<p>Post-Ereignisse (Zeit laut Originaldatei):</p><ul>" + events + "</ul>"
            if events else "<p>Keine Post-Ereignisse importiert</p>"
        )
        return (
            f"<h4>{html.escape(title)}</h4><ul>{contents}</ul>"
            f"<p>Tracking: {tracking}<br>{pdf_note}<br>{acceptance_note}<br>{delivery_note}<br>"
            "Offizielle Details über den Tracking-Link prüfen.</p>" + event_note
        )

    def _import_tracking(self) -> None:
        filename, _filter = QFileDialog.getOpenFileName(
            self, "Originale Post-Trackingdatei auswaehlen", "", "Post-Tracking XML (*.xml)"
        )
        if not filename:
            return

        def job() -> int:
            return self._repository().import_post_tracking_xml(
                Path(filename).read_bytes(),
                invoice_id=self._invoice_id,
                invoice_number=self._invoice_number,
                **({"mode": self._mode} if self._mode else {}),
            )

        def on_imported(result: object) -> None:
            if self._closing:
                return
            count = result if isinstance(result, int) else 0
            QMessageBox.information(
                self,
                "Post-Tracking",
                f"{count} neue Post-Ereignisse fuer diese Rechnung importiert.",
            )
            self._reload_pending = True

        self._start_worker(job, on_imported, blocks_close=True)

    def _confirm_code(self) -> None:
        selection = self._package.currentData()
        if not selection or self._write_worker is not None:
            return
        shipment_id, package_number = selection
        tracking_code = self._code.text().strip()

        def job() -> bool:
            return self._repository().confirm_parcel_code(
                shipment_id=shipment_id,
                package_number=package_number,
                tracking_code=tracking_code,
            )

        def on_confirmed(result: object) -> None:
            if self._closing:
                return
            if result is not True:
                self._code.setFocus()
                QMessageBox.warning(
                    self,
                    "PLC-Code",
                    "Der Code gehoert nicht zu dieser Sendung oder ist bereits einem anderen Paket zugeordnet.",
                )
                return
            self._code.clear()
            self._reload_pending = True

        self._start_worker(job, on_confirmed, blocks_close=True)
