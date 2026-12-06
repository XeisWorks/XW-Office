"""Generic sortable, filterable QTableView with search integration."""
from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtGui import QBrush, QColor, QIcon, QKeyEvent, QKeySequence, QPainter
from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtWidgets import QApplication, QHeaderView, QTableView, QWidget, QStyledItemDelegate, QStyleOptionViewItem, QStyle
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtCore import QPoint

from xw_office.ui.design_tokens import HEADER_HEIGHT, ROW_HEIGHT, SEMANTIC_TEXT_DARK, SEMANTIC_TEXT_LIGHT


class SimpleTableModel(QAbstractTableModel):
    """Table model backed by a list of dicts."""

    SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 1
    SEMANTIC_ROLE = int(Qt.ItemDataRole.UserRole) + 2

    def __init__(self, columns: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._columns = columns
        self._header_labels: dict[str, str] = {}
        self._header_icons: dict[str, tuple[QIcon, str]] = {}
        self._rows: list[dict[str, Any]] = []

    def set_data(self, rows: Sequence[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def append_rows(self, rows: Sequence[dict[str, Any]]) -> None:
        """Append rows without clearing existing data."""
        row_list = list(rows)
        if not row_list:
            return
        n = len(self._rows)
        self.beginInsertRows(QModelIndex(), n, n + len(row_list) - 1)
        self._rows.extend(row_list)
        self.endInsertRows()

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()
    ) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()
    ) -> int:
        return 0 if parent.isValid() else len(self._columns)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        col = self._columns[index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return str(row.get(col, ""))
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == self.SORT_ROLE:
            return row.get(f"__sort__{col}", row.get(col, ""))
        if role == Qt.ItemDataRole.ToolTipRole:
            tip = row.get(f"__tooltip__{col}")
            if tip:
                return str(tip)
            return None
        if role == self.SEMANTIC_ROLE:
            return row.get(f"__semantic__{col}")
        if role == Qt.ItemDataRole.ForegroundRole:
            semantic = row.get(f"__semantic__{col}")
            if semantic in ("success", "warning", "danger", "link"):
                app = QApplication.instance()
                theme = app.property("xwDesktopTheme") if isinstance(app, QApplication) else None
                light = "light" in str(theme or "dark_gold").lower()
                colors = SEMANTIC_TEXT_LIGHT if light else SEMANTIC_TEXT_DARK
                return QBrush(QColor(colors[semantic]))
            color = row.get(f"__fg__{col}")
            if isinstance(color, str) and color.strip():
                return QBrush(QColor(color))
            return None
        if role == Qt.ItemDataRole.BackgroundRole:
            color = row.get(f"__bg__{col}")
            if isinstance(color, str) and color.strip():
                return QBrush(QColor(color))
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            align = row.get(f"__align__{col}")
            if align == "center":
                return int(Qt.AlignmentFlag.AlignCenter)
            if align == "right":
                return int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            return None
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(self._columns):
            column = self._columns[section]
            if role == Qt.ItemDataRole.DisplayRole:
                return self._header_labels.get(column, column)
            if column in self._header_icons:
                icon, title = self._header_icons[column]
                if role == Qt.ItemDataRole.DecorationRole:
                    return icon
                if role == Qt.ItemDataRole.ToolTipRole or role == Qt.ItemDataRole.AccessibleTextRole:
                    return title
        return None

    def set_header_labels(self, labels: dict[str, str]) -> None:
        self._header_labels = dict(labels)
        if self._columns:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self._columns) - 1)

    def set_header_icons(self, icons: dict[str, tuple[QIcon, str]]) -> None:
        self._header_icons = dict(icons)
        if self._columns:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self._columns) - 1)

    def row_data(self, row: int) -> dict[str, Any]:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return {}

    def update_row_data(self, row: int, patch: dict[str, Any]) -> None:
        if not (0 <= row < len(self._rows)) or not isinstance(patch, dict) or not patch:
            return
        self._rows[row].update(patch)
        left = self.index(row, 0)
        right = self.index(row, max(0, len(self._columns) - 1))
        self.dataChanged.emit(left, right)


