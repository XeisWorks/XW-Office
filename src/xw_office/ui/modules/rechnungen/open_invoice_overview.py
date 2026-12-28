"""Open-invoice overview calculation for the Rechnungen view."""
from __future__ import annotations

import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.products.catalog import StockStatus, split_unreleased_titles
from xw_office.services.products.print_decision import PieceBlock
from xw_office.repositories.product_hub import ResolvedSku
from xw_office.services.product_hub.inventory_policy import (
    PrintPlan, StockAvailability, build_print_plan, resolve_article_kind,
)
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.wix.client import WixOrdersClient

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PrintProductAggregate:
    """One cross-invoice product line shown below the open-invoice summary."""

    sku: str
    title: str
    description: str
    quantity: int
    category_label: str = ""
    ordered_quantity: int | None = None
    on_hand: int | None = None
    planned_for_other: int = 0
    from_stock: int = 0
    print_quantity: int | None = None
    disposition: str = ""
    article_kind: str = "external_print"


def _ordered(item: PrintProductAggregate) -> int:
    value = item.ordered_quantity if item.ordered_quantity is not None else item.quantity
    return max(0, int(value or 0))


def _sku(item: PrintProductAggregate) -> str:
    return str(item.sku or "").strip().upper()


def apply_guided_profile(block: PieceBlock, resolved: ResolvedSku, rule: tuple[int, int, str]) -> None:
    product = block.product
    variant, hub_product = resolved.variant, resolved.product
    if product is None or resolved.matched_via != "sku":
        return
    kind = resolve_article_kind(variant, hub_product)
    if kind not in ("pod", "external_print"):
        return
    if not all((variant.active, variant.stock_enabled, hub_product.active,
                hub_product.status == "live", hub_product.product_type == "physical")):
        return
    block.product = replace(product, article_kind=kind, stock_enabled=True)
    block.stock_status = StockStatus(
        sku=block.sku, product_name=product.name, is_digital=False, on_hand=rule[0],
        min_stock_target=product.print_rule.min_stock_target, reprint_batch_qty=rule[1],
        print_mode=str(variant.attributes.get("print_mode") or rule[2]),
    )


def guided_profiles(blocks: list[PieceBlock]) -> dict[str, tuple[str, StockStatus]]:
    """Do not combine distinct print configurations under a shared SKU."""
    profiles: dict[str, tuple[str, StockStatus]] = {}
    configs: dict[str, tuple[object, ...]] = {}
    blocked: set[str] = set()
    for block in blocks:
        sku = block.sku.strip().upper()
        if not sku or block.product is None or block.stock_status is None:
            blocked.add(sku)
            continue
        profile = (block.product.article_kind, block.stock_status)
        config = (block.product.print_file_path, block.print_profile_id, block.print_plan)
        if (profiles.get(sku, profile), configs.get(sku, config)) != (profile, config):
            blocked.add(sku)
        profiles[sku] = profile
        configs[sku] = config
    return {sku: profile for sku, profile in profiles.items() if sku not in blocked}


def plan_guided_products(
    products: list[PrintProductAggregate], profiles: dict[str, tuple[str, StockStatus]],
) -> list[PrintProductAggregate]:
    """Allocate shelf copies first. A shared SKU has at most one production row."""
    demand: dict[str, int] = defaultdict(int)
    for item in products:
        demand[_sku(item)] += _ordered(item)
    plans = {sku: _guided_plan(demand[sku], kind, stock) for sku, (kind, stock) in profiles.items()}
    used: dict[str, int] = defaultdict(int)
    assigned: set[str] = set()
    rows = []
    for item in products:
        sku = _sku(item)
        plan = plans.get(sku)
        if plan is None or sku == "XW-010":
            rows.append(replace(item, quantity=0, ordered_quantity=_ordered(item), print_quantity=None,
                                from_stock=0, on_hand=None, disposition="Prüfen"))
            continue
        row = _guided_row(item, plan, used[sku], sku in assigned)
        used[sku] += row.from_stock
        if row.print_quantity:
            assigned.add(sku)
        rows.append(row)
    return rows


