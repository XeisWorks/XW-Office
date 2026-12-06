"""Shared semantic colors for the Graphit & Messing Windows desktop theme.

Keep resources/themes/dark_gold.xml and dark.qss in sync with this foundation.
Business-specific colors, such as chart series or document-action icons, are
not background colors and must retain their meaning.
"""

CANVAS = "#17191d"
SURFACE = "#1e2126"
RAISED = "#272b32"
BORDER = "#363c45"
TEXT = "#eef0f3"
MUTED = "#aeb7c4"
ACCENT = "#e1bf76"
ACCENT_LIGHT = "#f1d397"
SELECTION = "#3e3d3a"
SUCCESS = "#79d6aa"
WARNING = "#efc478"
DANGER = "#f39a9a"

# Foreground status text has a separate contrast mapping for light mode.
SEMANTIC_TEXT_DARK = {"success": SUCCESS, "warning": WARNING, "danger": DANGER, "link": ACCENT_LIGHT}
SEMANTIC_TEXT_LIGHT = {"success": "#126442", "warning": "#8a5200", "danger": "#a32936", "link": "#77501a"}

# Logical pixels, independent of Windows DPI scaling.
BUTTON_HEIGHT = 30
ROW_HEIGHT = 28
HEADER_HEIGHT = 30
ICON_SIZE = 16
RADIUS = 5
