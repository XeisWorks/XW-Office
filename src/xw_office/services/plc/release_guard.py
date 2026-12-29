"""Validate a replacement against the shared history under the invoice lock."""
from collections import Counter
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from xw_office.models.shipping_ledger import ShippingChange
from xw_office.models.plc_shipment import PlcParcelManifest, PlcShipment
from xw_office.repositories.shipping_adjustments import History, history
from xw_office.repositories.shipping_print import check_print_state
from xw_office.repositories.shipping_ledger import Scope, ShippingLedger, fingerprint
from xw_office.services.plc.allocation import progress


def known_history(rows: History) -> History:
    # Only completed legacy records without a manifest may be skipped.
    return [(status, items) for status, items in rows if items or status not in {"created", "print_queued", "printed"}]


def invoice_lock(scope: Scope) -> str:
    return f"plc-invoice:{scope.tenant}:{scope.invoice_id}"


def _matches(session: Session, scope: Scope) -> list[str]:
    return list(session.scalars(select(ShippingChange.payload).where(
        ShippingChange.scope == scope.key, ShippingChange.kind == "match"
    ).order_by(ShippingChange.id)))


def _documented(session: Session, scope: Scope) -> Counter[tuple[Any, ...]]:
    parcels = session.scalars(select(PlcParcelManifest).join(PlcShipment).where(
        PlcShipment.tenant == scope.tenant, PlcShipment.invoice_id == scope.invoice_id,
        PlcShipment.mode == scope.mode, PlcShipment.status.in_(("created", "print_queued", "printed")),
        PlcParcelManifest.packing_pdf_sha256 != "",
    ))
    return Counter(
        (parcel.packing_pdf_sha256, parcel.package_number, item["line_id"], item["base"], item["bonus"])
        for parcel in parcels for item in json.loads(parcel.contents_json)
    )


def check_automatic(session: Session, scope: Scope) -> None:
    """Only corroborated evidence may coexist with automatic packing."""
    matches = _matches(session, scope)
    if not matches:
        return
    latest = {}
    for raw in matches:
        match = json.loads(raw)
        location = (match.get("delivery") or match["document"], match["parcel"], match["line_id"])
        latest[location] = match
    documented = _documented(session, scope)
    for match in latest.values():
        key = (match["document"], match["parcel"], match["line_id"], match["base"], match["bonus"])
        if documented[key] != 1:
            raise ValueError("Artikelabgleich unklar · Belege prüfen und weitere Lieferung separat freigeben")


def _state(session: Session, scope: Scope, rows: History,
           seen: list[dict[str, Any]] | None = None) -> str:
    records = _matches(session, scope)
    if seen is not None and seen != [json.loads(payload) for payload in records]:
        raise ValueError("Artikelabgleich geändert · Belege erneut öffnen")
    return fingerprint(rows, records)


def record(ledger: ShippingLedger, scope: Scope, approval: dict[str, Any]) -> None:
    if scope.mode != "LIVE":
        raise ValueError("Freigabe nur für LIVE")
    with ledger.transaction(invoice_lock(scope)) as session:
        check_print_state(session, scope.key)
        rows = history(session, scope, include_pending=True)
        sent, _ = progress(known_history(rows))
        _check_order(rows, approval, sent)
        approval["history"] = _state(session, scope, rows, approval.pop("seen", None))
        session.add(ShippingChange(scope=scope.key, kind="release", payload=json.dumps(approval, ensure_ascii=False)))


def _check_order(rows: History, approval: dict[str, Any], sent: Counter[str]) -> None:
    ordered = approval["ordered"]
    for _, items in rows:
        _check_items(items, approval)
    for line, count in approval["selected"].items():
        if sent[line] + count > ordered[line]:
            raise ValueError("Menge bereits angerechnet")


def _check_items(items: list[dict[str, Any]], approval: dict[str, Any]) -> None:
    for item in items:
        if item["order_id"] != approval["order_id"]:
            raise ValueError("Auftragsherkunft geändert")
        if item["ordered"] != approval["ordered"].get(item["line_id"]):
            raise ValueError("Bestellmenge geändert")


def verify(session: Session, scope: Scope, approval: dict[str, Any], rows: History) -> None:
    check_print_state(session, scope.key)
    if approval.get("history") != _state(session, scope, rows):
        raise ValueError("Versandstand geändert · Freigabe erneut prüfen")
