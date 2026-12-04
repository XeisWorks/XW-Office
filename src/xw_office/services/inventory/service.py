"""Inventory and print-plan coordination for START preflight."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

from xw_office.core.config import AppConfig
from xw_office.core.shared_paths import resolve_shared_path
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.printing.planned_pdf_printer import print_pdf_by_plan
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.invoice_processing.buyer_notes import BuyerNoteCase
from xw_office.services.sevdesk.invoice_client import InvoiceSummary

try:
    import fitz  # type: ignore[import-untyped]
except Exception:  # pragma: no cover - optional at import time
    fitz = None

logger = logging.getLogger(__name__)

_STOCK_KEY = "inventory.stock_levels"
_INVOICE_CONSUMPTION_KEY = "inventory.invoice_consumption.v1"
_REQUIREMENTS_KEY = "daily_business.pending_requirements"
_PRODUCTS_KEY = "inventory.products"
_PRINT_PLANS_KEY = "inventory.print_plans"
_LEGACY_PRINT_PROFILE_MAP = {
    "noten_a4_simplex": "noten_simplex",
    "noten_a4_duplex": "noten_duplex",
    "canon_brochure_mono": "brochure_mono",
    "canon_brochure_duo": "brochure_duo",
}


class InventoryShadowMirror(Protocol):
    """Narrow adapter boundary; legacy inventory remains usable without Product Hub."""

    def mirror_absolute_stock(
        self, *, sku: str, new_stock: int, source: str, external_reference: str = ""
    ) -> object: ...

    def mirror_stock_movement(
        self,
        *,
        sku: str,
        delta: int,
        reason: str,
        source: str,
        external_reference: str = "",
        idempotency_key: str = "",
    ) -> object: ...


class InventoryMasterStore(InventoryShadowMirror, Protocol):
    """Canonical Product-Hub adapter used after the guarded master cutover."""

    def load_stock_levels(self) -> dict[str, int]: ...


@dataclass(frozen=True)
class StartDecision:
    """Single SKU decision for START preflight."""

    sku: str
    required_qty: int
    on_hand_qty: int
    missing_qty: int
    final_print_qty: int
    will_print: bool


@dataclass(frozen=True)
class StartPreflight:
    """Preflight result for START dialog and orchestration."""

    open_invoice_count: int
    decisions: list[StartDecision]
    missing_position_data: bool
    b2b_holds: list[dict[str, str]] = field(default_factory=list)
    buyer_note_cases: list[BuyerNoteCase] = field(default_factory=list)
    invoice_requirements: dict[str, dict[str, int]] = field(default_factory=dict)
    order_mail_scope: tuple[InvoiceSummary, ...] | None = None
    order_mail_resume_scope: tuple[InvoiceSummary, ...] | None = None
    order_mail_scan_failed: bool = False
    prepayment_cases: list[dict[str, Any]] = field(default_factory=list)
    prepayment_candidates: list[dict[str, Any]] = field(default_factory=list)
    prepayment_error: str = ""


class StartMode(str, Enum):
    """Execution mode selected in START dialog."""

    INVOICES_ONLY = "invoices"
    INVOICES_AND_PRINT = "full"
    PRINT_ONLY = "print"


@dataclass(frozen=True)
class StartExecutionReport:
    """Result payload for START execution after dialog confirmation."""

    mode: StartMode
    open_invoice_count: int
    decisions_count: int
    printed_skus: list[str]
    consumed_skus: list[str]
    stock_updated: bool
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReprintDecision:
    """Single SKU decision for REPRINTS (print-only, no consumption)."""

    sku: str
    on_hand_qty: int
    min_stock_target: int
    reprint_batch_qty: int
    will_print: bool
    final_print_qty: int


@dataclass(frozen=True)
class ReprintPreflight:
    """Preflight result for REPRINTS dialog (restock decision)."""

    decisions: list[ReprintDecision]
    missing_position_data: bool


@dataclass(frozen=True)
class ReprintExecutionReport:
    """Result payload for REPRINTS execution (stock auffülling only)."""

    decisions_count: int
    printed_skus: list[str]
    stock_updated: bool
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ProductRow:
    """Single product row for UI tables."""

    sku: str
    name: str
    category: str
    on_hand: int
    price_eur: str
    wix_id: str
    sevdesk_id: str
    brand_name: str = ""
    brand_id: str = ""
    print_file_path: str = ""
    print_profile_id: str = ""
    print_plan: list[dict[str, str]] | None = None
    title_print_configs: dict[str, dict[str, object]] | None = None


@dataclass(frozen=True)
class LegacyPrintImportReport:
    source_path: str
    records_seen: int
    products_updated: int
    title_configs_imported: int
    missing_files: list[str]
    unknown_profiles: list[str]


@dataclass(frozen=True)
class StockCorrectionResult:
    """Confirmed manual stock correction, retained for UI feedback and audit context."""

    sku: str
    reason: str
    previous_stock: int
    new_stock: int
    delta: int
    reference: str


class InventoryService:
    """Stock levels and print buffer rules for daily START workflow."""

    def __init__(
        self,
        config: AppConfig,
        settings_repo: SettingKvRepository | None = None,
        print_queue: PrintQueueService | None = None,
        shadow_mirror: InventoryShadowMirror | None = None,
        master_store: InventoryMasterStore | None = None,
        master_enabled: bool = False,
    ) -> None:
        self._config = config
        self._settings_repo = settings_repo
        self._print_queue = print_queue
        self._shadow_mirror = shadow_mirror
        self._master_store = master_store
        self._master_enabled = bool(master_enabled)

    @property
    def master_enabled(self) -> bool:
        """Whether stock movements must be written to the Product Hub ledger."""
        return self._master_enabled

    def load_stock_levels(self) -> dict[str, int]:
        """Return stock levels by SKU (from DB setting if available)."""
        if self._master_enabled and self._master_store is not None:
            return self._master_store.load_stock_levels()
        if self._settings_repo is None:
            return {}
        raw = self._settings_repo.get_value_json(_STOCK_KEY)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in %s", _STOCK_KEY)
            return {}
        if not isinstance(data, dict):
            return {}
        result: dict[str, int] = {}
        for key, value in data.items():
            if not isinstance(key, str):
                continue
            try:
                result[key] = max(0, int(value))
            except (TypeError, ValueError):
                continue
        return result

    def load_pending_requirements(self) -> dict[str, int]:
        """Return required print quantities by SKU for current queue."""
        if self._settings_repo is None:
            return {}
        raw = self._settings_repo.get_value_json(_REQUIREMENTS_KEY)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in %s", _REQUIREMENTS_KEY)
            return {}
        if not isinstance(data, dict):
            return {}
        result: dict[str, int] = {}
        for key, value in data.items():
            if not isinstance(key, str):
                continue
            try:
                qty = int(value)
            except (TypeError, ValueError):
                continue
            if qty > 0:
                result[key] = qty
        return result

    def build_start_preflight(
        self,
        open_invoice_count: int,
        *,
        requirements: dict[str, int] | None = None,
    ) -> StartPreflight:
        """Create decision list: print only when stock is below required quantity."""
        if requirements is None:
            requirements = self.load_pending_requirements()
        if not requirements:
            return StartPreflight(
                open_invoice_count=max(0, int(open_invoice_count)),
                decisions=[],
                missing_position_data=True,
            )

        stock_levels = self.load_stock_levels()
        buffer_qty = max(0, int(self._config.printing.buffer_quantity))
        decisions: list[StartDecision] = []

        for sku in sorted(requirements):
            required = max(0, int(requirements.get(sku, 0)))
            on_hand = max(0, int(stock_levels.get(sku, 0)))
            missing = max(0, required - on_hand)
            will_print = missing > 0
            final_print_qty = missing + buffer_qty if will_print else 0
            decisions.append(
                StartDecision(
                    sku=sku,
                    required_qty=required,
                    on_hand_qty=on_hand,
                    missing_qty=missing,
                    final_print_qty=final_print_qty,
                    will_print=will_print,
                )
            )

        return StartPreflight(
            open_invoice_count=max(0, int(open_invoice_count)),
            decisions=decisions,
            missing_position_data=False,
        )

    def build_reprint_preflight(
        self,
        requirements: dict[str, int] | None = None,
    ) -> ReprintPreflight:
        """Build preflight for REPRINTS (restock without invoice consumption).

        If *requirements* is None, uses load_pending_requirements().
        Returns decisions for products that need restocking (on_hand <= min_stock_target).
        """
        if requirements is None:
            requirements = self.load_pending_requirements()
        if not requirements:
            return ReprintPreflight(decisions=[], missing_position_data=True)

        stock_levels = self.load_stock_levels()
        buffer_qty = max(0, int(self._config.printing.buffer_quantity))
        decisions: list[ReprintDecision] = []

        for sku in sorted(requirements):
            on_hand = max(0, int(stock_levels.get(sku, 0)))
            # For reprints, use simple heuristic: restock if on_hand is low
            min_target = 5  # Default minimum stock target
            reprint_batch = buffer_qty
            will_print = on_hand <= min_target
            final_print_qty = reprint_batch if will_print else 0
            decisions.append(
                ReprintDecision(
                    sku=sku,
                    on_hand_qty=on_hand,
                    min_stock_target=min_target,
                    reprint_batch_qty=reprint_batch,
                    will_print=will_print,
                    final_print_qty=final_print_qty,
                )
            )

        return ReprintPreflight(
            decisions=decisions,
            missing_position_data=False,
        )

    def execute_reprint_workflow(
        self,
        preflight: ReprintPreflight,
    ) -> ReprintExecutionReport:
        """Execute REPRINTS: only print, only auffüllen (no invoice consumption).

        Returns a report with printed SKUs and updated stock levels.
        """
        if preflight.missing_position_data or not preflight.decisions:
            return ReprintExecutionReport(
                decisions_count=len(preflight.decisions),
                printed_skus=[],
                stock_updated=False,
            )

        stock_levels = self.load_stock_levels()
        printed_skus: list[str] = []
        warnings: list[str] = []

        for decision in preflight.decisions:
            if not decision.will_print:
                continue
            printed = self._print_decision_product(decision.sku, decision.final_print_qty, warnings)
            if not printed:
                continue
            current = max(0, int(stock_levels.get(decision.sku, decision.on_hand_qty)))
            produced = max(0, int(decision.final_print_qty))
            final_stock = current + produced
            stock_levels[decision.sku] = final_stock
            printed_skus.append(decision.sku)

        self._save_stock_levels(stock_levels)
        for decision in preflight.decisions:
            if decision.sku in printed_skus:
                current = max(0, int(decision.on_hand_qty))
                produced = max(0, int(decision.final_print_qty))
                self._record_stock_movement(
                    sku=decision.sku,
                    delta=produced,
                    reason="print_run",
                    source="legacy_inventory.execute_reprint_workflow",
                    idempotency_key=f"reprint:{decision.sku}:{current}:{produced}",
                )
        return ReprintExecutionReport(
            decisions_count=len(preflight.decisions),
            printed_skus=printed_skus,
            stock_updated=True,
            warnings=warnings,
        )

    def execute_start_workflow(
        self,
        preflight: StartPreflight,
        mode: StartMode,
        *,
        print_products: bool = True,
        mirror_sales_to_hub: bool = True,
    ) -> StartExecutionReport:
        """Execute START side effects for the selected *mode*.

        In ``INVOICES_AND_PRINT`` mode this updates inventory.stock_levels with
        post-run amounts (required quantities consumed, shortage printed with
        configured buffer). In ``PRINT_ONLY`` mode it only applies print production
        to stock levels (no invoice consumption).
        """
        if mode == StartMode.INVOICES_ONLY:
            return StartExecutionReport(
                mode=mode,
                open_invoice_count=preflight.open_invoice_count,
                decisions_count=len(preflight.decisions),
                printed_skus=[],
                consumed_skus=[],
                stock_updated=False,
            )

        if preflight.missing_position_data or not preflight.decisions:
            return StartExecutionReport(
                mode=mode,
                open_invoice_count=preflight.open_invoice_count,
                decisions_count=len(preflight.decisions),
                printed_skus=[],
                consumed_skus=[],
                stock_updated=False,
            )

        stock_levels = self.load_stock_levels()
        printed_skus: list[str] = []
        consumed_skus: list[str] = []
        warnings: list[str] = []
        shadow_movements: list[tuple[str, int, str, str]] = []

        for decision in preflight.decisions:
            current = max(0, int(stock_levels.get(decision.sku, decision.on_hand_qty)))
            produced = 0
            if decision.will_print and print_products:
                requested_production = max(0, int(decision.final_print_qty))
                if self._print_decision_product(decision.sku, requested_production, warnings):
                    produced = requested_production
            consumed = 0
            if mode == StartMode.INVOICES_AND_PRINT:
                consumed = max(0, int(decision.required_qty))
            final_stock = max(0, current + produced - consumed)
            stock_levels[decision.sku] = final_stock

            if produced > 0:
                printed_skus.append(decision.sku)
                shadow_movements.append(
                    (
                        decision.sku,
                        produced,
                        "print_run",
                        f"start-print:{decision.sku}:{current}:{produced}",
                    )
                )
            if consumed > 0:
                consumed_skus.append(decision.sku)
                if mirror_sales_to_hub:
                    shadow_movements.append(
                        (
                            decision.sku,
                            -consumed,
                            "sale",
                            f"start-sale:{decision.sku}:{current}:{produced}:{consumed}",
                        )
                    )

        self._save_stock_levels(stock_levels)
        for sku, delta, reason, idempotency_key in shadow_movements:
            self._record_stock_movement(
                sku=sku,
                delta=delta,
                reason=reason,
                source="legacy_inventory.execute_start_workflow",
                idempotency_key=idempotency_key,
            )
        return StartExecutionReport(
            mode=mode,
            open_invoice_count=preflight.open_invoice_count,
            decisions_count=len(preflight.decisions),
            printed_skus=printed_skus,
            consumed_skus=consumed_skus,
            stock_updated=True,
            warnings=warnings,
        )

    def execute_start_invoice_consumption(
        self,
        requirements_by_invoice: dict[str, dict[str, int]],
        finalized_invoice_ids: list[str],
        *,
        mirror_sales_to_hub: bool = True,
    ) -> StartExecutionReport:
        """Consume legacy stock once for each invoice confirmed as finalized.

        The stock snapshot, product rows and per-invoice journal are committed
        together. Replays also retry the deterministic Hub mirror key so a process
        interruption after the legacy commit can repair a missed shadow movement.
        """
        if self._master_enabled and self._master_store is not None:
            return self._execute_master_invoice_consumption(
                requirements_by_invoice,
                finalized_invoice_ids,
            )
        if self._settings_repo is None:
            raise RuntimeError("START-Bestand kann ohne gemeinsamen Settings-Speicher nicht gebucht werden")
        mutate_many = getattr(self._settings_repo, "mutate_values_json", None)
        if not callable(mutate_many):
            raise RuntimeError("Transaktionaler Settings-Speicher fuer START-Buchungen fehlt")

        invoice_ids = sorted({str(value or "").strip() for value in finalized_invoice_ids if str(value or "").strip()})
        requested = {
            invoice_id: {
                str(sku or "").strip().upper(): max(0, int(quantity))
                for sku, quantity in requirements_by_invoice.get(invoice_id, {}).items()
                if str(sku or "").strip() and int(quantity) > 0
            }
            for invoice_id in invoice_ids
        }
        requested = {invoice_id: values for invoice_id, values in requested.items() if values}
        journal_key = _INVOICE_CONSUMPTION_KEY
        new_movements: list[tuple[str, str, int]] = []
        already_booked: set[str] = set()

        def parse_object(raw: str | None, key: str) -> dict[str, object]:
            try:
                value = json.loads(raw) if raw else {}
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Ungueltiges JSON in {key}; START-Buchung gesperrt") from exc
            if not isinstance(value, dict):
                raise RuntimeError(f"Ungueltiges Format in {key}; START-Buchung gesperrt")
            return value

        def mutate_journal(raw: str | None) -> str:
            journal = parse_object(raw, journal_key)
            for invoice_id, quantities in requested.items():
                for sku, quantity in quantities.items():
                    identity = f"{invoice_id}:{sku}"
                    previous = journal.get(identity)
                    if isinstance(previous, dict):
                        raw_quantity = previous.get("quantity") or 0
                        if not isinstance(raw_quantity, (int, float, str)):
                            raise RuntimeError(f"Ungueltige START-Buchungsmenge fuer {identity}")
                        try:
                            previous_quantity = int(raw_quantity)
                        except (TypeError, ValueError, OverflowError) as exc:
                            raise RuntimeError(
                                f"Ungueltige START-Buchungsmenge fuer {identity}"
                            ) from exc
                        if previous_quantity != quantity:
                            raise RuntimeError(
                                f"START-Buchungsmenge fuer {identity} hat sich nach Freigabe geaendert"
                            )
                        already_booked.add(identity)
                        continue
                    journal[identity] = {
                        "invoice_id": invoice_id,
                        "sku": sku,
                        "quantity": quantity,
                    }
                    new_movements.append((invoice_id, sku, quantity))
            return json.dumps(journal, ensure_ascii=False)

        def mutate_stock(raw: str | None) -> str:
            stock = parse_object(raw, _STOCK_KEY)
            for invoice_id, sku, quantity in new_movements:
                raw_current = stock.get(sku) or 0
                if not isinstance(raw_current, (int, float, str)):
                    raise RuntimeError(f"Ungueltiger Lagerbestand fuer {sku}")
                try:
                    current = max(0, int(raw_current))
                except (TypeError, ValueError, OverflowError) as exc:
                    raise RuntimeError(f"Ungueltiger Lagerbestand fuer {sku}") from exc
                if current < quantity:
                    raise RuntimeError(
                        f"START-Bestand fuer {sku} reicht nicht: {current} vorhanden, {quantity} benoetigt"
                    )
                stock[sku] = current - quantity
            return json.dumps(stock, ensure_ascii=False)

        def mutate_products(raw: str | None) -> str:
            try:
                rows = json.loads(raw) if raw else []
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Ungueltiges JSON in {_PRODUCTS_KEY}") from exc
            if not isinstance(rows, list):
                raise RuntimeError(f"Ungueltiges Format in {_PRODUCTS_KEY}")
            deltas: dict[str, int] = {}
            for _invoice_id, sku, quantity in new_movements:
                deltas[sku] = deltas.get(sku, 0) + quantity
            for row in rows:
                if not isinstance(row, dict):
                    continue
                sku = str(row.get("sku") or "").strip().upper()
                if sku not in deltas:
                    continue
                raw_on_hand = row.get("on_hand") or 0
                if not isinstance(raw_on_hand, (int, float, str)):
                    raise RuntimeError(f"Ungueltiger Produktbestand fuer {sku}")
                try:
                    current_on_hand = int(raw_on_hand)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise RuntimeError(f"Ungueltiger Produktbestand fuer {sku}") from exc
                row["on_hand"] = max(0, current_on_hand - deltas[sku])
            return json.dumps(rows, ensure_ascii=False)

        mutate_many(
            {
                journal_key: mutate_journal,
                _STOCK_KEY: mutate_stock,
                _PRODUCTS_KEY: mutate_products,
            }
        )
        if mirror_sales_to_hub:
            for invoice_id, sku, quantity in [
                *new_movements,
                *[
                    (invoice_id, sku, quantity)
                    for invoice_id, quantities in requested.items()
                    for sku, quantity in quantities.items()
                    if f"{invoice_id}:{sku}" in already_booked
                ],
            ]:
                self._mirror_legacy_stock_movement(
                    sku=sku,
                    delta=-quantity,
                    reason="sale",
                    source="legacy_inventory.start_invoice",
                    external_reference=f"invoice:{invoice_id}",
                    idempotency_key=f"start-invoice:{invoice_id}:{sku}",
                )
        consumed_skus = sorted(
            {sku for quantities in requested.values() for sku in quantities}
        )
        return StartExecutionReport(
            mode=StartMode.INVOICES_AND_PRINT,
            open_invoice_count=len(invoice_ids),
            decisions_count=sum(len(items) for items in requested.values()),
            printed_skus=[],
            consumed_skus=consumed_skus,
            stock_updated=bool(new_movements),
        )

    def _execute_master_invoice_consumption(
        self,
        requirements_by_invoice: dict[str, dict[str, int]],
        finalized_invoice_ids: list[str],
    ) -> StartExecutionReport:
        """Book finalized invoice sales directly in the canonical Hub ledger."""
        invoice_ids = sorted(
            {str(value or "").strip() for value in finalized_invoice_ids if str(value or "").strip()}
        )
        consumed_skus: set[str] = set()
        movements = 0
        for invoice_id in invoice_ids:
            quantities = requirements_by_invoice.get(invoice_id, {})
            for raw_sku, raw_quantity in quantities.items():
                sku = str(raw_sku or "").strip().upper()
                quantity = max(0, int(raw_quantity or 0))
                if not sku or quantity <= 0:
                    continue
                self._record_master_stock_movement(
                    sku=sku,
                    delta=-quantity,
                    reason="sale",
                    source="inventory.master.start_invoice",
                    external_reference=f"invoice:{invoice_id}",
                    idempotency_key=f"start-invoice:{invoice_id}:{sku}",
                )
                consumed_skus.add(sku)
                movements += 1
        return StartExecutionReport(
            mode=StartMode.INVOICES_AND_PRINT,
            open_invoice_count=len(invoice_ids),
            decisions_count=sum(
                len(requirements_by_invoice.get(invoice_id, {})) for invoice_id in invoice_ids
            ),
            printed_skus=[],
            consumed_skus=sorted(consumed_skus),
            stock_updated=movements > 0,
        )

    def validate_invoice_stock(self, requirements: dict[str, int]) -> None:
        """Fail before invoice finalization when confirmed stock cannot cover it."""
        stock_levels = self.load_stock_levels()
        for raw_sku, raw_quantity in requirements.items():
            sku = str(raw_sku or "").strip().upper()
            quantity = int(raw_quantity)
            if not sku or quantity <= 0:
                continue
            current = max(0, int(stock_levels.get(sku, 0)))
            if current < quantity:
                raise RuntimeError(
                    f"START-Bestand fuer {sku} reicht nicht: {current} vorhanden, "
                    f"{quantity} benoetigt"
                )

    def _print_decision_product(self, sku: str, qty: int, warnings: list[str]) -> bool:
        """Print one SKU through the new PyMuPDF/QPrinter print-plan path."""
        qty = max(0, int(qty or 0))
        if qty <= 0:
            return False
        product = self._product_row_by_sku(sku)
        if product is None:
            warnings.append(f"{sku}: kein Produktdatensatz fuer Notendruck gefunden")
            return False
        pdf_path = str(product.print_file_path or "").strip()
        if not pdf_path:
            warnings.append(f"{sku}: kein PDF-Pfad fuer Notendruck hinterlegt")
            return False
        if not Path(pdf_path).is_file():
            warnings.append(f"{sku}: PDF-Datei nicht gefunden: {pdf_path}")
            return False
        if not str(product.print_profile_id or "").strip() and not product.print_plan:
            warnings.append(f"{sku}: kein Druckprofil/Druckplan im neuen Modul hinterlegt")
            return False
        page_count = self._pdf_page_count(pdf_path)
        try:
            print_pdf_by_plan(
                pdf_path,
                self._config.printing,
                print_plan=list(product.print_plan or []),
                profile_id=str(product.print_profile_id or "").strip(),
                copies=qty,
                page_count=page_count,
                print_queue=self._print_queue,
                job_kind="product",
                wait=True,
            )
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{sku}: Notendruck fehlgeschlagen: {exc}")
            logger.warning("START product print failed for %s: %s", sku, exc)
            return False
        return True

    def _product_row_by_sku(self, sku: str) -> ProductRow | None:
        wanted = str(sku or "").strip().upper()
        if not wanted:
            return None
        for product in self.list_products():
            if str(product.sku or "").strip().upper() == wanted:
                return product
        return None

    @staticmethod
    def _pdf_page_count(pdf_path: str) -> int | None:
        if fitz is None:
            return None
        doc = None
        try:
            doc = fitz.open(pdf_path)
            return len(doc)
        except Exception:
            return None
        finally:
            try:
                if doc is not None:
                    doc.close()
            except Exception:
                pass

    def _save_stock_levels(self, stock_levels: dict[str, int]) -> None:
        if self._master_enabled and self._master_store is not None:
            # In master mode the Hub ledger is the only stock writer.  Product-row
            # cache updates happen after each confirmed ledger movement.
            return
        if self._settings_repo is None:
            return
        clean: dict[str, int] = {}
        for sku, qty in stock_levels.items():
            if not isinstance(sku, str) or not sku:
                continue
            clean[sku] = max(0, int(qty))
        self._settings_repo.set_value_json(_STOCK_KEY, json.dumps(clean, ensure_ascii=False))

    def describe(self) -> str:
        return (
            "Produkte / Inventar: Bestand, Druckplaene, Wix/sevDesk-Abgleich — "
            "persistiert spaeter in PostgreSQL."
        )

    def list_products(self) -> list[ProductRow]:
        """Return product catalogue rows from DB (``inventory.products`` JSON array).

        Each entry must be a JSON object with optional keys:
        ``sku``, ``name``, ``category``, ``on_hand``, ``price_eur``, ``wix_id``, ``sevdesk_id``.
        Returns an empty list when no DB connection or data is available.
        """
        if self._settings_repo is None:
            return []
        raw = self._settings_repo.get_value_json(_PRODUCTS_KEY)
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in %s", _PRODUCTS_KEY)
            return []
        if not isinstance(data, list):
            return []
        rows: list[ProductRow] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            rows.append(self._product_row_from_payload(item))
        return rows

    @staticmethod
    def _product_row_from_payload(item: dict[str, object]) -> ProductRow:
        raw_on_hand = item.get("on_hand") or 0
        if not isinstance(raw_on_hand, (int, float, str)):
            raw_on_hand = 0
        try:
            on_hand = int(raw_on_hand)
        except (TypeError, ValueError, OverflowError):
            on_hand = 0
        title_configs: dict[str, dict[str, object]] = {}
        raw_title_configs = item.get("title_print_configs")
        if isinstance(raw_title_configs, dict):
            for title, config in raw_title_configs.items():
                if not isinstance(config, dict):
                    continue
                resolved_config = dict(config)
                resolved_config["path"] = resolve_shared_path(str(resolved_config.get("path") or ""))
                title_configs[str(title)] = resolved_config
        raw_plan = item.get("print_plan")
        return ProductRow(
            sku=str(item.get("sku") or ""),
            name=str(item.get("name") or ""),
            category=str(item.get("category") or ""),
            on_hand=on_hand,
            price_eur=str(item.get("price_eur") or ""),
            brand_name=str(item.get("brand_name") or item.get("brand") or ""),
            brand_id=str(item.get("brand_id") or ""),
            wix_id=str(item.get("wix_id") or ""),
            sevdesk_id=str(item.get("sevdesk_id") or ""),
            print_file_path=resolve_shared_path(str(item.get("print_file_path") or "")),
            print_profile_id=str(item.get("print_profile_id") or ""),
            print_plan=[entry for entry in raw_plan if isinstance(entry, dict)] if isinstance(raw_plan, list) else [],
            title_print_configs=title_configs,
        )

    def save_products(self, rows: list[ProductRow]) -> None:
        """Persist ``inventory.products`` rows to settings repository."""
        if self._settings_repo is None:
            return
        payload = [
            {
                "sku": row.sku,
                "name": row.name,
                "category": row.category,
                "on_hand": max(0, int(row.on_hand)),
                "price_eur": row.price_eur,
                "brand_name": str(row.brand_name or "").strip(),
                "brand_id": str(row.brand_id or "").strip(),
                "wix_id": row.wix_id,
                "sevdesk_id": row.sevdesk_id,
                "print_file_path": str(row.print_file_path or "").strip(),
                "print_profile_id": str(row.print_profile_id or "").strip(),
                "print_plan": list(row.print_plan or []),
                "title_print_configs": dict(row.title_print_configs or {}),
            }
            for row in rows
            if row.sku
        ]
        serialized = json.dumps(payload, ensure_ascii=False)
        atomic_mutator = getattr(self._settings_repo, "mutate_value_json", None)
        if callable(atomic_mutator):
            atomic_mutator(_PRODUCTS_KEY, lambda _current: serialized)
        else:
            self._settings_repo.set_value_json(_PRODUCTS_KEY, serialized)

    def update_product_fields(self, updates: dict[str, dict[str, object]]) -> int:
        """Atomically merge selected fields into existing SKUs.

        This is the safe path for bulk edits: it preserves unrelated product
        fields and changes committed concurrently by another workstation.
        """
        if self._settings_repo is None:
            return 0
        clean_updates = {
            str(sku or "").strip().upper(): dict(fields)
            for sku, fields in updates.items()
            if str(sku or "").strip() and isinstance(fields, dict)
        }
        if not clean_updates:
            return 0
        changed = 0

        def mutate(raw: str | None) -> str:
            nonlocal changed
            try:
                payload = json.loads(raw) if raw else []
            except json.JSONDecodeError:
                payload = []
            if not isinstance(payload, list):
                payload = []
            changed = 0
            for item in payload:
                if not isinstance(item, dict):
                    continue
                fields = clean_updates.get(str(item.get("sku") or "").strip().upper())
                if fields is None:
                    continue
                for field_name, value in fields.items():
                    if item.get(field_name) != value:
                        item[field_name] = value
                changed += 1
            return json.dumps(payload, ensure_ascii=False)

        atomic_mutator = getattr(self._settings_repo, "mutate_value_json", None)
        if callable(atomic_mutator):
            atomic_mutator(_PRODUCTS_KEY, mutate)
        else:
            current_raw = self._settings_repo.get_value_json(_PRODUCTS_KEY)
            self._settings_repo.set_value_json(_PRODUCTS_KEY, mutate(current_raw))
        return changed

    def set_product_stock(self, sku: str, new_stock: int) -> None:
        """Mirror an authoritative external stock value into local snapshots."""
        wanted = str(sku or "").strip().upper()
        if not wanted:
            raise RuntimeError("SKU fehlt bei der Bestandsaktualisierung")
        quantity = max(0, int(new_stock))
        if self._master_enabled and self._master_store is not None:
            self._set_master_absolute_stock(wanted, quantity, source="inventory.master.set_product_stock")
            return
        if self.update_product_fields({wanted: {"on_hand": quantity}}) <= 0:
            raise RuntimeError(f"Lokaler Produktdatensatz nicht gefunden: {wanted}")
        if self._settings_repo is None:
            return

        def mutate_stock(raw: str | None) -> str:
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            payload[wanted] = quantity
            return json.dumps(payload, ensure_ascii=False)

        settings_repo = self._settings_repo
        if settings_repo is None:
            raise RuntimeError("Lokaler Einstellungs-Speicher ist nicht verfügbar")
        atomic_mutator = getattr(settings_repo, "mutate_value_json", None)
        if callable(atomic_mutator):
            atomic_mutator(_STOCK_KEY, mutate_stock)
        else:
            current_raw = settings_repo.get_value_json(_STOCK_KEY)
            settings_repo.set_value_json(_STOCK_KEY, mutate_stock(current_raw))
        self._mirror_legacy_stock_update(wanted, quantity)

    def record_print_run(
        self,
        *,
        sku: str,
        qty_printed: int,
        new_stock: int | None = None,
        external_reference: str,
        idempotency_key: str = "",
    ) -> int:
        """Persist a confirmed local print and mirror it as ``print_run``.

        This keeps print production distinguishable from an absolute/manual stock
        correction while retaining the legacy stock snapshot during Shadow Mode.
        In master mode the Hub ledger is the only stock writer and its resulting
        balance is returned without writing the legacy snapshot.
        """
        wanted = str(sku or "").strip().upper()
        produced = max(0, int(qty_printed or 0))
        if not wanted or produced <= 0:
            return int(self.load_stock_levels().get(wanted, 0))
        if self._master_enabled:
            if self._master_store is None:
                raise RuntimeError("Product-Hub-Masteradapter ist nicht konfiguriert")
            self._record_master_stock_movement(
                sku=wanted,
                delta=produced,
                reason="print_run",
                source="inventory.master.print_run",
                external_reference=external_reference,
                idempotency_key=idempotency_key,
            )
            return int(self.load_stock_levels().get(wanted, 0))
        if new_stock is None:
            raise ValueError("Der sevDesk-Zielbestand fehlt im Shadow-Modus")
        target = max(0, int(new_stock))
        if self.update_product_fields({wanted: {"on_hand": target}}) <= 0:
            raise RuntimeError(f"Lokaler Produktdatensatz nicht gefunden: {wanted}")
        if self._settings_repo is not None:
            def mutate_stock(raw: str | None) -> str:
                try:
                    payload = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                payload[wanted] = target
                return json.dumps(payload, ensure_ascii=False)

            atomic_mutator = getattr(self._settings_repo, "mutate_value_json", None)
            if callable(atomic_mutator):
                atomic_mutator(_STOCK_KEY, mutate_stock)
            else:
                self._settings_repo.set_value_json(_STOCK_KEY, mutate_stock(self._settings_repo.get_value_json(_STOCK_KEY)))
        self._mirror_legacy_stock_movement(
            sku=wanted,
            delta=produced,
            reason="print_run",
            source="legacy_inventory.print_run",
            external_reference=external_reference,
            idempotency_key=idempotency_key,
        )
        return target

    def _mirror_legacy_stock_update(self, sku: str, quantity: int) -> None:
        """Mirror after a successful legacy write, without ever blocking that write.

        Shadow mode supplements the legacy source. Missing Hub mappings and transient
        Hub failures must therefore be observable but cannot make a completed invoice
        or desktop stock correction fail.
        """
        if self._shadow_mirror is None:
            return
        try:
            result = self._shadow_mirror.mirror_absolute_stock(
                sku=sku,
                new_stock=quantity,
                source="legacy_inventory.set_product_stock",
                external_reference=_STOCK_KEY,
            )
        except Exception:  # noqa: BLE001 - legacy operation is already complete
            logger.exception("Inventory V2 shadow mirror failed for SKU %s", sku)
            return
        outcome = str(getattr(result, "status", "unknown"))
        detail = str(getattr(result, "detail", ""))
        if outcome not in {"mirrored", "already_in_sync"}:
            logger.warning("Inventory V2 shadow mirror skipped %s (%s): %s", sku, outcome, detail)

    def record_wix_fulfillment_sale(
        self,
        *,
        sku: str,
        quantity: int,
        invoice_id: str,
        order_reference: str,
        fulfillment_id: str = "",
    ) -> None:
        """Mirror a completed Wix physical fulfillment without changing legacy JSON.

        START already books its invoice consumption through its own legacy workflow;
        this entry point is exclusively for the direct, outside-START fulfillment
        action. The deterministic key makes a repeated fulfillment response safe.
        """
        clean_sku = str(sku or "").strip().upper()
        qty = max(0, int(quantity or 0))
        if not clean_sku or qty == 0:
            return
        clean_invoice_id = str(invoice_id or "").strip()
        clean_order_reference = str(order_reference or "").strip()
        clean_fulfillment_id = str(fulfillment_id or "").strip()
        key_suffix = clean_fulfillment_id or f"{clean_invoice_id}:{clean_order_reference}"
        self._record_stock_movement(
            sku=clean_sku,
            delta=-qty,
            reason="sale",
            source="wix_fulfillment.direct",
            external_reference=(
                f"wix-fulfillment:{key_suffix};invoice:{clean_invoice_id};order:{clean_order_reference}"
            ),
            idempotency_key=f"wix-fulfillment:{key_suffix}:{clean_sku}",
        )

    def apply_stock_correction(
        self,
        *,
        sku: str,
        reason: str,
        quantity: int | None = None,
        target_stock: int | None = None,
        reference: str,
    ) -> StockCorrectionResult:
        """Apply one confirmed return or physical recount to legacy stock and Shadow.

        The legacy JSON update remains the operational write during Shadow mode.  A
        confirmed return is additive; a recount sets the physically counted target.
        Both records keep a mandatory human reference and mirror the precise delta
        with its business reason only after the legacy write succeeds.
        """
        wanted = str(sku or "").strip().upper()
        clean_reason = str(reason or "").strip().lower()
        clean_reference = str(reference or "").strip()
        if not wanted:
            raise RuntimeError("SKU fehlt bei der Bestandskorrektur")
        if clean_reason not in {"return", "recount"}:
            raise RuntimeError("Korrekturgrund muss Retoure oder Inventur sein")
        if not clean_reference:
            raise RuntimeError("Referenz oder Notiz ist für die Bestandskorrektur erforderlich")
        if len(clean_reference) > 160:
            raise RuntimeError("Referenz oder Notiz darf höchstens 160 Zeichen haben")
        if self._settings_repo is None:
            if not (self._master_enabled and self._master_store is not None):
                raise RuntimeError("Lokaler Einstellungs-Speicher ist nicht verfügbar")
        if not any(row.sku.strip().upper() == wanted for row in self.list_products()):
            raise RuntimeError(f"Lokaler Produktdatensatz nicht gefunden: {wanted}")

        if self._master_enabled and self._master_store is not None:
            previous = int(self.load_stock_levels().get(wanted, 0))
            if clean_reason == "return":
                try:
                    correction_qty = int(quantity if quantity is not None else 0)
                except (TypeError, ValueError):
                    correction_qty = 0
                if correction_qty <= 0:
                    raise RuntimeError("Retourmenge muss größer als 0 sein")
                new_stock = previous + correction_qty
            else:
                if target_stock is None:
                    raise RuntimeError("Gezählter Sollbestand fehlt")
                try:
                    new_stock = int(target_stock)
                except (TypeError, ValueError) as exc:
                    raise RuntimeError("Gezählter Sollbestand ist ungültig") from exc
                if new_stock < 0:
                    raise RuntimeError("Gezählter Sollbestand darf nicht negativ sein")
            self._record_master_stock_movement(
                sku=wanted,
                delta=new_stock - previous,
                reason=clean_reason,
                source="inventory.master.manual_stock_correction",
                external_reference=f"{clean_reason}:{clean_reference}",
                idempotency_key=f"master-correction:{wanted}:{clean_reason}:{clean_reference}",
            )
            self._sync_product_cache_from_master(wanted)
            return StockCorrectionResult(
                sku=wanted,
                reason=clean_reason,
                previous_stock=previous,
                new_stock=int(self.load_stock_levels().get(wanted, new_stock)),
                delta=new_stock - previous,
                reference=clean_reference,
            )

        settings_repo = self._settings_repo
        if settings_repo is None:
            raise RuntimeError("Lokaler Einstellungs-Speicher ist nicht verfuegbar")

        result: dict[str, int] = {}

        def mutate_stock(raw: str | None) -> str:
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            try:
                previous = max(0, int(payload.get(wanted, 0) or 0))
            except (TypeError, ValueError):
                previous = 0
            if clean_reason == "return":
                try:
                    correction_qty = int(quantity if quantity is not None else 0)
                except (TypeError, ValueError):
                    correction_qty = 0
                if correction_qty <= 0:
                    raise RuntimeError("Retourmenge muss größer als 0 sein")
                new_stock = previous + correction_qty
            else:
                if target_stock is None:
                    raise RuntimeError("Gezählter Sollbestand fehlt")
                try:
                    new_stock = int(target_stock)
                except (TypeError, ValueError) as exc:
                    raise RuntimeError("Gezählter Sollbestand ist ungültig") from exc
                if new_stock < 0:
                    raise RuntimeError("Gezählter Sollbestand darf nicht negativ sein")
            payload[wanted] = new_stock
            result["previous"] = previous
            result["new"] = new_stock
            return json.dumps(payload, ensure_ascii=False)

        atomic_mutator = getattr(settings_repo, "mutate_value_json", None)
        if callable(atomic_mutator):
            atomic_mutator(_STOCK_KEY, mutate_stock)
        else:
            current_raw = settings_repo.get_value_json(_STOCK_KEY)
            settings_repo.set_value_json(_STOCK_KEY, mutate_stock(current_raw))
        previous = result["previous"]
        new_stock = result["new"]
        if self.update_product_fields({wanted: {"on_hand": new_stock}}) <= 0:
            raise RuntimeError(f"Lokaler Produktdatensatz nicht gefunden: {wanted}")
        delta = new_stock - previous
        self._mirror_legacy_stock_movement(
            sku=wanted,
            delta=delta,
            reason=clean_reason,
            source="legacy_inventory.manual_stock_correction",
            external_reference=f"{_STOCK_KEY}:{clean_reason}:{clean_reference}",
        )
        return StockCorrectionResult(
            sku=wanted,
            reason=clean_reason,
            previous_stock=previous,
            new_stock=new_stock,
            delta=delta,
            reference=clean_reference,
        )

    def _mirror_legacy_stock_movement(
        self,
        *,
        sku: str,
        delta: int,
        reason: str,
        source: str,
        external_reference: str = _STOCK_KEY,
        idempotency_key: str = "",
    ) -> None:
        """Mirror a known START/REPRINTS movement after its legacy write succeeds."""
        if self._shadow_mirror is None or delta == 0:
            return
        try:
            if idempotency_key:
                result = self._shadow_mirror.mirror_stock_movement(
                    sku=sku,
                    delta=delta,
                    reason=reason,
                    source=source,
                    external_reference=external_reference,
                    idempotency_key=idempotency_key,
                )
            else:
                result = self._shadow_mirror.mirror_stock_movement(
                    sku=sku,
                    delta=delta,
                    reason=reason,
                    source=source,
                    external_reference=external_reference,
                )
        except Exception:  # noqa: BLE001 - completed legacy print/invoice work stays intact
            logger.exception("Inventory V2 shadow movement mirror failed for SKU %s", sku)
            return
        outcome = str(getattr(result, "status", "unknown"))
        detail = str(getattr(result, "detail", ""))
        if outcome not in {"mirrored", "already_in_sync"}:
            logger.warning("Inventory V2 shadow movement skipped %s (%s): %s", sku, outcome, detail)

    def _record_stock_movement(
        self,
        *,
        sku: str,
        delta: int,
        reason: str,
        source: str,
        external_reference: str = _STOCK_KEY,
        idempotency_key: str = "",
    ) -> None:
        if self._master_enabled and self._master_store is not None:
            self._record_master_stock_movement(
                sku=sku,
                delta=delta,
                reason=reason,
                source=source,
                external_reference=external_reference,
                idempotency_key=idempotency_key,
            )
            return
        self._mirror_legacy_stock_movement(
            sku=sku,
            delta=delta,
            reason=reason,
            source=source,
            external_reference=external_reference,
            idempotency_key=idempotency_key,
        )

    def _record_master_stock_movement(
        self,
        *,
        sku: str,
        delta: int,
        reason: str,
        source: str,
        external_reference: str,
        idempotency_key: str = "",
    ) -> None:
        if self._master_store is None:
            raise RuntimeError("Product-Hub-Masteradapter ist nicht konfiguriert")
        if int(delta) == 0:
            return
        result = self._master_store.mirror_stock_movement(
            sku=sku,
            delta=int(delta),
            reason=reason,
            source=source,
            external_reference=external_reference,
            idempotency_key=idempotency_key,
        )
        status = str(getattr(result, "status", "unknown"))
        if status not in {"mirrored", "already_in_sync"}:
            raise RuntimeError(
                f"Product-Hub-Masterbuchung für {sku} nicht bestätigt ({status}): "
                f"{getattr(result, 'detail', '')}"
            )
        self._sync_product_cache_from_master(sku)

    def _set_master_absolute_stock(self, sku: str, quantity: int, *, source: str) -> None:
        if self._master_store is None:
            raise RuntimeError("Product-Hub-Masteradapter ist nicht konfiguriert")
        result = self._master_store.mirror_absolute_stock(
            sku=sku,
            new_stock=int(quantity),
            source=source,
            external_reference="product_hub.inventory_stock",
        )
        status = str(getattr(result, "status", "unknown"))
        if status not in {"mirrored", "already_in_sync"}:
            raise RuntimeError(
                f"Product-Hub-Masterbestand für {sku} nicht bestätigt ({status}): "
                f"{getattr(result, 'detail', '')}"
            )
        self._sync_product_cache_from_master(sku)

    def _sync_product_cache_from_master(self, sku: str) -> None:
        quantity = int(self.load_stock_levels().get(str(sku or "").strip().upper(), 0))
        if self.update_product_fields({str(sku or "").strip().upper(): {"on_hand": quantity}}) <= 0:
            logger.warning("Product-Hub-Bestand konnte nicht in Produktcache gespiegelt werden: %s", sku)

    def save_product_print_config(
        self,
        *,
        sku: str,
        name: str = "",
        print_file_path: str,
        print_profile_id: str,
        print_plan: list[dict[str, str]] | None = None,
        title_specific_only: bool = False,
    ) -> ProductRow:
        """Persist a print config, optionally only for one title of a shared SKU."""
        clean_sku = str(sku or "").strip().upper()
        if not clean_sku:
            raise RuntimeError("SKU fehlt")
        clean_path = str(print_file_path or "").strip()
        clean_profile = str(print_profile_id or "").strip()
        clean_plan = [entry for entry in (print_plan or []) if isinstance(entry, dict)]
        if not clean_path:
            raise RuntimeError("Druckpfad fehlt")
        if not clean_profile and not clean_plan:
            raise RuntimeError("Druckplan oder Profil fehlt")

        title = str(name or "").strip()
        if title_specific_only and not title:
            raise RuntimeError("Titel für die titelspezifische Druckkonfiguration fehlt")
        title_config = {
            "path": clean_path,
            "profile_id": clean_profile,
            "print_plan": clean_plan,
        }
        if self._settings_repo is None:
            raise RuntimeError("Produktkonfiguration kann ohne Datenbank nicht gespeichert werden")

        saved_payload: dict[str, object] = {}

        def mutate(raw: str | None) -> str:
            try:
                payload = json.loads(raw) if raw else []
            except json.JSONDecodeError:
                payload = []
            if not isinstance(payload, list):
                payload = []
            product: dict[str, object] | None = None
            for item in payload:
                if not isinstance(item, dict):
                    continue
                if str(item.get("sku") or "").strip().upper() == clean_sku:
                    product = item
                    break
            if product is None:
                product = {
                    "sku": clean_sku,
                    "name": title or clean_sku,
                    "category": "",
                    "on_hand": 0,
                    "price_eur": "",
                    "wix_id": "",
                    "sevdesk_id": "",
                }
                payload.append(product)

            resolved_title = title or str(product.get("name") or "").strip()
            title_configs = product.get("title_print_configs")
            if not isinstance(title_configs, dict):
                title_configs = {}
            else:
                title_configs = dict(title_configs)
            if resolved_title:
                title_configs[resolved_title] = title_config

            # A generic XW-010 SKU represents several works. Preserve its
            # default when saving a specific work so another title can never
            # inherit the last selected PDF or printer.
            if not title_specific_only:
                product["print_file_path"] = clean_path
                product["print_profile_id"] = clean_profile
                product["print_plan"] = list(clean_plan)
            product["title_print_configs"] = title_configs
            saved_payload.clear()
            saved_payload.update(product)
            payload.sort(key=lambda item: str(item.get("sku") or "") if isinstance(item, dict) else "")
            return json.dumps(payload, ensure_ascii=False)

        atomic_mutator = getattr(self._settings_repo, "mutate_value_json", None)
        if callable(atomic_mutator):
            atomic_mutator(_PRODUCTS_KEY, mutate)
        else:
            current_raw = self._settings_repo.get_value_json(_PRODUCTS_KEY)
            self._settings_repo.set_value_json(_PRODUCTS_KEY, mutate(current_raw))

        if not saved_payload:
            raise RuntimeError(f"Gespeicherte Produktkonfiguration nicht gefunden: {clean_sku}")
        updated = self._product_row_from_payload(saved_payload)
        logger.info(
            "Product print config saved: sku=%s title=%r profile_id=%s print_plan=%s",
            clean_sku,
            title,
            clean_profile,
            clean_plan,
        )
        return updated

    def load_print_plans(self) -> list[dict[str, object]]:
        """Load print plan list (free-form JSON objects) from settings."""
        if self._settings_repo is None:
            return []
        raw = self._settings_repo.get_value_json(_PRINT_PLANS_KEY)
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in %s", _PRINT_PLANS_KEY)
            return []
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]

    def save_print_plans(self, plans: list[dict[str, object]]) -> None:
        """Persist print plan list to settings."""
        if self._settings_repo is None:
            return
        clean = [item for item in plans if isinstance(item, dict)]
        self._settings_repo.set_value_json(_PRINT_PLANS_KEY, json.dumps(clean, ensure_ascii=False, indent=2))

    def import_legacy_print_data(self) -> LegacyPrintImportReport:
        """Import legacy PDF paths and print plans into ``inventory.products``."""
        source = self._detect_legacy_inventory_store_path()
        if source is None:
            raise RuntimeError("Legacy inventory_store.json nicht gefunden")

        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"Legacy inventory_store.json unlesbar: {exc}") from exc

        records = payload.get("records") if isinstance(payload, dict) else None
        if not isinstance(records, dict):
            raise RuntimeError("Legacy inventory_store.json hat kein gueltiges 'records'-Objekt")

        existing = {row.sku.strip().upper(): row for row in self.list_products() if row.sku.strip()}
        unknown_profiles: set[str] = set()
        missing_files: list[str] = []
        products_updated = 0
        title_configs_imported = 0

        valid_profile_ids = {profile.id for profile in self._config.printing.all_profiles()}

        for raw_sku, raw_record in records.items():
            if not isinstance(raw_record, dict):
                continue
            sku = str(raw_sku or "").strip().upper()
            if not sku:
                continue
            current = existing.get(sku) or ProductRow(
                sku=sku,
                name=str(raw_record.get("name") or "").strip(),
                category=str(raw_record.get("category") or "").strip(),
                on_hand=0,
                price_eur="",
                brand_name="",
                brand_id="",
                wix_id="",
                sevdesk_id=str(raw_record.get("sevdesk_part_id") or "").strip(),
            )

            default_entry = self._normalize_legacy_pdf_entry(source, self._pick_default_pdf_entry(raw_record.get("pdfs")))
            title_entries, title_count = self._normalize_legacy_title_configs(source, raw_record.get("title_print_configs"))
            title_configs_imported += title_count

            for candidate in [default_entry, *title_entries.values()]:
                profile_id = str(candidate.get("profile_id") or "").strip()
                if profile_id and profile_id not in valid_profile_ids:
                    unknown_profiles.add(profile_id)
                path = str(candidate.get("path") or "").strip()
                if not path:
                    raw_path = str(candidate.get("_raw_path") or "").strip()
                    if raw_path:
                        missing_files.append(f"{sku}: {raw_path}")

            updated = ProductRow(
                sku=current.sku,
                name=current.name or str(raw_record.get("name") or "").strip(),
                category=current.category or str(raw_record.get("category") or "").strip(),
                on_hand=current.on_hand,
                price_eur=current.price_eur,
                brand_name=current.brand_name,
                brand_id=current.brand_id,
                wix_id=current.wix_id,
                sevdesk_id=current.sevdesk_id or str(raw_record.get("sevdesk_part_id") or "").strip(),
                print_file_path=str(default_entry.get("path") or current.print_file_path or "").strip(),
                print_profile_id=str(default_entry.get("profile_id") or current.print_profile_id or "").strip(),
            print_plan=InventoryService._normalize_print_plan(
                default_entry.get("print_plan") or current.print_plan or []
            ),
                title_print_configs=title_entries or dict(current.title_print_configs or {}),
            )
            if updated != current:
                products_updated += 1
            existing[sku] = updated

        self.save_products(sorted(existing.values(), key=lambda row: row.sku))

        return LegacyPrintImportReport(
            source_path=str(source),
            records_seen=len(records),
            products_updated=products_updated,
            title_configs_imported=title_configs_imported,
            missing_files=missing_files,
            unknown_profiles=sorted(unknown_profiles),
        )

    @staticmethod
    def _pick_default_pdf_entry(raw_entries: object) -> dict[str, object]:
        if not isinstance(raw_entries, list):
            return {}
        first_entry: dict[str, object] = {}
        for raw in raw_entries:
            if not isinstance(raw, dict):
                continue
            if not first_entry:
                first_entry = raw
            if bool(raw.get("is_default")):
                return raw
        return first_entry

    @staticmethod
    def _normalize_legacy_pdf_entry(base_path: Path, raw: dict[str, object]) -> dict[str, object]:
        if not isinstance(raw, dict):
            return {}
        raw_path = str(raw.get("path") or "").strip()
        resolved_path = ""
        if raw_path:
            path = Path(raw_path)
            if not path.is_absolute():
                path = (base_path.parent / path).resolve()
            if path.exists():
                resolved_path = str(path)
        return {
            "path": resolved_path,
            "_raw_path": raw_path,
            "profile_id": InventoryService._normalize_legacy_profile_id(raw.get("profile_id")),
            "print_plan": InventoryService._normalize_print_plan(raw.get("print_plan")),
        }

    @staticmethod
    def _normalize_legacy_title_configs(base_path: Path, raw_configs: object) -> tuple[dict[str, dict[str, object]], int]:
        if not isinstance(raw_configs, dict):
            return {}, 0
        out: dict[str, dict[str, object]] = {}
        imported = 0
        for state in raw_configs.values():
            if not isinstance(state, dict):
                continue
            title = str(state.get("title") or "").strip()
            if not title:
                continue
            entry = InventoryService._normalize_legacy_pdf_entry(
                base_path,
                InventoryService._pick_default_pdf_entry(state.get("pdfs")),
            )
            if not entry:
                continue
            out[title] = entry
            imported += 1
        return out, imported

    @staticmethod
    def _normalize_print_plan(raw_plan: object) -> list[dict[str, str]]:
        if not isinstance(raw_plan, list):
            return []
        plan: list[dict[str, str]] = []
        for raw in raw_plan:
            if not isinstance(raw, dict):
                continue
            range_text = str(raw.get("range") or "").strip() or "Alle Seiten"
            profile_id = InventoryService._normalize_legacy_profile_id(raw.get("profile_id"))
            if not profile_id:
                continue
            plan.append({"range": range_text, "profile_id": profile_id})
        return plan

    @staticmethod
    def _normalize_legacy_profile_id(raw_profile_id: object) -> str:
        profile_id = str(raw_profile_id or "").strip()
        return _LEGACY_PRINT_PROFILE_MAP.get(profile_id, profile_id)

    @staticmethod
    def _detect_legacy_inventory_store_path() -> Path | None:
        env_path = str(os.environ.get("XW_LEGACY_INVENTORY_STORE_PATH") or "").strip()
        candidates: list[Path] = []
        if env_path:
            candidates.append(Path(env_path).expanduser())
        repo_root = Path(__file__).resolve().parents[4]
        candidates.extend(
            [
                repo_root / "data" / "inventory_store.json",
                repo_root.parent / "sevDesk" / "data" / "inventory_store.json",
                repo_root.parent / "sevDesk" / "sevdesk_wix_fulfillment" / "data" / "inventory_store.json",
            ]
        )
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved.exists() and resolved.is_file():
                return resolved
        return None
