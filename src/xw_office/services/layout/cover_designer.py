"""Native cover rendering using the geometry of the original Astronaut cover.

The background contains the existing artwork and blank white card. Only the
text and the fixed edition bar are rendered; no font or artwork is embedded
in the source code. Coordinates refer to the 746 x 1000 original JPEG.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont, ImageOps

from xw_office.core.app_paths import resources_dir
from xw_office.core.onedrive_paths import resolve_account_path

Layout = Literal["left", "center"]
REFERENCE_HEIGHT = 1000
REFERENCE_WIDTH = 746
BACKGROUND_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
REPO_BACKGROUNDS = resources_dir() / "cover_backgrounds"
_SHARED_BACKGROUNDS = r"OneDrive - XeisWorks\02 XeisWorks\29 Web-Grafiken\Cover-Hintergründe"
_SHARED_FONTS = r"OneDrive - XeisWorks\02 XeisWorks\14 Schriftarten\Cover Renderer"
_SHARED_FONT_ROOT = r"OneDrive - XeisWorks\02 XeisWorks\14 Schriftarten"
BAR_WIDTH = 192
BAR_HEIGHT = 20
_CENTER_CARD_OFFSET = 80
_REQUIRED_FAMILIES = ("Book Antiqua", "Deneane")


class CoverDesignerError(ValueError):
    """A background, font or text is unsuitable for this layout."""


@dataclass(frozen=True)
class CoverBackground:
    path: Path
    layout: Layout
    source: str


@dataclass(frozen=True)
class CoverText:
    composer: str = ""
    title: str = ""
    title_second_line: str = ""
    title_lines: Literal[1, 2] = 1
    arranger: str = ""
    edition: str = ""


@dataclass(frozen=True)
class CoverDesign:
    image: Image.Image
    title_size_px: int


def _shared_dir(value: str) -> Path | None:
    try:
        path = Path(resolve_account_path(value))
        return path if path.is_dir() else None
    except (ValueError, OSError):
        return None


def discover_backgrounds(repo_dir: Path = REPO_BACKGROUNDS) -> list[CoverBackground]:
    """List repository templates first, plus the existing private OneDrive collection."""
    folders = [(repo_dir, "Repo")]
    shared = _shared_dir(_SHARED_BACKGROUNDS)
    if shared is not None:
        folders.append((shared, "OneDrive"))
    result: list[CoverBackground] = []
    for folder, source in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
            if path.is_file() and path.suffix.casefold() in BACKGROUND_EXTENSIONS:
                # The known Blechhaufn and Mnozil blanks have a centered card.
                name = path.stem.casefold()
                layout: Layout = "center" if name.startswith(("bh_", "mnozil", "cover-mnozil")) else "left"
                result.append(CoverBackground(path, layout, source))
    return result


def find_cover_fonts() -> dict[str, Path]:
    """Find exact Regular faces, never silently substitute a lookalike."""
    private_dirs = [_shared_dir(_SHARED_FONTS), _shared_dir(_SHARED_FONT_ROOT)]
    windir = Path(os.getenv("WINDIR") or r"C:\Windows") / "Fonts"
    local = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Microsoft" / "Windows" / "Fonts"
    candidates: list[Path] = []
    for folder in (*private_dirs, windir, local):
        if folder is None or not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.suffix.casefold() not in {".ttf", ".otf"}:
                continue
            if folder != private_dirs[0] and not any(
                prefix in path.stem.casefold() for prefix in ("bkant", "antiqua", "deneane")
            ):
                continue
            candidates.append(path)
    found: dict[str, Path] = {}
    for path in candidates:
        try:
            family, style = ImageFont.truetype(str(path), 16).getname()
        except OSError:
            continue
        if family in _REQUIRED_FAMILIES and (style or "").casefold() in {"regular", "normal", "roman"}:
            found.setdefault(family, path)
    return found


def missing_fonts(fonts: dict[str, Path]) -> tuple[str, ...]:
    return tuple(family for family in _REQUIRED_FAMILIES if family not in fonts)


def load_cover_background(path: Path, height: int = REFERENCE_HEIGHT) -> Image.Image:
    """Read a text-free portrait template, preserving its aspect ratio."""
    if not 100 <= height <= 4000:
        raise CoverDesignerError("Die Ausgabehöhe muss zwischen 100 und 4000 Pixel liegen.")
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
    except OSError as exc:
        raise CoverDesignerError(f"Hintergrund kann nicht gelesen werden: {path.name}") from exc
    if not 0.72 <= image.width / image.height <= 0.77:
        raise CoverDesignerError(
            "Der Hintergrund benötigt das Cover-Hochformat (ca. 746 × 1000). "
            "Er wird nicht verzerrt oder beschnitten."
        )
    return image.resize((round(image.width * height / image.height), height), Image.Resampling.LANCZOS)


def _font(path: Path, size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), max(1, round(size)))


def _ink_center(
    draw: ImageDraw.ImageDraw,
    text: str,
    center: tuple[float, float],
    font: ImageFont.FreeTypeFont,
    color: str,
) -> tuple[float, float, float, float]:
    box = draw.textbbox((0, 0), text, font=font)
    x = center[0] - (box[0] + box[2]) / 2
    y = center[1] - (box[1] + box[3]) / 2
    draw.text((x, y), text, font=font, fill=color)
    return x + box[0], y + box[1], x + box[2], y + box[3]


def _small_caps(
    draw: ImageDraw.ImageDraw,
    text: str,
    center: tuple[float, float],
    font_path: Path,
    size: float,
    max_width: float,
    color: str,
    *,
    underline: bool = False,
) -> None:
    # Build small capitals with a shared baseline. Capitals in the input stay
    # full size, lower-case letters are rendered as smaller capital glyphs.
    if text.isupper():
        text = text.title()
    full = _font(font_path, size)
    small = _font(font_path, size * 0.76)
    glyphs = [(ch.upper(), small if ch.islower() else full) for ch in text]
    widths = [draw.textlength(ch, font=font) for ch, font in glyphs]
    width = sum(widths)
    if width > max_width:
        raise CoverDesignerError("Edition bzw. Arrangeur-Beschriftung ist zu lang für das feste Feld.")
    boxes = [draw.textbbox((0, 0), ch, font=font, anchor="ls") for ch, font in glyphs]
    top, bottom = min(b[1] for b in boxes), max(b[3] for b in boxes)
    baseline = center[1] - (top + bottom) / 2
    x = center[0] - width / 2
    for (ch, font), advance in zip(glyphs, widths, strict=True):
        draw.text((x, baseline), ch, font=font, fill=color, anchor="ls")
        x += advance
    if underline:
        y = baseline + bottom + max(1, size / 13)
        draw.line((center[0] - width / 2, y, center[0] + width / 2, y),
                  fill=color, width=max(1, round(size / 16)))


def render_cover(
    background: Image.Image,
    text: CoverText,
    fonts: dict[str, Path],
    layout: Layout,
) -> CoverDesign:
    """Render at the background's resolution; all geometry scales with height."""
    absent = missing_fonts(fonts)
    if absent:
        raise CoverDesignerError("Originalschrift fehlt: " + ", ".join(absent))
    if text.title_lines not in (1, 2):
        raise CoverDesignerError("Bitte ein- oder zweizeiligen Titel auswählen.")
    fields = (text.composer, text.title, text.title_second_line, text.arranger, text.edition)
    if any("\n" in field or "\r" in field for field in fields):
        raise CoverDesignerError("Jede Eingabezeile darf nur eine Textzeile enthalten.")
    # Supersample at least 2x relative to reference size for fractional positioning.
    factor = max(1, math.ceil(3000 / background.height))
    scale = background.height / REFERENCE_HEIGHT * factor
    overlay = Image.new("RGBA", (background.width * factor, background.height * factor))
    draw = ImageDraw.Draw(overlay)
    center_x = background.width * factor * (216.5 / REFERENCE_WIDTH if layout == "left" else 0.5)
    offset_y = 0 if layout == "left" else _CENTER_CARD_OFFSET

    def center(y: float) -> tuple[float, float]:
        return center_x, (y + offset_y) * scale

    def regular(value: str, y: float, size: float, label: str) -> None:
        if not value.strip():
            return
        font = _font(fonts["Book Antiqua"], size * scale)
        if draw.textlength(value.strip(), font=font) > 264 * scale:
            raise CoverDesignerError(f"{label} ist zu lang für das feste Schriftfeld.")
        _ink_center(draw, value.strip(), center(y), font, "#4b4b4b")

    regular(text.composer, 172.5, 16, "Komponist")
    lines = [text.title.strip()]
    if text.title_lines == 2:
        lines.append(text.title_second_line.strip())
    title_size = 40 if text.title_lines == 1 else 34
    title_font = _font(fonts["Deneane"], title_size * scale)
    for size in range(title_size, 21, -1):
        title_font = _font(fonts["Deneane"], size * scale)
        boxes = [draw.textbbox((0, 0), line, font=title_font) for line in lines]
        max_height = (46 if text.title_lines == 1 else 28) * scale
        if all(
            max(box[2] - box[0], draw.textlength(line, font=title_font)) <= 264 * scale
            and box[3] - box[1] <= max_height
            for line, box in zip(lines, boxes, strict=True)
        ):
            title_size = size
            break
    else:
        raise CoverDesignerError("Titel zu lang – bitte kürzen oder auf zwei Zeilen verteilen.")
    if text.title_lines == 1:
        _ink_center(draw, lines[0], center(214.5), title_font, "#000000")
    else:
        # The two smaller baselines occupy the original title area only.
        for line, y in zip(lines, (200.0, 230.0), strict=True):
            _ink_center(draw, line, center(y), title_font, "#000000")

    _small_caps(draw, "Arrangeur:", center(259), fonts["Book Antiqua"],
                13 * scale, 264 * scale, "#4b4b4b", underline=True)
    regular(text.arranger, 275.5, 14, "Arrangeur")

    # The reference bar is 192 x 20 px. Left templates already contain it;
    # drawing black within the same coordinates keeps the bar fixed; centered
    # templates get exactly the same bar size, not a width based on edition text.
    bar_center = center_x + (2.5 * scale if layout == "left" else 0)
    top = (289 + offset_y) * scale
    draw.rectangle(
        (bar_center - BAR_WIDTH * scale / 2, top,
         bar_center + BAR_WIDTH * scale / 2 - 1, top + BAR_HEIGHT * scale - 1),
        fill="black",
    )
    if text.edition.strip():
        _small_caps(draw, text.edition.strip(), (bar_center, top + BAR_HEIGHT * scale / 2),
                    fonts["Book Antiqua"], 13 * scale, (BAR_WIDTH - 12) * scale, "white")
    image = background.convert("RGBA")
    image.alpha_composite(overlay.resize(background.size, Image.Resampling.LANCZOS))
    return CoverDesign(image.convert("RGB"), title_size)


def suggested_cover_name(text: CoverText) -> str:
    title = " ".join([text.title.strip(), text.title_second_line.strip() if text.title_lines == 2 else ""]).strip()
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).rstrip(" .")
    return f"{clean or 'Cover'}_cover.jpg"
