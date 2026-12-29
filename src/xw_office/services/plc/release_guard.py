"""Validate a replacement against the shared history under the invoice lock."""
from collections import Counter
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from xw_office.models.shipping_ledger import ShippingChange
from xw_office.repositories.shipping_adjustments import History, history
from xw_office.repositories.shipping_print import check_print_state
from xw_office.repositories.shipping_ledger import Scope, ShippingLedger, fingerprint
from xw_office.services.plc.allocation import progress


def known_history(rows: History) -> History:
    # Only completed legacy records without a manifest may be skipped.
    return [(status, items) for status, items in rows if items or status not in {"created", "print_queued", "printed"}]


def invoice_lock(scope: Scope) -> str:
    return f"plc-invoice:{scope.tenant}:{scope.invoice_id}"


def _state(session: Session, scope: Scope, rows: History,
           seen: list[dict[str, Any]] | None = None) -> str:
    matches = session.scalars(select(ShippingChange.payload).where(
        ShippingChange.scope == scope.key, ShippingChange.kind == "match"
    ).order_by(ShippingChange.id))
    records = list(matches)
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
