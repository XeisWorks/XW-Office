"""Cover layout geometry and validation, with synthetic backgrounds."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image, ImageFont

from xw_office.services.layout import cover_designer as cover


@pytest.fixture
def fonts() -> dict[str, Path]:
    # CI does not distribute the commercial typefaces. Use a known installed
    # font for geometry tests only; production discovery verifies both families.
    font = Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"
    if not font.is_file():
        pytest.skip("No installed test font")
    return {"Deneane": font, "Book Antiqua": font}


def _blank() -> Image.Image:
    return Image.new("RGB", (746, 1000), "white")


def test_discovers_local_and_shared_templates(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    shared = tmp_path / "shared"
    repo.mkdir()
    shared.mkdir()
    for path in (repo / "own.png", shared / "Cover_Blasmusik.jpg", shared / "mnozil_yes.jpg"):
        _blank().save(path)
    (repo / "README.md").write_text("README")
    monkeypatch.setattr(cover, "_shared_dir", lambda _value: shared)
    results = cover.discover_backgrounds(repo)
    assert [(bg.path.name, bg.layout, bg.source) for bg in results] == [
        ("own.png", "left", "Repo"),
        ("Cover_Blasmusik.jpg", "left", "OneDrive"),
        ("mnozil_yes.jpg", "center", "OneDrive"),
    ]


def test_preserves_original_aspect_ratio(tmp_path):
    path = tmp_path / "center.jpg"
    Image.new("RGB", (1644, 2225), "white").save(path)
    assert cover.load_cover_background(path).size == (739, 1000)
    Image.new("RGB", (1000, 1000)).save(path)
    with pytest.raises(cover.CoverDesignerError, match="Hochformat"):
        cover.load_cover_background(path)


def test_missing_original_font_blocks_render():
    with pytest.raises(cover.CoverDesignerError, match="Deneane"):
        cover.render_cover(_blank(), cover.CoverText(title="Astronaut"), {}, "left")


def test_bar_dimensions_do_not_depend_on_edition_or_layout(fonts):
    for layout, x, y in [("left", 123, 289), ("center", 277, 369)]:
        empty = cover.render_cover(_blank(), cover.CoverText(title="Astronaut"), fonts, layout).image
        filled = cover.render_cover(
            _blank(), cover.CoverText(title="Astronaut", edition="Edition"), fonts, layout
        ).image
        for image in (empty, filled):
            assert image.getpixel((x+1, y+1)) == (0, 0, 0)
            assert image.getpixel((x+190, y+18)) == (0, 0, 0)
            # Lanczos can leave a one-level halo immediately outside a hard edge.
            assert min(image.getpixel((x-3, y+10))) >= 250
            assert min(image.getpixel((x+195, y+10))) >= 250
            assert min(image.getpixel((x+50, y+23))) >= 250
        assert empty.getpixel((600, 600)) == filled.getpixel((600, 600))


def test_one_or_two_title_lines_and_unchanged_text_anchors(fonts):
    one = cover.render_cover(
        _blank(), cover.CoverText(composer="Müller", title="Astronaut", arranger="O'Connor"),
        fonts, "left",
    )
    two = cover.render_cover(
        _blank(), cover.CoverText(composer="Müller", title="Cabernet", title_second_line="Polka",
                                title_lines=2, arranger="O'Connor"), fonts, "left",
    )
    assert one.title_size_px == 40
    assert two.title_size_px == 34
    assert one.image.crop((0, 150, 746, 185)).tobytes() == two.image.crop((0, 150, 746, 185)).tobytes()
    assert one.image.crop((0, 248, 746, 320)).tobytes() == two.image.crop((0, 248, 746, 320)).tobytes()
    assert one.image.crop((100, 183, 340, 248)).tobytes() != two.image.crop((100, 183, 340, 248)).tobytes()


def test_overflow_reports_field_instead_of_clipping(fonts):
    with pytest.raises(cover.CoverDesignerError, match="Edition"):
        cover.render_cover(_blank(), cover.CoverText(title="Titel", edition="A" * 100), fonts, "left")
    with pytest.raises(cover.CoverDesignerError, match="Komponist"):
        cover.render_cover(_blank(), cover.CoverText(title="Titel", composer="A" * 100), fonts, "left")
    with pytest.raises(cover.CoverDesignerError, match="Titel zu lang"):
        cover.render_cover(_blank(), cover.CoverText(title="A" * 200), fonts, "left")


def test_real_fonts_when_locally_available():
    fonts = cover.find_cover_fonts()
    if cover.missing_fonts(fonts):
        pytest.skip("Original commercial fonts are not installed")
    for family, path in fonts.items():
        assert ImageFont.truetype(str(path), 16).getname()[0] == family
    result = cover.render_cover(
        _blank(), cover.CoverText(composer="Jindřich Praveček", title="Astronaut",
            arranger="Jindřich Praveček", edition="Sinfonisches Blasorchester"), fonts, "left",
    )
    assert result.image.size == (746, 1000)
    assert result.title_size_px == 40
