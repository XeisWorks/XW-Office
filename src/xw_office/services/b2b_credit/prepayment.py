"""Shared B2B prepayment policy and durable case state.

The existing PostgreSQL SettingKV repository provides atomic mutations across PCs.
No customer or payment data is persisted in local configuration files.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, cast, TypeVar
from collections.abc import Callable
from zoneinfo import ZoneInfo

from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.clearing.booking_store import ClearingBookingStore
from xw_office.services.clearing.models import ClearingCandidate, MatchStatus, TransactionKind

T = TypeVar("T")

KEY = "b2b_credit.prepayment.v1"
BLOCKED = frozenset({"REVIEW_REQUIRED", "PREPARING", "SEND_UNKNOWN", "AWAITING_PAYMENT", "PAYMENT_REVIEW", "NEEDS_REVIEW", "CANCELLED"})
TRANSITIONS = {
    "REVIEW_REQUIRED": {"PREPARING", "NEEDS_REVIEW", "CANCELLED"},
    "PREPARING": {"AWAITING_PAYMENT", "SEND_UNKNOWN", "NEEDS_REVIEW", "REVIEW_REQUIRED", "CANCELLED"},
    "SEND_UNKNOWN": {"AWAITING_PAYMENT", "NEEDS_REVIEW", "REVIEW_REQUIRED", "CANCELLED"},
    "AWAITING_PAYMENT": {"PAYMENT_REVIEW", "PAID_READY", "NEEDS_REVIEW", "CANCELLED"},
    "PAYMENT_REVIEW": {"PAYMENT_REVIEW", "AWAITING_PAYMENT", "PAID_READY", "NEEDS_REVIEW", "CANCELLED"},
    "PAID_READY": {"FULFILLING", "NEEDS_REVIEW", "CANCELLED"},
    "FULFILLING": {"COMPLETED", "NEEDS_REVIEW", "CANCELLED"},
    "NEEDS_REVIEW": {"REVIEW_REQUIRED", "AWAITING_PAYMENT", "CANCELLED"},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decode(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {"policies": {}, "cases": {}}
    data = json.loads(raw)
    if not isinstance(data, dict) or not all(isinstance(data.get(k), dict) for k in ("policies", "cases")):
        raise RuntimeError("Vorkasse-Daten sind ungültig")
    for key, policy in data["policies"].items():
        if not key or not isinstance(policy, dict) or type(policy.get("required")) is not bool:
            raise RuntimeError("Vorkasse-Kundenregel ist ungueltig")
    allowed_states = set(TRANSITIONS) | {"COMPLETED", "CANCELLED"}
    for key, case in data["cases"].items():
        if (not isinstance(case, dict) or case.get("invoice_id") != key or case.get("state") not in allowed_states
                or not all(case.get(field) for field in ("contact_id", "order_id", "order_number", "order_date", "due_date", "amount", "currency"))
                or not isinstance(case.get("history"), list)):
            raise RuntimeError("Vorkasse-Fall ist ungueltig")
        if money(case["amount"]) <= 0:
            raise RuntimeError("Vorkasse-Betrag ist ungueltig")
        date.fromisoformat(case["due_date"])
    return data


def money(value: object) -> Decimal:
    try:
        result = Decimal(str(value))
        if not result.is_finite() or result != result.quantize(Decimal("0.01")):
            raise ValueError("Ungültiger Betrag")
        return result
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Ungültiger Betrag") from exc


def vienna_today() -> date:
    return datetime.now(ZoneInfo("Europe/Vienna")).date()


def due_date(order_date: str) -> str:
    return (date.fromisoformat(order_date) + timedelta(days=7)).isoformat()


def references(purpose: str, invoice_number: str, order_number: str) -> bool:
    """Match complete references, not arbitrary numeric substrings."""
    for ref in (invoice_number, order_number):
        if not ref:
            continue
        variants = [ref]
        if ref.upper().startswith("RE-"):
            variants.append(ref[3:])
        for variant in variants:
            if re.search(r"(?<![\w])" + re.escape(variant) + r"(?![\w])", purpose, re.IGNORECASE):
                return True
    return False


class PrepaymentStore:
    """Single atomic document keeps case and transaction uniqueness together."""

    def __init__(self, settings: SettingKvRepository) -> None:
        self._settings = settings

    def snapshot(self) -> dict[str, Any]:
        return _decode(self._settings.get_value_json(KEY))

    def _change(self, operation: Callable[[dict[str, Any]], T]) -> T:
        result = None

        def mutate(raw: str | None) -> str:
            nonlocal result
            data = _decode(raw)
            result = operation(data)
            return json.dumps(data, ensure_ascii=False, sort_keys=True)

        self._settings.mutate_value_json(KEY, mutate)
        return cast(T, result)

    def set_configuration(self, method_id: int, account_id: int, approved: bool) -> None:
        if method_id <= 0 or account_id <= 0:
            raise ValueError("Vorkasse-Konfiguration erfordert verifizierte IDs")
        def change(data: dict[str, Any]) -> None:
            previous = data.get("configuration") or {}
            if previous and (method_id != previous.get("method_id") or account_id != previous.get("bank_account_id")) and any(c["state"] not in {"COMPLETED", "CANCELLED", "REVIEW_REQUIRED"} for c in data["cases"].values()):
                raise RuntimeError("Zahlungsmethode und Bankkonto sind durch offene Vorkasse-Faelle gebunden")
            data["configuration"] = {"method_id": method_id, "bank_account_id": account_id, "invoice_approved": approved, "updated_at": _now()}
        self._change(change)

    def record_scan(self) -> None:
        def change(data: dict[str, Any]) -> None:
            data["last_scan_at"] = _now()
        self._change(change)

    def set_policy(self, contact_id: str, name: str, required: bool, *, wix_contact_id: str = "", reason: str = "") -> None:
        if not contact_id.strip():
            raise ValueError("sevdesk-Kontakt-ID fehlt")

        def change(data: dict[str, Any]) -> None:
            previous = data["policies"].get(contact_id) or {}
            history = list(previous.get("history") or [])
            history.append({"from": previous.get("required"), "to": required, "at": _now(), "reason": reason})
            data["policies"][contact_id] = {"name": name, "required": required, "wix_contact_id": wix_contact_id or previous.get("wix_contact_id", ""), "reason": reason, "updated_at": _now(), "history": history}

        self._change(change)

    def ensure_case(self, invoice_id: str, contact_id: str, order_id: str, order_number: str, order_date: str, amount: object, currency: str, *, customer: str = "", buyer_note: str = "", reason: str = "") -> dict[str, Any]:
        if not all((invoice_id, contact_id, order_id, order_number, currency)) or money(amount) <= 0:
            raise ValueError("Vorkasse-Falldaten unvollständig")

        def change(data: dict[str, Any]) -> dict[str, Any]:
            cases = data["cases"]
            if invoice_id in cases:
                return cast(dict[str, Any], cases[invoice_id])
            if any(c["order_id"] == order_id for c in cases.values()):
                raise RuntimeError("Wix-Bestellung ist bereits einer Vorkasse-Rechnung zugeordnet")
            case = {"invoice_id": invoice_id, "contact_id": contact_id, "order_id": order_id, "order_number": order_number, "order_date": order_date, "due_date": due_date(order_date), "amount": str(money(amount)), "currency": currency.upper(), "state": "REVIEW_REQUIRED", "updated_at": _now(), "history": [], "customer": customer, "buyer_note": buyer_note, "reason": reason}
            cases[invoice_id] = case
            return cast(dict[str, Any], case)

        return self._change(change)

    def extend_expired_deadline(self, invoice_id: str, new_date: str) -> None:
        due = date.fromisoformat(new_date)
        if due < vienna_today():
            raise ValueError("Neue Zahlungsfrist liegt in der Vergangenheit")
        def change(data: dict[str, Any]) -> None:
            case = data["cases"][invoice_id]
            if case["state"] != "REVIEW_REQUIRED" or date.fromisoformat(case["due_date"]) >= vienna_today():
                raise RuntimeError("Zahlungsfrist ist nicht zur Bearbeitung freigegeben")
            case["history"].append({"action": "deadline_override", "old": case["due_date"], "new": new_date, "at": _now()})
            case["due_date"] = new_date
            case["updated_at"] = _now()
        self._change(change)

    def transition(self, invoice_id: str, expected: str, target: str, **details: Any) -> dict[str, Any]:
        if target not in TRANSITIONS.get(expected, set()):
            raise ValueError(f"Ungültiger Vorkasse-Übergang: {expected} → {target}")
        immutable = {"invoice_id", "contact_id", "order_id", "order_number", "order_date", "amount", "currency", "state", "updated_at", "history"}
        if immutable.intersection(details):
            raise ValueError("Vorkasse-Identität darf nicht überschrieben werden")

        def change(data: dict[str, Any]) -> dict[str, Any]:
            case = data["cases"][invoice_id]
            if case["state"] != expected:
                raise RuntimeError("Vorkasse-Fall wurde inzwischen geändert")
            requested = {str(tx) for tx in details.get("transaction_ids", [])}
            if details.get("transaction_id"):
                requested.add(str(details["transaction_id"]))
            for key, other in data["cases"].items():
                if key == invoice_id:
                    continue
                assigned = {str(tx) for tx in other.get("transaction_ids", [])}
                if other.get("transaction_id"):
                    assigned.add(str(other["transaction_id"]))
                if requested.intersection(assigned):
                    raise RuntimeError("Banktransaktion ist bereits einer anderen Rechnung zugeordnet")
            case.update(details, state=target, updated_at=_now())
            case["history"].append({"from": expected, "to": target, "at": case["updated_at"]})
            return cast(dict[str, Any], case)

        return self._change(change)


class PrepaymentService:
    """Resolve real order/contact identities before allowing fulfillment."""

    def __init__(self, store: PrepaymentStore, invoices: Any, wix: Any) -> None:
        self.store = store
        self.invoices = invoices
        self.wix = wix

    def discover(self, summaries: list[Any]) -> dict[str, dict[str, Any]]:
        data = self.store.snapshot()
        policies = {key: row for key, row in data["policies"].items() if row.get("required")}
        blocked = {key: row for key, row in data["cases"].items() if row.get("state") in BLOCKED}
        if not policies:
            return blocked
        for summary in summaries:
            key = str(summary.id)
            if key in data["cases"]:
                continue
            invoice = self.invoices.fetch_invoice_by_id(key)
            contact = invoice.get("contact") or {}
            contact_id = str(contact.get("id") or "") if isinstance(contact, dict) else str(contact)
            if not contact_id:
                raise RuntimeError(f"Vorkasse-Prüfung: Kontakt-ID für Rechnung {key} fehlt")
            if contact_id not in policies:
                continue
            if not summary.order_reference:
                raise RuntimeError(f"Vorkasse: Wix-Bestellreferenz fehlt bei Rechnung {key}")
            order = self.wix.resolve_order(summary.order_reference)
            if not isinstance(order, dict) or not order.get("id"):
                raise RuntimeError(f"Vorkasse-Prüfung: Bestellung für Rechnung {key} fehlt")
            buyer = order.get("buyerInfo") or {}
            expected = policies[contact_id].get("wix_contact_id")
            if expected and str(buyer.get("contactId") or "") != expected:
                raise RuntimeError(f"Vorkasse-Prüfung: abweichende Wix-Kontakt-ID für {key}")
            # A confirmed full Wix payment needs no additional bank transfer.
            payment = self.wix.fetch_order_payment_details(str(order["id"]))
            if str((payment or {}).get("paymentStatus") or "").upper() == "PAID" and str(order.get("paymentStatus") or "").upper() == "PAID":
                try:
                    if money(payment.get("amount")) == money(invoice.get("sumGross")):
                        continue
                except ValueError:
                    pass
            timestamp = datetime.fromisoformat(str(order.get("createdDate") or "").replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                raise RuntimeError("Wix-Bestelldatum ohne Zeitzone")
            order_date = timestamp.astimezone(ZoneInfo("Europe/Vienna")).date().isoformat()
            blocked[key] = self.store.ensure_case(key, contact_id, str(order["id"]), summary.order_reference, order_date, invoice.get("sumGross"), str(invoice.get("currency") or ""),
                customer=str(policies[contact_id].get("name") or contact_id), buyer_note=str(order.get("buyerNote") or ""), reason=str(policies[contact_id].get("reason") or ""))
        return blocked

    def assert_allowed(self, summary: Any) -> None:
        if str(summary.id) in self.discover([summary]):
            raise RuntimeError("Vorkasse: Zahlung noch nicht bestätigt")


    def payment_candidates(self, account_id: int) -> list[dict[str, Any]]:
        cases = [c for c in self.store.snapshot()["cases"].values() if c["state"] in {"AWAITING_PAYMENT", "PAYMENT_REVIEW"}]
        if not cases:
            return []
        if account_id <= 0:
            raise RuntimeError("Vorkasse-Bankkonto ist nicht konfiguriert")
        account = self.invoices.get_prepayment_bank_account(account_id)
        if str(account.get("currency") or "").upper() != "EUR":
            raise RuntimeError("Vorkasse-Bankkonto ist nicht in EUR")
        start = datetime.fromisoformat(min(c["order_date"] for c in cases)).replace(tzinfo=timezone.utc) - timedelta(days=2)
        rows = self.invoices.list_prepayment_transactions(account_id, start)
        existing_ids = {str(tx.get("id")) for tx in rows}
        externally_linked: dict[str, set[str]] = {}
        active_cases = []
        for case in cases:
            raw = self.invoices.fetch_invoice_by_id(case["invoice_id"])
            if str(raw.get("status")) == "1001":
                self.store.transition(case["invoice_id"], case["state"], "CANCELLED", reconciliation="sevdesk-Storno live verifiziert")
                continue
            active_cases.append(case)
            if str(raw.get("status")) == "1000":
                links = self.invoices.get_invoice_check_account_transactions(int(case["invoice_id"]))
                externally_linked[case["invoice_id"]] = {str(tx.get("id")) for tx in links}
                for tx_id in externally_linked[case["invoice_id"]] - existing_ids:
                    tx = self.invoices.get_check_account_transaction_by_id(int(tx_id))
                    if str((tx.get("checkAccount") or {}).get("id")) == str(account_id):
                        rows.append(tx)
                        existing_ids.add(tx_id)
        candidates = []
        grouped_ids = set()
        for case in active_cases:
            linked_ids = externally_linked.get(case["invoice_id"], set())
            if len(linked_ids) < 2:
                continue
            linked_rows = [tx for tx in rows if str(tx.get("id")) in linked_ids]
            if (len(linked_rows) == len(linked_ids) and all(money(tx.get("amount")) > 0 for tx in linked_rows)
                    and sum((money(tx["amount"]) for tx in linked_rows), Decimal(0)) == money(case["amount"])):
                candidates.append({"case": case, "transactions": linked_rows, "transaction": {"id": ", ".join(sorted(linked_ids)), "amount": case["amount"]},
                    "unique": True, "exact": True, "already_linked": True})
                grouped_ids.add(case["invoice_id"])
        for tx in rows:
            if money(tx.get("amount")) <= 0:
                continue
            matches = [c for c in active_cases if references(str(tx.get("paymtPurpose") or ""), str(c.get("invoice_number") or ""), c["order_number"]) or str(tx.get("id")) in externally_linked.get(c["invoice_id"], set())]
            for case in matches:
                if case["invoice_id"] in grouped_ids:
                    continue
                candidates.append({"case": case, "transaction": tx, "unique": len(matches) == 1,
                    "exact": money(tx["amount"]) == money(case["amount"]), "already_linked": str(tx.get("id")) in externally_linked.get(case["invoice_id"], set())})
        counts: dict[str, int] = {}
        for candidate in candidates:
            key = candidate["case"]["invoice_id"]
            counts[key] = counts.get(key, 0) + 1
        for candidate in candidates:
            if counts[candidate["case"]["invoice_id"]] != 1:
                candidate["unique"] = False
        self.store.record_scan()
        return candidates

    def confirm_payment(self, invoice_id: str, transaction_id: int, account_id: int) -> None:
        with self.store._settings.advisory_lock(f"b2b-prepayment-booking:{account_id}"):
            self._confirm_payment(invoice_id, transaction_id, account_id)

    def _confirm_payment(self, invoice_id: str, transaction_id: int, account_id: int) -> None:
        case = self.store.snapshot()["cases"][invoice_id]
        account = self.invoices.get_prepayment_bank_account(account_id)
        if str(account.get("currency") or "").upper() != case["currency"]:
            raise RuntimeError("Waehrung des Vorkasse-Bankkontos stimmt nicht ueberein")
        if case["state"] not in {"AWAITING_PAYMENT", "PAYMENT_REVIEW"}:
            raise RuntimeError("Vorkasse-Fall ist nicht zur Zahlungsprüfung bereit")
        raw = self.invoices.fetch_invoice_by_id(invoice_id)
        tx = self.invoices.get_check_account_transaction_by_id(transaction_id)
        if str(raw.get("status")) not in {"200", "300", "1000"} or str(raw.get("invoiceNumber")) != case.get("invoice_number"):
            raise RuntimeError("Rechnungsstatus oder Rechnungsnummer hat sich geändert")
        if money(raw.get("sumGross")) != money(case["amount"]) or str(raw.get("currency") or "").upper() != case["currency"]:
            raise RuntimeError("Rechnungsbetrag oder Währung hat sich geändert")
        linked = self.invoices.get_invoice_check_account_transactions(int(invoice_id))
        linked_ids = {str(row.get("id")) for row in linked}
        tx_account = tx.get("checkAccount") or {}
        if str(tx_account.get("id")) != str(account_id) or money(tx.get("amount")) != money(case["amount"]) or str(tx.get("id")) != str(transaction_id):
            raise RuntimeError("Bankkonto oder Betrag stimmt nicht überein")
        # Check all waiting cases again rather than trusting the UI's stale candidate.
        purpose = str(tx.get("paymtPurpose") or "")
        matches = [c for c in self.store.snapshot()["cases"].values() if references(purpose, str(c.get("invoice_number") or ""), c["order_number"])]
        if (matches and (len(matches) != 1 or matches[0]["invoice_id"] != invoice_id)) or (not matches and str(transaction_id) not in linked_ids):
            raise RuntimeError("Zahlungsreferenz nicht eindeutig")
        if case["currency"] != "EUR" or (tx.get("currency") and str(tx["currency"]).upper() != case["currency"]):
            raise RuntimeError("Währung des Bankumsatzes nicht verifiziert")
        already_paid = str(raw.get("status")) == "1000"
        if already_paid and str(transaction_id) not in linked_ids:
            raise RuntimeError("Rechnung wurde mit anderer Zahlung verbucht")
        if not already_paid and (str(tx.get("status")) != "100" or linked_ids):
            raise RuntimeError("Teilzahlung oder bereits zugeordnete Transaktion: manuell prüfen")
        # Persist assignment before booking; a retry must reconcile, not create another payment.
        if case.get("transaction_id") and str(case["transaction_id"]) != str(transaction_id):
            raise RuntimeError("Andere Transaktion wurde bereits zur Prüfung registriert")
        self.store.transition(invoice_id, case["state"], "PAYMENT_REVIEW", transaction_id=transaction_id)
        booking_store = ClearingBookingStore(self.store._settings)
        reservation = None
        row = None
        if not already_paid:
            raw_date = str(tx.get("valueDate") or tx.get("entryDate") or "")
            booking_date = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            if booking_date.tzinfo is None:
                raise RuntimeError("Bankbuchungsdatum ohne Zeitzone")
            row = ClearingCandidate(candidate_id=f"sepa-{transaction_id}", provider="sepa", kind=TransactionKind.SEPA,
                provider_ref=str(transaction_id), order_number=case["order_number"], invoice_id=int(invoice_id),
                invoice_number=case["invoice_number"], customer="", amount=money(case["amount"]), payment_date=booking_date,
                status=MatchStatus.READY, reason="Vorkasse", selected=True, account_id=account_id, transaction_id=transaction_id)
            reservation = booking_store.claim(row)
            if reservation.state == "completed":
                raise RuntimeError("Buchungsledger meldet bereits gebucht, sevdesk jedoch nicht")
            self.invoices.book_invoice_with_transaction(int(invoice_id), float(money(case["amount"])),
                check_account_id=account_id, transaction_id=transaction_id, booking_date=int(booking_date.timestamp()))
        verified = self.invoices.fetch_invoice_by_id(invoice_id)
        verified_links = self.invoices.get_invoice_check_account_transactions(int(invoice_id))
        if str(verified.get("status")) != "1000" or str(transaction_id) not in {str(row.get("id")) for row in verified_links}:
            raise RuntimeError("Zahlungsbuchung nicht abschließend verifiziert")
        if row is not None and reservation is not None:
            booking_store.checkpoint(row, reservation, state="completed", transaction_id=transaction_id)
        self.store.transition(invoice_id, "PAYMENT_REVIEW", "PAID_READY", transaction_id=transaction_id, payment_confirmed_at=_now())


    def confirm_linked_payments(self, invoice_id: str, transaction_ids: list[int], account_id: int) -> None:
        """Accept a fully paid invoice with multiple real linked bank credits; never book again."""
        with self.store._settings.advisory_lock(f"b2b-prepayment-booking:{account_id}"):
            case = self.store.snapshot()["cases"][invoice_id]
            if case["state"] not in {"AWAITING_PAYMENT", "PAYMENT_REVIEW"}:
                raise RuntimeError("Vorkasse-Fall nicht zur Zahlungspruefung bereit")
            account = self.invoices.get_prepayment_bank_account(account_id)
            if str(account.get("currency") or "").upper() != case["currency"]:
                raise RuntimeError("Waehrung des Kontos stimmt nicht")
            ids = {str(tx) for tx in transaction_ids}
            if len(ids) < 2:
                raise ValueError("Mehrere eindeutig verknuepfte Zahlungen erforderlich")
            raw = self.invoices.fetch_invoice_by_id(invoice_id)
            links = self.invoices.get_invoice_check_account_transactions(int(invoice_id))
            if (str(raw.get("status")) != "1000" or str(raw.get("invoiceNumber")) != case.get("invoice_number")
                    or money(raw.get("sumGross")) != money(case["amount"]) or str(raw.get("currency")) != case["currency"]
                    or ids != {str(tx.get("id")) for tx in links}):
                raise RuntimeError("Verknuepfte Zahlung stimmt nicht mit Rechnung ueberein")
            total = Decimal(0)
            for tx_id in ids:
                tx = self.invoices.get_check_account_transaction_by_id(int(tx_id))
                amount = money(tx.get("amount"))
                if (str(tx.get("id")) != tx_id or str((tx.get("checkAccount") or {}).get("id")) != str(account_id)
                        or amount <= 0 or str(tx.get("status")) not in {"200", "400"}):
                    raise RuntimeError("Bankumsatz nicht als verknuepfte Gutschrift bestaetigt")
                total += amount
            if total != money(case["amount"]):
                raise RuntimeError("Summe der Bankgutschriften stimmt nicht")
            self.store.transition(invoice_id, case["state"], "PAID_READY", transaction_ids=sorted(ids), payment_confirmed_at=_now())

    def verify_paid_case(self, case: dict[str, Any]) -> None:
        raw = self.invoices.fetch_invoice_by_id(case["invoice_id"])
        links = self.invoices.get_invoice_check_account_transactions(int(case["invoice_id"]))
        ids = {str(tx) for tx in case.get("transaction_ids", [])} or {str(case.get("transaction_id"))}
        if (str(raw.get("status")) != "1000" or str(raw.get("invoiceNumber")) != case.get("invoice_number")
                or money(raw.get("sumGross")) != money(case["amount"])
                or str(raw.get("currency") or "").upper() != case["currency"]
                or not ids.issubset({str(row.get("id")) for row in links})):
            raise RuntimeError("Vorkasse-Zahlungsnachweis hat sich geändert")
