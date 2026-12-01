"""Central sevDesk web links used by finance and document views."""
from __future__ import annotations

from urllib.parse import quote


def sevdesk_document_url(base_url: str, resource_type: str, external_id: str) -> str:
    """Return the sevDesk expense document link used by the expense collector."""
    return f"{_web_base(base_url)}/ex/detail/id/{quote(str(external_id).strip(), safe='')}"


def sevdesk_invoice_url(base_url: str, invoice_id: str, *, edit: bool = False) -> str:
    """Return the sales invoice route, with direct editing for a draft."""
    action = "edit" if edit else "detail"
    return f"{_web_base(base_url)}/fi/{action}/type/RE/id/{quote(str(invoice_id).strip(), safe='')}"


def _web_base(base_url: str) -> str:
    base = (base_url or "https://my.sevdesk.de/api/v1").strip().rstrip("/")
    return base.removesuffix("/api/v1")
