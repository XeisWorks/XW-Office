"""Payment clearing between Stripe/Mollie/Wix and sevDesk."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Callable
from uuid import UUID
from zoneinfo import ZoneInfo

from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.flow_api.refunds import FlowRefundsClient
from xw_office.services.clearing.b2b_reference import extract_b2b_invoice_numbers
from xw_office.services.clearing.booking import book_batch
from xw_office.services.clearing.booking_store import ClearingBookingStore
from xw_office.services.clearing.gateways import (
    MollieClearingGateway,
    SevdeskClearingGateway,
    StripeClearingGateway,
    WixClearingGateway,
    purpose_provider_ref,
    transaction_duplicate_key,
)
from xw_office.services.clearing.models import (
    BookingBatchResult,
    BookingItemResult,
    ClearingAnalysis,
    ClearingCandidate,
    ClearingDuplicateKey,
    ClearingSkipReason,
    InvoiceRecord,
    MatchStatus,
    ProviderTransaction,
    ResetBatchResult,
    ResetItemResult,
    SevdeskTransaction,
    TransactionKind,
    money,
)

logger = logging.getLogger(__name__)
VIENNA = ZoneInfo("Europe/Vienna")
_QUEUE_MOLLIE_KEY = "daily_business.queue.mollie"
_ORDER_NUMBER = re.compile(r"(?<!\d)(\d{5})(?!\d)")
_CLEARING_PURPOSE_KIND = re.compile(r"\|\s*(?:PAYMENT|PAYOUT|REFUND)\s*$", re.IGNORECASE)


def default_clearing_history_dir() -> Path:
    return Path(__file__).resolve().parents[4] / "state" / "clearing_runs"


@dataclass(frozen=True)
class ClearingRow:
    """Compatibility row for the former daily-business queue."""

    ref: str
    customer: str
    amount: str
    status: str
    note: str


def _order_number(value: object) -> str:
    text = str(value or "").strip()
    if text.isdigit() and 3 <= len(text) <= 10:
        return text
    matches = set(_ORDER_NUMBER.findall(text))
    return next(iter(matches)) if len(matches) == 1 else ""


def _wix_uuid(value: str) -> bool:
    try:
        return str(UUID(value)) == value.lower()
    except (ValueError, AttributeError):
        return False


def _invoice_number(value: object) -> str:
    """Normalize a sevDesk invoice number for an exact identity comparison."""
    return str(value or "").strip().upper()


def _is_direct_b2b_match(row: ClearingCandidate, invoice: InvoiceRecord) -> bool:
    """Return whether a SEPA row refers directly to a sevDesk invoice number.

    B2B bank transfers carry a number such as ``RE-261234`` in their purpose,
    rather than a Wix order number. They must therefore be verified against
    ``invoice_number`` and not against the Wix reference field.
    """
    return (
        row.kind == TransactionKind.SEPA
        and bool(_invoice_number(row.order_number))
        and _invoice_number(row.order_number) == _invoice_number(invoice.invoice_number)
    )


def _is_clearing_transaction(row: SevdeskTransaction) -> bool:
    """Limit recovery resets to transactions created by this clearing workflow."""
    return bool(purpose_provider_ref(row.purpose) and _CLEARING_PURPOSE_KIND.search(row.purpose))


def _candidate_id(tx: ProviderTransaction) -> str:
    return hashlib.sha256(tx.stable_key.encode("utf-8")).hexdigest()[:20]


def _run_id(value: datetime) -> str:
    return value.isoformat().replace(":", "-").replace(".", "-")


def _json_value(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, (MatchStatus, TransactionKind)):
        return value.value
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return value


def _candidate_to_dict(row: ClearingCandidate) -> dict[str, object]:
    return {
        "candidate_id": row.candidate_id,
        "provider": row.provider,
        "kind": row.kind.value,
        "provider_ref": row.provider_ref,
        "order_number": row.order_number,
        "invoice_id": row.invoice_id,
        "invoice_number": row.invoice_number,
        "customer": row.customer,
        "amount": f"{row.amount:.2f}",
        "payment_date": row.payment_date.isoformat(),
        "status": row.status.value,
        "reason": row.reason,
        "selected": row.selected,
        "account_id": row.account_id,
        "transaction_id": row.transaction_id,
        "stable_key": row.stable_key,
        "skip_reason": row.skip_reason.value if row.skip_reason is not None else None,
        "credit_note_id": row.credit_note_id,
        "wix_refund_id": row.wix_refund_id,
    }


def _booking_item_to_dict(item: BookingItemResult) -> dict[str, object]:
    return {
        "candidate_id": item.candidate_id,
        "success": item.success,
        "status": item.status.value,
        "message": item.message,
        "transaction_id": item.transaction_id,
    }


def _provider_for_duplicate(row: ProviderTransaction | ClearingCandidate) -> str:
    return "payout" if row.kind == TransactionKind.PAYOUT else row.provider


def _duplicate_key_for_provider(tx: ProviderTransaction) -> ClearingDuplicateKey:
    return ClearingDuplicateKey(
        kind=tx.kind,
        provider=_provider_for_duplicate(tx),
        provider_ref=tx.provider_ref,
        value_date=tx.created_at.date().isoformat(),
        amount=tx.amount,
    )


def _duplicate_key_for_candidate(row: ClearingCandidate) -> ClearingDuplicateKey:
    return ClearingDuplicateKey(
        kind=row.kind,
        provider=_provider_for_duplicate(row),
        provider_ref=row.provider_ref,
        value_date=row.payment_date.date().isoformat(),
        amount=row.amount,
    )


class PaymentClearingService:
    """Read-only analysis and explicitly confirmed, idempotent batch booking."""

    def __init__(
        self,
        settings_repo: SettingKvRepository | None = None,
        *,
        stripe: StripeClearingGateway | None = None,
        mollie: MollieClearingGateway | None = None,
        wix: WixClearingGateway | None = None,
        sevdesk: SevdeskClearingGateway | None = None,
        refunds: FlowRefundsClient | None = None,
        history_dir: Path | None = None,
        sepa_lookback_days: int = 90,
        b2b_year_prefixes: Sequence[str] = ("24", "25", "26", "27"),
    ) -> None:
        self._repo = settings_repo
        self._booking_store = ClearingBookingStore(settings_repo) if settings_repo is not None else None
        self._stripe = stripe
        self._mollie = mollie
        self._wix = wix
        self._sevdesk = sevdesk
        self._refunds = refunds
        self._history_dir = history_dir or default_clearing_history_dir()
        self._sepa_lookback_days = max(1, int(sepa_lookback_days))
        self._b2b_year_prefixes = tuple(b2b_year_prefixes)

    def describe(self) -> str:
        return (
            "Stripe, Mollie und SEPA automatisch mit Wix-Bestellungen und "
            "sevDesk-Rechnungen abgleichen und gesammelt buchen."
        )

    def is_configured(self) -> bool:
        return self._sevdesk is not None and self._wix is not None and (
            self._stripe is not None or self._mollie is not None
        )

    def analyze(
        self,
        start_date: date,
        end_date: date,
        *,
        progress: Callable[[int, str], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> ClearingAnalysis:
        """Build a read-only clearing result. No external write is performed."""
        if self._sevdesk is None:
            raise RuntimeError("sevDesk-Clearing ist nicht konfiguriert.")
        start = datetime.combine(start_date, time.min, tzinfo=VIENNA)
        end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=VIENNA)
        if start >= end:
            raise ValueError("Der Start muss vor dem Ende liegen.")

        warnings: list[str] = []
        if self._repo is None:
            warnings.append(
                "Keine PostgreSQL-Persistenz: PC-uebergreifender Buchungsschutz "
                "und zentrale Clearing-Protokolle sind nicht verfuegbar."
            )
        started_at = datetime.now(VIENNA)
        run_id = _run_id(started_at)
        provider_rows: list[ProviderTransaction] = []
        providers = (("Stripe", self._stripe), ("Mollie", self._mollie))
        for index, (label, gateway) in enumerate(providers, start=1):
            if cancelled and cancelled():
                raise RuntimeError("Clearing-Analyse abgebrochen.")
            if progress:
                progress(index * 10, f"{label}-Daten laden")
            if gateway is None or not gateway.available():
                warnings.append(f"{label} ist nicht konfiguriert.")
                continue
            try:
                provider_rows.extend(gateway.fetch(start, end))
            except Exception as exc:
                logger.exception("%s clearing read failed", label)
                warnings.append(f"{label}-Daten konnten nicht geladen werden: {exc}")
            else:
                gateway_warning = str(getattr(gateway, "last_warning", "") or "")
                if gateway_warning:
                    warnings.append(gateway_warning)

        if cancelled and cancelled():
            raise RuntimeError("Clearing-Analyse abgebrochen.")
        if progress:
            progress(35, "Wix-Bestellungen und Zahlungsreferenzen laden")
        provider_map: dict[str, str] = {}
        blocked_wix_refs: set[str] = set()
        wix_lookup_complete = True
        if self._wix is not None and self._wix.available():
            try:
                provider_map, _ = self._wix.provider_map(start - timedelta(days=10), end)
                wix_lookup_complete = bool(getattr(self._wix, "lookup_complete", True))
                blocked_wix_refs.update(getattr(self._wix, "blocked_reference_ids", ()))
                wix_warning = str(getattr(self._wix, "last_warning", "") or "")
                if wix_warning:
                    warnings.append(wix_warning)
                delayed_payments = [
                    tx for tx in provider_rows
                    if (tx.provider == "mollie" or tx.kind == TransactionKind.REFUND)
                    and tx.kind != TransactionKind.PAYOUT
                    and not tx.order_number
                    and not any(
                        ref in provider_map
                        for ref in (tx.provider_ref, tx.provider_order_id, *tx.provider_reference_ids)
                    )
                ]
                if delayed_payments:
                    if cancelled and cancelled():
                        raise RuntimeError("Clearing-Analyse abgebrochen.")
                    older_map, _ = self._wix.provider_map(
                        start - timedelta(days=self._sepa_lookback_days),
                        start - timedelta(days=10),
                    )
                    wix_lookup_complete = wix_lookup_complete and bool(
                        getattr(self._wix, "lookup_complete", True)
                    )
                    blocked_wix_refs.update(getattr(self._wix, "blocked_reference_ids", ()))
                    conflicts = {
                        ref for ref, number in older_map.items()
                        if ref in provider_map and provider_map[ref] != number
                    }
                    provider_map.update({ref: number for ref, number in older_map.items() if ref not in conflicts})
                    for ref in conflicts:
                        provider_map.pop(ref, None)
                    blocked_wix_refs.update(conflicts)
                    for ref in blocked_wix_refs:
                        provider_map.pop(ref, None)
                    if conflicts:
                        warnings.append("Widerspruechliche Wix-Zahlungsreferenzen wurden gesperrt.")
                    older_warning = str(getattr(self._wix, "last_warning", "") or "")
                    if older_warning:
                        warnings.append(older_warning)
            except Exception as exc:
                wix_lookup_complete = False
                logger.exception("Wix clearing read failed")
                warnings.append(f"Wix-Daten konnten nicht geladen werden: {exc}")
        else:
            wix_lookup_complete = False
            warnings.append("Wix ist nicht konfiguriert.")

        if cancelled and cancelled():
            raise RuntimeError("Clearing-Analyse abgebrochen.")
        if progress:
            progress(50, "sevDesk-Konten und Rechnungen laden")
        accounts = self._sevdesk.account_ids()
        missing_accounts = [name.title() for name in ("stripe", "mollie") if name not in accounts]
        if missing_accounts:
            warnings.append("sevDesk-Onlinekonto fehlt: " + ", ".join(missing_accounts))
        sepa_lookback = timedelta(days=self._sepa_lookback_days)
        if cancelled and cancelled():
            raise RuntimeError("Clearing-Analyse abgebrochen.")
        invoices = self._sevdesk.invoices(start - sepa_lookback, end + timedelta(days=5))
        invoice_by_ref, duplicate_refs = self._invoice_index(invoices)
        invoice_by_number = self._invoice_index_by_number(invoices)

        if progress:
            progress(65, "Vorhandene sevDesk-Transaktionen pruefen")
        existing_by_duplicate: dict[tuple[str, str, str, str, Decimal], SevdeskTransaction] = {}
        all_existing: list[SevdeskTransaction] = []
        for account_id in accounts.values():
            if cancelled and cancelled():
                raise RuntimeError("Clearing-Analyse abgebrochen.")
            rows = self._sevdesk.transactions(account_id, start - sepa_lookback, end + timedelta(days=5))
            all_existing.extend(rows)
            for row in rows:
                key = transaction_duplicate_key(row)
                if key.provider_ref:
                    existing_by_duplicate[key.as_tuple()] = row

        refund_feed: list[dict[str, object]] = []
        refund_feed_issue = ""
        if any(tx.kind == TransactionKind.REFUND for tx in provider_rows):
            if self._refunds is None:
                refund_feed_issue = "Wix-Refund-Arbeitsliste ist nicht konfiguriert."
            else:
                try:
                    refund_feed = self._refunds.list_all_refunds()
                except Exception:
                    logger.exception("Wix refund document feed read failed")
                    refund_feed_issue = "Wix-Refund-Arbeitsliste ist derzeit nicht erreichbar."

        candidates: list[ClearingCandidate] = []
        seen_invoice_ids: set[int] = set()
        resolved_orders: dict[str, str] = {}
        for tx in provider_rows:
            if cancelled and cancelled():
                raise RuntimeError("Clearing-Analyse abgebrochen.")
            raw_order = tx.order_number.strip()
            order_no = provider_map.get(raw_order, "")
            if not order_no and raw_order and self._wix is not None and "-" in raw_order:
                try:
                    if raw_order not in resolved_orders:
                        resolved_orders[raw_order] = self._wix.resolve_order_number(raw_order)
                    order_no = resolved_orders[raw_order]
                except Exception as exc:
                    logger.warning("Wix direct order resolve failed for %s: %s", raw_order, exc)
                    warnings.append(f"Wix-Bestellung konnte nicht direkt aufgeloest werden: {exc}")
            if not order_no and "-" not in raw_order:
                order_no = _order_number(raw_order)
            matched_order_numbers = {
                provider_map[ref]
                for ref in (
                    tx.provider_ref,
                    tx.provider_order_id,
                    tx.source_id,
                    *tx.provider_reference_ids,
                )
                if ref and ref in provider_map
            }
            if order_no:
                matched_order_numbers.add(order_no)
            if len(matched_order_numbers) == 1:
                order_no = next(iter(matched_order_numbers))
            elif len(matched_order_numbers) > 1:
                order_no = ""
            if any(
                ref in blocked_wix_refs
                for ref in (raw_order, tx.provider_ref, tx.provider_order_id, *tx.provider_reference_ids)
            ):
                order_no = ""
            invoice = invoice_by_ref.get(order_no)
            existing = existing_by_duplicate.get(_duplicate_key_for_provider(tx).as_tuple())
            candidate = self._match_provider_transaction(
                tx,
                order_no=order_no,
                invoice=invoice,
                duplicate_refs=duplicate_refs,
                existing=existing,
                account_id=accounts.get(tx.provider),
                invoice_already_used=bool(invoice and invoice.invoice_id in seen_invoice_ids),
            )
            if tx.kind == TransactionKind.REFUND:
                candidate = self._match_refund_document(
                    candidate, refund_feed=refund_feed, feed_issue=refund_feed_issue,
                )
            if candidate.status == MatchStatus.READY and not wix_lookup_complete:
                candidate = replace(
                    candidate, status=MatchStatus.MANUAL, selected=False,
                    reason="Wix-Abgleich unvollstaendig; Zuordnung vor Buchung pruefen.",
                )
            if candidate.status == MatchStatus.READY and candidate.invoice_id is not None:
                seen_invoice_ids.add(candidate.invoice_id)
            candidates.append(candidate)

        refund_usage: dict[str, int] = {}
        for refund_candidate in candidates:
            if refund_candidate.kind == TransactionKind.REFUND and refund_candidate.selected and refund_candidate.wix_refund_id:
                refund_usage[refund_candidate.wix_refund_id] = refund_usage.get(refund_candidate.wix_refund_id, 0) + 1
        candidates = [
            replace(
                row, status=MatchStatus.REFUND_REVIEW, selected=False,
                reason="Mehrere Provider-Refunds passen zu demselben Wix-Refund.",
                skip_reason=ClearingSkipReason.REFUND_DOCUMENT_REVIEW,
            ) if row.wix_refund_id and refund_usage.get(row.wix_refund_id, 0) > 1 else row
            for row in candidates
        ]

        if progress:
            progress(80, "SEPA-Zahlungen abgleichen")
        provider_refs = {tx.provider_ref for tx in provider_rows}
        for sepa_tx in all_existing:
            if (
                sepa_tx.status == 400
                or not start <= sepa_tx.value_date < end
                or sepa_tx.amount <= Decimal("0")
                or purpose_provider_ref(sepa_tx.purpose) in provider_refs
            ):
                continue
            if len(set(_ORDER_NUMBER.findall(sepa_tx.purpose))) > 1:
                candidates.append(
                    ClearingCandidate(
                        candidate_id=f"sepa-{sepa_tx.transaction_id}",
                        provider="sepa", kind=TransactionKind.SEPA,
                        provider_ref=str(sepa_tx.transaction_id), order_number="",
                        invoice_id=None, invoice_number="", customer="",
                        amount=sepa_tx.amount, payment_date=sepa_tx.value_date,
                        status=MatchStatus.MANUAL,
                        reason="Mehrere moegliche Bestellnummern im Zahlungszweck",
                        selected=False, account_id=sepa_tx.account_id,
                        transaction_id=sepa_tx.transaction_id,
                        stable_key=f"sepa|{sepa_tx.transaction_id}",
                        skip_reason=ClearingSkipReason.NO_ORDER_REFERENCE,
                    )
                )
                continue
            order_no = _order_number(sepa_tx.purpose)
            invoice = invoice_by_ref.get(order_no) if order_no else None
            if invoice is None:
                # Fallback: direct B2B transfer referencing the sevDesk invoice
                # number itself (e.g. "RE-261234"), not a Wix order number.
                b2b_refs = extract_b2b_invoice_numbers(
                    sepa_tx.purpose, year_prefixes=self._b2b_year_prefixes
                )
                if len(b2b_refs) == 1:
                    b2b_invoice = invoice_by_number.get(b2b_refs[0])
                    if b2b_invoice is not None:
                        invoice = b2b_invoice
                        order_no = b2b_refs[0]
            if not order_no or invoice is None or invoice.invoice_id in seen_invoice_ids:
                continue
            status, reason, skip_reason = self._invoice_match_status(
                invoice,
                sepa_tx.amount,
                duplicate_refs,
                order_no,
            )
            selected = status == MatchStatus.READY
            candidates.append(
                ClearingCandidate(
                    candidate_id=f"sepa-{sepa_tx.transaction_id}",
                    provider="sepa",
                    kind=TransactionKind.SEPA,
                    provider_ref=str(sepa_tx.transaction_id),
                    order_number=order_no,
                    invoice_id=invoice.invoice_id,
                    invoice_number=invoice.invoice_number,
                    customer=invoice.customer,
                    amount=sepa_tx.amount,
                    payment_date=sepa_tx.value_date,
                    status=status,
                    reason=reason,
                    selected=selected,
                    account_id=sepa_tx.account_id,
                    transaction_id=sepa_tx.transaction_id,
                    stable_key=f"sepa|{sepa_tx.transaction_id}",
                    skip_reason=skip_reason,
                )
            )
            if selected:
                seen_invoice_ids.add(invoice.invoice_id)

        candidates.sort(key=lambda row: (row.payment_date, row.provider, row.provider_ref))
        if progress:
            progress(100, "Analyse abgeschlossen")
        analysis = ClearingAnalysis(
            started_at=started_at,
            start_date=start,
            end_date=end,
            candidates=tuple(candidates),
            warnings=tuple(warnings),
            run_id=run_id,
        )
        history_warnings = self._write_analysis_history(analysis)
        return replace(analysis, warnings=analysis.warnings + history_warnings)

    @staticmethod
    def _invoice_index(
        invoices: list[InvoiceRecord],
    ) -> tuple[dict[str, InvoiceRecord], set[str]]:
        by_ref: dict[str, InvoiceRecord] = {}
        duplicates: set[str] = set()
        for invoice in invoices:
            ref = _order_number(invoice.reference)
            if not ref:
                continue
            if ref in by_ref:
                duplicates.add(ref)
            else:
                by_ref[ref] = invoice
        return by_ref, duplicates

    @staticmethod
    def _invoice_index_by_number(invoices: list[InvoiceRecord]) -> dict[str, InvoiceRecord]:
        """Index by sevDesk invoice number, for direct B2B reference matching."""
        by_number: dict[str, InvoiceRecord] = {}
        for invoice in invoices:
            number = invoice.invoice_number.strip().upper()
            if number:
                by_number[number] = invoice
        return by_number

    @staticmethod
    def _invoice_match_status(
        invoice: InvoiceRecord,
        amount: Decimal,
        duplicate_refs: set[str],
        order_no: str,
    ) -> tuple[MatchStatus, str, ClearingSkipReason | None]:
        if order_no in duplicate_refs:
            return (
                MatchStatus.MANUAL,
                "Mehrere sevDesk-Rechnungen mit derselben Referenz",
                ClearingSkipReason.DUPLICATE_REFERENCE,
            )
        if invoice.is_paid:
            return MatchStatus.ALREADY_BOOKED, "Rechnung ist bereits bezahlt", ClearingSkipReason.ALREADY_PAID
        if invoice.is_draft:
            return MatchStatus.MANUAL, "Rechnung ist noch ein Entwurf", ClearingSkipReason.INVOICE_IS_DRAFT
        if invoice.amount != amount:
            return (
                MatchStatus.MANUAL,
                f"Betrag weicht ab: Zahlung {amount:.2f}, Rechnung {invoice.amount:.2f}",
                ClearingSkipReason.AMOUNT_MISMATCH,
            )
        return MatchStatus.READY, "Eindeutiger Treffer", None

    def _match_provider_transaction(
        self,
        tx: ProviderTransaction,
        *,
        order_no: str,
        invoice: InvoiceRecord | None,
        duplicate_refs: set[str],
        existing: SevdeskTransaction | None,
        account_id: int | None,
        invoice_already_used: bool,
    ) -> ClearingCandidate:
        status = MatchStatus.MANUAL
        reason = "Keine passende Wix-Bestellung gefunden"
        skip_reason: ClearingSkipReason | None = ClearingSkipReason.NO_ORDER_REFERENCE
        selected = False
        if account_id is None:
            status, reason = MatchStatus.ERROR, f"sevDesk-Konto {tx.provider.title()} fehlt"
            skip_reason = ClearingSkipReason.ACCOUNT_MISSING
        elif tx.kind == TransactionKind.PAYOUT:
            status = MatchStatus.IMPORT_ONLY
            reason = "Wird als Auszahlung importiert"
            skip_reason = None
            selected = True
        elif tx.kind == TransactionKind.REFUND:
            if not order_no:
                status, reason = MatchStatus.REFUND_REVIEW, "Refund: keine eindeutige Wix-Bestellnummer"
                skip_reason = ClearingSkipReason.REFUND_NO_ORDER_REFERENCE
            elif invoice is None:
                status, reason = MatchStatus.REFUND_REVIEW, "Refund: keine sevDesk-Rechnung gefunden; Gutschrift fehlt?"
                skip_reason = ClearingSkipReason.REFUND_NO_INVOICE
            elif invoice.is_draft:
                status, reason = MatchStatus.REFUND_REVIEW, "Refund: Rechnung ist noch Entwurf; Gutschrift/Storno pruefen"
                skip_reason = ClearingSkipReason.REFUND_DRAFT_INVOICE
            else:
                status = MatchStatus.REFUND_IMPORT
                reason = (
                    f"Refund: Rechnung {invoice.invoice_number} gefunden; "
                    "Transaktion kann importiert werden, Gutschrift/Storno separat pruefen"
                )
                skip_reason = None
                selected = False
        elif not order_no:
            status, reason = MatchStatus.MANUAL, "Keine eindeutige Wix-Bestellnummer"
            skip_reason = ClearingSkipReason.NO_ORDER_REFERENCE
        elif invoice is None:
            status, reason = MatchStatus.MANUAL, "Keine sevDesk-Rechnung zur Wix-Bestellnummer"
            skip_reason = ClearingSkipReason.INVOICE_NOT_FOUND
        elif invoice_already_used:
            status, reason = MatchStatus.MANUAL, "Rechnung wurde bereits einer anderen Zahlung zugeordnet"
            skip_reason = ClearingSkipReason.INVOICE_ALREADY_ASSIGNED
        else:
            status, reason, skip_reason = self._invoice_match_status(invoice, tx.amount, duplicate_refs, order_no)
            selected = status == MatchStatus.READY

        transaction_id = existing.transaction_id if existing else None
        if transaction_id and existing is not None and existing.status == 400:
            status, reason, selected = MatchStatus.ALREADY_BOOKED, "Transaktion ist bereits gebucht", False
            skip_reason = ClearingSkipReason.ALREADY_PAID

        return ClearingCandidate(
            candidate_id=_candidate_id(tx),
            provider=tx.provider,
            kind=tx.kind,
            provider_ref=tx.provider_ref,
            order_number=order_no,
            invoice_id=invoice.invoice_id if invoice else None,
            invoice_number=invoice.invoice_number if invoice else "",
            customer=(invoice.customer if invoice else "") or tx.customer,
            amount=tx.amount,
            payment_date=tx.created_at,
            status=status,
            reason=reason,
            selected=selected,
            account_id=account_id,
            transaction_id=transaction_id,
            stable_key=tx.stable_key,
            skip_reason=skip_reason,
        )

    def _match_refund_document(
        self,
        candidate: ClearingCandidate,
        *,
        refund_feed: list[dict[str, object]],
        feed_issue: str,
    ) -> ClearingCandidate:
        if candidate.status != MatchStatus.REFUND_IMPORT:
            return candidate

        def review(reason: str, *, missing: bool = False) -> ClearingCandidate:
            return replace(
                candidate, status=MatchStatus.REFUND_REVIEW, selected=False, reason=reason,
                skip_reason=(
                    ClearingSkipReason.REFUND_DOCUMENT_MISSING if missing
                    else ClearingSkipReason.REFUND_DOCUMENT_REVIEW
                ),
            )

        if feed_issue:
            return review(feed_issue, missing=True)
        matches = [
            row for row in refund_feed
            if str(row.get("wix_order_number") or "").strip() == candidate.order_number
            and money(row.get("amount")) == abs(candidate.amount)
            and (
                not str(row.get("provider_refund_id") or "").strip()
                or str(row.get("provider_refund_id")).strip() == candidate.provider_ref
                or _wix_uuid(str(row.get("provider_refund_id") or "").strip())
            )
        ]
        if len(matches) != 1:
            return review("Kein eindeutig passender Wix-Refund zum Betrag gefunden.")
        record = matches[0]
        if not str(record.get("wix_refund_id") or "").strip():
            return review("Wix-Refund-ID fehlt; keine sichere Zuordnung moeglich.")
        if str(record.get("wix_refund_status") or "") != "SUCCEEDED":
            return review("Wix-Refund ist noch nicht erfolgreich abgeschlossen.")
        if str(record.get("sevdesk_invoice_id") or "") != str(candidate.invoice_id):
            return review("Wix-Refund verweist auf eine andere sevDesk-Ausgangsrechnung.")
        if str(record.get("currency") or "EUR").upper() != "EUR" or bool(record.get("external_refund")):
            return review("Wix-Refund-Waehrung oder externe Erstattung muss geprueft werden.")
        process_status = str(record.get("process_status") or "")
        if process_status == "done_cancellation":
            return review(
                "Stornorechnung ist in sevDesk bereits bezahlt; Provider-Auszahlung separat zuordnen."
            )
        if process_status not in {"done_creditnote", "done_creditnote_partial"}:
            return review("Wix-Refund erkannt; offene sevDesk-Gutschrift fehlt noch.", missing=True)
        try:
            credit_note_id = int(str(record.get("sevdesk_credit_note_id") or ""))
        except ValueError:
            return review("Wix-Refund meldet keine gueltige sevDesk-Gutschrift-ID.", missing=True)
        if credit_note_id <= 0 or self._sevdesk is None:
            return review("Wix-Refund meldet keine gueltige sevDesk-Gutschrift-ID.", missing=True)
        try:
            note_status = self._sevdesk.credit_note_status(
                credit_note_id=credit_note_id, source_invoice_id=candidate.invoice_id or 0,
                amount=candidate.amount,
            )
        except Exception:
            logger.exception("Refund credit note validation failed for %s", candidate.candidate_id)
            return review("Gutschrift passt nicht eindeutig zur Rueckerstattung.")
        if note_status != "200":
            return review("Gutschrift ist nicht offen; Zahlung oder Zuordnung in sevDesk pruefen.")
        return replace(
            candidate, status=MatchStatus.REFUND_IMPORT, selected=True,
            reason=f"Wix-Refund und offene Gutschrift {credit_note_id} eindeutig zugeordnet",
            credit_note_id=credit_note_id,
            wix_refund_id=str(record.get("wix_refund_id") or ""),
            skip_reason=None,
        )

    def assign_invoice(
        self,
        candidate: ClearingCandidate,
        invoice_number: str,
    ) -> ClearingCandidate:
        if self._sevdesk is None:
            raise RuntimeError("sevDesk-Clearing ist nicht konfiguriert.")
        invoice = self._sevdesk.find_invoice(invoice_number.strip())
        if invoice is None:
            raise ValueError(f"Rechnung {invoice_number} wurde nicht gefunden.")
        if invoice.is_paid:
            raise ValueError(f"Rechnung {invoice.invoice_number} ist bereits bezahlt.")
        if invoice.is_draft:
            raise ValueError(f"Rechnung {invoice.invoice_number} ist noch ein Entwurf.")
        if invoice.amount != candidate.amount:
            raise ValueError(
                f"Betrag passt nicht: Zahlung {candidate.amount:.2f}, Rechnung {invoice.amount:.2f}."
            )
        if _is_direct_b2b_match(candidate, invoice):
            return replace(candidate.with_manual_invoice(invoice), order_number=invoice.invoice_number)
        invoice_order_no = _order_number(invoice.reference)
        candidate_order_no = _order_number(candidate.order_number)
        if not invoice_order_no:
            raise ValueError(f"Rechnung {invoice.invoice_number} enthaelt keine 5-stellige Wix-Order-Nr.")
        if candidate_order_no and candidate_order_no != invoice_order_no:
            raise ValueError(
                f"Wix-Order-Nr. passt nicht: Zahlung {candidate_order_no}, Rechnung {invoice_order_no}."
            )
        return replace(candidate.with_manual_invoice(invoice), order_number=invoice_order_no)

    def _current_invoice_for_booking(self, row: ClearingCandidate) -> InvoiceRecord:
        if self._sevdesk is None:
            raise RuntimeError("sevDesk-Clearing ist nicht konfiguriert.")
        if row.invoice_id is None or row.account_id is None:
            raise RuntimeError("Keine eindeutige Rechnung zugeordnet")
        current_invoice = self._sevdesk.find_invoice(row.invoice_number)
        if current_invoice is None:
            raise RuntimeError(f"Rechnung {row.invoice_number} wurde nicht mehr gefunden")
        if current_invoice.invoice_id != row.invoice_id:
            raise RuntimeError(
                f"Rechnung {row.invoice_number} zeigt auf eine andere sevDesk-ID "
                f"({current_invoice.invoice_id} statt {row.invoice_id})"
            )
        if current_invoice.is_paid:
            return current_invoice
        if current_invoice.is_draft:
            raise RuntimeError(f"Rechnung {row.invoice_number} ist noch ein Entwurf.")
        if _is_direct_b2b_match(row, current_invoice):
            if current_invoice.amount != row.amount:
                raise RuntimeError(
                    f"Betrag hat sich geaendert: Zahlung {row.amount:.2f}, Rechnung {current_invoice.amount:.2f}"
                )
            return current_invoice
        expected_order_no = _order_number(row.order_number)
        current_order_no = _order_number(current_invoice.reference)
        if not expected_order_no:
            raise RuntimeError("Kandidat enthaelt keine 5-stellige Wix-Order-Nr.")
        if not current_order_no:
            raise RuntimeError(f"Rechnung {row.invoice_number} enthaelt keine 5-stellige Wix-Order-Nr.")
        if current_order_no != expected_order_no:
            raise RuntimeError(
                f"Wix-Order-Nr. hat sich geaendert: Zahlung {expected_order_no}, "
                f"Rechnung {current_order_no}"
            )
        if current_invoice.amount != row.amount:
            raise RuntimeError(
                f"Betrag hat sich geaendert: Zahlung {row.amount:.2f}, Rechnung {current_invoice.amount:.2f}"
            )
        return current_invoice

    def book_selected(
        self,
        candidates: list[ClearingCandidate],
        *,
        progress: Callable[[int, str], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> BookingBatchResult:
        """Write selected rows after UI confirmation, rechecking idempotency per row."""
        if self._sevdesk is None:
            raise RuntimeError("sevDesk-Clearing ist nicht konfiguriert.")
        result = book_batch(
            candidates, gateway=self._sevdesk, store=self._booking_store,
            current_invoice=self._current_invoice_for_booking, purpose=self._candidate_purpose,
            progress=progress, cancelled=cancelled,
        )
        history_warnings = self._write_booking_history(candidates, result)
        return replace(result, warnings=result.warnings + history_warnings)

    def reset_transactions_in_range(
        self,
        start_date: date,
        end_date: date,
        *,
        progress: Callable[[int, str], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> ResetBatchResult:
        if self._sevdesk is None:
            raise RuntimeError("sevDesk-Clearing ist nicht konfiguriert.")
        start = datetime.combine(start_date, time.min, tzinfo=VIENNA)
        end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=VIENNA)
        if start >= end:
            raise ValueError("Der Start muss vor dem Ende liegen.")

        accounts = self._sevdesk.account_ids()
        rows: list[SevdeskTransaction] = []
        for account_id in accounts.values():
            rows.extend(self._sevdesk.transactions(account_id, start, end))

        candidates = [row for row in rows if row.status == 200 and _is_clearing_transaction(row)]
        total = len(candidates)
        results: list[ResetItemResult] = []
        was_cancelled = False
        for index, row in enumerate(candidates, start=1):
            if progress:
                progress(int((index - 1) / max(total, 1) * 100), f"{row.transaction_id} auf 100 setzen")
            if cancelled and cancelled():
                was_cancelled = True
                break
            try:
                before_status = int(row.status)
                before = self._sevdesk.get_check_account_transaction_by_id(row.transaction_id)
                current_status = int(str(before.get("status") or 0))
                if current_status != 200:
                    raise RuntimeError(
                        f"Transaktionsstatus hat sich geaendert ({current_status}); kein Reset."
                    )
                self._sevdesk.change_check_account_transaction_status(row.transaction_id, 100)
                refreshed = self._sevdesk.get_check_account_transaction_by_id(row.transaction_id)
                after_status = int(str(refreshed.get("status") or 0))
                success = after_status == 100
                message = "Status auf 100 zurueckgesetzt" if success else f"Status nach Reset ist {after_status}"
                results.append(
                    ResetItemResult(
                        transaction_id=row.transaction_id,
                        account_id=row.account_id,
                        success=success,
                        before_status=before_status,
                        after_status=after_status,
                        message=message,
                    )
                )
            except Exception as exc:
                logger.exception("Clearing reset failed for transaction %s", row.transaction_id)
                results.append(
                    ResetItemResult(
                        transaction_id=row.transaction_id,
                        account_id=row.account_id,
                        success=False,
                        before_status=int(row.status),
                        after_status=int(row.status),
                        message=str(exc),
                    )
                )
        if progress:
            progress(100, "Reset abgebrochen" if was_cancelled else "Reset abgeschlossen")
        return ResetBatchResult(tuple(results), cancelled=was_cancelled)

    @staticmethod
    def _candidate_purpose(row: ClearingCandidate) -> str:
        kind = "PAYOUT" if row.kind == TransactionKind.PAYOUT else (
            "REFUND" if row.kind == TransactionKind.REFUND else "PAYMENT"
        )
        prefix = f"payout:{row.provider_ref}" if kind == "PAYOUT" else f"{row.provider}:{row.provider_ref}"
        order = f"order:{row.order_number}" if row.order_number else "UNMATCHED"
        return f"{order} | {prefix} | {kind}"

    def _write_analysis_history(self, analysis: ClearingAnalysis) -> tuple[str, ...]:
        payload: dict[str, object] = {
            "run_id": analysis.run_id,
            "phase": "analysis",
            "created_at": datetime.now(VIENNA).isoformat(),
            "range": {
                "start_date": analysis.start_date.date().isoformat(),
                "end_date": (analysis.end_date - timedelta(days=1)).date().isoformat(),
            },
            "summary": {
                "total": len(analysis.candidates),
                "ready": analysis.ready_count,
                "open": analysis.open_count,
                "warnings": len(analysis.warnings),
            },
            "warnings": list(analysis.warnings),
            "candidates": [_candidate_to_dict(row) for row in analysis.candidates],
        }
        return self._write_history_file(f"clearing_analysis_{analysis.run_id}.json", payload)

    def _write_booking_history(
        self,
        candidates: list[ClearingCandidate],
        result: BookingBatchResult,
    ) -> tuple[str, ...]:
        started = min((row.payment_date for row in candidates), default=datetime.now(VIENNA))
        payload: dict[str, object] = {
            "run_id": _run_id(datetime.now(VIENNA)),
            "phase": "booking",
            "created_at": datetime.now(VIENNA).isoformat(),
            "summary": {
                "selected": len([row for row in candidates if row.selected and row.is_bookable]),
                "successful": result.success_count,
                "failed": result.failure_count,
                "cancelled": result.cancelled_count,
            },
            "range_hint": {
                "first_payment_date": started.date().isoformat(),
            },
            "items": [_booking_item_to_dict(item) for item in result.items],
            "cancelled": result.cancelled,
        }
        return self._write_history_file(f"clearing_booking_{payload['run_id']}.json", payload)

    def _write_history_file(self, filename: str, payload: dict[str, object]) -> tuple[str, ...]:
        content = json.dumps(_json_value(payload), ensure_ascii=False, indent=2)
        warnings: list[str] = []
        if self._repo is not None:
            try:
                self._repo.set_value_json(f"clearing.history.{filename}", content)
            except Exception as exc:
                logger.exception("Central clearing history could not be written")
                warnings.append(f"Zentrales Clearing-Protokoll konnte nicht gespeichert werden: {exc}")
        try:
            self._history_dir.mkdir(parents=True, exist_ok=True)
            path = self._history_dir / filename
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            logger.warning("Clearing history could not be written: %s", exc)
            warnings.append(f"Lokales Clearing-Protokoll konnte nicht gespeichert werden: {exc}")
        return tuple(warnings)

    # Compatibility helpers retained for the existing daily-business queue.
    def list_pending(self) -> list[ClearingRow]:
        if self._repo is None:
            return []
        raw = self._repo.get_value_json(_QUEUE_MOLLIE_KEY)
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Invalid clearing JSON in %s", _QUEUE_MOLLIE_KEY)
            return []
        if not isinstance(data, list):
            return []
        return [
            ClearingRow(
                ref=str(item.get("ref") or ""),
                customer=str(item.get("customer") or ""),
                amount=str(item.get("amount") or ""),
                status=str(item.get("status") or ""),
                note=str(item.get("note") or ""),
            )
            for item in data
            if isinstance(item, dict)
        ]

    def filter_rows(
        self,
        rows: list[ClearingRow],
        needle: str = "",
        status: str = "",
    ) -> list[ClearingRow]:
        search = needle.casefold().strip()
        want_status = status.casefold().strip()
        return [
            row
            for row in rows
            if (not want_status or row.status.casefold().strip() == want_status)
            and (
                not search
                or search
                in f"{row.ref} {row.customer} {row.amount} {row.status} {row.note}".casefold()
            )
        ]

    def export_csv(self, rows: list[ClearingRow]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(["Ref", "Kunde", "Betrag", "Status", "Hinweis"])
        for row in rows:
            writer.writerow([row.ref, row.customer, row.amount, row.status, row.note])
        return buf.getvalue()
