"""Clickable card widget with icon area, title, subtitle, and optional badge."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget


class Card(QFrame):
    """Reusable clickable card for dashboards and tool selectors."""

    clicked = Signal()

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        accent_color: str = "#e1bf76",
        parent: QWidget | None = None,
        *, icon: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        self.setToolTip(subtitle or title)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(84)
        self.setObjectName("desktopCard")
        # The accent marks the module, never competes with the readable title.
        self.setStyleSheet(f"QFrame#desktopCard {{ border-left: 3px solid {accent_color}; }}")

        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(12)
        if icon:
            from xw_office.ui.widgets.actions import action_icon
            icon_label = QLabel()
            icon_label.setObjectName("desktopCardIcon")
            icon_label.setFixedSize(36, 36)
            icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_label.setPixmap(action_icon(icon, accent_color, size=26).pixmap(26, 26))
            icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            outer.addWidget(icon_label, alignment=Qt.AlignmentFlag.AlignTop)
        layout = QVBoxLayout()
        layout.setSpacing(3)
        outer.addLayout(layout, 1)

        self._title = QLabel(title)
        self._title.setObjectName("desktopCardTitle")
        self._title.setWordWrap(True)
        layout.addWidget(self._title)

        if subtitle:
            self._subtitle = QLabel(subtitle)
            self._subtitle.setObjectName("desktopCardSubtitle")
            self._subtitle.setWordWrap(True)
            layout.addWidget(self._subtitle)

        layout.addStretch()
        self._badge_label: QLabel | None = None

    def set_badge(self, count: int) -> None:
        if count <= 0:
            if self._badge_label:
                self._badge_label.hide()
            return
        if not self._badge_label:
            self._badge_label = QLabel(self)
            self._badge_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._badge_label.setFixedSize(24, 24)
            self._badge_label.setStyleSheet(
                "background: #ef5350; color: white; border-radius: 12px; "
                "font-size: 11px; font-weight: bold;"
            )
        self._badge_label.setText(str(count))
        self._badge_label.move(self.width() - 32, 8)
        self._badge_label.show()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)
