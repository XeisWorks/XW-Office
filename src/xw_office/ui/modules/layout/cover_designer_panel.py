"""Cover designer for the Layout module: edit fields and export the live preview."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

import io
import shutil
from pathlib import Path
from typing import Literal, TYPE_CHECKING

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from xw_office.services.layout.cover_designer import (
    BACKGROUND_EXTENSIONS, REPO_BACKGROUNDS, CoverBackground, CoverDesign,
    CoverDesignerError, CoverText, Layout, discover_backgrounds, find_cover_fonts,
    load_cover_background, missing_fonts, render_cover, suggested_cover_name,
)

if TYPE_CHECKING:
    from PIL import Image


class _CoverPreview(QLabel):
    def __init__(self) -> None:
        super().__init__("Cover-Vorschau")
        self._original = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(240, 320)

    def set_image(self, image: Image.Image | None) -> None:
        self._original = QPixmap()
        if image is not None:
            output = io.BytesIO()
            image.save(output, format="PNG")
            self._original.loadFromData(output.getvalue())
        self._fit()

    def _fit(self) -> None:
        if self._original.isNull():
            self.clear()
            self.setText("Keine Vorschau verfügbar")
        else:
            self.setPixmap(self._original.scaled(
                self.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self._original.isNull():
            self._fit()


class CoverDesignerPanel(QWidget):
    """Independent desktop designer using local or synchronized background files."""

    def __init__(self, parent: QWidget | None = None, *, repo_dir: Path = REPO_BACKGROUNDS) -> None:
        super().__init__(parent)
        self._repo_dir = repo_dir
        self._settings = QSettings("XeisWorks", "XW Office")
        self._initialized = False
        self._backgrounds: list[CoverBackground] = []
        self._fonts: dict[str, Path] = {}
        self._cached_path: Path | None = None
        self._background: Image.Image | None = None
        self._design: CoverDesign | None = None
        self._last_export: Path | None = None

        root = QVBoxLayout(self)
        intro = QLabel(
            "Erstelle ein XeisWorks-Cover mit Originaltypografie und festem Editionsbalken. "
            "Die Vorschau entspricht dem gespeicherten Bild."
        )
        intro.setWordWrap(True)
        root.addWidget(intro)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        root.addWidget(split, stretch=1)

        form_page = QWidget()
        form_layout = QVBoxLayout(form_page)
        form_layout.setContentsMargins(0, 0, 8, 0)
        backgrounds = QGroupBox("Hintergrund")
        bg_layout = QVBoxLayout(backgrounds)
        self._template = QComboBox()
        self._template.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._template.setMinimumContentsLength(16)
        self._template.currentIndexChanged.connect(self._template_changed)
        bg_layout.addWidget(self._template)
        bg_actions = QHBoxLayout()
        self._refresh = ActionButton("Aktualisieren", "refresh")
        self._refresh.clicked.connect(self._reload)
        self._import_button = ActionButton("Hintergrund", "draft")
        self._import_button.clicked.connect(self._import_background)
        bg_actions.addWidget(self._refresh)
        bg_actions.addWidget(self._import_button)
        bg_layout.addLayout(bg_actions)
        folder_button = ActionButton("Repo-Ordner", "folder")
        folder_button.clicked.connect(self._open_repo)
        bg_layout.addWidget(folder_button)
        self._layout = QComboBox()
        self._layout.addItems(["Schriftfeld links · Blasmusik", "Schriftfeld mittig · Mnozil / Blechhaufn"])
        self._layout.currentIndexChanged.connect(self._schedule_preview)
        bg_layout.addWidget(self._layout)
        note = QLabel("Textfreie Vorlagen mit weißem Schriftfeld verwenden. Repo und OneDrive werden automatisch durchsucht.")
        note.setWordWrap(True)
        bg_layout.addWidget(note)
        form_layout.addWidget(backgrounds)

        text_group = QGroupBox("Cover-Texte")
        fields = QFormLayout(text_group)
        fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._composer = QLineEdit()
        self._composer.setPlaceholderText("z. B. Jindřich Praveček")
        self._title_mode = QComboBox()
        self._title_mode.addItems(["Einzeilig", "Zweizeilig"])
        self._title_mode.currentIndexChanged.connect(self._title_mode_changed)
        self._title = QLineEdit()
        self._title.setPlaceholderText("z. B. Astronaut")
        self._second_line = QLineEdit()
        self._second_line.setPlaceholderText("Zweite Titelzeile")
        self._second_line.setEnabled(False)
        self._arranger = QLineEdit()
        self._arranger.setPlaceholderText("z. B. Jindřich Praveček")
        self._edition = QLineEdit()
        self._edition.setPlaceholderText("z. B. Sinfonisches Blasorchester")
        fields.addRow("Komponist", self._composer)
        fields.addRow("Titel-Layout", self._title_mode)
        fields.addRow("Titel", self._title)
        fields.addRow("Titelzeile 2", self._second_line)
        self._arranger.setToolTip("Eintrag unter ARRANGEUR: im Cover")
        fields.addRow("Arrangeur", self._arranger)
        fields.addRow("Edition", self._edition)
        for field in (self._composer, self._title, self._second_line, self._arranger, self._edition):
            field.textChanged.connect(self._schedule_preview)
        form_layout.addWidget(text_group)

        self._font_status = QLabel("")
        self._font_status.setWordWrap(True)
        form_layout.addWidget(self._font_status)
        self._status = QLabel("Bitte Hintergrund auswählen.")
        self._status.setWordWrap(True)
        form_layout.addWidget(self._status)
        self._save = ActionButton("Cover speichern", "save", role="primary")
        self._save.setEnabled(False)
        self._save.clicked.connect(self._save_cover)
        self._open_export_button = ActionButton("Cover ansehen", "eye")
        self._open_export_button.setEnabled(False)
        self._open_export_button.clicked.connect(self._open_export)
        form_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_page)
        split.addWidget(scroll)

        preview_page = QWidget()
        preview_layout = QVBoxLayout(preview_page)
        heading = QLabel("LIVE-VORSCHAU")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(heading)
        self._preview = _CoverPreview()
        preview_layout.addWidget(self._preview, stretch=1)
        split.addWidget(preview_page)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([465, 620])
        action_row = QHBoxLayout()
        action_row.addStretch()
        action_row.addWidget(self._open_export_button)
        action_row.addWidget(self._save)
        root.addLayout(action_row)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(160)
        self._timer.timeout.connect(self._render_preview)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._initialized:
            self._reload()

    def _reload(self) -> None:
        self._initialized = True
        previous = self._selected_background()
        self._cached_path = None
        self._background = None
        try:
            self._backgrounds = discover_backgrounds(self._repo_dir)
            self._fonts = find_cover_fonts()
        except OSError as exc:
            self._status.setText(f"Vorlagen oder Schriften nicht verfügbar: {exc}")
            self._save.setEnabled(False)
            return
        absent = missing_fonts(self._fonts)
        self._font_status.setText(
            "Originalschriften: Deneane · Book Antiqua"
            if not absent else
            "Fehlende Originalschrift: " + ", ".join(absent)
            + ". Bitte installieren (Windows) oder lizenzierte Schriftdatei im OneDrive-Ordner "
            "14 Schriftarten/Cover Renderer bereitstellen. Kein Ersatzfont."
        )
        self._template.blockSignals(True)
        self._template.clear()
        for bg in self._backgrounds:
            self._template.addItem(f"{bg.path.stem}  ·  {bg.source}")
        index = next((i for i, bg in enumerate(self._backgrounds) if previous and bg.path == previous.path), -1)
        if index < 0:
            index = next(
                (i for i, bg in enumerate(self._backgrounds) if bg.source == "Repo"),
                next((i for i, bg in enumerate(self._backgrounds) if bg.path.stem.casefold() == "cover_blasmusik"), 0),
            )
        self._template.setCurrentIndex(index if self._backgrounds else -1)
        self._template.blockSignals(False)
        self._template_changed()

    def _selected_background(self) -> CoverBackground | None:
        index = self._template.currentIndex()
        return self._backgrounds[index] if 0 <= index < len(self._backgrounds) else None

    def _template_changed(self, *_args: object) -> None:
        bg = self._selected_background()
        if bg is not None:
            self._layout.setCurrentIndex(0 if bg.layout == "left" else 1)
        self._schedule_preview()

    def _title_mode_changed(self, index: int) -> None:
        self._second_line.setEnabled(index == 1)
        self._schedule_preview()

    def _schedule_preview(self, *_args: object) -> None:
        self._save.setEnabled(False)
        self._timer.start()

    def _text(self) -> CoverText:
        line_count: Literal[1, 2] = 2 if self._title_mode.currentIndex() == 1 else 1
        return CoverText(
            composer=self._composer.text(), title=self._title.text(),
            title_second_line=self._second_line.text() if line_count == 2 else "",
            title_lines=line_count, arranger=self._arranger.text(), edition=self._edition.text(),
        )

    def _render_preview(self) -> None:
        self._design = None
        self._save.setEnabled(False)
        bg = self._selected_background()
        if bg is None:
            self._preview.set_image(None)
            self._status.setText("Keine Vorlage gefunden. Hintergrund hinzufügen oder OneDrive synchronisieren.")
            return
        try:
            if self._cached_path != bg.path or self._background is None:
                self._background = None
                self._cached_path = None
                self._background = load_cover_background(bg.path)
                self._cached_path = bg.path
            text = self._text()
            layout: Layout = "left" if self._layout.currentIndex() == 0 else "center"
            self._design = render_cover(self._background, text, self._fonts, layout)
            self._preview.set_image(self._design.image)
            ready = bool(text.title.strip() and (text.title_lines == 1 or text.title_second_line.strip()))
            width, height = self._design.image.size
            self._status.setText(
                f"{width} × {height} px · Titelschrift {self._design.title_size_px} px"
                + ("" if ready else " · Bitte vollständigen Titel eingeben.")
            )
            self._save.setEnabled(ready)
        except (CoverDesignerError, OSError) as exc:
            self._preview.set_image(self._background)
            self._status.setText(str(exc))

    def _open_repo(self) -> None:
        try:
            self._repo_dir.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._repo_dir))):
                raise OSError("Ordner konnte nicht geöffnet werden.")
        except OSError as exc:
            QMessageBox.warning(self, "Repo-Ordner", str(exc))

    def _import_background(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Textfreien Cover-Hintergrund auswählen", str(Path.home()),
            "Bilddateien (*.jpg *.jpeg *.png *.webp)",
        )
        if not filename:
            return
        source = Path(filename)
        try:
            if source.suffix.casefold() not in BACKGROUND_EXTENSIONS:
                raise CoverDesignerError("Bitte JPG, PNG oder WebP auswählen.")
            load_cover_background(source)
            self._repo_dir.mkdir(parents=True, exist_ok=True)
            destination = self._repo_dir / source.name
            if source.resolve() != destination.resolve():
                if destination.exists():
                    raise CoverDesignerError(f"Die Vorlage {source.name} ist bereits im Repo-Ordner vorhanden.")
                with source.open("rb") as input_file, destination.open("xb") as output:
                    shutil.copyfileobj(input_file, output)
            self._reload()
            index = next(i for i, bg in enumerate(self._backgrounds) if bg.path == destination)
            self._template.setCurrentIndex(index)
        except (CoverDesignerError, OSError) as exc:
            QMessageBox.warning(self, "Hintergrund hinzufügen", str(exc))

    def _save_cover(self) -> None:
        # Never export an outdated preview after a recent keystroke.
        self._timer.stop()
        self._render_preview()
        if self._design is None or not self._save.isEnabled():
            return
        last = self._settings.value("layout/cover/last_folder", str(Path.home()), type=str)
        start = Path(str(last)) / suggested_cover_name(self._text())
        filename, selected_filter = QFileDialog.getSaveFileName(
            self, "Cover speichern", str(start), "JPEG (*.jpg);;PNG (*.png)"
        )
        if not filename:
            return
        path = Path(filename)
        suffix = ".png" if selected_filter.startswith("PNG") else ".jpg"
        if path.suffix.casefold() not in {".jpg", ".jpeg", ".png"}:
            path = path.with_suffix(suffix)
            if path.exists() and QMessageBox.question(
                self, "Datei ersetzen?", f"{path.name} existiert bereits. Ersetzen?"
            ) != QMessageBox.StandardButton.Yes:
                return
        try:
            if path.suffix.casefold() == ".png":
                self._design.image.save(path, format="PNG", optimize=True)
            else:
                self._design.image.save(path, format="JPEG", quality=95, optimize=True, progressive=True)
            file_size = path.stat().st_size
        except OSError as exc:
            QMessageBox.warning(self, "Cover speichern", str(exc))
            return
        self._last_export = path
        self._settings.setValue("layout/cover/last_folder", str(path.parent))
        self._open_export_button.setEnabled(True)
        self._status.setText(f"Gespeichert: {path.name} ({file_size / 1024:.0f} KB)")

    def _open_export(self) -> None:
        if self._last_export is None or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_export))):
            QMessageBox.warning(self, "Cover öffnen", "Datei konnte nicht geöffnet werden.")
