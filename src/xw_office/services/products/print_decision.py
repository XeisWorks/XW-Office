"""PrintDecisionEngine — decides what to print, how many, and why.

Integrates:
- ProductCatalogService  (SKU resolution + print rules)
- PartClient             (sevDesk stock read/write)
- WixOrdersClient        (order line items)
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Iterable, Literal, cast

from xw_office.services.products.catalog import Product, StockStatus
from xw_office.services.products.print_evidence import (
    PRODUCT_PRINT_OPERATION, HubPrintEvidence, PrintInventoryRecorder, print_reference,
)
from xw_office.services.invoice_processing.operation_claims import (
    InvoiceOperationClaimStore,
    OperationClaim,
)
from xw_office.services.sevdesk.part_client import SevdeskPart
from xw_office.services.product_hub.inventory_policy import local_print_tracking

if TYPE_CHECKING:
    from xw_office.services.product_hub.inventory import InventoryV2Service
    from xw_office.services.products.catalog import ProductCatalogService
    from xw_office.services.sevdesk.part_client import PartClient
    from xw_office.services.wix.client import WixOrderItem

logger = logging.getLogger(__name__)

MISSING_PART_AFTER_PRINT = "Druck bestaetigt, aber kein sevDesk-Part zugeordnet"


class ProductPrintLinkageError(RuntimeError):
    """No stock article could be verified before dispatch."""


class MissingPrintArticle(ProductPrintLinkageError):
    """A fresh, unambiguous lookup confirmed that the physical SKU is absent."""


@dataclass
class PieceBlock:
    """One line in the Stuecke panel — one SKU from a Wix order."""

    sku: str
    name: str
    qty_needed: int
    note: str = ""
    is_unreleased: bool = False
    print_profile_id: str = ""
    print_plan: list[dict[str, str]] = field(default_factory=list)

    # Filled in from pipeline (may be None if product not in catalog)
    product: Product | None = None
    stock_status: StockStatus | None = None
    hub_tracking: bool | None = None

    @property
    def needs_print(self) -> bool:
        """True when this SKU requires physical printing."""
        if self.product is None or self.product.is_digital:
            return False
        if self.stock_status is None:
            return True  # unknown — assume print needed
        if self.product.article_kind == "external_print":
            return False
        return self.stock_status.on_hand < self.qty_needed

    @property
    def needs_replenishment(self) -> bool:
        """True when an externally printed title is short in local stock."""
        if self.product is None or self.product.is_digital or self.stock_status is None:
            return False
        return self.product.article_kind == "external_print" and self.stock_status.on_hand < self.qty_needed

    @property
    def print_qty(self) -> int:
        """How many copies to print: max(qty_needed, reprint_batch_qty)."""
        if self.product is None or self.product.is_digital:
            return 0
        if self.product.article_kind == "external_print":
            return 0
        if self.stock_status is None:
            return self.qty_needed
        short = max(0, self.qty_needed - self.stock_status.on_hand)
        if short == 0:
            return 0
        batch = self.stock_status.reprint_batch_qty
        if self.stock_status.print_mode == "multiple":
            return ((short + batch - 1) // batch) * batch
        if self.stock_status.print_mode == "exact":
            return short
        return max(short, batch)

    @property
    def stock_label(self) -> str:
        """Human-readable stock indicator for the Stuecke panel."""
        if self.product is None:
            return "Unbekanntes Produkt"
        if self.product.is_digital:
            return "Digital ∞"
        if not self.product.stock_enabled:
            return "Bestandsführung deaktiviert"
        if self.stock_status is None:
            return "Bestand unbekannt"
        on_hand = self.stock_status.on_hand
        target = self.product.print_rule.min_stock_target
        if on_hand < self.qty_needed:
            return self._short_stock_label(self.product, on_hand)
        if on_hand <= target:
            return f"⚡ Niedrig ({on_hand}/{target})"
        return f"✓ Im Lager ({on_hand} Stk)"

    def _short_stock_label(self, product: Product, on_hand: int) -> str:
        if product.article_kind == "external_print":
            if on_hand == 0:
                return f"⚠ Nachbestellen — Druckerei-Note (Fehlmenge {self.qty_needed})"
            return f"⚠ Nachbestellen — {on_hand} Stk, {self.qty_needed - on_hand} fehlen"
        if on_hand == 0:
            return f"⚠ Leer — Drucken! ({product.print_rule.reprint_batch_qty} Stk)"
        return f"⚠ Zu wenig ({on_hand} Stk, {self.qty_needed - on_hand} fehlen)"

    @property
    def print_file_path(self) -> Path | None:
        if self.product is None:
            return None
        return self.product.print_path

    @property
    def has_direct_print_config(self) -> bool:
        return self.print_file_path is not None and (
            bool(str(self.print_profile_id or "").strip()) or bool(self.print_plan)
        )


def resolve_piece_print_config(
    catalog: ProductCatalogService,
    piece: PieceBlock,
) -> PieceBlock:
    """Refresh a piece from the canonical product print configuration."""
    sku = str(piece.sku or "").strip().upper()
    if not sku:
        return piece
    requested_name = str(piece.name or "").strip() or sku
    config = catalog.resolve_print_config(sku, title=requested_name)
    resolved_name = catalog.resolve_product_title(sku, requested_name) or requested_name
    configured_path = str(config.get("path") or "").strip()
    configured_name = str(config.get("resolved_title") or resolved_name).strip() or resolved_name
    product = catalog.resolve_sku(sku) or piece.product
    if product is None and configured_path:
        product = Product(
            id=f"settings::{sku}",
            sku=sku,
            name=configured_name,
            print_file_path=configured_path,
        )
    elif product is not None:
        # Do not mutate the catalog object: generic SKUs can resolve to a
        # different title-specific PDF on the next invoice.
        product = replace(
            product,
            name=configured_name or product.name,
            print_file_path=configured_path,
            sevdesk_part_id=product.sevdesk_part_id or (
                piece.product.sevdesk_part_id
                if piece.product is not None and piece.product.sku.strip().upper() == sku
                else ""
            ),
        )
    piece.sku = sku
    piece.name = configured_name
    piece.product = product
    piece.print_profile_id = str(config.get("profile_id") or "").strip()
    piece.print_plan = _normalize_print_plan(config.get("print_plan"))
    return piece


def _normalize_print_plan(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    return [
        {key: item for key, item in entry.items() if isinstance(key, str) and isinstance(item, str)}
        for entry in value
        if isinstance(entry, dict)
    ]


@dataclass
class InvoicePrintPlan:
    """Complete print plan for one invoice's Wix order."""

    invoice_ref: str
    pieces: list[PieceBlock] = field(default_factory=list)

    @property
    def has_print_work(self) -> bool:
        return any(p.needs_print for p in self.pieces)

    @property
    def total_print_items(self) -> int:
        return sum(p.print_qty for p in self.pieces if p.needs_print)

    def printable_pieces(self) -> list[PieceBlock]:
        return [p for p in self.pieces if p.needs_print and not (p.product is not None and p.product.is_digital)]

    def missing_file_pieces(self) -> list[PieceBlock]:
        """Pieces that need printing but have no print file configured."""
        return [
            p for p in self.pieces
            if p.needs_print and p.print_file_path is None
        ]

    # Internal helper consumed above
    def _piece_is_digital(self, p: PieceBlock) -> bool:
        return p.product is not None and p.product.is_digital


