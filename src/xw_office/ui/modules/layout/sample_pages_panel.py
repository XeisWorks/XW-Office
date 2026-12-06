"""UI panel: export selected PDF pages as web-optimized JPG sample pages."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from xw_office.core.onedrive_paths import portable_onedrive_path, resolve_account_path
from xw_office.core.worker import BackgroundWorker
from xw_office.services.layout.sample_pages_models import (
    DEFAULT_MAX_SIZE_KB,
    DEFAULT_TARGET_HEIGHT_PX,
    SamplePageExportError,
    SamplePageExportResult,
    SamplePageExportSettings,
    SamplePageJob,
    parse_page_numbers,
)
from xw_office.services.layout.sample_pages_service import SamplePageExportService
from xw_office.ui.modules.layout.sample_page_preview import SamplePagePreview

if TYPE_CHECKING:
    from xw_office.repositories.settings_kv import SettingKvRepository

_OUTPUT_FOLDER_SETTING_KEY = "layout.sample_pages.output_folder"
_WATERMARK_SETTING_KEY = "layout.sample_pages.watermark_image"
_LEGACY_OUTPUT_FOLDER = r"OneDrive - XeisWorks\02 XeisWorks\27 Notenbeispiele"
_LEGACY_WATERMARK_IMAGE = r"OneDrive - XeisWorks\02 XeisWorks\01 Grafik\XeisWorks_NEU.png"
_COL_PDF = 0
_COL_PAGES = 1
_COL_WATERMARK_PAGES = 2
_COL_STATUS = 3


def _default_output_folder() -> str:
    return _display_path(_LEGACY_OUTPUT_FOLDER)


def _default_watermark_image() -> str:
    return _display_path(_LEGACY_WATERMARK_IMAGE)


def _display_path(value: str) -> str:
    try:
        return resolve_account_path(value)
    except (ValueError, OSError):
        # Keep the intended destination visible; export will explain the problem.
        return value


class SamplePagesPanel(QWidget):
    """Pick PDFs + page numbers, export each page as a web-optimized JPG."""

    def __init__(
        self,
        service: SamplePageExportService,
        settings_repo: SettingKvRepository | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._settings_repo = settings_repo
        self._local_settings = QSettings("XeisWorks", "XW Office")
        self._worker: BackgroundWorker | None = None
        self._preview_path = ""

        root = QVBoxLayout(self)
        intro = QLabel(
            "Wählt aus einer oder mehreren PDFs bestimmte Seiten aus (z. B. 1,5,7 oder 8-12). "
            "Normale Seiten werden als webkomprimierte JPGs exportiert; für Wasserzeichen-Seiten "
            "wird das Bild diagonal halb abgedeckt und mit dem gewählten Wasserzeichen versehen."
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        file_row = QHBoxLayout()
        add_button = ActionButton("PDFs hinzufügen", "draft")
        add_button.clicked.connect(self._add_pdfs)
        file_row.addWidget(add_button)
        remove_button = ActionButton("Entfernen", "close")
        remove_button.clicked.connect(self._remove_selected)
        file_row.addWidget(remove_button)
        self._open_pdf_button = ActionButton("PDF", "eye")
        self._open_pdf_button.setEnabled(False)
        self._open_pdf_button.clicked.connect(self._open_pdf)
        file_row.addWidget(self._open_pdf_button)
        file_row.addStretch()
        root.addLayout(file_row)
        self._file_controls = (add_button, remove_button, self._open_pdf_button)

        self._table = QTableWidget(0, 4)
        self._table.verticalHeader().setDefaultSectionSize(28)
        self._table.horizontalHeader().setFixedHeight(30)
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.setHorizontalHeaderLabels(
            [
                "PDF-Datei",
                "Normal",
                "Wasserzeichen",
                "Status",
            ]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(_COL_PDF, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_PAGES, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(_COL_WATERMARK_PAGES, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(_COL_PAGES, 105)
        header.resizeSection(_COL_WATERMARK_PAGES, 145)
        normal_header = self._table.horizontalHeaderItem(_COL_PAGES)
        watermark_header = self._table.horizontalHeaderItem(_COL_WATERMARK_PAGES)
        assert normal_header is not None and watermark_header is not None
        normal_header.setToolTip("Normale Seiten, z. B. 1,5,7 oder 8-12")
        watermark_header.setToolTip(
            "Seiten mit diagonaler Abdeckung und Wasserzeichen"
        )
        header.setSectionResizeMode(_COL_STATUS, QHeaderView.ResizeMode.Stretch)
        self._table.setMinimumHeight(180)
        self._preview = SamplePagePreview()
        self._preview.selection_requested.connect(self._select_preview_page)
        self._preview.page_changed.connect(self._refresh_page_selection)
        self._table.currentCellChanged.connect(self._refresh_preview)
        self._table.itemChanged.connect(self._refresh_page_selection)
        self._table.itemChanged.connect(self._mark_changed_selection)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._table)
        splitter.addWidget(self._preview)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([650, 650])
        root.addWidget(splitter, stretch=1)

        settings_group = QGroupBox("Einstellungen")
        settings_layout = QVBoxLayout(settings_group)

        folder_row = QHBoxLayout()
        self._output_folder_edit = QLineEdit(self._load_output_folder())
        self._output_folder_edit.setToolTip(
            "OneDrive-Ordner werden kontobezogen auf allen PCs gespeichert. "
            "Andere Ordner gelten nur auf diesem PC."
        )
        folder_row.addWidget(QLabel("Ausgabeordner:"))
        folder_row.addWidget(self._output_folder_edit, stretch=1)
        browse_button = ActionButton("Ordner", "folder")
        browse_button.clicked.connect(self._pick_output_folder)
        folder_row.addWidget(browse_button)
        settings_layout.addLayout(folder_row)

        numbers_row = QHBoxLayout()
        numbers_row.addWidget(QLabel("Zielhöhe (px):"))
        self._height_spin = QSpinBox()
        self._height_spin.setRange(100, 6000)
        self._height_spin.setValue(DEFAULT_TARGET_HEIGHT_PX)
        numbers_row.addWidget(self._height_spin)
        numbers_row.addWidget(QLabel("Max. Dateigröße (KB):"))
        self._max_size_spin = QSpinBox()
        self._max_size_spin.setRange(10, 10000)
        self._max_size_spin.setValue(DEFAULT_MAX_SIZE_KB)
        numbers_row.addWidget(self._max_size_spin)
        numbers_row.addStretch()
        settings_layout.addLayout(numbers_row)

        watermark_row = QHBoxLayout()
        watermark_row.addWidget(QLabel("Wasserzeichen-Bild:"))
        self._watermark_image_edit = QLineEdit(
            self._load_path(_WATERMARK_SETTING_KEY, _default_watermark_image())
        )
        self._watermark_image_edit.setPlaceholderText("Für Wasserzeichen-Seiten erforderlich (PNG, JPG, WebP …)")
        watermark_row.addWidget(self._watermark_image_edit, stretch=1)
        watermark_button = ActionButton("Bild", "file")
        watermark_button.clicked.connect(self._pick_watermark_image)
        watermark_row.addWidget(watermark_button)
        settings_layout.addLayout(watermark_row)
        root.addWidget(settings_group)
        self._settings_group = settings_group

        action_row = QHBoxLayout()
        self._generate_button = ActionButton("Beispielseiten erzeugen", "draft", role="primary")
        self._generate_button.clicked.connect(self._start_export)
        action_row.addWidget(self._generate_button)
        self._open_folder_button = ActionButton("Ausgabeordner", "folder")
        self._open_folder_button.setEnabled(False)
        self._open_folder_button.clicked.connect(self._open_output_folder)
        action_row.addWidget(self._open_folder_button)
        action_row.addStretch()
        root.insertLayout(2, action_row)

        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        root.addWidget(self._progress)

        self._status_label = QLabel("Bereit.")
        self._status_label.setWordWrap(True)
        root.addWidget(self._status_label)
        self._output_folder_edit.textChanged.connect(self._update_open_folder)
        self._update_open_folder()

    # ------------------------------------------------------------------
    # Output folder persistence
    # ------------------------------------------------------------------

    def _load_output_folder(self) -> str:
        return self._load_path(_OUTPUT_FOLDER_SETTING_KEY, _default_output_folder())

    def _load_path(self, key: str, default: str) -> str:
        if self._settings_repo is not None:
            local = self._local_settings.value(key, "", type=str)
            if isinstance(local, str) and local:
                return _display_path(local)
            value = self._settings_repo.get_value_json(key)
            if value:
                return _display_path(value)
        return default

    def _save_path(self, key: str, value: str) -> None:
        if self._settings_repo is not None:
            portable = portable_onedrive_path(value)
            if portable:
                self._settings_repo.set_value_json(key, portable)
                self._local_settings.remove(key)
            else:
                # Non-OneDrive folders are machine-local, not shared database settings.
                self._local_settings.setValue(key, value)

    def _pick_output_folder(self) -> None:
        start = self._output_folder_edit.text().strip() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "Ausgabeordner wählen", start)
        if selected:
            self._output_folder_edit.setText(selected)
            self._save_path(_OUTPUT_FOLDER_SETTING_KEY, selected)

    def _pick_watermark_image(self) -> None:
        start = self._watermark_image_edit.text().strip() or str(Path.home())
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            "Wasserzeichen-Bild auswählen",
            start,
            "Bilddateien (*.png *.jpg *.jpeg *.webp *.bmp);;Alle Dateien (*)",
        )
        if selected:
            self._watermark_image_edit.setText(selected)
            self._save_path(_WATERMARK_SETTING_KEY, selected)

    # ------------------------------------------------------------------
    # PDF table
    # ------------------------------------------------------------------

    def _add_pdfs(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(self, "PDF-Dateien wählen", "", "PDF-Dateien (*.pdf)")
        self._add_pdf_paths(paths)

    def _add_pdf_paths(self, paths: list[str]) -> None:
        existing = {
            str(item.data(Qt.ItemDataRole.UserRole)).casefold()
            for row in range(self._table.rowCount())
            if (item := self._table.item(row, _COL_PDF)) is not None
        }
        for path in paths:
            if path.casefold() in existing:
                continue
            existing.add(path.casefold())
            row = self._table.rowCount()
            self._table.insertRow(row)
            pdf_item = QTableWidgetItem(Path(path).name)
            pdf_item.setFlags(pdf_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            pdf_item.setData(Qt.ItemDataRole.UserRole, path)
            pdf_item.setToolTip(path)
            self._table.setItem(row, _COL_PDF, pdf_item)
            self._table.setItem(row, _COL_PAGES, QTableWidgetItem(""))
            self._table.setItem(row, _COL_WATERMARK_PAGES, QTableWidgetItem(""))
            status = QTableWidgetItem("Keine Seiten gewählt")
            status.setFlags(status.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._table.setItem(row, _COL_STATUS, status)
            self._table.selectRow(row)
            self._table.setCurrentCell(row, _COL_PDF)

    def _remove_selected(self) -> None:
        for row in sorted({index.row() for index in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(row)
        self._refresh_preview()

    def _current_pdf(self) -> str:
        item = self._table.item(self._table.currentRow(), _COL_PDF)
        return str(item.data(Qt.ItemDataRole.UserRole) or "") if item else ""

    def _refresh_preview(self, *_args: object) -> None:
        path = self._current_pdf()
        self._open_pdf_button.setEnabled(bool(path))
        if path == self._preview_path:
            return
        self._preview_path = path
        if path:
            self._preview.load(path)
        else:
            self._preview.clear()
        self._refresh_page_selection()

    def _open_pdf(self) -> None:
        path = self._current_pdf()
        if not path or not Path(path).is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.warning(self, "PDF öffnen", "Die PDF-Datei konnte nicht geöffnet werden.")

    def _selected_pages(self) -> tuple[set[int], set[int]]:
        row = self._table.currentRow()
        selections = []
        for column in (_COL_PAGES, _COL_WATERMARK_PAGES):
            item = self._table.item(row, column)
            raw = item.text().strip() if item else ""
            selections.append(set(parse_page_numbers(raw, page_count=self._preview.page_count)) if raw else set())
        return selections[0], selections[1]

    def _refresh_page_selection(self, *_args: object) -> None:
        if not self._preview.page_count:
            return
        try:
            normal, watermark = self._selected_pages()
        except SamplePageExportError as exc:
            self._preview.set_selection(f"Eingabe prüfen: {exc}")
            return
        page = self._preview.page_number
        mode = (
            "Konflikt" if page in normal and page in watermark
            else "Normal" if page in normal
            else "Mit Wasserzeichen" if page in watermark
            else "Nicht ausgewählt"
        )
        self._preview.set_selection(
            f"Seite {page}: {mode} · Auswahl: {len(normal)} normal, {len(watermark)} mit Wasserzeichen"
        )

    def _select_preview_page(self, page: int, mode: str) -> None:
        row = self._table.currentRow()
        if row < 0 or not 1 <= page <= self._preview.page_count:
            return
        try:
            normal, watermark = self._selected_pages()
        except SamplePageExportError as exc:
            QMessageBox.warning(self, "Eingabe prüfen", str(exc))
            return
        normal.discard(page)
        watermark.discard(page)
        if mode == "normal":
            normal.add(page)
        elif mode == "watermark":
            watermark.add(page)
        for column, pages in ((_COL_PAGES, normal), (_COL_WATERMARK_PAGES, watermark)):
            item = self._table.item(row, column)
            if item is not None:
                item.setText(",".join(map(str, sorted(pages))))

    def _mark_changed_selection(self, item: QTableWidgetItem) -> None:
        if item.column() not in (_COL_PAGES, _COL_WATERMARK_PAGES):
            return
        status = self._table.item(item.row(), _COL_STATUS)
        if status is not None:
            status.setText("Auswahl geändert")

    def _collect_jobs(self) -> list[SamplePageJob]:
        import fitz  # type: ignore[import-untyped]

        jobs: list[SamplePageJob] = []
        for row in range(self._table.rowCount()):
            pdf_item = self._table.item(row, _COL_PDF)
            pages_item = self._table.item(row, _COL_PAGES)
            watermark_pages_item = self._table.item(row, _COL_WATERMARK_PAGES)
            status_item = self._table.item(row, _COL_STATUS)
            raw_path = str(pdf_item.data(Qt.ItemDataRole.UserRole) or "") if pdf_item else ""
            pdf_path = Path(raw_path)
            pages_text = pages_item.text() if pages_item else ""
            watermark_pages_text = watermark_pages_item.text() if watermark_pages_item else ""
            if not raw_path or not pages_text.strip() and not watermark_pages_text.strip():
                if status_item:
                    status_item.setText("Übersprungen: keine Seitenangabe.")
                continue
            try:
                with fitz.open(pdf_path) as doc:
                    page_count = doc.page_count
                pages = parse_page_numbers(pages_text, page_count=page_count) if pages_text.strip() else ()
                watermark_pages = (
                    parse_page_numbers(watermark_pages_text, page_count=page_count)
                    if watermark_pages_text.strip()
                    else ()
                )
                overlap = sorted(set(pages).intersection(watermark_pages))
                if overlap:
                    raise SamplePageExportError(
                        "Seiten dürfen nicht gleichzeitig normal und mit Wasserzeichen ausgewählt sein: "
                        f"{', '.join(map(str, overlap))}."
                    )
            except Exception as exc:  # noqa: BLE001 - surfaced per row, then re-raised with file context
                if status_item:
                    status_item.setText(f"Fehler: {exc}")
                raise SamplePageExportError(f'"{pdf_path.name}": {exc}') from exc
            jobs.append(
                SamplePageJob(pdf_path=pdf_path, pages=pages, watermarked_pages=watermark_pages)
            )
            if status_item:
                status_item.setText("Bereit.")
        return jobs

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def _start_export(self) -> None:
        try:
            jobs = self._collect_jobs()
        except SamplePageExportError as exc:
            QMessageBox.warning(self, "Eingabe prüfen", str(exc))
            return
        if not jobs:
            QMessageBox.information(self, "Keine Auswahl", "Bitte mindestens eine PDF mit Seitenangabe hinzufügen.")
            return

        watermark_image = self._watermark_image_edit.text().strip()
        try:
            output_folder = resolve_account_path(
                self._output_folder_edit.text().strip() or _default_output_folder()
            )
            if watermark_image and any(job.watermarked_pages for job in jobs):
                watermark_image = resolve_account_path(watermark_image)
        except (ValueError, OSError) as exc:
            self._status_label.setText(str(exc))
            QMessageBox.warning(self, "Pfad prüfen", str(exc))
            return
        if any(job.watermarked_pages for job in jobs):
            if not watermark_image:
                QMessageBox.warning(
                    self,
                    "Wasserzeichen-Bild fehlt",
                    "Bitte für die Wasserzeichen-Seiten ein Wasserzeichen-Bild auswählen.",
                )
                return
            if not Path(watermark_image).is_file():
                QMessageBox.warning(
                    self,
                    "Wasserzeichen-Bild nicht gefunden",
                    f'Die Wasserzeichen-Datei existiert nicht:\n{watermark_image}',
                )
                return

        self._output_folder_edit.setText(output_folder)
        self._save_path(_OUTPUT_FOLDER_SETTING_KEY, output_folder)
        if any(job.watermarked_pages for job in jobs):
            self._watermark_image_edit.setText(watermark_image)
            self._save_path(_WATERMARK_SETTING_KEY, watermark_image)
        settings = SamplePageExportSettings(
            output_folder=Path(output_folder),
            target_height_px=self._height_spin.value(),
            max_size_kb=self._max_size_spin.value(),
            watermark_path=Path(watermark_image) if watermark_image else None,
        )

        worker: BackgroundWorker

        def job() -> list[SamplePageExportResult]:
            return self._service.export(
                jobs,
                settings,
                progress=lambda percent, message: worker.signals.progress.emit(percent, message),
            )

        worker = BackgroundWorker(job)
        self._worker = worker
        worker.signals.progress.connect(self._on_progress)
        worker.signals.result.connect(lambda results: self._on_result(results, output_folder))
        worker.signals.error.connect(self._on_error)
        worker.signals.finished.connect(self._on_finished)
        self._generate_button.setEnabled(False)
        self._set_editing_enabled(False)
        self._progress.setValue(0)
        self._status_label.setText("Export wird vorbereitet …")
        worker.start()

    def _on_progress(self, percent: int, message: str) -> None:
        self._progress.setValue(percent)
        self._status_label.setText(message)

    def _on_result(self, results: object, output_folder: str) -> None:
        if not isinstance(results, list):
            return
        total_kb = sum(r.file_size_bytes for r in results if isinstance(r, SamplePageExportResult)) / 1024
        watermarked_count = sum(
            r.is_watermarked for r in results if isinstance(r, SamplePageExportResult)
        )
        self._progress.setValue(100)
        self._status_label.setText(
            f"{len(results)} Seite(n) exportiert nach {output_folder} "
            f"({watermarked_count} mit Wasserzeichen, gesamt {total_kb:.0f} KB)."
        )
        self._update_open_folder()
        counts: dict[Path, int] = {}
        for result in results:
            counts[result.pdf_path] = counts.get(result.pdf_path, 0) + 1
        for row in range(self._table.rowCount()):
            pdf_item = self._table.item(row, _COL_PDF)
            status_item = self._table.item(row, _COL_STATUS)
            if pdf_item is not None and status_item is not None:
                path = Path(pdf_item.data(Qt.ItemDataRole.UserRole))
                if path in counts:
                    status_item.setText(f"{counts[path]} exportiert")
        oversized = sum(r.file_size_bytes > self._max_size_spin.value() * 1024 for r in results)
        if oversized:
            self._status_label.setText(
                self._status_label.text() + f" Achtung: {oversized} JPG(s) über dem Größenlimit."
            )

    def _on_error(self, exc: BaseException) -> None:
        self._status_label.setText(f"Export fehlgeschlagen: {exc}")
        for row in range(self._table.rowCount()):
            item = self._table.item(row, _COL_STATUS)
            if item is not None and item.text() == "Bereit.":
                item.setText("Export fehlgeschlagen")
        QMessageBox.critical(self, "Export fehlgeschlagen", str(exc))

    def _on_finished(self) -> None:
        self._worker = None
        self._generate_button.setEnabled(True)
        self._set_editing_enabled(True)
        self._update_open_folder()

    def _set_editing_enabled(self, enabled: bool) -> None:
        self._table.setEnabled(enabled)
        self._preview.setEnabled(enabled)
        self._settings_group.setEnabled(enabled)
        for button in self._file_controls:
            button.setEnabled(enabled)
        self._open_pdf_button.setEnabled(enabled and bool(self._current_pdf()))

    def _update_open_folder(self, *_args: object) -> None:
        try:
            path = resolve_account_path(self._output_folder_edit.text())
            self._open_folder_button.setEnabled(Path(path).is_dir())
        except (ValueError, OSError):
            self._open_folder_button.setEnabled(False)

    def _open_output_folder(self) -> None:
        try:
            path = resolve_account_path(self._output_folder_edit.text())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Ordner öffnen", str(exc))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.warning(self, "Ordner öffnen", "Der Ausgabeordner konnte nicht geöffnet werden.")
