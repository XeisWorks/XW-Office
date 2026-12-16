"""Small local SQLite journal for idempotency and provenance."""
from __future__ import annotations

from datetime import date, datetime, timezone
from dataclasses import dataclass
import hashlib
import json
import sqlite3
from pathlib import Path
from pathlib import PurePosixPath
from threading import RLock
from uuid import uuid4

from xw_office.services.invoice_collection.domain import (
    DateRange,
    DocumentType,
    RunStatus,
    SinkReceipt,
    ValidatedDocument,
)
from xw_office.services.invoice_collection.security import ensure_invoice_collection_dirs


@dataclass(frozen=True)
class DocumentProvenance:
    """Non-sensitive source attribution; source identifiers are one-way fingerprints."""

    connection_id: str
    provider_id: str
    route_key: str
    source_id_hash: str
    external_id_hash: str | None


@dataclass(frozen=True)
class ReviewDocument:
    """Journal metadata needed to resolve one locally archived review PDF."""

    document_id: str
    tenant_id: str
    connection_id: str
    provider_id: str
    account_alias: str
    route_key: str
    sha256: str
    sink_id: str
    relative_path: Path
    document_type: DocumentType
    document_date: date | None
    sync_status: str


@dataclass(frozen=True)
class CollectionRunSummary:
    """Non-sensitive run metadata for the local history view."""

    run_id: str
    status: str
    period_start: date | None
    period_end: date | None
    started_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class CollectionRouteStatus:
    """Per-route status without provider payloads, target paths, or credentials."""

    connection_id: str
    route_key: str
    status: str
    error_code: str | None
    completed_candidates: int


