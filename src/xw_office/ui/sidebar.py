"""Collapsible sidebar with icon navigation, badges, and theme toggle."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xw_office.core.types import ModuleKey
from xw_office.ui.design_tokens import ACCENT, SELECTION, TEXT, RAISED

if TYPE_CHECKING:
    from xw_office.core.container import Container

logger = logging.getLogger(__name__)


@dataclass
class SidebarEntry:
    key: ModuleKey
    label: str
    icon_name: str
    section: str


SIDEBAR_ENTRIES: list[SidebarEntry] = [
    SidebarEntry(ModuleKey.HOME, "Start", "home", ""),
    SidebarEntry(ModuleKey.RECHNUNGEN, "Rechnungen", "rechnungen", "Geschäft"),
    SidebarEntry(ModuleKey.GUTSCHEINE, "Gutscheine", "gutscheine", "Geschäft"),
    SidebarEntry(ModuleKey.PRODUCTS, "Produkte", "products", "Geschäft"),
    SidebarEntry(ModuleKey.CRM, "CRM", "crm", "Geschäft"),
    SidebarEntry(ModuleKey.TAXES, "Steuern", "taxes", "Finanzen"),
    SidebarEntry(ModuleKey.EXPENSE_REVIEW, "Ausgabenprüfung", "expenses", "Finanzen"),
    SidebarEntry(ModuleKey.CLEARING, "Zahlungsclearing", "payment", "Finanzen"),
    SidebarEntry(ModuleKey.STATISTICS, "Statistik", "statistics", "Finanzen"),
    SidebarEntry(ModuleKey.CALCULATION, "Provisionen", "calculation", "Finanzen"),
    SidebarEntry(ModuleKey.LAYOUT, "Layout", "layout", "Medien"),
    SidebarEntry(ModuleKey.WUEDARAMUSI, "WuedaraMusi", "wuedaramusi", "Medien"),
    SidebarEntry(ModuleKey.MARKETING, "Marketing", "marketing", "Tools"),
    SidebarEntry(ModuleKey.NOTATION, "Notensatz", "notation", "Tools"),
    SidebarEntry(ModuleKey.XW_COPILOT, "XW-Copilot", "xw_copilot", "Tools"),
]


class SidebarButton(QPushButton):
    """Single navigation button in the sidebar."""

    def __init__(self, entry: SidebarEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setText(entry.label)
        self.setCheckable(True)
        self.setMinimumHeight(44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._badge_count = 0
        self._collapsed = False
        self.setAccessibleName(entry.label)
        self.setToolTip(entry.label)
        self._apply_theme(is_light=False)

    def _apply_theme(self, *, is_light: bool) -> None:
        text_color = "#1f2937" if is_light else TEXT
        checked_color = "#0f172a" if is_light else TEXT
        accent = "#9c7a2e" if is_light else ACCENT
        checked_bg = "rgba(156, 122, 46, 0.14)" if is_light else SELECTION
        hover_bg = "rgba(156, 122, 46, 0.08)" if is_light else RAISED
        alignment = "center" if self._collapsed else "left"
        padding = "6px 2px" if self._collapsed else "7px 12px"
        self.setStyleSheet(
            "QPushButton {"
            f"text-align: {alignment};"
            f"padding: {padding};"
            "margin: 0; background: transparent; text-transform: none;"
            "border: none;"
            "border-left: 3px solid transparent;"
            "font-size: 13px;"
            f"color: {text_color};"
            "}"
            "QPushButton:checked {"
            f"border-left: 3px solid {accent};"
            "font-weight: bold;"
            f"color: {checked_color};"
            f"background-color: {checked_bg};"
            "}"
            "QPushButton:hover:!checked {"
            f"background-color: {hover_bg};"
            f"color: {checked_color};"
            "}"
            "QPushButton:focus {"
            f"border-left: 3px solid {accent};"
            "}"
        )

    def apply_theme_name(self, theme_name: str) -> None:
        self._apply_theme(is_light="light" in str(theme_name or "").lower())

    def set_badge(self, count: int) -> None:
        self._badge_count = count
        self._refresh_label()

    def set_collapsed(self, collapsed: bool, theme_name: str) -> None:
        self._collapsed = collapsed
        self._refresh_label()
        self.apply_theme_name(theme_name)

    def _refresh_label(self) -> None:
        suffix = f"  ({self._badge_count})" if self._badge_count > 0 else ""
        full_label = f"{self.entry.label}{suffix}"
        self.setToolTip(full_label)
        self.setAccessibleName(full_label)
        short_label = {
            ModuleKey.HOME: "STT", ModuleKey.RECHNUNGEN: "RE", ModuleKey.GUTSCHEINE: "GU",
            ModuleKey.PRODUCTS: "PRD", ModuleKey.CRM: "CRM", ModuleKey.TAXES: "ST",
            ModuleKey.EXPENSE_REVIEW: "AP", ModuleKey.CLEARING: "ZC", ModuleKey.STATISTICS: "STA",
            ModuleKey.CALCULATION: "PRO", ModuleKey.LAYOUT: "LAY", ModuleKey.WUEDARAMUSI: "WM",
            ModuleKey.MARKETING: "MKT", ModuleKey.NOTATION: "NS", ModuleKey.XW_COPILOT: "XW",
        }.get(self.entry.key, self.entry.label[:2].upper())
        self.setText(short_label if self._collapsed else full_label)


class Sidebar(QFrame):
    """Collapsible navigation sidebar."""

    module_selected = Signal(str)

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._buttons: dict[str, SidebarButton] = {}
        self._section_labels: list[QLabel] = []
        self._collapsed = container.config.app.sidebar.default_collapsed
        self._current_theme: str = container.config.app.theme
        self._build_ui()
        self._apply_collapsed_state()
        from xw_office.core.signals import AppSignals

        app_signals = self._container.resolve(AppSignals)
        app_signals.navigate_to_module.connect(self._sync_sidebar_checkstate)
        app_signals.badge_updated.connect(self._on_badge_updated)
        self._select_module(ModuleKey.HOME.value)

    def _build_ui(self) -> None:
        self.setFixedWidth(self._current_width())
        self.setFrameShape(QFrame.Shape.NoFrame)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(12, 12, 12, 8)
        self._title_label = QLabel("XW Office")
        self._title_label.setStyleSheet("font-size: 16px; font-weight: bold;")
        header.addWidget(self._title_label)
        header.addStretch()

        self._toggle_btn = QPushButton()
        self._toggle_btn.setObjectName("sidebarControl")
        self._toggle_btn.setProperty("compactIcon", True)
        self._toggle_btn.setText("≡")
        self._toggle_btn.setToolTip("Menü ein-/ausklappen")
        self._toggle_btn.setAccessibleName("Menü ein-/ausklappen")
        self._toggle_btn.setFixedSize(32, 32)
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.clicked.connect(self._toggle_collapse)
        header.addWidget(self._toggle_btn)
        main_layout.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.viewport().setObjectName("sidebarViewport")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        nav_widget = QWidget()
        nav_widget.setObjectName("sidebarNavigation")
        self._nav_layout = QVBoxLayout(nav_widget)
        self._nav_layout.setContentsMargins(0, 0, 0, 0)
        self._nav_layout.setSpacing(2)

        current_section = ""
        for entry in SIDEBAR_ENTRIES:
            if entry.section and entry.section != current_section:
                current_section = entry.section
                sep = QLabel(current_section.upper())
                sep.setObjectName("sidebarSection")
                sep.setStyleSheet("font-size: 10px; padding: 9px 12px 3px 12px;")
                self._section_labels.append(sep)
                self._nav_layout.addWidget(sep)

            btn = SidebarButton(entry)
            btn.apply_theme_name(self._current_theme)
            btn.clicked.connect(lambda checked, k=entry.key.value: self._select_module(k))
            self._buttons[entry.key.value] = btn
            self._nav_layout.addWidget(btn)

        self._nav_layout.addStretch()
        scroll.setWidget(nav_widget)
        main_layout.addWidget(scroll, stretch=1)

        self._footer = QHBoxLayout()
        self._footer.setContentsMargins(12, 8, 12, 12)
        self._footer.setSpacing(6)

        self._settings_btn = QPushButton("Einstellungen")
        self._settings_btn.setObjectName("sidebarControl")
        self._settings_btn.setToolTip("Einstellungen")
        self._settings_btn.setAccessibleName("Einstellungen")
        self._settings_btn.setFixedHeight(32)
        self._settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_btn.clicked.connect(
            lambda: self._select_module(ModuleKey.SETTINGS.value)
        )
        self._footer.addWidget(self._settings_btn, stretch=1)

        self._theme_btn = QPushButton()
        self._theme_btn.setObjectName("sidebarControl")
        self._theme_btn.setProperty("compactIcon", True)
        self._theme_btn.setText("○" if "light" in self._current_theme else "◉")
        self._theme_btn.setAccessibleName("Theme wechseln")
        self._theme_btn.setFixedSize(32, 32)
        self._theme_btn.setToolTip("Theme wechseln")
        self._theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._theme_btn.clicked.connect(self._toggle_theme)
        self._footer.addWidget(self._theme_btn)
        main_layout.addLayout(self._footer)

    def _current_width(self) -> int:
        cfg = self._container.config.app.sidebar
        return cfg.width_collapsed if self._collapsed else cfg.width_expanded

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self._apply_collapsed_state()

    def _apply_collapsed_state(self) -> None:
        self.setFixedWidth(self._current_width())
        self._title_label.setVisible(not self._collapsed)
        for label in self._section_labels:
            label.setVisible(not self._collapsed)
        for btn in self._buttons.values():
            btn.set_collapsed(self._collapsed, self._current_theme)
        self._footer.setDirection(
            QBoxLayout.Direction.TopToBottom if self._collapsed else QBoxLayout.Direction.LeftToRight
        )
        self._settings_btn.setText("…" if self._collapsed else "Einstellungen")
        self._settings_btn.setMaximumWidth(32 if self._collapsed else 16777215)

    def _sync_sidebar_checkstate(self, key: str) -> None:
        """Highlight sidebar entry when navigation comes from dashboard cards."""
        if key not in self._buttons:
            return
        for k, btn in self._buttons.items():
            btn.setChecked(k == key)

    def _select_module(self, key: str) -> None:
        for k, btn in self._buttons.items():
            btn.setChecked(k == key)
        self.module_selected.emit(key)

    def _on_badge_updated(self, module_key: str, count: int) -> None:
        btn = self._buttons.get(module_key)
        if btn is None:
            return
        btn.set_badge(max(0, int(count)))

    def _toggle_theme(self) -> None:
        """Cycle between dark and light variant of the current material palette."""
        if "dark" in self._current_theme:
            self._current_theme = self._current_theme.replace("dark", "light")
        else:
            self._current_theme = self._current_theme.replace("light", "dark")
        from xw_office.core.signals import AppSignals

        self._container.resolve(AppSignals).theme_changed.emit(self._current_theme)
        for btn in self._buttons.values():
            btn.apply_theme_name(self._current_theme)
        icon = "○" if "light" in self._current_theme else "◉"
        self._theme_btn.setText(icon)
