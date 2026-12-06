from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget


from xw_office.ui.widgets.actions import ActionButton


class PrepaymentActionDialog(QDialog):
    """Readable action chooser for long texts and labels at Windows DPI scales."""

    def __init__(self, parent: QWidget, title: str, text: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self._selected: str | None = None
        self.setMinimumWidth(440)
        screen = parent.screen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(min(660, max(440, available.width() - 80)), min(540, max(400, available.height() - 80)))
        else:
            self.resize(660, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)
        heading = QLabel(title, self)
        heading.setWordWrap(True)
        heading.setStyleSheet("font-size: 16px; font-weight: bold;")
        layout.addWidget(heading)
        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setPlainText(text)
        self.details.setMinimumHeight(90)
        layout.addWidget(self.details, 1)
        self._action_layout = QVBoxLayout()
        self._action_layout.setSpacing(8)
        layout.addLayout(self._action_layout)
        self.buttons: dict[str, QPushButton] = {}

    def add_action(self, key: str, label: str, *, enabled: bool = True) -> QPushButton:
        icon = {"edit": "settings", "recovery": "refresh", "config": "settings", "bank": "external",
                "check": "refresh", "close": "close", "confirm": "check", "open": "external",
                "later": "close", "send": "send"}.get(key, "next")
        button = ActionButton(label, icon, height=38, role="warning" if key == "confirm" else "secondary")
        button.setEnabled(enabled)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setMaximumWidth(16777215)
        button.setMinimumWidth(button.fontMetrics().horizontalAdvance(label.upper()) + 48)
        button.setToolTip(label)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: self._choose(key))
        self.buttons[key] = button
        self._action_layout.addWidget(button)
        return button

    def _choose(self, key: str) -> None:
        self._selected = key
        self.accept()

    @property
    def selected_action(self) -> str | None:
        return self._selected