def _guided_plan(demand: int, kind: str, stock: StockStatus) -> PrintPlan:
    minimum = 1 if stock.print_mode == "exact" else stock.reprint_batch_qty
    return build_print_plan(
        article_kind=kind, demand=demand, availability=StockAvailability(stock.on_hand, 0),
        pod_batch_qty=minimum, minimum_qty=None if stock.print_mode == "multiple" else minimum,
    )


def _guided_row(item: PrintProductAggregate, plan: PrintPlan, used: int, assigned: bool) -> PrintProductAggregate:
    ordered = _ordered(item)
    from_stock = min(ordered, plan.consume_from_stock - used)
    production = plan.print_qty if ordered > from_stock and not assigned else 0
    disposition = _disposition(plan) if ordered > from_stock else "aus_lager"
    if assigned and ordered > from_stock:
        disposition = "im Sammeldruck enthalten"
    return replace(
        item, quantity=production, ordered_quantity=ordered, on_hand=plan.available_before,
        planned_for_other=used, from_stock=from_stock, print_quantity=production,
        disposition=disposition, article_kind=plan.article_kind.value,
    )


def _disposition(plan: PrintPlan) -> str:
    return {
        "digital": "digital", "lager": "aus_lager", "replenishment": "nachbestellen",
        "minimum": "lager_und_pod_druck", "pod_batch": "lager_und_pod_druck",
    }[plan.reason]


def plan_open_print_products(
    products: list[PrintProductAggregate],
    *,
    stock_by_sku: dict[str, int],
    article_kind_by_sku: dict[str, str] | None = None,
    batch_size: int = 3,
    minimum_by_sku: dict[str, int] | None = None,
    multiples: set[str] | None = None,
) -> list[PrintProductAggregate]:
    """Allocate open demand once across finite stock and POD print batches."""
    if batch_size < 1:
        raise ValueError("batch_size muss positiv sein")
    remaining_stock = {str(key).strip().upper(): max(0, int(value)) for key, value in stock_by_sku.items()}
    starting_stock = dict(remaining_stock)
    kinds = {str(key).strip().upper(): str(value or "external_print").strip().lower() for key, value in (article_kind_by_sku or {}).items()}
    planned: list[PrintProductAggregate] = []
    for item in products:
        sku = _sku(item)
        ordered = _ordered(item)
        kind = kinds.get(sku, item.article_kind or "external_print")
        available = remaining_stock.get(sku, item.on_hand)
        if available is None:
            planned.append(replace(item, ordered_quantity=ordered, article_kind=kind))
            continue
        available = max(0, int(available))
        if sku not in starting_stock:
            starting_stock[sku] = available
        planned_for_other = max(0, int(starting_stock[sku]) - available)
        minimum = (minimum_by_sku or {}).get(sku)
        plan = build_print_plan(
            article_kind=kind, demand=ordered, availability=StockAvailability(available, 0),
            pod_batch_qty=minimum or batch_size, minimum_qty=None if sku in (multiples or set()) else minimum,
        )
        print_qty = plan.print_qty
        disposition = _disposition(plan)
        from_stock = plan.consume_from_stock
        remaining_stock[sku] = max(0, available - from_stock + print_qty - plan.shortage)
        planned.append(
            replace(
                item,
                quantity=print_qty,
                ordered_quantity=ordered,
                on_hand=available,
                planned_for_other=planned_for_other,
                from_stock=from_stock,
                print_quantity=print_qty,
                disposition=disposition,
                article_kind=kind,
            )
        )
    return planned


@dataclass(frozen=True)
class UnreleasedAssignment:
    """One Wix unreleased-title field mapped to its shipping recipient."""

    title: str
    shipping_name: str
    order_reference: str = ""


