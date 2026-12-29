"""Compact PLC packing lists: two portrait A6 slips on one landscape A5 label."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
from collections.abc import Iterator
from functools import lru_cache
import fitz  # type: ignore[import-untyped]


@dataclass(frozen=True)
class PackingListItem:
    """One physical product assigned to exactly one parcel."""

    quantity: int
    name: str
    sku: str = ""
    display_quantity: str = ""
    source: str = ""
    order_id: str = ""
    line_id: str = ""
    ordered: int = 0
    base: int = 0
    bonus: int = 0
    release_id: str = ""


@dataclass(frozen=True)
class PackingListContext:
    """Customer-neutral package-content slip printed inside a parcel."""

    reference: str
    invoice_number: str
    customer_name: str
    package_number: int
    package_count: int
    weight_kg: float | None
    items: tuple[PackingListItem, ...]


class PackingListService:
    """Render paired A6 portrait packing lists onto landscape A5 PDF pages."""

    def generate_pdf(self, contexts: tuple[PackingListContext, ...], *, output_dir: Path) -> Path:
        if not contexts:
            raise ValueError("Mindestens eine Packliste wird benötigt")
        output_dir.mkdir(parents=True, exist_ok=True)
        reference = self._safe_part(contexts[0].reference, "unbekannte-bestellung")
        invoice = self._safe_part(contexts[0].invoice_number, "unbekannte-rechnung")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        target = output_dir / f"{reference} - {invoice} - Packlisten - {stamp}.pdf"
        width, height = reversed(fitz.paper_size("a5"))
        with fitz.open() as document:
            for index, slip in enumerate(self._sections(contexts)):
                if index % 2 == 0:
                    page = document.new_page(width=width, height=height)
                    page.draw_line((width / 2, 7), (width / 2, height - 7), dashes="[2 2] 0")
                self._draw_slip(page, index % 2 * width / 2, slip)
            document.set_metadata({"title": "XeisWorks Packlisten", "producer": "XW-Office PLC PackingList"})
            data = document.tobytes()
        with target.open("xb") as handle:
            handle.write(data)
        return target

    @staticmethod
    @lru_cache(maxsize=512)
    def _char_width(char: str) -> float:
        font = fitz.Font("helv")
        if not font.has_glyph(ord(char)):
            raise ValueError(f"Zeichen kann nicht gedruckt werden: {char}")
        return float(font.text_length(char, fontsize=8))

    @classmethod
    def _wrap(cls, value: str, width: float) -> Iterator[str]:
        for paragraph in value.splitlines():
            line = ""
            used = 0.0
            for char in paragraph:
                size = cls._char_width(char)
                if used + size > width:
                    yield line
                    line = ""
                    used = 0.0
                used += size
                line += char
            if line:
                yield line

    @classmethod
    def _sections(cls, contexts: tuple[PackingListContext, ...]) -> Iterator[
        tuple[PackingListContext, int, int, list[tuple[str, str]]]
    ]:
        for context in contexts:
            rows: list[tuple[str, str]] = []
            for item in context.items:
                quantity = item.display_quantity or str(item.quantity)
                lines = list(cls._wrap(f"{item.name} · {item.sku}" if item.sku else item.name, 216))
                if not lines or item.quantity <= 0:
                    raise ValueError("Ungültige Packlistenposition")
                rows.extend((quantity if i == 0 else "", line) for i, line in enumerate(lines))
            if not rows:
                raise ValueError("Leeres Paket")
            count = (len(rows) + 22) // 23
            for index in range(count):
                yield context, index + 1, count, rows[index * 23:(index + 1) * 23]

    @staticmethod
    def _draw_slip(
        page: fitz.Page, x: float, section: tuple[PackingListContext, int, int, list[tuple[str, str]]],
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
        weight = f"{context.weight_kg:.2f} kg" if context.weight_kg else "Gewicht nicht erfasst"
        for index, value in enumerate((context.reference, context.invoice_number, weight)):
            draw(15, 62 + index * 13, 266, value)
        draw(15, 110, 44, "Menge", bold=True)
        draw(62, 110, 220, "Inhalt", bold=True)
        for index, (quantity, content) in enumerate(rows):
            top = 126 + index * 12
            if quantity:
                draw(15, top, 44, quantity, bold=True)
            draw(62, top, 220, content)
        draw(15, 406, 260, f"XeisWorks · erstellt {datetime.now():%d.%m.%Y}", 7)

    @staticmethod
    def _safe_part(value: object, fallback: str) -> str:
        text = str(value or "").strip()
        text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", text)
        text = re.sub(r"\s+", " ", text).strip(" .-")
        return (text or fallback)[:100]
