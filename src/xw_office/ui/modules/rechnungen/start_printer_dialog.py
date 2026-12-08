"""A compact, non-blocking decision before START when a print queue is offline."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from xw_office.ui.widgets.actions import ActionButton


class StartPrinterDialog(QDialog):
    def __init__(self, unavailable: dict[str, str], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Drucker nicht erreichbar")
        self.setModal(True)
        self.resize(480, 270)
        self.action = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        title = QLabel("Drucker nicht erreichbar")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(title)
        names = {"invoice": "Rechnungsdruck", "label": "Etikettendruck"}
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlainText("\n".join(f"{names.get(role, role)}: {name}" for role, name in unavailable.items()))
        self.details.setMinimumHeight(65)
        layout.addWidget(self.details, 1)
        info = QLabel("Der Lauf kann ohne diese Drucker fortgesetzt werden. Fehlende Drucke bleiben offen.")
        info.setWordWrap(True)
        layout.addWidget(info)
        self.continue_button = ActionButton("Start ohne diese Drucker", "play", role="primary", height=36)
        self.retry_button = ActionButton("Drucker erneut prüfen", "refresh", height=36)
        for button, action in ((self.continue_button, "continue"), (self.retry_button, "retry")):
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, key=action: self._choose(key))
            layout.addWidget(button)
        self.retry_button.setFocus()

    def _choose(self, action: str) -> None:
        self.action = action
        self.accept()
