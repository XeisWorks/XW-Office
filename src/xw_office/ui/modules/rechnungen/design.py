"""Reusable desktop invoice design tokens and crisp, monochrome action icons."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QToolButton

# Re-export these names for existing invoice consumers; the foundation is shared.
from xw_office.ui.design_tokens import (
    ACCENT as ACCENT, BORDER as BORDER, CANVAS as CANVAS, DANGER as DANGER,
    MUTED as MUTED, RAISED as RAISED, SELECTION as SELECTION, SUCCESS as SUCCESS,
    SURFACE as SURFACE, TEXT as TEXT, WARNING as WARNING,
)

# Original simple 24px line symbols. No external icon font or emoji dependency.
_PATHS = {
    "refresh": '<path d="M20 10a8 8 0 1 0-2 8M20 4v6h-6"/>',
    "draft": '<path d="M13 3H5v18h14V9zM13 3v6h6M8 15h8M12 11v8"/>',
    "label": '<path d="M3 4h18v9l-8 8L3 11z"/><circle cx="8" cy="8" r="1.5"/>',
    "chart": '<path d="M4 20V4M4 20h16M8 16v-5M13 16V7M18 16V4"/>',
    "order": '<rect x="4" y="5" width="16" height="16" rx="2"/><path d="M8 3v4M16 3v4M8 12h8M8 16h5"/>',
    "play": '<path d="m8 4 13 8-13 8z" fill="currentColor"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor"/>',
    "ship": '<path d="M3 5h12v12H3zM15 9h3l3 4v4h-6"/><circle cx="7" cy="18" r="2"/><circle cx="18" cy="18" r="2"/>',
    "print": '<path d="M6 8V3h12v5M6 17H3V8h18v9h-3M6 13h12v8H6zM17 11h1"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>',
    "external": '<path d="M14 3h7v7M21 3l-11 11M10 4H4v16h16v-6"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 7 9-7"/>',
    "send": '<path d="m3 3 18 9-18 9 4-9-4-9zM7 12h14"/>',
    "refund": '<path d="M8 5 3 10l5 5M3 10h12a5 5 0 0 1 0 10h-3"/>',
    "wallet": '<rect x="3" y="5" width="18" height="15" rx="2"/><path d="M3 9h18M14 15h4"/>',
    "alert": '<path d="m12 3 10 18H2zM12 9v5M12 17h.01"/>',
    "close": '<path d="m6 6 12 12M18 6 6 18"/>',
    "more": '<path d="M5 12h14m-5-5 5 5-5 5"/>',
    "file": '<path d="M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h8"/>',
}


def action_icon(name: str, color: str = TEXT) -> QIcon:
    icon = QIcon()
    for mode, tint in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, "#7f8895")):
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
            f'fill="none" stroke="{tint}" stroke-width="1.7" stroke-linecap="round" '
            f'stroke-linejoin="round">{_PATHS[name].replace("currentColor", tint)}</svg>'
        )
        renderer = QSvgRenderer(QByteArray(svg.encode()))
        for scale in (1, 2, 3):
            pixmap = QPixmap(16 * scale, 16 * scale)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap, mode)
    return icon


def configure_button(
    button: QAbstractButton, icon: str, *, role: str = "secondary", height: int = 30
) -> None:
    colors = {
        "secondary": (RAISED, TEXT, BORDER, "#3e3d3a"),
        "primary": (ACCENT, "#211b11", ACCENT, "#f1d397"),
        "warning": ("#362e22", WARNING, "#655033", "#493b28"),
        "danger": ("#38272b", DANGER, "#69414a", "#4b3036"),
    }
    bg, fg, border, hover = colors[role]
    pressed = "#c5a35a" if role == "primary" else hover
    button.setProperty("invoiceRole", role)
    button.setIcon(action_icon(icon, fg))
    button.setIconSize(QSize(16, 16))
    button.setFixedHeight(height)
    if isinstance(button, QToolButton):
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setStyleSheet(f"""
        QPushButton, QToolButton {{
            background: {bg}; color: {fg}; border: 1px solid {border};
            border-radius: 5px; margin: 0; padding: 3px 8px; font-size: 12px;
            font-weight: 600; text-transform: none;
        }}
        QPushButton:hover, QToolButton:hover {{ background: {hover}; }}
        QPushButton:pressed, QToolButton:pressed {{ background: {pressed}; color: {fg}; }}
        QPushButton:focus, QToolButton:focus {{ border: 1px solid {ACCENT}; }}
        QPushButton:disabled, QToolButton:disabled {{
            background: {SURFACE}; color: #7f8895; border-color: {BORDER};
        }}
        QToolButton[popupMode="1"] {{ padding-right: 22px; }}
        QToolButton::menu-button {{ width: 18px; border-left: 1px solid {BORDER}; }}
        QToolButton::menu-indicator {{ subcontrol-position: right center; right: 5px; }}
    """)


WORKSPACE_STYLE = f"""
    QWidget#invoiceWorkspace {{ background: {CANVAS}; color: {TEXT}; font-size: 12px; }}
    QWidget#invoiceWorkspace QLabel {{ color: {TEXT}; background: transparent; }}
    QWidget#invoiceWorkspace QScrollArea, QWidget#invoiceWorkspace QWidget#invoiceDetail, QWidget#invoiceWorkspace QWidget#invoiceDetailHeader {{
        background: {SURFACE}; border: none;
    }}
    QWidget#invoiceWorkspace QGroupBox {{
        background: {SURFACE}; color: {MUTED}; font-size: 12px; font-weight: 600; text-transform: none;
        border: 1px solid {BORDER}; border-radius: 6px;
        margin-top: 9px; padding: 6px 0 0 0;
    }}
    QWidget#invoiceWorkspace QGroupBox::title {{
        subcontrol-origin: margin; subcontrol-position: top left;
        left: 9px; padding: 0 4px; background: {SURFACE}; color: {MUTED}; text-transform: none;
    }}
    QWidget#invoiceWorkspace QLineEdit, QWidget#invoiceWorkspace QPlainTextEdit,
    QWidget#invoiceWorkspace QTextBrowser, QWidget#invoiceWorkspace QListView {{
        color: {TEXT}; background: {CANVAS}; border: 1px solid {BORDER};
        border-radius: 5px; padding: 4px 6px; selection-background-color: {SELECTION};
    }}
    QWidget#invoiceWorkspace QLineEdit:focus, QWidget#invoiceWorkspace QPlainTextEdit:focus {{
        border-color: {ACCENT};
    }}
    QWidget#invoiceWorkspace QScrollBar:vertical {{ background: {SURFACE}; width: 8px; }}
    QWidget#invoiceWorkspace QScrollBar:horizontal {{ background: {SURFACE}; height: 8px; }}
    QWidget#invoiceWorkspace QScrollBar::handle {{ background: #56606b; border-radius: 3px; }}
    QWidget#invoiceWorkspace QScrollBar::add-line, QWidget#invoiceWorkspace QScrollBar::sub-line {{ width: 0; height: 0; }}
    QWidget#invoiceWorkspace QMenu {{
        color: {TEXT}; background: {RAISED}; border: 1px solid {BORDER}; padding: 4px;
    }}
    QWidget#invoiceWorkspace QMenu::item {{ padding: 5px 22px 5px 8px; }}
    QWidget#invoiceWorkspace QMenu::item:selected {{ background: {SELECTION}; }}
    QWidget#invoiceWorkspace QMenu::item:disabled {{ color: #7f8895; }}
    QWidget#invoiceWorkspace QWidget#invoiceOverviewPage,
    QWidget#invoiceWorkspace QWidget#invoiceOverviewRows,
    QWidget#invoiceWorkspace QStackedWidget, QWidget#invoiceWorkspace QTabWidget::pane {{
        background: {SURFACE}; border: none;
    }}
    QWidget#invoiceWorkspace QSpinBox {{
        background: {CANVAS}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 4px;
        padding: 3px 0 3px 4px;
    }}
    QWidget#invoiceWorkspace QSpinBox:disabled {{ color: {MUTED}; }}
    QWidget#invoiceWorkspace QTabBar {{ background: {SURFACE}; }}
    QWidget#invoiceWorkspace QTabBar::tab {{
        background: {SURFACE}; color: {MUTED}; padding: 5px 9px;
        border: none; border-bottom: 2px solid transparent; text-transform: none;
    }}
    QWidget#invoiceWorkspace QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {ACCENT}; }}
    QWidget#invoiceWorkspace QTabBar QToolButton {{ background: {SURFACE}; color: {TEXT}; border: none; margin: 0; }}
"""

TABLE_STYLE = f"""
    QTableView {{
        background: {CANVAS}; alternate-background-color: {SURFACE}; color: {TEXT};
        border: 1px solid {BORDER}; border-radius: 5px; selection-background-color: {SELECTION};
        selection-color: {TEXT}; font-size: 12px;
    }}
    QTableView::item {{ padding: 2px 5px; border: none; }}
    QTableView::item:alternate {{ background: {SURFACE}; }}
    QTableView::item:hover {{ background: {RAISED}; }}
    QTableView::item:selected, QTableView::item:selected:!active {{
        background: {SELECTION}; color: {TEXT};
    }}
    QHeaderView::section {{
        background: {RAISED}; color: {MUTED}; border: none;
        border-bottom: 1px solid {BORDER}; padding: 3px 5px;
        font-size: 12px; font-weight: 600; text-transform: none;
    }}
"""
