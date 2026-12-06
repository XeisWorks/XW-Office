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
