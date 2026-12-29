"""Draw and verify each half of a packing sheet before publication."""
from __future__ import annotations

from datetime import datetime
from itertools import chain
from typing import TYPE_CHECKING
from collections.abc import Callable
from xw_office.services.plc.packing_positions import check_positions, check_unused

import fitz  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from xw_office.services.plc.packing_list import PackingListContext


def verify(data: bytes, sections: list[tuple[PackingListContext, int, int, list[tuple[str, str]]]], reissue_of: int | None) -> None:
    with fitz.open(stream=data, filetype="pdf") as document:
        for index, (context, number, count, rows) in enumerate(sections):
            page = document[index // 2]
            width = page.rect.width / 2
            left = index % 2 * width
            clip = fitz.Rect(left, 0, left + width, page.rect.height)
            check_positions(page, clip, rows, reissue_of)
            lines = page.get_text(clip=clip).splitlines()
            _check_text(lines, (context, number, count, rows), reissue_of)
        check_unused(document, len(sections))


def _check_text(lines: list[str], section: tuple[PackingListContext, int, int, list[tuple[str, str]]],
                reissue_of: int | None) -> None:
    context, number, count, rows = section
    expected = ["PACKLISTE", f"PAKET {context.package_number} VON {context.package_count}    ·    Blatt {number} von {count}",
                *_header(context), "Menge", "Inhalt"]
    expected.extend(filter(None, chain.from_iterable(rows)))
    if reissue_of is not None:
        expected.append(_notice(reissue_of))
    if lines[:-1] != expected or not lines[-1].startswith("XeisWorks · erstellt "):
        raise ValueError(f"Paket {context.package_number} · Blatt {number}: Druckbereich unvollständig")


def draw_slip(
    page: fitz.Page, x: float, section: tuple[PackingListContext, int, int, list[tuple[str, str]]],
    reissue_of: int | None,
) -> None:
    context, number, count, rows = section

    def draw(left: float, top: float, width: float, value: str, size: float = 8, bold: bool = False) -> None:
        font = "hebo" if bold else "helv"
        if fitz.get_text_length(value, fontname=font, fontsize=size) > width:
            raise ValueError(f"Packliste: Text zu breit ({value})")
        if page.insert_text((x + left, top + size), value, fontsize=size, fontname=font) != 1:
            raise ValueError(f"Packliste: Text passt nicht in den Druckbereich ({value})")

    draw(15, 14, 260, "PACKLISTE", 14, True)
    draw(15, 38, 260, f"PAKET {context.package_number} VON {context.package_count}    ·    Blatt {number} von {count}", 12, True)
    for index, value in enumerate(_header(context)):
        draw(15, 62 + index * 13, 266, value)
    draw(15, 110, 44, "Menge", bold=True)
    draw(62, 110, 220, "Inhalt", bold=True)
    for index, (quantity, content) in enumerate(rows):
        top = 126 + index * 12
        if quantity:
            draw(15, top, 44, quantity, bold=True)
        draw(62, top, 220, content)
    _footer(draw, reissue_of)


def _footer(draw: Callable[..., None], reissue_of: int | None) -> None:
    if reissue_of is not None:
        draw(15, 393, 260, _notice(reissue_of), 8, True)
    draw(15, 406, 260, f"XeisWorks · erstellt {datetime.now():%d.%m.%Y}", 7)


def _header(context: PackingListContext) -> tuple[str, str, str]:
    weight = f"{context.weight_kg:.2f} kg" if context.weight_kg else "Gewicht nicht erfasst"
    return context.reference, context.invoice_number, weight


def _notice(version: int) -> str:
    return f"NEUAUSGABE · aus Packliste V{version} · kein Original"
