"""One-click dispatch planning at the start of an invoice run."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from xw_office.services.invoice_processing.shipping_plan import (
    ShippingCandidate, abroad_with_at_default,
)


_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


class ShippingDateDialog(QDialog):
    dates_chosen = Signal(str, str)
    shipment_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None, *, today: date | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Voraussichtlicher Versand")
        self.setMinimumWidth(550)
        self._today = today or datetime.now(ZoneInfo("Europe/Vienna")).date()
        self._at_date: date | None = None
        self._shipments_ready = False
        self._has_abroad = False
        layout = QVBoxLayout(self)
        self._info = QLabel("Sendungen werden ermittelt …")
        self._info.setWordWrap(True)
        layout.addWidget(self._info)
        self._alerts = QListWidget()
        self._alerts.setWordWrap(True)
        self._alerts.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._alerts.setMaximumHeight(240)
        self._alerts.itemDoubleClicked.connect(lambda _item: self._open_selected())
        self._open = QPushButton("Sendung öffnen")
        self._open.clicked.connect(self._open_selected)
        self._alerts.hide()
        self._open.hide()
        layout.addWidget(self._alerts)
        layout.addWidget(self._open)
        self._at_label = QLabel("Wann werden die Noten voraussichtlich versendet?")
        layout.addWidget(self._at_label)
        self._at_buttons = self._calendar_row(layout, self._choose_at)
        self._together = QCheckBox("Ausland mit Österreich/PLC versenden")
        self._together.setToolTip("Bei weniger als drei EU/CH-Sendungen ist getrennt voreingestellt.")
        self._together.clicked.connect(self._apply_at_date)
        self._together.hide()
        layout.addWidget(self._together)
        self._abroad_label = QLabel("Versanddatum für Ausland wählen:")
        self._abroad_label.hide()
        layout.addWidget(self._abroad_label)
        self._abroad_buttons = self._calendar_row(layout, self._choose_abroad)
        for button in self._abroad_buttons:
            button.hide()

    def _calendar_row(self, layout: QVBoxLayout, callback: Callable[[date], None]) -> list[QPushButton]:
        row = QHBoxLayout()
        buttons: list[QPushButton] = []
        for offset in range(5):
            day = self._today + timedelta(days=offset)
            button = QPushButton(f"{_WEEKDAYS[day.weekday()]}\n{day:%d.%m.%Y}")
            button.setMinimumHeight(56)
            button.clicked.connect(lambda _checked=False, selected=day: callback(selected))
            row.addWidget(button)
            buttons.append(button)
        layout.addLayout(row)
        return buttons

    def _open_selected(self) -> None:
        item = self._alerts.currentItem()
        if item:
            self.shipment_requested.emit(*item.data(Qt.ItemDataRole.UserRole))

    def set_delivery_alerts(self, alerts: list[tuple[str, str, str]]) -> None:
        self._alerts.clear()
        if not alerts:
            self._alerts.hide()
            self._open.hide()
            return
        self.setMinimumWidth(660)
        for kind, case_id, text in alerts:
            item = QListWidgetItem(text)
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.UserRole, (kind, case_id))
            self._alerts.addItem(item)
        self._alerts.setCurrentRow(0)
        self._alerts.show()
        self._open.show()
        self._at_date = None
        self._at_label.setText("Bitte Sendungen prüfen und Versanddatum wählen")
        self.adjustSize()

    def set_shipments(
        self,
        candidates: list[ShippingCandidate],
        pending: list[dict[str, str]],
    ) -> None:
        at_count = sum(row.lane == "at" for row in candidates)
        abroad_count = sum(row.lane == "abroad" for row in candidates)
        digital_count = sum(row.lane == "digital" for row in candidates)
        eu_count = sum(row.eu_ch for row in candidates if row.lane == "abroad")
        third_country_count = abroad_count - eu_count
        plc_count = sum(row.plc and row.lane == "at" for row in candidates)
        self._info.setText(
            f"Dieser Lauf: {at_count} Österreich/PLC (davon {plc_count} PLC), "
            f"{abroad_count} Ausland (davon {eu_count} EU/CH, "
            f"{third_country_count} übriges Ausland). "
            f"Aus früheren Läufen warten {len(pending)} Auslandssendungen. "
            f"{digital_count} rein digitale Lieferungen sind ausgenommen."
        )
        self._has_abroad = bool(abroad_count or pending)
        self._together.setVisible(self._has_abroad)
        self._together.setChecked(abroad_with_at_default(candidates, pending))
        self._shipments_ready = True
        self._apply_at_date()

    def _choose_at(self, day: date) -> None:
        self._at_date = day
        self._apply_at_date()

    def _apply_at_date(self) -> None:
        day = self._at_date
        if day is None:
            return
        if not self._shipments_ready:
            self._at_label.setText(f"Österreich/PLC: {day:%d.%m.%Y} vorgemerkt")
            return
        if self._has_abroad and not self._together.isChecked():
            self._at_label.setText(f"Österreich/PLC: {day:%d.%m.%Y}")
            self._abroad_label.show()
            for button in self._abroad_buttons:
                button.show()
            return
        self._finish(day, day)

    def _choose_abroad(self, day: date) -> None:
        if self._at_date is not None and self._shipments_ready:
            self._finish(self._at_date, day)

    def _finish(self, at_date: date, abroad_date: date) -> None:
        self.dates_chosen.emit(at_date.isoformat(), abroad_date.isoformat())
        self.accept()
