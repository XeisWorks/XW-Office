"""Review the two different goods before creating a supplemental invoice draft."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QCompleter, QDateEdit, QDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from xw_office.core.worker import BackgroundWorker
from xw_office.services.customer_aftercare.invoice_service import InvoiceCreationResult
from xw_office.services.customer_aftercare.wrong_delivery import (
    WrongDeliveryOrigin, WrongDeliveryQuote, WrongDeliveryService,
)
from xw_office.ui.widgets.actions import ActionButton


def _text(value: str) -> QLabel:
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _heading(value: str, accent: str) -> QLabel:
    label = _text(value)
    label.setStyleSheet(f"border-left: 4px solid {accent}; padding: 8px; font-weight: 700;")
    return label


class WrongDeliveryDialog(QDialog):
    def __init__(
        self, service: WrongDeliveryService, origin: WrongDeliveryOrigin, parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._origin = origin
        self._quote: WrongDeliveryQuote | None = None
        self._worker: BackgroundWorker | None = None
        self.result_invoice: InvoiceCreationResult | None = None
        self.print_requested = False
        self.creation_attempted = False
        self.setWindowTitle("Falschlieferung · B2B-Zusatzrechnung")
        self.resize(690, 690)
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        content = QVBoxLayout(body)
        layout.addWidget(scroll)
        scroll.setWidget(body)
        self._add_replacements(content)
        summary = origin.summary
        content.addWidget(_heading("ZUSATZRECHNUNG · falsch geliefert und behalten", "#d6aa54"))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.article = QComboBox()
        self.article.setEditable(True)
        self.article.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.article.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.article.setMinimumContentsLength(18)
        for part in sorted(origin.parts, key=lambda p: p.name.casefold()):
            self.article.addItem(f"{part.name} · {part.sku}", part.sku)
        self.article.setCurrentIndex(-1)
        editor = self.article.lineEdit()
        completer = self.article.completer()
        assert editor is not None and completer is not None
        editor.setPlaceholderText("Titel oder SKU eingeben")
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.quantity = QSpinBox()
        self.quantity.setRange(1, 9999)
        self.quantity.setValue(sum(line.quantity for line in origin.replacements))
        self.delivered = QDateEdit()
        self.delivered.setCalendarPopup(True)
        self.delivered.setDisplayFormat("dd.MM.yyyy")
        self.delivered.setMaximumDate(QDate.currentDate())
        self.delivered.setDate(QDate.currentDate())
        for fmt in ("yyyy-MM-dd", "dd.MM.yyyy"):
            suggested = QDate.fromString(str(summary.delivery_date or "")[:10], fmt)
            if suggested.isValid():
                self.delivered.setDate(suggested)
                break
        form.addRow("Behaltene Ausgabe", self.article)
        form.addRow("Stückzahl", self.quantity)
        form.addRow("Tatsächliche Erstlieferung", self.delivered)
        self.delivery_note = QLineEdit()
        self.delivery_note.setMaxLength(250)
        self.delivery_note.setPlaceholderText("Optionaler Hinweis für den Kunden")
        form.addRow("Lieferschein-Notiz", self.delivery_note)
        content.addLayout(form)
        self.preview = ActionButton("Preis prüfen", "refresh")
        self.preview.clicked.connect(self._preview)
        content.addWidget(self.preview)
        self.price = _text(f"B2B-Rabatt der Originalposition {origin.discount} % · Versand 0,00 EUR")
        self.price.setStyleSheet("padding: 8px; font-weight: 600;")
        content.addWidget(self.price)
        self.email_enabled = QCheckBox("Zusätzlich per E-Mail senden (Kunde stimmt zu)")
        self.email = QLineEdit(origin.email)
        self.email.setPlaceholderText("E-Mail des sevDesk-Rechnungskontakts")
        self.email.setEnabled(False)
        self.email_enabled.toggled.connect(self.email.setEnabled)
        content.addWidget(self.email_enabled)
        content.addWidget(self.email)
        self.agreed = QCheckBox("Preis, Übernahme, Ersatz und Lieferdatum bestätigt")
        self.agreed.setEnabled(False)
        content.addWidget(self.agreed)
        content.addStretch()
        self.status = _text("START prüft diese Zusatzrechnung vor dem Druck von Rechnung, Lieferschein und Label.")
        layout.addWidget(self.status)
        self._add_actions(layout)
        self.article.currentTextChanged.connect(self._invalidate)
        self.quantity.valueChanged.connect(self._invalidate)
        self.delivered.dateChanged.connect(self._reset_agreement)
        self.email_enabled.toggled.connect(self._reset_agreement)
        self.email.textChanged.connect(self._reset_agreement)
        self.agreed.toggled.connect(self._enable_create)

    def _add_actions(self, layout: QVBoxLayout) -> None:
        buttons = QHBoxLayout()
        self.cancel = ActionButton("Abbrechen", "close")
        self.cancel.clicked.connect(self.reject)
        self.create_button = ActionButton("Entwurf erstellen", "draft")
        self.create_button.clicked.connect(self._create)
        self.create_button.setEnabled(False)
        self.print_button = ActionButton("Erstellen und drucken", "print", role="primary")
        self.print_button.setToolTip("Entwurf erstellen und START nur für diese Zusatzrechnung öffnen.")
        self.print_button.clicked.connect(lambda: self._create(print_requested=True))
        self.print_button.setEnabled(False)
        buttons.addWidget(self.cancel)
        buttons.addStretch()
        buttons.addWidget(self.create_button)
        buttons.addWidget(self.print_button)
        layout.addLayout(buttons)

    def _add_replacements(self, content: QVBoxLayout) -> None:
        origin = self._origin
        summary = origin.summary
        reference = f"Originalrechnung {summary.invoice_number}"
        if summary.order_reference:
            reference += f" · Wix {summary.order_reference}"
        content.addWidget(_text(reference))
        content.addWidget(_heading("INS PAKET · kostenfreier Ersatz, bereits verrechnet", "#27a476"))
        content.addWidget(_text("\n".join(
            f"{item.quantity} × {item.name} · {item.sku}" for item in origin.replacements
        )))
        content.addWidget(_text("Lieferanschrift\n" + " · ".join(origin.address)))
        content.addWidget(_text("Rechnungsanschrift\n" + str(origin.invoice["address"])))

    def _reset_agreement(self) -> None:
        self.agreed.setChecked(False)
        self._enable_create()

    def _invalidate(self) -> None:
        self._quote = None
        self.price.setText(f"B2B-Rabatt {self._origin.discount} % · Versand 0,00 EUR")
        self.agreed.setEnabled(False)
        self._reset_agreement()

    def _enable_create(self) -> None:
        enabled = (
            self._worker is None and self._quote is not None and self.agreed.isChecked()
            and (not self.email_enabled.isChecked() or bool(self.email.text().strip()))
        )
        self.create_button.setEnabled(enabled)
        self.print_button.setEnabled(enabled)

    def _preview(self) -> None:
        index = self.article.findText(self.article.currentText())
        sku = str(self.article.itemData(index)) if index >= 0 else self.article.currentText().strip()
        quantity = self.quantity.value()
        self._invalidate()
        self._run(lambda: self._service.quote(self._origin, sku, quantity), self._show_price)

    def _show_price(self, quote: WrongDeliveryQuote) -> None:
        self._quote = quote
        line = quote.retained
        basis = "netto" if quote.origin.net else "brutto"
        price = f"{line.source_unit_price:.2f}".replace(".", ",")
        total = f"{quote.gross_total:.2f}".replace(".", ",")
        self.price.setText(
            f"{line.quantity} × {line.name} · {line.sku}\n"
            f"Stückpreis {price} EUR {basis} · Rabatt {quote.origin.discount} % · "
            f"USt {quote.origin.tax_rate} %\nVersand 0,00 EUR · Gesamt {total} EUR brutto"
        )
        self.agreed.setEnabled(True)

    def _create(self, *, print_requested: bool = False) -> None:
        quote = self._quote
        if quote is None or not self.agreed.isChecked():
            return
        chosen = self.delivered.date()
        delivered = date(chosen.year(), chosen.month(), chosen.day())
        email = self.email.text().strip() if self.email_enabled.isChecked() else ""
        note = self.delivery_note.text().strip()
        self.creation_attempted = True
        self.print_requested = print_requested
        self._run(lambda: self._service.create(
            quote, delivered=delivered, email=email, agreed=True, delivery_note=note,
        ), self._created)

    def _created(self, result: InvoiceCreationResult) -> None:
        self.result_invoice = result
        self.accept()

    def _run(self, job: Callable[[], Any], done: Callable[[Any], None]) -> None:
        if self._worker is not None:
            return
        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(done)
        self._worker.signals.error.connect(self._error)
        self._worker.signals.finished.connect(self._finished)
        self.status.setText("Daten werden geprüft …")
        for control in (self.article, self.quantity, self.delivered, self.email_enabled, self.email,
                        self.agreed, self.preview, self.cancel, self.create_button, self.print_button,
                        self.delivery_note):
            control.setEnabled(False)
        self._worker.start()

    def _error(self, exc: Exception) -> None:
        self.status.setText(str(exc))
        if self.creation_attempted:
            self._quote = None
        self._reset_agreement()

    def _finished(self) -> None:
        self._worker = None
        for control in (self.article, self.quantity, self.delivered, self.email_enabled, self.preview,
                        self.cancel, self.delivery_note):
            control.setEnabled(True)
        self.email.setEnabled(self.email_enabled.isChecked())
        self.agreed.setEnabled(self._quote is not None)
        self._enable_create()
        if self.status.text() == "Daten werden geprüft …":
            self.status.setText("START prüft diese Zusatzrechnung vor dem Druck von Rechnung, Lieferschein und Label.")

    def reject(self) -> None:
        if self._worker is None:
            super().reject()
