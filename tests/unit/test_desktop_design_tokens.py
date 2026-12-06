"""Contract between the desktop palette, Qt Material and the shared QSS."""
from pathlib import Path
from xml.etree import ElementTree

from xw_office.ui import design_tokens as tokens
from xw_office.ui.modules.rechnungen import design as invoice_design


def test_graphite_theme_foundation_matches_shared_tokens() -> None:
    themes = Path(__file__).resolve().parents[2] / "resources" / "themes"
    colors = {element.attrib["name"]: element.text for element in
              ElementTree.parse(themes / "dark_gold.xml").getroot()}
    assert colors == {
        "primaryColor": tokens.ACCENT,
        "primaryLightColor": tokens.ACCENT_LIGHT,
        "secondaryColor": tokens.SURFACE,
        "secondaryLightColor": tokens.BORDER,
        "secondaryDarkColor": tokens.CANVAS,
        "primaryTextColor": tokens.TEXT,
        "secondaryTextColor": tokens.TEXT,
    }
    qss = (themes / "dark.qss").read_text(encoding="utf-8").lower()
    for color in (tokens.CANVAS, tokens.SURFACE, tokens.RAISED, tokens.BORDER,
                  tokens.TEXT, tokens.MUTED, tokens.ACCENT, tokens.SELECTION):
        assert color in qss
    for old in ("#12172b", "#16213e", "#1e2746", "#2a2a4a", "#394456"):
        assert old not in qss
    assert invoice_design.SELECTION == tokens.SELECTION


def test_active_desktop_styles_do_not_reintroduce_legacy_navy() -> None:
    root = Path(__file__).resolve().parents[2]
    legacy = ("#12172b", "#16213e", "#1e2746", "#2a2a4a", "#394456", "rgba(15, 23, 42")
    paths = list((root / "src/xw_office/ui").rglob("*.py"))
    paths += list((root / "src/xw_office/print_center").rglob("*.py"))
    paths += [root / "resources/themes/dark.qss", root / "resources/themes/dark_gold.xml"]
    for path in paths:
        if "travel_costs" in path.parts:  # inactive legacy module
            continue
        content = path.read_text(encoding="utf-8").lower()
        assert all(color not in content for color in legacy), path
    assert (tokens.BUTTON_HEIGHT, tokens.ROW_HEIGHT, tokens.ICON_SIZE, tokens.RADIUS) == (30, 28, 16, 5)
