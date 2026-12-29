"""Compact PLC packing lists: two portrait A6 slips on one landscape A5 label."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
from collections.abc import Iterator
from functools import lru_cache
from xw_office.services.plc import packing_pdf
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

    def generate_pdf(self, contexts: tuple[PackingListContext, ...], *, output_dir: Path, reissue_of: int | None = None) -> Path:
        if not contexts:
            raise ValueError("Mindestens eine Packliste wird benötigt")
        output_dir.mkdir(parents=True, exist_ok=True)
        reference = self._safe_part(contexts[0].reference, "unbekannte-bestellung")
        invoice = self._safe_part(contexts[0].invoice_number, "unbekannte-rechnung")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        kind = "Neuausgabe" if reissue_of is not None else "Packlisten"
        target = output_dir / f"{reference} - {invoice} - {kind} - {stamp}.pdf"
        width, height = reversed(fitz.paper_size("a5"))
        sections = list(self._sections(contexts))
        with fitz.open() as document:
            for index, slip in enumerate(sections):
                if index % 2 == 0:
                    page = document.new_page(width=width, height=height)
                    page.draw_line((width / 2, 7), (width / 2, height - 7), dashes="[2 2] 0")
                packing_pdf.draw_slip(page, index % 2 * width / 2, slip, reissue_of)
            document.set_metadata({"title": "XeisWorks Packlisten", "producer": "XW-Office PLC PackingList"})
            data = document.tobytes()
        packing_pdf.verify(data, sections, reissue_of)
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
            yield from cls._wrap_line(paragraph, width)

    @classmethod
    def _wrap_line(cls, paragraph: str, width: float) -> Iterator[str]:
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
            blocks = cls._blocks(context)
            for index, rows in enumerate(blocks, 1):
                yield context, index, len(blocks), rows

    @classmethod
    def _blocks(cls, context: PackingListContext) -> list[list[tuple[str, str]]]:
        blocks: list[list[tuple[str, str]]] = []
        current: list[tuple[str, str]] = []
        for item in context.items:
            rows = cls._position(item)
            if len(current) + len(rows) > 23:
                blocks.append(current)
                current = []
            chunks = [rows[offset:offset + 23] for offset in range(0, len(rows), 23)]
            blocks.extend(chunks[:-1])
            current.extend(chunks[-1])
        if not current:
            raise ValueError("Leeres Paket")
        blocks.append(current)
        return list(filter(None, blocks))

    @classmethod
    def _position(cls, item: PackingListItem) -> list[tuple[str, str]]:
        quantity = item.display_quantity or str(item.quantity)
        lines = list(cls._wrap(f"{item.name} · {item.sku}" if item.sku else item.name, 216))
        if not lines or item.quantity <= 0:
            raise ValueError("Ungültige Packlistenposition")
        rows = [("Forts." if index % 23 == 0 else "", line) for index, line in enumerate(lines)]
        rows[0] = (quantity, lines[0])
        return rows

    @staticmethod
    def _safe_part(value: object, fallback: str) -> str:
        text = str(value or "").strip()
        text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", text)
        text = re.sub(r"\s+", " ", text).strip(" .-")
        return (text or fallback)[:100]