@dataclass(frozen=True)
class BuyerNote:
    """One buyer message shown alongside the print and unreleased work."""

    customer_name: str
    note: str
    order_reference: str = ""
    source: str = "unknown"
    source_label: str = "Quelle unbekannt"


@dataclass(frozen=True)
class OpenInvoiceOverview:
    """Counts shown in the OFFENE RECHNUNGEN box."""

    key: str
    total: int
    with_ref: int
    physical: int
    digital: int
    unknown: int
    with_note: int
    plc: int
    complete: bool
    cache_updates: dict[str, bool] = field(default_factory=dict)
    print_products: list[PrintProductAggregate] = field(default_factory=list)
    buyer_notes: list[BuyerNote] = field(default_factory=list)
    unreleased_assignments: list[UnreleasedAssignment] = field(default_factory=list)
    seq: int = 0

    @property
    def suffix(self) -> str:
        return "+" if self.unknown else ""


def open_invoice_overview_key(summaries: list[InvoiceSummary]) -> str:
    """Stable cache key that changes when the visible open-invoice set changes."""
    return "|".join(
        sorted(
            f"{str(summary.id or '').strip()}:"
            f"{summary.order_reference.strip()}:"
            f"{summary.buyer_note.strip()}"
            for summary in summaries
        )
    )


def overview_from_visible_summaries(
    summaries: list[InvoiceSummary],
    *,
    digital_cache: dict[str, bool],
    wix_client: WixOrdersClient | None = None,
    sku_filter: Callable[[str], bool] | None = None,
    include_print_products: bool = True,
) -> OpenInvoiceOverview:
    """Build the immediate UI result from already-loaded sevDesk rows and cache."""
    total = len(summaries)
    with_ref = 0
    physical = 0
    digital = 0
    with_note = 0
    plc = 0
    known_refs: set[str] = set()
    cache_updates: dict[str, bool] = {}
    products = _ProductAccumulator(sku_filter=sku_filter) if include_print_products else None
    buyer_notes = _BuyerNoteAccumulator()
    unreleased = _UnreleasedAccumulator()
    for summary in summaries:
        ref = str(summary.order_reference or "").strip()
        buyer_note = str(summary.buyer_note or "").strip()
        has_note = bool(buyer_note)
        has_plc = summary.has_plc_label_candidate()
        if ref:
            with_ref += 1
            cached_digital = digital_cache.get(ref) if ref in digital_cache else None
            if cached_digital is None and wix_client is not None:
                cached_digital = _cached_reference_digital_only(wix_client, ref)
                if cached_digital is not None:
                    cache_updates[ref] = cached_digital
            if cached_digital is not None and ref not in known_refs:
                known_refs.add(ref)
                if cached_digital:
                    digital += 1
                else:
                    physical += 1
                    if products is not None:
                        cached_items = _cached_order_line_items(wix_client, ref) if wix_client is not None else None
                        if cached_items is not None:
                            products.add_items(cached_items)
                            unreleased.add_items(
                                cached_items,
                                shipping_name=_cached_order_shipping_name(wix_client, ref),
                                order_reference=ref,
                            )
            cached_note = _cached_order_buyer_note(wix_client, ref) if wix_client is not None else ""
            if cached_note:
                has_note = True
                has_plc = has_plc or note_has_plc_label_hint(cached_note)
            customer_name = _cached_order_customer_name(wix_client, ref) or str(summary.contact_name or "").strip()
            buyer_notes.add(customer_name, buyer_note, ref, source="sevdesk_invoice", source_label="sevDesk-Rechnung")
            buyer_notes.add(customer_name, cached_note, ref, source="wix_order", source_label="Wix-Bestellung")
        elif buyer_note:
            buyer_notes.add(
                str(summary.contact_name or "").strip(),
                buyer_note,
                "",
                source="sevdesk_invoice",
                source_label="sevDesk-Rechnung",
            )
        if has_note:
            with_note += 1
        if has_plc:
            plc += 1
    unknown = max(0, with_ref - len(known_refs))
    return OpenInvoiceOverview(
        key=open_invoice_overview_key(summaries),
        total=total,
        with_ref=with_ref,
        physical=physical,
        digital=digital,
        unknown=unknown,
        with_note=with_note,
        plc=plc,
        complete=unknown == 0,
        cache_updates=cache_updates,
        print_products=products.to_list() if products is not None else [],
        buyer_notes=buyer_notes.to_list(),
        unreleased_assignments=unreleased.to_list(),
    )


