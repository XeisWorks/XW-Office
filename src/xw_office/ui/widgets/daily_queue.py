"""Common desktop queue list with compact master-detail presentation."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QLabel, QHeaderView, QHBoxLayout, QVBoxLayout, QWidget

from xw_office.core.worker import BackgroundWorker
from xw_office.services.daily_business.service import DailyBusinessService
from xw_office.ui.widgets.actions import ActionButton
from xw_office.ui.widgets.data_table import DataTable
from xw_office.ui.widgets.search_bar import SearchBar
from xw_office.ui.widgets.detail_panel import DetailPanel

if TYPE_CHECKING:
    from xw_office.core.container import Container

_QUEUE_COLUMNS = ["Ref", "Kunde", "Betrag", "Status", "Hinweis", "Mark."]


class DailyQueueView(QWidget):
    """Shared queue for read-only daily business workflows."""

    queue_key = "gutscheine"
    queue_title = "Gutscheine"
    detail_title = "Gutschein"

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._table: DataTable
        self._rows: list[dict[str, str]] = []
        self._worker: BackgroundWorker | None = None
        self._last_loaded_at = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(60000)
        self._timer.timeout.connect(lambda: self.reload(force=True))
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel(self.queue_title)
        title.setObjectName("desktopPageTitle")
        layout.addWidget(title)

        row = QHBoxLayout()
        self._search = SearchBar("Suchen…")
        self._search.search_changed.connect(lambda text: self._table.set_filter(text, column=0))
        self._search.set_suggestion_provider(self._search_suggestions)
        row.addWidget(self._search, stretch=1)
        self._count_lbl = QLabel("0 Eintraege")
        row.addWidget(self._count_lbl)
        self._btn_refresh = ActionButton("Aktualisieren", "refresh")
        self._btn_refresh.clicked.connect(lambda: self.reload(force=True))
        row.addWidget(self._btn_refresh)
        layout.addLayout(row)

        self._table = DataTable(_QUEUE_COLUMNS)
        self._table.apply_compact_density()
        self._table.horizontalHeader().setStretchLastSection(False)
        for index, width in ((0, 115), (2, 92), (3, 120), (5, 64)):
            self._table.setColumnWidth(index, width)
        for index in (1, 4):
            self._table.horizontalHeader().setSectionResizeMode(index, QHeaderView.ResizeMode.Stretch)
        self._table.setSortingEnabled(False)
        self._table.horizontalHeader().setSectionsClickable(False)
        workspace = QHBoxLayout()
        workspace.addWidget(self._table, stretch=1)
        self._detail = DetailPanel(self.detail_title)
        self._detail_text = QLabel()
        self._detail_text.setWordWrap(True)
        self._detail_text.setTextFormat(Qt.TextFormat.PlainText)
        self._detail_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._detail.content_layout().addWidget(self._detail_text)
        self._detail.hide()
        workspace.addWidget(self._detail)
        layout.addLayout(workspace, stretch=1)
        self._table.selectionModel().selectionChanged.connect(self._show_selected)

    def _show_selected(self) -> None:
        row = self._table.selected_row_data()
        if not row:
            self._detail.hide()
            return
        self._detail_text.setText("\n\n".join(f"{key}\n{row.get(key) or '-'}" for key in _QUEUE_COLUMNS))
        self._detail.show()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.reload(force=False)
        self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def reload(self, *, force: bool = True) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        if not force and self._rows and (time.monotonic() - self._last_loaded_at) < 30.0:
            return
        self._btn_refresh.setEnabled(False)
        self._btn_refresh.setText("Aktualisiere...")
        if self._rows:
            self._count_lbl.setText(f"{len(self._rows)} Eintraege - aktualisiere...")

        def job() -> list[dict[str, str]]:
            service: DailyBusinessService = self._container.resolve(DailyBusinessService)
            return service.load_queue_rows(self.queue_key, fallback_count=0)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_result)
        self._worker.signals.error.connect(lambda _e: self._count_lbl.setText("Fehler"))
        self._worker.signals.finished.connect(self._on_finished)
        self._worker.start()

    def _on_result(self, result: object) -> None:
        rows = [r for r in (result if isinstance(result, list) else []) if isinstance(r, dict)]
        self._rows = rows
        self._last_loaded_at = time.monotonic()
        self._table.set_data([{**r, "__align__Betrag": "right", **{f"__tooltip__{k}": r.get(k, "") for k in _QUEUE_COLUMNS}} for r in rows])
        self._detail.hide()
        self._search.refresh_suggestions()
        self._count_lbl.setText(f"{len(rows)} Eintraege")

    def _on_finished(self) -> None:
        self._worker = None
        self._btn_refresh.setEnabled(True)
        self._btn_refresh.setText("Aktualisieren")

    def _search_suggestions(self, query: str) -> list[str]:
        q = query.lower().strip()
        if len(q) < 3:
            return []
        out: list[str] = []
        for row in self._rows:
            hay = f"{row.get('Ref', '')} {row.get('Kunde', '')} {row.get('Status', '')}".lower()
            if q in hay:
                out.append(f"{row.get('Ref', '—')} - {row.get('Kunde', '—')}")
        return out
