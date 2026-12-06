"""Shared desktop local-idea workspace; does not publish or call Content Studio."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QSplitter,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt, QSize

from xw_office.core.worker import BackgroundWorker
from xw_office.services.ideas.store import IdeaEntry, IdeasStore
from xw_office.ui.widgets.actions import ActionButton

if TYPE_CHECKING:
    from xw_office.core.container import Container


class IdeaWorkspace(QWidget):
    """Common layout and persistence UI for the two independent idea stores."""

    store_class: type[IdeasStore]
    module_name = "Marketing"
    page_title = "Marketing"
    entry_title = "Neue Idee"
    title_placeholder = "Titel"
    channel_label = "Kanal"
    channels: tuple[str, ...] = ("", "instagram", "facebook", "tiktok", "newsletter", "blog")
    lanes: tuple[str, ...] = ("backlog", "ready", "scheduled", "done")
    body_placeholder = "Notizen, Links, Kampagnen ..."
    list_title = "Gespeicherte Ideen"

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._store: IdeasStore | None = None
        self._ideas: list[IdeaEntry] = []
        self._load_worker: BackgroundWorker | None = None
        self._write_worker: BackgroundWorker | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)
        title = QLabel(self.page_title)
        title.setObjectName("desktopPageTitle")
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        root.addWidget(title)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # --- entry panel (left) ---
        entry_widget = QFrame()
        entry_widget.setObjectName("desktopCard")
        entry_layout = QVBoxLayout(entry_widget)
        entry_layout.setContentsMargins(10, 10, 10, 10)
        entry_layout.setSpacing(7)
        entry_heading = QLabel(self.entry_title)
        entry_heading.setObjectName("desktopCardTitle")
        entry_layout.addWidget(entry_heading)
        self._title = QPlainTextEdit()
        self._title.setPlaceholderText(self.title_placeholder)
        self._title.setAccessibleName(self.title_placeholder)
        self._title.setMaximumHeight(52)
        meta_row = QFormLayout()
        self._channel = QComboBox()
        self._channel.addItems(self.channels)
        self._lane = QComboBox()
        self._lane.addItems(self.lanes)
        self._due = QLineEdit()
        self._due.setPlaceholderText("YYYY-MM-DD")
        meta_row.addRow(self.channel_label, self._channel)
        meta_row.addRow("Status", self._lane)
        meta_row.addRow("Fälligkeit", self._due)
        self._body = QPlainTextEdit()
        self._body.setPlaceholderText(self.body_placeholder)
        entry_layout.addWidget(self._title)
        entry_layout.addLayout(meta_row)
        entry_layout.addWidget(self._body, stretch=1)
        btn_row = QHBoxLayout()
        self._save_btn = ActionButton("Speichern", "save", role="primary")
        self._save_btn.clicked.connect(self._on_save)
        self._save_btn.setEnabled(False)
        btn_row.addWidget(self._save_btn)
        btn_row.addStretch()
        entry_layout.addLayout(btn_row)
        splitter.addWidget(entry_widget)

        # --- list panel (right) ---
        list_widget = QFrame()
        list_widget.setObjectName("desktopCard")
        list_layout = QVBoxLayout(list_widget)
        list_layout.setContentsMargins(10, 10, 10, 10)
        list_layout.setSpacing(7)
        list_header = QHBoxLayout()
        list_heading = QLabel(self.list_title)
        list_heading.setObjectName("desktopCardTitle")
        list_header.addWidget(list_heading)
        list_header.addStretch()
        self._delete_btn = ActionButton("Löschen", "close", role="danger")
        self._delete_btn.clicked.connect(self._on_delete)
        self._delete_btn.setEnabled(False)
        list_header.addWidget(self._delete_btn)
        list_layout.addLayout(list_header)
        self._list = QListWidget()
        self._list.setSpacing(1)
        self._list.setAlternatingRowColors(True)
        self._list.currentRowChanged.connect(self._on_select)
        list_layout.addWidget(self._list, stretch=2)
        self._detail = QPlainTextEdit()
        self._detail.setReadOnly(True)
        self._detail.setPlaceholderText("Eintrag auswählen…")
        list_layout.addWidget(self._detail, stretch=1)
        splitter.addWidget(list_widget)

        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, stretch=1)
        self._detail.setPlainText("Einträge werden geladen...")
        self._load_async()

    def _load_async(self) -> None:
        if self._load_worker is not None and self._load_worker.isRunning():
            return

        def job() -> tuple[IdeasStore, list[IdeaEntry]]:
            store = self._container.resolve(self.store_class)
            return store, store.list_ideas()

        self._load_worker = BackgroundWorker(job)
        self._load_worker.signals.result.connect(self._on_loaded)
        self._load_worker.signals.error.connect(self._on_store_error)
        self._load_worker.signals.finished.connect(lambda: setattr(self, "_load_worker", None))
        self._load_worker.start()

    def _on_loaded(self, payload: object) -> None:
        if not isinstance(payload, tuple) or len(payload) != 2:
            return
        store, ideas = payload
        if not isinstance(store, self.store_class) or not isinstance(ideas, list):
            return
        self._store = store
        self._ideas = [idea for idea in ideas if isinstance(idea, IdeaEntry)]
        self._save_btn.setEnabled(True)
        self._delete_btn.setEnabled(False)
        self._detail.clear()
        self._refresh_list()

    def _on_save(self) -> None:
        title = self._title.toPlainText().strip()
        if not title:
            QMessageBox.warning(self, self.module_name, "Bitte einen Titel eingeben.")
            return
        entry = IdeaEntry(
            title=title,
            body=self._body.toPlainText().strip(),
            lane=self._lane.currentText(),
            channel=self._channel.currentText(),
            due_date=self._due.text().strip(),
        )
        self._ideas.append(entry)
        self._title.clear()
        self._body.clear()
        self._due.clear()
        self._lane.setCurrentIndex(0)
        self._channel.setCurrentIndex(0)
        self._refresh_list()
        self._persist_async(lambda store: store.add_idea(entry))

    def _on_delete(self) -> None:
        row = self._list.currentRow()
        if row < 0:
            return
        if row >= len(self._ideas):
            return
        self._ideas.pop(row)
        snapshot = list(self._ideas)
        self._detail.clear()
        self._refresh_list()
        self._persist_async(lambda store: store.replace_all(snapshot))

    def _on_select(self, row: int) -> None:
        valid = 0 <= row < len(self._ideas)
        self._delete_btn.setEnabled(valid and self._store is not None and self._write_worker is None)
        if valid:
            idea = self._ideas[row]
            self._detail.setPlainText(
                f"{idea.title}\n"
                f"Status: {idea.lane or 'backlog'}\n"
                f"{self.channel_label}: {idea.channel or '—'}\n"
                f"Fälligkeit: {idea.due_date or '—'}\n\n"
                f"{idea.body}"
            )

    def _refresh_list(self) -> None:
        self._list.clear()
        for idea in self._ideas:
            suffix = f" [{idea.lane}]" if idea.lane else ""
            item = QListWidgetItem(f"{idea.title}{suffix}")
            item.setSizeHint(QSize(0, 30))
            item.setToolTip(idea.title)
            self._list.addItem(item)

    def _persist_async(self, operation: Callable[[IdeasStore], None]) -> None:
        if self._store is None or (self._write_worker is not None and self._write_worker.isRunning()):
            return
        store = self._store
        self._save_btn.setEnabled(False)
        self._delete_btn.setEnabled(False)

        def job() -> None:
            operation(store)

        self._write_worker = BackgroundWorker(job)
        self._write_worker.signals.error.connect(self._on_store_error)
        self._write_worker.signals.finished.connect(self._on_write_finished)
        self._write_worker.start()

    def _on_write_finished(self) -> None:
        self._write_worker = None
        self._save_btn.setEnabled(True)
        self._delete_btn.setEnabled(self._list.currentRow() >= 0)

    def _on_store_error(self, exc: Exception) -> None:
        QMessageBox.warning(self, self.module_name, f"Speichern/Laden fehlgeschlagen:\n{exc}")
