"""Shared scalable desktop action icons and button roles."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QDialogButtonBox, QPushButton, QToolButton

from xw_office.ui.design_tokens import ACCENT, BORDER, BUTTON_HEIGHT, DANGER, ICON_SIZE, RADIUS, RAISED, SURFACE, TEXT, WARNING

# Original simple 24px line symbols. No external icon font or emoji dependency.
_PATHS = {
    "invoice": '<path d="M5 3h14v18l-3-2-4 2-4-2-3 2zM8 7h8M8 11h8M8 15h4"/>',
    "package": '<path d="m12 3 9 5v8l-9 5-9-5V8zM3 8l9 5 9-5M12 13v8M8 5l9 5"/>',
    "people": '<circle cx="9" cy="8" r="3"/><path d="M3 20v-3a6 6 0 0 1 12 0v3M16 5a3 3 0 0 1 0 6M17 14a5 5 0 0 1 4 5"/>',
    "calculator": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M7 7h10M8 11h1M15 11h1M8 15h1M15 15h1M8 18h1M15 18h1"/>',
    "exchange": '<path d="M3 8h17l-4-4M20 8l-4 4M21 16H4l4-4M4 16l4 4"/>',
    "layout": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M10 9v12"/>',
    "notation": '<path d="M3 5h18M3 9h18M3 13h18M3 17h18M10 19V7l7-2v12"/><ellipse cx="7" cy="19" rx="3" ry="2"/><ellipse cx="14" cy="17" rx="3" ry="2"/>',
    "music": '<path d="M9 18V5l11-2v13M9 9l11-2"/><ellipse cx="6" cy="18" rx="3" ry="2"/><ellipse cx="17" cy="16" rx="3" ry="2"/>',
    "megaphone": '<path d="M3 10v4h5l12 5V5L8 10zM8 14l2 6h3l-2-5"/>',
    "ticket": '<path d="M3 6h18v4a2 2 0 0 0 0 4v4H3v-4a2 2 0 0 0 0-4zM15 7v2M15 11v2M15 15v2"/>',
    "sparkles": '<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5zM20 2v5M18 4.5h4"/>',
    "clipboard-check": '<rect x="5" y="5" width="14" height="16" rx="2"/><path d="M9 5V3h6v2M8 13l3 3 5-6"/>',
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18M8 14h2M14 14h2"/>',
    "customs": '<path d="M5 3h14v18H5zM8 7h8M8 10h8M8 15l3 3 5-5"/>',
    "redelivery": '<path d="M3 8l9-5 9 5-9 5zM3 8v8l9 5v-8M21 8v5M16 20a4 4 0 1 0 0-8M16 12v4h4"/>',
    "percent": '<circle cx="7" cy="7" r="3"/><circle cx="17" cy="17" r="3"/><path d="M5 19 19 5"/>',
    "minus": '<path d="M5 12h14"/>',
    "plus": '<path d="M5 12h14M12 5v14"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4M5 5l3 3M16 16l3 3M5 19l3-3M16 8l3-3"/>',
    "save": '<path d="M4 3h13l3 3v15H4zM8 3v7h8V3M8 21v-7h8v7"/>',
    "check": '<path d="m4 12 5 5L20 6"/>',
    "search": '<circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/>',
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
    "previous": '<path d="m15 5-7 7 7 7"/>',
    "next": '<path d="m9 5 7 7-7 7"/>',
    "folder": '<path d="M3 6h7l2 2h9v12H3z"/>',
    "file": '<path d="M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h8"/>',
}


def action_icon(name: str, color: str = TEXT, *, size: int = ICON_SIZE) -> QIcon:
    icon = QIcon()
    brand_files = {"wix": "wix.png", "sevdesk": "sevdesk.png", "post": "post.png"}
    if name in brand_files:
        source = QPixmap(str(Path(__file__).resolve().parents[4] / "icons" / brand_files[name]))
        if not source.isNull():
            for mode, tint in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, "#7f8895")):
                for scale in (1, 2, 3):
                    pix = source.scaled(size * scale, size * scale, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
                    if name == "wix" or mode == QIcon.Mode.Disabled:
                        painter = QPainter(pix)
                        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                        painter.fillRect(pix.rect(), QColor(tint))
                        painter.end()
                    pix.setDevicePixelRatio(scale)
                    icon.addPixmap(pix, mode)
            return icon
        name = "external"
    for mode, tint in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, "#7f8895")):
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
            f'fill="none" stroke="{tint}" stroke-width="1.7" stroke-linecap="round" '
            f'stroke-linejoin="round">{_PATHS[name].replace("currentColor", tint)}</svg>'
        )
        renderer = QSvgRenderer(QByteArray(svg.encode()))
        for scale in (1, 2, 3):
            pixmap = QPixmap(size * scale, size * scale)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap, mode)
    return icon


def configure_button(
    button: QAbstractButton, icon: str, *, role: str = "secondary", height: int = BUTTON_HEIGHT, light: bool = False
) -> None:
    colors = {
        "secondary": (RAISED, TEXT, BORDER, "#3e3d3a"),
        "primary": (ACCENT, "#211b11", ACCENT, "#f1d397"),
        "warning": ("#362e22", WARNING, "#655033", "#493b28"),
        "danger": ("#38272b", DANGER, "#69414a", "#4b3036"),
    }
    if light:
        colors = {
            "secondary": ("#ffffff", "#27313c", "#cbd5e1", "#f1f5f9"),
            "primary": (ACCENT, "#211b11", "#9c7a2e", "#f1d397"),
            "warning": ("#fff6e6", "#77501a", "#d3ad6e", "#f8e5c8"),
            "danger": ("#fff1f1", "#992f38", "#dba0a4", "#f8d8da"),
        }
    bg, fg, border, hover = colors[role]
    disabled_bg = "#f1f5f9" if light else SURFACE
    disabled_border = "#cbd5e1" if light else BORDER
    pressed = "#c5a35a" if role == "primary" else hover
    button.setProperty("actionRole", role)
    button.setProperty("invoiceRole", role)  # compatibility for existing invoice consumers
    button.setIcon(action_icon(icon, fg))
    button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
    button.setFixedHeight(height)
    if isinstance(button, QToolButton):
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setStyleSheet(f"""
        QPushButton, QToolButton {{
            background: {bg}; color: {fg}; border: 1px solid {border};
            border-radius: {RADIUS}px; margin: 0; padding: 3px 8px; font-size: 12px;
            font-weight: 600; text-transform: none;
        }}
        QPushButton:hover, QToolButton:hover {{ background: {hover}; }}
        QPushButton:pressed, QToolButton:pressed {{ background: {pressed}; color: {fg}; }}
        QPushButton:focus, QToolButton:focus {{ border: 1px solid {ACCENT}; }}
        QPushButton:disabled, QToolButton:disabled {{
            background: {disabled_bg}; color: #7f8895; border-color: {disabled_border};
        }}
        QToolButton[popupMode="1"] {{ padding-right: 22px; }}
        QToolButton::menu-button {{ width: 18px; border-left: 1px solid {BORDER}; }}
        QToolButton::menu-indicator {{ subcontrol-position: right center; right: 5px; }}
    """)




class ActionButton(QPushButton):
    """Shared action button that follows the application's palette on theme changes."""

    def __init__(self, text: str, icon: str, *, role: str = "secondary", height: int = BUTTON_HEIGHT) -> None:
        super().__init__(text)
        self._action_height = height
        self._action_icon_name = icon
        self._action_role = role
        self._last_light: bool | None = None
        self._refresh_theme()

    def _refresh_theme(self) -> None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if isinstance(app, QApplication):
            theme = app.property("xwDesktopTheme")
            light = ("light" in theme.lower() if isinstance(theme, str)
                     else app.palette().color(QPalette.ColorRole.Window).lightness() > 128)
        else:
            light = False
        self._set_light(light)

    def apply_theme_name(self, theme_name: str) -> None:
        self._set_light("light" in theme_name.lower())

    def _set_light(self, light: bool) -> None:
        if light != self._last_light:
            self._last_light = light
            configure_button(self, self._action_icon_name, role=self._action_role, height=self._action_height, light=light)