def unknown_open_invoice_summaries(
    summaries: list[InvoiceSummary],
    *,
    digital_cache: dict[str, bool],
    wix_client: WixOrdersClient | None,
) -> list[InvoiceSummary]:
    """Return only references that have no usable local digital classification."""
    unknown: list[InvoiceSummary] = []
    seen_refs: set[str] = set()
    for summary in summaries:
        ref = str(summary.order_reference or "").strip()
        if not ref or ref in seen_refs:
            continue
        seen_refs.add(ref)
        cached = digital_cache.get(ref) if ref in digital_cache else None
        if cached is None and wix_client is not None:
            cached = _cached_reference_digital_only(wix_client, ref)
        if cached is None:
            unknown.append(summary)
    return unknown


def resolve_open_invoice_overview(
    summaries: list[InvoiceSummary],
    *,
    seq: int,
    invoice_service: InvoiceProcessingService,
    wix_client: WixOrdersClient,
    digital_cache: dict[str, bool] | None = None,
    sku_filter: Callable[[str], bool] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> OpenInvoiceOverview:
    """Resolve Wix-backed overview values without blocking the UI thread."""
    known_digital = dict(digital_cache or {})
    has_wix_credentials = wix_client.has_credentials()
    physical = 0
    digital = 0
    unknown = 0
    with_ref = 0
    with_note = 0
    plc = 0
    products = _ProductAccumulator(sku_filter=sku_filter)
    buyer_notes = _BuyerNoteAccumulator()
    unreleased = _UnreleasedAccumulator()

    def resolve(summary: InvoiceSummary) -> dict[str, object]:
        if check_cancelled is not None:
            check_cancelled()
        return _resolve_one_summary(
            summary,
            invoice_service=invoice_service,
            wix_client=wix_client,
            known_digital=known_digital,
            has_wix_credentials=has_wix_credentials,
        )

    # Each row is an independent, network-bound Wix lookup (digital-only check
    # plus line items). Resolving them concurrently instead of one-by-one is
    # what actually shortens the wait for the real print-product list.
    if len(summaries) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(summaries))) as executor:
            rows = list(executor.map(resolve, summaries))
    else:
        rows = [resolve(summary) for summary in summaries]

    cache_updates: dict[str, bool] = {}
    products_complete = True
    for row in rows:
        if check_cancelled is not None:
            check_cancelled()
        if row["has_ref"]:
            with_ref += 1
        if row["unknown"]:
            unknown += 1
        elif row["has_ref"]:
            is_digital = bool(row["digital"])
            ref = str(row["ref"])
            cache_updates[ref] = is_digital
            if is_digital:
                digital += 1
            else:
                physical += 1
                if not row["items"]:
                    products_complete = False
                products.add_items(row["items"])
                unreleased.add_items(
                    row["items"],
                    shipping_name=str(row.get("shipping_name") or "").strip(),
                    order_reference=str(row.get("ref") or "").strip(),
                )
        if row["buyer_note"]:
            with_note += 1
            buyer_notes.add(
                str(row.get("customer_name") or "").strip(),
                str(row["buyer_note"] or "").strip(),
                str(row.get("ref") or "").strip(),
                source=str(row.get("note_source") or "wix_order"),
                source_label=str(row.get("note_source_label") or "Wix-Bestellung"),
            )
        if row["has_plc"]:
            plc += 1

    return OpenInvoiceOverview(
        key=open_invoice_overview_key(summaries),
        total=len(summaries),
        with_ref=with_ref,
        physical=physical,
        digital=digital,
        unknown=unknown,
        with_note=with_note,
        plc=plc,
        complete=unknown == 0 and products_complete,
        cache_updates=cache_updates,
        print_products=products.to_list(),
        buyer_notes=buyer_notes.to_list(),
        unreleased_assignments=unreleased.to_list(),
        seq=seq,
    )