class PrintDecisionEngine:
    """Central service coordinating stock checks and print decisions.

    Injected with:
      - catalog: ProductCatalogService
      - part_client: PartClient (for sevDesk stock reads)
    """

    def __init__(
        self,
        catalog: ProductCatalogService,
        part_client: PartClient,
        settings_repo: object | None = None,
        hub: InventoryV2Service | None = None,
    ) -> None:
        self._hub = hub
        self._catalog = catalog
        self._part_client = part_client
        self._settings_repo = settings_repo
        self._print_claims = InvoiceOperationClaimStore(settings_repo)
        self._part_stock_locks_guard = Lock()
        self._part_stock_locks: dict[str, Lock] = {}

    # ------------------------------------------------------------------ #
    # Main entry points                                                    #
    # ------------------------------------------------------------------ #

    def get_piece_blocks(
        self,
        wix_items: list[WixOrderItem],
        invoice_ref: str = "",
    ) -> list[PieceBlock]:
        """Build PieceBlock list from Wix order items, enriched with stock data."""
        blocks: list[PieceBlock] = []
        for item in self._expand_multi_title_items(wix_items):
            block = self._build_block(item)
            blocks.append(block)
        logger.debug(
            "PrintDecisionEngine: %d piece blocks for invoice %r (%d need print)",
            len(blocks),
            invoice_ref,
            sum(1 for b in blocks if b.needs_print),
        )
        return blocks

    def prepare_hub_piece(self, sku: str, quantity: int) -> PieceBlock:
        piece = self._build_block_from_values(sku=sku, name=sku, qty=quantity)
        path = piece.print_file_path
        if not piece.has_direct_print_config:
            raise ValueError(f"{sku}: Druckdatei oder Druckplan fehlt")
        if path is None or not path.is_file():
            raise ValueError(f"{sku}: Druckdatei oder Druckplan fehlt")
        return piece

    def get_piece_blocks_from_invoice_positions(
        self,
        positions: Iterable[object],
        invoice_ref: str = "",
    ) -> list[PieceBlock]:
        """Build the same printable blocks from sevDesk InvoicePos rows.

        The invoice adapter deliberately accepts the normalized context model
        as well as simple test doubles.  Non-product positions are skipped by
        the caller; unresolved product rows remain visible as unknown blocks
        instead of being silently turned into stock operations.
        """
        blocks: list[PieceBlock] = []
        for position in positions:
            kind = str(getattr(position, "kind", "product") or "product").strip().lower()
            if kind not in {"product", "unknown"}:
                continue
            sku = str(getattr(position, "sku", "") or "").strip()
            name = str(getattr(position, "name", "") or getattr(position, "description", "") or sku).strip()
            try:
                quantity = int(getattr(position, "quantity_int", 0) or 0)
            except (TypeError, ValueError):
                quantity = 0
            if quantity <= 0:
                continue
            blocks.append(
                self._build_block_from_values(
                    sku=sku,
                    name=name,
                    qty=quantity,
                    note=str(getattr(position, "description", "") or "").strip(),
                    is_unreleased=False,
                )
            )
        logger.debug(
            "PrintDecisionEngine: %d sevDesk invoice piece blocks for %r",
            len(blocks),
            invoice_ref,
        )
        return blocks

    def _expand_multi_title_items(self, wix_items: list[WixOrderItem]) -> list[WixOrderItem]:
        """Split XW-010 into one print item per requested title when safe.

        The customer enters titles line-by-line in a single Wix custom field.
        Only expand when the number of non-empty lines equals the ordered
        quantity; otherwise retain the source item so no title is silently
        assigned to the wrong PDF.
        """

        expanded: list[WixOrderItem] = []
        for item in wix_items:
            titles = self._catalog.split_unreleased_titles(
                [str(title) for title in item.custom_piece_titles], item.qty
            )
            if item.sku.strip().upper() == "XW-010" and len(titles) == item.qty:
                expanded.extend(item.model_copy(update={"name": title, "qty": 1}) for title in titles)
            else:
                expanded.append(item)
        return expanded

    def create_plan(
        self,
        wix_items: list[WixOrderItem],
        invoice_ref: str,
    ) -> InvoicePrintPlan:
        """Create a full InvoicePrintPlan for one invoice."""
        pieces = self.get_piece_blocks(wix_items, invoice_ref)
        return InvoicePrintPlan(invoice_ref=invoice_ref, pieces=pieces)

    def record_print_and_update_sevdesk(
        self,
        piece: PieceBlock,
        qty_printed: int,
        invoice_ref: str = "",
    ) -> int:
        """After physical printing: increment sevDesk Part stock, return new stock.

        Args:
            piece: The PieceBlock that was printed.
            qty_printed: How many copies were actually printed.
            invoice_ref: Invoice number for audit trail.

        Returns:
            New stock level written to sevDesk.
        """
        if piece.product is None or not piece.product.tracks_stock:
            return 0
        if not piece.product.sevdesk_part_id:
            logger.warning(
                "record_print_and_update_sevdesk: no sevdesk_part_id for SKU %s",
                piece.sku,
            )
            return 0

        part_id = str(piece.product.sevdesk_part_id or "").strip()
        quantity = int(qty_printed)
        if quantity < 0:
            raise ValueError("Gedruckte Menge darf nicht negativ sein")
        if quantity == 0:
            return self._part_client.get_part_stock(part_id)
        advisory_lock = getattr(self._settings_repo, "advisory_lock", None)
        shared_lock = (
            advisory_lock(f"sevdesk-part-stock:{part_id}")
            if callable(advisory_lock)
            else nullcontext()
        )
        with self._part_stock_lock(part_id), shared_lock:
            current = self._part_client.get_part_stock(part_id)
            new_stock = current + quantity
            self._part_client.set_part_stock(part_id, new_stock)
        logger.info(
            "Stock updated for SKU %s (sevDesk %s): %d -> %d (invoice=%s)",
            piece.sku,
            piece.product.sevdesk_part_id,
            current,
            new_stock,
            invoice_ref,
        )
        return new_stock

    def record_confirmed_print(
        self,
        piece: PieceBlock,
        qty_printed: int,
        inventory: PrintInventoryRecorder,
        *,
        operation_id: str,
        invoice_ref: str = "",
    ) -> int | None:
        """Commit a claimed print through the active inventory authority.

        Return None for a confirmed print without stock tracking.

        During shadow operation sevDesk remains the operational writer and the
        resulting print movement is mirrored to Hub. After master cutover, write
        only the idempotent Hub ledger movement; provider projection owns sevDesk.
        """
        operation = str(operation_id or "").strip()
        if not operation:
            raise ValueError("Druck-Claim ohne Operation-ID kann nicht gebucht werden")
        if self._untracked(piece):
            logger.info("Print confirmed without stock tracking: sku=%s copies=%d", piece.sku, qty_printed)
            return None
        quantity = max(0, int(qty_printed or 0))
        idempotency_key = f"product-print:{operation}"
        external_reference = print_reference(idempotency_key, invoice_ref)
        new_stock = None
        if self._hub is not None:
            self._evidence().save(piece.sku, operation, quantity, external_reference)
        if not inventory.master_enabled:
            new_stock = self.record_print_and_update_sevdesk(piece, quantity, invoice_ref=invoice_ref)
        return inventory.record_print_run(
            sku=piece.sku,
            qty_printed=quantity,
            new_stock=new_stock,
            external_reference=external_reference,
            idempotency_key=idempotency_key,
        )

    def _untracked(self, piece: PieceBlock) -> bool:
        if self._hub is None:
            return piece.product is not None and not piece.product.stock_enabled
        if piece.hub_tracking is not None:
            return not piece.hub_tracking
        resolved = self._hub.resolve_variant_by_sku(piece.sku)
        return not local_print_tracking(piece.sku, resolved)

    def _evidence(self) -> HubPrintEvidence:
        if self._hub is None:
            raise ValueError("Keine interne Druckbuchung")
        return HubPrintEvidence(self._hub, self._settings_repo, self._print_claims)

    def repair_run_booking(self, sku: str, run_id: str, inventory: PrintInventoryRecorder) -> int:
        return self._evidence().repair_run_booking(sku, run_id, inventory)

    def repair_print_booking(
        self, claim: OperationClaim, inventory: PrintInventoryRecorder, *, run_id: str = ""
    ) -> int:
        return self._evidence().repair_print_booking(claim, inventory, run_id=run_id)

    def acquire_product_print_claim(self, piece: PieceBlock) -> OperationClaim:
        """Claim one physical Part print across the app and configured workstations."""
        sku = str(piece.sku or "").strip().upper()
        # A legacy print without a Part used its SKU as the claim identity.
        # Resolving the Part must not silently bypass an unresolved print.
        if sku:
            legacy = self._print_claims.get(sku, PRODUCT_PRINT_OPERATION)
            if legacy is not None and legacy.state in {"running", "unknown"}:
                return legacy
        if self._hub is not None:
            return self._acquire_hub_claim(piece, sku)
        return self._acquire_part_claim(piece, sku)

    def _acquire_part_claim(self, piece: PieceBlock, sku: str) -> OperationClaim:
        product = piece.product
        part_id = str(product.sevdesk_part_id if product is not None else "").strip()
        if product is not None and part_id:
            piece.product = self._refresh_print_stock_flag(product, part_id)
        else:
            part_id = self._resolve_print_article(piece, sku)
        if not part_id:
            raise ProductPrintLinkageError(
                f"{sku}: kein sevDesk-Artikel fuer die Bestandsbuchung gefunden. Kein Druck gestartet."
            )
        return self._print_claims.acquire_new_run(part_id, PRODUCT_PRINT_OPERATION)

    def _acquire_hub_claim(self, piece: PieceBlock, sku: str) -> OperationClaim:
        if piece.product is None or piece.product.is_digital:
            raise ProductPrintLinkageError(f"{sku}: physische Ausgabe fehlt")
        return self._claim_variant(piece, sku)

    def _claim_variant(self, piece: PieceBlock, sku: str) -> OperationClaim:
        if self._hub is None:
            raise ProductPrintLinkageError("Hub fehlt")
        resolved = self._hub.resolve_variant_by_sku(sku)
        if resolved is None:
            raise ProductPrintLinkageError(f"{sku}: eindeutige Lagerausgabe fehlt")
        try:
            tracked = local_print_tracking(sku, resolved)
            if tracked:
                self._hub.require_clear_variant(resolved.variant.id)
        except ValueError as exc:
            raise ProductPrintLinkageError(str(exc)) from exc
        piece.hub_tracking = tracked
        return self._print_claims.acquire_new_run(f"hub:{resolved.variant.id}", PRODUCT_PRINT_OPERATION)

    def _refresh_print_stock_flag(self, product: Product, part_id: str) -> Product:
        # A previous print may have linked this article before its stock setting changed.
        part = self._part_client.get_part_by_id(part_id)
        if part is None or part.id.strip() != part_id:
            raise ProductPrintLinkageError(
                f"{product.sku}: sevDesk-Artikel konnte nicht geprüft werden. Kein Druck gestartet."
            )
        return replace(product, stock_enabled=part.stock_enabled)

    def _resolve_print_article(self, piece: PieceBlock, sku: str) -> str:
        # A local PDF can be configured before the next catalog synchronization.
        if not sku:
            return ""
        try:
            part = self._part_client.find_unique_part_by_sku(sku)
        except Exception as exc:
            raise ProductPrintLinkageError(
                f"{sku}: sevDesk-Artikel konnte nicht geprüft werden. Kein Druck gestartet."
            ) from exc
        if part is not None:
            return self.link_print_article(piece, part)
        if sku == "XW-010":
            return ""
        if piece.product and piece.product.is_digital:
            return ""
        raise MissingPrintArticle(f"{sku}: Artikel fehlt in sevDesk. Kein Druck gestartet.")

    def link_print_article(self, piece: PieceBlock, part: SevdeskPart) -> str:
        sku = piece.sku.strip().upper()
        part_id = part.id.strip()
        if not part_id or part.sku.strip().upper() != sku:
            raise ProductPrintLinkageError(f"{sku}: Artikelzuordnung unklar. Kein Druck gestartet.")
        product = self._catalog.upsert_from_sevdesk(part, physical=True)
        piece.product = replace(
            piece.product or product, sevdesk_part_id=part_id, stock_enabled=part.stock_enabled,
        )
        logger.info("Resolved missing sevDesk print linkage: sku=%s part=%s", sku, part_id)
        return part_id

    def reconcile_missing_part_print(self, claim: OperationClaim) -> OperationClaim:
        """Release only an old confirmed print after operator stock readback."""
        current = self._print_claims.get(claim.invoice_id, PRODUCT_PRINT_OPERATION)
        if (
            claim.operation != PRODUCT_PRINT_OPERATION
            or current is None
            or current.operation_id != claim.operation_id
            or current.state != "unknown"
            or current.error != MISSING_PART_AFTER_PRINT
        ):
            raise ValueError("Drucksperre hat sich geaendert oder erfordert einen manuellen Abgleich.")
        return self._print_claims.reconcile_unknown(
            claim.invoice_id, PRODUCT_PRINT_OPERATION, claim.operation_id, "succeeded",
            reconciled_by="Office-Bediener",
            evidence="Bediener hat vorherigen physischen Druck und die Bestandsbuchung abgeglichen.",
        )

    def finish_product_print_claim(
        self,
        claim: OperationClaim,
        state: Literal["succeeded", "unknown", "failed"],
        *,
        error: str = "",
    ) -> bool:
        """Persist the print outcome; unknown outcomes stay locked for reconciliation."""
        return self._print_claims.finish(claim, state, error=error)

    def _part_stock_lock(self, part_id: str) -> Lock:
        """Return the process-wide lock for one sevDesk Part stock read/write pair."""
        with self._part_stock_locks_guard:
            lock = self._part_stock_locks.get(part_id)
            if lock is None:
                lock = Lock()
                self._part_stock_locks[part_id] = lock
            return lock

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _build_block(self, item: WixOrderItem) -> PieceBlock:
        return self._build_block_from_values(
            sku=item.sku,
            name=item.name,
            qty=item.qty,
            note=item.note,
            is_unreleased=item.is_unreleased,
        )

    def _build_block_from_values(
        self,
        *,
        sku: str,
        name: str,
        qty: int,
        note: str = "",
        is_unreleased: bool = False,
    ) -> PieceBlock:
        sku = str(sku or "").strip().upper()
        name = str(name or sku or "Unbekanntes Produkt").strip()
        product = self._catalog.resolve_sku(sku) if sku else None
        direct_cfg = self._catalog.resolve_print_config(sku, title=name) if sku else {}
        resolved_name = (
            str(direct_cfg.get("resolved_title") or "").strip()
            or (self._catalog.resolve_product_title(sku, name) if sku else name)
        )

        if product is None:
            fallback_part = self._cached_part_by_sku(sku) if sku and self._hub is None else None
            if fallback_part is not None:
                product = self._catalog.upsert_from_sevdesk(
                    fallback_part, physical=bool(direct_cfg.get("path")),
                )
            elif str(direct_cfg.get("path") or "").strip():
                product = Product(
                    id=f"settings::{sku}",
                    sku=sku,
                    name=name,
                    print_file_path=str(direct_cfg.get("path") or "").strip(),
                )

        direct_pdf = str(direct_cfg.get("path") or "").strip()
        if product is not None and direct_pdf:
            # Title-specific generic SKUs must not mutate the shared product's
            # default PDF; the next invoice may refer to a different piece.
            product = replace(product, name=resolved_name or product.name, print_file_path=direct_pdf)

        return PieceBlock(
            sku=sku,
            name=resolved_name or name,
            qty_needed=max(1, int(qty or 1)),
            note=note,
            is_unreleased=is_unreleased,
            print_profile_id=str(direct_cfg.get("profile_id") or "").strip(),
            print_plan=_normalize_print_plan(direct_cfg.get("print_plan")),
            product=product,
            stock_status=self._stock_status_for_product(sku, product),
        )

    def _stock_status_for_product(self, sku: str, product: Product | None) -> StockStatus | None:
        if self._hub is not None:
            return self._hub_stock_status(sku, product)
        if product is None:
            return self._fetch_stock_by_sku_safe(sku)
        if product.is_digital:
            return StockStatus(
                sku=product.sku,
                product_name=product.name,
                is_digital=True,
                on_hand=0,
                min_stock_target=0,
                reprint_batch_qty=0,
            )
        if not product.stock_enabled:
            return None
        if not product.sevdesk_part_id:
            return self._fetch_stock_by_sku_safe(sku)
        on_hand = self._cached_stock(product.sevdesk_part_id)
        if on_hand is None:
            return None
        return StockStatus(
            sku=product.sku,
            product_name=product.name,
            is_digital=False,
            on_hand=on_hand,
            min_stock_target=product.print_rule.min_stock_target,
            reprint_batch_qty=product.print_rule.reprint_batch_qty,
        )

    def _hub_stock_status(self, sku: str, product: Product | None) -> StockStatus | None:
        if self._hub is None or product is None:
            return None
        resolved = self._hub.resolve_variant_by_sku(sku)
        if resolved is None or not resolved.variant.stock_enabled:
            return None
        rule = self._hub.available_rules([resolved.variant.id]).get(resolved.variant.id)
        if rule is None:
            return None
        return StockStatus(
            sku=sku, product_name=product.name, is_digital=product.is_digital,
            on_hand=rule[0],
            min_stock_target=product.print_rule.min_stock_target,
            reprint_batch_qty=rule[1],
            print_mode=str(resolved.variant.attributes.get("print_mode") or rule[2]),
        )

    def _fetch_stock_by_sku_safe(self, sku: str) -> StockStatus | None:
        """Read a SKU from the bulk snapshot without adding a network request."""
        try:
            part = self._cached_part_by_sku(sku)
            if part is None:
                return None
            if not part.stock_enabled:
                return StockStatus(
                    sku=sku,
                    product_name=part.name,
                    is_digital=True,
                    on_hand=0,
                    min_stock_target=0,
                    reprint_batch_qty=0,
                )
            # Use default print rule values for unknown products
            return StockStatus(
                sku=sku,
                product_name=part.name,
                is_digital=False,
                on_hand=part.stock_qty,
                min_stock_target=5,  # sensible default
                reprint_batch_qty=3,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("_fetch_stock_by_sku_safe(%r) failed: %s", sku, exc)
            return None

    def _cached_part_by_sku(self, sku: str) -> SevdeskPart | None:
        cached_lookup = getattr(self._part_client, "get_cached_part_by_sku", None)
        if callable(cached_lookup):
            return cast(SevdeskPart | None, cached_lookup(sku))
        # Test doubles and legacy adapters retain the historical behaviour.
        return self._part_client.find_part_by_sku(sku)

    def _cached_stock(self, sevdesk_part_id: str) -> int | None:
        cached_lookup = getattr(self._part_client, "get_cached_part_stock", None)
        if callable(cached_lookup):
            value = cached_lookup(sevdesk_part_id)
            return int(value) if isinstance(value, int) else None
        # Compatibility fallback for legacy callers.  Production PartClient
        # always exposes the cache-only method above.
        return self._fetch_stock_safe(sevdesk_part_id)

    def _fetch_stock_safe(self, sevdesk_part_id: str) -> int:
        try:
            return self._part_client.get_part_stock(sevdesk_part_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Could not fetch stock for sevDesk Part %s: %s", sevdesk_part_id, exc
            )
            return -1
