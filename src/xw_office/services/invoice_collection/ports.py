"""Ports used to keep connectors, persistence and UI orchestration independent."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Protocol

from xw_office.services.invoice_collection.domain import (
    DocumentCandidate,
    DownloadedArtifact,
    SinkReceipt,
    ValidatedDocument,
)


class CancelToken(Protocol):
    @property
    def cancelled(self) -> bool: ...


class Clock(Protocol):
    def now(self) -> datetime: ...


class InvoiceConnector(Protocol):
    route_key: str

    def discover(self) -> Iterable[DocumentCandidate]: ...

    def download(
        self,
        candidate: DocumentCandidate,
        workspace: Path,
        cancel: CancelToken | None = None,
    ) -> DownloadedArtifact: ...


class DocumentSink(Protocol):
    sink_id: str

    def preflight(self) -> None: ...

    def publish(self, document: ValidatedDocument, source_path: Path) -> SinkReceipt: ...

    def confirm_existing(self, relative_path: Path, sha256: str) -> SinkReceipt | None: ...


class DocumentJournal(Protocol):
    def has_hash(self, *, tenant_id: str, sink_id: str, sha256: str) -> bool: ...

    def find_by_hash(self, *, tenant_id: str, sink_id: str, sha256: str) -> Path | None: ...

    def has_external_id(
        self,
        *,
        connection_id: str,
        route_key: str,
        external_id: str,
    ) -> tuple[str, str] | None: ...

    def record_document(
        self,
        *,
        document: ValidatedDocument,
        sink_id: str,
        receipt: SinkReceipt,
    ) -> str: ...
