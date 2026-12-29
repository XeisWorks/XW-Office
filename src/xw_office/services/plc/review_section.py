"""Read the exact PDF bytes that the operator is about to confirm."""
from hashlib import sha256
from pathlib import Path
import re

import fitz  # type: ignore[import-untyped]


def read_section(path: Path, checksum: str, page_number: int, half: int) -> list[str]:
    if half not in (1, 2):
        raise ValueError("Dokumenthälfte ungültig")
    data = path.read_bytes()
    if sha256(data).hexdigest() != checksum:
        raise ValueError("Datei geändert · Belege neu laden")
    return _extract_half(data, page_number, half)


def _extract_half(data: bytes, page_number: int, half: int) -> list[str]:
    with fitz.open(stream=data, filetype="pdf") as pdf:
        if not 1 <= page_number <= len(pdf):
            raise ValueError("Seite fehlt")
        page = pdf[page_number - 1]
        width = page.rect.width / 2
        box = fitz.Rect((half - 1) * width, 0, half * width, page.rect.height)
        text: str = page.get_text(clip=box)
        lines = text.strip().splitlines()
    if not lines:
        raise ValueError("Leerer Dokumentabschnitt")
    return lines


def check_parcel(lines: list[str], parcel: int) -> None:
    # Only the heading can establish a package number. A title may itself contain “Paket”.
    heading = " ".join(lines[:2])
    number = re.match(r"^(?:Packliste\s+)?Paket\s+(\d+)\b", heading, re.IGNORECASE)
    if not number:
        raise ValueError("Paketnummer im Dokumentabschnitt nicht eindeutig")
    if int(number.group(1)) != parcel:
        raise ValueError(f"Dokumentabschnitt zeigt Paket {number.group(1)} statt Paket {parcel}")


def content_lines(lines: list[str]) -> list[str]:
    """Ignore only renderer footers. Retain the complete article and quantity text."""
    result = list(lines)
    if result[-1].startswith("XeisWorks · erstellt "):
        result.pop()
    if result and re.fullmatch(r"NEUAUSGABE · aus Packliste V\d+ · kein Original", result[-1]):
        result.pop()
    return result
