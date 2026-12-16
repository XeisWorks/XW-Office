"""Prepare PLC customs documents for the calibrated A5 label printer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import os
from pathlib import Path
import tempfile

import fitz  # type: ignore[import-untyped]

from xw_office.core.app_paths import local_app_data_dir


MM_TO_PT = 72.0 / 25.4
A5_WIDTH_MM = 148.0
A5_HEIGHT_MM = 210.0
BROTHER_UNPRINTABLE_MARGIN_MM = 4.23

# TEST AF: the previously preferred TEST-N geometry, proportionally reduced
# until it sits entirely inside the imageable area reported by the Brother
# HL-L5100DN driver. Windows-driver and application scaling both remain 100%.
AF_CONTENT_WIDTH_MM = A5_WIDTH_MM - (2 * BROTHER_UNPRINTABLE_MARGIN_MM)
AF_CONTENT_HEIGHT_MM = AF_CONTENT_WIDTH_MM * (206.0 / 144.0)
AF_TARGET_RECT = fitz.Rect(
    BROTHER_UNPRINTABLE_MARGIN_MM * MM_TO_PT,
    BROTHER_UNPRINTABLE_MARGIN_MM * MM_TO_PT,
    (BROTHER_UNPRINTABLE_MARGIN_MM + AF_CONTENT_WIDTH_MM) * MM_TO_PT,
    (BROTHER_UNPRINTABLE_MARGIN_MM + AF_CONTENT_HEIGHT_MM) * MM_TO_PT,
)

_A5_PAGE_RECT = fitz.Rect(0, 0, A5_WIDTH_MM * MM_TO_PT, A5_HEIGHT_MM * MM_TO_PT)
_PRINT_READY_MARKER = "XW-PLC-CUSTOMS-A5-AF"
_SIGNATURE_LABEL = "Datum + Unterschrift des Absenders"
_ABANDON_LABEL = "Als preisgegeben behandeln"


class PlcCustomsDocumentError(ValueError):
    """Raised when a PLC customs PDF cannot be prepared safely."""


@dataclass(frozen=True)
class PlcCustomsPrintDetails:
    signed_on: date
    treat_as_abandoned: bool
    signature_png: bytes | None = field(default=None, repr=False)


def customs_signature_path() -> Path:
    return local_app_data_dir() / "plc" / "holl_sign.png"


def load_customs_signature() -> bytes | None:
    try:
        png = customs_signature_path().read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PlcCustomsDocumentError("Die lokale CN23-Unterschrift kann nicht gelesen werden.") from exc

    try:
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("PNG header missing")
        fitz.Pixmap(png)
    except Exception as exc:  # noqa: BLE001 - PyMuPDF exposes several image parser exceptions.
        raise PlcCustomsDocumentError("Die lokale CN23-Unterschrift ist keine gültige PNG-Datei.") from exc
    return png


def build_customs_a5_print_pdf(pdf_bytes: bytes, *, details: PlcCustomsPrintDetails | None = None) -> bytes:
    """Return an A5/portrait print derivative using the calibrated AF layout.

    The original PLC PDF remains authoritative and must be archived separately.
    Every source page becomes one A5 page, so multi-page customs responses remain
    complete. A PLC-native A5 page is copied without the A4 content crop.
    """
    raw = bytes(pdf_bytes)
    if not raw.startswith(b"%PDF-"):
        raise PlcCustomsDocumentError("PLC-Zollformular ist kein gültiges PDF")

    try:
        source = fitz.open(stream=raw, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - PyMuPDF exposes several parser exceptions.
        raise PlcCustomsDocumentError(f"PLC-Zollformular kann nicht geöffnet werden: {exc}") from exc
    output = fitz.open()
    try:
        if source.page_count < 1:
            raise PlcCustomsDocumentError("PLC-Zollformular enthält keine Seite")
        if source.needs_pass:
            raise PlcCustomsDocumentError("PLC-Zollformular ist kennwortgeschützt")

        completed_pages = 0
        for source_page in source:
            content = _visible_content_bbox(source_page)
            if details is not None and _complete_cn23_page(source_page, details):
                completed_pages += 1
            target_page = output.new_page(width=_A5_PAGE_RECT.width, height=_A5_PAGE_RECT.height)
            if _is_a5_portrait(source_page.rect):
                target_page.show_pdf_page(
                    target_page.rect,
                    source,
                    source_page.number,
                    keep_proportion=False,
                    overlay=True,
                )
                continue

            rotation = 90 if content.width >= content.height else 0
            target_page.show_pdf_page(
                AF_TARGET_RECT,
                source,
                source_page.number,
                clip=content,
                rotate=rotation,
                keep_proportion=False,
                overlay=True,
            )

        if details is not None and completed_pages == 0:
            raise PlcCustomsDocumentError("Die Felder für Datum, Unterschrift und Unzustellbarkeit wurden im PLC-Formular nicht gefunden.")

        output.set_metadata(
            {
                "title": "PLC Zollformular – A5 Druckfassung",
                "subject": "Kalibrierte Druckfassung; PLC-Original separat archiviert",
                "producer": _PRINT_READY_MARKER,
                "keywords": _PRINT_READY_MARKER,
            }
        )
        prepared = bytes(output.tobytes(garbage=4, deflate=True))
    except PlcCustomsDocumentError:
        raise
    except Exception as exc:  # noqa: BLE001 - preserve a user-facing recovery error.
        raise PlcCustomsDocumentError(f"A5-Druckfassung konnte nicht erstellt werden: {exc}") from exc
    finally:
        output.close()
        source.close()

    if not prepared.startswith(b"%PDF-"):
        raise PlcCustomsDocumentError("A5-Druckfassung ist kein gültiges PDF")
    return prepared


def customs_a5_print_path(source_path: str | Path) -> Path:
    """Return the persistent print-ready sibling path for one PLC original."""
    source = Path(source_path).expanduser().resolve()
    if source.parent.name.casefold() == "print_ready":
        return source
    return source.parent / "print_ready" / f"{source.stem} - A5.pdf"


def ensure_customs_a5_print_file(
    source_path: str | Path, *, details: PlcCustomsPrintDetails | None = None
) -> Path:
    """Create or refresh the persistent A5 derivative for an archived PDF."""
    source = Path(source_path).expanduser().resolve()
    if not source.is_file():
        raise PlcCustomsDocumentError(f"Archiviertes PLC-Zollformular fehlt: {source}")
    if _is_print_ready_file(source):
        return source

    target = customs_a5_print_path(source)
    if details is None and target.is_file() and target.stat().st_mtime_ns >= source.stat().st_mtime_ns and _is_print_ready_file(target):
        return target

    prepared = build_customs_a5_print_pdf(source.read_bytes(), details=details)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".tmp") as handle:
        handle.write(prepared)
        temp_path = Path(handle.name)
    try:
        os.replace(temp_path, target)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    return target


def _complete_cn23_page(page: fitz.Page, details: PlcCustomsPrintDetails) -> bool:
    signature_labels = page.search_for(_SIGNATURE_LABEL, quads=True)
    abandon_labels = page.search_for(_ABANDON_LABEL, quads=True)
    if not signature_labels and not abandon_labels:
        return False  # A continuation page has no declaration fields.
    if len(signature_labels) != 1 or len(abandon_labels) != 1:
        raise PlcCustomsDocumentError("Die Felder für die Ergänzung des PLC-Formulars sind nicht eindeutig.")

    title = signature_labels[0].rect
    abandon = abandon_labels[0].rect
    english_title = page.search_for("Date and sender's signature")
    if (
        signature_labels[0].ul.y != signature_labels[0].ur.y
        or signature_labels[0].ul.x >= signature_labels[0].ur.x
        or page.rotation != 0
        or len(english_title) != 1
        or abs(english_title[0].x0 - title.x0) > 1
        or not 23 <= abandon.y0 - title.y0 <= 27
        or not 153 <= abandon.x0 - title.x0 <= 159
    ):
        raise PlcCustomsDocumentError("Das Layout der CN23-Erklärung hat sich geändert. Bitte das archivierte PLC-Original prüfen.")

    # PLC draws both choices with the same empty-square image. Locate the lower
    # choice by its caption and avoid marking a different box or a filled form.
    boxes = []
    for info in page.get_image_info(hashes=True):
        rect = fitz.Rect(info["bbox"])
        if 2 <= abandon.x0 - rect.x1 <= 7 and 7 <= rect.width <= 10 and 7 <= rect.height <= 10:
            boxes.append((rect, info["digest"]))
    abandon_boxes = [(rect, digest) for rect, digest in boxes if abs(rect.y0 - abandon.y0) <= 2]
    return_boxes = [(rect, digest) for rect, digest in boxes if 14 <= abandon.y0 - rect.y0 <= 19]
    if len(abandon_boxes) != 1 or len(return_boxes) != 1 or abandon_boxes[0][1] != return_boxes[0][1]:
        raise PlcCustomsDocumentError("Die beiden CN23-Kästchen bei Unzustellbarkeit sind nicht eindeutig leer.")

    # Work in the source page's reading direction. The existing A5 conversion
    # rotates the date, signature, and checkbox together with the form.
    field_top = english_title[0].y1
    writing_area = fitz.Rect(title.x0, field_top + 2, abandon.x0 - 20, field_top + 28)
    if not page.rect.contains(writing_area) or page.get_textbox(writing_area).strip():
        raise PlcCustomsDocumentError("Das Unterschriftsfeld im PLC-Formular ist nicht frei.")
    page.insert_text((title.x0 + 2, field_top + 17), details.signed_on.strftime("%d.%m.%Y"), fontsize=9)
    if details.signature_png is not None:
        signature_area = fitz.Rect(writing_area.x0 + 54, writing_area.y0, writing_area.x1, writing_area.y1)
        page.insert_image(signature_area, stream=details.signature_png)

    if details.treat_as_abandoned:
        box = abandon_boxes[0][0]
        page.draw_polyline(
            [
                (box.x0 + 1.6, box.y0 + 4.1),
                (box.x0 + 3.4, box.y0 + 6.1),
                (box.x1 - 1.3, box.y0 + 1.8),
            ],
            color=(0, 0, 0),
            width=1.1,
        )
    return True


def _visible_content_bbox(page: fitz.Page) -> fitz.Rect:
    content = fitz.Rect()
    for kind, coordinates in page.get_bboxlog():
        if not (str(kind).startswith("fill-") or str(kind).startswith("stroke-")):
            continue
        candidate = fitz.Rect(coordinates) & page.rect
        if candidate.is_empty or candidate.is_infinite:
            continue
        content |= candidate
    return content if not content.is_empty else page.rect


def _is_a5_portrait(rect: fitz.Rect) -> bool:
    width_mm = rect.width / MM_TO_PT
    height_mm = rect.height / MM_TO_PT
    return bool(abs(width_mm - A5_WIDTH_MM) <= 1.0 and abs(height_mm - A5_HEIGHT_MM) <= 1.0)


def _is_print_ready_file(path: Path) -> bool:
    try:
        document = fitz.open(path)
        try:
            if document.page_count < 1:
                return False
            metadata = document.metadata or {}
            marker = " ".join(str(metadata.get(key) or "") for key in ("producer", "keywords"))
            return _PRINT_READY_MARKER in marker and all(_is_a5_portrait(page.rect) for page in document)
        finally:
            document.close()
    except Exception:  # noqa: BLE001 - invalid legacy files must be regenerated.
        return False
