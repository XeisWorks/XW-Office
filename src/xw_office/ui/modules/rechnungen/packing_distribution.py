"""Preserve the draft quantities when regrouping articles by weight."""
from __future__ import annotations

from typing import TYPE_CHECKING

from xw_office.services.plc import allocation

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


def draft(dialog: PlcLabelPrintDialog) -> list[allocation.Allocation]:
    if not dialog._workspace:
        return [allocation.Allocation(dialog._open_quantity_for_item(row, item), 0)
                for row, item in enumerate(item for item in dialog._packing_items if not item.is_digital)]
    try:
        return _combined(dialog)
    except ValueError as exc:
        dialog._status.setText(str(exc))
        return []


def confirm(dialog: PlcLabelPrintDialog, weights: list[float]) -> bool:
    from xw_office.ui.modules.rechnungen.shipping_workspace import confirm_distribution

    return not dialog._workspace or confirm_distribution(dialog, weights)


def _combined(dialog: PlcLabelPrintDialog) -> list[allocation.Allocation]:
    state = dialog._snapshot_parcel_state()
    if state is None:
        raise ValueError("Paketaufteilung fehlt")
    combined = []
    for row in state[0]:
        cells = [allocation.parse(value) for value in row]
        combined.append(allocation.Allocation(sum(cell.base for cell in cells), sum(cell.bonus for cell in cells)))
    # Empty destination packages are allowed during editing, but the complete draft must be valid.
    allocation.validate([[cell] for cell in combined], dialog._packing_open_quantities,
                        dialog._is_b2b_packing_order(), dialog._context.bonus_limit)
    return combined


def show_estimates(dialog: PlcLabelPrintDialog, weights: list[float], reserve: float) -> None:
    edits = dialog._parcel_weight_edits or [dialog._weight_edit]
    dialog._weight_edit.clear()
    for edit, weight in zip(edits, weights, strict=True):
        edit.clear()
        edit.setPlaceholderText(f"{weight + reserve:.2f}?".replace(".", ","))
        edit.setToolTip(f"Vorschlag {weight + reserve:.2f} kg · Bruttogewicht wiegen und eingeben")
    dialog._status.setText("Verteilung übernommen · Bruttogewichte wiegen und eintragen")
