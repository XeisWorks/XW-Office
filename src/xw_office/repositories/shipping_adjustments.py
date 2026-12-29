"""Append-only reversals of identified LIVE parcel allocations."""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from xw_office.models.plc_shipment import PlcParcelManifest, PlcShipment
from xw_office.models.shipping_ledger import ShippingChange
from xw_office.repositories.shipping_ledger import Scope, fingerprint, lock

KIND = "allocation_reversal"
History = list[tuple[str, list[dict[str, Any]]]]


@dataclass(frozen=True)
class Reversal:
    shipment: str
    package: int
    lines: tuple[str, ...]
    proof: str
    reason: str


def _records(session: Session, scope: Scope) -> dict[tuple[str, int, str], dict[str, Any]]:
    rows = session.scalars(select(ShippingChange.payload).where(
        ShippingChange.scope == scope.key, ShippingChange.kind == KIND
    ))
    offsets = {}
    for raw in rows:
        record = json.loads(raw)
        key = (record["shipment"], record["package"], record["line_id"])
        if key in offsets:
            raise ValueError("Doppelte Gegenbuchung prüfen")
        offsets[key] = record
    return offsets


def _offset(item: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    if record["original"] != fingerprint(item):
        raise ValueError("Gegenbuchung passt nicht zum ursprünglichen Paketinhalt")
    for field in ("base", "bonus", "quantity"):
        if record[field] != -item[field]:
            raise ValueError("Widersprüchliche Gegenbuchung")
    # Keep the original identity and any consumed release token.
    return {**item, "base": 0, "bonus": 0, "quantity": 0}


def _adjusted_rows(shipment: PlcShipment, parcel: PlcParcelManifest | None,
                   offsets: dict[tuple[str, int, str], dict[str, Any]]) -> list[dict[str, Any]]:
    if parcel is None:
        return []
    rows: list[dict[str, Any]] = json.loads(parcel.contents_json or "[]")
    for index, item in enumerate(rows):
        key = (str(shipment.id), parcel.package_number, item.get("line_id", ""))
        if key in offsets:
            rows[index] = _offset(item, offsets.pop(key))
    return rows


def history(session: Session, scope: Scope, exclude_key: str = "", *, include_pending: bool = False) -> History:
    query = select(PlcShipment, PlcParcelManifest).outerjoin(
        PlcParcelManifest, PlcParcelManifest.shipment_id == PlcShipment.id
    ).where(
        PlcShipment.tenant == scope.tenant, PlcShipment.invoice_id == scope.invoice_id,
        PlcShipment.mode == scope.mode, PlcShipment.status != "failed",
    )
    query = query.order_by(PlcShipment.id, PlcParcelManifest.package_number)
    offsets = _records(session, scope)
    result: History = []
    include_pending = include_pending | bool(exclude_key)
    for shipment, parcel in session.execute(query):
        rows = _adjusted_rows(shipment, parcel, offsets)
        if shipment.request_key != exclude_key:
            status = "pending" if include_pending and shipment.recovery_json else shipment.status
            result.append((status, rows))
    if offsets:
        raise ValueError("Gegenbuchung ohne ursprüngliche Zuordnung")
    return result


def _eligible(session: Session, scope: Scope, change: Reversal) -> list[dict[str, Any]]:
    from xw_office.services.plc.allocation import check_reservation

    raw = session.scalar(select(PlcParcelManifest.contents_json).join(
        PlcShipment, PlcShipment.id == PlcParcelManifest.shipment_id
    ).where(
        PlcShipment.id == UUID(change.shipment), PlcShipment.tenant == scope.tenant,
        PlcShipment.mode == scope.mode, PlcShipment.invoice_id == scope.invoice_id,
        PlcShipment.status.in_(("created", "print_queued", "printed")), PlcShipment.recovery_json == "",
        PlcParcelManifest.package_number == change.package,
    ))
    items = json.loads(raw or "[]")
    check_reservation([items], [])
    selection = [item for item in items if item["line_id"] in change.lines]
    if len(selection) != len(change.lines) or len(set(change.lines)) != len(change.lines):
        raise ValueError("Position fehlt oder ist mehrfach zugeordnet")
    return selection


def reverse(session: Session, scope: Scope, change: Reversal) -> None:
    if scope.mode != "LIVE" or not all((change.lines, change.proof.strip(), change.reason.strip())):
        raise ValueError("LIVE-Zuordnung, Beleg und Begründung erforderlich")
    lock(session, f"plc-invoice:{scope.tenant}:{scope.invoice_id}")
    existing = _records(session, scope)
    timestamp = datetime.now(timezone.utc).isoformat()
    selected = _eligible(session, scope, change)
    for item in selected:
        key = (change.shipment, change.package, item["line_id"])
        if key in existing:
            raise ValueError("Position bereits gegengebucht")
    for item in selected:
        data = {
            "shipment": change.shipment, "package": change.package, "line_id": item["line_id"],
            "source": item["source"], "order_id": item["order_id"], "original": fingerprint(item),
            "base": -item["base"], "bonus": -item["bonus"], "quantity": -item["quantity"],
            "proof": change.proof.strip(), "reason": change.reason.strip(), "time": timestamp,
        }
        session.add(ShippingChange(scope=scope.key, kind=KIND, payload=json.dumps(data, ensure_ascii=False)))
