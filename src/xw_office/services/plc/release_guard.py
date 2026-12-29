"""Validate a replacement against the shared history under the invoice lock."""
from collections import Counter
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from xw_office.models.shipping_ledger import ShippingChange, ShippingDocument, ShippingPrint
from xw_office.repositories.shipping_adjustments import History, history
from xw_office.repositories.shipping_ledger import Scope, ShippingLedger, fingerprint
from xw_office.services.plc.allocation import progress


def known_history(rows: History) -> History:
    # Only completed legacy records without a manifest may be skipped.
    return [(status, items) for status, items in rows if items or status not in {"created", "print_queued", "printed"}]


def check_print_state(session: Session, scope: Scope) -> None:
    pending = select(ShippingPrint.claim).join(ShippingDocument).where(
        ShippingDocument.scope == scope.key, ShippingPrint.job_id.is_(None)
    )
    if session.scalar(pending.limit(1)) is not None:
        raise ValueError("Druckausgang unklar · Warteschlange prüfen")


def record(ledger: ShippingLedger, scope: Scope, approval: dict[str, Any]) -> None:
    if scope.mode != "LIVE":
        raise ValueError("Freigabe nur für LIVE")
    with ledger.transaction(f"plc-invoice:{scope.tenant}:{scope.invoice_id}") as session:
        check_print_state(session, scope)
        rows = history(session, scope, include_pending=True)
        sent, _ = progress(known_history(rows))
        _check_order(rows, approval, sent)
        approval["history"] = fingerprint(rows)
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
    check_print_state(session, scope)
    if approval.get("history") != fingerprint(rows):
        raise ValueError("Versandstand geändert · Freigabe erneut prüfen")
