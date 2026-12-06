"""Reusable desktop invoice design tokens and crisp, monochrome action icons."""
from __future__ import annotations


# Re-export these names for existing invoice consumers; the foundation is shared.
from xw_office.ui.design_tokens import (
    ACCENT as ACCENT, BORDER as BORDER, CANVAS as CANVAS, DANGER as DANGER,
    MUTED as MUTED, RAISED as RAISED, SELECTION as SELECTION, SUCCESS as SUCCESS,
    SURFACE as SURFACE, TEXT as TEXT, WARNING as WARNING,
)

from xw_office.ui.widgets.actions import action_icon as action_icon, configure_button as configure_button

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