def _resolve_one_summary(
    summary: InvoiceSummary,
    *,
    invoice_service: InvoiceProcessingService,
    wix_client: WixOrdersClient,
    known_digital: dict[str, bool],
    has_wix_credentials: bool,
) -> dict[str, object]:
    ref = str(summary.order_reference or "").strip()
    buyer_note = str(summary.buyer_note or "").strip()
    has_plc = summary.has_plc_label_candidate()
    items: list[Any] = []
    if not ref:
        return {
            "ref": "",
            "has_ref": False,
            "digital": False,
            "unknown": False,
            "buyer_note": buyer_note,
            "has_plc": has_plc,
            "items": items,
            "shipping_name": "",
            "customer_name": str(summary.contact_name or "").strip(),
        }
    is_digital: bool | None = known_digital.get(ref)
    if is_digital is None:
        is_digital = _cached_reference_digital_only(wix_client, ref)
    if is_digital is not None:
        # A warm row must stay cache-only.  The regular InvoiceProcessingService
        # offers this accessor; the fallback keeps lightweight legacy stubs
        # compatible with this pure resolver.
        buyer_note, has_plc = _cached_hint_context(
            invoice_service,
            ref,
            buyer_note=buyer_note,
            has_plc=has_plc,
        )
    if is_digital is None and has_wix_credentials:
        buyer_note, has_plc = _resolve_hint_context(
            invoice_service,
            ref,
            buyer_note=buyer_note,
            has_plc=has_plc,
        )
        try:
            is_digital = bool(wix_client.is_reference_digital_only(ref))
        except Exception as exc:  # noqa: BLE001 - overview must stay partial.
            logger.debug("Open overview digital lookup failed ref=%s: %s", ref, exc)
    if is_digital is False:
        cached_items = _cached_order_line_items(wix_client, ref)
        if cached_items is not None:
            items = cached_items
        elif has_wix_credentials:
            # A cached delivery classification does not prove that the
            # line items are available. Resolve them for a complete run.
            items = _order_line_items(wix_client, ref, has_wix_credentials=has_wix_credentials)
    shipping_name = ""
    if any(bool(getattr(item, "is_unreleased", False)) for item in items):
        shipping_name = _order_shipping_name(
            wix_client,
            ref,
            has_wix_credentials=has_wix_credentials,
        )
    return {
        "ref": ref,
        "has_ref": True,
        "digital": bool(is_digital),
        "unknown": is_digital is None,
        "buyer_note": buyer_note,
        "note_source": "sevdesk_invoice" if str(summary.buyer_note or "").strip() else "wix_order",
        "note_source_label": "sevDesk-Rechnung" if str(summary.buyer_note or "").strip() else "Wix-Bestellung",
        "has_plc": has_plc,
        "items": items,
        "shipping_name": shipping_name,
        "customer_name": _cached_order_customer_name(wix_client, ref) or str(summary.contact_name or "").strip(),
    }


def _resolve_hint_context(
    invoice_service: InvoiceProcessingService,
    reference: str,
    *,
    buyer_note: str,
    has_plc: bool,
) -> tuple[str, bool]:
    try:
        hints = invoice_service.resolve_invoice_list_hints(reference)
    except Exception as exc:  # noqa: BLE001 - overview must not break the list.
        logger.debug("Open overview hint lookup failed ref=%s: %s", reference, exc)
        return buyer_note, has_plc
    hint_note = str(getattr(hints, "buyer_note", "") or "").strip()
    return buyer_note or hint_note, has_plc or note_has_plc_label_hint(hint_note)


