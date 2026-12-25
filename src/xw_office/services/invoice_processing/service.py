"""Orchestrates invoice-related operations (no UI)."""

from __future__ import annotations

from xw_office.services.b2b_credit.prepayment import PrepaymentService, money, vienna_today

import html
import hashlib
import json
import logging
import re
import time
from collections.abc import Sequence
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, RLock
from typing import TYPE_CHECKING, Any, Callable, cast

from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.core.app_paths import state_dir
from xw_office.core.config import AppConfig
from xw_office.services.draft_invoice.service import DraftInvoiceService
from xw_office.services.invoice_processing.edu_routing import EduInvoiceClient, EduInvoiceRoute
from xw_office.services.invoice_processing.buyer_notes import (
    BUYER_NOTE_SKIP,
    BuyerNoteCase,
    BuyerNoteProduct,
    BuyerNoteReviewSelection,
    BuyerNoteSource,
    OrderMailNotice,
    normalized_lines,
)
from xw_office.services.invoice_processing.run_history import merge_start_history
from xw_office.services.invoice_processing.start_holds import START_HOLDS_KEY, StartHold
from xw_office.services.invoice_processing.shipping_plan import (
    ShippingCandidate, candidate_from_summary, valid_iso_date,
)
from xw_office.services.invoice_processing.context import (
    InvoiceOrigin,
    InvoiceWorkContext,
    address_lines_from_invoice,
    build_capabilities,
    normalize_invoice_positions,
)
from xw_office.services.invoice_processing.operation_claims import (
    InvoiceOperationClaimStore,
)
from xw_office.services.invoice_processing.mail_content import (
    DEFAULT_BODY,
    DEFAULT_SUBJECT,
    DIGITAL_BODY,
    DIGITAL_SUBJECT,
    ORDER_INVOICE_BODY,
    ORDER_INVOICE_SUBJECT,
    SHIPPING_BODY,
    SHIPPING_SUBJECT,
    SHOP_MAILBOX,
    normalize_body_template,
    render_invoice_mail,
)
from xw_office.models.customer_aftercare import CustomerAftercareCase
from xw_office.services.customer_aftercare.service import CustomerAftercareService
from xw_office.services.customer_aftercare.wrong_delivery import (
    is_retained_invoice, retained_plan, validate_retained_invoice,
)
from xw_office.services.mailing.service import MailAttachment, MailDeliveryService
from xw_office.services.printing.invoice_printer import InvoicePrinter
from xw_office.services.printing.label_printer import LabelPrinter
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.sevdesk.invoice_client import InvoiceClient, InvoiceSummary
from xw_office.services.sevdesk.invoice_client import DEFAULT_SENSITIVE_COUNTRY_CODES
from xw_office.services.sevdesk.invoice_search_index import InvoiceSearchIndexService
from xw_office.services.sendungen.delivery_note import DeliveryNoteContext, DeliveryNoteService
from xw_office.services.sendungen.service import OffeneSendungenService, SendungProductLine
from xw_office.services.shipping.countries import country_label_for_address
from xw_office.services.wix.client import WixOrdersClient

if TYPE_CHECKING:
    from xw_office.repositories.digital_license_fulfillment import DigitalLicenseFulfillmentRepository
    from xw_office.services.inventory.service import InventoryService
    from xw_office.services.product_hub.invoice_inventory import InvoiceInventoryBookingService

try:
    import fitz  # type: ignore[import-untyped]
except Exception:  # pragma: no cover - optional at import time
    fitz = None

logger = logging.getLogger(__name__)
_INVOICE_PDF_CACHE_MAX_BYTES = 64 * 1024 * 1024
_INVOICE_CONTEXT_CACHE_MAX_ENTRIES = 256
_INVENTORY_BOOKING_WARNING_PREFIXES = (
    "START-Lagerbuchung fehlgeschlagen:",
    "Product-Hub-Bestandsbuchung fehlgeschlagen:",
)
_INVOICE_DETAIL_CACHE_TTL_SECONDS = 30.0
_INVOICE_WORK_CONTEXT_CACHE_TTL_SECONDS = 30.0

PAYMENT_PROVIDER_ACCOUNT_NAMES = {
    "stripe": "Stripe",
    "mollie": "Mollie",
}
PAYMENT_BOOKABLE_STATUSES = {"PAID", "APPROVED"}