def apply_managed_button_theme(button: QAbstractButton, theme_name: str) -> None:
    """Refresh an existing Qt button without replacing its signal connections."""
    icon = button.property("desktopActionIcon")
    role = button.property("actionRole")
    if isinstance(icon, str) and isinstance(role, str):
        configure_button(button, icon, role=role, light="light" in theme_name.lower())


def style_dialog_buttons(box: QDialogButtonBox) -> None:
    """Decorate standard dialog buttons; leave their roles/defaults intact."""
    from PySide6.QtWidgets import QApplication

    standard = QDialogButtonBox.StandardButton
    icons = {
        standard.Ok: ("check", "primary"), standard.Yes: ("check", "primary"),
        standard.Save: ("save", "primary"), standard.Apply: ("check", "primary"),
        standard.No: ("close", "secondary"), standard.Cancel: ("close", "secondary"),
        standard.Close: ("close", "secondary"), standard.Discard: ("close", "danger"),
    }
    app = QApplication.instance()
    theme = app.property("xwDesktopTheme") if isinstance(app, QApplication) else None
    labels = {
        standard.Ok: "OK", standard.Yes: "Ja", standard.No: "Nein",
        standard.Save: "Speichern", standard.Apply: "Übernehmen",
        standard.Cancel: "Abbrechen", standard.Close: "Schließen", standard.Discard: "Verwerfen",
    }
    for button in box.buttons():
        standard_button = box.standardButton(button)
        spec = icons.get(standard_button)
        if spec is None:
            continue
        icon, role = spec
        button.setText(labels[standard_button])
        button.setProperty("desktopActionIcon", icon)
        button.setProperty("actionRole", role)
        apply_managed_button_theme(button, str(theme or "dark_gold"))
