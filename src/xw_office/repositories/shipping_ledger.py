"""Serialize version and print decisions across independent workstations."""
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.repositories import shipping_print
from xw_office.models.shipping_ledger import ShippingDocument, ShippingPrint, ShippingChange
from xw_office.services.shipping.integrity import digest, verify


def fingerprint(*values: object) -> str:
    return sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Scope:
    invoice_id: str
    mode: str = "LIVE"
    tenant: str = ""

    @property
    def key(self) -> str:
        if not self.invoice_id or self.mode not in {"TEST", "LIVE"}:
            raise ValueError("Rechnung oder Betriebsmodus fehlt")
        return fingerprint(self.tenant, self.invoice_id, self.mode)


@dataclass(frozen=True)
class Original:
    kind: str
    snapshot: str
    manifest: str
    shipment_key: str | None = None


@dataclass(frozen=True)
class Stored:
    id: str
    path: Path
    sha256: str
    version: int


def lock(session: Session, key: str) -> None:
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
    elif dialect == "sqlite":
        session.execute(text("UPDATE shipping_document SET version=version WHERE 1=0"))
    else:
        raise ValueError("Gemeinsame Versandsperre fehlt")


class ShippingLedger:
    def __init__(self, factory: sessionmaker[Session] | Session) -> None:
        self.factory = factory

    @contextmanager
    def transaction(self, key: str) -> Generator[Session, None, None]:
        if isinstance(self.factory, Session):
            raise ValueError("Versand benötigt getrennte, dauerhaft bestätigte Transaktionen")
        with session_scope(self.factory) as session:
            lock(session, key)
            yield session

    def changes(self, scope: Scope, kind: str) -> list[dict[str, object]]:
        if isinstance(self.factory, Session):
            raise ValueError("Gemeinsamer Speicher fehlt")
        with session_scope(self.factory) as session:
            records = session.scalars(select(ShippingChange.payload).where(
                ShippingChange.scope == scope.key, ShippingChange.kind == kind
            ).order_by(ShippingChange.id))
            return [json.loads(payload) for payload in records]

    def append(self, scope: Scope, kind: str, data: dict[str, object]) -> None:
        with self.transaction(scope.key) as session:
            session.add(ShippingChange(scope=scope.key, kind=kind, payload=json.dumps(data, ensure_ascii=False)))

    def originals(self, scope: Scope) -> list[ShippingDocument]:
        if isinstance(self.factory, Session):
            raise ValueError("Gemeinsamer Speicher fehlt")
        with session_scope(self.factory) as session:
            rows = session.scalars(select(ShippingDocument).where(
                ShippingDocument.scope == scope.key
            ).order_by(ShippingDocument.version.desc())).all()
            for row in rows:
                session.expunge(row)
            return list(rows)

    def store(self, scope: Scope, origin: Original, root: Path, create: Callable[[], Path]) -> Stored:
        with self.transaction(scope.key) as session:
            row = session.scalar(select(ShippingDocument).where(
                ShippingDocument.scope == scope.key, ShippingDocument.snapshot == origin.snapshot
            ))
            if row is None:
                row = self._insert(session, scope, origin, root, create())
            if row.kind != origin.kind or row.manifest != origin.manifest:
                raise ValueError("Dokumentstand widersprüchlich")
            if origin.shipment_key:
                if row.shipment_key and row.shipment_key != origin.shipment_key:
                    raise ValueError("Dokument gehört bereits zu einer anderen Sendung")
                row.shipment_key = origin.shipment_key
            path = root / row.archive_key
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Ungültiger Archivschlüssel")
            verify(path, row.sha256)
            return Stored(row.id, path, row.sha256, row.version)

    @staticmethod
    def _insert(session: Session, scope: Scope, origin: Original, root: Path, path: Path) -> ShippingDocument:
        number = session.scalar(select(func.max(ShippingDocument.version)).where(
            ShippingDocument.scope == scope.key
        )) or 0
        row = ShippingDocument(
            scope=scope.key, invoice_id=scope.invoice_id, mode=scope.mode,
            kind=origin.kind, version=number + 1, snapshot=origin.snapshot,
            archive_key=path.resolve().relative_to(root.resolve()).as_posix(),
            sha256=digest(path), manifest=origin.manifest, shipment_key=origin.shipment_key,
        )
        session.add(row)
        session.flush()
        return row

    def queue(self, document: Stored, submit: Callable[[Path], str], *, reprint: bool = False) -> str:
        verify(document.path, document.sha256)
        with self.transaction(document.id) as session:
            original = self._print_original(session, document)
            previous = self._previous_print(session, document.id)
            if previous and not reprint:
                return previous
            shipping_print.check_print_state(session, original.scope)
            if reprint:
                shipping_print.check_reprint(session, original)
            claim = fingerprint(document.id, str(uuid4()) if previous else "initial")
            session.add(ShippingPrint(claim=claim, document_id=document.id))
        return shipping_print.submit_claim(self, document, claim, submit)

    @staticmethod
    def _print_original(session: Session, document: Stored) -> ShippingDocument:
        row = session.get(ShippingDocument, document.id)
        if row is None:
            raise ValueError("Dokument fehlt im gemeinsamen Speicher")
        key = Path(row.archive_key)
        if (row.sha256, row.version, key.parts) != (
            document.sha256, document.version, document.path.parts[-len(key.parts):]
        ):
            raise ValueError("Dokument stimmt nicht mit dem gemeinsamen Archivstand überein")
        return row

    @staticmethod
    def _previous_print(session: Session, document_id: str) -> str:
        # Older archive-first jobs may already have a separate reprint claim.
        rows = session.scalars(select(ShippingPrint).where(
            ShippingPrint.document_id == document_id
        ).order_by(ShippingPrint.claimed, ShippingPrint.claim)).all()
        if any(not row.job_id for row in rows):
            raise ValueError("Druckausgang unklar · Warteschlange prüfen")
        if not rows:
            return ""
        initial = fingerprint(document_id, "initial")
        first = next((row for row in rows if row.claim == initial), rows[0])
        return first.job_id or ""

    def reconcile_print(self, scope: Scope, evidence: shipping_print.PrintEvidence) -> None:
        shipping_print.reconcile(self, scope, evidence)

    def jobs(self, scope: Scope) -> dict[str, list[ShippingPrint]]:
        if isinstance(self.factory, Session):
            raise ValueError("Gemeinsamer Speicher fehlt")
        result: dict[str, list[ShippingPrint]] = {}
        with session_scope(self.factory) as session:
            rows = session.scalars(select(ShippingPrint).join(ShippingDocument).where(
                ShippingDocument.scope == scope.key
            ).order_by(ShippingPrint.claimed))
            for row in rows:
                session.expunge(row)
                result.setdefault(row.document_id, []).append(row)
        return result

    def confirm(self, job: str, *, tenant: str = "") -> bool:
        with self.transaction(job) as session:
            row = session.scalar(select(ShippingPrint).where(ShippingPrint.job_id == job))
            if row is None:
                row = session.scalar(select(ShippingPrint).where(
                    ShippingPrint.claim == job, ShippingPrint.job_id.is_(None)
                ).with_for_update())
            if row is None:
                return False
            original = session.get(ShippingDocument, row.document_id)
            if original is None:
                return False
            scope = Scope(original.invoice_id, original.mode, tenant)
            if original.scope != scope.key:
                return False
            row.job_id = job
            if row.confirmed is None:
                row.confirmed = datetime.now(timezone.utc)
            return True