def _cached_hint_context(
    invoice_service: InvoiceProcessingService,
    reference: str,
    *,
    buyer_note: str,
    has_plc: bool,
) -> tuple[str, bool]:
    resolver = getattr(invoice_service, "get_cached_invoice_list_hints", None)
    if not callable(resolver):
        return _resolve_hint_context(
            invoice_service,
            reference,
            buyer_note=buyer_note,
            has_plc=has_plc,
        )
    try:
        hints = resolver(reference)
    except Exception as exc:  # noqa: BLE001 - overview must stay partial.
        logger.debug("Open overview cached hint lookup failed ref=%s: %s", reference, exc)
        return buyer_note, has_plc
    hint_note = str(getattr(hints, "buyer_note", "") or "").strip()
    return buyer_note or hint_note, has_plc or note_has_plc_label_hint(hint_note)


def note_has_plc_label_hint(note: object) -> bool:
    hay = str(note or "").strip().lower()
    if not hay:
        return False
    return any(
        token in hay
        for token in (
            "plc",
            "post label center",
            "postlabelcenter",
            "shipping label",
            "versandlabel",
        )
    )


def _separate_piece_titles(item: object, sku: str, qty: int) -> list[str]:
    """Return one title per ordered piece for a multi-title XW-010 line item.

    Mirrors ``PrintDecisionEngine._expand_multi_title_items``: only split when
    the number of titles equals the ordered quantity, so no title is silently
    assigned to the wrong print file.
    """
    if sku != "XW-010" or not bool(getattr(item, "is_unreleased", False)):
        return []
    raw_titles = getattr(item, "custom_piece_titles", None)
    if not isinstance(raw_titles, list):
        return []
    titles = split_unreleased_titles([str(title or "") for title in raw_titles], qty)
    return titles if len(titles) > 1 and len(titles) == qty else []


class _ProductAccumulator:
    def __init__(
        self,
        *,
        sku_filter: Callable[[str], bool] | None = None,
    ) -> None:
        self._rows: dict[tuple[str, str, str, str], int] = defaultdict(int)
        self._sku_filter = sku_filter

    def add_items(self, items: object) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            sku = str(getattr(item, "sku", "") or "").strip().upper()
            if self._sku_filter is not None and not self._sku_filter(sku):
                continue
            description = str(getattr(item, "note", "") or "").strip()
            category_label = str(getattr(item, "category_label", "") or "").strip()
            try:
                qty = max(1, int(getattr(item, "qty", 1) or 1))
            except (TypeError, ValueError):
                qty = 1
            piece_titles = _separate_piece_titles(item, sku, qty)
            if piece_titles:
                # One row per piece, each keeping the full order description.
                for piece_title in piece_titles:
                    self._rows[(sku, piece_title, description, category_label)] += 1
                continue
            title = str(getattr(item, "name", "") or "").strip() or sku or "Unbenanntes Produkt"
            self._rows[(sku, title, description, category_label)] += qty

    def to_list(self) -> list[PrintProductAggregate]:
        rows = [
            PrintProductAggregate(
                sku=sku,
                title=title,
                description=description,
                category_label=category_label,
                quantity=quantity,
            )
            for (sku, title, description, category_label), quantity in self._rows.items()
        ]
        return sorted(
            rows,
            key=lambda row: (
                row.title.casefold(),
                row.description.casefold(),
                row.category_label.casefold(),
                row.sku,
            ),
        )


