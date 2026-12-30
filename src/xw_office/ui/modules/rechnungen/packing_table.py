"""Keep product, available and remaining quantities visible during horizontal scrolling."""
from PySide6.QtCore import Qt, QModelIndex, QPersistentModelIndex
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QAbstractItemView, QFrame, QTableView, QTableWidget

from xw_office.ui.design_tokens import ACCENT, CANVAS


class PackingTable(QTableWidget):
    def __init__(self) -> None:
        super().__init__(0, 0)
        self.setStyleSheet(
            "QTableView::item:selected:focus {"
            f" background-color: {ACCENT}; color: {CANVAS}; selection-color: {CANVAS};"
            " }"
        )
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.left = self._fixed_view()
        self.right = self._fixed_view()
        self.horizontalHeader().sectionResized.connect(self._layout_fixed)
        self.horizontalScrollBar().rangeChanged.connect(self._layout_fixed)

    def _fixed_view(self) -> QTableView:
        view = QTableView(self)
        view.setModel(self.model())
        view.setSelectionModel(self.selectionModel())
        view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setAlternatingRowColors(True)
        view.verticalHeader().hide()
        view.verticalHeader().setDefaultSectionSize(28)
        view.horizontalHeader().setFixedHeight(34)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        view.doubleClicked.connect(lambda index: self.cellDoubleClicked.emit(index.row(), index.column()))
        self.verticalScrollBar().valueChanged.connect(view.verticalScrollBar().setValue)
        view.verticalScrollBar().valueChanged.connect(self.verticalScrollBar().setValue)
        view.hide()
        return view

    def refresh_fixed(self) -> None:
        count = self.columnCount()
        if not count:
            return
        for view, columns in ((self.left, (0, 1)), (self.right, (count - 1,))):
            for column in range(count):
                view.setColumnHidden(column, column not in columns)
            view.setRowHidden(0, True)
            view.raise_()
        self._layout_fixed()

    def _layout_fixed(self) -> None:
        if not hasattr(self, "right") or self.columnCount() < 4:
            return
        left = self.columnWidth(0) + self.columnWidth(1)
        right = self.columnWidth(self.columnCount() - 1)
        viewport = self.viewport().geometry()
        top = self.horizontalHeader().y()
        height = viewport.bottom() - top + 1
        self.left.setColumnWidth(0, self.columnWidth(0))
        self.left.setColumnWidth(1, self.columnWidth(1))
        self.right.setColumnWidth(self.columnCount() - 1, right)
        self.left.setGeometry(viewport.x(), top, left, height)
        self.right.setGeometry(viewport.right() - right + 1, top, right, height)
        overflow = self.horizontalScrollBar().maximum() > 0
        self.left.setVisible(overflow)
        self.right.setVisible(overflow)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._layout_fixed()

    def scrollTo(self, index: QModelIndex | QPersistentModelIndex, hint: QAbstractItemView.ScrollHint = QAbstractItemView.ScrollHint.EnsureVisible) -> None:
        super().scrollTo(index, hint)
        if not hasattr(self, "right") or not self.left.isVisible():
            return
        if not 2 <= index.column() < self.columnCount() - 2:
            return
        rect = self.visualRect(index)
        bar = self.horizontalScrollBar()
        gap = rect.left() - self.left.width()
        if gap < 0:
            bar.setValue(bar.value() + gap)
        elif rect.right() >= self.viewport().width() - self.right.width():
            bar.setValue(bar.value() + rect.right() - self.viewport().width() + self.right.width() + 1)
