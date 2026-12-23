"""Read the verified, immutable recipient of an EDU invoice from the bridge."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from xw_office.services.secrets.service import SecretService

_EMAIL = re.compile(r"[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+")


@dataclass(frozen=True)
class EduInvoiceRoute:
    to: str
    cc: str
    target: str
    payment_mode: str


class EduInvoiceClient:
    def __init__(self, secrets: SecretService, *, transport: httpx.BaseTransport | None = None):
        self._secrets = secrets
        self._transport = transport

    def invoice_route(self, invoice_id: str) -> EduInvoiceRoute:
        if re.fullmatch(r"\d{1,30}", invoice_id) is None:
            raise RuntimeError("Die EDU-Rechnung hat keine gültige Beleg-ID.")
        base = str(self._secrets.get_secret("EDU_INVOICE_BRIDGE_ORIGIN") or "").rstrip("/")
        parts = urlsplit(base)
        key = str(self._secrets.get_secret("EDU_INVOICE_READ_SECRET") or "")
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.query or parts.fragment or len(key) < 32:
            raise RuntimeError("Der bestätigte EDU-Rechnungsempfänger ist nicht eingerichtet.")
        try:
            with httpx.Client(transport=self._transport, timeout=12) as client:
                response = client.get(
                    base + f"/api/v1/edu-invoice-routing/{invoice_id}", headers={"x-api-key": key}
                )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError):
            raise RuntimeError("Der bestätigte EDU-Rechnungsempfänger ist derzeit nicht verfügbar.") from None
        if not isinstance(data, dict):
            raise RuntimeError("Die EDU-Rechnung enthält ungültige Versanddaten.")
        to = str(data.get("to") or "")
        cc = str(data.get("cc") or "")
        target = str(data.get("target") or "")
        payment_mode = data.get("paymentMode", "online" if target == "private" else "offline")
        if (
            not _EMAIL.fullmatch(to)
            or (cc and not _EMAIL.fullmatch(cc))
            or target not in {"school", "private"}
            or payment_mode not in ("online", "offline")
        ):
            raise RuntimeError("Die EDU-Rechnung enthält ungültige Versanddaten.")
        return EduInvoiceRoute(to=to, cc=cc, target=target, payment_mode=payment_mode)
