"""Approval and confirmed physical output for an internal START."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from PySide6.QtWidgets import QMessageBox, QWidget

from xw_office.services.inventory import InventoryService, StartPreflight
from xw_office.ui.modules.rechnungen.pack_list import (
    allocate_pack as allocate_pack, order_lines, pack_text as pack_text,
)
from xw_office.services.product_hub.inventory import InventoryAlertDetail, InventoryV2Service
from xw_office.services.product_hub.inventory_policy import START_LOCK
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.products.print_decision import PrintDecisionEngine
from xw_office.ui.modules.rechnungen.product_print_controller import InvoiceProductPrintController
from xw_office.services.printing.planned_pdf_printer import print_pdf_by_plan
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.inventory.service import StartDecision
from xw_office.ui.modules.rechnungen.product_print_controller import ProductPdfPreparationError
import fitz  # type: ignore[import-untyped]


@dataclass
class Production:
    printed: dict[str, int] = field(default_factory=dict)
    issues: dict[str, str] = field(default_factory=dict)


def defer_unavailable(preflight: StartPreflight, inventory: InventoryService) -> StartPreflight:
    """Keep whole invoices together. Replan POD quantities after exclusions."""
    limits = {d.sku: d.on_hand_qty for d in preflight.decisions if d.missing_qty and not d.will_print}
    limits.update(dict.fromkeys(preflight.review_skus, 0))
    if not limits:
        return preflight
    eligible, deferred = _covered_invoices(preflight, limits)
    if not deferred:
        raise ValueError("Druckereiware fehlt. Belegzuordnung prüfen.")
    totals = _totals(eligible)
    current = inventory.build_start_preflight(preflight.open_invoice_count - len(deferred), requirements=totals)
    return replace(
        preflight, decisions=current.decisions, invoice_requirements=eligible, deferred_stock_ids=tuple(deferred),
        deferred_requirements={key: preflight.invoice_requirements[key] for key in deferred},
        missing_position_data=current.missing_position_data, open_invoice_count=current.open_invoice_count,
    )


def _totals(requirements: dict[str, dict[str, int]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for _, sku, qty in order_lines(requirements):
        totals[sku] = totals.get(sku, 0) + qty
    return totals


def _covered_invoices(
    preflight: StartPreflight, limits: dict[str, int],
) -> tuple[dict[str, dict[str, int]], list[str]]:
    eligible = {}
    deferred = []
    for key, items in preflight.invoice_requirements.items():
        if any(items.get(sku, 0) > free for sku, free in limits.items()):
            deferred.append(key)
            continue
        eligible[key] = items
        for sku in limits.keys() & items.keys():
            limits[sku] -= items[sku]
    return eligible, deferred


def after_production(preflight: StartPreflight, printed: dict[str, int]) -> StartPreflight:
    """Keep the original plan for packing, but release only fully covered invoices."""
    limits = {
        d.sku: d.on_hand_qty + printed.get(d.sku, 0)
        for d in preflight.decisions if d.will_print and printed.get(d.sku, 0) < d.missing_qty
    }
    limits.update({d.sku: 0 for d in preflight.decisions if d.sku in preflight.review_skus})
    if not limits:
        return preflight
    eligible, deferred = _covered_invoices(preflight, limits)
    if not deferred:
        raise ValueError("Teildruck ohne eindeutige Belegzuordnung")
    return replace(
        preflight, invoice_requirements=eligible,
        deferred_stock_ids=(*preflight.deferred_stock_ids, *deferred),
        open_invoice_count=preflight.open_invoice_count - len(deferred),
    )


def approve(parent: QWidget, preflight: StartPreflight) -> bool:
    missing = [d for d in preflight.decisions if d.missing_qty]
    if not missing and not preflight.deferred_stock_ids:
        return True
    details = [
        f"{d.sku} · {d.final_print_qty} drucken · {d.final_print_qty - d.missing_qty} einlagern"
        if d.will_print else f"{d.sku} · {d.missing_qty} fehlen · Druckerei nachbestellen"
        for d in missing
    ]
    box = QMessageBox(parent)
    if preflight.deferred_stock_ids:
        details.append(f"{len(preflight.deferred_stock_ids)} Belege offen")
        details.extend(preflight.review_skus.values())
    box.setWindowTitle("START · Fehlmengen")
    box.setText("\n".join(details))
    box.setStandardButtons(QMessageBox.StandardButton.Cancel)
    if preflight.open_invoice_count <= 0:
        box.exec()
        return False
    action = "Fehlmengen drucken & fortsetzen" if any(d.will_print for d in missing) else "Versorgte Belege fortsetzen"
    confirm = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    box.exec()
    return box.clickedButton() == confirm


@dataclass(frozen=True)
class _PrintContext:
    container: Any
    engine: PrintDecisionEngine
    controller: InvoiceProductPrintController
    queue: PrintQueueService
    run_id: str


def replenish_alerts(container: Any, selected: list[InventoryAlertDetail], run_id: str) -> Production:
    """Revalidate the confirmed top-up while START and the worker are excluded."""
    inventory = container.resolve(InventoryService)
    if not inventory.master_enabled:
        raise ValueError("Interner Lagerbetrieb fehlt")
    with container.resolve(SettingKvRepository).advisory_lock(START_LOCK):
        current = {row.alert.id: row for row in container.resolve(InventoryV2Service).list_open_alert_details()}
        decisions = [_alert_decision(row, current.get(row.alert.id)) for row in selected]
        return _dispatch(container, inventory, decisions, run_id, lambda: False)


def _alert_decision(row: InventoryAlertDetail, live: InventoryAlertDetail | None) -> StartDecision:
    if live is None:
        raise ValueError(f"{row.sku}: Alarm prüfen")
    if live.kind != "pod" or live.suggested_order_quantity <= 0:
        raise ValueError(f"{row.sku}: Alarm prüfen")
    quantity = row.suggested_order_quantity
    if (live.sku, live.available, live.suggested_order_quantity) != (row.sku, row.available, quantity):
        raise ValueError(f"{row.sku}: Menge geändert. Bitte neu laden.")
    return StartDecision(row.sku, quantity, 0, quantity, quantity, True, "pod")


def produce_shortages(
    container: Any, inventory: InventoryService, preflight: StartPreflight,
    run_id: str, approved: bool, cancelled: Callable[[], bool],
) -> Production:
    decisions = _validated_decisions(inventory, preflight)
    if not decisions:
        return Production()
    if not approved:
        raise ValueError("Druckfreigabe fehlt")
    return _dispatch(container, inventory, decisions, run_id, cancelled)


def _validated_decisions(inventory: InventoryService, preflight: StartPreflight) -> list[StartDecision]:
    requirements = {d.sku: d.required_qty for d in preflight.decisions}
    current = inventory.build_start_preflight(preflight.open_invoice_count, requirements=requirements)
    if current.decisions != preflight.decisions:
        raise ValueError("Bestand oder Regel geändert. START erneut prüfen.")
    printable = []
    for decision in current.decisions:
        if decision.will_print:
            printable.append(decision)
        elif decision.missing_qty:
            raise ValueError("Druckereiware fehlt. Betroffene Belege zurückstellen.")
    return printable


def _dispatch(
    container: Any, inventory: InventoryService, decisions: list[StartDecision], run_id: str,
    cancelled: Callable[[], bool],
) -> Production:
    engine = container.resolve(PrintDecisionEngine)
    context = _PrintContext(
        container, engine, InvoiceProductPrintController(engine, inventory), container.resolve(PrintQueueService), run_id
    )
    return _produce(context, decisions, cancelled)


def _produce(context: _PrintContext, decisions: list[StartDecision], cancelled: Callable[[], bool]) -> Production:
    output = Production()
    for decision in decisions:
        sku = decision.sku
        if cancelled():
            output.issues[sku] = "START abgebrochen · Druck ausstehend"
            continue
        try:
            result = _produce_one(context, decision)
            _record_result(output, sku, result)
        except ProductPdfPreparationError:
            output.issues[sku] = "Druckdatei prüfen"
            continue
        except Exception:  # noqa: BLE001 - a claim may already have reached the printer
            output.issues[sku] = "Druck unklar · Ablage prüfen"
            continue
    return output


def _record_result(output: Production, sku: str, result: dict[str, object]) -> None:
    completed = int(str(result["quantity"]))
    if result.get("stock_warning") or result.get("stock_disabled"):
        output.issues[sku] = f"Druck bestätigt {completed} · Buchung offen"
    elif completed <= 0:
        output.issues[sku] = "Druck gesperrt · Ablage prüfen"
    else:
        output.printed[sku] = completed


def _produce_one(context: _PrintContext, decision: StartDecision) -> dict[str, object]:
    try:
        piece = context.engine.prepare_hub_piece(decision.sku, decision.final_print_qty)
    except ValueError as exc:
        raise ProductPdfPreparationError(str(exc)) from exc

    def dispatch() -> None:
        try:
            with fitz.open(str(piece.print_file_path)) as document:
                pages = len(document)
        except Exception as exc:
            raise ProductPdfPreparationError(f"{decision.sku}: PDF prüfen") from exc
        print_pdf_by_plan(
            str(piece.print_file_path), context.container.config.printing,
            print_plan=piece.print_plan, profile_id=piece.print_profile_id,
            copies=decision.final_print_qty, page_count=pages, print_queue=context.queue, wait=True,
        )

    return context.controller.execute(piece, decision.final_print_qty, invoice_ref=context.run_id, print_job=dispatch)
