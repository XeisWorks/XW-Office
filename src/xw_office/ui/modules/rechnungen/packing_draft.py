"""Retain the active packing draft and undo history for one invoice."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog
    from xw_office.ui.modules.rechnungen.shipping_context import DialogContext


def preserve_draft(dialog: PlcLabelPrintDialog, result: DialogContext) -> tuple[list[list[str]], list[str]] | None:
    if not dialog._workspace:
        return None
    if not _same_order(dialog._context, result):
        if result.blocked:
            dialog._release_id = ""
        dialog._undo.clear()
        dialog._confirmed_split = None
        return None
    return dialog._snapshot_parcel_state()


def _same_order(original: DialogContext, result: DialogContext) -> bool:
    if any((original.blocked, result.blocked)):
        return False
    if (original.order_id, original.order_number, original.open_quantities, original.delivery_index) != (
        result.order_id, result.order_number, result.open_quantities, result.delivery_index
    ):
        return False
    return [row.line_item_id for row in original.items] == [row.line_item_id for row in result.items]


def remember(dialog: PlcLabelPrintDialog) -> None:
    current = dialog._snapshot_parcel_state()
    if current and current not in dialog._undo[-1:]:
        dialog._undo.append(current)
        del dialog._undo[:-50]


def undo(dialog: PlcLabelPrintDialog) -> None:
    if len(dialog._undo) > 1:
        dialog._undo.pop()
        quantities, weights = dialog._undo[-1]
        dialog._set_package_count(len(quantities[0]), state=([row[:] for row in quantities], weights[:]))