class _UnreleasedAccumulator:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str], UnreleasedAssignment] = {}

    def add_items(
        self,
        items: object,
        *,
        shipping_name: str,
        order_reference: str,
    ) -> None:
        if not isinstance(items, list):
            return
        recipient = str(shipping_name or "").strip() or "Versandname nicht verfügbar"
        reference = str(order_reference or "").strip()
        for item in items:
            if not bool(getattr(item, "is_unreleased", False)):
                continue
            custom_titles = getattr(item, "custom_piece_titles", None)
            try:
                quantity = max(1, int(getattr(item, "qty", 1) or 1))
            except (TypeError, ValueError):
                quantity = 1
            titles = split_unreleased_titles(
                [str(title or "") for title in custom_titles]
                if isinstance(custom_titles, list)
                else [],
                quantity,
            )
            if not titles:
                raw_title = str(getattr(item, "name", "") or "").strip()
                titles = split_unreleased_titles([raw_title], quantity)
            if not titles:
                titles = ["Titel und sonstige Bemerkungen nicht verfügbar"]
            for title in titles:
                key = (title.casefold(), recipient.casefold(), reference.casefold())
                self._rows[key] = UnreleasedAssignment(
                    title=title,
                    shipping_name=recipient,
                    order_reference=reference,
                )

    def to_list(self) -> list[UnreleasedAssignment]:
        return sorted(
            self._rows.values(),
            key=lambda row: (
                row.shipping_name.casefold(),
                row.title.casefold(),
                row.order_reference.casefold(),
            ),
        )


class _BuyerNoteAccumulator:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str, str], BuyerNote] = {}

    def add(
        self,
        customer_name: object,
        note: object,
        order_reference: object,
        *,
        source: str = "unknown",
        source_label: str = "Quelle unbekannt",
    ) -> None:
        text = " ".join(str(note or "").split())
        if not text:
            return
        customer = " ".join(str(customer_name or "").split()) or "Käufer nicht verfügbar"
        reference = str(order_reference or "").strip()
        source_key = str(source or "unknown").strip() or "unknown"
        key = (customer.casefold(), text.casefold(), reference.casefold(), source_key.casefold())
        self._rows[key] = BuyerNote(
            customer_name=customer,
            note=text,
            order_reference=reference,
            source=source_key,
            source_label=str(source_label or "Quelle unbekannt").strip() or "Quelle unbekannt",
        )

    def to_list(self) -> list[BuyerNote]:
        return sorted(
            self._rows.values(),
            key=lambda row: (
                row.customer_name.casefold(),
                row.order_reference.casefold(),
                row.note.casefold(),
            ),
        )


def _cached_reference_digital_only(wix_client: WixOrdersClient, reference: str) -> bool | None:
    resolver = getattr(wix_client, "get_cached_reference_digital_only", None)
    if not callable(resolver):
        return None
    try:
        value = resolver(reference)
    except Exception as exc:  # noqa: BLE001 - cache must never break overview.
        logger.debug("Cached digital lookup failed ref=%s: %s", reference, exc)
        return None
    return value if isinstance(value, bool) else None


def _cached_order_buyer_note(wix_client: WixOrdersClient | None, reference: str) -> str:
    resolver = getattr(wix_client, "get_cached_order_buyer_note", None)
    if not callable(resolver):
        return ""
    try:
        return str(resolver(reference) or "").strip()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Cached buyer-note lookup failed ref=%s: %s", reference, exc)
        return ""


def _cached_order_customer_name(wix_client: WixOrdersClient | None, reference: str) -> str:
    resolver = getattr(wix_client, "get_cached_order_summary", None)
    if not callable(resolver):
        return ""
    try:
        summary = resolver(reference)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Cached customer-name lookup failed ref=%s: %s", reference, exc)
        return ""
    if not isinstance(summary, dict):
        return ""
    return str(summary.get("wix_customer_name") or "").strip()


def _cached_order_line_items(wix_client: WixOrdersClient | None, reference: str) -> list[Any] | None:
    resolver = getattr(wix_client, "get_cached_order_line_items", None)
    if not callable(resolver):
        return None
    try:
        items = resolver(reference)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Cached line-item lookup failed ref=%s: %s", reference, exc)
        return None
    return items if isinstance(items, list) else None