def _dict_or_empty(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _list_or_empty(value: object) -> list[Any]:
    return value if isinstance(value, list) else []

_SENSITIVE_COUNTRIES_KEY = "rechnungen.sensitive_country_codes"
_ALLOWED_COUNTRIES_KEY = "rechnungen.allowed_country_codes"
_SKU_FLAGS_KEY = "rechnungen.sku_flags"
_FULFILLMENT_STATUS_KEY = "rechnungen.fulfillment_status"
_FULFILLMENT_RESUME_MAX_AGE = timedelta(hours=24)
_PHYSICAL_FULFILLMENT_RESUME_MAX_AGE = timedelta(days=7)
_START_POST_WORKERS = 3
_SKU_FLAGS_RETRY_DELAY_SECONDS = 30.0
_FULFILLMENT_MAIL_TEMPLATE_KEY = "rechnungen.fulfillment_mail_template_html"
_FULFILLMENT_MAIL_SUBJECT_KEY = "rechnungen.fulfillment_mail_subject"
_LAST_START_OVERVIEW_KEY = "rechnungen.last_start_overview_v1"
_LAST_START_OVERVIEW_PATH = state_dir() / "rechnungen_last_start_overview.json"
_LAST_START_OVERVIEW_LOCK = Lock()
_SHIPPING_DATES_KEY = "rechnungen.shipping_dates_v1"
_SHIPPING_DATES_PATH = state_dir() / "rechnungen_shipping_dates.json"
_BATCH_CACHE_TTL_SECONDS = 30.0

_DEFAULT_SKU_FLAGS = {
    "exact": ["XW-010", "XW-011", "XW-600.0"],
    "prefixes": ["XW-4", "XW-6", "XW-7", "XW-12"],
    "suffixes": ["-P"],
}
_DEFAULT_ALLOWED_COUNTRIES = [
    "Austria",
    "Germany",
    "Belgium",
    "Estonia",
    "Finland",
    "Denmark",
    "Slovenia",
    "Czech Republic",
    "Netherlands",
    "Sweden",
    "Lithuania",
    "Luxembourg",
    "France",
    "Italy",
    "Switzerland",
    "Norway",
    "Oesterreich",
    "Deutschland",
    "Schweiz",
    "Norwegen",
    "AT",
    "BE",
    "EE",
    "FI",
    "DK",
    "SI",
    "CZ",
    "NL",
    "SE",
    "LT",
    "LU",
    "FR",
    "DE",
    "IT",
    "CH",
    "NO",
]
_SKU_TOKEN_RE = re.compile(r"\bXW-[A-Z0-9][A-Z0-9.-]*\b", re.IGNORECASE)
_LEGACY_MAIL_SUBJECT = "Ihre Rechnung {invoice_number}"


@dataclass(frozen=True)
class FulfillmentFlags:
    """Persisted fulfillment state shown in the invoice table chips."""

    label_printed: bool = False
    invoice_printed: bool = False
    product_ready: bool = False
    mail_sent: bool = False
    wix_fulfilled: bool = False
    payment_applicable: bool = False
    payment_booked: bool = False
    payment_warning: str = ""
    last_run_iso: str = ""
    last_error: str = ""
    last_warning: str = ""
    product_applicable: bool = False
    wix_applicable: bool = False
    mail_applicable: bool = False
    pending_delivery_note: dict[str, Any] | None = None

    def as_row_payload(self) -> dict[str, object]:
        return {
            "label_printed": self.label_printed,
            "invoice_printed": self.invoice_printed,
            "product_ready": self.product_ready,
            "mail_sent": self.mail_sent,
            "wix_fulfilled": self.wix_fulfilled,
            "payment_applicable": self.payment_applicable,
            "payment_booked": self.payment_booked,
            "payment_warning": self.payment_warning,
            "last_run_iso": self.last_run_iso,
            "last_error": self.last_error,
            "last_warning": self.last_warning,
            "product_applicable": self.product_applicable,
            "wix_applicable": self.wix_applicable,
            "mail_applicable": self.mail_applicable,
            "pending_delivery_note": self.pending_delivery_note,
        }

    @classmethod
    def from_payload(cls, payload: object) -> "FulfillmentFlags":
        if not isinstance(payload, dict):
            return cls()
        return cls(
            label_printed=bool(payload.get("label_printed")),
            invoice_printed=bool(payload.get("invoice_printed")),
            product_ready=bool(payload.get("product_ready")),
            mail_sent=bool(payload.get("mail_sent")),
            wix_fulfilled=bool(payload.get("wix_fulfilled")),
            payment_applicable=bool(payload.get("payment_applicable")),
            payment_booked=bool(payload.get("payment_booked")),
            payment_warning=str(payload.get("payment_warning") or ""),
            last_run_iso=str(payload.get("last_run_iso") or ""),
            last_error=str(payload.get("last_error") or ""),
            last_warning=str(payload.get("last_warning") or ""),
            product_applicable=bool(
                payload.get("product_applicable", payload.get("product_ready", False))
            ),
            wix_applicable=bool(payload.get("wix_applicable", payload.get("wix_fulfilled", False))),
            mail_applicable=bool(payload.get("mail_applicable", True)),
            pending_delivery_note=payload.get("pending_delivery_note") if isinstance(payload.get("pending_delivery_note"), dict) else None,
        )


@dataclass(frozen=True)
class InvoiceListHintFlags:
    """Legacy-style hint flags for the invoice list."""

    buyer_note: str = ""
    address_mismatch: bool = False
    unreleased_sku: bool = False
    country_invalid: bool = False
    country_label: str = ""
    billing_lines: tuple[str, ...] = ()
    shipping_lines: tuple[str, ...] = ()

    def icon_keys(self) -> list[str]:
        keys: list[str] = []
        if self.unreleased_sku:
            keys.append("print")
        if self.buyer_note.strip():
            keys.append("note")
        if self.address_mismatch:
            keys.append("alternateshippingaddress")
        if self.country_invalid:
            keys.append("country")
        return keys

    def tooltip(self) -> str:
        lines: list[str] = []
        if self.unreleased_sku:
            lines.append("Druck-/SKU-Alarm aktiv (RECHNUNGEN_SKU-FLAGS)")
        if self.buyer_note.strip():
            lines.append("Käufernotiz vorhanden:")
            lines.append(self.buyer_note.strip())
        if self.address_mismatch:
            lines.append("Abweichende Lieferanschrift:")
            lines.append(f"Rechnung: {' | '.join(self.billing_lines) or '-'}")
            lines.append(f"Lieferung: {' | '.join(self.shipping_lines) or '-'}")
        if self.country_invalid:
            lines.append(f"Lieferland außerhalb Freigabe: {self.country_label or '-'}")
        return "\n".join(line for line in lines if str(line).strip())

    def as_row_patch(self) -> dict[str, object]:
        tooltip = self.tooltip()
        return {
            "Hinweise": "",
            "__icons__Hinweise": self.icon_keys(),
            "__tooltip__Hinweise": tooltip,
            "__fg__Hinweise": "#ef4444" if tooltip else "",
        }


@dataclass(frozen=True)
class _StartPostTask:
    summary: InvoiceSummary
    flags: FulfillmentFlags
    digital_only: bool
    manual_licensed: bool = False
    buyer_note_selection: BuyerNoteReviewSelection | None = None
    deferred_warning: str = ""
    payment_only: bool = False
    deferred_output: str = ""


class InvoiceProcessingService:
    prepayment: PrepaymentService | None = None
    """Facade over sevDesk invoice clients for the Rechnungen module."""

    def __init__(
        self,
        config: AppConfig,
        invoice_client: InvoiceClient,
        settings_repo: SettingKvRepository | None = None,
        wix_orders: WixOrdersClient | None = None,
        mail_service: MailDeliveryService | None = None,
        draft_invoice_service: DraftInvoiceService | None = None,
        print_queue: PrintQueueService | None = None,
        inventory_service: InventoryService | None = None,
        delivery_note_service: DeliveryNoteService | None = None,
        customer_aftercare: CustomerAftercareService | None = None,
        offene_sendungen: OffeneSendungenService | None = None,
        search_index: InvoiceSearchIndexService | None = None,
        print_decision: Any | None = None,
        invoice_inventory: InvoiceInventoryBookingService | None = None,
        prepayment: PrepaymentService | None = None,
        digital_license_fulfillment: DigitalLicenseFulfillmentRepository | None = None,
        edu_client: EduInvoiceClient | None = None,
    ) -> None:
        self._invoices = invoice_client
        self.prepayment = prepayment
        self._prepayment_config = config.b2b_credit
        self._search_index = search_index
        self._settings_repo = settings_repo
        self._operation_claims = InvoiceOperationClaimStore(settings_repo)
        self._wix_orders = wix_orders
        self._invoice_printer = InvoicePrinter(config.printing, print_queue=print_queue)
        self._label_printer = LabelPrinter(config.printing, print_queue=print_queue)
        self._invoice_pdf_cache: OrderedDict[str, bytes] = OrderedDict()
        self._invoice_pdf_cache_revisions: dict[str, str] = {}
        self._invoice_pdf_cache_bytes = 0
        self._invoice_snapshot_lock = RLock()
        self._invoice_snapshot_generation = 0
        self._invoice_detail_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._invoice_detail_cache_updated_at: dict[str, float] = {}
        self._wix_address_cache: dict[str, list[str]] = {}
        self._wix_digital_cache: dict[str, bool] = {}
        self._wix_order_summary_cache: dict[str, dict[str, str]] = {}
        self._contact_name_cache: dict[str, str] = {}
        self._wix_hint_cache: dict[str, InvoiceListHintFlags] = {}
        self._payment_check_account_cache: dict[str, int | None] = {}
        self._sku_flags_cache: tuple[set[str], tuple[str, ...], tuple[str, ...]] | None = None
        self._sku_flags_retry_after = 0.0
        self._batch_cache: dict[
            tuple[int | None, int, int],
            tuple[float, list[dict[str, str]], list[InvoiceSummary]],
        ] = {}
        self._batch_cache_lock = Lock()
        self._batch_cache_generation = 0
        self._mail_service = mail_service
        self._edu_client = edu_client
        self._drafts = draft_invoice_service
        self._inventory = inventory_service
        self._start_stock_booking_enabled = config.inventory.start_stock_booking_enabled
        self._delivery_notes = delivery_note_service or DeliveryNoteService()
        self._customer_aftercare = customer_aftercare
        self._offene_sendungen = offene_sendungen
        self._print_decision = print_decision
        self._invoice_inventory = invoice_inventory
        self._digital_license_fulfillment = digital_license_fulfillment
        self._invoice_work_context_cache: OrderedDict[str, InvoiceWorkContext] = OrderedDict()
        self._invoice_work_context_cache_updated_at: dict[str, float] = {}

    @property
    def invoice_inventory_enabled(self) -> bool:
        """Whether finalized physical invoice lines are booked by the Hub core."""
        return self._start_stock_booking_enabled and self._invoice_inventory is not None

    def load_invoice_table_rows(
        self,
        *,
        status: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, str]]:
        """Load invoices and return rows for :class:`DataTable` (German keys)."""
        summaries = self._invoices.list_invoice_summaries(
            limit=limit,
            offset=offset,
            status=status,
        )
        self._apply_sensitive_country_flags(summaries)
        self._apply_unreleased_sku_flags(summaries)
        logger.info(
            "Loaded %s invoices from sevDesk (status=%s offset=%s limit=%s)",
            len(summaries),
            status,
            offset,
            limit,
        )
        return self._rows_with_fulfillment(summaries)

    def load_invoice_summaries(
        self,
        *,
        status: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[InvoiceSummary]:
        """Return typed summaries (e.g. for detail panel / export)."""
        summaries = self._invoices.list_invoice_summaries(
            limit=limit,
            offset=offset,
            status=status,
        )
        self._apply_sensitive_country_flags(summaries)
        self._apply_unreleased_sku_flags(summaries)
        return summaries

    def invalidate_invoice_batch_cache(self) -> None:
        """Invalidate list snapshots after an invoice is created outside this service."""
        with self._batch_cache_lock:
            self._batch_cache_generation += 1
            self._batch_cache.clear()

    def invalidate_invoice_detail_cache(self, invoice_id: str) -> None:
        """Invalidate cached detail documents before an explicit user refresh."""
        key = str(invoice_id or "").strip()
        if not key:
            return
        with self._invoice_snapshot_lock:
            self._invoice_snapshot_generation += 1
            self._drop_invoice_pdf_cache_entry(key)
            self._drop_invoice_detail_cache(key)
            self._drop_invoice_work_context_cache(key)

    def _current_invoice_snapshot_generation(self) -> int:
        with self._invoice_snapshot_lock:
            return self._invoice_snapshot_generation

    def load_invoice_batch(
        self,
        *,
        status: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, str]], list[InvoiceSummary]]:
        """Return table rows and parallel summaries for detail view."""
        key = (status, int(limit), int(offset))
        with self._batch_cache_lock:
            generation = self._batch_cache_generation
            cached = self._batch_cache.get(key)
        now = time.perf_counter()
        if cached is not None:
            ts, cached_rows, cached_summaries = cached
            if (now - ts) <= _BATCH_CACHE_TTL_SECONDS:
                return list(cached_rows), list(cached_summaries)

        summaries = self._invoices.list_invoice_summaries(
            limit=limit,
            offset=offset,
            status=status,
        )
        self._apply_sensitive_country_flags(summaries)
        self._apply_unreleased_sku_flags(summaries)
        rows = [s.as_table_row() for s in summaries]
        final_rows = self._rows_with_fulfillment(summaries, rows)
        with self._batch_cache_lock:
            if generation == self._batch_cache_generation:
                self._batch_cache[key] = (time.perf_counter(), list(final_rows), list(summaries))
        return final_rows, summaries

    def load_recent_non_draft_batch(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        request_timeout: float | None = None,
        max_retries: int | None = None,
    ) -> tuple[list[dict[str, str]], list[InvoiceSummary]]:
        """Return newest non-draft invoices for the Rechnungen history pane."""
        key = ("recent_non_draft", int(limit), int(offset))
        with self._batch_cache_lock:
            generation = self._batch_cache_generation
            cached = self._batch_cache.get(key)  # type: ignore[arg-type]
        now = time.perf_counter()
        if cached is not None:
            ts, cached_rows, cached_summaries = cached
            if (now - ts) <= _BATCH_CACHE_TTL_SECONDS:
                return list(cached_rows), list(cached_summaries)

        load_started = time.perf_counter()
        summaries = self._invoices.list_recent_non_draft_summaries(
            limit=limit,
            offset=offset,
            request_timeout=request_timeout,
            max_retries=max_retries,
        )
        injected: set[str] = set()
        if offset == 0 and self.prepayment:
            seen = {summary.id for summary in summaries}
            for invoice_id, case in self.prepayment.store.snapshot()["cases"].items():
                if invoice_id in seen or case["state"] in {"COMPLETED", "CANCELLED"}:
                    continue
                summary = self._load_summary_by_id(invoice_id)
                if summary.status_code != 100:
                    summaries.append(summary)
                    injected.add(invoice_id)
        load_ms = int((time.perf_counter() - load_started) * 1000)
        flags_started = time.perf_counter()
        self._apply_sensitive_country_flags(summaries)
        self._apply_unreleased_sku_flags(summaries)
        flags_ms = int((time.perf_counter() - flags_started) * 1000)
        rows_started = time.perf_counter()
        rows = [s.as_table_row() for s in summaries]
        rows_ms = int((time.perf_counter() - rows_started) * 1000)
        fulfillment_started = time.perf_counter()
        final_rows = self._rows_with_fulfillment(summaries, rows)
        for summary, row in zip(summaries, final_rows):
            if summary.id in injected:
                row["__prepayment_injected__"] = True
        fulfillment_ms = int((time.perf_counter() - fulfillment_started) * 1000)
        total_ms = int((time.perf_counter() - load_started) * 1000)
        if total_ms >= 250:
            logger.info(
                "Invoice batch metric load_ms=%s flags_ms=%s rows_ms=%s "
                "fulfillment_ms=%s total_ms=%s rows=%s",
                load_ms,
                flags_ms,
                rows_ms,
                fulfillment_ms,
                total_ms,
                len(final_rows),
            )
        with self._batch_cache_lock:
            if generation == self._batch_cache_generation:
                self._batch_cache[key] = (time.perf_counter(), list(final_rows), list(summaries))  # type: ignore[index]
        return final_rows, summaries

    def warm_startup_batches(
        self, *, draft_limit: int = 5, open_limit: int = 5,
        check_cancelled: Callable[[], None] | None = None,
    ) -> tuple[int, int]:
        """Warm short-lived batch cache for the first Rechnungen screen render."""
        draft_rows, _ = self.load_invoice_batch(status=100, limit=draft_limit, offset=0)
        if check_cancelled is not None:
            check_cancelled()
        open_rows, _ = self.load_recent_non_draft_batch(limit=open_limit, offset=0)
        return len(draft_rows), len(open_rows)

    def search_invoice_batch(
        self,
        query: str,
        *,
        initial_window_days: int = 100,
        window_step_days: int = 100,
    ) -> tuple[list[dict[str, str]], list[InvoiceSummary], int]:
        """Search invoices via the shared index, else sevDesk with widening date windows."""
        indexed = self._search_index.search(query) if self._search_index is not None else None
        if indexed is not None:
            summaries, searched_days = indexed
        else:
            summaries, searched_days = self._invoices.search_invoice_summaries(
                query,
                initial_window_days=initial_window_days,
                window_step_days=window_step_days,
            )
        self._apply_sensitive_country_flags(summaries)
        self._apply_unreleased_sku_flags(summaries)
        rows = [summary.as_table_row() for summary in summaries]
        return self._rows_with_fulfillment(summaries, rows), summaries, searched_days

    def sync_search_index(self, should_abort: Callable[[], bool] | None = None) -> str:
        """Fill or refresh the shared invoice search index (blocking; run in a worker)."""
        if self._search_index is None:
            return "disabled"
        return self._search_index.sync(should_abort=should_abort)

    def delete_draft_invoice(self, invoice_id: str) -> None:
        """Delete one sevDesk draft invoice after basic guard checks."""
        summary = self._load_summary_by_id(invoice_id)
        if is_retained_invoice(summary):
            raise ValueError("Zusatzrechnung ist mit einer Falschlieferung verknüpft.")
        if summary.status_code != 100:
            raise RuntimeError("Nur Entwürfe können gelöscht werden.")
        if str(summary.invoice_number or "").strip():
            raise RuntimeError("Entwurf hat bereits eine Rechnungsnummer und wird nicht gelöscht.")
        self._invoices.delete_draft_invoice(summary.id)
        if self._search_index is not None:
            self._search_index.forget(summary.id)
        invoice_key = str(summary.id or "").strip()
        if invoice_key:
            self._invalidate_invoice_caches(invoice_key)

    def read_fulfillment_flags(self, invoice_id: str) -> FulfillmentFlags:
        all_flags = self._load_fulfillment_flags_map()
        return all_flags.get(str(invoice_id), FulfillmentFlags())

    def list_start_holds(self) -> dict[str, StartHold]:
        """Read cross-PC START holds; an absent entry means the draft is ready."""
        if self._settings_repo is None:
            return {}
        raw = self._settings_repo.get_value_json(START_HOLDS_KEY)
        return self._parse_start_holds(raw)

    @staticmethod
    def _parse_start_holds(raw: str | None) -> dict[str, StartHold]:
        try:
            payload = json.loads(raw) if raw else {}
        except (TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("START-Zurückstellungen sind nicht lesbar") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("START-Zurückstellungen haben ein ungültiges Format")
        holds: dict[str, StartHold] = {}
        for invoice_id, value in payload.items():
            hold = StartHold.from_payload(str(invoice_id), value)
            if hold is None:
                raise RuntimeError("START-Zurückstellungen enthalten einen ungültigen Eintrag")
            holds[str(invoice_id)] = hold
        return holds

    def get_start_hold(self, invoice_id: str) -> StartHold | None:
        return self.list_start_holds().get(str(invoice_id or "").strip())

    def defer_invoice_from_start(
        self, invoice_id: str, reason: str, *, note: str = "", review_on: str = "",
        expected_ready: bool = False, expected_updated_at: str | None = None,
    ) -> StartHold:
        """Persist an explicit hold before any START side effect can run."""
        if self._settings_repo is None:
            raise RuntimeError("START-Zurückstellung kann nicht gespeichert werden")
        hold = StartHold.create(invoice_id, reason, note=note, review_on=review_on)
        updated_hold = hold

        def update(raw: str | None) -> str:
            nonlocal updated_hold
            try:
                data = json.loads(raw) if raw else {}
            except (TypeError, json.JSONDecodeError) as exc:
                raise RuntimeError("START-Zurückstellungen sind nicht lesbar") from exc
            if not isinstance(data, dict):
                raise RuntimeError("START-Zurückstellungen haben ein ungültiges Format")
            if expected_ready and hold.invoice_id in data:
                raise RuntimeError("Die Rechnung wurde inzwischen auf einem anderen PC zurückgestellt")
            if expected_updated_at is not None:
                current = StartHold.from_payload(hold.invoice_id, data.get(hold.invoice_id))
                if current is None or current.updated_at != expected_updated_at:
                    raise RuntimeError("Die Zurückstellung wurde auf einem anderen PC geändert")
            current = StartHold.from_payload(hold.invoice_id, data.get(hold.invoice_id))
            next_hold = hold
            if current is not None and current.updated_at:
                try:
                    current_updated_at = datetime.fromisoformat(current.updated_at)
                    next_updated_at = datetime.fromisoformat(hold.updated_at)
                except ValueError:
                    pass
                else:
                    if current_updated_at.tzinfo is None:
                        current_updated_at = current_updated_at.replace(tzinfo=timezone.utc)
                    if next_updated_at.tzinfo is None:
                        next_updated_at = next_updated_at.replace(tzinfo=timezone.utc)
                    if next_updated_at <= current_updated_at:
                        next_hold = replace(
                            hold,
                            updated_at=(current_updated_at + timedelta(microseconds=1)).isoformat(),
                        )
            updated_hold = next_hold
            data[hold.invoice_id] = next_hold.as_payload()
            return json.dumps(data, ensure_ascii=False)

        self._settings_repo.mutate_value_json(START_HOLDS_KEY, update)
        if hasattr(self, "_batch_cache_lock"):
            self.invalidate_invoice_batch_cache()
        return updated_hold

    def release_invoice_for_start(
        self, invoice_id: str, *, expected_updated_at: str | None = None
    ) -> None:
        if self._settings_repo is None:
            raise RuntimeError("START-Freigabe kann nicht gespeichert werden")
        clean_id = str(invoice_id or "").strip()
        if not clean_id:
            raise ValueError("Rechnungs-ID fehlt")

        def update(raw: str | None) -> str:
            try:
                data = json.loads(raw) if raw else {}
            except (TypeError, json.JSONDecodeError) as exc:
                raise RuntimeError("START-Zurückstellungen sind nicht lesbar") from exc
            if not isinstance(data, dict):
                raise RuntimeError("START-Zurückstellungen haben ein ungültiges Format")
            if expected_updated_at is not None:
                current = StartHold.from_payload(clean_id, data.get(clean_id))
                if current is None or current.updated_at != expected_updated_at:
                    raise RuntimeError("Die Zurückstellung wurde auf einem anderen PC geändert")
            data.pop(clean_id, None)
            return json.dumps(data, ensure_ascii=False)

        self._settings_repo.mutate_value_json(START_HOLDS_KEY, update)
        if hasattr(self, "_batch_cache_lock"):
            self.invalidate_invoice_batch_cache()

    def filter_start_ready(self, summaries: list[InvoiceSummary]) -> list[InvoiceSummary]:
        held_ids = self.list_start_holds()
        blocked = self.prepayment.discover(summaries) if self.prepayment else {}
        return [summary for summary in summaries if str(summary.id) not in held_ids and str(summary.id) not in blocked]

    def write_fulfillment_flags(self, invoice_id: str, flags: FulfillmentFlags) -> None:
        if self._settings_repo is None:
            return
        self._merge_fulfillment_flags({str(invoice_id): flags})

    def write_fulfillment_flags_batch(self, updates: dict[str, FulfillmentFlags]) -> None:
        if self._settings_repo is None or not updates:
            return
        self._merge_fulfillment_flags(
            {str(invoice_id): flags for invoice_id, flags in updates.items()}
        )

    def read_last_start_overview(self) -> dict[str, object]:
        """Return the persisted PRINT/UNRELEASED history for recent START runs."""
        if self._settings_repo is not None:
            raw = self._settings_repo.get_value_json(_LAST_START_OVERVIEW_KEY)
        else:
            try:
                raw = _LAST_START_OVERVIEW_PATH.read_text(encoding="utf-8")
            except FileNotFoundError:
                return {}
            except OSError as exc:
                logger.warning("Last START overview file could not be read: %s", exc)
                return {}
        return self._decode_start_overview(raw)

    @staticmethod
    def _decode_start_overview(raw: str | None) -> dict[str, object]:
        if not raw:
            return {}
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            logger.warning("Ignoring invalid last START overview payload")
            return {}
        return dict(payload) if isinstance(payload, dict) else {}

    def write_last_start_overview(self, payload: dict[str, object]) -> dict[str, object]:
        """Merge completed START runs and return the persisted dashboard history."""
        if self._settings_repo is not None:
            def merge(raw: str | None) -> str:
                result = merge_start_history(self._decode_start_overview(raw), payload)
                return json.dumps(result, ensure_ascii=False)

            encoded = self._settings_repo.mutate_value_json(_LAST_START_OVERVIEW_KEY, merge)
            return self._decode_start_overview(encoded)

        with _LAST_START_OVERVIEW_LOCK:
            result = merge_start_history(self.read_last_start_overview(), payload)
            _LAST_START_OVERVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary = _LAST_START_OVERVIEW_PATH.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            temporary.replace(_LAST_START_OVERVIEW_PATH)
            return result

    def read_shipping_dates(self) -> dict[str, dict[str, str]]:
        """Read per-invoice planned and actual dispatch dates, independent of run retention."""
        if self._settings_repo is not None:
            raw = self._settings_repo.get_value_json(_SHIPPING_DATES_KEY)
        else:
            try:
                raw = _SHIPPING_DATES_PATH.read_text(encoding="utf-8")
            except FileNotFoundError:
                return {}
        try:
            decoded = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError):
            logger.warning("Ignoring invalid shipping-date payload")
            return {}
        if not isinstance(decoded, dict):
            return {}
        return {
            str(key): {str(k): str(v) for k, v in row.items() if isinstance(v, (str, int))}
            for key, row in decoded.items() if isinstance(row, dict)
        }

    def update_shipping_dates(self, updates: dict[str, dict[str, str]]) -> None:
        """Merge records atomically so another PC cannot erase unrelated invoices."""
        if not updates:
            return
        for row in updates.values():
            for field in ("planned_date", "shipped_date"):
                value = row.get(field, "")
                if value and not valid_iso_date(value):
                    raise ValueError(f"Invalid {field}: {value}")

        def merge(raw: str | None) -> str:
            try:
                decoded = json.loads(raw or "{}")
            except (TypeError, json.JSONDecodeError):
                decoded = {}
            records = decoded if isinstance(decoded, dict) else {}
            for invoice_id, fields in updates.items():
                previous = records.get(str(invoice_id))
                records[str(invoice_id)] = {
                    **(previous if isinstance(previous, dict) else {}), **fields,
                }
            return json.dumps(records, ensure_ascii=False)

        if self._settings_repo is not None:
            mutate = getattr(self._settings_repo, "mutate_value_json", None)
            if callable(mutate):
                mutate(_SHIPPING_DATES_KEY, merge)
            else:
                self._settings_repo.set_value_json(
                    _SHIPPING_DATES_KEY,
                    merge(self._settings_repo.get_value_json(_SHIPPING_DATES_KEY)),
                )
            return
        _SHIPPING_DATES_PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary = _SHIPPING_DATES_PATH.with_suffix(".tmp")
        previous = self.read_shipping_dates()
        temporary.write_text(merge(json.dumps(previous, ensure_ascii=False)), encoding="utf-8")
        temporary.replace(_SHIPPING_DATES_PATH)

    def mark_plc_shipping_lane(self, invoice_id: str) -> None:
        """A created PLC label follows the Austria dispatch batch."""
        invoice_id = str(invoice_id or "").strip()
        if not invoice_id:
            return
        existing = self.read_shipping_dates().get(invoice_id)
        if not existing or existing.get("lane") == "digital":
            return
        updates = {"lane": "at", "plc": "1"}
        at_date = existing.get("at_planned_date", "")
        if at_date:
            updates["planned_date"] = at_date
        self.update_shipping_dates({invoice_id: updates})

    def classify_shipping_candidate(self, summary: InvoiceSummary) -> ShippingCandidate:
        """Use the same digital decision as START and the actual Wix delivery country."""
        wix: dict[str, str] = {}
        ref = str(summary.order_reference or "").strip()
        if ref and self._wix_orders is not None:
            try:
                wix = self._wix_orders.resolve_order_summary(ref)
            except Exception as exc:  # noqa: BLE001 - sevDesk country remains a fallback.
                logger.warning("Shipping context failed for %s: %s", ref, exc)
        plc = summary.has_plc_label_candidate()
        if ref:
            try:
                hints = self.resolve_invoice_list_hints(ref)
                note = str(hints.buyer_note or "").casefold()
                plc = plc or any(token in note for token in (
                    "plc", "post label center", "postlabelcenter", "shipping label", "versandlabel",
                ))
            except Exception:  # noqa: BLE001
                pass
        return candidate_from_summary(
            summary,
            wix_name=str(wix.get("wix_customer_name") or ""),
            wix_company=str(wix.get("wix_customer_company") or ""),
            wix_country=str(wix.get("wix_shipping_country") or ""),
            digital_only=self._start_delivery_kind(summary) != "physical",
            plc=plc,
        )

    def _merge_fulfillment_flags(self, updates: dict[str, FulfillmentFlags]) -> None:
        if self._settings_repo is None:
            return

        def merge(raw: str | None) -> str:
            payload: dict[str, object] = {}
            if raw:
                try:
                    decoded = json.loads(raw)
                except json.JSONDecodeError:
                    decoded = {}
                if isinstance(decoded, dict):
                    payload = dict(decoded)
            for invoice_id, flags in updates.items():
                payload[str(invoice_id)] = flags.as_row_payload()
            return json.dumps(payload, ensure_ascii=False)

        repo_type = type(self._settings_repo)
        has_atomic_mutator = callable(getattr(repo_type, "mutate_value_json", None))
        mutate = (
            getattr(self._settings_repo, "mutate_value_json", None) if has_atomic_mutator else None
        )
        if callable(mutate):
            mutate(_FULFILLMENT_STATUS_KEY, merge)
            return
        self._settings_repo.set_value_json(
            _FULFILLMENT_STATUS_KEY,
            merge(self._settings_repo.get_value_json(_FULFILLMENT_STATUS_KEY)),
        )

    def run_start_fullflow(
        self,
        *,
        full_mode: bool,
        print_products: bool = False,
        should_abort: Callable[[], bool] | None = None,
        progress_callback: Callable[[str], None] | None = None,
        mail_recipient_override: str | None = None,
        invoice_ids: list[str] | None = None,
        buyer_note_actions: dict[str, tuple[BuyerNoteCase, BuyerNoteReviewSelection]] | None = None,
        reviewed_drafts: Sequence[InvoiceSummary] | None = None,
        reviewed_resumes: Sequence[InvoiceSummary] | None = None,
        unavailable_print_roles: frozenset[str] = frozenset(),
    ) -> dict[str, object]:
        """Execute invoice processing flow for all open drafts (status=100)."""
        started = time.perf_counter()
        if full_mode and self._customer_aftercare is not None:
            # NEXT_START becomes eligible exactly when the following START begins.
            self._customer_aftercare.release_next_start_snoozes()
            self._customer_aftercare.check_new_orders_for_waiting_cases()
        if progress_callback is not None:
            progress_callback("START: Entwuerfe werden geladen...")
        summaries = self.filter_start_ready(
            self._load_start_target_summaries(invoice_ids=invoice_ids)
        )
        reviewed_by_id = None
        if reviewed_drafts is not None:
            reviewed_by_id = {summary.id: summary for summary in reviewed_drafts}
            summaries = [summary for summary in summaries if summary.id in reviewed_by_id]
        if full_mode:
            if invoice_ids is None or self.prepayment:
                resume_result = self._resume_incomplete_fulfillment(
                    should_abort=should_abort,
                    progress_callback=progress_callback,
                    mail_recipient_override=mail_recipient_override,
                    buyer_note_actions=buyer_note_actions,
                    reviewed_resumes=reviewed_resumes,
                    unavailable_print_roles=unavailable_print_roles,
                    **({"selected_prepayment_ids": invoice_ids} if invoice_ids is not None else {}),
                )
            else:
                resume_result = {
                    "processed": 0,
                    "failures": 0,
                    "successful": 0,
                    "aborted": False,
                }
            if bool(resume_result["aborted"]):
                summaries = []
            if progress_callback is not None:
                progress_callback("START: Wix-Kontext wird geladen...")
            self._prefetch_wix_order_context(summaries)
            delivery_kinds = {id(item): self._start_delivery_kind(item) for item in summaries}
            summaries.sort(
                key=lambda item: self._start_processing_priority(
                    item,
                    delivery_kind=delivery_kinds[id(item)],
                )
            )
            logger.info(
                "START execution plan: %s",
                " -> ".join(
                    (
                        f"{delivery_kinds[id(item)]}:"
                        f"{item.invoice_number or item.id}:"
                        f"{item.source_created_at or 'id-fallback'}"
                    )
                    for item in summaries
                ),
            )
            result = self._run_start_fullflow_print_first(
                summaries=summaries,
                delivery_kinds=delivery_kinds,
                started=started,
                print_products=print_products,
                should_abort=should_abort,
                progress_callback=progress_callback,
                mail_recipient_override=mail_recipient_override,
                buyer_note_actions=buyer_note_actions,
                reviewed_by_id=reviewed_by_id,
                unavailable_print_roles=unavailable_print_roles,
            )
            result["processed"] = int(cast(int, result["processed"])) + int(
                cast(int, resume_result["processed"])
            )
            result["failures"] = int(cast(int, result["failures"])) + int(
                cast(int, resume_result["failures"])
            )
            result["successful"] = int(cast(int, result["successful"])) + int(
                cast(int, resume_result["successful"])
            )
            result["aborted"] = bool(result["aborted"]) or bool(resume_result["aborted"])
            result["resumed"] = int(cast(int, resume_result["processed"]))
            result["resumed_deferred_output_ids"] = resume_result.get("deferred_output_ids", [])
            result["resume_failures"] = int(cast(int, resume_result["failures"]))
            result["successful_resume_ids"] = resume_result.get("successful_invoice_ids", [])
            result["changed_review_invoice_ids"] = [
                *cast(list[str], result.get("changed_review_invoice_ids", [])),
                *cast(list[str], resume_result.get("changed_review_invoice_ids", [])),
            ]
            result["blocked_mail_claim_ids"] = list(
                cast(list[str], resume_result.get("blocked_mail_claim_ids", []))
            )
            # Recovery work belongs to its original run. Its products and
            # customers must never appear in the new START snapshot.
            result["resumed_summaries"] = cast(
                list[InvoiceSummary], resume_result.get("run_summaries", [])
            )
            return result
        updates: dict[str, FulfillmentFlags] = {}
        processed = 0
        run_summaries: list[InvoiceSummary] = []
        failures = 0
        successful = 0
        skipped = 0
        skipped_invoice_ids: list[str] = []
        changed_review_invoice_ids: list[str] = []
        aborted = False
        pending_manual_license_ids: list[str] = []
        invoice_print_ids: list[str] = []
        label_print_ids: list[str] = []
        stock_consumed_invoice_ids: list[str] = []
        successful_invoice_ids: list[str] = []
        for summary in summaries:
            if should_abort is not None and should_abort():
                aborted = True
                logger.info("START aborted before invoice %s", summary.id)
                break
            processed += 1
            original_id = summary.id
            note_action = (buyer_note_actions or {}).get(original_id)
            if note_action is not None and note_action[1].action == BUYER_NOTE_SKIP:
                skipped += 1
                skipped_invoice_ids.append(original_id)
                continue
            summary = self._resolve_current_start_summary(summary)
            if reviewed_by_id is not None and not self._matches_reviewed_draft(
                summary, reviewed_by_id[original_id],
            ):
                skipped += 1
                skipped_invoice_ids.append(original_id)
                changed_review_invoice_ids.append(original_id)
                continue
            if is_retained_invoice(summary):
                skipped += 1
                skipped_invoice_ids.append(summary.id)
                continue
            run_summaries.append(summary)
            if self.get_start_hold(str(summary.id)) is not None:
                skipped += 1
                skipped_invoice_ids.append(str(summary.id))
                continue
            note_action = (buyer_note_actions or {}).get(str(summary.id))
            if note_action is not None and note_action[1].action == BUYER_NOTE_SKIP:
                skipped += 1
                skipped_invoice_ids.append(str(summary.id))
                continue
            label = summary.invoice_number or summary.order_reference or summary.id
            flags = self.read_fulfillment_flags(summary.id)

            def run_phase(phase: str, operation: Callable[[], Any]) -> Any:
                phase_started = time.perf_counter()
                try:
                    result = operation()
                except Exception:
                    logger.info(
                        "START phase invoice=%s phase=%s elapsed_ms=%s outcome=failed",
                        summary.id,
                        phase,
                        int((time.perf_counter() - phase_started) * 1000),
                    )
                    raise
                logger.info(
                    "START phase invoice=%s phase=%s elapsed_ms=%s outcome=ok",
                    summary.id,
                    phase,
                    int((time.perf_counter() - phase_started) * 1000),
                )
                return result

            try:
                if progress_callback is not None:
                    progress_callback(f"START: {label} wird vorbereitet...")
                manual_licensed = self._is_manual_licensed_delivery(summary)
                digital_only = (
                    self._is_digital_only(summary) if summary.order_reference.strip() else False
                )
                if manual_licensed:
                    summary = run_phase(
                        "manual_license_finalize",
                        lambda: self._finalize_manual_license_invoice(summary),
                    )
                    pending_manual_license_ids.append(str(summary.id))
                    flags = run_phase("payment", lambda: self._run_payment_step(summary, flags))
                    successful += 1
                    successful_invoice_ids.append(str(summary.id))
                    updates[summary.id] = flags
                    continue
                if not digital_only:
                    invoice_print_ids.append(str(summary.id))
                    label_print_ids.append(str(summary.id))
                run_phase("product_mapping", lambda: self._repair_draft_products(summary))
                if progress_callback is not None and not digital_only and full_mode:
                    progress_callback(f"START: {label} wird gedruckt...")
                flags = run_phase(
                    "finalize",
                    lambda: self._run_finalize_step(
                        summary,
                        flags,
                        digital_only=digital_only,
                        printed_copy=(full_mode and not digital_only),
                    ),
                )
                summary = self._refresh_finalized_start_summary(summary)
                if self._start_stock_booking_enabled and full_mode and not digital_only and not any(
                    marker in flags.last_warning
                    for marker in (
                        "START-Lagerbuchung fehlgeschlagen:",
                        "Product-Hub-Bestandsbuchung fehlgeschlagen:",
                    )
                ):
                    stock_consumed_invoice_ids.append(str(summary.id))
                flags = run_phase("payment", lambda: self._run_payment_step(summary, flags))
                summary = self._refresh_finalized_start_summary(summary)
                if full_mode:
                    if not digital_only:
                        flags = self._run_aftercare_delivery_note_step(summary, flags)
                        flags = run_phase(
                            "invoice_print", lambda: self._run_invoice_print_step(summary, flags)
                        )
                        if progress_callback is not None:
                            progress_callback(f"START: Label fuer {label} wird gedruckt...")
                        flags = run_phase(
                            "label_print", lambda: self._run_label_print_step_compat(
                                summary, flags,
                                shipping_lines=normalized_lines((flags.pending_delivery_note or {}).get("address_lines")),
                            )
                        )
                    flags = run_phase(
                        "wix_fulfillment",
                        lambda: self._run_product_step(
                            summary, flags, inventory_already_accounted=True
                        ),
                    )
                if progress_callback is not None:
                    progress_callback(f"START: Mail fuer {label} wird gesendet...")
                flags = run_phase(
                    "mail",
                    lambda: self._run_mail_step(
                        summary, flags, recipient_override=mail_recipient_override
                    ),
                )
                successful += 1
                successful_invoice_ids.append(str(summary.id))
            except Exception as exc:
                failures += 1
                flags = self._with_error(flags, exc)
            updates[summary.id] = flags
        self.write_fulfillment_flags_batch(updates)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "START metric total_ms=%s processed=%s failures=%s full_mode=%s print_products=%s",
            elapsed_ms,
            processed,
            failures,
            full_mode,
            print_products,
        )
        return {
            "processed": processed,
            "run_summaries": run_summaries,
            "failures": failures,
            "successful": successful,
            "skipped": skipped,
            "skipped_invoice_ids": skipped_invoice_ids,
            "changed_review_invoice_ids": changed_review_invoice_ids,
            "full_mode": full_mode,
            "print_products": bool(print_products),
            "aborted": aborted,
            "pending_digital_license_case_ids": pending_manual_license_ids,
            "invoice_print_ids": invoice_print_ids,
            "label_print_ids": label_print_ids,
            "stock_consumed_invoice_ids": stock_consumed_invoice_ids,
            "successful_invoice_ids": successful_invoice_ids,
        }

    def _run_start_fullflow_print_first(
        self,
        *,
        summaries: list[InvoiceSummary],
        delivery_kinds: dict[int, str],
        started: float,
        print_products: bool,
        should_abort: Callable[[], bool] | None,
        progress_callback: Callable[[str], None] | None,
        mail_recipient_override: str | None,
        buyer_note_actions: dict[str, tuple[BuyerNoteCase, BuyerNoteReviewSelection]] | None,
        reviewed_by_id: dict[str, InvoiceSummary] | None = None,
        unavailable_print_roles: frozenset[str] = frozenset(),
    ) -> dict[str, object]:
        """Execute full START with all physical output before Wix/mail follow-up."""
        updates: dict[str, FulfillmentFlags] = {}
        post_tasks: list[_StartPostTask] = []
        processed_ids: set[str] = set()
        failed_ids: set[str] = set()
        successful_ids: set[str] = set()
        skipped_ids: set[str] = set()
        changed_review_ids: set[str] = set()
        pending_manual_license_ids: list[str] = []
        invoice_print_ids: list[str] = []
        label_print_ids: list[str] = []
        stock_consumed_invoice_ids: list[str] = []
        finalized_summaries: dict[str, InvoiceSummary] = {}
        deferred_output_ids: set[str] = set()
        aborted = False
        persist_lock = Lock()

        def persist(summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
            # Post-processing uses a small worker pool.  Serialize the compact
            # recovery-journal update so test repositories and production DB
            # repositories observe the same atomic behavior.
            with persist_lock:
                updates[str(summary.id)] = flags
                self.write_fulfillment_flags(str(summary.id), flags)
            return flags

        def run_phase(summary: InvoiceSummary, phase: str, operation: Callable[[], Any]) -> Any:
            phase_started = time.perf_counter()
            try:
                result = operation()
            except Exception as exc:
                logger.info(
                    "START phase invoice=%s phase=%s elapsed_ms=%s outcome=failed error=%s: %s",
                    summary.id,
                    phase,
                    int((time.perf_counter() - phase_started) * 1000),
                    type(exc).__name__,
                    exc,
                )
                raise
            logger.info(
                "START phase invoice=%s phase=%s elapsed_ms=%s outcome=ok",
                summary.id,
                phase,
                int((time.perf_counter() - phase_started) * 1000),
            )
            return result

        for original_summary in summaries:
            if should_abort is not None and should_abort():
                aborted = True
                logger.info("START aborted before invoice %s", original_summary.id)
                break

            original_id = original_summary.id
            note_action = (buyer_note_actions or {}).get(original_id)
            if note_action is not None and note_action[1].action == BUYER_NOTE_SKIP:
                processed_ids.add(original_id)
                skipped_ids.add(original_id)
                continue
            summary = self._resolve_current_start_summary(original_summary)
            if reviewed_by_id is not None and not self._matches_reviewed_draft(
                summary, reviewed_by_id[original_id],
            ):
                processed_ids.add(original_id)
                skipped_ids.add(original_id)
                changed_review_ids.add(original_id)
                continue
            processed_ids.add(str(summary.id))
            if self.get_start_hold(str(summary.id)) is not None:
                skipped_ids.add(str(summary.id))
                continue
            note_action = (buyer_note_actions or {}).get(str(summary.id))
            if note_action is not None and note_action[1].action == BUYER_NOTE_SKIP:
                skipped_ids.add(str(summary.id))
                continue
            label = summary.invoice_number or summary.order_reference or summary.id
            flags = self.read_fulfillment_flags(summary.id)
            deferred_warning = ""
            finalized = False

            try:
                delivery_kind = delivery_kinds[id(original_summary)]
                bound = (
                    self._customer_aftercare.bound_redeliveries(summary.order_reference)
                    if self._customer_aftercare else []
                )
                if bound:
                    self._verify_bound_redelivery(summary, bound)
                    if unavailable_print_roles or (note_action and note_action[1].action == "delivery_note"):
                        raise RuntimeError("Nachlieferung: Drucker und zusätzlichen Käuferhinweis vor START prüfen.")
                if is_retained_invoice(summary) or is_retained_invoice(original_summary):
                    invoice_print_ids.append(summary.id)
                    label_print_ids.append(summary.id)
                    current, flags = self._run_retained_shipment(
                        summary, flags, persist, unavailable_print_roles, finalize=True,
                    )
                    finalized_summaries[summary.id] = current
                    if self._start_stock_booking_enabled and not flags.last_warning:
                        stock_consumed_invoice_ids.append(summary.id)
                    successful_ids.add(summary.id)
                    continue
                manual_licensed = delivery_kind == "manual-license"
                digital_only = delivery_kind in {"digital", "manual-license"}
                if manual_licensed or digital_only:
                    post_tasks.append(
                        _StartPostTask(
                            summary=summary,
                            flags=flags,
                            digital_only=digital_only,
                            manual_licensed=manual_licensed,
                        )
                    )
                    continue

                invoice_print_ids.append(str(summary.id))
                label_print_ids.append(str(summary.id))

                if progress_callback is not None:
                    progress_callback(f"START: {label} wird vorbereitet...")
                run_phase(summary, "product_mapping", lambda: self._repair_draft_products(summary))

                if progress_callback is not None:
                    progress_callback(f"START: {label} wird gedruckt...")
                # Persist the recovery identity before sevDesk's irreversible
                # sendBy call. If the process exits after remote finalization,
                # the next START can find the now-finalized invoice and replay
                # its idempotent inventory bookings and paper output.
                flags = persist(
                    summary,
                    self._with_error(
                        flags,
                        RuntimeError("START nach externer Rechnungsfreigabe unvollstaendig"),
                    ),
                )
                flags = persist(
                    summary,
                    run_phase(
                        summary,
                        "finalize",
                        lambda: self._run_finalize_step(
                            summary,
                            flags,
                            digital_only=False,
                            printed_copy=True,
                        ),
                    ),
                )
                summary = self._refresh_finalized_start_summary(summary)
                finalized = summary.status_code in {200, 300, 1000}
                if finalized:
                    finalized_summaries[str(summary.id)] = summary
                if self._start_stock_booking_enabled and not any(
                    marker in flags.last_warning
                    for marker in (
                        "START-Lagerbuchung fehlgeschlagen:",
                        "Product-Hub-Bestandsbuchung fehlgeschlagen:",
                    )
                ):
                    stock_consumed_invoice_ids.append(str(summary.id))
                if flags.last_warning.startswith("Product-Hub-Bestandsbuchung"):
                    deferred_warning = flags.last_warning
                if "invoice" not in unavailable_print_roles:
                    flags = persist(
                        summary,
                        run_phase(
                            summary,
                            "aftercare_delivery_note",
                            lambda: self._run_aftercare_delivery_note_step(summary, flags),
                        ),
                    )
                if note_action is not None and note_action[1].action == "delivery_note":
                    case, selection = note_action
                    address_lines = normalized_lines(selection.address_lines or case.address_lines)
                    if not address_lines:
                        raise RuntimeError(
                            "Lieferschein kann ohne Lieferadresse nicht gedruckt werden"
                        )
                    context = DeliveryNoteContext(
                        invoice_number=str(summary.invoice_number or "").strip(),
                        order_reference=str(summary.order_reference or "").strip(),
                        customer_name=case.customer_name or str(summary.contact_name or "").strip(),
                        address_lines=address_lines, products=case.products,
                        buyer_note=case.note_text, manual_note=selection.manual_note,
                    )
                    if unavailable_print_roles:
                        flags = persist(summary, replace(flags, pending_delivery_note=asdict(context)))
                    if "invoice" not in unavailable_print_roles:
                        if progress_callback is not None:
                            progress_callback(f"START: Lieferschein fuer {label} wird gedruckt...")
                        delivery_note = run_phase(summary, "delivery_note_generate", lambda: self._delivery_notes.generate_pdf(context))
                        run_phase(summary, "delivery_note_print", lambda: self._invoice_printer.print_pdf_bytes(delivery_note.read_bytes(), wait=True))
                        if flags.pending_delivery_note:
                            flags = persist(summary, replace(flags, pending_delivery_note={**flags.pending_delivery_note, "printed": True}))
                if "invoice" not in unavailable_print_roles:
                    flags = persist(summary, run_phase(
                        summary, "invoice_print", lambda: self._run_invoice_print_step(summary, flags),
                    ))
                if "label" not in unavailable_print_roles:
                    if progress_callback is not None:
                        progress_callback(f"START: Label fuer {label} wird gedruckt...")
                    flags = persist(
                        summary,
                        run_phase(
                            summary,
                            "label_print",
                            lambda: self._run_label_print_step_compat(
                                summary,
                                flags,
                                shipping_lines=(
                                    note_action[1].address_lines
                                    if note_action is not None
                                    and note_action[1].action == "delivery_note"
                                    else normalized_lines((flags.pending_delivery_note or {}).get("address_lines"))
                                ),
                                allow_without_invoice_print="invoice" in unavailable_print_roles,
                            ),
                        ),
                    )
                deferred_output = self._deferred_print_error(flags, unavailable_print_roles)
                if flags.pending_delivery_note and flags.invoice_printed and flags.label_printed:
                    flags = persist(summary, replace(flags, pending_delivery_note=None))
                if deferred_output:
                    flags = persist(summary, self._with_error(flags, RuntimeError(deferred_output)))
                    deferred_output_ids.add(str(summary.id))
                post_tasks.append(
                    _StartPostTask(
                        summary=summary,
                        flags=flags,
                        digital_only=False,
                        deferred_warning=deferred_warning,
                        deferred_output=deferred_output,
                    )
                )
            except Exception as exc:
                failed_ids.add(str(summary.id))
                if is_retained_invoice(summary) or is_retained_invoice(original_summary):
                    flags = self.read_fulfillment_flags(summary.id)
                flags = persist(summary, self._with_error(flags, exc))
                if finalized and summary.order_reference.strip() and not flags.payment_booked:
                    # A confirmed invoice can be paid even if paper output
                    # failed. Keep that error and do not dispatch Wix/mail.
                    post_tasks.append(_StartPostTask(
                        summary=summary, flags=flags, digital_only=False,
                        deferred_warning=deferred_warning, payment_only=True,
                    ))

        if post_tasks and progress_callback is not None:
            progress_callback("START: Zahlungen, Fulfillment und Mail werden nachgelagert...")

        def run_post_task(task: _StartPostTask) -> tuple[str, FulfillmentFlags, bool | None]:
            summary = task.summary
            label = summary.invoice_number or summary.order_reference or summary.id
            flags = task.flags
            try:
                if task.payment_only:
                    flags = self._run_payment_after_output_failure(task)
                    return str(summary.id), flags, False
                if self.get_start_hold(str(summary.id)) is not None:
                    return str(summary.id), flags, None
                # A manual licensed delivery is also technically digital-only.
                # Handle the more specific branch first so it cannot fall
                # through to automatic Wix fulfillment and sevDesk mail.
                if task.manual_licensed:
                    if progress_callback is not None:
                        progress_callback(
                            f"START: {label} wird als digitale Lieferung vorbereitet..."
                        )
                    summary = self._finalize_manual_license_invoice(summary)
                    if summary.status_code in {200, 300, 750, 1000}:
                        with persist_lock:
                            finalized_summaries[str(summary.id)] = summary
                    with persist_lock:
                        pending_manual_license_ids.append(str(summary.id))
                    flags = persist(
                        summary,
                        run_phase(
                            summary, "payment", lambda: self._run_payment_step(summary, flags)
                        ),
                    )
                    summary = self._refresh_finalized_start_summary(summary)
                    if summary.status_code in {200, 300, 750, 1000}:
                        with persist_lock:
                            finalized_summaries[str(summary.id)] = summary
                    return str(summary.id), flags, True
                if task.digital_only:
                    if progress_callback is not None:
                        progress_callback(f"START: {label} wird vorbereitet...")
                    run_phase(
                        summary, "product_mapping", lambda: self._repair_draft_products(summary)
                    )
                    flags = persist(
                        summary,
                        run_phase(
                            summary,
                            "finalize",
                            lambda: self._run_finalize_step(
                                summary,
                                flags,
                                digital_only=True,
                                printed_copy=False,
                            ),
                        ),
                    )
                    summary = self._refresh_finalized_start_summary(summary)
                    if summary.status_code in {200, 300, 750, 1000}:
                        with persist_lock:
                            finalized_summaries[str(summary.id)] = summary
                    flags = persist(
                        summary,
                        run_phase(
                            summary, "payment", lambda: self._run_payment_step(summary, flags)
                        ),
                    )
                    summary = self._refresh_finalized_start_summary(summary)
                elif not flags.payment_booked:
                    flags = persist(
                        summary,
                        run_phase(
                            summary, "payment", lambda: self._run_payment_step(summary, flags)
                        ),
                    )
                    summary = self._refresh_finalized_start_summary(summary)
                flags = persist(
                    summary,
                    run_phase(
                        summary,
                        "wix_fulfillment",
                        lambda: self._run_product_step_compat(summary, flags),
                    ),
                )
                if progress_callback is not None:
                    progress_callback(f"START: Mail fuer {label} wird gesendet...")
                flags = run_phase(
                    summary,
                    "mail",
                    lambda: self._run_mail_step(
                        summary, flags, recipient_override=mail_recipient_override
                    ),
                )
                if task.deferred_warning:
                    flags = self._next_flags(flags, last_warning=task.deferred_warning)
                if task.deferred_output:
                    flags = self._with_error(flags, RuntimeError(task.deferred_output))
                return str(summary.id), flags, True
            except Exception as exc:
                return str(summary.id), self._with_error(flags, exc), False

        if post_tasks:
            post_started = time.perf_counter()
            workers = min(_START_POST_WORKERS, len(post_tasks))
            logger.info(
                "START post-processing start tasks=%s workers=%s",
                len(post_tasks),
                workers,
            )
            with ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="invoice-start-post",
            ) as executor:
                futures = {executor.submit(run_post_task, task): task for task in post_tasks}
                for future in as_completed(futures):
                    summary_id, flags, success = future.result()
                    persist(futures[future].summary, flags)
                    if success:
                        successful_ids.add(summary_id)
                    elif success is None:
                        skipped_ids.add(summary_id)
                    else:
                        failed_ids.add(summary_id)
            logger.info(
                "START post-processing done elapsed_ms=%s tasks=%s workers=%s",
                int((time.perf_counter() - post_started) * 1000),
                len(post_tasks),
                workers,
            )

        self.write_fulfillment_flags_batch(updates)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        processed = len(processed_ids)
        failures = len(failed_ids)
        successful = len(successful_ids)
        logger.info(
            "START metric total_ms=%s processed=%s failures=%s full_mode=%s print_products=%s",
            elapsed_ms,
            processed,
            failures,
            True,
            print_products,
        )
        return {
            "processed": processed,
            "run_summaries": [
                summary for summary in summaries if str(summary.id) in processed_ids
            ],
            "finalized_run_summaries": list(finalized_summaries.values()),
            "deferred_output_ids": sorted(deferred_output_ids),
            "failures": failures,
            "successful": successful,
            "skipped": len(skipped_ids),
            "skipped_invoice_ids": sorted(skipped_ids),
            "changed_review_invoice_ids": sorted(changed_review_ids),
            "full_mode": True,
            "print_products": bool(print_products),
            "aborted": aborted,
            "pending_digital_license_case_ids": pending_manual_license_ids,
            "invoice_print_ids": invoice_print_ids,
            "label_print_ids": label_print_ids,
            "stock_consumed_invoice_ids": stock_consumed_invoice_ids,
            "successful_invoice_ids": sorted(successful_ids),
        }

    @staticmethod
    def _matches_reviewed_invoice(current: InvoiceSummary, reviewed: InvoiceSummary) -> bool:
        return (
            current.id == reviewed.id
            and current.order_reference.strip() == reviewed.order_reference.strip()
            and current.invoice_number.strip() == reviewed.invoice_number.strip()
        )

    def _matches_reviewed_draft(self, current: InvoiceSummary, reviewed: InvoiceSummary) -> bool:
        return current.status_code in {None, 100} and self._matches_reviewed_invoice(current, reviewed)

    def _run_product_step_compat(
        self, summary: InvoiceSummary, flags: FulfillmentFlags
    ) -> FulfillmentFlags:
        """Keep lightweight legacy test/adapters compatible with the new kwarg."""
        try:
            return self._run_product_step(summary, flags, inventory_already_accounted=True)
        except TypeError as exc:
            if "unexpected keyword argument" not in str(exc):
                raise
            return self._run_product_step(summary, flags)

    def _run_label_print_step_compat(
        self,
        summary: InvoiceSummary,
        flags: FulfillmentFlags,
        *,
        shipping_lines: tuple[str, ...] = (),
        allow_without_invoice_print: bool = False,
    ) -> FulfillmentFlags:
        """Use the review-confirmed address while preserving legacy adapters."""
        if allow_without_invoice_print:
            return self._run_label_print_step(
                summary, flags, shipping_lines_override=shipping_lines,
                allow_without_invoice_print=True,
            )
        if not shipping_lines:
            return self._run_label_print_step(summary, flags)
        try:
            return self._run_label_print_step(
                summary,
                flags,
                shipping_lines_override=shipping_lines,
            )
        except TypeError as exc:
            if "unexpected keyword argument" not in str(exc):
                raise
            return self._run_label_print_step(summary, flags)

    @staticmethod
    def _deferred_print_error(flags: FulfillmentFlags, unavailable: frozenset[str]) -> str:
        missing = [label for role, label, done in (
            ("invoice", "Rechnungsdruck", flags.invoice_printed),
            ("label", "Etikettendruck", flags.label_printed),
        ) if role in unavailable and not done]
        if "invoice" in unavailable and flags.pending_delivery_note and not flags.pending_delivery_note.get("printed"):
            missing.append("Lieferschein")
        return "Druck nachholen: " + ", ".join(missing) if missing else ""

    @staticmethod
    def _start_datetime(value: object) -> datetime | None:
        """Return one comparable UTC-naive timestamp for a sevDesk date value."""
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed

    def _start_delivery_kind(self, summary: InvoiceSummary) -> str:
        """Return the existing START lane once for sorting and execution."""
        if self._is_manual_licensed_delivery(summary):
            return "manual-license"
        return "digital" if self._is_digital_only(summary) else "physical"

    def _start_processing_priority(
        self,
        summary: InvoiceSummary,
        *,
        delivery_kind: str | None = None,
    ) -> tuple[int, int, datetime, int, int, str, str]:
        """Sort longest-waiting paper work first and digital work after it.

        The operational age starts when sevDesk creates the draft.  A manually
        changed or backdated ``invoiceDate`` must not move newer work ahead of
        drafts that have already been waiting.  Numeric sevDesk ID is the
        deterministic ascending fallback and tie-breaker.
        """
        kind = delivery_kind or self._start_delivery_kind(summary)
        kind_rank = {"physical": 0, "digital": 1, "manual-license": 2}[kind]
        created_time = self._start_datetime(summary.source_created_at)
        if created_time is None:
            logger.warning(
                "START chronology has no valid create date invoice=%s; using ID fallback",
                summary.id,
            )

        raw_id = str(summary.id or "").strip()
        numeric_id = int(raw_id) if raw_id.isdigit() else 0
        non_numeric_id = 0 if raw_id.isdigit() else 1
        return (
            kind_rank,
            1 if created_time is None else 0,
            created_time or datetime.max,
            non_numeric_id,
            numeric_id,
            str(summary.invoice_number or "").casefold(),
            raw_id.casefold(),
        )

    def build_invoice_inventory_requirements(
        self,
        *,
        invoice_ids: list[str] | None = None,
        summaries: Sequence[InvoiceSummary] | None = None,
    ) -> dict[str, dict[str, int]]:
        """Return physical invoice demand grouped by invoice and SKU."""
        if summaries is None:
            summaries = self._load_start_target_summaries(invoice_ids=invoice_ids)
        if self.prepayment:
            summaries = self.filter_start_ready(list(summaries))
        requirements: dict[str, dict[str, int]] = {}
        wix_available = self._wix_orders is not None and self._wix_orders.has_credentials()
        for summary in summaries:
            invoice_id = str(summary.id or "").strip()
            if not invoice_id or is_retained_invoice(summary):
                # The retained part was already shipped. Its stock booking belongs to the
                # invoice, but it must never trigger a new score print in the START preflight.
                continue
            per_invoice: dict[str, int] = {}
            reference = str(summary.order_reference or "").strip()
            wix_summary = self._get_wix_order_summary_cached(reference) if reference and wix_available else {}
            if reference and self._is_manual_licensed_delivery(summary):
                continue
            if wix_summary and self._is_digital_only(summary):
                continue
            if wix_summary and self._wix_orders is not None:
                try:
                    items = self._wix_orders.fetch_order_line_items(reference)
                except Exception as exc:
                    raise RuntimeError(
                        f"Wix-Inventar-Preflight fehlgeschlagen fuer Bestellung {reference}: {exc}"
                    ) from exc
                for item in items:
                    sku = str(getattr(item, "sku", "") or "").strip().upper()
                    if not sku or bool(getattr(item, "is_digital", False)):
                        continue
                    try:
                        qty = int(getattr(item, "qty", 0) or 0)
                    except (TypeError, ValueError) as exc:
                        raise RuntimeError(
                            f"Ungueltige Wix-Menge fuer {reference}/{sku}"
                        ) from exc
                    if qty < 0:
                        raise RuntimeError(f"Negative Wix-Menge fuer {reference}/{sku}")
                    if qty:
                        per_invoice[sku] = per_invoice.get(sku, 0) + qty
            else:
                context = self.load_invoice_work_context(summary, load_positions=True, force=True)
                if not context.positions_loaded:
                    detail = context.positions_error or "Rechnungspositionen fehlen"
                    raise RuntimeError(
                        f"Inventarvorpruefung fuer {invoice_id} unvollstaendig: {detail}"
                    )
                for position in context.positions:
                    if position.kind != "product":
                        continue
                    if not position.sku:
                        raise RuntimeError(
                            f"Inventarvorpruefung fuer {invoice_id}: Produktposition ohne SKU"
                        )
                    if not position.quantity_is_integer:
                        raise RuntimeError(
                            f"Inventarvorpruefung fuer {invoice_id}: Bruchmenge bei {position.sku}"
                        )
                    quantity = position.quantity_int
                    if quantity > 0:
                        per_invoice[position.sku] = per_invoice.get(position.sku, 0) + quantity
            if per_invoice:
                requirements[invoice_id] = per_invoice
        return requirements

    def build_inventory_requirements(
        self,
        *,
        invoice_ids: list[str] | None = None,
    ) -> dict[str, int]:
        """Aggregate physical product quantities for the exact START scope."""
        aggregate: dict[str, int] = {}
        for per_invoice in self.build_invoice_inventory_requirements(invoice_ids=invoice_ids).values():
            for sku, quantity in per_invoice.items():
                aggregate[sku] = aggregate.get(sku, 0) + quantity
        return aggregate

    def is_manual_licensed_delivery(self, summary: InvoiceSummary) -> bool:
        """Public classification used by START pre-flight UI components."""
        return self._is_manual_licensed_delivery(summary)

    def load_start_review_scope(self, *, invoice_ids: list[str] | None = None) -> list[InvoiceSummary]:
        """Use the same draft loader as the normal START execution."""
        return self.filter_start_ready(self._load_start_target_summaries(invoice_ids=invoice_ids))

    def load_buyer_note_cases(
        self, summaries: list[InvoiceSummary],
        *, order_mail: dict[str, tuple[OrderMailNotice, ...]] | None = None,
        resuming: Sequence[InvoiceSummary] = (),
    ) -> list[BuyerNoteCase]:
        """Resolve source-aware buyer notes for one exact START scope."""
        cases: list[BuyerNoteCase] = []
        for summary in summaries:
            mail_notices = (order_mail or {}).get(summary.id, ())
            sources: list[BuyerNoteSource] = []
            if str(summary.buyer_note or "").strip():
                sources.append(
                    BuyerNoteSource(
                        "sevdesk_invoice", "sevDesk-Rechnung", summary.buyer_note.strip()
                    )
                )

            ref = str(summary.order_reference or "").strip()
            order: dict[str, Any] = {}
            if ref and self._wix_orders is not None and self._wix_orders.has_credentials():
                try:
                    order = self._wix_orders.resolve_order(ref) or {}
                except Exception as exc:  # noqa: BLE001 - review remains available with sevDesk data.
                    logger.warning("Buyer-note Wix resolve failed ref=%s: %s", ref, exc)
            if order:
                wix_note = str(order.get("buyerNote") or order.get("buyerNotes") or "").strip()
                if wix_note:
                    sources.append(BuyerNoteSource("wix_order", "Wix-Bestellung", wix_note))

            if not sources and not mail_notices:
                continue

            address = self._get_wix_address_lines_cached(ref) if ref else []
            raw_items = _list_or_empty(order.get("lineItems"))
            item_dicts = [item for item in raw_items if isinstance(item, dict)]
            physical: bool | None = None
            if item_dicts and self._wix_orders is not None:
                classifier = getattr(self._wix_orders, "order_is_digital_only", None)
                physical = not (
                    classifier(order) if callable(classifier) else all(
                        self._wix_orders.line_item_is_digital(item) for item in item_dicts
                    )
                )
            products: list[BuyerNoteProduct] = []
            if ref and self._wix_orders is not None and physical is not False:
                # Keep mixed/unknown orders useful for the review by loading
                # normalized line items once; digital-only products are filtered.
                try:
                    items = self._wix_orders.fetch_order_line_items(ref)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Buyer-note line-item resolve failed ref=%s: %s", ref, exc)
                    items = []
                for item in items:
                    products.append(
                        BuyerNoteProduct(
                            quantity=str(getattr(item, "qty", 1) or 1),
                            name=str(getattr(item, "name", "") or "").strip(),
                            sku=str(getattr(item, "sku", "") or "").strip(),
                            note=str(getattr(item, "note", "") or "").strip(),
                        )
                    )
            if not address:
                try:
                    fallback = _dict_or_empty(
                        self.get_cached_invoice_detail_context(summary)
                        or self.get_invoice_detail_context(summary)
                    )
                    fallback_lines = _list_or_empty(fallback.get("shipping_lines"))
                    address = [
                        str(line).strip()
                        for line in fallback_lines
                        if str(line).strip()
                    ]
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Buyer-note address fallback failed invoice=%s: %s", summary.id, exc
                    )

            customer_name = str(summary.contact_name or "").strip()
            customer_email = ""
            if order and self._wix_orders is not None:
                try:
                    order_summary = self._wix_orders.resolve_order_summary(ref)
                    customer_name = str(order_summary.get("wix_customer_name") or customer_name).strip()
                    customer_email = str(order_summary.get("wix_customer_email") or "").strip()
                except Exception:  # noqa: BLE001
                    pass
            if not customer_email:
                try:
                    detail = self.get_cached_invoice_detail_context(summary) or self.get_invoice_detail_context(summary)
                    customer_email = str(detail.get("customer_email") or "").strip()
                except Exception:  # noqa: BLE001
                    pass
            cases.append(
                BuyerNoteCase(
                    invoice_id=str(summary.id or "").strip(),
                    invoice_number=str(summary.invoice_number or "").strip(),
                    order_reference=ref,
                    customer_name=customer_name,
                    sources=tuple(sources),
                    physical_delivery=physical,
                    address_lines=normalized_lines(address),
                    products=tuple(products),
                    customer_email=customer_email,
                    order_mail=mail_notices,
                )
            )
        for summary in resuming:
            mail_notices = (order_mail or {}).get(summary.id, ())
            if mail_notices:
                cases.append(BuyerNoteCase(
                    invoice_id=summary.id, invoice_number=summary.invoice_number,
                    order_reference=summary.order_reference, customer_name=summary.contact_name,
                    order_mail=mail_notices, resume_only=True,
                ))
        return cases

    def _prefetch_wix_order_context(self, summaries: list[InvoiceSummary]) -> None:
        wix_orders = self._wix_orders
        if wix_orders is None or not wix_orders.has_credentials():
            return
        refs = sorted({s.order_reference.strip() for s in summaries if s.order_reference.strip()})
        if not refs:
            return

        missing = [
            ref
            for ref in refs
            if ref not in self._wix_address_cache or ref not in self._wix_digital_cache
        ]
        if not missing:
            return

        started = time.perf_counter()

        def load_ref(ref: str) -> tuple[str, list[str], bool]:
            if not hasattr(wix_orders, "resolve_order"):
                lines = wix_orders.resolve_order_address_lines(ref)
                digital_only = bool(wix_orders.is_reference_digital_only(ref))
                return ref, list(lines), digital_only
            order = wix_orders.resolve_order(ref)
            if not order:
                return ref, [], False
            lines = wix_orders.best_address_lines_from_order(order)
            raw_items = _list_or_empty(order.get("lineItems"))
            item_dicts = [item for item in raw_items if isinstance(item, dict)]
            digital_classifier = getattr(wix_orders, "order_is_digital_only", None)
            digital_only = (bool(digital_classifier(order)) if callable(digital_classifier) else
                            bool(item_dicts) and all(wix_orders.line_item_is_digital(item) for item in item_dicts))
            return ref, lines, bool(digital_only)

        for ref_to_load in missing:
            try:
                ref, lines, digital_only = load_ref(ref_to_load)
                self._wix_address_cache[ref] = list(lines)
                self._wix_digital_cache[ref] = digital_only
            except Exception as exc:
                logger.warning("Wix prefetch failed: %s", exc)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "START metric wix_prefetch_ms=%s refs=%s workers=serial",
            elapsed_ms,
            len(missing),
        )

    def _get_wix_address_lines_cached(self, reference: str) -> list[str]:
        ref = str(reference or "").strip()
        if not ref or self._wix_orders is None or not self._wix_orders.has_credentials():
            return []
        cached = self._wix_address_cache.get(ref)
        if cached is not None:
            return list(cached)
        lines = self._wix_orders.resolve_order_address_lines(ref)
        self._wix_address_cache[ref] = list(lines)
        return list(lines)

    def _get_wix_order_summary_cached(self, reference: str) -> dict[str, str]:
        ref = str(reference or "").strip()
        if not ref or self._wix_orders is None or not self._wix_orders.has_credentials():
            return {}
        cached = self._wix_order_summary_cache.get(ref)
        if cached is not None:
            return dict(cached)
        summary = self._wix_orders.resolve_order_summary(ref)
        normalized = summary if isinstance(summary, dict) else {}
        self._wix_order_summary_cache[ref] = dict(normalized)
        return dict(normalized)

    def _is_digital_only(self, summary: InvoiceSummary) -> bool:
        ref = str(summary.order_reference or "").strip()
        if not ref or self._wix_orders is None or not self._wix_orders.has_credentials():
            return False
        cached = self._wix_digital_cache.get(ref)
        if cached is not None:
            return bool(cached)
        try:
            resolved = bool(self._wix_orders.is_reference_digital_only(ref))
        except Exception as exc:
            logger.warning("Wix digital-only resolve failed ref=%s: %s", ref, exc)
            resolved = False
        self._wix_digital_cache[ref] = resolved
        return resolved

    def _is_manual_licensed_delivery(self, summary: InvoiceSummary) -> bool:
        """Return whether this is a custom, paid digital-license order.

        Keep the rule in the Wix client so START and the Digital License
        wizard cannot drift apart.  Older test doubles only expose the legacy
        method, therefore the fallback is intentionally compatible.
        """
        ref = str(summary.order_reference or "").strip()
        if not ref or self._wix_orders is None or not self._wix_orders.has_credentials():
            return False
        mixed = getattr(self._wix_orders, "is_reference_mixed_legacy_license", None)
        if callable(mixed) and mixed(ref):
            raise RuntimeError(
                f"Wix-Bestellung {ref} enthält digitale unveröffentlichte Noten und andere Artikel. "
                "Bitte die gemischte Altbestellung manuell klären, bevor START sie verarbeitet."
            )
        resolver = getattr(self._wix_orders, "is_reference_manual_licensed_delivery", None)
        if not callable(resolver):
            resolver = getattr(self._wix_orders, "is_reference_manual_digital_license", None)
        if not callable(resolver):
            return False
        try:
            return bool(resolver(ref))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Wix manual digital-license resolve failed ref=%s: %s", ref, exc)
            return False

    def _finalize_manual_license_invoice(self, summary: InvoiceSummary) -> InvoiceSummary:
        # Record the handoff before the draft can disappear from the START scope.
        if self._digital_license_fulfillment is not None:
            self._digital_license_fulfillment.upsert_candidate(
                invoice_id=summary.id,
                invoice_number=summary.invoice_number,
                order_reference=summary.order_reference,
            )
        return self.finalize_invoice_without_delivery(summary)

    def finalize_invoice_without_delivery(self, summary: InvoiceSummary) -> InvoiceSummary:
        """Finalize a sevDesk invoice without printing or sending an email."""
        current = self._resolve_current_start_summary(summary)
        self._assert_prepayment_allowed(current)
        if is_retained_invoice(current):
            raise ValueError("Für Falschlieferungen START mit Druck verwenden.")
        if int(current.status_code or 0) == 100:
            self._send_invoice_document_once(current.id, send_type="VPDF")
            current = self._resolve_current_start_summary(current)
        return current

    def _send_invoice_document_once(self, invoice_id: str, *, send_type: str) -> None:
        """Finalize one invoice behind the same durable claim used by START/manual paths."""
        if send_type not in {"VPR", "VPDF"}:
            raise ValueError("Rechnungsfreigabe erlaubt nur VPR oder VPDF, keinen sevDesk-Mailversand.")
        claim = self._operation_claims.acquire(invoice_id, "invoice_finalize")
        if not claim.acquired:
            if claim.state == "succeeded":
                self._invalidate_invoice_caches(invoice_id)
                return
            raise RuntimeError(
                f"Rechnungsfreigabe nicht gestartet: Claim-Status {claim.state}; "
                "Belegstatus pruefen, bevor erneut freigegeben wird."
            )
        try:
            self._invoices.send_invoice_document(invoice_id, send_type=send_type, send_draft=False)
        except Exception as finalize_error:
            try:
                refreshed = self._invoices.fetch_invoice_by_id(invoice_id)
            except Exception as probe_error:  # noqa: BLE001 - status cannot be reconciled.
                self._operation_claims.finish(claim, "unknown", error=str(probe_error))
                raise RuntimeError(
                    f"Rechnungsstatus fuer {invoice_id} nach Freigabeversuch unklar."
                ) from finalize_error
            state = self._invoice_finalization_state(refreshed)
            if state == "final":
                self._operation_claims.finish(claim, "succeeded")
                self._invalidate_invoice_caches(invoice_id)
                return
            if state == "draft":
                self._operation_claims.finish(claim, "failed", error=str(finalize_error))
                raise
            self._operation_claims.finish(claim, "unknown", error=str(finalize_error))
            raise RuntimeError(
                f"Rechnungsstatus fuer {invoice_id} nach Freigabeversuch unklar."
            ) from finalize_error
        self._operation_claims.finish(claim, "succeeded")
        self._invalidate_invoice_caches(invoice_id)

    def export_final_invoice_pdf(self, invoice_id: str, target_dir: Path | str) -> Path:
        """Persist the validated final invoice PDF for Outlook attachments."""
        summary = self._load_summary_by_id(invoice_id)
        pdf_bytes = self._get_invoice_pdf_bytes(
            summary.id,
            expected_invoice_number=summary.invoice_number,
            source_updated_at=summary.source_updated_at,
        )
        if not pdf_bytes:
            raise RuntimeError("PDF nicht verfügbar")
        directory = Path(target_dir).expanduser().resolve(strict=False)
        directory.mkdir(parents=True, exist_ok=True)
        invoice_number = str(summary.invoice_number or summary.id or "invoice").strip()
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", invoice_number).strip("._") or "invoice"
        target = directory / f"{safe}.pdf"
        target.write_bytes(pdf_bytes)
        return target

    def export_invoice_preview_pdf(self, invoice_id: str, target_dir: Path | str) -> Path:
        """Persist a rendered invoice PDF for local viewing without fulfillment effects."""
        summary = self._load_summary_by_id(invoice_id)
        pdf_bytes = self._get_invoice_pdf_bytes(
            summary.id,
            expected_invoice_number=summary.invoice_number,
            source_updated_at=summary.source_updated_at,
        )
        if not pdf_bytes:
            raise RuntimeError("PDF nicht verfuegbar")
        directory = Path(target_dir).expanduser().resolve(strict=False)
        directory.mkdir(parents=True, exist_ok=True)
        invoice_number = str(summary.invoice_number or summary.id or "invoice").strip()
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", invoice_number).strip("._") or "invoice"
        # Keep every preview distinct: an external PDF viewer may still lock an
        # earlier file while the user opens the same invoice again.
        target = directory / f"{safe}_{int(time.time() * 1000)}.pdf"
        target.write_bytes(pdf_bytes)
        return target

    def retry_fulfillment_step(
        self,
        invoice_id: str,
        step: str,
        *,
        mail_recipient_override: str | None = None,
    ) -> FulfillmentFlags:
        """Retry one fulfillment step for a single invoice and persist state."""
        summary = self._load_summary_by_id(invoice_id)
        self._assert_prepayment_allowed(summary)
        flags = self.read_fulfillment_flags(summary.id)
        if step == "label_printed":
            next_flags = self._run_label_print_step(summary, flags)
        elif step == "invoice_printed":
            next_flags = self._run_invoice_print_step(summary, flags)
        elif step == "product_ready":
            next_flags = self._run_product_step(summary, flags)
        elif step == "mail_sent":
            next_flags = self._run_mail_step(
                summary, flags, recipient_override=mail_recipient_override
            )
        elif step == "wix_fulfilled":
            next_flags = self._run_product_step(summary, flags)
        elif step == "payment_booked":
            next_flags = self._run_payment_step(summary, flags)
        else:
            raise ValueError(f"Unbekannter Schritt: {step}")
        self.write_fulfillment_flags(summary.id, next_flags)
        return next_flags

    def print_label_for_invoice(
        self,
        invoice_id: str,
        *,
        override_lines: list[str] | None = None,
        wait: bool = True,
    ) -> FulfillmentFlags:
        """Print one shipping label for *invoice_id* and persist ``label_printed``.

        ``override_lines`` allows UI-edited address lines to be used instead of the
        address resolved from Wix/sevDesk.
        """
        summary = self._load_summary_by_id(invoice_id)
        flags = self.read_fulfillment_flags(summary.id)
        self._assert_prepayment_allowed(summary)
        lines = [
            str(line or "").strip() for line in (override_lines or []) if str(line or "").strip()
        ]
        if is_retained_invoice(summary):
            case = self._retained_case(summary)
            lines = json.loads(case.address_lines_json)
        if not lines:
            full = self._invoices.fetch_invoice_by_id(summary.id)
            lines = self._shipping_lines_from_invoice(full, summary)
        if not lines:
            raise RuntimeError("Keine Lieferadresse für Labeldruck")
        if not wait:
            raise ValueError("Labeldruck muss vor der Statusspeicherung bestaetigt sein")
        self._prepayment_output_once(summary.id, "prepayment_label_print", lambda: self._label_printer.print_address(lines, wait=True))
        next_flags = self._next_flags(flags, label_printed=True)
        self.write_fulfillment_flags(summary.id, next_flags)
        return next_flags

    def print_run_documents(
        self,
        invoice_ids: list[str],
        *,
        labels: bool,
    ) -> dict[str, object]:
        """Print every persisted invoice or label target from one START run."""
        normalized_ids = list(
            dict.fromkeys(
                str(invoice_id or "").strip()
                for invoice_id in invoice_ids
                if str(invoice_id or "").strip()
            )
        )
        printed_ids: list[str] = []
        failures: list[dict[str, str]] = []
        for invoice_id in normalized_ids:
            try:
                if labels:
                    self.print_label_for_invoice(invoice_id, wait=True)
                else:
                    self.print_invoice_for_invoice(invoice_id)
                printed_ids.append(invoice_id)
            except Exception as exc:  # noqa: BLE001 - continue the requested batch.
                logger.warning(
                    "START run batch %s failed invoice=%s: %s",
                    "label print" if labels else "invoice print",
                    invoice_id,
                    exc,
                )
                failures.append({"invoice_id": invoice_id, "error": str(exc)})
        return {
            "kind": "labels" if labels else "invoices",
            "requested": len(normalized_ids),
            "printed": len(printed_ids),
            "printed_ids": printed_ids,
            "failures": failures,
        }

    def print_invoice_for_invoice(self, invoice_id: str) -> FulfillmentFlags:
        """Print one invoice through the configured invoice printer and persist state."""
        summary = self._load_summary_by_id(invoice_id)
        flags = self.read_fulfillment_flags(summary.id)
        next_flags = self._run_invoice_print_step(summary, flags)
        self.write_fulfillment_flags(summary.id, next_flags)
        return next_flags

    def send_invoice_mail_for_invoice(
        self,
        summary: InvoiceSummary,
        *,
        recipient_override: str | None = None,
    ) -> tuple[FulfillmentFlags, str, str]:
        """Send one invoice manually or through START using a shared durable claim."""
        self._assert_prepayment_allowed(summary)
        flags = self.read_fulfillment_flags(summary.id)
        invoice = self._fetch_invoice_detail(
            summary.id,
            expected_source_updated_at=summary.source_updated_at,
        )
        route = self._edu_invoice_route(summary, invoice)
        if is_retained_invoice(summary) or is_retained_invoice(InvoiceSummary.from_api_object(invoice)):
            case = self._retained_case(summary)
            validate_retained_invoice(case, invoice, self._invoices.fetch_invoice_positions(summary.id))
            recipient = str(retained_plan(case)["email"])
            proof = self._operation_claims.get(summary.id, "retained_delivery_print")
            if not recipient or not flags.invoice_printed or not flags.label_printed or route or (
                proof is None or proof.state != "succeeded"
            ):
                raise ValueError("E-Mail für die Zusatzrechnung nicht freigegeben.")
            if recipient_override and recipient_override != recipient:
                raise ValueError("Abweichender Empfänger der Zusatzrechnung.")
            if not self._invoices.contact_has_email(case.sevdesk_contact_id, recipient):
                raise ValueError("Empfänger der Zusatzrechnung prüfen.")
            recipient_override = recipient
            subject = f"Zusatzrechnung {summary.invoice_number} zu {case.source_invoice_number}"
            text_body = (
                "Guten Tag,\n\nvielen Dank, dass Sie die versehentlich gelieferte Ausgabe übernehmen. "
                "Im Anhang finden Sie die vereinbarte Zusatzrechnung für diese Ausgabe. "
                "Die ursprünglich bestellten Noten liefern wir versandkostenfrei nach. "
                "Die Rechnung liegt dem Paket auch in Papierform bei. Bitte begleichen Sie sie nur einmal."
            )
        elif route and str(invoice.get("invoiceType") or "").upper() == "MA":
            number = self._invoice_number(summary, invoice)
            subject, text_body = f"Mahnung {number}", "Guten Tag,\n\nanbei erhalten Sie Ihre Mahnung."
        else:
            mail_kind = self._invoice_mail_kind(summary, flags)
            subject, text_body = self._build_mail_content(summary, invoice, kind=mail_kind)
        to_email = route.to if route else (
            str(recipient_override or "").strip() or self._resolve_customer_email(summary, invoice)
        )
        if flags.mail_sent or self._sevdesk_mail_sent(invoice):
            next_flags = self._next_flags(flags, mail_sent=True)
            self.write_fulfillment_flags(summary.id, next_flags)
            logger.info("Invoice %s: email skipped (already sent)", summary.id)
            return next_flags, to_email, subject
        if not to_email:
            raise RuntimeError("Keine E-Mail-Adresse fuer Rechnungsversand")

        claim = self._operation_claims.acquire(summary.id, "invoice_mail")
        if not claim.acquired:
            if claim.state == "succeeded":
                next_flags = self._next_flags(flags, mail_sent=True)
                self.write_fulfillment_flags(summary.id, next_flags)
                return next_flags, to_email, subject
            raise RuntimeError(
                f"Rechnungs-Mail nicht gestartet: Claim-Status {claim.state}; "
                "Status pruefen, bevor erneut gesendet wird."
            )

        if self._mail_service is None or not self._mail_service.is_configured(
            shared_sender_mailbox=SHOP_MAILBOX
        ):
            self._operation_claims.finish(claim, "failed", error="Microsoft Graph nicht konfiguriert")
            raise RuntimeError("Rechnungsmail nicht gesendet: Microsoft Graph ist nicht konfiguriert.")
        rendered_text, html_body = render_invoice_mail(text_body)
        try:
            attachment = self._build_invoice_attachment(summary, invoice)
        except Exception as exc:
            self._operation_claims.finish(claim, "failed", error=str(exc))
            raise
        try:
            self._mail_service.send_mail(
                to_email=to_email,
                subject=subject,
                text_body=rendered_text,
                html_body=html_body,
                attachments=[attachment],
                shared_sender_mailbox=SHOP_MAILBOX,
                **cast(Any, {"cc_email": route.cc} if route and route.cc else {}),
            )
        except Exception as exc:  # noqa: BLE001 - Graph may have accepted the message.
            self._operation_claims.finish(claim, "unknown", error=str(exc))
            raise RuntimeError(
                f"Rechnungsmail-Status unklar ({exc}); vor erneutem Versand Postausgang "
                f"von {SHOP_MAILBOX} pruefen."
            ) from exc
        self._operation_claims.finish(claim, "succeeded")
        next_flags = self._next_flags(flags, mail_sent=True)
        self.write_fulfillment_flags(summary.id, next_flags)
        return next_flags, to_email, subject

    def build_credit_note_mail_content(
        self,
        credit_note_number: str,
        *,
        customer_name: str = "Kunde",
    ) -> tuple[str, str]:
        """Build a Gutschrift mail with the configured invoice template/signature."""
        number = str(credit_note_number or "").strip() or "Gutschrift"
        summary = InvoiceSummary(id="credit-note", invoiceNumber=number, contact_name=customer_name)
        subject, body = self._build_mail_content(
            summary, {"invoiceNumber": number, "name": customer_name}
        )
        subject = subject.replace("Rechnung", "Gutschrift")
        body = body.replace("Rechnung", "Gutschrift")
        return subject, body

    def send_credit_note_mail(
        self,
        credit_note_id: str,
        *,
        recipient: str,
        credit_note_number: str,
        subject: str,
        text_body: str,
        pdf_bytes: bytes,
    ) -> None:
        """Send a credit-note email once, blocking automatic replay on uncertainty."""
        identity = str(credit_note_id or "").strip()
        address = str(recipient or "").strip()
        if not identity or not address or not pdf_bytes:
            raise ValueError("Gutschrift-ID, Empfaenger und PDF sind erforderlich")
        claim = self._operation_claims.acquire(identity, "credit_note_mail")
        if not claim.acquired:
            raise RuntimeError(
                f"Mailaktion fuer Gutschrift {credit_note_number or identity} ist bereits "
                f"beansprucht oder ihr Ergebnis unklar (Status: {claim.state})."
            )
        if self._mail_service is None:
            self._operation_claims.finish(
                claim, "failed", error="Mailtransport nicht konfiguriert"
            )
            raise RuntimeError("Mailtransport ist nicht konfiguriert.")
        body = str(text_body or "")
        try:
            self._mail_service.send_mail(
                to_email=address,
                subject=str(subject or ""),
                text_body=body,
                html_body=self._mail_service.plain_text_to_html(body),
                attachments=[
                    MailAttachment(
                        filename=f"{str(credit_note_number or identity)}.pdf",
                        content=pdf_bytes,
                    )
                ],
            )
        except Exception as exc:
            self._operation_claims.finish(claim, "unknown", error=str(exc))
            raise RuntimeError(
                "Versandergebnis der Gutschrift-Mail ist unklar. Vor einem erneuten "
                "Versand bitte den Postausgang pruefen."
            ) from exc
        self._operation_claims.finish(claim, "succeeded")

    def get_invoice_detail_context(self, summary: InvoiceSummary) -> dict[str, object]:
        """Return sevDesk-backed customer/shipping fallback data for the detail panel."""
        context = self.load_invoice_work_context(summary)
        return {
            "customer_name": context.customer_name,
            "customer_email": context.customer_email,
            "shipping_lines": list(context.shipping_address_lines),
            "billing_lines": list(context.billing_address_lines),
            "shipping_source": context.shipping_address_source,
            "origin": context.origin,
            "wix_order_number": context.wix_order_number,
            "positions": [position.__dict__.copy() for position in context.positions],
            "capabilities": context.capabilities.__dict__.copy(),
            "warnings": list(context.warnings),
        }

    def get_cached_invoice_detail_context(
        self, summary: InvoiceSummary
    ) -> dict[str, object] | None:
        """Return cached sevDesk detail context without triggering an API call."""
        context = self.get_cached_invoice_work_context(summary)
        if context is None:
            return None
        return {
            "customer_name": context.customer_name,
            "customer_email": context.customer_email,
            "shipping_lines": list(context.shipping_address_lines),
            "billing_lines": list(context.billing_address_lines),
            "shipping_source": context.shipping_address_source,
            "origin": context.origin,
            "wix_order_number": context.wix_order_number,
            "positions": [position.__dict__.copy() for position in context.positions],
            "capabilities": context.capabilities.__dict__.copy(),
            "warnings": list(context.warnings),
        }

    def load_invoice_work_context(
        self,
        summary: InvoiceSummary,
        *,
        force: bool = False,
        load_positions: bool = True,
    ) -> InvoiceWorkContext:
        """Load a complete sevDesk-first work context for one invoice.

        The method is intentionally safe for manually-created drafts: Wix is
        consulted only for an already cached candidate and is never required
        to render sevDesk customer, address or position data.
        """
        invoice_id = str(summary.id or "").strip()
        generation = self._current_invoice_snapshot_generation()
        with self._invoice_snapshot_lock:
            cached = self._invoice_work_context_cache.get(invoice_id)
            cached_at = self._invoice_work_context_cache_updated_at.get(invoice_id)
            cache_is_fresh = (
                cached_at is not None
                and 0 <= time.monotonic() - cached_at < _INVOICE_WORK_CONTEXT_CACHE_TTL_SECONDS
            )
            if cached is not None:
                if cache_is_fresh:
                    self._invoice_work_context_cache.move_to_end(invoice_id)
                else:
                    self._drop_invoice_work_context_cache(invoice_id)
            if (
                not force
                and cached is not None
                and cache_is_fresh
                and self._context_is_current(cached, summary)
                and (not load_positions or cached.positions_loaded)
            ):
                return cached

        expected_revision = str(summary.source_updated_at or "").strip()
        invoice = self._fetch_invoice_detail(
            invoice_id,
            force=force,
            expected_source_updated_at=expected_revision,
        )
        positions: tuple[Any, ...] = ()
        positions_error = ""
        if load_positions and invoice_id:
            try:
                raw_positions = self._invoices.fetch_invoice_positions(invoice_id)
                positions = normalize_invoice_positions(raw_positions)
            except Exception as exc:  # noqa: BLE001 - invoice header remains useful.
                logger.warning("Invoice positions could not be loaded for %s: %s", invoice_id, exc)
                positions_error = str(exc) or exc.__class__.__name__

        billing, shipping, shipping_source = address_lines_from_invoice(invoice, summary)
        customer_name = self._resolve_customer_name(summary, invoice)
        customer_email = self._contact_email_from_invoice(invoice)
        candidate = str(summary.order_reference or "").strip()
        origin: InvoiceOrigin = "sevdesk_only"
        confirmed = ""
        if candidate:
            origin = "wix_candidate"
            if self._wix_orders is not None:
                try:
                    cached_order = self._wix_orders.get_cached_order_summary(candidate)
                except Exception:  # noqa: BLE001 - a cache failure cannot block sevDesk.
                    cached_order = None
                if cached_order:
                    origin = "wix_confirmed"
                    confirmed = candidate
                    customer_name = str(
                        cached_order.get("wix_customer_name") or customer_name
                    ).strip()
                    customer_email = str(
                        cached_order.get("wix_customer_email") or customer_email
                    ).strip()

        capabilities = build_capabilities(
            customer_email=customer_email,
            shipping_lines=tuple(shipping),
            positions=tuple(positions),
            has_wix_order=origin == "wix_confirmed",
        )
        context = InvoiceWorkContext(
            summary=summary,
            origin=origin,
            wix_order_number_candidate=candidate,
            confirmed_wix_order_number=confirmed,
            customer_name=customer_name,
            customer_email=customer_email,
            billing_address_lines=tuple(billing),
            shipping_address_lines=tuple(shipping),
            shipping_address_source=shipping_source,
            positions=tuple(positions),
            capabilities=capabilities,
            warnings=tuple(warning for position in positions for warning in position.warnings),
            source_updated_at=str(
                expected_revision or self._invoice_source_updated_at(invoice)
            ).strip(),
            header_loaded=True,
            positions_loaded=load_positions and not positions_error,
            positions_error=positions_error,
        )
        # A failed or intentionally skipped positions request is not a complete
        # invoice context.  Do not let it poison the cache for retries/printing.
        if invoice_id and (not load_positions or context.positions_loaded):
            with self._invoice_snapshot_lock:
                if generation == self._invoice_snapshot_generation:
                    self._put_invoice_work_context_cache(invoice_id, context)
        return context

    def get_cached_invoice_work_context(self, summary: InvoiceSummary) -> InvoiceWorkContext | None:
        invoice_id = str(summary.id or "").strip()
        with self._invoice_snapshot_lock:
            context = self._invoice_work_context_cache.get(invoice_id)
            cached_at = self._invoice_work_context_cache_updated_at.get(invoice_id)
            cache_is_fresh = (
                cached_at is not None
                and 0 <= time.monotonic() - cached_at < _INVOICE_WORK_CONTEXT_CACHE_TTL_SECONDS
            )
            if context is not None and cache_is_fresh:
                self._invoice_work_context_cache.move_to_end(invoice_id)
            if (
                context is not None
                and cache_is_fresh
                and context.positions_loaded
                and self._context_is_current(context, summary)
            ):
                return context
            if context is not None and not cache_is_fresh:
                self._drop_invoice_work_context_cache(invoice_id)
        return None

    @staticmethod
    def _context_is_current(context: InvoiceWorkContext, summary: InvoiceSummary) -> bool:
        expected = str(summary.source_updated_at or "").strip()
        return not expected or context.source_updated_at == expected

    def load_invoice_piece_blocks(
        self,
        summary: InvoiceSummary,
        *,
        force: bool = False,
    ) -> list[Any]:
        """Return sevDesk-backed printable product blocks for one invoice."""
        context = self.load_invoice_work_context(summary, force=force, load_positions=True)
        if not context.positions_loaded:
            detail = context.positions_error or "Positionsdaten sind nicht vollständig geladen"
            raise RuntimeError(f"Rechnungspositionen für {summary.invoice_number or summary.id} fehlen: {detail}")
        printable_positions = [
            position for position in context.positions if position.printable
        ]
        if self._print_decision is not None:
            builder = getattr(self._print_decision, "get_piece_blocks_from_invoice_positions", None)
            if callable(builder):
                return list(builder(printable_positions, context.invoice_reference))
        # Lightweight fallback for tests/adapters that do not wire the print
        # engine.  The UI still shows the row and can explain the missing
        # catalog/stock enrichment instead of dropping the position.
        from xw_office.services.products.print_decision import PieceBlock

        return [
            PieceBlock(
                sku=position.sku,
                name=position.name,
                qty_needed=position.quantity_int,
                note=position.description,
                is_unreleased=False,
            )
            for position in printable_positions
            if position.quantity_int > 0
        ]

    def _invoice_detail_context_from_data(
        self,
        summary: InvoiceSummary,
        invoice: dict[str, Any],
    ) -> dict[str, object]:
        _billing, shipping, shipping_source = address_lines_from_invoice(invoice, summary)
        return {
            "customer_name": self._resolve_customer_name(summary, invoice),
            "customer_email": self._contact_email_from_invoice(invoice),
            "shipping_lines": list(shipping),
            "billing_lines": list(_billing),
            "shipping_source": shipping_source,
        }

    def _load_all_open_drafts(
        self, *, limit_per_page: int, max_pages: int,
        check_cancelled: Callable[[], None] | None = None,
    ) -> list[InvoiceSummary]:
        all_rows: list[InvoiceSummary] = []
        offset = 0
        for page_index in range(max_pages):
            if check_cancelled is not None:
                check_cancelled()
            batch = self.load_invoice_summaries(status=100, limit=limit_per_page, offset=offset)
            if not batch:
                break
            all_rows.extend(batch)
            if len(batch) < limit_per_page:
                break
            offset += limit_per_page
            if page_index == max_pages - 1:
                logger.warning(
                    "Open sevDesk invoice pagination reached safety limit pages=%s page_size=%s; "
                    "overview may be incomplete",
                    max_pages,
                    limit_per_page,
                )
        return all_rows

    def load_all_open_invoice_summaries(
        self, *, limit_per_page: int = 100, max_pages: int = 100,
        check_cancelled: Callable[[], None] | None = None,
    ) -> list[InvoiceSummary]:
        """Load every currently open sevDesk invoice for cross-invoice planning.

        The table view deliberately pages for responsiveness, but stock allocation
        must not treat an unseen page as if it had no demand.  Keep the bounded
        pagination in the service layer so desktop/background consumers share the
        same status filter and normalization rules.
        """
        page_size = max(1, int(limit_per_page))
        page_limit = max(1, int(max_pages))
        return self._load_all_open_drafts(
            limit_per_page=page_size,
            max_pages=page_limit,
            check_cancelled=check_cancelled,
        )

    def _load_start_target_summaries(
        self, *, invoice_ids: list[str] | None = None
    ) -> list[InvoiceSummary]:
        ids = [
            str(invoice_id).strip() for invoice_id in (invoice_ids or []) if str(invoice_id).strip()
        ]
        if not ids:
            return self._load_all_open_drafts(limit_per_page=100, max_pages=20)
        summaries: list[InvoiceSummary] = []
        needs_summary_context: list[str] = []
        for invoice_id in dict.fromkeys(ids):
            summary = self._load_summary_by_id(invoice_id)
            if summary.status_code and summary.status_code != 100:
                logger.info(
                    "START selected skips non-draft invoice id=%s status=%s",
                    summary.id,
                    summary.status_code,
                )
                continue
            if not str(summary.order_reference or "").strip():
                needs_summary_context.append(str(summary.id or "").strip())
            summaries.append(summary)
        if needs_summary_context:
            listed = {
                str(summary.id or "").strip(): summary
                for summary in self._load_all_open_drafts(limit_per_page=100, max_pages=20)
            }
            summaries = [
                listed.get(str(summary.id or "").strip(), summary) for summary in summaries
            ]
        return summaries

    def load_start_resume_review_scope(self) -> list[InvoiceSummary]:
        """Return the existing recovery scope without writing its journal."""
        _, candidates, _, _ = self._prepare_start_resume(record_load_errors=False)
        return [summary for summary, _kind in candidates]

    def _prepare_start_resume(
        self, *, record_load_errors: bool,
    ) -> tuple[dict[str, FulfillmentFlags], list[tuple[InvoiceSummary, str]], list[str], int]:
        states = self._load_fulfillment_flags_map()
        now = datetime.now(timezone.utc)

        def is_recent(
            last_run_iso: str,
            *,
            max_age: timedelta = _PHYSICAL_FULFILLMENT_RESUME_MAX_AGE,
        ) -> bool:
            try:
                stamp = datetime.fromisoformat(last_run_iso)
            except (TypeError, ValueError):
                return False
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return now - stamp <= max_age

        held_ids = self.list_start_holds()
        blocked = self.prepayment.discover([]) if self.prepayment else {}
        candidate_ids = [
            invoice_id
            for invoice_id, flags in states.items()
            if invoice_id not in held_ids and invoice_id not in blocked
            if flags.last_run_iso
            and (
                is_recent(
                    flags.last_run_iso,
                    max_age=_FULFILLMENT_RESUME_MAX_AGE,
                )
                or (flags.last_error and is_recent(flags.last_run_iso))
            )
            and (
                flags.last_error
                or not flags.mail_sent
                or (flags.payment_applicable and not flags.payment_booked)
                or flags.pending_delivery_note is not None
                or self._inventory_booking_retry_pending(flags.last_warning)
            )
        ]
        stale_count = sum(
            1
            for flags in states.values()
            if flags.last_run_iso and not is_recent(flags.last_run_iso)
        )
        if stale_count:
            logger.info(
                "START resume skipped stale fulfillment states=%s max_age_hours=%s",
                stale_count,
                int(_PHYSICAL_FULFILLMENT_RESUME_MAX_AGE.total_seconds() // 3600),
            )
        paid_cases = {}
        if self.prepayment:
            paid_cases = {key: case for key, case in self.prepayment.store.snapshot()["cases"].items()
                if case["state"] in {"PAID_READY", "FULFILLING"} and key not in held_ids}
            for key in paid_cases:
                if key not in candidate_ids:
                    candidate_ids.append(key)
                prior = states.get(key, FulfillmentFlags())
                states[key] = self._next_flags(prior, mail_sent=True, payment_booked=True, payment_applicable=True,
                    wix_applicable=True, product_applicable=True)
        candidate_ids.sort(key=lambda invoice_id: (invoice_id in paid_cases, states[invoice_id].last_run_iso), reverse=True)
        if not candidate_ids:
            return states, [], [], 0

        failures = 0
        summaries: list[InvoiceSummary] = []
        for invoice_id in candidate_ids[:100]:
            try:
                summary = self._load_summary_by_id(invoice_id)
            except Exception as exc:
                failures += 1
                if record_load_errors:
                    self.write_fulfillment_flags(invoice_id, self._with_error(states[invoice_id], exc))
                logger.warning("START resume invoice=%s load failed: %s", invoice_id, exc)
                continue
            # Only active accounting states are eligible. In particular, never
            # revive a cancelled invoice (1001) from an old journal.
            if (
                (invoice_id not in paid_cases or int(summary.status_code or 0) == 1000)
                and int(summary.status_code or 0) in {200, 300, 1000}
                and (is_retained_invoice(summary) or summary.order_reference.strip()
                     or states[invoice_id].last_error.startswith("Druck nachholen:")
                     or states[invoice_id].pending_delivery_note is not None)
            ):
                summaries.append(summary)

        self._prefetch_wix_order_context(summaries)
        resumable: list[tuple[InvoiceSummary, str]] = []
        blocked_mail_claim_ids: list[str] = []
        for summary in summaries:
            delivery_kind = self._start_delivery_kind(summary)
            if delivery_kind == "manual-license":
                continue
            flags = states[str(summary.id)]
            if is_retained_invoice(summary):
                if flags.last_error or not flags.invoice_printed or not flags.label_printed or (
                    flags.mail_applicable and not flags.mail_sent
                ):
                    resumable.append((summary, delivery_kind))
                continue
            if str(summary.id) in paid_cases:
                resumable.append((summary, delivery_kind))
                continue
            if delivery_kind == "digital":
                if not is_recent(
                    flags.last_run_iso,
                    max_age=_FULFILLMENT_RESUME_MAX_AGE,
                ):
                    continue
                needs_work = bool(
                    flags.last_error
                    or not flags.mail_sent
                    or (flags.payment_applicable and not flags.payment_booked)
                    or (flags.wix_applicable and not flags.wix_fulfilled)
                )
            else:
                needs_work = bool(
                    flags.last_error
                    or not flags.invoice_printed
                    or not flags.label_printed
                    or flags.pending_delivery_note is not None
                    or not flags.mail_sent
                    or (flags.payment_applicable and not flags.payment_booked)
                    or (flags.wix_applicable and not flags.wix_fulfilled)
                    or self._inventory_booking_retry_pending(flags.last_warning)
                )
            if needs_work:
                # An uncertain Graph send cannot be replayed safely. Keep the
                # journal error visible, but do not count the same blocked mail
                # as a fresh failure on every later START.
                if not flags.mail_sent:
                    claim = self._operation_claims.get(summary.id, "invoice_mail")
                    other_work = bool(
                        (flags.payment_applicable and not flags.payment_booked)
                        or (flags.wix_applicable and not flags.wix_fulfilled)
                        or (
                            delivery_kind != "digital"
                            and (
                                not flags.invoice_printed
                                or not flags.label_printed
                                or flags.pending_delivery_note is not None
                                or self._inventory_booking_retry_pending(flags.last_warning)
                            )
                        )
                    )
                    if claim is not None and claim.state in {"running", "unknown"} and not other_work:
                        blocked_mail_claim_ids.append(str(summary.id))
                        continue
                resumable.append((summary, delivery_kind))

        resumable.sort(
            key=lambda item: self._start_processing_priority(
                item[0],
                delivery_kind=item[1],
            )
        )
        return states, resumable, blocked_mail_claim_ids, failures

    def _resume_incomplete_fulfillment(
        self,
        *,
        should_abort: Callable[[], bool] | None,
        progress_callback: Callable[[str], None] | None,
        mail_recipient_override: str | None,
        buyer_note_actions: dict[str, tuple[BuyerNoteCase, BuyerNoteReviewSelection]] | None = None,
        reviewed_resumes: Sequence[InvoiceSummary] | None = None,
        selected_prepayment_ids: list[str] | None = None,
        unavailable_print_roles: frozenset[str] = frozenset(),
    ) -> dict[str, object]:
        """Resume finalized invoices using the existing output and operation journal."""
        states, resumable, blocked_mail_claim_ids, failures = self._prepare_start_resume(
            record_load_errors=True,
        )
        prepayment = self.prepayment
        paid_cases = {key: case for key, case in prepayment.store.snapshot()["cases"].items()
            if case["state"] in {"PAID_READY", "FULFILLING"}} if prepayment else {}
        if selected_prepayment_ids is not None:
            resumable = [(summary, kind) for summary, kind in resumable if summary.id in selected_prepayment_ids and summary.id in paid_cases]
        reviewed_by_id = None if reviewed_resumes is None else {item.id: item for item in reviewed_resumes}
        processed = 0
        processed_summaries: list[InvoiceSummary] = []
        successful_ids: list[str] = []
        deferred_output_ids: list[str] = []
        changed_review_ids: list[str] = []
        aborted = False
        persist_lock = Lock()

        def persist(summary: InvoiceSummary, flags: FulfillmentFlags) -> FulfillmentFlags:
            with persist_lock:
                self.write_fulfillment_flags(summary.id, flags)
            return flags

        post_tasks: list[_StartPostTask] = []
        for summary, delivery_kind in resumable:
            if should_abort is not None and should_abort():
                aborted = True
                break
            if self.get_start_hold(str(summary.id)) is not None:
                continue
            note_action = (buyer_note_actions or {}).get(summary.id)
            if note_action is not None and note_action[1].action == BUYER_NOTE_SKIP:
                continue
            if reviewed_by_id is not None:
                reviewed = reviewed_by_id.get(summary.id)
                if reviewed is None or not self._matches_reviewed_invoice(summary, reviewed):
                    changed_review_ids.append(summary.id)
                    continue
            flags = states[str(summary.id)]
            case = paid_cases.get(str(summary.id))
            if case is not None and prepayment is not None:
                try:
                    prepayment.verify_paid_case(case)
                    if case["state"] == "PAID_READY":
                        prepayment.store.transition(str(summary.id), "PAID_READY", "FULFILLING")
                    persist(summary, flags)
                except Exception as exc:
                    failures += 1
                    persist(summary, self._with_error(flags, exc))
                    continue
            label = summary.invoice_number or summary.order_reference or summary.id
            processed += 1
            processed_summaries.append(summary)
            if is_retained_invoice(summary):
                try:
                    self._run_retained_shipment(summary, flags, persist, unavailable_print_roles, finalize=False)
                    successful_ids.append(summary.id)
                except Exception as exc:
                    failures += 1
                    persist(summary, self._with_error(self.read_fulfillment_flags(summary.id), exc))
                continue
            if delivery_kind == "digital":
                logger.info("START resume digital invoice=%s", summary.id)
                post_tasks.append(_StartPostTask(summary=summary, flags=flags, digital_only=True))
                continue

            logger.info("START resume physical invoice=%s", summary.id)
            if progress_callback is not None:
                progress_callback(f"START: Unvollstaendige Rechnung {label} wird gedruckt...")
            inventory_warning = ""
            try:
                # Retrying is safe because invoice inventory bookings are
                # idempotent per document position.  A local stock discrepancy
                # remains a warning and must never strand paper output again.
                if self._start_stock_booking_enabled and self._invoice_inventory is not None:
                    try:
                        context = self.load_invoice_work_context(
                            summary,
                            load_positions=True,
                            force=True,
                        )
                        self._invoice_inventory.apply_invoice_context(
                            document_id=str(summary.id or ""),
                            positions=context.positions,
                        )
                    except Exception as exc:  # noqa: BLE001
                        inventory_warning = f"Product-Hub-Bestandsbuchung fehlgeschlagen: {exc}"
                        logger.warning(
                            "START resume invoice=%s inventory booking failed: %s",
                            summary.id,
                            exc,
                            exc_info=True,
                        )
                if self._start_stock_booking_enabled and self._inventory is not None:
                    try:
                        context = self.load_invoice_work_context(
                            summary,
                            load_positions=True,
                            force=True,
                        )
                        if not context.positions_loaded:
                            raise RuntimeError(
                                context.positions_error or "Rechnungspositionen fehlen"
                            )
                        requirements = self._legacy_invoice_stock_requirements(
                            context.positions
                        )
                        if requirements:
                            self._inventory.execute_start_invoice_consumption(
                                {str(summary.id): requirements},
                                [str(summary.id)],
                                mirror_sales_to_hub=self._invoice_inventory is None,
                            )
                    except Exception as exc:  # noqa: BLE001 - finalized invoice must be printed.
                        inventory_warning = f"START-Lagerbuchung fehlgeschlagen: {exc}"
                        logger.warning(
                            "START resume invoice=%s legacy stock consumption failed: %s",
                            summary.id,
                            exc,
                            exc_info=True,
                        )
                if not inventory_warning and self._inventory_booking_retry_pending(flags.last_warning):
                    flags = persist(summary, self._next_flags(flags, last_warning=""))
                if not flags.invoice_printed and "invoice" not in unavailable_print_roles:
                    flags = persist(
                        summary,
                        self._run_optional_aftercare_delivery_note_step(summary, flags),
                    )
                if ("invoice" not in unavailable_print_roles and flags.pending_delivery_note
                        and not flags.pending_delivery_note.get("printed")):
                    self._print_deferred_delivery_note(flags.pending_delivery_note)
                    flags = persist(summary, replace(flags, pending_delivery_note={**flags.pending_delivery_note, "printed": True}))
                if not flags.invoice_printed and "invoice" not in unavailable_print_roles:
                    flags = persist(summary, self._run_invoice_print_step(summary, flags))
                if not flags.label_printed and "label" not in unavailable_print_roles:
                    shipping_lines = normalized_lines((flags.pending_delivery_note or {}).get("address_lines"))
                    if shipping_lines or "invoice" in unavailable_print_roles:
                        flags = persist(summary, self._run_label_print_step_compat(
                            summary, flags, allow_without_invoice_print="invoice" in unavailable_print_roles,
                            shipping_lines=shipping_lines,
                        ))
                    else:
                        flags = persist(summary, self._run_label_print_step_compat(summary, flags))
                if (flags.pending_delivery_note and flags.pending_delivery_note.get("printed")
                        and flags.invoice_printed and flags.label_printed):
                    flags = persist(summary, replace(flags, pending_delivery_note=None))
                deferred_output = self._deferred_print_error(flags, unavailable_print_roles)
                if deferred_output:
                    deferred_output_ids.append(str(summary.id))
                    flags = persist(summary, self._with_error(flags, RuntimeError(deferred_output)))
                post_tasks.append(
                    _StartPostTask(
                        summary=summary,
                        flags=flags,
                        digital_only=False,
                        deferred_warning=inventory_warning,
                        deferred_output=deferred_output,
                    )
                )
            except Exception as exc:
                flags = persist(summary, self._with_error(flags, exc))
                if summary.order_reference.strip() and not flags.payment_booked:
                    post_tasks.append(_StartPostTask(
                        summary=summary, flags=flags, digital_only=False,
                        deferred_warning=inventory_warning, payment_only=True,
                    ))
                else:
                    failures += 1
                logger.warning(
                    "START resume physical invoice=%s outcome=failed: %s", summary.id, exc
                )

        def run_post_task(task: _StartPostTask) -> tuple[str, bool | None | str]:
            summary = task.summary
            flags = task.flags
            label = summary.invoice_number or summary.order_reference or summary.id
            try:
                if task.payment_only:
                    persist(summary, self._run_payment_after_output_failure(task))
                    return str(summary.id), False
                if self.get_start_hold(str(summary.id)) is not None:
                    return str(summary.id), None
                if progress_callback is not None:
                    progress_callback(
                        f"START: Unvollstaendige Rechnung {label} wird fortgesetzt..."
                    )
                if not flags.payment_booked:
                    flags = persist(summary, self._run_payment_step(summary, flags))
                    summary = self._refresh_finalized_start_summary(summary)
                if not flags.wix_fulfilled:
                    flags = persist(summary, self._run_product_step_compat(summary, flags))
                if not flags.mail_sent:
                    claim = self._operation_claims.get(summary.id, "invoice_mail")
                    if claim is not None and claim.state in {"running", "unknown"}:
                        persist(summary, replace(
                            flags,
                            last_error=flags.last_error or (
                                f"Rechnungs-Mail unklar (Claim-Status {claim.state}); "
                                "Postausgang pruefen und Claim manuell abgleichen."
                            ),
                        ))
                        return str(summary.id), "blocked"
                    flags = persist(
                        summary,
                        self._run_mail_step(
                            summary,
                            flags,
                            recipient_override=mail_recipient_override,
                        ),
                    )
                if task.deferred_warning:
                    flags = self._next_flags(flags, last_warning=task.deferred_warning)
                elif flags.last_error:
                    flags = self._next_flags(flags)
                if task.deferred_output:
                    flags = self._with_error(flags, RuntimeError(task.deferred_output))
                persist(summary, flags)
                if str(summary.id) in paid_cases and prepayment is not None:
                    if not (flags.mail_sent and flags.payment_booked and flags.wix_fulfilled
                            and (task.digital_only or (flags.invoice_printed and flags.label_printed))):
                        return str(summary.id), False
                    prepayment.store.transition(str(summary.id), "FULFILLING", "COMPLETED")
                    self.invalidate_invoice_batch_cache()
                logger.info("START resume invoice=%s outcome=ok", summary.id)
                return str(summary.id), True
            except Exception as exc:
                persist(summary, self._with_error(flags, exc))
                logger.warning("START resume invoice=%s outcome=failed: %s", summary.id, exc)
                return str(summary.id), False

        if post_tasks:
            workers = min(_START_POST_WORKERS, len(post_tasks))
            with ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="invoice-start-resume",
            ) as executor:
                futures = [executor.submit(run_post_task, task) for task in post_tasks]
                for future in as_completed(futures):
                    _invoice_id, ok = future.result()
                    if ok is True:
                        successful_ids.append(_invoice_id)
                    elif ok == "blocked":
                        blocked_mail_claim_ids.append(_invoice_id)
                    elif ok is None:
                        pass
                    else:
                        failures += 1

        logger.info(
            "START resume metric processed=%s failures=%s successful=%s blocked_mail=%s aborted=%s",
            processed,
            failures,
            len(successful_ids),
            len(blocked_mail_claim_ids),
            aborted,
        )
        return {
            "processed": processed,
            "run_summaries": processed_summaries,
            "failures": failures,
            "successful": len(successful_ids),
            "successful_invoice_ids": successful_ids,
            "deferred_output_ids": deferred_output_ids,
            "changed_review_invoice_ids": changed_review_ids,
            "blocked_mail_claim_ids": blocked_mail_claim_ids,
            "aborted": aborted,
        }

    def _load_summary_by_id(self, invoice_id: str) -> InvoiceSummary:
        raw = self._invoices.fetch_invoice_by_id(invoice_id)
        if not raw:
            raise ValueError(f"Rechnung {invoice_id} nicht gefunden")
        summary = InvoiceSummary.from_api_object(raw)
        if not summary.contact_name:
            contact = raw.get("contact")
            contact_id = (
                str(contact.get("id") or raw.get("contactId") or "").strip()
                if isinstance(contact, dict)
                else str(contact or raw.get("contactId") or "").strip()
            )
            fetch_name = getattr(self._invoices, "fetch_contact_name", None)
            if contact_id and callable(fetch_name):
                name = self._contact_name_cache.get(contact_id)
                if name is None:
                    try:
                        name = str(fetch_name(contact_id) or "").strip()
                    except Exception as exc:  # noqa: BLE001 - keep invoice available without contact API.
                        logger.warning("Invoice contact lookup failed id=%s: %s", contact_id, exc)
                        name = ""
                    if name:
                        self._contact_name_cache[contact_id] = name
                if name:
                    summary = summary.model_copy(update={"contact_name": name})
        self._apply_sensitive_country_flags([summary])
        self._apply_unreleased_sku_flags([summary])
        return summary

    def load_invoice_summary_by_id(self, invoice_id: str) -> InvoiceSummary:
        """Load one exact invoice for workflows backed by persisted invoice IDs."""
        return self._load_summary_by_id(invoice_id)

    def _resolve_current_start_summary(self, summary: InvoiceSummary) -> InvoiceSummary:
        """Refresh a START draft and recover by Wix reference if sevDesk moved the id."""
        invoice_id = str(summary.id or "").strip()
        if invoice_id:
            try:
                raw = self._invoices.fetch_invoice_by_id(invoice_id)
            except Exception as exc:  # noqa: BLE001 - fallback below handles stale ids.
                logger.warning("START invoice refresh failed for %s: %s", invoice_id, exc)
            else:
                if isinstance(raw, dict) and str(raw.get("id") or "").strip():
                    refreshed = InvoiceSummary.from_api_object(raw)
                    updates: dict[str, object] = {}
                    if summary.order_reference and not refreshed.order_reference:
                        updates["order_reference"] = summary.order_reference
                    if summary.sevdesk_reference and not refreshed.sevdesk_reference:
                        updates["sevdesk_reference"] = summary.sevdesk_reference
                    if summary.contact_name and not refreshed.contact_name:
                        updates["contact_name"] = summary.contact_name
                    if summary.invoice_date and not refreshed.invoice_date:
                        updates["invoice_date"] = summary.invoice_date
                    if updates:
                        refreshed = refreshed.model_copy(update=updates)
                    self._apply_sensitive_country_flags([refreshed])
                    self._apply_unreleased_sku_flags([refreshed])
                    return refreshed

        reference = str(summary.order_reference or "").strip()
        if not reference:
            return summary
        try:
            drafts = self._load_all_open_drafts(limit_per_page=100, max_pages=20)
        except Exception as exc:  # noqa: BLE001
            logger.warning("START invoice fallback lookup failed for ref=%s: %s", reference, exc)
            return summary
        for candidate in drafts:
            if str(candidate.order_reference or "").strip() == reference:
                logger.info(
                    "START recovered invoice draft by Wix ref %s: old_id=%s new_id=%s",
                    reference,
                    summary.id,
                    candidate.id,
                )
                return candidate
        return summary

    def _refresh_finalized_start_summary(self, summary: InvoiceSummary) -> InvoiceSummary:
        """Use the revision and number assigned by sevDesk's sendBy mutation."""
        refreshed = self._load_summary_by_id(str(summary.id))
        if int(refreshed.status_code or 0) == 100:
            raise RuntimeError(f"Rechnung {summary.id} ist nach Freigabe noch Entwurf")
        updates: dict[str, str] = {}
        if summary.order_reference and not refreshed.order_reference:
            updates["order_reference"] = summary.order_reference
        if summary.sevdesk_reference and not refreshed.sevdesk_reference:
            updates["sevdesk_reference"] = summary.sevdesk_reference
        if summary.contact_name and not refreshed.contact_name:
            updates["contact_name"] = summary.contact_name
        if summary.invoice_date and not refreshed.invoice_date:
            updates["invoice_date"] = summary.invoice_date
        if updates:
            refreshed = refreshed.model_copy(update=updates)
        return refreshed

    def _stamp(self, flags: FulfillmentFlags) -> FulfillmentFlags:
        return FulfillmentFlags(
            label_printed=flags.label_printed,
            invoice_printed=flags.invoice_printed,
            product_ready=flags.product_ready,
            mail_sent=flags.mail_sent,
            wix_fulfilled=flags.wix_fulfilled,
            payment_applicable=flags.payment_applicable,
            payment_booked=flags.payment_booked,
            payment_warning=flags.payment_warning,
            last_run_iso=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            last_error=flags.last_error,
            last_warning=flags.last_warning,
            product_applicable=flags.product_applicable,
            wix_applicable=flags.wix_applicable,
            mail_applicable=flags.mail_applicable,
            pending_delivery_note=flags.pending_delivery_note,
        )

    def _next_flags(self, flags: FulfillmentFlags, **overrides: object) -> FulfillmentFlags:
        stamped = self._stamp(flags)
        data: dict[str, object] = {
            "label_printed": stamped.label_printed,
            "invoice_printed": stamped.invoice_printed,
            "product_ready": stamped.product_ready,
            "mail_sent": stamped.mail_sent,
            "wix_fulfilled": stamped.wix_fulfilled,
            "payment_applicable": stamped.payment_applicable,
            "payment_booked": stamped.payment_booked,
            "payment_warning": stamped.payment_warning,
            "last_run_iso": stamped.last_run_iso,
            "last_error": "",
            "last_warning": "",
            "product_applicable": stamped.product_applicable,
            "wix_applicable": stamped.wix_applicable,
            "mail_applicable": stamped.mail_applicable,
            "pending_delivery_note": stamped.pending_delivery_note,
        }
        data.update(overrides)
        if overrides.get("payment_applicable") is False:
            data["payment_warning"] = ""
        elif "payment_booked" in overrides:
            if bool(overrides.get("payment_booked")):
                data["payment_warning"] = ""
            elif str(overrides.get("last_warning") or "").strip():
                data["payment_warning"] = str(overrides.get("last_warning") or "").strip()
        return FulfillmentFlags(**cast(dict[str, Any], data))

    def _with_error(self, flags: FulfillmentFlags, exc: Exception) -> FulfillmentFlags:
        stamped = self._stamp(flags)
        return FulfillmentFlags(
            label_printed=stamped.label_printed,
            invoice_printed=stamped.invoice_printed,
            product_ready=stamped.product_ready,
            mail_sent=stamped.mail_sent,
            wix_fulfilled=stamped.wix_fulfilled,
            payment_applicable=stamped.payment_applicable,
            payment_booked=stamped.payment_booked,
            payment_warning=stamped.payment_warning,
            last_run_iso=stamped.last_run_iso,
            last_error=str(exc),
            last_warning=stamped.last_warning,
            product_applicable=stamped.product_applicable,
            wix_applicable=stamped.wix_applicable,
            mail_applicable=stamped.mail_applicable,
            pending_delivery_note=stamped.pending_delivery_note,
        )

    def _with_warning(self, flags: FulfillmentFlags, message: str) -> FulfillmentFlags:
        stamped = self._stamp(flags)
        return FulfillmentFlags(
            label_printed=stamped.label_printed,
            invoice_printed=stamped.invoice_printed,
            product_ready=stamped.product_ready,
            mail_sent=stamped.mail_sent,
            wix_fulfilled=stamped.wix_fulfilled,
            payment_applicable=stamped.payment_applicable,
            payment_booked=stamped.payment_booked,
            payment_warning=stamped.payment_warning,
            last_run_iso=stamped.last_run_iso,
            last_error="",
            last_warning=str(message or "").strip(),
            product_applicable=stamped.product_applicable,
            wix_applicable=stamped.wix_applicable,
            mail_applicable=stamped.mail_applicable,
            pending_delivery_note=stamped.pending_delivery_note,
        )

    def _inventory_booking_retry_pending(self, message: str) -> bool:
        if not self._start_stock_booking_enabled:
            return False
        warning = str(message or "")
        if warning.startswith(_INVENTORY_BOOKING_WARNING_PREFIXES[0]):
            return self._inventory is not None
        if warning.startswith(_INVENTORY_BOOKING_WARNING_PREFIXES[1]):
            return self._invoice_inventory is not None
        return False

    def _run_finalize_step(
        self,
        summary: InvoiceSummary,
        flags: FulfillmentFlags,
        *,
        digital_only: bool = False,
        printed_copy: bool = False,
    ) -> FulfillmentFlags:
        self._assert_prepayment_allowed(summary)
        preflight_context = self.load_invoice_work_context(
            summary, load_positions=True, force=True
        )
        if not preflight_context.positions_loaded:
            detail = preflight_context.positions_error or "Positionsdaten sind nicht vollständig geladen"
            raise RuntimeError(
                f"Rechnungsfreigabe für {summary.invoice_number or summary.id} gesperrt: {detail}"
            )
        if self._start_stock_booking_enabled and self._invoice_inventory is not None and not digital_only and preflight_context.positions:
            self._invoice_inventory.validate_invoice_context(preflight_context.positions)
        legacy_requirements = self._legacy_invoice_stock_requirements(
            preflight_context.positions
        ) if printed_copy and self._start_stock_booking_enabled else {}
        if self._start_stock_booking_enabled and self._inventory is not None and legacy_requirements:
            self._inventory.validate_invoice_stock(legacy_requirements)
        self._send_invoice_document_once(
            summary.id, send_type="VPR" if printed_copy else "VPDF"
        )
        if not printed_copy:
            logger.info(
                "Invoice %s: %s invoice finalized as VPDF before mail",
                summary.id,
                "digital-only" if digital_only else "mail-only",
            )
        # Finalization can assign the definitive invoice number. Do not let a
        # draft-era detail response (often containing only header="Rechnung")
        # leak into the subsequent mail subject/template rendering. The
        # finalization helper invalidates PDF, detail, context and batch caches.
        invoice_key = str(summary.id or "").strip()
        inventory_warning = ""
        if self._start_stock_booking_enabled and self._inventory is not None and printed_copy and legacy_requirements:
            try:
                self._inventory.execute_start_invoice_consumption(
                    {invoice_key: legacy_requirements},
                    [invoice_key],
                    mirror_sales_to_hub=self._invoice_inventory is None,
                )
            except Exception as exc:  # noqa: BLE001 - sevDesk is already finalized.
                inventory_warning = f"START-Lagerbuchung fehlgeschlagen: {exc}"
                logger.warning(
                    "Invoice %s finalized but START stock consumption failed: %s",
                    summary.id,
                    exc,
                    exc_info=True,
                )
        if self._start_stock_booking_enabled and self._invoice_inventory is not None and not digital_only:
            # Invoice positions cannot change after the successful sendBy call.
            # Reuse the already validated context instead of issuing the same
            # sevDesk detail/position requests a second time.
            positions = preflight_context.positions
            try:
                self._invoice_inventory.apply_invoice_context(
                    document_id=str(summary.id or ""),
                    positions=positions,
                )
            except Exception as exc:  # noqa: BLE001 - sevDesk is already finalized.
                # At this point stopping would strand a finalized invoice: it
                # would disappear from the draft queue before invoice/label
                # output.  Keep the accounting discrepancy visible, but let
                # the recoverable paper and customer-delivery flow continue.
                product_warning = f"Product-Hub-Bestandsbuchung fehlgeschlagen: {exc}"
                inventory_warning = "; ".join(
                    value for value in (inventory_warning, product_warning) if value
                )
                logger.warning(
                    "Invoice %s finalized but local inventory booking failed: %s",
                    summary.id,
                    exc,
                    exc_info=True,
                )
        next_flags = self._next_flags(
            flags,
            payment_applicable=(
                self._stamp(flags).payment_applicable or bool(summary.order_reference.strip())
            ),
            mail_sent=self._stamp(flags).mail_sent,
        )
        if inventory_warning:
            return self._next_flags(next_flags, last_warning=inventory_warning)
        return next_flags

    @staticmethod
    def _legacy_invoice_stock_requirements(positions: Sequence[Any]) -> dict[str, int]:
        requirements: dict[str, int] = {}
        for position in positions:
            if getattr(position, "kind", "") != "product":
                continue
            sku = str(getattr(position, "sku", "") or "").strip().upper()
            if not sku:
                raise RuntimeError("START-Bestandspruefung: Produktposition ohne SKU")
            if not bool(getattr(position, "quantity_is_integer", True)):
                raise RuntimeError(f"Bruchmenge bei physischem Artikel {sku}")
            quantity = int(getattr(position, "quantity_int", 0) or 0)
            if quantity <= 0:
                continue
            requirements[sku] = requirements.get(sku, 0) + quantity
        return requirements

    @staticmethod
    def _parse_iso_timestamp(value: object) -> datetime | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except Exception:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed

    @staticmethod
    def _normalize_provider_id(value: object) -> str:
        return str(value or "").strip()

    @staticmethod
    def _infer_payment_provider(provider_id: str, provider_hint: object) -> str:
        token = str(provider_id or "").strip().lower()
        if token.startswith("pi_"):
            return "stripe"
        if token.startswith("ord_") or token.startswith("tr_"):
            return "mollie"
        hint = str(provider_hint or "").strip().lower()
        if "stripe" in hint:
            return "stripe"
        if "mollie" in hint:
            return "mollie"
        return ""

    @staticmethod
    def _build_payment_purpose(order_no: str, provider: str, provider_ref: str) -> str:
        order_key = str(order_no or "").strip()
        provider_key = str(provider or "").strip()
        provider_ref_key = str(provider_ref or "").strip()
        if not provider_key or not provider_ref_key:
            return ""
        if order_key:
            return f"order:{order_key} | {provider_key}:{provider_ref_key} | PAYMENT"
        return f"{provider_key}:{provider_ref_key} | UNMATCHED | PAYMENT"

    @staticmethod
    def _build_payment_payee(order: dict[str, Any], invoice_number: str) -> str:
        buyer = _dict_or_empty(order.get("buyerInfo"))
        billing = _dict_or_empty(order.get("billingInfo"))
        billing_contact = _dict_or_empty(billing.get("contactDetails"))
        shipping = _dict_or_empty(order.get("shippingInfo"))
        logistics = _dict_or_empty(shipping.get("logistics"))
        destination = _dict_or_empty(logistics.get("shippingDestination"))
        shipping_contact = _dict_or_empty(destination.get("contactDetails"))
        recipient = _dict_or_empty(order.get("recipientInfo"))
        recipient_contact = _dict_or_empty(recipient.get("contactDetails"))

        def _full_name(source: dict[str, Any]) -> str:
            first = str(source.get("firstName") or "").strip()
            last = str(source.get("lastName") or "").strip()
            if first and last:
                return f"{first} {last}"
            return ""

        full_name = (
            _full_name(buyer)
            or _full_name(billing_contact)
            or _full_name(shipping_contact)
            or _full_name(recipient_contact)
            or _full_name(billing)
        )
        invoice_ref = str(invoice_number or "").strip()
        if not full_name or not invoice_ref:
            return ""
        return f"{full_name} [{invoice_ref}]"

    def _resolve_payment_check_account_id(self, provider: str) -> int | None:
        normalized = str(provider or "").strip().lower()
        if normalized in self._payment_check_account_cache:
            return self._payment_check_account_cache[normalized]
        account_name = PAYMENT_PROVIDER_ACCOUNT_NAMES.get(normalized)
        if not account_name:
            self._payment_check_account_cache[normalized] = None
            return None
        account_id = self._invoices.get_check_account_id_by_name(
            account_name,
            preferred_types=("online",),
        )
        self._payment_check_account_cache[normalized] = account_id
        return account_id

    @staticmethod
    def _invoice_is_paid(invoice: dict[str, Any]) -> bool:
        status_raw = str(invoice.get("status") or "").strip()
        if status_raw == "1000":
            return True
        if status_raw.lower() == "paid":
            return True
        for key in ("sumOutstanding", "openAmount", "amountOutstanding"):
            value = invoice.get(key)
            if value is None or str(value).strip() == "":
                continue
            try:
                if float(str(value).replace(",", ".")) <= 0.0001:
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def _invoice_linked_transaction_ids(self, invoice_id: int) -> list[int]:
        try:
            linked = self._invoices.get_invoice_check_account_transactions(int(invoice_id))
        except Exception as exc:
            logger.warning("Invoice %s: linked-payment lookup failed (%s)", invoice_id, exc)
            return []
        tx_ids: list[int] = []
        for item in linked or []:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            try:
                tx_ids.append(int(str(raw_id)))
            except (TypeError, ValueError):
                continue
        return tx_ids

    def _find_existing_transaction_id(
        self,
        *,
        check_account_id: int,
        purpose: str,
        payment_date: datetime,
    ) -> int | None:
        start = payment_date.astimezone(timezone.utc) - timedelta(days=45)
        end = payment_date.astimezone(timezone.utc) + timedelta(days=5)
        try:
            candidates = self._invoices.find_check_account_transactions(
                int(check_account_id),
                purpose=purpose,
                start_date=start,
                end_date=end,
            )
        except Exception as exc:
            logger.warning("Payment dedup lookup failed: %s", exc)
            return None
        exact = str(purpose).strip().casefold()
        for tx in candidates or []:
            if str(tx.get("paymtPurpose") or "").strip().casefold() != exact:
                continue
            tx_id = tx.get("id")
            try:
                return int(str(tx_id))
            except Exception:
                continue
        return None

    def _run_payment_after_output_failure(self, task: _StartPostTask) -> FulfillmentFlags:
        """Book a confirmed invoice without clearing the outstanding output failure."""
        flags = task.flags
        summary = task.summary
        try:
            if self.get_start_hold(str(summary.id)) is not None:
                return flags
            current = self._load_summary_by_id(summary.id)
            if current.status_code not in {200, 300, 1000}:
                return flags
            if not self._matches_reviewed_invoice(current, summary):
                return flags
            self._assert_prepayment_allowed(current)
            booked = self._run_payment_step(current, flags)
        except Exception as exc:
            logger.warning("START payment after output failure invoice=%s failed: %s", summary.id, exc)
            booked = self._next_flags(
                flags, payment_applicable=True, payment_booked=False, last_warning=str(exc)
            )
        # _run_payment_step clears last_error on success; the printer error
        # must survive so START still offers the missing output for recovery.
        return replace(
            booked,
            last_error=flags.last_error,
            last_warning=(
                task.deferred_warning
                or (flags.last_warning if flags.last_warning != flags.payment_warning else "")
                or booked.last_warning
            ),
        )

    def _run_payment_step(
        self, summary: InvoiceSummary, flags: FulfillmentFlags
    ) -> FulfillmentFlags:
        stamped = self._stamp(flags)
        if not summary.order_reference.strip() or self._wix_orders is None:
            return self._next_flags(stamped, payment_applicable=False, payment_booked=False)

        invoice = self._fetch_invoice_detail(
            summary.id,
            expected_source_updated_at=summary.source_updated_at,
        )
        raw_invoice_id = str(invoice.get("id") or summary.id or "").strip()
        try:
            invoice_id = int(raw_invoice_id or "0")
        except ValueError:
            invoice_id = 0
        if not invoice_id:
            return self._next_flags(stamped, payment_applicable=True, payment_booked=False)
        if self._invoice_is_paid(invoice):
            return self._next_flags(stamped, payment_applicable=True, payment_booked=True)
        linked_transaction_ids = self._invoice_linked_transaction_ids(invoice_id)
        try:
            order = self._wix_orders.resolve_order(summary.order_reference)
            if not order:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=f"Rechnung {invoice_id}: keine Wix-Bestellung fuer Zahlungsbuchung gefunden",
                )
            order_id = str(
                order.get("id") or order.get("orderId") or order.get("_id") or ""
            ).strip()
            if not order_id:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=f"Rechnung {invoice_id}: keine Wix Order-ID fuer Zahlungsbuchung",
                )

            payment_details = self._wix_orders.fetch_order_payment_details(order_id)
            if not payment_details:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=f"Rechnung {invoice_id}: Wix Payment-Details konnten nicht geladen werden",
                )

            # The transaction endpoint can return an empty payments array even
            # though the order endpoint still exposes a meaningful aggregate
            # status.  Keep that status visible instead of degrading the case
            # to the misleading "no provider transaction ID" warning.
            payment_status = (
                str(payment_details.get("paymentStatus") or order.get("paymentStatus") or "")
                .strip()
                .upper()
            )
            if payment_status and payment_status not in PAYMENT_BOOKABLE_STATUSES:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=(
                        f"Rechnung {invoice_id}: Payment-Status nicht buchbar ({payment_status})"
                    ),
                )

            provider_ref = self._normalize_provider_id(payment_details.get("providerTransactionId"))
            if not provider_ref:
                provider_ids = payment_details.get("providerTransactionIds") or []
                if isinstance(provider_ids, list):
                    for candidate in provider_ids:
                        provider_ref = self._normalize_provider_id(candidate)
                        if provider_ref:
                            break
            if not provider_ref:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=f"Rechnung {invoice_id}: keine Provider-Transaction-ID aus Wix Payments",
                )

            provider = self._infer_payment_provider(provider_ref, payment_details.get("provider"))
            if provider not in PAYMENT_PROVIDER_ACCOUNT_NAMES:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=(
                        f"Rechnung {invoice_id}: unbekannter Payment-Provider fuer ID {provider_ref}"
                    ),
                )

            check_account_id = self._resolve_payment_check_account_id(provider)
            if not check_account_id:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=(
                        f"Rechnung {invoice_id}: sevDesk Konto '{PAYMENT_PROVIDER_ACCOUNT_NAMES.get(provider)}' nicht gefunden"
                    ),
                )

            order_no = str(summary.order_reference or "").strip()
            if not order_no:
                order_no = str(self._invoices.invoice_reference(invoice) or "").strip()
            invoice_number = str(
                summary.invoice_number or invoice.get("invoiceNumber") or ""
            ).strip()
            if not invoice_number:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=f"Rechnung {invoice_id}: Rechnungsnummer fuer Zahlungsbuchung fehlt",
                )
            purpose = self._build_payment_purpose(order_no, provider, provider_ref)
            if not purpose:
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=f"Rechnung {invoice_id}: Payment Purpose konnte nicht erzeugt werden",
                )

            payment_date = (
                self._parse_iso_timestamp(payment_details.get("paymentCreatedDate"))
                or self._parse_iso_timestamp(payment_details.get("paymentUpdatedDate"))
                or datetime.now(timezone.utc)
            )
            tx_id = self._find_existing_transaction_id(
                check_account_id=int(check_account_id),
                purpose=purpose,
                payment_date=payment_date,
            )

            raw_amount = invoice.get("sumGross") or invoice.get("sum") or summary.sum_gross or 0.0
            try:
                amount = float(raw_amount)
            except (TypeError, ValueError):
                amount = 0.0
            if amount <= 0:
                return self._next_flags(stamped, payment_applicable=True, payment_booked=False)

            if tx_id is None and linked_transaction_ids:
                tx_id = linked_transaction_ids[0]

            if tx_id is None:
                raw_payment_amount = payment_details.get("amount")
                try:
                    payment_amount = float(str(raw_payment_amount or "0").replace(",", "."))
                except (TypeError, ValueError):
                    payment_amount = 0.0
                if payment_amount <= 0:
                    payment_amount = amount
                payee = self._build_payment_payee(order, invoice_number)
                if not payee:
                    return self._next_flags(
                        stamped,
                        payment_applicable=True,
                        payment_booked=False,
                        last_warning=(
                            f"Rechnung {invoice_id}: Vor- und Nachname fuer Zahlungsbuchung fehlen"
                        ),
                    )
                tx_id = self._invoices.create_check_account_transaction(
                    int(check_account_id),
                    payment_amount,
                    value_date=payment_date,
                    payee=payee,
                    purpose=purpose,
                )

            booking_ts = int(payment_date.astimezone(timezone.utc).timestamp())
            book_result = self._invoices.book_invoice_with_transaction(
                int(invoice_id),
                float(amount),
                check_account_id=int(check_account_id),
                transaction_id=int(tx_id),
                booking_date=booking_ts,
            )
            status = str((book_result or {}).get("status") or "").strip().lower()
            if status in {"booked", "already_booked", "invoice_already_paid"}:
                logger.info(
                    "Invoice %s: auto payment booking successful (%s:%s, tx=%s, status=%s)",
                    invoice_id,
                    provider,
                    provider_ref,
                    tx_id,
                    status,
                )
                return self._next_flags(stamped, payment_applicable=True, payment_booked=True)
            if status:
                invoice_status = str((book_result or {}).get("invoice_status") or "").strip()
                tx_status = str((book_result or {}).get("tx_status") or "").strip()
                warning = (
                    f"Rechnung {invoice_id}: Zahlungsbuchung nicht bestaetigt "
                    f"(status={status}, invoice_status={invoice_status or '-'}, tx_status={tx_status or '-'})"
                )
                return self._next_flags(
                    stamped,
                    payment_applicable=True,
                    payment_booked=False,
                    last_warning=warning,
                )

            refreshed_invoice = self._fetch_invoice_detail(summary.id, force=True)
            if self._invoice_is_paid(refreshed_invoice):
                return self._next_flags(stamped, payment_applicable=True, payment_booked=True)
            return self._next_flags(
                stamped,
                payment_applicable=True,
                payment_booked=False,
                last_warning=(
                    f"Rechnung {invoice_id}: Zahlungsbuchung nicht bestaetigt (kein Status aus sevDesk)"
                ),
            )
        except Exception as exc:
            message = str(exc or "").strip().lower()
            if "already" in message or "bereits" in message:
                return self._next_flags(stamped, payment_applicable=True, payment_booked=True)
            return self._next_flags(
                stamped, payment_applicable=True, payment_booked=False, last_warning=str(exc)
            )

    def _retained_case(self, summary: InvoiceSummary) -> CustomerAftercareCase:
        service = self._customer_aftercare
        case = service.wrong_delivery_for_invoice(summary.id) if service is not None else None
        if (
            case is None or case.status not in {"TRIGGERED", "RESOLVED"}
            or case.invoice_status != "created" or summary.order_reference
            or summary.sevdesk_reference != retained_plan(case)["invoice"]["customerInternalNote"]
        ):
            raise RuntimeError("Zusatzrechnung ohne eindeutige Versandfreigabe. Bitte Lieferkorrektur prüfen.")
        return case

    def _print_document_once(self, invoice_id: str, operation: str, action: Callable[[], object]) -> None:
        claim = self._operation_claims.acquire(invoice_id, operation)
        if not claim.acquired:
            if claim.state == "succeeded":
                return
            raise RuntimeError(f"Ausgabe unklar ({operation}). Druck vor einem erneuten START prüfen.")
        try:
            action()
        except Exception as exc:
            self._operation_claims.finish(claim, "unknown", error=str(exc))
            raise
        self._operation_claims.finish(claim, "succeeded")

    def _run_retained_shipment(
        self, summary: InvoiceSummary, flags: FulfillmentFlags,
        persist: Callable[[InvoiceSummary, FulfillmentFlags], FulfillmentFlags],
        unavailable: frozenset[str], *, finalize: bool,
    ) -> tuple[InvoiceSummary, FulfillmentFlags]:
        """Only the kept article is billed. The shipping list comes from the approved case."""
        service = self._customer_aftercare
        if service is None:
            raise RuntimeError("Lieferkorrektur fehlt.")
        case = self._retained_case(summary)
        plan = retained_plan(case)
        email = str(plan["email"])
        address = tuple(json.loads(case.address_lines_json))
        items = service.get_items(case.id)
        products = [
            SendungProductLine(
                quantity=str(item.quantity), name=item.name, sku=item.sku, note=item.note,
                free_delivery=True, delivery_price="0", no_return_required=True,
            ) for item in items if item.role == "MISSING_TO_SEND"
        ]
        if not products or not OffeneSendungenService._is_usable_address(address):
            raise ValueError("Lieferanschrift oder Nachlieferung fehlt.")
        if ("invoice" in unavailable and not flags.invoice_printed) or (
            "label" in unavailable and not flags.label_printed
        ):
            raise RuntimeError("Falschlieferung wartet auf Rechnungs- und Etikettendrucker.")
        raw = self._invoices.fetch_invoice_by_id(summary.id)
        validate_retained_invoice(case, raw, self._invoices.fetch_invoice_positions(summary.id))
        if email and not self._invoices.contact_has_email(case.sevdesk_contact_id, email):
            raise ValueError("Empfänger der Zusatzrechnung prüfen.")
        if not finalize and self._inventory_booking_retry_pending(flags.last_warning):
            context = self.load_invoice_work_context(summary, load_positions=True, force=True)
            if not context.positions_loaded or not context.positions:
                raise RuntimeError("Bestandsbuchung der Zusatzrechnung prüfen.")
            if self._inventory is not None:
                self._inventory.execute_start_invoice_consumption(
                    {summary.id: self._legacy_invoice_stock_requirements(context.positions)},
                    [summary.id], mirror_sales_to_hub=self._invoice_inventory is None,
                )
            if self._invoice_inventory is not None:
                self._invoice_inventory.apply_invoice_context(document_id=summary.id, positions=context.positions)
        flags = persist(summary, self._next_flags(
            flags, mail_applicable=bool(email), wix_applicable=False, payment_applicable=False,
            last_error="Falschlieferung: START noch nicht abgeschlossen.",
        ))
        if finalize:
            flags = persist(summary, self._run_finalize_step(summary, flags, printed_copy=True))
            summary = self._refresh_finalized_start_summary(summary)
            self._retained_case(summary)
            validate_retained_invoice(
                case, self._invoices.fetch_invoice_by_id(summary.id),
                self._invoices.fetch_invoice_positions(summary.id),
            )
        if not summary.invoice_number:
            raise ValueError("Endgültige Rechnungsnummer fehlt.")
        if flags.last_warning and self._inventory_booking_retry_pending(flags.last_warning):
            raise RuntimeError(flags.last_warning)
        if not flags.invoice_printed:
            pdf = self._get_invoice_pdf_bytes(
                summary.id, expected_invoice_number=summary.invoice_number,
                source_updated_at=summary.source_updated_at,
            )
            if not pdf:
                raise RuntimeError("Zusatzrechnung als PDF nicht verfügbar.")
            self._print_document_once(
                summary.id, "retained_invoice_print",
                lambda: self._invoice_printer.print_pdf_bytes(pdf, wait=True),
            )
            flags = persist(summary, self._next_flags(flags, invoice_printed=True))
        note = OffeneSendungenService.delivery_note_bytes(
            order_number=case.source_wix_order_number, invoice_number=case.source_invoice_number,
            address_lines=list(address), products=products,
            short_note=f"Kostenfreie Nachlieferung. Zusatzrechnung {summary.invoice_number} "
                       "betrifft nur die bereits erhaltene Ausgabe.\n" + str(plan.get("delivery_note") or ""),
        )
        self._print_document_once(
            summary.id, "retained_delivery_print", lambda: self._invoice_printer.print_pdf_bytes(note, wait=True),
        )
        if not flags.label_printed:
            self._print_document_once(
                summary.id, "retained_label_print",
                lambda: self._run_label_print_step(summary, flags, shipping_lines_override=address),
            )
            flags = persist(summary, self._next_flags(flags, label_printed=True))
        if email and not flags.mail_sent:
            flags = persist(summary, self._run_mail_step(summary, flags, recipient_override=email))
        service.complete_wrong_delivery(case)
        return summary, persist(summary, self._next_flags(flags))

    def _run_aftercare_delivery_note_step(
        self, summary: InvoiceSummary, flags: FulfillmentFlags
    ) -> FulfillmentFlags:
        try:
            return self._run_aftercare_delivery_note_step_impl(summary, flags)
        except Exception:
            if self._customer_aftercare is not None:
                self._customer_aftercare.release_invoice_claim_for_invoice(str(summary.id or ""))
            raise

    def _print_deferred_delivery_note(self, payload: dict[str, Any]) -> None:
        context = DeliveryNoteContext(
            invoice_number=str(payload.get("invoice_number") or ""),
            order_reference=str(payload.get("order_reference") or ""),
            customer_name=str(payload.get("customer_name") or ""),
            address_lines=normalized_lines(payload.get("address_lines")),
            products=tuple(BuyerNoteProduct(**row) for row in payload.get("products", []) if isinstance(row, dict)),
            buyer_note=str(payload.get("buyer_note") or ""), manual_note=str(payload.get("manual_note") or ""),
        )
        if not context.address_lines:
            raise RuntimeError("Lieferschein kann ohne Lieferadresse nicht gedruckt werden")
        note = self._delivery_notes.generate_pdf(context)
        self._invoice_printer.print_pdf_bytes(note.read_bytes(), wait=True)

    def _run_optional_aftercare_delivery_note_step(
        self, summary: InvoiceSummary, flags: FulfillmentFlags
    ) -> FulfillmentFlags:
        """Only unrelated invoices may proceed after an optional look-up error."""
        try:
            return self._run_aftercare_delivery_note_step(summary, flags)
        except Exception as exc:  # noqa: BLE001 - invoice and label printing must continue.
            if self._customer_aftercare and self._customer_aftercare.bound_redeliveries(summary.order_reference):
                raise
            logger.warning(
                "START optional aftercare delivery note skipped invoice=%s: %s",
                summary.id,
                exc,
                exc_info=True,
            )
            return flags

    def _verify_bound_redelivery(
        self, summary: InvoiceSummary, bound: list[CustomerAftercareCase],
    ) -> tuple[str, str, str, tuple[str, ...]]:
        invoice = _dict_or_empty(
            self._fetch_invoice_detail(
                summary.id,
                force=True,
                expected_source_updated_at=summary.source_updated_at,
            )
        )
        contact = _dict_or_empty(invoice.get("contact"))
        sevdesk_contact_id = str(contact.get("id") or invoice.get("contactId") or "").strip()
        order_number = str(summary.order_reference or "").strip()
        wix_order: dict[str, Any] = {}
        if self._wix_orders is not None and order_number:
            try:
                matches = self._wix_orders.search_exact_orders(order_number)
                wix_order = matches[0] if len(matches) == 1 else {}
            except Exception as exc:  # noqa: BLE001 - matching remains retryable
                logger.warning(
                    "Wix redelivery context resolve failed ref=%s: %s", order_number, exc
                )
        buyer = _dict_or_empty(wix_order.get("buyerInfo"))
        wix_contact_id = str(buyer.get("contactId") or "").strip()
        bridge = str(invoice.get("customerInternalNote") or "").split("|")[-1].strip()
        if (
            (bridge and bridge != order_number)
            or str(wix_order.get("number") or "") != order_number
            or wix_order.get("status") != "APPROVED"
            or any(str(wix_order.get("id") or "") != case.trigger_wix_order_id for case in bound)
            or any(case.wix_contact_id and case.wix_contact_id != wix_contact_id for case in bound)
            or any(case.sevdesk_contact_id and case.sevdesk_contact_id != sevdesk_contact_id for case in bound)
            or not wix_contact_id or not sevdesk_contact_id
            or not self._invoices.contact_matches_wix(sevdesk_contact_id, wix_contact_id)
        ):
            raise RuntimeError("Nachlieferung: Bestellung und Kunden-ID vor dem Druck prüfen.")
        if self._wix_orders is None:
            raise RuntimeError("Wix-Bestellung für Nachlieferung fehlt.")
        address = tuple(self._wix_orders.best_address_lines_from_order(wix_order))
        if not OffeneSendungenService._is_usable_address(address):
            raise RuntimeError("Lieferadresse der Folgebestellung prüfen.")
        for case in bound:
            stored = normalized_lines(json.loads(case.address_lines_json or "[]"))
            if stored and tuple(stored) != address:
                raise RuntimeError("Nachlieferung: Lieferadresse weicht ab. Bitte vor START prüfen.")
        return str(wix_order["id"]), sevdesk_contact_id, wix_contact_id, address

    def _run_aftercare_delivery_note_step_impl(
        self, summary: InvoiceSummary, flags: FulfillmentFlags
    ) -> FulfillmentFlags:
        """Claim matching redeliveries and print one bundled note before the invoice."""
        service = self._customer_aftercare
        if service is None:
            return flags
        order_number = str(summary.order_reference or "").strip()
        bound = service.bound_redeliveries(order_number)
        if not bound:
            return flags
        wix_id, contact_id, buyer_id, address_lines = self._verify_bound_redelivery(summary, bound)
        cases = service.claim_for_invoice(
            invoice_id=str(summary.id or ""),
            invoice_number=str(summary.invoice_number or ""),
            sevdesk_contact_id=contact_id,
            wix_contact_id=buyer_id,
            wix_order_id=wix_id,
            wix_order_number=order_number,
            invoice_date=str(summary.invoice_date or ""),
        )
        if not cases or len(cases) != len(bound):
            raise RuntimeError("Nachlieferung: Zuordnung oder Druckstatus prüfen.")

        products: list[BuyerNoteProduct] = []
        origin_refs: list[str] = []
        notes: list[str] = []
        case_ids = []
        dispatch_ids: list[str] = []
        for case in cases:
            case_ids.append(case.id)
            if case.dispatch_id:
                dispatch_ids.append(case.dispatch_id)
            ref = " / ".join(
                value
                for value in (
                    str(case.source_invoice_number or "").strip(),
                    f"Wix {case.source_wix_order_number}" if case.source_wix_order_number else "",
                )
                if value
            )
            if ref:
                origin_refs.append(ref)
            if case.note.strip():
                notes.append(case.note.strip())
            for item in service.get_items(case.id):
                if item.role not in {"MISSING_TO_SEND", "CORRECTED_ORDER_ITEM"}:
                    continue
                products.append(
                    BuyerNoteProduct(
                        quantity=str(max(1, int(item.quantity or 1))),
                        name=item.name or item.sku,
                        sku=item.sku,
                        note=item.note or "Nachlieferung – nicht verrechnen",
                    )
                )
        if not products:
            raise RuntimeError("Für die Nachlieferung sind keine Produktzeilen hinterlegt")
        merged_products: list[BuyerNoteProduct] = []
        merged_index: dict[tuple[str, str, str], int] = {}
        for product in products:
            key = (
                str(product.sku or "").strip().casefold(),
                str(product.name or "").strip().casefold(),
                str(product.note or "").strip().casefold(),
            )
            if key not in merged_index:
                merged_index[key] = len(merged_products)
                merged_products.append(product)
                continue
            index = merged_index[key]
            current = merged_products[index]
            try:
                quantity = int(current.quantity or "0") + int(product.quantity or "0")
            except ValueError:
                merged_products.append(product)
            else:
                merged_products[index] = BuyerNoteProduct(
                    quantity=str(quantity),
                    name=current.name,
                    sku=current.sku,
                    note=current.note,
                )
        manual_note = "\n".join(dict.fromkeys(notes))
        if origin_refs:
            manual_note = "\n".join(filter(None, (manual_note, "Bezug: " + ", ".join(dict.fromkeys(origin_refs)))))
        delivery_note = self._delivery_notes.generate_pdf(
            DeliveryNoteContext(
                invoice_number=str(summary.invoice_number or "").strip(),
                order_reference=order_number,
                customer_name=str(summary.contact_name or "").strip(),
                address_lines=address_lines,
                products=tuple(merged_products),
                buyer_note="Kostenlose Nachlieferung – nicht verrechnen.",
                manual_note=manual_note,
            )
        )
        content = delivery_note.read_bytes()
        self._print_document_once(
            summary.id, "aftercare_delivery_print",
            lambda: self._invoice_printer.print_pdf_bytes(content, wait=True),
        )
        service.mark_delivery_note_printed(case_ids, path=str(delivery_note))
        if self._offene_sendungen is not None:
            for dispatch_id in dispatch_ids:
                try:
                    self._offene_sendungen.mark_done(dispatch_id, done=True)
                except Exception as exc:  # noqa: BLE001 - physical print already succeeded
                    logger.warning(
                        "Nachlieferungs-Dispatch konnte nicht geschlossen werden: %s", exc
                    )
        return replace(flags, pending_delivery_note={"address_lines": list(address_lines), "printed": True})

    @staticmethod
    def _prepayment_position_signature(positions: list[dict[str, Any]]) -> list[tuple[str, ...]]:
        fields = ("id", "name", "text", "quantity", "price", "priceNet", "taxRate", "discount", "positionNumber")
        return sorted(tuple(str(row.get(key) or "") for key in fields) + (str((row.get("part") or {}).get("id") or ""), str((row.get("unity") or {}).get("id") or "")) for row in positions)

    def prepayment_configuration(self) -> tuple[int, int, bool]:
        base = self._prepayment_config
        data = self.prepayment.store.snapshot().get("configuration") if self.prepayment else None
        if data is not None:
            return int(data["method_id"]), int(data["bank_account_id"]), bool(data["invoice_approved"])
        return base.prepayment_method_id, base.prepayment_bank_account_id, base.prepayment_invoice_approved

    def configure_prepayment(self, sample_invoice_id: str, account_id: int, approved: bool, *, verified_method_id: int | None = None) -> None:
        if not self.prepayment:
            raise RuntimeError("Vorkasse nicht konfiguriert")
        method_id = self._invoices.read_prepayment_method_id(sample_invoice_id, verified_method_id=verified_method_id)
        self._invoices.get_prepayment_bank_account(account_id)
        self.prepayment.store.set_configuration(method_id, account_id, approved)

    def prepare_prepayment(self, invoice_id: str) -> tuple[InvoiceSummary, str, str]:
        """Prepare a verified draft; caller reviews recipient/text before sending."""
        method_id, account_id, approved = self.prepayment_configuration()
        if not self.prepayment or not approved:
            raise RuntimeError("Vorkasse-Belegart muss zuerst buchhalterisch freigegeben werden")
        if method_id <= 0:
            raise RuntimeError("Vorkasse-Zahlungsmethode ist nicht konfiguriert")
        store = self.prepayment.store
        case = store.snapshot()["cases"][invoice_id]
        account = self._invoices.get_prepayment_bank_account(account_id)
        if str(account.get("currency") or "").upper() != case["currency"]:
            raise RuntimeError("Vorkasse-Kontowaehrung stimmt nicht ueberein")
        if case["state"] != "REVIEW_REQUIRED":
            raise RuntimeError("Vorkasse-Fall ist nicht zur Vorbereitung bereit")
        raw = self._invoices.fetch_invoice_by_id(invoice_id)
        if (str(raw.get("status")) != "100" or money(raw.get("sumGross")) != money(case["amount"])
                or str(raw.get("currency") or "").upper() != case["currency"]
                or str((raw.get("contact") or {}).get("id")) != case["contact_id"]):
            raise RuntimeError("Rechnungsstatus, Kontakt, Betrag oder Währung hat sich geändert")
        order = self.prepayment.wix.resolve_order(case["order_number"])
        if not isinstance(order, dict) or str(order.get("id")) != case["order_id"] or str(order.get("status") or "").upper() in {"CANCELED", "CANCELLED"}:
            raise RuntimeError("Wix-Bestellung geändert oder storniert")
        payment = self.prepayment.wix.fetch_order_payment_details(case["order_id"])
        if str(order.get("paymentStatus") or "").upper() != "NOT_PAID" or str((payment or {}).get("paymentStatus") or "").upper() not in {"NOT_PAID", ""}:
            raise RuntimeError("Wix-Zahlungsstatus muss vor der Zahlungsaufforderung geklärt werden")
        if self._mail_service is None or not self._mail_service.is_configured(shared_sender_mailbox=SHOP_MAILBOX):
            raise RuntimeError("Microsoft Graph nicht konfiguriert")
        date_value = str(raw.get("invoiceDate") or "")[:10]
        days = (date.fromisoformat(case["due_date"]) - date.fromisoformat(date_value)).days
        if days < 0 or date.fromisoformat(case["due_date"]) < vienna_today():
            raise RuntimeError("Vorkasse-Frist ist abgelaufen; bitte zuerst klären")
        summary = InvoiceSummary.from_api_object(raw)
        recipient = self._resolve_customer_email(summary, raw)
        if not recipient:
            raise RuntimeError("Keine Kunden-E-Mail vorhanden")
        text = (f"Vielen Dank für Ihre Bestellung {case['order_number']}. Bitte überweisen Sie "
                f"{case['amount']} {case['currency']} bis {case['due_date']} auf unser Konto "
                f"(IBAN: {account['iban']}). Bitte geben Sie die Rechnungsnummer oder die Bestellnummer als Verwendungszweck an. "
                "Wir versenden Ihre Bestellung nach Zahlungseingang.")
        return summary, recipient, text

    def send_prepayment(self, invoice_id: str, recipient: str, text: str) -> None:
        if not self.prepayment:
            raise RuntimeError("Vorkasse nicht konfiguriert")
        summary, current_recipient, current_text = self.prepare_prepayment(invoice_id)
        if (recipient, text) != (current_recipient, current_text):
            raise RuntimeError("Vorkasse-Vorschau hat sich geändert")
        store = self.prepayment.store
        method_id, account_id, _approved = self.prepayment_configuration()
        case = store.transition(invoice_id, "REVIEW_REQUIRED", "PREPARING", method_id=method_id, bank_account_id=account_id, mail_recipient=recipient, mail_text=text)
        claim = self._operation_claims.acquire(invoice_id, "invoice_mail")
        if not claim.acquired:
            store.transition(invoice_id, "PREPARING", "SEND_UNKNOWN")
            raise RuntimeError("Rechnungsmail wurde bereits begonnen")
        write_started = False
        mail_started = False
        try:
            raw = self._invoices.fetch_invoice_by_id(invoice_id)
            positions = self._invoices.fetch_invoice_positions(invoice_id)
            if not positions or str(raw.get("status")) != "100":
                raise RuntimeError("Keine vollständige Entwurfsrechnung")
            context = self.load_invoice_work_context(summary, load_positions=True, force=True)
            if not context.positions_loaded:
                raise RuntimeError("Rechnungspositionen fehlen")
            if self._start_stock_booking_enabled and self._invoice_inventory is not None:
                self._invoice_inventory.validate_invoice_context(context.positions)
            requirements = self._legacy_invoice_stock_requirements(context.positions)
            if self._start_stock_booking_enabled and self._inventory is not None and requirements:
                self._inventory.validate_invoice_stock(requirements)
            current_method, current_account, approved = self.prepayment_configuration()
            if not approved or (current_method, current_account) != (method_id, account_id):
                raise RuntimeError("Vorkasse-Freigabe wurde geaendert")
            days = (date.fromisoformat(case["due_date"]) - date.fromisoformat(str(raw["invoiceDate"])[:10])).days
            expected_amount = money(raw.get("sumGross"))
            updated = {**raw, "paymentMethod": {"id": method_id, "objectName": "PaymentMethod"}, "timeToPay": days}
            write_started = True
            self._invoices.update_invoice_draft(updated, positions)
            checked = self._invoices.fetch_invoice_by_id(invoice_id)
            checked_positions = self._invoices.fetch_invoice_positions(invoice_id)
            if self._prepayment_position_signature(positions) != self._prepayment_position_signature(checked_positions):
                raise RuntimeError("Rechnungspositionen wurden unerwartet geändert; kein Versand")
            for key in ("sumNet", "sumGross", "sumTax", "currency", "invoiceType", "invoiceDate", "address", "taxType", "taxText", "discount", "deliveryDate"):
                if raw.get(key) != checked.get(key):
                    raise RuntimeError(f"Rechnungsfeld {key} wurde unerwartet geändert; kein Versand")
            for key in ("contact", "taxRule", "taxSet", "costCentre", "addressCountry", "contactPerson"):
                before = raw.get(key) or {}
                after = checked.get(key) or {}
                if str(before.get("id")) != str(after.get("id")):
                    raise RuntimeError(f"Rechnungsreferenz {key} wurde geändert; kein Versand")
            method = checked.get("paymentMethod") or {}
            if (str(method.get("id")) != str(method_id) or int(checked.get("timeToPay", -1)) != days
                    or money(checked.get("sumGross")) != expected_amount or str(checked.get("status")) != "100"):
                raise RuntimeError("Vorkasse-Einstellungen nicht zuverlässig gespeichert")
            self._send_invoice_document_once(invoice_id, send_type="VPDF")
            final = self._invoices.fetch_invoice_by_id(invoice_id)
            number = str(final.get("invoiceNumber") or "")
            if not number or str(final.get("status")) not in {"200", "300"}:
                raise RuntimeError("Finalisierter Vorkasse-Beleg nicht verifiziert")
            if self._start_stock_booking_enabled and self._invoice_inventory is not None:
                self._invoice_inventory.apply_invoice_context(document_id=invoice_id, positions=context.positions)
            if self._start_stock_booking_enabled and self._inventory is not None and requirements:
                self._inventory.execute_start_invoice_consumption({invoice_id: requirements}, [invoice_id],
                    mirror_sales_to_hub=self._invoice_inventory is None)
            if self._mail_service is None or not self._mail_service.is_configured(shared_sender_mailbox=SHOP_MAILBOX):
                raise RuntimeError("Microsoft Graph nicht konfiguriert")
            final_summary = InvoiceSummary.from_api_object(final)
            rendered, html = render_invoice_mail(text)
            mail_started = True
            self._mail_service.send_mail(to_email=recipient, subject=f"Vorkasse – Rechnung {number}",
                text_body=rendered, html_body=html, attachments=[self._build_invoice_attachment(final_summary, final)],
                shared_sender_mailbox=SHOP_MAILBOX)
            self._operation_claims.finish(claim, "succeeded")
            flags = self.read_fulfillment_flags(invoice_id)
            self.write_fulfillment_flags(invoice_id, self._next_flags(flags, mail_sent=True, payment_applicable=True))
            store.transition(invoice_id, "PREPARING", "AWAITING_PAYMENT", invoice_number=number, mail_sent=True)
            self.invalidate_invoice_batch_cache()
        except Exception as exc:
            self._operation_claims.finish(claim, "unknown" if mail_started else "failed", error=str(exc))
            store.transition(invoice_id, "PREPARING", "SEND_UNKNOWN" if write_started else "REVIEW_REQUIRED", error=str(exc))
            raise

    def reconcile_prepayment_mail(self, invoice_id: str, *, sent: bool, evidence: str, no_active_processes: bool) -> None:
        """Recover an interrupted Vorkasse action only from explicit operator evidence."""
        if not self.prepayment or not no_active_processes or len(evidence.strip()) < 8:
            raise ValueError("Vorkasse-Abgleich erfordert Nachweis und inaktive Workstations")
        store = self.prepayment.store
        case = store.snapshot()["cases"][invoice_id]
        state = case["state"]
        if state not in {"PREPARING", "SEND_UNKNOWN"}:
            raise RuntimeError("Vorkasse-Fall ist nicht im Recovery-Status")
        raw = self._invoices.fetch_invoice_by_id(invoice_id)
        claim = self._operation_claims.get(invoice_id, "invoice_mail")
        if sent:
            number = str(raw.get("invoiceNumber") or "")
            if not number or str(raw.get("status")) not in {"200", "300", "1000"}:
                raise RuntimeError("Rechnung wurde nicht finalisiert")
            if (money(raw.get("sumGross")) != money(case["amount"])
                    or str(raw.get("currency") or "").upper() != case["currency"]):
                raise RuntimeError("Vorkasse-Belegdaten stimmen nicht ueberein")
            if claim is not None and claim.state in {"running", "unknown"}:
                self._operation_claims.reconcile_open(invoice_id, "invoice_mail", claim.operation_id, "succeeded",
                    reconciled_by="XW-Office", evidence=evidence, expected_state="running" if claim.state == "running" else "unknown", no_active_processes_confirmed=True)
            flags = self.read_fulfillment_flags(invoice_id)
            self.write_fulfillment_flags(invoice_id, self._next_flags(flags, mail_sent=True, payment_applicable=True))
            store.transition(invoice_id, state, "AWAITING_PAYMENT", invoice_number=number, mail_sent=True, reconciliation=evidence)
        else:
            if claim is not None and claim.state == "succeeded":
                raise RuntimeError("Versand wurde bereits als erfolgreich journalisiert")
            if claim is not None and claim.state in {"running", "unknown"}:
                self._operation_claims.reconcile_open(invoice_id, "invoice_mail", claim.operation_id, "failed",
                    reconciled_by="XW-Office", evidence=evidence, expected_state="running" if claim.state == "running" else "unknown", no_active_processes_confirmed=True)
            if str(raw.get("status")) == "100":
                store.transition(invoice_id, state, "REVIEW_REQUIRED", reconciliation=evidence)
            else:
                raise RuntimeError("Finalisierter Beleg: Vorkasse-Rechnung manuell mit gespeicherter Zahlungsaufforderung senden und danach Versand bestaetigen")
        self.invalidate_invoice_batch_cache()

    def _assert_prepayment_allowed(self, summary: InvoiceSummary) -> None:
        if self.prepayment:
            self.prepayment.assert_allowed(summary)
            case = self.prepayment.store.snapshot()["cases"].get(str(summary.id))
            if case and case["state"] in {"PAID_READY", "FULFILLING"}:
                self.prepayment.verify_paid_case(case)

    def _prepayment_output_once(self, invoice_id: str, operation: str, action: Callable[[], None]) -> None:
        case = self.prepayment.store.snapshot()["cases"].get(invoice_id) if self.prepayment else None
        if case is None or case["state"] not in {"PAID_READY", "FULFILLING"}:
            action()
            return
        claim = self._operation_claims.acquire(invoice_id, operation)
        if not claim.acquired:
            if claim.state == "succeeded":
                return
            raise RuntimeError(f"Vorkasse-Ausgabe nicht wiederholt: Claim {claim.state}")
        try:
            action()
        except Exception as exc:
            self._operation_claims.finish(claim, "unknown", error=str(exc))
            raise
        self._operation_claims.finish(claim, "succeeded")

    def _run_invoice_print_step(
        self, summary: InvoiceSummary, flags: FulfillmentFlags
    ) -> FulfillmentFlags:
        self._assert_prepayment_allowed(summary)
        pdf_bytes = self._get_invoice_pdf_bytes(
            summary.id,
            expected_invoice_number=summary.invoice_number,
            source_updated_at=summary.source_updated_at,
        )
        if not pdf_bytes:
            raise RuntimeError("PDF nicht verfügbar")
        self._prepayment_output_once(summary.id, "prepayment_invoice_print", lambda: self._invoice_printer.print_pdf_bytes(pdf_bytes, wait=True))
        logger.info("Invoice %s printed", summary.invoice_number or summary.id)
        return self._next_flags(flags, invoice_printed=True)

    def _run_label_print_step(
        self,
        summary: InvoiceSummary,
        flags: FulfillmentFlags,
        *,
        shipping_lines_override: tuple[str, ...] = (),
        allow_without_invoice_print: bool = False,
    ) -> FulfillmentFlags:
        self._assert_prepayment_allowed(summary)
        if not flags.invoice_printed and not allow_without_invoice_print:
            raise RuntimeError("Labeldruck erst nach Rechnungsdruck möglich")
        full = self._invoices.fetch_invoice_by_id(summary.id)
        lines = list(shipping_lines_override) or self._shipping_lines_from_invoice(full, summary)
        if not lines:
            raise RuntimeError("Keine Lieferadresse für Labeldruck")
        self._prepayment_output_once(summary.id, "prepayment_label_print", lambda: self._label_printer.print_address(lines, wait=True))
        logger.info("Invoice %s label printed", summary.invoice_number or summary.id)
        return self._next_flags(flags, label_printed=True)

    def _run_product_step(
        self,
        summary: InvoiceSummary,
        flags: FulfillmentFlags,
        *,
        inventory_already_accounted: bool = False,
    ) -> FulfillmentFlags:
        self._assert_prepayment_allowed(summary)
        if not summary.order_reference.strip() or self._wix_orders is None:
            return self._next_flags(flags, product_ready=False, wix_fulfilled=False)

        reference = summary.order_reference.strip()
        digital_only = self._is_digital_only(summary)
        fulfillment_status = ""
        if hasattr(self._wix_orders, "fulfillment_status"):
            try:
                fulfillment_status = (
                    str(self._wix_orders.fulfillment_status(reference) or "").strip().upper()
                )
            except Exception as exc:
                logger.warning("Wix fulfillment-status resolve failed ref=%s: %s", reference, exc)

        items = self._normalize_wix_fulfillment_items(
            self._wix_orders.get_fulfillable_items(reference)
        )
        if not items:
            fallback = getattr(self._wix_orders, "physical_fulfillment_line_items", None)
            if callable(fallback):
                try:
                    items = self._normalize_wix_fulfillment_items(fallback(reference))
                    if items:
                        logger.info(
                            "Wix fulfillment: using physical order line-item fallback ref=%s items=%s",
                            reference,
                            len(items),
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Wix physical fulfillment fallback failed ref=%s: %s", reference, exc
                    )
        if not items:
            existing_fulfillments = self._wix_orders.list_fulfillments(reference)
            if existing_fulfillments or fulfillment_status == "FULFILLED":
                return self._next_flags(flags, product_ready=True, wix_fulfilled=True)
            message = (
                f"Wix-Fulfillment nicht bestaetigt: keine fulfillable items fuer {reference}"
                if not digital_only
                else f"Wix-Digital-Fulfillment nicht bestaetigt fuer {reference}"
            )
            logger.warning(message)
            return self._next_flags(
                flags, product_ready=True, wix_fulfilled=False, last_warning=message
            )

        action_fingerprint = hashlib.sha256(
            json.dumps(items, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:32]
        claim = self._operation_claims.acquire(
            summary.id, f"wix_fulfillment_{action_fingerprint}"
        )
        if not claim.acquired:
            if claim.state == "succeeded":
                return self._next_flags(flags, product_ready=True, wix_fulfilled=True)
            message = (
                f"Wix-Fulfillment fuer {reference} hat Claim-Status {claim.state}; "
                "Wix-Status pruefen, bevor erneut verarbeitet wird."
            )
            return self._next_flags(
                flags, product_ready=True, wix_fulfilled=False, last_warning=message
            )
        try:
            created = self._wix_orders.create_fulfillment(reference, items)
        except Exception as exc:  # noqa: BLE001 - reconcile before any retry.
            exists = self._wix_fulfillment_matches(reference, items)
            if exists:
                self._operation_claims.finish(claim, "succeeded")
                created = {"already_exists": True}
            else:
                self._operation_claims.finish(claim, "unknown", error=str(exc))
                return self._next_flags(
                    flags,
                    product_ready=True,
                    wix_fulfilled=False,
                    last_warning=f"Wix-Fulfillmentstatus unklar fuer {reference}: {exc}",
                )
        else:
            if created:
                self._operation_claims.finish(claim, "succeeded")
            elif self._wix_fulfillment_matches(reference, items):
                self._operation_claims.finish(claim, "succeeded")
                created = {"already_exists": True}
            else:
                self._operation_claims.finish(claim, "unknown", error="No fulfillment readback")
                logger.warning("Wix-Fulfillmentstatus unklar fuer %s", reference)
                return self._next_flags(
                    flags,
                    product_ready=True,
                    wix_fulfilled=False,
                    last_warning=f"Wix-Fulfillmentstatus unklar fuer {reference}; Retry gesperrt",
                )
        if not inventory_already_accounted:
            self._mirror_direct_wix_fulfillment_stock(
                summary=summary,
                reference=reference,
                fulfilled_items=items,
                created=created,
            )
        return self._next_flags(flags, product_ready=True, wix_fulfilled=True)

    def _wix_fulfillment_matches(
        self, reference: str, expected_items: list[dict[str, object]]
    ) -> bool:
        if self._wix_orders is None:
            return False
        try:
            fulfillments = self._wix_orders.list_fulfillments(reference)
        except Exception as exc:  # noqa: BLE001 - an unreadable response is not proof.
            logger.warning("Wix fulfillment readback failed ref=%s: %s", reference, exc)
            return False
        expected = {
            (
                str(item.get("id") or "").strip(),
                int(cast(int, item.get("quantity") or 0)),
            )
            for item in expected_items
        }
        for fulfillment in fulfillments:
            raw_items = fulfillment.get("lineItems")
            if not isinstance(raw_items, list):
                nested = fulfillment.get("fulfillment")
                raw_items = nested.get("lineItems") if isinstance(nested, dict) else None
            if not isinstance(raw_items, list):
                continue
            actual = {
                (
                    str(item.get("id") or "").strip(),
                    int(cast(int, item.get("quantity") or 0)),
                )
                for item in raw_items
                if isinstance(item, dict)
            }
            if expected and expected.issubset(actual):
                return True
        return False

    def _mirror_direct_wix_fulfillment_stock(
        self,
        *,
        summary: InvoiceSummary,
        reference: str,
        fulfilled_items: list[dict[str, object]],
        created: object,
    ) -> None:
        """Mirror precisely the physical line quantities of a direct Wix fulfillment.

        This must not run from START: START's dedicated inventory workflow has
        already consumed exactly the same order lines. A direct retry, however,
        creates a Wix fulfillment without touching legacy ``stock_levels`` and is
        therefore the missing shadow movement path.
        """
        if self._inventory is None or self._wix_orders is None:
            return
        quantities_by_line_id = {
            str(item.get("id") or "").strip(): max(
                0, int(cast(int, item.get("quantity") or 0))
            )
            for item in fulfilled_items
            if str(item.get("id") or "").strip()
        }
        if not quantities_by_line_id:
            return
        try:
            order_items = self._wix_orders.fetch_order_line_items(reference)
        except Exception as exc:  # noqa: BLE001 - Wix fulfillment is already complete
            logger.warning(
                "Inventory shadow mirror could not load Wix lines invoice=%s order=%s: %s",
                summary.id,
                reference,
                exc,
            )
            return
        fulfillment_id = self._created_fulfillment_id(created)
        for line in order_items:
            line_id = str(getattr(line, "line_item_id", "") or "").strip()
            quantity = quantities_by_line_id.get(line_id, 0)
            sku = str(getattr(line, "sku", "") or "").strip().upper()
            if quantity <= 0 or not sku or bool(getattr(line, "is_digital", False)):
                continue
            try:
                self._inventory.record_wix_fulfillment_sale(
                    sku=sku,
                    quantity=quantity,
                    invoice_id=str(summary.id),
                    order_reference=reference,
                    fulfillment_id=fulfillment_id,
                )
            except Exception:  # noqa: BLE001 - completed Wix fulfillment stays intact
                logger.exception(
                    "Inventory shadow mirror failed invoice=%s order=%s sku=%s",
                    summary.id,
                    reference,
                    sku,
                )

    @staticmethod
    def _created_fulfillment_id(created: object) -> str:
        if not isinstance(created, dict):
            return ""
        nested = _dict_or_empty(created.get("fulfillment"))
        return str(created.get("id") or nested.get("id") or "").strip()

    @staticmethod
    def _normalize_wix_fulfillment_items(
        raw_items: list[dict[str, Any]] | object,
    ) -> list[dict[str, object]]:
        if not isinstance(raw_items, list):
            return []
        items: list[dict[str, object]] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            nested_line = _dict_or_empty(raw.get("lineItem"))
            item_id = str(
                raw.get("id")
                or raw.get("lineItemId")
                or raw.get("line_item_id")
                or nested_line.get("id")
                or ""
            ).strip()
            if not item_id:
                continue
            quantity_raw = (
                raw.get("quantity")
                or raw.get("fulfillableQuantity")
                or raw.get("remainingQuantity")
                or nested_line.get("quantity")
                or 1
            )
            try:
                quantity = int(float(str(quantity_raw)))
            except (TypeError, ValueError):
                quantity = 1
            if quantity <= 0:
                continue
            items.append({"id": item_id, "quantity": quantity})
        return items

    def _run_mail_step(
        self,
        summary: InvoiceSummary,
        flags: FulfillmentFlags,
        *,
        recipient_override: str | None = None,
    ) -> FulfillmentFlags:
        if flags.mail_sent:
            return self._stamp(flags)
        next_flags, _to_email, _subject = self.send_invoice_mail_for_invoice(
            summary,
            recipient_override=recipient_override,
        )
        return FulfillmentFlags(
            label_printed=flags.label_printed,
            invoice_printed=flags.invoice_printed,
            product_ready=flags.product_ready,
            mail_sent=next_flags.mail_sent,
            wix_fulfilled=flags.wix_fulfilled,
            payment_applicable=flags.payment_applicable,
            payment_booked=flags.payment_booked,
            payment_warning=flags.payment_warning,
            last_run_iso=next_flags.last_run_iso,
            last_error=next_flags.last_error,
            last_warning=next_flags.last_warning,
            product_applicable=flags.product_applicable,
            wix_applicable=flags.wix_applicable,
            mail_applicable=True,
            pending_delivery_note=flags.pending_delivery_note,
        )

    def _shipping_lines_from_invoice(
        self, invoice: dict[str, Any], summary: InvoiceSummary
    ) -> list[str]:
        invoice_lines = self._shipping_lines_from_invoice_data(invoice, summary)
        if summary.order_reference.strip():
            wix_lines = self._get_wix_address_lines_cached(summary.order_reference)
            return self._best_shipping_lines(invoice_lines, wix_lines)

        return invoice_lines

    @classmethod
    def _best_shipping_lines(
        cls, preferred_lines: list[str], fallback_lines: list[str]
    ) -> list[str]:
        preferred = [str(line or "").strip() for line in preferred_lines if str(line or "").strip()]
        fallback = [str(line or "").strip() for line in fallback_lines if str(line or "").strip()]
        if not preferred:
            return fallback
        if not fallback:
            return preferred
        preferred_score = cls._address_quality_score(preferred)
        fallback_score = cls._address_quality_score(fallback)
        if fallback_score > preferred_score:
            return fallback
        return preferred

    @staticmethod
    def _address_quality_score(lines: list[str]) -> int:
        normalized = [str(line or "").strip() for line in lines if str(line or "").strip()]
        if not normalized:
            return 0
        score = min(len(normalized), 5)
        has_street = any(
            re.search(r"\d", line) and not re.match(r"^\d{4,6}\b", line) for line in normalized[1:]
        )
        has_postal_city = any(
            re.search(r"\b\d{4,6}\b", line) and re.search(r"[A-Za-z]", line) for line in normalized
        )
        has_country = len(normalized) >= 3 and bool(
            re.match(r"^[A-Z][A-Z\s.-]{1,}$", normalized[-1])
        )
        if has_street:
            score += 5
        if has_postal_city:
            score += 4
        if has_country:
            score += 2
        if len(normalized) <= 1:
            score -= 8
        return score

    def _shipping_lines_from_invoice_data(
        self, invoice: dict[str, Any], summary: InvoiceSummary
    ) -> list[str]:
        """Build shipping lines from sevDesk invoice/contact data only."""
        _billing, shipping, _source = address_lines_from_invoice(invoice, summary)
        if shipping:
            # Keep country presentation consistent with the existing shipping
            # label path while preserving the exact sevDesk address snapshot.
            lines = list(shipping)
            if lines:
                lines[-1] = country_label_for_address(lines[-1]) or lines[-1]
            return lines
        return []

    @staticmethod
    def _invoice_number(summary: InvoiceSummary, invoice: dict[str, Any]) -> str:
        for value in (
            summary.invoice_number,
            invoice.get("invoiceNumber"),
            invoice.get("number"),
            summary.id,
        ):
            text = str(value or "").strip()
            if text:
                return text
        return str(summary.id or "").strip()

    @staticmethod
    def _contact_email_from_invoice(invoice: dict[str, Any]) -> str:
        candidates: list[str] = []
        for key in ("email", "toEmail", "contactEmail"):
            value = str(invoice.get(key) or "").strip()
            if value:
                candidates.append(value)
        contact = _dict_or_empty(invoice.get("contact"))
        for key in ("email", "emailAddress"):
            value = str(contact.get(key) or "").strip()
            if value:
                candidates.append(value)
        emails = contact.get("emails")
        if isinstance(emails, list):
            for item in emails:
                if not isinstance(item, dict):
                    continue
                value = str(item.get("value") or item.get("email") or "").strip()
                if value:
                    candidates.append(value)
        for candidate in candidates:
            if candidate:
                return candidate
        return ""

    @staticmethod
    def _sevdesk_mail_sent(invoice: dict[str, Any]) -> bool:
        send_type = invoice.get("sendType") if isinstance(invoice, dict) else None
        if isinstance(send_type, dict):
            send_type = send_type.get("id") or send_type.get("value") or send_type.get("name")
        send_type_norm = str(send_type or "").strip().lower()
        if send_type_norm:
            # sendBy VPR/VPDF marks the document as sent, but does not mail it.
            return send_type_norm in ("vm", "mail", "email", "e-mail")

        sent_flag = invoice.get("sent") if isinstance(invoice, dict) else None
        if isinstance(sent_flag, bool) and sent_flag:
            return True
        if str(sent_flag or "").strip().lower() in ("1", "true", "yes"):
            return True

        send_date = invoice.get("sendDate") if isinstance(invoice, dict) else None
        if send_date:
            return True
        return False

    @staticmethod
    def _invoice_finalization_state(invoice: object) -> str:
        if not isinstance(invoice, dict):
            return "unknown"
        status = str(invoice.get("status") or "").strip()
        if status == "100":
            return "draft"
        if status in {"200", "750", "1000"}:
            return "final"
        return "unknown"

    @staticmethod
    def _mail_probe_confirms_unsent(invoice: dict[str, Any]) -> bool:
        """Require an explicit sevDesk signal before sending a Graph fallback."""
        sent_flag = invoice.get("sent")
        if isinstance(sent_flag, bool):
            return not sent_flag
        if str(sent_flag or "").strip().lower() in {"0", "false", "no"}:
            return True
        send_type = invoice.get("sendType")
        if isinstance(send_type, dict):
            send_type = send_type.get("id") or send_type.get("value") or send_type.get("name")
        send_type_norm = str(send_type or "").strip().lower()
        return bool(send_type_norm and send_type_norm not in {"vm", "mail", "email", "e-mail"})

    def _edu_invoice_route(
        self, summary: InvoiceSummary, invoice: dict[str, Any]
    ) -> EduInvoiceRoute | None:
        current = invoice
        invoice_id = str(summary.id)
        seen = {invoice_id}
        while str(current.get("invoiceType") or "").upper() == "MA":
            origin = _dict_or_empty(current.get("origin"))
            original_id = str(origin.get("id") or "")
            if origin.get("objectName") != "Invoice" or not original_id.isdigit() or original_id in seen:
                raise RuntimeError("Die Ausgangsrechnung der Mahnung konnte nicht eindeutig ermittelt werden.")
            seen.add(original_id)
            invoice_id = original_id
            current = self._fetch_invoice_detail(original_id, force=True)
        note = str(current.get("customerInternalNote") or current.get("customerInternalNoteText") or "")
        if invoice_id == str(summary.id) and not note.startswith("EDU:"):
            note = str(summary.sevdesk_reference or "")
        if not note.startswith("EDU:"):
            return None
        if self._edu_client is None:
            raise RuntimeError("Der bestätigte EDU-Rechnungsempfänger ist nicht eingerichtet.")
        route = self._edu_client.invoice_route(invoice_id)
        if invoice_id != str(summary.id) and route.payment_mode != "offline":
            raise RuntimeError("Für bereits online bezahlte EDU-Belege steht kein Mahnversand zur Verfügung.")
        return route

    def _resolve_customer_email(self, summary: InvoiceSummary, invoice: dict[str, Any]) -> str:
        route = self._edu_invoice_route(summary, invoice)
        if route:
            return route.to
        if summary.order_reference.strip():
            wix_summary = self._get_wix_order_summary_cached(summary.order_reference)
            wix_email = str(wix_summary.get("wix_customer_email") or "").strip()
            if wix_email:
                return wix_email
        return self._contact_email_from_invoice(invoice)

    def _repair_draft_products(self, summary: InvoiceSummary) -> None:
        if self._drafts is None:
            return
        reference = str(summary.order_reference or "").strip()
        if not reference:
            return
        try:
            self._drafts.repair_draft_product_mapping(
                summary.id, reference, create_missing_products=False
            )
        except Exception as exc:
            logger.warning("Produktabgleich fuer Entwurf %s fehlgeschlagen: %s", summary.id, exc)

    def _resolve_customer_name(self, summary: InvoiceSummary, invoice: dict[str, Any]) -> str:
        note = str(invoice.get("customerInternalNote") or summary.sevdesk_reference or "")
        if note.startswith("EDU:"):
            address_name = str(invoice.get("addressName") or "").strip()
            first_line = str(invoice.get("address") or "").partition("\n")[0].strip()
            return address_name or first_line or summary.contact_name or "Kunde"
        if summary.order_reference.strip():
            wix_summary = self._get_wix_order_summary_cached(summary.order_reference)
            wix_name = str(wix_summary.get("wix_customer_name") or "").strip()
            if wix_name:
                return wix_name
        for value in (
            invoice.get("name"),
            (invoice.get("contact") or {}).get("name")
            if isinstance(invoice.get("contact"), dict)
            else "",
            summary.contact_name,
        ):
            text = str(value or "").strip()
            if text:
                return text
        return "Kunde"

    @staticmethod
    def _looks_like_html(value: str) -> bool:
        return bool(re.search(r"<[a-zA-Z][^>]*>", str(value or "")))

    @staticmethod
    def _invoice_items_html(invoice: dict[str, Any]) -> str:
        lines: list[str] = []
        raw_positions = (
            invoice.get("positions") or invoice.get("invoicePosSave") or invoice.get("invoicePos")
        )
        if isinstance(raw_positions, list):
            for item in raw_positions:
                if not isinstance(item, dict):
                    continue
                name = str(
                    item.get("name") or item.get("text") or item.get("partName") or ""
                ).strip()
                quantity = str(
                    item.get("quantity") or item.get("qty") or item.get("count") or ""
                ).strip()
                if name and quantity:
                    lines.append(f"{html.escape(quantity)}x {html.escape(name)}")
                elif name:
                    lines.append(html.escape(name))
        return "<br>".join(lines)

    def _mail_template_values(
        self, summary: InvoiceSummary, invoice: dict[str, Any]
    ) -> dict[str, str]:
        invoice_number = self._invoice_number(summary, invoice)
        return {
            "{{customer_name}}": self._resolve_customer_name(summary, invoice),
            "{{invoice_number}}": invoice_number,
            "{{order_number}}": str(summary.order_reference or "").strip(),
            "{{download_link}}": "",
            "{{items_html}}": self._invoice_items_html(invoice),
        }

    def _load_mail_templates(self) -> tuple[str, str]:
        if self._settings_repo is None:
            return "", ""
        subject = self._settings_repo.get_value_json(_FULFILLMENT_MAIL_SUBJECT_KEY)
        body = self._settings_repo.get_value_json(_FULFILLMENT_MAIL_TEMPLATE_KEY)
        return str(subject or "").strip(), str(body or "").strip()

    def _invoice_mail_kind(self, summary: InvoiceSummary, flags: FulfillmentFlags) -> str:
        if not str(summary.order_reference or "").strip():
            return "invoice"
        if self._is_digital_only(summary):
            return "digital"
        return "shipping" if flags.wix_fulfilled else "order_invoice"

    def _build_mail_content(
        self, summary: InvoiceSummary, invoice: dict[str, Any], *, kind: str = "invoice"
    ) -> tuple[str, str]:
        invoice_number = self._invoice_number(summary, invoice)
        subject_template, body_template = self._load_mail_templates()
        if kind == "shipping":
            subject, body = SHIPPING_SUBJECT, SHIPPING_BODY
        elif kind == "digital":
            subject, body = DIGITAL_SUBJECT, DIGITAL_BODY
        elif kind == "order_invoice":
            subject, body = ORDER_INVOICE_SUBJECT, ORDER_INVOICE_BODY
        else:
            subject = subject_template or DEFAULT_SUBJECT
            body = normalize_body_template(body_template or DEFAULT_BODY)
        for token, value in self._mail_template_values(summary, invoice).items():
            subject = subject.replace(token, value).replace(
                token.replace("{{", "{").replace("}}", "}"), value
            )
            body = body.replace(token, value).replace(
                token.replace("{{", "{").replace("}}", "}"), value
            )
        subject = subject.replace("{invoice_number}", invoice_number)
        body = body.replace("{invoice_number}", invoice_number)
        body = body.strip() or DEFAULT_BODY.replace("{{invoice_number}}", invoice_number)
        return subject.strip() or _LEGACY_MAIL_SUBJECT.format(invoice_number=invoice_number), body

    def _build_mail_html(self, body: str) -> str:
        return render_invoice_mail(body)[1]

    def _build_invoice_attachment(
        self, summary: InvoiceSummary, invoice: dict[str, Any]
    ) -> MailAttachment:
        invoice_number = self._invoice_number(summary, invoice)
        pdf_bytes = self._get_invoice_pdf_bytes(
            summary.id,
            expected_invoice_number=invoice_number,
            source_updated_at=summary.source_updated_at,
        )
        return MailAttachment(
            filename=f"{invoice_number}.pdf", content=pdf_bytes, mime_type="application/pdf"
        )

    def _fetch_invoice_detail(
        self,
        invoice_id: str,
        *,
        force: bool = False,
        expected_source_updated_at: str = "",
    ) -> dict[str, Any]:
        invoice_key = str(invoice_id).strip()
        expected_revision = str(expected_source_updated_at or "").strip()
        generation = self._current_invoice_snapshot_generation()
        with self._invoice_snapshot_lock:
            cached = None if force else self._invoice_detail_cache.get(invoice_key)
            cached_at = self._invoice_detail_cache_updated_at.get(invoice_key)
            if cached is not None and cached_at is not None:
                age = time.monotonic() - cached_at
                cached_revision = self._invoice_source_updated_at(cached)
                revision_matches = not expected_revision or cached_revision == expected_revision
                if 0 <= age < _INVOICE_DETAIL_CACHE_TTL_SECONDS and revision_matches:
                    self._invoice_detail_cache.move_to_end(invoice_key)
                    return cached
                self._drop_invoice_detail_cache(invoice_key)
        invoice = self._invoices.fetch_invoice_by_id(invoice_id)
        normalized = invoice if isinstance(invoice, dict) else {}
        fetched_revision = self._invoice_source_updated_at(normalized)
        if expected_revision and fetched_revision != expected_revision:
            raise RuntimeError(
                "Rechnung wurde zwischen Listen- und Detailabruf geändert. "
                "Bitte Liste aktualisieren und erneut versuchen."
            )
        with self._invoice_snapshot_lock:
            if generation == self._invoice_snapshot_generation:
                self._put_invoice_detail_cache(invoice_key, normalized)
        return normalized

    @staticmethod
    def _invoice_source_updated_at(invoice: dict[str, Any]) -> str:
        return str(
            invoice.get("update") or invoice.get("updatedAt") or invoice.get("updated") or ""
        ).strip()

    def _put_invoice_detail_cache(self, invoice_id: str, value: dict[str, Any]) -> None:
        with self._invoice_snapshot_lock:
            self._drop_invoice_detail_cache(invoice_id)
            self._invoice_detail_cache[invoice_id] = value
            self._invoice_detail_cache_updated_at[invoice_id] = time.monotonic()
            while len(self._invoice_detail_cache) > _INVOICE_CONTEXT_CACHE_MAX_ENTRIES:
                expired_id, _ = self._invoice_detail_cache.popitem(last=False)
                self._invoice_detail_cache_updated_at.pop(expired_id, None)

    def _drop_invoice_detail_cache(self, invoice_id: str) -> None:
        with self._invoice_snapshot_lock:
            self._invoice_detail_cache.pop(invoice_id, None)
            self._invoice_detail_cache_updated_at.pop(invoice_id, None)

    def _invalidate_invoice_caches(self, invoice_id: str) -> None:
        """Drop every in-process invoice snapshot after a confirmed mutation."""
        key = str(invoice_id or "").strip()
        if key:
            self.invalidate_invoice_detail_cache(key)
        self.invalidate_invoice_batch_cache()

    def _put_invoice_work_context_cache(
        self,
        invoice_id: str,
        value: InvoiceWorkContext,
    ) -> None:
        with self._invoice_snapshot_lock:
            self._drop_invoice_work_context_cache(invoice_id)
            self._invoice_work_context_cache[invoice_id] = value
            self._invoice_work_context_cache_updated_at[invoice_id] = time.monotonic()
            while len(self._invoice_work_context_cache) > _INVOICE_CONTEXT_CACHE_MAX_ENTRIES:
                expired_id, _ = self._invoice_work_context_cache.popitem(last=False)
                self._invoice_work_context_cache_updated_at.pop(expired_id, None)

    def _drop_invoice_work_context_cache(self, invoice_id: str) -> None:
        with self._invoice_snapshot_lock:
            self._invoice_work_context_cache.pop(invoice_id, None)
            self._invoice_work_context_cache_updated_at.pop(invoice_id, None)

    def _get_invoice_pdf_bytes(
        self,
        invoice_id: str,
        *,
        expected_invoice_number: str = "",
        source_updated_at: str = "",
    ) -> bytes:
        cache_key = str(invoice_id)
        expected_revision = str(source_updated_at or "").strip()
        generation = self._current_invoice_snapshot_generation()
        with self._invoice_snapshot_lock:
            cached = self._invoice_pdf_cache.get(cache_key)
            if cached:
                cached_revision = self._invoice_pdf_cache_revisions.get(cache_key, "")
                revision_matches = cached_revision == expected_revision
                sanity_issue = self._invoice_pdf_sanity_issue(
                    cached,
                    expected_invoice_number=expected_invoice_number,
                )
                if revision_matches and not sanity_issue:
                    self._invoice_pdf_cache.move_to_end(cache_key)
                    return cached
                if not revision_matches:
                    logger.debug(
                        "Invoice %s PDF cache revision changed; fetching current document",
                        invoice_id,
                    )
                if sanity_issue:
                    logger.debug("Invoice %s PDF cache rejected: %s", invoice_id, sanity_issue)
                self._drop_invoice_pdf_cache_entry(cache_key)
        extractor = getattr(self._invoices, "extract_pdf_from_payload", None)
        last_exc: Exception | None = None
        for attempt, delay in enumerate((0.0, 0.5, 1.0, 2.0, 4.0), start=1):
            if delay:
                time.sleep(delay)
            try:
                render_payload = self._invoices.render_invoice_pdf(invoice_id)
                if callable(extractor):
                    rendered_pdf_result = extractor(render_payload)
                    rendered_pdf = (
                        bytes(rendered_pdf_result)
                        if isinstance(rendered_pdf_result, (bytes, bytearray))
                        else b""
                    )
                    if rendered_pdf:
                        sanity_issue = self._invoice_pdf_sanity_issue(
                            rendered_pdf,
                            expected_invoice_number=expected_invoice_number,
                        )
                        if sanity_issue:
                            logger.info(
                                "Invoice %s renderPdf ignored: %s", invoice_id, sanity_issue
                            )
                        else:
                            with self._invoice_snapshot_lock:
                                if generation == self._invoice_snapshot_generation:
                                    self._cache_invoice_pdf(
                                        cache_key,
                                        rendered_pdf,
                                        source_updated_at=expected_revision,
                                    )
                            return rendered_pdf
                pdf_bytes = self._invoices.get_invoice_pdf(invoice_id)
                if pdf_bytes:
                    sanity_issue = self._invoice_pdf_sanity_issue(
                        pdf_bytes,
                        expected_invoice_number=expected_invoice_number,
                    )
                    if sanity_issue:
                        raise ValueError(f"sevDesk PDF unplausibel: {sanity_issue}")
                    with self._invoice_snapshot_lock:
                        if generation == self._invoice_snapshot_generation:
                            self._cache_invoice_pdf(
                                cache_key,
                                pdf_bytes,
                                source_updated_at=expected_revision,
                            )
                    return pdf_bytes
            except Exception as exc:  # noqa: BLE001 - retry transient sevDesk render/getPdf states.
                last_exc = exc
                logger.info("Invoice %s PDF attempt %s failed: %s", invoice_id, attempt, exc)
        raise RuntimeError("PDF nicht verfügbar") from last_exc

    def _cache_invoice_pdf(
        self,
        invoice_id: str,
        pdf_bytes: bytes,
        *,
        source_updated_at: str = "",
    ) -> None:
        with self._invoice_snapshot_lock:
            previous = self._invoice_pdf_cache.pop(invoice_id, None)
            self._invoice_pdf_cache_revisions.pop(invoice_id, None)
            if previous is not None:
                self._invoice_pdf_cache_bytes -= len(previous)
            if len(pdf_bytes) > _INVOICE_PDF_CACHE_MAX_BYTES:
                return
            self._invoice_pdf_cache[invoice_id] = pdf_bytes
            self._invoice_pdf_cache_revisions[invoice_id] = str(source_updated_at or "").strip()
            self._invoice_pdf_cache_bytes += len(pdf_bytes)
            while self._invoice_pdf_cache_bytes > _INVOICE_PDF_CACHE_MAX_BYTES:
                _old_id, old_pdf = self._invoice_pdf_cache.popitem(last=False)
                self._invoice_pdf_cache_revisions.pop(_old_id, None)
                self._invoice_pdf_cache_bytes -= len(old_pdf)

    def _drop_invoice_pdf_cache_entry(self, invoice_id: str) -> None:
        with self._invoice_snapshot_lock:
            previous = self._invoice_pdf_cache.pop(invoice_id, None)
            self._invoice_pdf_cache_revisions.pop(invoice_id, None)
            if previous is not None:
                self._invoice_pdf_cache_bytes = max(
                    0,
                    self._invoice_pdf_cache_bytes - len(previous),
                )

    @staticmethod
    def _invoice_pdf_sanity_issue(
        pdf_bytes: bytes,
        *,
        expected_invoice_number: str = "",
    ) -> str:
        if fitz is None or not pdf_bytes:
            return ""
        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        except Exception as exc:  # noqa: BLE001
            logger.debug("Invoice PDF sanity skipped: PDF could not be opened (%s)", exc)
            return ""
        try:
            if len(doc) < 1:
                return "keine PDF-Seiten"
            page = doc[0]
            width = float(page.rect.width)
            height = float(page.rect.height)
            if width > height:
                return f"erste Seite ist Querformat ({width:.0f}x{height:.0f} pt)"
            expected = str(expected_invoice_number or "").strip()
            if expected:
                text = page.get_text("text") or ""
                if expected not in text:
                    return f"Rechnungsnummer {expected} fehlt im PDF-Text"
        except Exception as exc:  # noqa: BLE001
            return f"PDF-Pruefung fehlgeschlagen ({exc})"
        finally:
            doc.close()
        return ""

    def _load_fulfillment_flags_map(self) -> dict[str, FulfillmentFlags]:
        if self._settings_repo is None:
            return {}
        raw = self._settings_repo.get_value_json(_FULFILLMENT_STATUS_KEY)
        return self._parse_fulfillment_flags_map(raw)

    @staticmethod
    def _parse_fulfillment_flags_map(raw: str | None) -> dict[str, FulfillmentFlags]:
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if not isinstance(data, dict):
            return {}
        out: dict[str, FulfillmentFlags] = {}
        for key, payload in data.items():
            if not isinstance(key, str) or not key.strip():
                continue
            out[key] = FulfillmentFlags.from_payload(payload)
        return out

    def _rows_with_fulfillment(
        self,
        summaries: list[InvoiceSummary],
        rows: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        row_list = rows if rows is not None else [s.as_table_row() for s in summaries]
        if self._settings_repo is None:
            states, start_holds = {}, {}
        else:
            read_many = getattr(self._settings_repo, "get_values_json", None)
            if callable(read_many):
                settings = read_many([_FULFILLMENT_STATUS_KEY, START_HOLDS_KEY])
                states = self._parse_fulfillment_flags_map(settings.get(_FULFILLMENT_STATUS_KEY))
                start_holds = self._parse_start_holds(settings.get(START_HOLDS_KEY))
            else:
                # Keep compatibility with lightweight repository fakes used by older callers.
                states = self._load_fulfillment_flags_map()
                start_holds = self.list_start_holds()
        cases = self.prepayment.store.snapshot()["cases"] if self.prepayment else {}
        for summary, row in zip(summaries, row_list):
            flags = states.get(summary.id)
            if flags is None:
                flags = FulfillmentFlags(
                    product_ready=bool(summary.order_reference.strip()),
                    payment_applicable=bool(summary.order_reference.strip()),
                    product_applicable=bool(summary.order_reference.strip()),
                    wix_applicable=bool(summary.order_reference.strip()),
                    mail_applicable=True,
                )
            row["FULFILLMENT"] = ""
            row["__fulfillment__"] = {**flags.as_row_payload(), "state_recorded": summary.id in states}
            tooltip = "Label | Rechnung | Produkt | Mail | Wix | Zahlung"
            if not flags.product_applicable:
                tooltip += "\nProdukt: nicht anwendbar"
            if not flags.wix_applicable:
                tooltip += "\nWix: nicht anwendbar"
            if not flags.payment_applicable:
                tooltip += "\nZahlung: nicht anwendbar"
            if flags.payment_warning.strip() and not flags.payment_booked:
                tooltip += f"\n\nZahlung: {flags.payment_warning.strip()}"
            row["__tooltip__FULFILLMENT"] = tooltip
            row["__align__FULFILLMENT"] = "center"
            hold = start_holds.get(str(summary.id))
            selectable = int(summary.status_code or 0) == 100 or hold is not None
            row["START"] = ""
            row["__start_selectable__"] = selectable
            row["__start_checked__"] = selectable and hold is None
            row["__start_due__"] = bool(hold and hold.review_due)
            if hold is not None:
                reminder = (
                    f" · Wiedervorlage {'fällig: ' if hold.review_due else ''}{hold.review_on}"
                    if hold.review_on else ""
                )
                detail = f"\n{hold.note}" if hold.note else ""
                row["__tooltip__START"] = f"Zurückgestellt: {hold.reason_label}{reminder}{detail}"
            elif selectable:
                row["__tooltip__START"] = "Für START freigegeben"
            case = cases.get(summary.id)
            if case and case["state"] not in {"COMPLETED", "CANCELLED"}:
                ready = case["state"] in {"PAID_READY", "FULFILLING"}
                row["__prepayment__"] = case["state"]
                row["sevDesk"] = ("\u2713 " if ready else "\u231b ") + str(row["sevDesk"])
                row["__fg__sevDesk"] = "#16a34a" if ready else ("#dc2626" if case["due_date"] < vienna_today().isoformat() else "#d97706")
                row["__tooltip__sevDesk"] = f"Vorkasse: {'zur Abwicklung bereit' if ready else 'wartet auf Zahlung'} | {case['amount']} {case['currency']} | fällig {case['due_date']}"
                row["__start_selectable__"] = False
                row["__start_checked__"] = False
        return row_list

    def get_cached_invoice_list_hints(self, reference: str) -> InvoiceListHintFlags | None:
        ref = str(reference or "").strip()
        if not ref:
            return None
        return self._wix_hint_cache.get(ref)

    def resolve_invoice_list_hints(self, reference: str) -> InvoiceListHintFlags:
        ref = str(reference or "").strip()
        if not ref:
            return InvoiceListHintFlags()
        cached = self._wix_hint_cache.get(ref)
        if cached is not None:
            return cached
        empty = InvoiceListHintFlags()
        if self._wix_orders is None or not self._wix_orders.has_credentials():
            self._wix_hint_cache[ref] = empty
            return empty
        try:
            order = self._wix_orders.resolve_order(ref)
        except Exception as exc:
            logger.warning("Invoice hints: Wix resolve failed ref=%s: %s", ref, exc)
            return empty
        if not order:
            logger.info("Invoice hints: no Wix order found for ref=%s", ref)
            self._wix_hint_cache[ref] = empty
            return empty
        flags = self._build_invoice_list_hints_from_order(order)
        self._wix_hint_cache[ref] = flags
        return flags

    def count_invoices(self, *, status: int | None = None, batch_size: int = 200) -> int:
        """Count invoices by paging through API results to avoid hard caps in UI badges."""
        safe_batch = max(10, int(batch_size))
        offset = 0
        total = 0
        while True:
            rows = self._invoices.list_invoice_summaries(
                limit=safe_batch,
                offset=offset,
                status=status,
            )
            count = len(rows)
            total += count
            if count < safe_batch:
                break
            offset += safe_batch
        return total

    @staticmethod
    def _normalize_country_key(value: object) -> str:
        text = str(value or "").strip().lower()
        replacements = {
            "ä": "ae",
            "ö": "oe",
            "ü": "ue",
            "ß": "ss",
        }
        for src, dest in replacements.items():
            text = text.replace(src, dest)
        return " ".join(text.split())

    @classmethod
    def _normalize_address_line(cls, value: object) -> str:
        text = cls._normalize_country_key(value)
        text = re.sub(r"[|,;]", " ", text)
        return " ".join(text.split())

    def _load_allowed_country_keys(self) -> set[str]:
        defaults = {
            self._normalize_country_key(item)
            for item in _DEFAULT_ALLOWED_COUNTRIES
            if str(item).strip()
        }
        if self._settings_repo is None:
            return defaults
        raw = self._settings_repo.get_value_json(_ALLOWED_COUNTRIES_KEY)
        if not raw:
            return defaults
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return defaults
        if not isinstance(data, list):
            return defaults
        parsed = {self._normalize_country_key(item) for item in data if str(item).strip()}
        return parsed or defaults

    def _build_invoice_list_hints_from_order(self, order: dict[str, Any]) -> InvoiceListHintFlags:
        note = str(order.get("buyerNote") or order.get("buyerNotes") or "").strip()
        billing_lines = (
            tuple(self._wix_orders.billing_address_lines_from_order(order))
            if self._wix_orders
            else ()
        )
        shipping_lines = (
            tuple(self._wix_orders.shipping_address_lines_from_order(order))
            if self._wix_orders
            else ()
        )
        address_mismatch = bool(
            billing_lines
            and shipping_lines
            and self._addresses_differ(billing_lines, shipping_lines)
        )
        shipping_country = shipping_lines[-1] if shipping_lines else ""
        country_invalid = bool(shipping_country) and not self._country_allowed(shipping_country)
        unreleased_sku = self._order_has_flagged_sku(order)
        return InvoiceListHintFlags(
            buyer_note=note,
            address_mismatch=address_mismatch,
            unreleased_sku=unreleased_sku,
            country_invalid=country_invalid,
            country_label=shipping_country,
            billing_lines=billing_lines,
            shipping_lines=shipping_lines,
        )

    def _country_allowed(self, country_label: str) -> bool:
        normalized = self._normalize_country_key(country_label)
        if not normalized:
            return True
        return normalized in self._load_allowed_country_keys()

    def _addresses_differ(
        self, left: tuple[str, ...] | list[str], right: tuple[str, ...] | list[str]
    ) -> bool:
        def normalize(lines: tuple[str, ...] | list[str]) -> list[str]:
            normalized: list[str] = []
            for line in lines:
                text = self._normalize_address_line(line)
                if text:
                    normalized.append(text)
            return normalized

        left_norm = normalize(left)
        right_norm = normalize(right)
        if not left_norm and not right_norm:
            return False
        if left_norm == right_norm:
            return False
        return " ".join(left_norm) != " ".join(right_norm)

    def _order_has_flagged_sku(self, order: dict[str, Any]) -> bool:
        exact, prefixes, suffixes = self._load_sku_flags()
        raw_items = _list_or_empty(order.get("lineItems"))
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                continue
            sku = self._line_item_sku(raw_item)
            if self._sku_matches_flags(sku, exact=exact, prefixes=prefixes, suffixes=suffixes):
                return True
        return False

    def is_flagged_sku(self, sku: str) -> bool:
        normalized = str(sku or "").strip().upper()
        if not normalized:
            return False
        exact, prefixes, suffixes = self._load_sku_flags()
        return self._sku_matches_flags(
            normalized, exact=exact, prefixes=prefixes, suffixes=suffixes
        )

    @staticmethod
    def _sku_matches_flags(
        sku: str,
        *,
        exact: set[str],
        prefixes: tuple[str, ...],
        suffixes: tuple[str, ...],
    ) -> bool:
        normalized = str(sku or "").strip().upper()
        if not normalized:
            return False
        return (
            normalized in exact
            or any(normalized.startswith(prefix) for prefix in prefixes)
            or any(normalized.endswith(suffix) for suffix in suffixes)
        )

    @staticmethod
    def _line_item_sku(raw_item: dict[str, Any]) -> str:
        physical = _dict_or_empty(raw_item.get("physicalProperties"))
        sku = str(physical.get("sku") or "").strip().upper()
        if sku:
            return sku
        catalog = _dict_or_empty(raw_item.get("catalogReference"))
        options = _dict_or_empty(catalog.get("catalogItemOptions"))
        return str(options.get("sku") or "").strip().upper()

    def _load_sensitive_country_codes(self) -> set[str]:
        if self._settings_repo is None:
            return set(DEFAULT_SENSITIVE_COUNTRY_CODES)
        raw = self._settings_repo.get_value_json(_SENSITIVE_COUNTRIES_KEY)
        if not raw:
            return set(DEFAULT_SENSITIVE_COUNTRY_CODES)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return set(DEFAULT_SENSITIVE_COUNTRY_CODES)
        if not isinstance(data, list):
            return set(DEFAULT_SENSITIVE_COUNTRY_CODES)
        parsed = {str(item).strip().upper() for item in data if str(item).strip()}
        return parsed or set(DEFAULT_SENSITIVE_COUNTRY_CODES)

    def _apply_sensitive_country_flags(self, summaries: list[InvoiceSummary]) -> None:
        sensitive_codes = self._load_sensitive_country_codes()
        for summary in summaries:
            code = summary.address_country_code.strip().upper()
            delivery_code = summary.delivery_country_code.strip().upper()
            summary.is_sensitive_country = (
                code in sensitive_codes or delivery_code in sensitive_codes
            )

    def _load_sku_flags(self) -> tuple[set[str], tuple[str, ...], tuple[str, ...]]:
        if self._settings_repo is None:
            return self._default_sku_flags()
        if self._sku_flags_cache is not None and time.monotonic() < self._sku_flags_retry_after:
            return self._sku_flags_cache
        try:
            raw = self._settings_repo.get_value_json(_SKU_FLAGS_KEY)
        except Exception as exc:  # noqa: BLE001 - settings storage is optional for this hint.
            fallback = self._sku_flags_cache or self._default_sku_flags()
            self._sku_flags_cache = fallback
            self._sku_flags_retry_after = time.monotonic() + _SKU_FLAGS_RETRY_DELAY_SECONDS
            logger.warning(
                "SKU flags unavailable from settings; using cached/default flags: %s", exc
            )
            return fallback
        self._sku_flags_retry_after = 0.0
        if not raw:
            flags = self._default_sku_flags()
            self._sku_flags_cache = flags
            return flags
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            flags = self._default_sku_flags()
            self._sku_flags_cache = flags
            return flags
        if not isinstance(data, dict):
            flags = self._default_sku_flags()
            self._sku_flags_cache = flags
            return flags

        exact_raw = data.get("exact")
        prefixes_raw = data.get("prefixes")
        suffixes_raw = data.get("suffixes", _DEFAULT_SKU_FLAGS["suffixes"])
        if not isinstance(exact_raw, list) or not isinstance(prefixes_raw, list):
            flags = self._default_sku_flags()
            self._sku_flags_cache = flags
            return flags
        if not isinstance(suffixes_raw, list):
            suffixes_raw = _DEFAULT_SKU_FLAGS["suffixes"]

        exact = {str(item).strip().upper() for item in exact_raw if str(item).strip()}
        prefixes = tuple(str(item).strip().upper() for item in prefixes_raw if str(item).strip())
        suffixes = tuple(str(item).strip().upper() for item in suffixes_raw if str(item).strip())
        if not exact and not prefixes and not suffixes:
            flags = self._default_sku_flags()
            self._sku_flags_cache = flags
            return flags
        flags = (exact, prefixes, suffixes)
        self._sku_flags_cache = flags
        return flags

    def _default_sku_flags(self) -> tuple[set[str], tuple[str, ...], tuple[str, ...]]:
        exact = {str(item).strip().upper() for item in _DEFAULT_SKU_FLAGS["exact"]}
        prefixes = tuple(str(item).strip().upper() for item in _DEFAULT_SKU_FLAGS["prefixes"])
        suffixes = tuple(str(item).strip().upper() for item in _DEFAULT_SKU_FLAGS["suffixes"])
        return exact, prefixes, suffixes

    def _apply_unreleased_sku_flags(self, summaries: list[InvoiceSummary]) -> None:
        exact, prefixes, suffixes = self._load_sku_flags()
        for summary in summaries:
            hay = " ".join(
                [
                    summary.order_reference,
                    summary.sevdesk_reference,
                    summary.buyer_note,
                    summary.invoice_number,
                ]
            )
            tokens = {match.group(0).upper() for match in _SKU_TOKEN_RE.finditer(hay)}
            summary.has_unreleased_sku = any(
                self._sku_matches_flags(token, exact=exact, prefixes=prefixes, suffixes=suffixes)
                for token in tokens
            )
