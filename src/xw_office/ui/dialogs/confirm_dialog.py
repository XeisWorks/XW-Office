"""Yes/No/Cancel confirmation dialog."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QScrollArea, QVBoxLayout, QWidget


from xw_office.ui.widgets.actions import style_dialog_buttons

class ConfirmDialog(QDialog):
    """Simple confirmation dialog with customizable text."""

    def __init__(
        self, title: str, message: str,
        cancel_button: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(400)
        self.resize(560, 260)

        layout = QVBoxLayout(self)
        label = QLabel(message)
        label.setWordWrap(True)
        label.setStyleSheet("font-size: 14px; padding: 12px;")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(label)
        scroll.setMaximumHeight(340)
        layout.addWidget(scroll, 1)

        buttons = QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No
        if cancel_button:
            buttons |= QDialogButtonBox.StandardButton.Cancel

        bbox = QDialogButtonBox(buttons)
        bbox.accepted.connect(self.accept)
        bbox.rejected.connect(self.reject)
        style_dialog_buttons(bbox)
        layout.addWidget(bbox)
