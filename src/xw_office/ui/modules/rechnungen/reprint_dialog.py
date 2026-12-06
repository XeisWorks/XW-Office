"""Reprint preview dialog — shows what will be printed vs what's in stock."""
from __future__ import annotations

from xw_office.ui.widgets.actions import style_dialog_buttons

import logging

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHeaderView,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from xw_office.services.inventory.service import ReprintPreflight
from xw_office.ui.widgets.data_table import DataTable
from xw_office.ui.widgets.semantic_text import set_text_role

logger = logging.getLogger(__name__)


class ReprintPreviewDialog(QDialog):
    """Review and confirm reprint operations before execution.

    Shows:
    - "ZU DRUCKEN" table: SKU, aktuelle Menge, Druck-Menge, neue Menge
    - "IM BESTAND" table: SKUs die nicht gedruckt werden (Stock OK)
    """

    def __init__(self, preflight: ReprintPreflight, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.preflight = preflight
        self.setWindowTitle("Nachdrucke - Übersicht")
        self.setMinimumWidth(700)
        self.setMinimumHeight(500)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # --- Header ---
        header = QLabel("Nachdrucke: Lagerfüllung (nur Auffüllung, kein Invoice-Konsum)")
        header.setStyleSheet("font-size: 13px; font-weight: bold;")
        layout.addWidget(header)

        # --- "ZU DRUCKEN" section ---
        gb_print = QGroupBox("Druckbedarf")
        gb_print_layout = QVBoxLayout(gb_print)

        table_print = DataTable(["SKU", "Bestand jetzt", "Drucken", "Bestand nachher"])
        table_print.setSelectionMode(DataTable.SelectionMode.NoSelection)
        table_print.setMaximumHeight(200)
        table_print.apply_compact_density()
        header_print = table_print.horizontalHeader()
        header_print.setStretchLastSection(False)
        header_print.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 126), (2, 90), (3, 148)):
            table_print.setColumnWidth(col, width)

        to_print = [d for d in self.preflight.decisions if d.will_print]
        table_print.set_data(
            [
                {
                    "SKU": decision.sku,
                    "Bestand jetzt": str(decision.on_hand_qty),
                    "Drucken": str(decision.final_print_qty),
                    "Bestand nachher": str(decision.on_hand_qty + decision.final_print_qty),
                    "__semantic__Drucken": "warning",
                    "__align__Bestand jetzt": "right",
                    "__align__Drucken": "right",
                    "__align__Bestand nachher": "right",
                }
                for decision in to_print
            ]
        )

        gb_print_layout.addWidget(table_print)

        summary_print = QLabel(
            f"Gesamt: {len(to_print)} Positionen werden gedruckt "
            f"({sum(d.final_print_qty for d in to_print)} Stück)"
        )
        set_text_role(summary_print, "warning")
        gb_print_layout.addWidget(summary_print)
        layout.addWidget(gb_print)

        # --- "IM BESTAND" section ---
        gb_stock = QGroupBox("Im Bestand (nicht nötig)")
        gb_stock_layout = QVBoxLayout(gb_stock)

        table_stock = DataTable(["SKU", "Bestand"])
        table_stock.setSelectionMode(DataTable.SelectionMode.NoSelection)
        table_stock.setMaximumHeight(150)
        table_stock.apply_compact_density()
        header_stock = table_stock.horizontalHeader()
        header_stock.setStretchLastSection(False)
        header_stock.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table_stock.setColumnWidth(1, 126)

        in_stock = [d for d in self.preflight.decisions if not d.will_print]
        table_stock.set_data(
            [
                {
                    "SKU": decision.sku,
                    "Bestand": str(decision.on_hand_qty),
                    "__semantic__Bestand": "success",
                    "__align__Bestand": "right",
                }
                for decision in in_stock
            ]
        )

        gb_stock_layout.addWidget(table_stock)

        summary_stock = QLabel(f"Gesamt: {len(in_stock)} Positionen im ausreichenden Bestand")
        set_text_role(summary_stock, "success")
        gb_stock_layout.addWidget(summary_stock)
        layout.addWidget(gb_stock)

        # --- Buttons ---
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        style_dialog_buttons(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Drucken")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
