"""Refresh remaining quantities when entering packing from the shipment history."""
from dataclasses import replace
from typing import TYPE_CHECKING

from xw_office.ui.widgets.actions import ActionButton

if TYPE_CHECKING:
    from xw_office.ui.modules.rechnungen.plc_label_dialog import PlcLabelPrintDialog


def action(dialog: "PlcLabelPrintDialog") -> ActionButton:
    history = dialog._history
    button = ActionButton("Rest packen", "draft")
    button.setEnabled(False)
    history.write_state_changed.connect(lambda busy: dialog._tabs.setEnabled(not busy))
    button.clicked.connect(lambda: _open(dialog))
    history._mode_picker.currentTextChanged.connect(lambda mode: button.setVisible(mode == "LIVE"))
    history.allocation_changed.connect(lambda: button.setText("Rechnung neu öffnen · Versandmengen geändert"))
    history.allocation_changed.connect(lambda: button.setEnabled(False))
    return button


def update(dialog: "PlcLabelPrintDialog") -> None:
    available = any(dialog._packing_open_quantities) and not dialog._context.blocked
    dialog._rest.setEnabled(available and dialog._tabs.isTabEnabled(0))
    if not available:
        return
    if dialog._tab_selected and dialog._tabs.currentIndex() == 0:
        dialog._packing_table.setFocus()
        dialog._packing_table.setCurrentCell(1, 2)


def _open(dialog: "PlcLabelPrintDialog") -> None:
    if dialog._history._mode != "LIVE" or dialog._has_active_write_worker():
        return
    dialog._tabs.setCurrentIndex(0)


def enter(dialog: "PlcLabelPrintDialog", index: int) -> None:
    if index != 0 or dialog._has_active_write_worker():
        return
    dialog._tab_selected = True
    if not dialog._packing_only:
        dialog._step.click()
    if not dialog._release_id and dialog._load_worker is not None:
        dialog._load_context()


def loading(dialog: "PlcLabelPrintDialog") -> None:
    dialog._rest.setEnabled(False)
    dialog._packing_page.setEnabled(False)
    dialog._step.setEnabled(False)
    dialog._send_btn.setEnabled(False)
    dialog._packing_print_btn.setEnabled(False)
    dialog._status.setText("Pakete werden geladen …")


def failed(dialog: "PlcLabelPrintDialog") -> None:
    context = dialog._context
    dialog._on_context_loaded(replace(context, blocked="Versandstand nicht verfügbar",
                                      open_quantities=[0] * len(context.items)))
    dialog._retry.show()
