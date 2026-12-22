"""Conservative extraction of explicitly labeled invoice dates from text PDFs."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import re

from pypdf import PdfReader
from xw_office.services.invoice_collection.domain import DocumentType


_DATE = r"(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{4})"
_LABELED_DATE = re.compile(
    rf"(?:rechnungsdatum|datum\s+der\s+rechnung|rechnung\s+vom|"
    rf"invoice\s+date|date\s+of\s+invoice|issued\s+on|gutschrift(?:s)?datum|"
    rf"credit\s+(?:note|memo)\s+date)\s*[:#-]?\s*{_DATE}",
    re.IGNORECASE,
)
_LABELED_NUMBER = re.compile(
    r"(?im)(?:rechnungs(?:nummer|\s*[-.]?\s*nr\.?)|rechnung\s+nr\.?|"
    r"gutschrift(?:s)?(?:nummer|\s*[-.]?\s*nr\.?)|"
    r"invoice\s+(?:number|no\.?)|credit\s+(?:note|memo)\s+(?:number|no\.?))"
    r"\s*[:#]?\s*([A-Z0-9][A-Z0-9._/-]*[A-Z0-9])\b"
)


def extract_invoice_date_from_text(text: str) -> date | None:
    """Return a date only when exactly one explicit invoice-date label is found."""
    found: set[date] = set()
    for match in _LABELED_DATE.finditer(text):
        parsed = _parse_date(match.group(1))
        if parsed is not None:
            found.add(parsed)
    return next(iter(found)) if len(found) == 1 else None


def extract_invoice_date_from_pdf(path: Path, *, max_pages: int = 3) -> date | None:
    """Inspect only the first few text pages; OCR and heuristic unlabeled dates are excluded."""
    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            return None
        text = "\n".join(page.extract_text() or "" for page in reader.pages[:max_pages])
    except Exception:  # noqa: BLE001 - unreadable metadata stays unknown and requires review
        return None
    return extract_invoice_date_from_text(text)


def extract_invoice_type_from_pdf(path: Path) -> DocumentType:
    """Recognize explicit document titles in a mixed invoice/credit export."""
    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            return DocumentType.UNKNOWN
        text = reader.pages[0].extract_text() or ""
    except Exception:  # noqa: BLE001 - ambiguous types are reviewed manually
        return DocumentType.UNKNOWN
    credit = re.search(
        r"(?im)^\s*(?:gutschrift|rechnungskorrektur|credit\s+(?:note|memo))\s*$", text
    )
    invoice = re.search(
        r"(?im)^\s*(?:rechnung|umsatzsteuerrechnung|invoice|tax\s+invoice)\s*$", text
    )
    if bool(credit) == bool(invoice):
        return DocumentType.UNKNOWN
    return DocumentType.CREDIT_NOTE if credit else DocumentType.EXPENSE_INVOICE


def extract_invoice_number_from_pdf(path: Path) -> str | None:
    """Only reuse a provider identity if the PDF explicitly names the invoice number."""
    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            return None
        text = reader.pages[0].extract_text() or ""
    except Exception:  # noqa: BLE001 - uncertain identity requires a report download
        return None
    numbers = {match.group(1).casefold() for match in _LABELED_NUMBER.finditer(text)}
    return next(iter(numbers)) if len(numbers) == 1 else None


def _parse_date(value: str) -> date | None:
    formats = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y")
    for date_format in formats:
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            continue
    return None
