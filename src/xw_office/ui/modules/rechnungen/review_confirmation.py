"""Show a verified document half before accepting a manual assignment."""
from pathlib import Path

from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from xw_office.ui.widgets.actions import ActionButton


class ReviewConfirmation(QDialog):
    def __init__(self, parent: QWidget, path: Path, checksum: str, assignment: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dokumentstelle bestätigen")
        self.resize(680, 460)
        layout = QVBoxLayout(self)
        self.assignment = QPlainTextEdit(assignment)
        self.assignment.setReadOnly(True)
        self.assignment.setMaximumHeight(82)
        layout.addWidget(self.assignment)
        self.content = QPlainTextEdit("Dokumentabschnitt wird geprüft …")
        self.content.setReadOnly(True)
        layout.addWidget(self.content, 1)
        source = QPlainTextEdit(f"{path.name}\nSHA-256 {checksum}")
        source.setReadOnly(True)
        source.setMaximumHeight(64)
        layout.addWidget(source)
        actions = QHBoxLayout()
        cancel = ActionButton("Abbrechen", "close")
        cancel.clicked.connect(self.reject)
        self.confirm = ActionButton("Zuordnung bestätigen", "check")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        for button in (cancel, self.confirm):
            button.setAutoDefault(False)
            button.setDefault(False)
        actions.addWidget(cancel)
        actions.addStretch()
        actions.addWidget(self.confirm)
        layout.addLayout(actions)

    def show_section(self, result: object) -> None:
        if isinstance(result, str):
            self.content.setPlainText(result)
            self.confirm.setEnabled(True)