class _SemanticTableDelegate(QStyledItemDelegate):
    """Keep semantic foregrounds legible even when Qt QSS overrides text palettes."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        if not index.data(SimpleTableModel.SEMANTIC_ROLE):
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        text = opt.text
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, widget)
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        brush = index.data(Qt.ItemDataRole.ForegroundRole)
        painter.save()
        painter.setFont(opt.font)
        if isinstance(brush, QBrush):
            painter.setPen(brush.color())
        display = opt.fontMetrics.elidedText(text, opt.textElideMode, max(0, text_rect.width() - 8))
        painter.drawText(text_rect.adjusted(4, 0, -4, 0), int(opt.displayAlignment), display)
        painter.restore()


class DataTable(QTableView):
    """Pre-configured QTableView with sorting, alternating rows, and selection."""

    def __init__(self, columns: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = SimpleTableModel(columns)
        self._proxy = QSortFilterProxyModel()
        self._proxy.setSourceModel(self._model)
        self._proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._proxy.setSortRole(SimpleTableModel.SORT_ROLE)
        self.setModel(self._proxy)
        self.setItemDelegate(_SemanticTableDelegate(self))

        self.setSortingEnabled(True)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.setShowGrid(False)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.horizontalHeader().setHighlightSections(False)

    def apply_compact_density(self, *, row_height: int = ROW_HEIGHT, header_height: int = HEADER_HEIGHT) -> None:
        """Opt in to the desktop density without affecting specialized delegates."""
        self.verticalHeader().setDefaultSectionSize(row_height)
        self.horizontalHeader().setFixedHeight(header_height)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Copy the visible table selection as tab-separated text."""
        if event.matches(QKeySequence.StandardKey.Copy):
            indexes = sorted(self.selectionModel().selectedIndexes(), key=lambda item: (item.row(), item.column()))
            if indexes:
                rows: list[list[str]] = []
                current_row = indexes[0].row()
                values: list[str] = []
                for index in indexes:
                    if index.row() != current_row:
                        rows.append(values)
                        current_row = index.row()
                        values = []
                    values.append(str(index.data(Qt.ItemDataRole.DisplayRole) or ""))
                rows.append(values)
                QApplication.clipboard().setText("\n".join("\t".join(row) for row in rows))
                event.accept()
                return
        super().keyPressEvent(event)

    def set_header_labels(self, labels: dict[str, str]) -> None:
        self._model.set_header_labels(labels)

    def set_header_icons(self, icons: dict[str, tuple[QIcon, str]]) -> None:
        self._model.set_header_icons(icons)

    def set_data(self, rows: Sequence[dict[str, Any]]) -> None:
        self._model.set_data(rows)

    def append_rows(self, rows: Sequence[dict[str, Any]]) -> None:
        """Append rows to the underlying model."""
        self._model.append_rows(rows)

    def set_filter(self, text: str, column: int = 0) -> None:
        self._proxy.setFilterKeyColumn(column)
        self._proxy.setFilterFixedString(text)

    def selected_row_data(self) -> dict[str, Any] | None:
        indexes = self.selectionModel().selectedRows()
        if not indexes:
            return None
        source_idx = self._proxy.mapToSource(indexes[0])
        return self._model.row_data(source_idx.row())

    def selected_source_rows(self) -> list[int]:
        """Selected source-model row indexes, respecting proxy sort/filter state."""
        indexes = self.selectionModel().selectedRows()
        rows: list[int] = []
        seen: set[int] = set()
        for index in indexes:
            source_idx = self._proxy.mapToSource(index)
            row = int(source_idx.row())
            if row < 0 or row in seen:
                continue
            seen.add(row)
            rows.append(row)
        return rows

    def selected_rows_data(self) -> list[dict[str, Any]]:
        """All selected row payloads in source-model order."""
        return [self._model.row_data(row) for row in self.selected_source_rows()]

    def selected_source_row(self) -> int | None:
        """0-based row index in the source model (proxy sort/filter aware)."""
        indexes = self.selectionModel().selectedRows()
        if not indexes:
            return None
        return int(self._proxy.mapToSource(indexes[0]).row())

    def update_source_row_data(self, row: int, patch: dict[str, Any]) -> None:
        self._model.update_row_data(row, patch)

    def source_rows_data(self) -> list[dict[str, Any]]:
        """Return all source-model rows in their current source order."""
        return [
            dict(self._model.row_data(row))
            for row in range(self._model.rowCount())
        ]

    def visible_source_rows(self, *, limit: int | None = None) -> list[int]:
        """Visible source-model row indexes in top-to-bottom order."""
        model = self.model()
        if model is None or self.viewport().height() <= 0:
            return []
        top_index = self.indexAt(QPoint(0, 0))
        bottom_index = self.indexAt(QPoint(0, max(0, self.viewport().height() - 1)))
        if not top_index.isValid():
            return []
        top_row = int(top_index.row())
        bottom_row = int(bottom_index.row()) if bottom_index.isValid() else top_row
        if bottom_row < top_row:
            bottom_row = top_row
        rows: list[int] = []
        for proxy_row in range(top_row, bottom_row + 1):
            proxy_index = model.index(proxy_row, 0)
            if not proxy_index.isValid():
                continue
            source_index = self._proxy.mapToSource(proxy_index)
            source_row = int(source_index.row())
            if source_row < 0:
                continue
            rows.append(source_row)
            if limit is not None and len(rows) >= limit:
                break
        return rows

    def select_source_row(self, row: int) -> None:
        """Select one source-model row, respecting proxy sorting/filtering."""
        if row < 0 or row >= self._model.rowCount():
            return
        source_index = self._model.index(row, 0)
        proxy_index = self._proxy.mapFromSource(source_index)
        if not proxy_index.isValid():
            return
        selection_model = self.selectionModel()
        if selection_model is None:
            return
        selection_model.select(
            proxy_index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.setCurrentIndex(proxy_index)
        self.scrollTo(proxy_index)
