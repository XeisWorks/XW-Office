"""Theme helpers for applying qt-material + local QSS overrides."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QAbstractButton, QApplication

from xw_office.ui.design_tokens import (
    ACCENT, BORDER, CANVAS, DANGER, MUTED, RAISED, SELECTION, SUCCESS,
    SURFACE, TEXT, WARNING,
)

logger = logging.getLogger(__name__)


def _themes_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "resources" / "themes"


def _theme_override_path(theme_name: str) -> Path:
    qss_name = "light.qss" if "light" in theme_name.lower() else "dark.qss"
    return _themes_dir() / qss_name


def _resolve_material_theme(theme_name: str) -> str:
    """Resolve to a project-local XML theme if one exists, else a bundled qt-material name."""
    custom_path = _themes_dir() / f"{theme_name}.xml"
    if custom_path.exists():
        return str(custom_path)
    return f"{theme_name}.xml"


def apply_app_theme(app: QApplication, theme_name: str) -> None:
    """Apply qt-material theme and append local project overrides."""
    try:
        from qt_material import apply_stylesheet  # type: ignore[import-untyped]

        extra = {"success": SUCCESS, "warning": WARNING, "danger": DANGER} if theme_name == "dark_gold" else {}
        apply_stylesheet(app, theme=_resolve_material_theme(theme_name), extra=extra)
        _apply_native_palette(app, theme_name)
    except Exception as exc:  # pragma: no cover - UI fallback
        logger.warning("Theme switch failed: %s", exc)
        return

    override_path = _theme_override_path(theme_name)
    if not override_path.exists():
        logger.debug("Theme override file not found: %s", override_path)
        return

    try:
        override_qss = override_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("Could not read theme override %s: %s", override_path, exc)
        return

    if not override_qss.strip():
        return

    app.setStyleSheet(f"{app.styleSheet()}\n\n{override_qss}")

    # Qt style-sheet repolishing does not reliably emit PaletteChange for
    # hidden widgets carrying a local style sheet. Apply their semantic role
    # explicitly after the global theme is installed.
    from xw_office.ui.widgets.actions import ActionButton, apply_managed_button_theme

    app.setProperty("xwDesktopTheme", theme_name)
    for widget in app.allWidgets():
        if isinstance(widget, ActionButton):
            widget.apply_theme_name(theme_name)
        elif isinstance(widget, QAbstractButton) and widget.property("desktopActionIcon"):
            apply_managed_button_theme(widget, theme_name)


def _apply_native_palette(app: QApplication, theme_name: str) -> None:
    """Match native-painted backgrounds to QSS; reset on a light-mode switch."""
    if theme_name != "dark_gold":
        if "light" in theme_name.lower():
            app.setPalette(app.style().standardPalette())
        return
    palette = QPalette(app.style().standardPalette())
    roles = QPalette.ColorRole
    for role, value in (
        (roles.Window, CANVAS), (roles.Base, CANVAS), (roles.AlternateBase, SURFACE),
        (roles.Button, RAISED), (roles.Mid, BORDER), (roles.Dark, CANVAS),
        (roles.WindowText, TEXT), (roles.Text, TEXT), (roles.ButtonText, TEXT),
        (roles.Highlight, SELECTION), (roles.HighlightedText, TEXT),
        (roles.PlaceholderText, MUTED), (roles.ToolTipBase, RAISED),
        (roles.ToolTipText, TEXT), (roles.Link, ACCENT),
    ):
        palette.setColor(role, QColor(value))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#85888c"))
    app.setPalette(palette)
