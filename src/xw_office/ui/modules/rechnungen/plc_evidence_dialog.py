"""Read-only shipment evidence with explicit multi-parcel code confirmation."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton
from xw_office.ui.modules.rechnungen import allocation_correction, evidence_search, print_review
from xw_office.ui.modules.rechnungen.evidence_archive import EvidenceArchive, Pages, document_url, original_index

import html
from collections.abc import Callable
from pathlib import Path
from xw_office.ui.modules.rechnungen.parcel_details import parcel_html, correction_notes
from xw_office.ui.modules.rechnungen.parcel_heading import heading
from xw_office.ui.modules.rechnungen.parcel_highlights import highlight_articles
from xw_office.ui.modules.rechnungen.parcel_scanner import scanner_choices
from typing import Any

from PySide6.QtCore import Qt, Signal
from shiboken6 import isValid
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtCore import QUrl
from xw_office.services.plc import shipment_documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QMessageBox,
    QTextBrowser, QVBoxLayout, QListWidget, QInputDialog, QLabel, QApplication,
    QWidget,
)

from xw_office.core.container import Container
from xw_office.repositories.plc_shipment import PlcParcelEvidence, PlcShipmentRepository
from xw_office.core.worker import BackgroundWorker


class PlcEvidenceDialog(QDialog):
    allocation_changed = Signal()
    write_state_changed = Signal(bool)
    print_reconciled = Signal()
    _next_open = ""
    _scan_target: tuple[str, int | None] | None = None
    _refocus_code = False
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
        self._base_archive = archive
        self._archive = archive.for_mode(mode) if archive and mode else archive
        self._entries: list[PlcParcelEvidence] = []
        self._scanner_rows: dict[tuple[str, int], int] = {}
        self._pages: Pages = {}
        self._files: list[tuple[Path, str]] = []
        self._missing: set[Path] = set()
        self._pending_prints: dict[Path, tuple[str, str]] = {}
        self._new_path: Path | None = None
        self._print_history: dict[str, str] = {}
        self._corrections: dict[tuple[str, int], str] = {}
        self._worker: BackgroundWorker | None = None
        self._write_worker: BackgroundWorker | None = None
        self._closing = False
        self._reload_pending = False
        self.setWindowTitle("PLC: Paketinhalt und Sendungsnachweis")
        self.resize(780, 610)
        layout = QVBoxLayout(self)
        self._dates = QLabel()
        self._dates.hide()
        layout.addWidget(self._dates)
        self._setup_search(layout)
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
        self._setup_scanner(layout)
        self._setup_actions(layout)
        self._keyboard_order()
        self._reload()

    def _setup_actions(self, layout: QVBoxLayout) -> None:
        self._import_button = ActionButton("Tracking-XML", "file")
        self._import_button.clicked.connect(self._import_tracking)
        actions = QHBoxLayout()
        actions.addWidget(self._import_button)
        self._documents = QComboBox()
        self._documents.setMinimumWidth(210)
        self._documents.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        actions.addWidget(self._documents, 1)
        self._open = ActionButton("Original öffnen", "eye")
        self._print_review = print_review.button(self._reconcile_print)
        self._reissue = print_review.reissue_button(self._reissue_document)
        self._documents.currentIndexChanged.connect(self._document_selected)
        actions.addWidget(self._reissue)
        self._copy = ActionButton("Code kopieren", "file")
        self._copy.clicked.connect(self._copy_code)
        self._copy.hide()
        actions.addWidget(self._copy)
        self._label = ActionButton("Label ansehen", "eye")
        self._label.clicked.connect(self._open_label)
        self._label.hide()
        actions.addWidget(self._label)
        self._review = ActionButton("Belege prüfen", "check")
        self._resume = ActionButton("Nachbereitung fortsetzen", "refresh")
        self._resume.hide()
        recovery = QHBoxLayout()
        recovery.addWidget(self._print_review)
        recovery.addWidget(self._resume)
        layout.addLayout(recovery)
        self._review.setVisible(self._archive is not None and self._mode == "LIVE")
        actions.addWidget(self._review)
        self._open.clicked.connect(self._open_document)
        actions.addWidget(self._open)
        layout.addLayout(actions)
        close = ActionButton("Schließen", "close")
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        close.setVisible(self._archive is None)

    def _document_selected(self, index: int) -> None:
        if index < 0:
            self._print_review.hide()
            self._reissue.hide()
            self._open.setEnabled(False)
            return
        path, checksum = self._files[index]
        missing = path in self._missing
        self._print_review.setVisible(path in self._pending_prints and not missing)
        self._open.setEnabled(not missing and self._documents.isEnabled())
        self._reissue.setVisible(print_review.can_reissue(path, checksum, missing))
        self._open.setText(print_review.document_open_text(path, checksum))

    def _reconcile_print(self) -> None:
        index = self._documents.currentIndex()
        if index < 0:
            return
        path, checksum = self._files[index]
        pending = self._pending_prints.get(path)
        if pending is None:
            return
        evidence = print_review.request(self, path, checksum, pending)
        if evidence is None:
            return

        repo = self._repository()
        scope = repo.scope(self._invoice_id, self._mode)
        self._start_worker(
            lambda: print_review.save(repo.ledger, scope, path, evidence),
            self._print_reconciled, blocks_close=True,
        )

    def _print_reconciled(self, _: object) -> None:
        self._reload_pending = True
        self.print_reconciled.emit()

    def _reissue_document(self) -> None:
        index = self._documents.currentIndex()
        if index < 0 or self._archive is None:
            return
        path, checksum = self._files[index]
        if QMessageBox.question(
            self, "Neuausgabe", f"{path.name}\nAus gesichertem Stand eine neue Packliste erstellen?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        root = self._archive.packing_lists_dir

        def job() -> Path:
            repo = self._repository()
            scope = repo.scope(self._invoice_id, self._mode)
            return shipment_documents.reissue(repo.ledger, scope, root, path, checksum).path

        def saved(result: object) -> None:
            if isinstance(result, Path):
                self._new_path = result
                self._reload_pending = True

        self._start_worker(job, saved, blocks_close=True)

    def _setup_scanner(self, layout: QVBoxLayout) -> None:
        row = QHBoxLayout()
        self._package = QComboBox(self)
        self._package.setMinimumWidth(220)
        self._package.activated.connect(self._select_package)
        self._code = QLineEdit(self)
        self._code.setPlaceholderText("Barcode vom Paketlabel scannen/eingeben")
        self._confirm = ActionButton("Code zuordnen", "check", role="primary")
        self._confirm.clicked.connect(self._confirm_code)
        self._code.returnPressed.connect(self._confirm_code)
        self._confirm.setAutoDefault(False)
        self._correct = ActionButton("Code korrigieren", "draft")
        self._correct.clicked.connect(self._correct_code)
        self._correct.hide()
        self._reverse = ActionButton("Zuordnung korrigieren", "draft")
        self._reverse.setAutoDefault(False)
        self._reverse.clicked.connect(self._reverse_allocation)
        self._reverse.hide()
        row.addWidget(self._reverse)
        row.addWidget(self._correct)
        row.addWidget(self._package)
        row.addWidget(self._code, 1)
        row.addWidget(self._confirm)
        layout.addLayout(row)

    def _keyboard_order(self) -> None:
        controls = [self._search, self._filter, self._mode_picker, self._list, self._details,
                    self._package, self._code, self._confirm, self._reverse, self._correct, self._import_button,
                    self._documents, self._copy, self._label, self._resume, self._review, self._print_review, self._reissue, self._open]
        for first, second in zip(controls, controls[1:]):
            QWidget.setTabOrder(first, second)

    def _setup_search(self, layout: QVBoxLayout) -> None:
        self._search = QLineEdit()
        self._search.setPlaceholderText("Artikel, SKU, Referenz oder Code suchen")
        self._mode_picker = self._mode_control()
        self._filter = QComboBox()
        self._filter.addItems(["Alle", "Zuordnung offen", "Annahme offen", "Zugestellt", "Nur Archiv"])
        search_row = QHBoxLayout()
        search_row.addWidget(self._search, 1)
        search_row.addWidget(self._filter)
        search_row.addWidget(self._mode_picker)
        layout.addLayout(search_row)

    def _mode_control(self) -> QComboBox:
        picker = QComboBox(self)
        picker.addItems(["LIVE", "TEST"])
        picker.setCurrentText(self._mode)
        picker.setAccessibleName("Betriebsmodus des Verlaufs")
        picker.setVisible(self._base_archive is not None and self._mode in ("LIVE", "TEST"))
        picker.currentTextChanged.connect(self._switch_mode)
        return picker

    def _switch_mode(self, mode: str) -> None:
        if self._base_archive is None or self._worker is not None:
            self._mode_picker.setCurrentText(self._mode)
            return
        self._mode = mode
        self._archive = self._base_archive.for_mode(mode)
        self._entries.clear()
        self._pages.clear()
        self._files.clear()
        self._pending_prints.clear()
        self._missing.clear()
        self._new_path = None
        self._list.clear()
        self._details.clear()
        self._documents.clear()
        self._package.clear()
        self._code.clear()
        self._next_open = ""
        self._print_history.clear()
        self._corrections.clear()
        self._resume.hide()
        self._review.setVisible(mode == "LIVE")
        self._reload()

    def set_invoice_dates(self, planned: str, shipped: str) -> None:
        self._dates.setText(
            f"Planung · {planned or 'offen'}    /    Versanddatum laut Rechnung · {shipped or 'nicht erfasst'}"
        )
        self._dates.show()

    def _copy_code(self) -> None:
        entry = self._current_entry()
        if entry and entry.tracking_code:
            QApplication.clipboard().setText(entry.tracking_code)

    def _open_label(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        index = item.data(Qt.ItemDataRole.UserRole)
        entry = self._entries[index if index >= 0 else -index - 1]
        index = evidence_search.label_index(self._files, entry)
        if index >= 0:
            self._documents.setCurrentIndex(index)
            self._open_document()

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

    def _load(self) -> tuple[list[PlcParcelEvidence], list[tuple[Path, str]], bool, dict[str, str], dict[tuple[str, int], str], set[Path], dict[Path, tuple[str, str]], Pages]:
        args = {"invoice_id": self._invoice_id, "invoice_number": self._invoice_number}
        if self._mode:
            args["mode"] = self._mode
        repo = self._repository()
        entries = repo.list_parcel_evidence(**args)
        files: list[tuple[Path, str]] = []
        print_history: dict[str, str] = {}
        missing: set[Path] = set()
        pages: Pages = {}
        pending_prints: dict[Path, tuple[str, str]] = {}
        if self._archive and self._reference:
            archive = EvidenceArchive(self._archive, self._reference, self._invoice_number)
            files, print_history, missing, pending_prints, pages = archive.load(repo, repo.scope(self._invoice_id, self._mode), entries)
        pending = bool(repo.pending(self._invoice_id, self._mode)) if self._archive and self._mode == "LIVE" else False
        corrections = correction_notes(repo.ledger.changes(repo.scope(self._invoice_id, self._mode), "code_correction")) if self._archive else {}
        if self._archive and self._mode == "LIVE":
            for key, text in allocation_correction.notes(repo, self._invoice_id).items():
                corrections[key] = corrections.get(key, "") + text
        return entries, files, pending, print_history, corrections, missing, pending_prints, pages

    def _open_document(self) -> None:
        index = self._documents.currentIndex()
        if index < 0:
            return
        path, checksum = self._files[index]
        entry, pages = self._current_entry(), self._pages
        def display(result: object) -> None:
            if not isValid(self) or not self.isVisible():
                return
            if self._documents.currentIndex() != index or self._current_entry() is not entry:
                return
            if isinstance(result, QUrl):
                QDesktopServices.openUrl(result)

        self._start_worker(lambda: document_url(path, checksum, pages, entry), display)

    def _repository(self) -> PlcShipmentRepository:
        source = self._repository_source
        return source.resolve(PlcShipmentRepository) if isinstance(source, Container) else source

    def _render(self, result: object) -> None:
        if self._closing:
            return
        if not isinstance(result, tuple):
            return
        selected = self._documents.currentIndex()
        archive_path = self._files[selected][0] if selected >= 0 and self._filter.currentIndex() == 4 else None
        entries, self._files = result[:2]
        self._resume.setVisible(len(result) > 2 and result[2])
        self._print_history = result[3] if len(result) > 3 else {}
        self._corrections = result[4] if len(result) > 4 else {}
        previous = self._list.currentItem()
        top = self._list.itemAt(1, 1)
        selection = previous.data(Qt.ItemDataRole.UserRole + 1) if previous else None
        anchor = top.data(Qt.ItemDataRole.UserRole + 1) if top else None
        scroll = self._details.verticalScrollBar().value()
        self._entries = sorted(entries, key=lambda e: (e.created_at, e.shipment_id, -e.package_number), reverse=True)
        self._pages = result[7] if len(result) > 7 else {}
        self._pending_prints = result[6] if len(result) > 6 else {}
        self._render_documents(result[5] if len(result) > 5 else set())
        self._filter_entries()
        if selection:
            self._restore_selection(selection, anchor, scroll)
        self._focus_scanner(selection is None)
        if archive_path is not None:
            self._documents.setCurrentIndex(next((i for i, (path, _) in enumerate(self._files) if path == archive_path), -1))
            self._details.verticalScrollBar().setValue(scroll)
        self._select_reissue()
        if self._archive is not None and (self._entries or self._files):
            owner = self.parentWidget()
            while owner is not None and not hasattr(owner, "_tabs"):
                owner = owner.parentWidget()
            if owner is not None and not getattr(owner, "_tab_selected", False):
                owner._tabs.setCurrentIndex(1)

    def _render_scanner(self, entries: list[PlcParcelEvidence]) -> None:
        self._package.clear()
        self._scanner_rows.clear()
        for key, title in scanner_choices(entries):
            self._scanner_rows[key] = self._package.count()
            self._package.addItem(title, key)
        enabled = self._package.count() > 0
        self._package.setVisible(enabled)
        self._code.setVisible(enabled)
        self._confirm.setVisible(enabled)
        self._confirm.setEnabled(enabled and self._worker is None)

    def _render_documents(self, missing: set[Path]) -> None:
        self._missing = missing
        self._documents.clear()
        for path, checksum in self._files:
            title = print_review.document_title(path, checksum)
            self._documents.addItem(f"Nicht verfügbar · {title}" if path in self._missing else title)
            self._documents.setItemData(self._documents.count() - 1, path.name, Qt.ItemDataRole.ToolTipRole)
        self._document_selected(self._documents.currentIndex())
    def _select_reissue(self) -> None:
        if self._new_path is not None:
            index = next((i for i, (path, _) in enumerate(self._files) if path == self._new_path), -1)
            self._documents.setCurrentIndex(index)
            self._new_path = None

    def _focus_scanner(self, initial: bool) -> None:
        if self._next_open:
            for index in range(self._package.count()):
                if self._package.itemData(index)[0] == self._next_open:
                    self._package.setCurrentIndex(index)
                    self._select_package(index)
                    break
            self._next_open = ""
        elif initial and self._package.count():
            self._select_package(0)

    def _select_package(self, index: int) -> None:
        key = self._package.itemData(index)
        for row in range(self._list.count()):
            if self._list.item(row).data(Qt.ItemDataRole.UserRole + 1) == key:
                self._list.setCurrentRow(row)
                return

    def _current_entry(self) -> PlcParcelEvidence | None:
        item = self._list.currentItem()
        if item is None:
            return None
        index = item.data(Qt.ItemDataRole.UserRole)
        return self._entries[index] if 0 <= index < len(self._entries) else None

    def _restore_selection(
        self, previous: tuple[str, int | None], top: tuple[str, int | None] | None, scroll: int
    ) -> None:
        rows = {self._list.item(i).data(Qt.ItemDataRole.UserRole + 1): i for i in range(self._list.count())}
        if previous in rows:
            self._list.setCurrentRow(rows[previous])
            self._details.verticalScrollBar().setValue(scroll)
        if top in rows:
            self._list.scrollToItem(self._list.item(rows[top]), QListWidget.ScrollHint.PositionAtTop)

    def _filter_entries(self) -> None:
        search = self._search.text().casefold().strip()
        mode = self._filter.currentIndex()
        selected = self._list.currentItem()
        key = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        self._list.clear()
        self._correct.hide()
        self._reverse.hide()
        self._copy.hide()
        self._label.hide()
        self._show_scanner(False)
        rows = list(evidence_search.matching_rows(self._entries, search, mode))
        self._render_scanner([self._entries[index] for index, _, _ in rows if index >= 0])
        for index, text, identity in rows:
            self._list.addItem(text)
            item = self._list.item(self._list.count() - 1)
            item.setData(Qt.ItemDataRole.UserRole, index)
            item.setData(Qt.ItemDataRole.UserRole + 1, identity)
            if key == index:
                self._list.setCurrentItem(item)
        if self._list.currentRow() < 0:
            self._list.setCurrentRow(0)
        self._show_empty_result(mode)

    def _show_empty_result(self, mode: int) -> None:
        if not self._list.count():
            self._documents.setCurrentIndex(-1)
            self._details.setPlainText("Keine passenden Pakete · Archivkandidaten unten prüfen")
            if mode == 4:
                self._documents.setCurrentIndex(0)
                self._details.setPlainText("\n".join(path.name for path, _ in self._files))
        if self._archive is None:
            self._details.setHtml("".join(
                f"<h3>{html.escape(entry.reference)}</h3>" + self._parcel_html(entry)
                for entry in self._entries
            ))

    def _show_scanner(self, visible: bool) -> None:
        if self._archive is not None:
            self._package.setVisible(visible)
            self._confirm.setVisible(visible)
            self._code.setVisible(visible)

    def _detail(self, row: int) -> None:
        if row < 0:
            return
        index = self._list.item(row).data(Qt.ItemDataRole.UserRole)
        if index < 0:
            shipment = self._entries[-index - 1]
            label = evidence_search.label_index(self._files, shipment)
            self._documents.setCurrentIndex(label)
            self._label.setVisible(label >= 0)
            self._label.setText("Sammellabel")
            self._reverse.hide()
            self._correct.hide()
            self._copy.hide()
            self._show_scanner(False)
            self._details.setPlainText(f"{shipment.reference} · Code ohne Paketzuordnung · Sammeldokument prüfen")
            return
        entry = self._entries[index]
        self._reverse.setVisible(allocation_correction.available(entry, self._mode, self._archive is not None))
        self._correct.setVisible(bool(entry.tracking_code and entry.package_count > 1))
        self._copy.setVisible(bool(entry.tracking_code))
        self._label.setVisible(evidence_search.label_index(self._files, entry) >= 0)
        self._label.setText("Sammellabel" if not entry.tracking_code else "Label ansehen")
        title = heading(entry, self._print_history, self._corrections)
        self._details.setHtml(title + self._parcel_html(entry))
        highlight_articles(self._details, self._search.text(), len(entry.contents))
        target = (entry.shipment_id, entry.package_number)
        selection = self._scanner_rows.get(target, -1)
        if selection >= 0:
            self._package.setCurrentIndex(selection)
        if target != self._scan_target:
            self._code.clear()
            self._scan_target = target
        self._show_scanner(selection >= 0)
        self._documents.setCurrentIndex(original_index(self._files, entry))

    def _set_busy(self, busy: bool) -> None:
        self._mode_picker.setEnabled(not busy)
        self._import_button.setEnabled(not busy)
        self._resume.setEnabled(not busy and not self._pending_prints)
        self._resume.setToolTip("Zuerst den Druckauftrag abgleichen" if self._pending_prints else "")
        self._print_review.setEnabled(not busy)
        self._reissue.setEnabled(not busy)
        self._documents.setEnabled(not busy)
        self._document_selected(self._documents.currentIndex())
        self._label.setEnabled(not busy)
        self._review.setEnabled(not busy and self._archive is not None and self._mode == "LIVE")
        self._confirm.setEnabled(not busy and self._package.count() > 0)
        self._reverse.setEnabled(not busy)
        self._correct.setEnabled(not busy)
        self._package.setEnabled(not busy)
        self._code.setEnabled(not busy)

    def _show_error(self, exc: Exception) -> None:
        if not self._closing:
            QMessageBox.warning(self, "PLC-Paketnachweis", str(exc))

    def _worker_finished(self, worker: BackgroundWorker) -> None:
        if not isValid(self):
            return
        if self._worker is worker:
            self._worker = None
        if self._write_worker is worker:
            self._write_worker = None
            self.write_state_changed.emit(False)
        if self._closing:
            return
        if self._reload_pending:
            self._reload_pending = False
            self._reload()
            return
        self._set_busy(False)
        if self._refocus_code and self._code.isVisible():
            self._code.setFocus()
            self._code.selectAll()
        self._refocus_code = False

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
            self.write_state_changed.emit(True)
        worker.signals.result.connect(on_result)
        worker.signals.error.connect(self._show_error)
        worker.signals.finished.connect(lambda current=worker: self._worker_finished(current))
        worker.start()

    _parcel_html = staticmethod(parcel_html)

    def _import_tracking(self) -> None:
        filename, _filter = QFileDialog.getOpenFileName(
            self, "Originale Post-Trackingdatei auswaehlen", "", "Post-Tracking XML (*.xml)"
        )
        if not filename:
            return

        def job() -> int | tuple[int, int, int]:
            if self._mode:
                return self._repository().import_tracking_counts(
                    Path(filename).read_bytes(), invoice_id=self._invoice_id, mode=self._mode
                )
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
            message = f"{count} neue Post-Ereignisse"
            if isinstance(result, tuple):
                message = f"{result[0]} neu · {result[1]} bereits bekannt · {result[2]} nicht zugehörig"
            QMessageBox.information(
                self,
                "Post-Tracking",
                message,
            )
            self._reload_pending = True

        self._start_worker(job, on_imported, blocks_close=True)

    def _reverse_allocation(self) -> None:
        entry = self._current_entry()
        if entry is None or self._mode != "LIVE":
            return
        change = allocation_correction.choose(self, entry)
        if change is not None:
            self._start_worker(
                lambda: self._repository().reverse_allocation(self._invoice_id, change),
                self._allocation_saved, blocks_close=True,
            )

    def _allocation_saved(self, _: object) -> None:
        self._reload_pending = True
        self.allocation_changed.emit()

    def _correct_code(self) -> None:
        entry = self._current_entry()
        if not entry or not entry.tracking_code:
            return
        code, ok = QInputDialog.getText(self, "Code korrigieren", "Neuen Labelcode scannen")
        if not ok or not code.strip():
            return
        reason, ok = QInputDialog.getText(self, "Code korrigieren", "Begründung")
        if not ok or not reason.strip():
            return

        other = allocation_correction.swap_target(self._entries, entry, code.strip())
        if other and not allocation_correction.confirm_swap(self, entry, other):
            return

        def job() -> None:
            self._repository().correct_code(
                invoice_id=self._invoice_id, mode=entry.mode, shipment_id=entry.shipment_id,
                package_number=entry.package_number, code=code.strip(), reason=reason,
                swap_package=other.package_number if other else None, expected_code=entry.tracking_code,
            )

        self._start_worker(job, lambda _: setattr(self, "_reload_pending", True), blocks_close=True)

    def _confirm_code(self) -> None:
        selection = self._package.currentData()
        if not selection or self._write_worker is not None:
            return
        shipment_id, package_number = selection
        tracking_code = self._code.text().strip()
        self._refocus_code = True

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
                QMessageBox.warning(
                    self,
                    "PLC-Code",
                    "Der Code gehört nicht zu dieser Sendung oder ist bereits einem anderen Paket zugeordnet.",
                )
                return
            self._code.clear()
            self._reload_pending = True
            self._next_open = shipment_id

        self._start_worker(job, on_confirmed, blocks_close=True)
