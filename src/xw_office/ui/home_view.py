"""Dashboard home view with responsive card grid."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from xw_office.core.types import ModuleKey
from xw_office.ui.widgets.card import Card

if TYPE_CHECKING:
    from xw_office.core.container import Container

logger = logging.getLogger(__name__)


DASHBOARD_CARDS = [
    {"key": ModuleKey.RECHNUNGEN, "icon": "invoice", "title": "Rechnungen", "subtitle": "Rechnungen verarbeiten, drucken, versenden", "color": "#4fc3f7"},
    {"key": ModuleKey.PRODUCTS, "icon": "package", "title": "Produkte", "subtitle": "Inventar, Wix-Sync, Druckplaene", "color": "#66bb6a"},
    {"key": ModuleKey.CRM, "icon": "people", "title": "CRM", "subtitle": "Kunden verwalten, Duplikate bereinigen", "color": "#ffa726"},
    {"key": ModuleKey.TAXES, "icon": "calculator", "title": "Steuern", "subtitle": "UVA und Ausgaben", "color": "#ef5350"},
    {"key": ModuleKey.CLEARING, "icon": "exchange", "title": "Zahlungsclearing", "subtitle": "Stripe, Mollie, SEPA und sevDesk", "color": "#26a69a"},
    {"key": ModuleKey.STATISTICS, "icon": "chart", "title": "Statistik", "subtitle": "Umsatzanalysen, Charts, Export", "color": "#ab47bc"},
    {"key": ModuleKey.LAYOUT, "icon": "layout", "title": "Layout", "subtitle": "Covers, QR-Codes, Wasserzeichen, Leerseiten", "color": "#26c6da"},
    {"key": ModuleKey.CALCULATION, "icon": "percent", "title": "Provisionen", "subtitle": "Kalkulation, Druckrechte, Beteiligungen", "color": "#8d6e63"},
    {"key": ModuleKey.WUEDARAMUSI, "icon": "music", "title": "WuedaraMusi", "subtitle": "WuedaraMusi Rechnungen", "color": "#d4e157"},
    {"key": ModuleKey.MARKETING, "icon": "megaphone", "title": "Marketing", "subtitle": "Content, Social Media, Newsletter", "color": "#ff7043"},
    {"key": ModuleKey.NOTATION, "icon": "notation", "title": "Notensatz", "subtitle": "Etueden, Transpositionen, Digitalisierung", "color": "#5c6bc0"},
    {"key": ModuleKey.GUTSCHEINE, "icon": "ticket", "title": "Gutscheine", "subtitle": "Gutscheine verwalten", "color": "#e1bf76"},
    {"key": ModuleKey.EXPENSE_REVIEW, "icon": "clipboard-check", "title": "Ausgabenprüfung", "subtitle": "Belege und Zuordnungen prüfen", "color": "#efc478"},
    {"key": ModuleKey.XW_COPILOT, "icon": "sparkles", "title": "XW-Copilot", "subtitle": "Assistenz und Werkzeuge", "color": "#aeb7c4"},
]


class DashboardCard(Card):
    """Dashboard specialization of the shared desktop card."""


class HomeView(QWidget):
    """Dashboard home view with responsive card grid."""

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._cards: list[DashboardCard] = []
        self._columns = 0
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(10)

        header = QLabel("Willkommen bei XeisWorks Office")
        header.setObjectName("desktopPageTitle")
        outer.addWidget(header)

        subtitle = QLabel("Wähle ein Modul, um zu starten.")
        subtitle.setObjectName("desktopMuted")
        outer.addWidget(subtitle)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        grid_widget = QWidget()
        self._grid = QGridLayout(grid_widget)
        self._grid.setSpacing(10)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop)

        for card_def in DASHBOARD_CARDS:
            card = DashboardCard(
                title=card_def["title"],
                subtitle=card_def["subtitle"],
                accent_color=card_def["color"],
                icon=card_def["icon"],
            )
            key = card_def["key"]
            card.clicked.connect(lambda k=key: self._on_card_click(k))
            self._cards.append(card)

        scroll.setWidget(grid_widget)
        outer.addWidget(scroll, stretch=1)
        self._reflow_cards()

    def _reflow_cards(self) -> None:
        columns = max(1, min(4, (self.width() - 50) // 260))
        if columns == self._columns:
            return
        self._columns = columns
        for i, card in enumerate(self._cards):
            self._grid.addWidget(card, *divmod(i, columns))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_grid"):
            self._reflow_cards()

    def _on_card_click(self, key: ModuleKey) -> None:
        from xw_office.core.signals import AppSignals
        signals = self._container.resolve(AppSignals)
        signals.navigate_to_module.emit(key.value)
