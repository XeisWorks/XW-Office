"""Persist shipping print claims before submitting to the local queue."""
from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from xw_office.models.plc_shipment import PlcShipment
from xw_office.models.shipping_ledger import ShippingChange, ShippingDocument, ShippingPrint
from xw_office.services.shipping.integrity import verify

if TYPE_CHECKING:
    from xw_office.repositories.shipping_ledger import Scope, ShippingLedger, Stored


_active_claim: ContextVar[str] = ContextVar("shipping_print_claim", default="")


def print_job_id() -> str:
    """Expose the durable claim to the synchronous shipping queue adapter."""
    return _active_claim.get() or uuid4().hex


@dataclass(frozen=True)
class PrintEvidence:
    claim: str
    document: str
    checksum: str
    job: str
    source: str


def check_print_state(session: Session, scope_key: str) -> None:
    from xw_office.repositories.shipping_ledger import lock

    lock(session, scope_key)
    pending = select(ShippingPrint.claim).join(ShippingDocument).where(
        ShippingDocument.scope == scope_key, ShippingPrint.job_id.is_(None)
    )
    if session.scalar(pending.limit(1)) is not None:
        raise ValueError("Druckausgang unklar · Warteschlange prüfen")


def check_reprint(session: Session, original: ShippingDocument) -> None:
    if not original.shipment_key:
        return
    pending = select(PlcShipment.id).where(
        PlcShipment.request_key == original.shipment_key, PlcShipment.invoice_id == original.invoice_id,
        PlcShipment.mode == original.mode, PlcShipment.recovery_json != "",
    )
    if session.scalar(pending) is not None:
        raise ValueError("Nachbereitung offen · im Verlauf fortsetzen")


def _enqueue(document: Stored, claim: str, submit: Callable[[Path], str]) -> str:
    token = _active_claim.set(claim)
    try:
        job = submit(verify(document.path, document.sha256))
    finally:
        _active_claim.reset(token)
    if not job:
        raise ValueError("Druckausgang unklar · Warteschlange prüfen")
    return job


def submit_claim(ledger: ShippingLedger, document: Stored, claim: str, submit: Callable[[Path], str]) -> str:
    job = _enqueue(document, claim, submit)
    with ledger.transaction(document.id) as session:
        row = session.get(ShippingPrint, claim)
        if row is None:
            raise ValueError("Drucksperre fehlt")
        if row.job_id and row.job_id != job:
            raise ValueError("Druckauftrag widerspricht dem Abgleich")
        row.job_id = job
        if row.confirmed is None:
            row.queued = datetime.now(timezone.utc)
    return job


def reconcile(ledger: ShippingLedger, scope: Scope, evidence: PrintEvidence) -> None:
    """Attach a verified job without inventing a queue or confirmation time."""
    job = evidence.job.strip()
    if not all((job, len(job) <= 64, evidence.source.strip())):
        raise ValueError("Auftrags-ID und Beleg erforderlich")
    with ledger.transaction(evidence.document) as session:
        row = session.scalar(select(ShippingPrint).join(ShippingDocument).where(
            ShippingDocument.scope == scope.key, ShippingDocument.id == evidence.document,
            ShippingDocument.sha256 == evidence.checksum, ShippingPrint.claim == evidence.claim,
            ShippingPrint.job_id.is_(None),
        ))
        if row is None:
            raise ValueError("Drucksperre fehlt oder wurde bereits abgeglichen")
        if session.scalar(select(ShippingPrint.claim).where(ShippingPrint.job_id == job)):
            raise ValueError("Druckauftrag gehört bereits zu einem Dokument")
        row.job_id = job
        data = {"document": evidence.document, "claim": evidence.claim, "job": job,
                "source": evidence.source.strip(), "time": datetime.now(timezone.utc).isoformat()}
        session.add(ShippingChange(scope=scope.key, kind="print_review", payload=json.dumps(data)))


def record_queue(session: Session, shipment: PlcShipment, job: str) -> None:
    if shipment.status == "printed":
        return
    shipment.print_job_id = job
    confirmed = session.scalar(select(ShippingPrint.confirmed).where(ShippingPrint.job_id == job))
    shipment.status = "printed" if confirmed else "print_queued"
    shipment.printed_at = confirmed
    session.flush()
