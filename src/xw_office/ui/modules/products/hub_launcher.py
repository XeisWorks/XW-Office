"""Safe desktop entry point for the shared Product Hub WebUI."""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


from xw_office.ui.widgets.actions import ActionButton


class ProductHubLauncherView(QWidget):
    """Browser fallback deliberately never puts the bearer token in a URL."""

    def __init__(self, *, hub_base_url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._url = hub_base_url.rstrip("/") + "/app/"
        layout = QVBoxLayout(self)
        title = QLabel("Product Hub")
        title.setObjectName("desktopPageTitle")
        layout.addWidget(title)
        description = QLabel(
            "Die gemeinsame Produktoberfläche wird im Standardbrowser geöffnet. "
            "Zugangsdaten werden niemals in einer URL übergeben."
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        open_button = ActionButton("Product Hub", "external", role="primary")
        open_button.clicked.connect(self.open_hub)
        layout.addWidget(open_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()

    def open_hub(self) -> None:
        QDesktopServices.openUrl(QUrl(self._url))