def _cached_order_shipping_name(wix_client: WixOrdersClient | None, reference: str) -> str:
    resolver = getattr(wix_client, "get_cached_order_summary", None)
    if not callable(resolver):
        return ""
    try:
        summary = resolver(reference)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Cached shipping-name lookup failed ref=%s: %s", reference, exc)
        return ""
    if not isinstance(summary, dict):
        return ""
    return str(summary.get("wix_shipping_name") or "").strip()


def _order_shipping_name(
    wix_client: WixOrdersClient,
    reference: str,
    *,
    has_wix_credentials: bool,
) -> str:
    cached = _cached_order_shipping_name(wix_client, reference)
    if cached or not has_wix_credentials:
        return cached
    resolver = getattr(wix_client, "resolve_order_summary", None)
    if not callable(resolver):
        return ""
    try:
        summary = resolver(reference)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Shipping-name lookup failed ref=%s: %s", reference, exc)
        return ""
    if not isinstance(summary, dict):
        return ""
    return str(summary.get("wix_shipping_name") or "").strip()


def _order_line_items(
    wix_client: WixOrdersClient,
    reference: str,
    *,
    has_wix_credentials: bool,
) -> list[Any]:
    cached = _cached_order_line_items(wix_client, reference)
    if cached is not None:
        return cached
    if not has_wix_credentials:
        return []
    try:
        items = wix_client.fetch_order_line_items(reference)
    except Exception as exc:  # noqa: BLE001 - product list is supplementary.
        logger.debug("Open overview line-item lookup failed ref=%s: %s", reference, exc)
        return []
    return items if isinstance(items, list) else []


def overview_payload_from_object(payload: object) -> OpenInvoiceOverview | None:
    if isinstance(payload, OpenInvoiceOverview):
        return payload
    if not isinstance(payload, dict):
        return None
    cache_updates_raw = payload.get("cache_updates")
    cache_updates: dict[str, bool] = {}
    if isinstance(cache_updates_raw, dict):
        cache_updates = {str(key): bool(value) for key, value in cache_updates_raw.items()}
    unreleased_raw = payload.get("unreleased_assignments")
    unreleased_assignments: list[UnreleasedAssignment] = []
    if isinstance(unreleased_raw, list):
        for row in unreleased_raw:
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or "").strip()
            shipping_name = str(row.get("shipping_name") or "").strip()
            if title:
                unreleased_assignments.append(
                    UnreleasedAssignment(
                        title=title,
                        shipping_name=shipping_name,
                        order_reference=str(row.get("order_reference") or "").strip(),
                    )
                )
    notes_raw = payload.get("buyer_notes")
    buyer_notes: list[BuyerNote] = []
    if isinstance(notes_raw, list):
        for row in notes_raw:
            if not isinstance(row, dict):
                continue
            note = str(row.get("note") or "").strip()
            if note:
                buyer_notes.append(
                    BuyerNote(
                        customer_name=str(row.get("customer_name") or "").strip(),
                        note=note,
                        order_reference=str(row.get("order_reference") or "").strip(),
                        source=str(row.get("source") or "unknown").strip() or "unknown",
                        source_label=str(row.get("source_label") or "Quelle unbekannt").strip() or "Quelle unbekannt",
                    )
                )
    return OpenInvoiceOverview(
        key=str(payload.get("overview_key") or payload.get("key") or ""),
        total=_int_value(payload.get("total")),
        with_ref=_int_value(payload.get("with_ref")),
        physical=_int_value(payload.get("physical")),
        digital=_int_value(payload.get("digital")),
        unknown=_int_value(payload.get("unknown")),
        with_note=_int_value(payload.get("with_note")),
        plc=_int_value(payload.get("plc")),
        complete=not bool(payload.get("unknown")),
        cache_updates=cache_updates,
        print_products=[],
        buyer_notes=buyer_notes,
        unreleased_assignments=unreleased_assignments,
        seq=_int_value(payload.get("seq")),
    )


def _int_value(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
