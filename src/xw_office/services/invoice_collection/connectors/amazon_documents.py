"""PDF retrieval via Amazon Business EU Reconciliation and Document APIs."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from datetime import datetime, time as day_time, timedelta, timezone
import gzip
from io import BytesIO
import json
import logging
from pathlib import Path
import re
import time
from urllib.parse import quote, urlencode, urlsplit
from zipfile import BadZipFile, ZipFile
from zlib import error as DecompressionError
from zoneinfo import ZoneInfo

import httpx

from xw_office.services.invoice_collection.connectors.manual_import import ManualImportConnector
from xw_office.services.invoice_collection.domain import (
    DateRange, DocumentCandidate, DocumentType, DownloadedArtifact, ProviderConnection,
)
from xw_office.services.invoice_collection.errors import (
    DocumentValidationError,
    InvoiceCollectionError,
    InvoiceErrorCode,
)
from xw_office.services.invoice_collection.ports import CancelToken

AMAZON_LWA_KEYS = (
    "AMAZON_BUSINESS_LWA_CLIENT_ID",
    "AMAZON_BUSINESS_LWA_CLIENT_SECRET",
    "AMAZON_BUSINESS_LWA_REFRESH_TOKEN",
)
_API = "https://eu.business-api.amazon.com/reports/2021-09-30"
_TRANSACTIONS = "https://eu.business-api.amazon.com/reconciliation/2021-01-08/transactions"
_LWA = "https://api.amazon.com/auth/o2/token"
_DE_MARKETPLACE = "A1PA6795UKMFR9"
_DOCUMENT_HOST = "d34o8swod1owfl.cloudfront.net"
_MAX_REPORT_BYTES = 64 * 1024 * 1024
_MAX_JSON_BYTES = 256 * 1024
_MAX_TRANSACTION_BYTES = 16 * 1024 * 1024
_FEED_MARGIN = timedelta(days=31)
_MAX_PAGES = 10_000


class AmazonReportImport(ManualImportConnector):
    """Run a downloaded ZIP through the same PDF processing as the portal export."""

    route_key = "invoices_api"


class AmazonBusinessConnector:
    """Stream one report at a time through the ordinary PDF pipeline."""

    route_key = "invoices_api"

    def __init__(
        self, connection: ProviderConnection, api: AmazonDocumentsClient,
        period: DateRange, client: httpx.Client,
        progress: Callable[[int, str], None] | None = None,
    ) -> None:
        self.connection = connection
        self.api = api
        self.period = period
        self._client = client
        self._progress = progress
        self._import: AmazonReportImport | None = None
        self._error: InvoiceCollectionError | None = None

    def discover(self) -> Iterator[DocumentCandidate]:
        return self.iter_candidates()

    def iter_candidates(self, cancel: CancelToken | None = None) -> Iterator[DocumentCandidate]:
        # Obtain the complete feed before a long sequence of report requests, so
        # pagination tokens cannot expire while reports are being generated.
        if self._progress is not None:
            self._progress(0, "Amazon Business: Transaktionen und Bestellungen werden ermittelt …")
        orders: list[tuple[str, str]] = []
        discovery_error: InvoiceCollectionError | None = None
        try:
            orders.extend(self.api.orders(self.period, cancel))
        except InvoiceCollectionError as error:
            discovery_error = error
        for index, (marketplace, order) in enumerate(orders, start=1):
            if cancel is not None and cancel.cancelled:
                return
            if self._progress is not None:
                self._progress(
                    (index - 1) * 100 // len(orders),
                    f"Amazon Business: Bestellung {index} von {len(orders)} – PDF-Bericht wird abgerufen …",
                )
            source = f"{marketplace}/{order}"
            try:
                # EU order-only reports include invoices and credit memos, including IDU.
                _, archive = self.api.invoice_archive(
                    order, credits=None, marketplace=marketplace, cancel=cancel,
                )
                with archive:
                    self._import = AmazonReportImport(
                        connection=self.connection, files=[], archive=archive,
                        archive_source_id=source, document_type=DocumentType.UNKNOWN,
                    )
                    for candidate in self._import.discover():
                        yield replace(candidate, metadata={"detect_document_type": True})
                    if any(
                        not entry.is_dir() and not entry.filename.lower().endswith(".pdf")
                        for entry in archive.infolist()
                    ):
                        raise DocumentValidationError("Amazon-Bericht enthält zusätzliche Nicht-PDF-Einträge")
            except InvoiceCollectionError as error:
                # A failed report must be shown even if other orders produced valid PDFs.
                self._error = error
                yield DocumentCandidate(
                    connection=self.connection, route_key=self.route_key,
                    source_id=source, external_id=None, document_type=DocumentType.UNKNOWN,
                    original_filename="Amazon-Bestellung",
                )
                if error.code in {InvoiceErrorCode.AUTH_REQUIRED, InvoiceErrorCode.RATE_LIMITED}:
                    return
            finally:
                self._import = None
                self._error = None
        if discovery_error is not None:
            raise discovery_error

    def download(
        self, candidate: DocumentCandidate, workspace: Path, cancel: CancelToken | None = None,
    ) -> DownloadedArtifact:
        if self._error is not None:
            raise self._error
        if self._import is None:
            raise DocumentValidationError("Amazon-Bericht ist nicht verfügbar")
        return self._import.download(candidate, workspace, cancel)

    def close(self) -> None:
        self._client.close()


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
        self._token = ""
        self._token_until = 0.0
        self._report_slots = 15.0
        self._last_refill = time.monotonic()
        # A report URL contains a short-lived signature. Never log the URL.
        for logger in ("httpx", "httpcore"):
            logging.getLogger(logger).setLevel(logging.WARNING)
        missing = [key for key in AMAZON_LWA_KEYS if not environment.get(key, "").strip()]
        if missing:
            raise InvoiceCollectionError(
                InvoiceErrorCode.AUTH_REQUIRED,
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

    def _access_token(self) -> str:
        if time.monotonic() >= self._token_until:
            response = self._json("POST", _LWA, data=self._grant)
            self._token = _required_string(response, "access_token")
            lifetime = response.get("expires_in", 3600)
            self._token_until = time.monotonic() + (
                max(0, lifetime - 60) if isinstance(lifetime, int) else 0
            )
        return self._token

    def orders(self, period: DateRange, cancel: CancelToken | None = None) -> Iterator[tuple[str, str]]:
        """Discover unique marketplace/order pairs from every reconciliation page."""
        vienna = ZoneInfo("Europe/Vienna")
        start = datetime.combine(period.start - _FEED_MARGIN, day_time.min, vienna)
        end = min(
            datetime.combine(period.end + _FEED_MARGIN, day_time.max, vienna),
            datetime.now(vienna),
        )
        if start > end:
            return
        # Reconciliation searches the feed date; the PDF pipeline enforces invoice dates.
        params = {
            "feedStartDate": start.astimezone(timezone.utc).isoformat(timespec="milliseconds"),
            "feedEndDate": end.astimezone(timezone.utc).isoformat(timespec="milliseconds"),
        }
        seen_orders: set[tuple[str, str]] = set()
        seen_pages: set[str] = set()
        missing_order_data = 0
        for _ in range(_MAX_PAGES):
            if cancel is not None and cancel.cancelled:
                return
            payload = self._json(
                "GET", f"{_TRANSACTIONS}?{urlencode(params)}",
                headers=self._headers(self._access_token()), limit=_MAX_TRANSACTION_BYTES,
            )
            transactions = payload.get("transactions")
            if not isinstance(transactions, list):
                raise InvoiceCollectionError(InvoiceErrorCode.PROVIDER_CHANGED, "Amazon-Transaktionsliste fehlt")
            for transaction in transactions:
                if not isinstance(transaction, dict):
                    missing_order_data += 1
                    continue
                marketplace = transaction.get("marketplaceId")
                line_items = transaction.get("transactionLineItems")
                if (
                    not isinstance(marketplace, str) or not marketplace
                    or not isinstance(line_items, list) or not line_items
                ):
                    missing_order_data += 1
                    continue
                for line in line_items:
                    order_id = line.get("orderId") if isinstance(line, dict) else None
                    if not isinstance(order_id, str) or not order_id:
                        missing_order_data += 1
                        continue
                    order = (marketplace, order_id)
                    if order not in seen_orders:
                        seen_orders.add(order)
                        yield order
            next_page = payload.get("nextPageToken")
            if next_page is None or next_page == "":
                if missing_order_data:
                    raise InvoiceCollectionError(
                        InvoiceErrorCode.PROVIDER_CHANGED,
                        f"Bei {missing_order_data} Amazon-Transaktionen oder Positionen fehlen Bestelldaten",
                    )
                return
            if not isinstance(next_page, str) or next_page in seen_pages:
                raise InvoiceCollectionError(InvoiceErrorCode.PROVIDER_CHANGED, "Ungültige Amazon-Paginierung")
            seen_pages.add(next_page)
            params["nextPageToken"] = next_page
            self._pause(0.5)
        raise InvoiceCollectionError(InvoiceErrorCode.PROVIDER_CHANGED, "Amazon-Paginierung überschreitet das Limit")

    def invoice_archive(
        self, order_id: str, *, credits: bool | None = False,
        marketplace: str = _DE_MARKETPLACE, cancel: CancelToken | None = None,
    ) -> tuple[str, ZipFile]:
        options = {"orderId": order_id}
        if credits is not None:
            options["documentType"] = "Credits" if credits else "Invoice"
        self._wait_report_slot(cancel)
        body: dict[str, object] = {
            "reportType": "GET_AB_INVOICE_PDF",
            "marketplaceIds": [marketplace],
            "reportOptions": options,
        }
        try:
            report = self._api(self._access_token(), "POST", "reports", body=body)
        except InvoiceCollectionError as error:
            if error.code != InvoiceErrorCode.RATE_LIMITED:
                raise
            # A rejected request creates no report. Wait for one slot and retry.
            self._wait(60, cancel)
            report = self._api(self._access_token(), "POST", "reports", body=body)
        report_id = _required_string(report, "reportId")
        document_id = self._await_report(quote(report_id, safe=""), cancel)
        spec = self._api(self._access_token(), "GET", f"documents/{quote(document_id, safe='')}")
        return report_id, self._download_archive(spec)

    def _wait_report_slot(self, cancel: CancelToken | None) -> None:
        # Amazon's published createReport quota is 15 burst and ~1/minute.
        if cancel is not None and cancel.cancelled:
            raise RuntimeError("Amazon-Abruf abgebrochen")
        now = time.monotonic()
        self._report_slots = min(15.0, self._report_slots + (now - self._last_refill) / 60)
        self._last_refill = now
        if self._report_slots < 1:
            wait_seconds = int((1 - self._report_slots) * 60) + 1
            self._wait(wait_seconds, cancel)
            self._report_slots = 1
            self._last_refill = time.monotonic()
        self._report_slots -= 1

    def _wait(self, seconds: int, cancel: CancelToken | None) -> None:
        for _ in range(seconds):
            if cancel is not None and cancel.cancelled:
                raise RuntimeError("Amazon-Abruf abgebrochen")
            self._pause(1)

    def _api(
        self, token: str, method: str, path: str, *, body: dict[str, object] | None = None
    ) -> dict[str, object]:
        return self._json(method, f"{_API}/{path}", headers=self._headers(token), body=body)

    @staticmethod
    def _headers(token: str) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "User-Agent": "XW-Office/0.1 (Language=Python)",
            "x-amz-access-token": token,
            "x-amz-date": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        }

    def _await_report(self, report_id: str, cancel: CancelToken | None) -> str:
        for attempt in range(24):
            if attempt:
                self._wait(15, cancel)
            if cancel is not None and cancel.cancelled:
                raise RuntimeError("Amazon-Abruf abgebrochen")
            report = self._api(self._access_token(), "GET", f"reports/{report_id}")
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
        limit: int = _MAX_JSON_BYTES,
    ) -> dict[str, object]:
        payload = self._request(method, url, limit=limit, headers=headers, data=data, body=body)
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