class InvoiceJournal:
    """A local metadata journal; it never stores document bytes or secret values."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (ensure_invoice_collection_dirs()["journal"] / "invoice_collection.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level="IMMEDIATE")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def _initialize(self) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            version_row = connection.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()
            current_version = 0
            if version_row is not None:
                try:
                    current_version = int(version_row["value"])
                except (TypeError, ValueError) as exc:
                    raise RuntimeError("invoice journal schema version is invalid") from exc
                if current_version > 5:
                    raise RuntimeError(
                        f"invoice journal schema {current_version} is newer than supported schema 5"
                    )
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS documents (
                    document_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    connection_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    route_key TEXT NOT NULL,
                    external_id TEXT,
                    sha256 TEXT NOT NULL,
                    sink_id TEXT NOT NULL,
                    relative_path TEXT NOT NULL,
                    account_alias TEXT NOT NULL DEFAULT '',
                    document_type TEXT NOT NULL DEFAULT 'unknown',
                    document_date TEXT,
                    outcome TEXT NOT NULL,
                    sync_status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (tenant_id, sink_id, sha256)
                );
                CREATE INDEX IF NOT EXISTS idx_documents_external
                    ON documents (connection_id, route_key, external_id);
                CREATE TABLE IF NOT EXISTS document_provenance (
                    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
                    connection_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    route_key TEXT NOT NULL,
                    source_id_hash TEXT NOT NULL,
                    external_id_hash TEXT,
                    observed_at TEXT NOT NULL,
                    PRIMARY KEY (document_id, connection_id, route_key, source_id_hash)
                );
                CREATE INDEX IF NOT EXISTS idx_document_provenance_external
                    ON document_provenance (connection_id, route_key, external_id_hash);
                CREATE TABLE IF NOT EXISTS collection_runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    period_start TEXT,
                    period_end TEXT,
                    target_fingerprint TEXT NOT NULL,
                    connection_fingerprints_json TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_collection_runs_status_updated
                    ON collection_runs (status, updated_at DESC);
                CREATE TABLE IF NOT EXISTS collection_run_routes (
                    run_id TEXT NOT NULL REFERENCES collection_runs(run_id) ON DELETE CASCADE,
                    connection_id TEXT NOT NULL,
                    route_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_code TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, connection_id, route_key)
                );
                CREATE TABLE IF NOT EXISTS collection_checkpoints (
                    run_id TEXT NOT NULL REFERENCES collection_runs(run_id) ON DELETE CASCADE,
                    connection_id TEXT NOT NULL,
                    route_key TEXT NOT NULL,
                    candidate_hash TEXT NOT NULL,
                    completed_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, connection_id, route_key, candidate_hash)
                );
                CREATE TABLE IF NOT EXISTS collection_run_documents (
                    run_id TEXT NOT NULL REFERENCES collection_runs(run_id) ON DELETE CASCADE,
                    document_id TEXT NOT NULL REFERENCES documents(document_id),
                    PRIMARY KEY (run_id, document_id)
                );
                """
            )
            if current_version < 4:
                legacy_rows = connection.execute(
                    "SELECT document_id, connection_id, provider_id, route_key, external_id "
                    "FROM documents WHERE external_id IS NOT NULL"
                ).fetchall()
                for legacy_row in legacy_rows:
                    external_id = str(legacy_row["external_id"])
                    if external_id:
                        document_id = str(legacy_row["document_id"])
                        source_hash = hashlib.sha256(
                            f"legacy-external-id:{document_id}".encode("utf-8")
                        ).hexdigest()
                        connection.execute(
                            """
                            INSERT OR IGNORE INTO document_provenance(
                                document_id, connection_id, provider_id, route_key,
                                source_id_hash, external_id_hash, observed_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                document_id,
                                str(legacy_row["connection_id"]),
                                str(legacy_row["provider_id"]),
                                str(legacy_row["route_key"]),
                                source_hash,
                                hashlib.sha256(external_id.encode("utf-8")).hexdigest(),
                                _now(),
                            ),
                        )
                connection.execute(
                    "UPDATE documents SET external_id=NULL WHERE external_id IS NOT NULL"
                )
            document_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "account_alias" not in document_columns:
                connection.execute(
                    "ALTER TABLE documents ADD COLUMN account_alias TEXT NOT NULL DEFAULT ''"
                )
            if "document_type" not in document_columns:
                connection.execute(
                    "ALTER TABLE documents ADD COLUMN document_type TEXT NOT NULL DEFAULT 'unknown'"
                )
            if "document_date" not in document_columns:
                connection.execute("ALTER TABLE documents ADD COLUMN document_date TEXT")
            connection.execute(
                "INSERT INTO schema_meta(key, value) VALUES ('schema_version', '5') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )

    def begin_or_resume_run(
        self,
        *,
        period: DateRange | None,
        target_fingerprint: str,
        connection_fingerprints: dict[str, str],
    ) -> tuple[str, bool]:
        """Start a run or resume the newest incomplete run with the exact same context."""
        now = _now()
        connections_json = json.dumps(
            connection_fingerprints, sort_keys=True, separators=(",", ":")
        )
        start = period.start.isoformat() if period else None
        end = period.end.isoformat() if period else None
        resumable = (
            RunStatus.RUNNING.value,
            RunStatus.PARTIAL.value,
            RunStatus.FAILED.value,
            RunStatus.CANCELLED.value,
        )
        with self._lock, self._connect() as connection:
            placeholders = ",".join("?" for _ in resumable)
            row = connection.execute(
                f"SELECT run_id FROM collection_runs WHERE status IN ({placeholders}) "
                "AND period_start IS ? AND period_end IS ? AND target_fingerprint=? "
                "AND connection_fingerprints_json=? ORDER BY updated_at DESC LIMIT 1",
                (*resumable, start, end, target_fingerprint, connections_json),
            ).fetchone()
            if row is not None:
                run_id = str(row["run_id"])
                connection.execute(
                    "UPDATE collection_runs SET status=?, updated_at=?, completed_at=NULL "
                    "WHERE run_id=?",
                    (RunStatus.RUNNING.value, now, run_id),
                )
                return run_id, True

            run_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO collection_runs(
                    run_id, status, period_start, period_end, target_fingerprint,
                    connection_fingerprints_json, started_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    run_id,
                    RunStatus.RUNNING.value,
                    start,
                    end,
                    target_fingerprint,
                    connections_json,
                    now,
                    now,
                ),
            )
            return run_id, False

    def record_route_status(
        self,
        *,
        run_id: str,
        connection_id: str,
        route_key: str,
        status: str,
        error_code: str | None = None,
    ) -> None:
        now = _now()
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO collection_run_routes(
                    run_id, connection_id, route_key, status, error_code, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, connection_id, route_key) DO UPDATE SET
                    status=excluded.status, error_code=excluded.error_code,
                    updated_at=excluded.updated_at
                """,
                (run_id, connection_id, route_key, status, error_code, now),
            )

    def record_checkpoint(
        self,
        *,
        run_id: str,
        connection_id: str,
        route_key: str,
        source_id: str,
    ) -> None:
        """Persist completion using a one-way hash; raw source IDs are never checkpointed."""
        candidate_hash = hashlib.sha256(source_id.encode("utf-8")).hexdigest()
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO collection_checkpoints(
                    run_id, connection_id, route_key, candidate_hash, completed_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, connection_id, route_key, candidate_hash, _now()),
            )

    def link_document_to_run(self, *, run_id: str, document_id: str) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO collection_run_documents(run_id, document_id) "
                "VALUES (?, ?)",
                (run_id, document_id),
            )

    def finish_run(self, *, run_id: str, status: RunStatus) -> None:
        now = _now()
        completed_at = None if status is RunStatus.RUNNING else now
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE collection_runs SET status=?, updated_at=?, completed_at=? "
                "WHERE run_id=?",
                (status.value, now, completed_at, run_id),
            )

    def run_status(self, run_id: str) -> str | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT status FROM collection_runs WHERE run_id=?", (run_id,)
            ).fetchone()
        return str(row["status"]) if row else None

    def list_recent_runs(self, *, limit: int = 20) -> tuple[CollectionRunSummary, ...]:
        bounded_limit = max(1, min(int(limit), 100))
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT run_id, status, period_start, period_end, started_at, updated_at "
                "FROM collection_runs ORDER BY updated_at DESC LIMIT ?",
                (bounded_limit,),
            ).fetchall()
        return tuple(
            CollectionRunSummary(
                run_id=str(row["run_id"]),
                status=str(row["status"]),
                period_start=_parse_date(row["period_start"]),
                period_end=_parse_date(row["period_end"]),
                started_at=_parse_datetime(str(row["started_at"])),
                updated_at=_parse_datetime(str(row["updated_at"])),
            )
            for row in rows
        )

    def list_route_statuses(self, *, run_id: str) -> tuple[CollectionRouteStatus, ...]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT r.connection_id, r.route_key, r.status, r.error_code, "
                "(SELECT COUNT(*) FROM collection_checkpoints AS c "
                " WHERE c.run_id=r.run_id AND c.connection_id=r.connection_id "
                " AND c.route_key=r.route_key) AS completed_candidates "
                "FROM collection_run_routes AS r WHERE r.run_id=? "
                "ORDER BY r.connection_id, r.route_key",
                (run_id,),
            ).fetchall()
        return tuple(
            CollectionRouteStatus(
                connection_id=str(row["connection_id"]),
                route_key=str(row["route_key"]),
                status=str(row["status"]),
                error_code=str(row["error_code"]) if row["error_code"] else None,
                completed_candidates=int(row["completed_candidates"]),
            )
            for row in rows
        )

    def checkpoint_count(self, *, run_id: str, route_key: str | None = None) -> int:
        query = "SELECT COUNT(*) AS total FROM collection_checkpoints WHERE run_id=?"
        parameters: tuple[str, ...] = (run_id,)
        if route_key is not None:
            query += " AND route_key=?"
            parameters = (run_id, route_key)
        with self._lock, self._connect() as connection:
            row = connection.execute(query, parameters).fetchone()
        return int(row["total"])

    def has_hash(self, *, tenant_id: str, sink_id: str, sha256: str) -> bool:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM documents WHERE tenant_id=? AND sink_id=? AND sha256=? LIMIT 1",
                (tenant_id, sink_id, sha256),
            ).fetchone()
            return row is not None

    def find_by_hash(
        self, *, tenant_id: str, sink_id: str, sha256: str
    ) -> Path | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT relative_path FROM documents "
                "WHERE tenant_id=? AND sink_id=? AND sha256=? LIMIT 1",
                (tenant_id, sink_id, sha256),
            ).fetchone()
        return Path(str(row["relative_path"])) if row else None

    def list_review_documents(
        self, *, tenant_id: str, sink_id: str
    ) -> tuple[ReviewDocument, ...]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM documents WHERE tenant_id=? AND sink_id=? "
                "ORDER BY created_at DESC",
                (tenant_id, sink_id),
            ).fetchall()
        documents = (_review_document_from_row(row) for row in rows)
        return tuple(item for item in documents if _is_review_relative_path(item))

    def review_document_by_path(
        self, *, tenant_id: str, sink_id: str, relative_path: Path
    ) -> ReviewDocument | None:
        normalized = PurePosixPath(relative_path.as_posix())
        if len(normalized.parts) < 3 or normalized.parts[:2] != (tenant_id, "_needs_review"):
            return None
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM documents WHERE tenant_id=? AND sink_id=? AND relative_path=?",
                (tenant_id, sink_id, normalized.as_posix()),
            ).fetchone()
        return _review_document_from_row(row) if row else None

    def resolve_review_document(
        self,
        *,
        document: ReviewDocument,
        new_relative_path: Path,
        document_type: DocumentType,
        document_date: date,
        sync_status: str,
    ) -> bool:
        old_path = PurePosixPath(document.relative_path.as_posix())
        new_path = PurePosixPath(new_relative_path.as_posix())
        if not _is_review_relative_path(document):
            raise ValueError("document is not stored in the review folder")
        if (
            len(new_path.parts) < 5
            or new_path.parts[0] != document.tenant_id
            or new_path.parts[1] != f"{document_date.year:04d}"
            or new_path.parts[2] != f"{document_date.month:02d}"
        ):
            raise ValueError("resolved archive path does not match tenant and invoice date")
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                "UPDATE documents SET relative_path=?, document_type=?, document_date=?, "
                "outcome='REVIEW_RESOLVED', sync_status=? "
                "WHERE document_id=? AND tenant_id=? AND sink_id=? AND sha256=? AND relative_path=?",
                (
                    new_path.as_posix(),
                    document_type.value,
                    document_date.isoformat(),
                    sync_status,
                    document.document_id,
                    document.tenant_id,
                    document.sink_id,
                    document.sha256,
                    old_path.as_posix(),
                ),
            )
            return cursor.rowcount == 1

    def list_provenance(
        self, *, tenant_id: str, sink_id: str, sha256: str
    ) -> tuple[DocumentProvenance, ...]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT p.connection_id, p.provider_id, p.route_key,
                       p.source_id_hash, p.external_id_hash
                FROM document_provenance AS p
                JOIN documents AS d ON d.document_id=p.document_id
                WHERE d.tenant_id=? AND d.sink_id=? AND d.sha256=?
                ORDER BY p.provider_id, p.route_key, p.connection_id
                """,
                (tenant_id, sink_id, sha256),
            ).fetchall()
        return tuple(
            DocumentProvenance(
                connection_id=str(row["connection_id"]),
                provider_id=str(row["provider_id"]),
                route_key=str(row["route_key"]),
                source_id_hash=str(row["source_id_hash"]),
                external_id_hash=(
                    str(row["external_id_hash"]) if row["external_id_hash"] else None
                ),
            )
            for row in rows
        )

    def has_external_id(
        self,
        *,
        connection_id: str,
        route_key: str,
        external_id: str,
    ) -> tuple[str, str] | None:
        with self._lock, self._connect() as connection:
            external_hash = hashlib.sha256(external_id.encode("utf-8")).hexdigest()
            row = connection.execute(
                """
                SELECT d.sha256, d.outcome
                FROM document_provenance AS p
                JOIN documents AS d ON d.document_id=p.document_id
                WHERE p.connection_id=? AND p.route_key=? AND p.external_id_hash=? LIMIT 1
                """,
                (connection_id, route_key, external_hash),
            ).fetchone()
            return (str(row["sha256"]), str(row["outcome"])) if row else None

    def record_document(
        self,
        *,
        document: ValidatedDocument,
        sink_id: str,
        receipt: SinkReceipt,
    ) -> str:
        candidate = document.candidate
        source_fingerprint = hashlib.sha256(candidate.source_id.encode("utf-8")).hexdigest()
        document_id = (
            f"{candidate.connection.connection_id}:{source_fingerprint}:{document.sha256}"
        )
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO documents(
                    document_id, tenant_id, connection_id, provider_id, route_key,
                    external_id, sha256, sink_id, relative_path, account_alias,
                    document_type, document_date, outcome, sync_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document_id,
                    candidate.connection.tenant_id.value,
                    str(candidate.connection.connection_id),
                    candidate.connection.provider_id,
                    candidate.route_key,
                    None,
                    document.sha256,
                    sink_id,
                    document.relative_path.as_posix(),
                    candidate.connection.account_alias,
                    candidate.document_type.value,
                    candidate.document_date.isoformat() if candidate.document_date else None,
                    receipt.outcome.value,
                    receipt.sync_status.value,
                    document.validated_at.isoformat(),
                ),
            )
            row = connection.execute(
                "SELECT document_id FROM documents WHERE tenant_id=? AND sink_id=? AND sha256=?",
                (
                    candidate.connection.tenant_id.value,
                    sink_id,
                    document.sha256,
                ),
            ).fetchone()
            if row is None:
                raise RuntimeError("journal document insert could not be resolved")
            resolved_id = str(row["document_id"])
            external_id_hash = (
                hashlib.sha256(candidate.external_id.encode("utf-8")).hexdigest()
                if candidate.external_id
                else None
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO document_provenance(
                    document_id, connection_id, provider_id, route_key,
                    source_id_hash, external_id_hash, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_id,
                    str(candidate.connection.connection_id),
                    candidate.connection.provider_id,
                    candidate.route_key,
                    source_fingerprint,
                    external_id_hash,
                    document.validated_at.isoformat(),
                ),
            )
            return resolved_id


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_date(value: object) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _parse_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _review_document_from_row(row: sqlite3.Row) -> ReviewDocument:
    raw_date = row["document_date"]
    return ReviewDocument(
        document_id=str(row["document_id"]),
        tenant_id=str(row["tenant_id"]),
        connection_id=str(row["connection_id"]),
        provider_id=str(row["provider_id"]),
        account_alias=str(row["account_alias"] or "unknown"),
        route_key=str(row["route_key"]),
        sha256=str(row["sha256"]),
        sink_id=str(row["sink_id"]),
        relative_path=Path(str(row["relative_path"])),
        document_type=DocumentType(str(row["document_type"] or DocumentType.UNKNOWN.value)),
        document_date=date.fromisoformat(str(raw_date)) if raw_date else None,
        sync_status=str(row["sync_status"]),
    )


def _is_review_relative_path(document: ReviewDocument) -> bool:
    parts = PurePosixPath(document.relative_path.as_posix()).parts
    return len(parts) >= 3 and parts[:2] == (document.tenant_id, "_needs_review")
