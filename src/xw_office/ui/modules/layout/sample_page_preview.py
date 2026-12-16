"""Interactive, single-page PDF preview for choosing sample pages."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

from PySide6.QtCore import QPointF, Signal
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout, QWidget,
)


class SamplePagePreview(QWidget):
    """PDF browsing without rendering every page or loading all images into memory."""

    selection_requested = Signal(int, str)
    page_changed = Signal(int)

    def __init__(
        self, parent: QWidget | None = None, *,
        show_selection_actions: bool = True,
        empty_text: str = "PDF-Vorschau – bitte PDF auswählen",
        minimum_view_height: int = 300,
    ) -> None:
        super().__init__(parent)
        self._empty_text = empty_text
        self._document = QPdfDocument(self)
        self._view = QPdfView(self)
        self._view.setDocument(self._document)
        self._view.setPageMode(QPdfView.PageMode.SinglePage)
        self._view.setZoomMode(QPdfView.ZoomMode.FitInView)

        layout = QVBoxLayout(self)
        self._title = QLabel(self._empty_text)
        self._title.setWordWrap(True)
        layout.addWidget(self._title)

        navigation = QHBoxLayout()
        self._previous = ActionButton("", "previous")
        self._next = ActionButton("", "next")
        self._previous.setToolTip("Vorherige Seite")
        self._previous.setAccessibleName("Vorherige Seite")
        self._next.setToolTip("Nächste Seite")
        self._next.setAccessibleName("Nächste Seite")
        self._page = QSpinBox()
        self._count = QLabel("/ 0")
        self._zoom = QComboBox()
        self._zoom.addItems(["Ganze Seite", "Seitenbreite", "100 %", "150 %", "200 %"])
        self._previous.clicked.connect(lambda: self._page.stepDown())
        self._next.clicked.connect(lambda: self._page.stepUp())
        self._page.valueChanged.connect(self._go_to_page)
        self._zoom.currentIndexChanged.connect(self._change_zoom)
        self._view.pageNavigator().currentPageChanged.connect(self._sync_page)
        navigation.addWidget(self._previous)
        navigation.addWidget(QLabel("Seite"))
        navigation.addWidget(self._page)
        navigation.addWidget(self._count)
        navigation.addWidget(self._next)
        navigation.addStretch()
        navigation.addWidget(self._zoom)
        layout.addLayout(navigation)
        self._view.setMinimumHeight(minimum_view_height)
        layout.addWidget(self._view, stretch=1)

        self._selection = QLabel("")
        layout.addWidget(self._selection)
        self._actions = QWidget()
        actions = QHBoxLayout(self._actions)
        actions.setContentsMargins(0, 0, 0, 0)
        for label, mode in [
            ("Normal", "normal"), ("Mit Wasserzeichen", "watermark"), ("Abwählen", "none"),
        ]:
            button = ActionButton(label, {"normal": "check", "watermark": "label", "none": "close"}[mode])
            button.clicked.connect(
                lambda checked=False, selected_mode=mode: self.selection_requested.emit(
                    self._page.value(), selected_mode
                )
            )
            actions.addWidget(button)
        layout.addWidget(self._actions)
        self._selection.setVisible(show_selection_actions)
        self._actions.setVisible(show_selection_actions)
        self.setMinimumWidth(350)
        self.clear()

    @property
    def page_number(self) -> int:
        return self._page.value()

    @property
    def page_count(self) -> int:
        return self._document.pageCount()

    def clear(self) -> None:
        self._document.close()
        self._title.setText(self._empty_text)
        self._page.setRange(0, 0)
        self._count.setText("/ 0")
        self._selection.clear()
        self._set_controls(False)

    def load(self, path: str, *, title: str = "PDF-Vorschau") -> bool:
        self.clear()
        error = self._document.load(path)
        if error != QPdfDocument.Error.None_ or self.page_count < 1:
            reason = {
                QPdfDocument.Error.FileNotFound: "Datei nicht gefunden",
                QPdfDocument.Error.InvalidFileFormat: "Ungültige PDF-Datei",
                QPdfDocument.Error.IncorrectPassword: "PDF ist passwortgeschützt",
                QPdfDocument.Error.UnsupportedSecurityScheme: "PDF-Verschlüsselung nicht unterstützt",
            }.get(error, "PDF enthält keine lesbaren Seiten")
            self._title.setText(f"Vorschau nicht verfügbar: {reason}")
            self._document.close()
            return False
        self._title.setText(title)
        self._page.setRange(1, self.page_count)
        self._count.setText(f"/ {self.page_count}")
        self._go_to_page(1)
        self._set_controls(True)
        return True

    def _set_controls(self, enabled: bool) -> None:
        for widget in (self._previous, self._next, self._page, self._zoom, self._actions):
            widget.setEnabled(enabled)
        self._update_navigation()

    def _update_navigation(self) -> None:
        self._previous.setEnabled(self._page.isEnabled() and self.page_number > 1)
        self._next.setEnabled(self._page.isEnabled() and self.page_number < self.page_count)

    def _go_to_page(self, number: int) -> None:
        if 1 <= number <= self.page_count:
            self._view.pageNavigator().jump(number - 1, QPointF(), self._view.zoomFactor())
            self._update_navigation()
            self.page_changed.emit(number)

    def _sync_page(self, index: int) -> None:
        if 0 <= index < self.page_count:
            self._page.blockSignals(True)
            self._page.setValue(index + 1)
            self._page.blockSignals(False)
            self._update_navigation()
            self.page_changed.emit(index + 1)

    def _change_zoom(self, index: int) -> None:
        if index == 0:
            self._view.setZoomMode(QPdfView.ZoomMode.FitInView)
        elif index == 1:
            self._view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        else:
            self._view.setZoomMode(QPdfView.ZoomMode.Custom)
            self._view.setZoomFactor((1.0, 1.5, 2.0)[index - 2])

    def set_selection(self, text: str) -> None:
        self._selection.setText(text)
