"""First-order PDF retrieval via the official Amazon Business EU Document API."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import gzip
from io import BytesIO
import json
import re
import time
from urllib.parse import quote, urlsplit
from zipfile import BadZipFile, ZipFile
from zlib import error as DecompressionError

import httpx

from xw_office.services.invoice_collection.connectors.manual_import import ManualImportConnector
from xw_office.services.invoice_collection.errors import (
    DocumentValidationError,
    InvoiceCollectionError,
    InvoiceErrorCode,
)

AMAZON_LWA_KEYS = (
    "AMAZON_BUSINESS_LWA_CLIENT_ID",
    "AMAZON_BUSINESS_LWA_CLIENT_SECRET",
    "AMAZON_BUSINESS_LWA_REFRESH_TOKEN",
)
_API = "https://eu.business-api.amazon.com/reports/2021-09-30"
_LWA = "https://api.amazon.com/auth/o2/token"
_DE_MARKETPLACE = "A1PA6795UKMFR9"
_DOCUMENT_HOST = "d34o8swod1owfl.cloudfront.net"
_MAX_REPORT_BYTES = 64 * 1024 * 1024
_MAX_JSON_BYTES = 256 * 1024


class AmazonReportImport(ManualImportConnector):
    """Run a downloaded ZIP through the same PDF processing as the portal export."""

    route_key = "invoices_api"


class AmazonDocumentsClient:
    def __init__(
        self,
        client: httpx.Client,
        environment: Mapping[str, str],
        *,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._pause = pause
        missing = [key for key in AMAZON_LWA_KEYS if not environment.get(key, "").strip()]
        if missing:
            raise InvoiceCollectionError(
                InvoiceErrorCode.CONFIGURATION_ERROR,
                "Amazon-API-Zugang fehlt: " + ", ".join(missing),
            )
        self._grant = {
            "grant_type": "refresh_token",
            **{
                field: environment[key].strip()
                for field, key in zip(("client_id", "client_secret", "refresh_token"), AMAZON_LWA_KEYS)
            },
        }
        self._document_host = environment.get(
            "AMAZON_BUSINESS_DOCUMENT_HOST", _DOCUMENT_HOST
        ).strip().casefold()
        if not re.fullmatch(r"[a-z0-9]+\.cloudfront\.net", self._document_host):
            raise InvoiceCollectionError(
                InvoiceErrorCode.CONFIGURATION_ERROR,
                "Amazon-Downloadhost muss eine konkrete CloudFront-Adresse sein",
            )

    def invoice_archive(self, order_id: str, *, credits: bool = False) -> tuple[str, ZipFile]:
        token = _required_string(self._json("POST", _LWA, data=self._grant), "access_token")
        report = self._api(
            token,
            "POST",
            "reports",
            body={
                "reportType": "GET_AB_INVOICE_PDF",
                "marketplaceIds": [_DE_MARKETPLACE],
                "reportOptions": {
                    "orderId": order_id,
                    "documentType": "Credits" if credits else "Invoice",
                },
            },
        )
        report_id = _required_string(report, "reportId")
        document_id = self._await_report(token, quote(report_id, safe=""))
        spec = self._api(token, "GET", f"documents/{quote(document_id, safe='')}")
        return report_id, self._download_archive(spec)

    def _api(
        self, token: str, method: str, path: str, *, body: dict[str, object] | None = None
    ) -> dict[str, object]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "XW-Office/0.1 (Language=Python)",
            "x-amz-access-token": token,
            "x-amz-date": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        }
        return self._json(method, f"{_API}/{path}", headers=headers, body=body)

    def _await_report(self, token: str, report_id: str) -> str:
        for attempt in range(24):
            if attempt:
                self._pause(5)
            report = self._api(token, "GET", f"reports/{report_id}")
            status = report.get("processingStatus")
            if status == "DONE":
                return _required_string(report, "reportDocumentId")
            if status == "CANCELLED":
                raise DocumentValidationError("Amazon hat für diese Dokumentauswahl keinen Bericht geliefert")
            if status not in ("IN_QUEUE", "IN_PROGRESS"):
                raise InvoiceCollectionError(InvoiceErrorCode.PROVIDER_CHANGED, "Amazon-Bericht fehlgeschlagen")
        raise InvoiceCollectionError(InvoiceErrorCode.TRANSIENT_NETWORK, "Amazon-Bericht ist noch in Arbeit")

    def _download_archive(self, spec: dict[str, object]) -> ZipFile:
        url = _required_string(spec, "url")
        try:
            parsed = urlsplit(url)
        except ValueError:
            raise InvoiceCollectionError(InvoiceErrorCode.POLICY_BLOCKED, "Ungültiges Amazon-Downloadziel") from None
        if parsed.scheme != "https" or parsed.netloc.casefold() != self._document_host:
            raise InvoiceCollectionError(InvoiceErrorCode.POLICY_BLOCKED, "Amazon-Downloadhost ist nicht freigegeben")
        archive_bytes = self._request("GET", url, limit=_MAX_REPORT_BYTES)
        try:
            compression = spec.get("compressionAlgorithm")
            if compression == "GZIP" or (compression is None and archive_bytes.startswith(b"\x1f\x8b")):
                with gzip.GzipFile(fileobj=BytesIO(archive_bytes)) as compressed:
                    archive_bytes = compressed.read(_MAX_REPORT_BYTES + 1)
            elif compression is not None:
                raise DocumentValidationError("Amazon verwendet ein unbekanntes Kompressionsformat")
            if len(archive_bytes) > _MAX_REPORT_BYTES:
                raise DocumentValidationError("Amazon-Bericht überschreitet die zulässige Größe")
            return ZipFile(BytesIO(archive_bytes))
        except (BadZipFile, EOFError, OSError, DecompressionError, UnicodeError):
            raise DocumentValidationError("Amazon-Bericht konnte nicht entpackt werden") from None

    def _json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        body: dict[str, object] | None = None,
    ) -> dict[str, object]:
        payload = self._request(method, url, limit=_MAX_JSON_BYTES, headers=headers, data=data, body=body)
        try:
            value = json.loads(payload)
        except ValueError:
            raise InvoiceCollectionError(InvoiceErrorCode.PROVIDER_CHANGED, "Ungültige Amazon-API-Antwort") from None
        if not isinstance(value, dict):
            raise InvoiceCollectionError(InvoiceErrorCode.PROVIDER_CHANGED, "Ungültige Amazon-API-Antwort")
        return value

    def _request(
        self,
        method: str,
        url: str,
        *,
        limit: int,
        headers: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        body: dict[str, object] | None = None,
    ) -> bytes:
        try:
            with self._client.stream(
                method, url, headers=headers, data=data, json=body, follow_redirects=False
            ) as response:
                _check_status(response.status_code, oauth=url == _LWA)
                payload = bytearray()
                for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                    if len(payload) + len(chunk) > limit:
                        raise DocumentValidationError("Amazon-Antwort überschreitet die zulässige Größe")
                    payload.extend(chunk)
                return bytes(payload)
        except httpx.RequestError:
            raise InvoiceCollectionError(InvoiceErrorCode.TRANSIENT_NETWORK, "Amazon ist nicht erreichbar") from None


def _check_status(status: int, *, oauth: bool) -> None:
    if 200 <= status < 300:
        return
    if status in {401, 403} or (oauth and status == 400):
        raise InvoiceCollectionError(InvoiceErrorCode.AUTH_REQUIRED, "Amazon hat den API-Zugriff abgelehnt")
    if status == 429:
        raise InvoiceCollectionError(InvoiceErrorCode.RATE_LIMITED, "Amazon begrenzt Anfragen")
    if 300 <= status < 400:
        raise InvoiceCollectionError(InvoiceErrorCode.POLICY_BLOCKED, "Amazon hat einen Redirect geliefert")
    code = InvoiceErrorCode.TRANSIENT_NETWORK if status >= 500 else InvoiceErrorCode.PROVIDER_CHANGED
    raise InvoiceCollectionError(code, f"Amazon hat HTTP {status} gemeldet")


def _required_string(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise InvoiceCollectionError(InvoiceErrorCode.PROVIDER_CHANGED, f"Amazon-Antwort ohne {key}")
    return value
