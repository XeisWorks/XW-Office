"""Check the rendered text against the A6 print grid before writing a PDF."""
from collections.abc import Iterator
from typing import Any

import fitz  # type: ignore[import-untyped]


def _origins(rows: list[tuple[str, str]], reissue_of: int | None) -> Iterator[tuple[int, int]]:
    yield 15, 28
    yield 15, 50
    for index in range(3):
        yield 15, 70 + index * 13
    yield 15, 118
    yield 62, 118
    for index, (quantity, _) in enumerate(rows):
        if quantity:
            yield 15, 134 + index * 12
        yield 62, 134 + index * 12
    if reissue_of is not None:
        yield 15, 401
    yield 15, 413


def check_positions(page: fitz.Page, clip: fitz.Rect, rows: list[tuple[str, str]], reissue_of: int | None) -> None:
    spans = list(_spans(page, clip))
    actual = [(round(span["origin"][0] - clip.x0), round(span["origin"][1])) for span in spans]
    if actual != list(_origins(rows, reissue_of)):
        raise ValueError("Packliste: Text im Druckbereich falsch platziert")
    if any(not clip.contains(fitz.Rect(span["bbox"])) for span in spans):
        raise ValueError("Packliste: Text außerhalb des Druckbereichs")


def _spans(page: fitz.Page, clip: fitz.Rect) -> Iterator[dict[str, Any]]:
    for block in page.get_text("dict", clip=clip)["blocks"]:
        for line in block.get("lines", []):
            yield from line["spans"]


def check_unused(document: fitz.Document, count: int) -> None:
    if count % 2:
        last = document[-1]
        unused = fitz.Rect(last.rect.width / 2, 0, last.rect.width, last.rect.height)
        if last.get_text(clip=unused).strip():
            raise ValueError("Packliste: Text im ungenutzten Druckbereich")
