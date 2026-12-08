"""FINANZEN > Ausgabenprüfung."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton, style_dialog_buttons

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from html import escape
import textwrap
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from zoneinfo import ZoneInfo

import httpx
from PySide6.QtCore import (
    QDate,
    QEvent,
    QPoint,
    QModelIndex,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor, QDesktopServices, QIcon, QMouseEvent, QPainter, QPen, QShowEvent, QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QStyleOptionViewItem,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyleOptionFrame,
    QStyledItemDelegate,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid
from sqlalchemy.exc import SQLAlchemyError

from xw_office.core.worker import BackgroundWorker
from xw_office.services.commission.service import format_euro_amount
from xw_office.services.expenses.reference_parser import (
    format_expense_original_details, remove_purpose_text,
)
from xw_office.services.expenses.service import (
    BankExpenseLoad,
    BankExpenseRow,
    ExpenseAuditService,
    ExpensePositionView,
    WUEDARA_EXPENSE_POSITION,
)
from xw_office.services.expenses.xw_flow_expense_client import FlowExpense, XwFlowExpenseClient
from xw_office.services.secrets.service import SecretService
from xw_office.ui.modules.expense_review.additional_expenses import (
    ADDITIONAL_EXPENSE_HEADERS,
    manual_expense_rows,
    shared_bank_expense_rows,
)
from xw_office.ui.modules.expense_review.manual_expense_dialog import ManualExpenseDialog
from xw_office.ui.modules.expense_review.invoice_collector_dialog import InvoiceCollectorDialog
from xw_office.ui.widgets.data_table import DataTable, _SemanticTableDelegate

if TYPE_CHECKING:
    from xw_office.core.container import Container


_HEADERS = ["Datum", "Empfänger", "Zweck / Referenz", "Betrag", "Kategorie", "Beleg", "+"]
_ROOT = Path(__file__).resolve().parents[5]
_GERMAN_MONTHS = (
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
)
_CUSTOM_PERIOD = "custom"
logger = logging.getLogger(__name__)
_PERIOD_OVERLAP_DAYS = 5


def _short_reference(text: str) -> str:
    return text if len(text) <= 40 else text[:40] + "..."


def _rule_error_text(exc: Exception) -> str:
    if isinstance(exc, SQLAlchemyError):
        return "Speichern fehlgeschlagen. Bitte Datenbankverbindung prüfen und erneut versuchen."
    return str(exc)


def _wrapped_tooltip(text: str) -> str:
    lines = [escape(part) for line in text.splitlines()
             for part in textwrap.wrap(line, width=80, break_long_words=True)]
    return "<qt>" + "<br>".join(lines) + "</qt>"


@dataclass(frozen=True)
class _ReviewLoad:
    bank: BankExpenseLoad
    positions: list[ExpensePositionView]
    shared_bank: list[BankExpenseRow] = field(default_factory=list)


def _make_labels_copyable(widget: QWidget) -> None:
    flags = Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
    for label in widget.findChildren(QLabel):
        label.setTextInteractionFlags(flags)


def _show_copyable_message(
    parent: QWidget, title: str, text: str, icon: QMessageBox.Icon = QMessageBox.Icon.Information
) -> None:
    box = QMessageBox(icon, title, text, parent=parent)
    box.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse
        | Qt.TextInteractionFlag.TextSelectableByKeyboard
    )
    box.exec()


class _ExpenseValueDelegate(_SemanticTableDelegate):
    """Reserve the extra paint padding used by the semantic text renderer."""

    def sizeHint(self, option: Any, index: Any) -> QSize:
        size = super().sizeHint(option, index)
        return QSize(size.width() + 16, size.height())


class _PositionDelegate(QStyledItemDelegate):
    position_clicked = Signal(str, str)

    def __init__(self, parent: QWidget | None = None, *, diameter: int = 25) -> None:
        super().__init__(parent)
        self._diameter = diameter

    def paint(self, painter: QPainter, option: Any, index: Any) -> None:
        super().paint(painter, option, index)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        positions = row.get("__positions") or []
        active = str(row.get("__position_key") or "")
        for rect, position in self._button_rects(option.rect, positions, self._diameter):
            color = QColor(str(position.get("color") or "#777777"))
            painter.setBrush(color if position.get("key") == active else Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 1.5 if self._diameter < 25 else 2))
            painter.drawEllipse(rect)
            light_theme = option.palette.base().color().lightness() > 128
            active_text = QColor("#161616") if color.lightness() > 140 else QColor("white")
            inactive_text = color.darker(145) if light_theme else color.lighter(145)
            painter.setPen(active_text if position.get("key") == active else inactive_text)
            font = painter.font()
            font.setBold(True)
            initials = str(position.get("initials") or "")
            font.setPointSize(7 if len(initials) > 2 else 8)
            if self._diameter < 25:
                # Fit even four-letter initials (PRIV) at the smaller diameter.
                font.setPixelSize(9 if len(initials) > 2 else 11)
                painter.setFont(font)
                while painter.fontMetrics().horizontalAdvance(initials) > rect.width() - 3 and font.pixelSize() > 6:
                    font.setPixelSize(font.pixelSize() - 1)
                    painter.setFont(font)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, initials)
        painter.restore()

    def sizeHint(self, option: Any, index: Any) -> QSize:
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        gap = 4 if self._diameter < 25 else 5
        return QSize(len(row.get("__positions") or []) * (self._diameter + gap) + 8, self._diameter + 4)

    def editorEvent(self, event: QEvent, model: Any, option: Any, index: Any) -> bool:
        if (
            event.type() != QEvent.Type.MouseButtonRelease or not isinstance(event, QMouseEvent)
            or event.button() != Qt.MouseButton.LeftButton
        ):
            return False
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        for rect, position in self._button_rects(option.rect, row.get("__positions") or [], self._diameter):
            hit_rect = rect.adjusted(-2, -2, 2, 2).intersected(option.rect) if self._diameter < 25 else rect
            if hit_rect.contains(event.position().toPoint()):
                self.position_clicked.emit(
                    str(row.get("__transaction_id") or ""), str(position.get("key") or "")
                )
                return True
        return False

    @staticmethod
    def _button_rects(
        cell: QRect, positions: list[dict[str, str]], diameter: int = 25
    ) -> list[tuple[QRect, dict[str, str]]]:
        gap = 4 if diameter < 25 else 5
        content_width = len(positions) * diameter + max(0, len(positions) - 1) * gap
        left = cell.left() + max(0, (cell.width() - content_width) // 2)
        top = cell.top() + max(1, (cell.height() - diameter) // 2)
        return [
            (QRect(left + index * (diameter + gap), top, diameter, diameter), position)
            for index, position in enumerate(positions)
        ]


_DocumentColumn = Literal["combined", "receipt", "portal"]


class _DocumentDelegate(QStyledItemDelegate):
    url_clicked = Signal(str)
    supplier_link_requested = Signal(object)
    attachment_requested = Signal(object)

    def __init__(
        self, parent: QWidget | None = None, *, mode: _DocumentColumn = "combined"
    ) -> None:
        super().__init__(parent)
        self._mode = mode
        self._sevdesk = QIcon(str(_ROOT / "icons" / "sevdesk.png"))

    def paint(self, painter: QPainter, option: Any, index: Any) -> None:
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        icons = self._icon_rects(option.rect, row, mode=self._mode)
        painter.save()
        painter.setClipRect(option.rect)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        for rect, kind, _url in icons:
            if kind == "sevdesk":
                self._sevdesk.paint(painter, rect)
            elif kind == "website":
                self._paint_globe(painter, rect)
            elif kind == "attachment":
                icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
                icon.paint(painter, rect)
            elif self._mode == "portal":
                self._paint_plus(painter, rect, option.palette.text().color())
            else:
                self._paint_link_add(painter, rect, option.palette.text().color())
        painter.setPen(option.palette.text().color())
        if self._mode == "combined":
            text_rect = option.rect.adjusted(6 + len(icons) * 27, 0, -4, 0)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, str(index.data() or ""))
        elif not icons:
            painter.drawText(option.rect, Qt.AlignmentFlag.AlignCenter, str(index.data() or ""))
        painter.restore()

    def sizeHint(self, option: Any, index: Any) -> QSize:
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        if self._mode != "combined":
            return QSize(28, 24)
        count = len(self._icon_rects(QRect(0, 0, 0, 30), row))
        text = str(index.data() or "").strip()
        return QSize(12 + count * 27 + option.fontMetrics.horizontalAdvance(text), 30)

    def editorEvent(self, event: QEvent, model: Any, option: Any, index: Any) -> bool:
        if (
            event.type() != QEvent.Type.MouseButtonRelease or not isinstance(event, QMouseEvent)
            or event.button() != Qt.MouseButton.LeftButton
        ):
            return False
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        for rect, kind, url in self._icon_rects(option.rect, row, mode=self._mode):
            if not rect.contains(event.position().toPoint()):
                continue
            if kind == "add_supplier":
                self.supplier_link_requested.emit(row)
            elif kind == "attachment":
                self.attachment_requested.emit({**row, "__attachment_id": url})
            elif self._mode != "combined":
                links = self._bank_links(row, self._mode)
                if len(links) > 1:
                    self._open_link_menu(option.widget, event.globalPosition().toPoint(), links)
                elif links and links[0][1].startswith("https://"):
                    self.url_clicked.emit(links[0][1])
            elif url.startswith("https://"):
                self.url_clicked.emit(url)
            return True
        return False

    def _open_link_menu(
        self, parent: QWidget | None, point: QPoint, links: list[tuple[str, str]]
    ) -> None:
        menu = QMenu(parent)
        menu.setToolTipsVisible(True)
        for label, url in links:
            action = menu.addAction(label)
            action.setToolTip(url)
            action.setEnabled(url.startswith("https://"))
            action.triggered.connect(lambda checked=False, value=url: self.url_clicked.emit(value))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(point)

    @staticmethod
    def _bank_links(row: dict[str, Any], mode: _DocumentColumn) -> list[tuple[str, str]]:
        documents = row.get("__documents") or []
        if mode == "receipt":
            return [
                (f"sevDesk: {doc.get('document_number') or number}", str(doc.get("url") or ""))
                for number, doc in enumerate(documents, 1)
            ]
        if documents:
            return []
        urls = row.get("__supplier_urls") or (row.get("__supplier_url"),)
        return [
            (f"Portal {number}: {_short_reference(str(url))}", str(url))
            for number, url in enumerate(dict.fromkeys(value for value in urls if value), 1)
        ]

    @staticmethod
    def _icon_rects(
        cell: QRect, row: dict[str, Any], *, mode: _DocumentColumn = "combined"
    ) -> list[tuple[QRect, str, str]]:
        if mode != "combined":
            links = _DocumentDelegate._bank_links(row, mode)
            rect = QRect(0, 0, 18, 18)
            rect.moveCenter(cell.center())
            if links:
                kind = "sevdesk" if mode == "receipt" else "website"
                return [(rect, kind, links[0][1] if len(links) == 1 else "")]
            if mode == "portal" and not row.get("__documents"):
                return [(rect, "add_supplier", "")]
            return []
        result: list[tuple[QRect, str, str]] = []
        left = cell.left() + 6
        top = cell.top() + max(2, (cell.height() - 22) // 2)
        for document in row.get("__documents") or []:
            result.append((QRect(left, top, 22, 22), "sevdesk", str(document.get("url") or "")))
            left += 27
        supplier_urls = tuple(row.get("__supplier_urls") or ())
        if not supplier_urls:
            supplier_urls = (str(row.get("__supplier_url") or ""),)
        supplier_urls = tuple(url for url in supplier_urls if url)
        for supplier_url in supplier_urls:
            result.append((QRect(left, top, 22, 22), "website", supplier_url))
            left += 27
        if not row.get("__manual_id") and not row.get("__read_only"):
            result.append((QRect(left, top, 22, 22), "add_supplier", ""))
            left += 27
        for attachment_id in row.get("__manual_attachment_ids") or []:
            result.append((QRect(left, top, 22, 22), "attachment", str(attachment_id)))
            left += 27
        return result

    @staticmethod
    def _paint_globe(painter: QPainter, rect: QRect) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(rect.adjusted(1, 1, -1, -1))
        painter.setBrush(QColor("#08b7d6"))
        painter.setPen(QPen(QColor("#14d5bf"), 1.5))
        painter.drawEllipse(area)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#062f63"), 1.5))
        painter.drawEllipse(area)
        painter.drawEllipse(
            QRectF(area.left() + area.width() * 0.27, area.top(), area.width() * 0.46, area.height())
        )
        painter.drawLine(
            int(area.left()), int(area.center().y()), int(area.right()), int(area.center().y())
        )
        painter.restore()

    @staticmethod
    def _paint_plus(painter: QPainter, rect: QRect, color: QColor) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(color, 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        center = rect.center()
        painter.drawLine(center.x() - 5, center.y(), center.x() + 5, center.y())
        painter.drawLine(center.x(), center.y() - 5, center.x(), center.y() + 5)
        painter.restore()

    @staticmethod
    def _paint_link_add(painter: QPainter, rect: QRect, color: QColor) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(color, 3.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(rect.left() + 4, rect.bottom() - 7, rect.right() - 9, rect.top() + 6)
        painter.drawLine(rect.left() + 8, rect.bottom() - 3, rect.right() - 5, rect.top() + 10)
        badge = QRect(rect.right() - 9, rect.bottom() - 9, 11, 11)
        painter.setBrush(QColor("#111827"))
        painter.setPen(QPen(QColor("#f9fafb"), 1.2))
        painter.drawEllipse(badge)
        painter.setPen(QPen(QColor("#f9fafb"), 1.8))
        painter.drawLine(
            badge.center().x() - 3, badge.center().y(), badge.center().x() + 3, badge.center().y()
        )
        painter.drawLine(
            badge.center().x(), badge.center().y() - 3, badge.center().x(), badge.center().y() + 3
        )
        painter.restore()


class _RuleDialog(QDialog):
    def __init__(
        self,
        positions: list[ExpensePositionView],
        *,
        position_key: str = "",
        payee: str = "",
        iban: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zuordnungsregel merken")
        layout = QFormLayout(self)
        self.position = QComboBox()
        for item in positions:
            self.position.addItem(f"{item.initials} · {item.label}", item.key)
        wanted = self.position.findData(position_key)
        if wanted >= 0:
            self.position.setCurrentIndex(wanted)
        self.use_payee = QCheckBox(payee or "Empfänger nicht verfügbar")
        self.use_payee.setChecked(bool(payee))
        self.use_payee.setEnabled(bool(payee))
        self.use_iban = QCheckBox(self._masked_iban(iban) if iban else "IBAN nicht verfügbar")
        self.use_iban.setChecked(bool(iban))
        self.use_iban.setEnabled(bool(iban))
        self.keyword = QLineEdit()
        self.keyword.setPlaceholderText("optional, z. B. musikheroes")
        layout.addRow("Kategorie", self.position)
        layout.addRow("Empfänger exakt", self.use_payee)
        layout.addRow("IBAN exakt", self.use_iban)
        layout.addRow("Zweck enthält", self.keyword)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        style_dialog_buttons(buttons)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        _make_labels_copyable(self)

    @staticmethod
    def _masked_iban(value: str) -> str:
        text = value.replace(" ", "")
        return f"{text[:4]} … {text[-4:]}" if len(text) > 8 else text

    def _accept_if_valid(self) -> None:
        if not (self.use_payee.isChecked() or self.use_iban.isChecked() or self.keyword.text().strip()):
            _show_copyable_message(self, "Zuordnungsregel", "Bitte mindestens ein Kriterium wählen.")
            return
        self.accept()


class _PositionDialog(QDialog):
    def __init__(self, position: ExpensePositionView | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Kategorie bearbeiten" if position else "Kategorie anlegen")
        layout = QFormLayout(self)
        self.key = QLineEdit(position.key if position else "")
        self.key.setEnabled(position is None)
        self.label = QLineEdit(position.label if position else "")
        self.initials = QLineEdit(position.initials if position else "")
        self.color = QLineEdit(position.color if position else "#777777")
        color_button = ActionButton("Farbe", "settings")
        color_button.clicked.connect(self._choose_color)
        color_row = QHBoxLayout()
        color_row.addWidget(self.color)
        color_row.addWidget(color_button)
        self.enabled = QCheckBox("aktiv")
        self.enabled.setChecked(position.enabled if position else True)
        layout.addRow("Schlüssel", self.key)
        layout.addRow("Name", self.label)
        layout.addRow("Initialen", self.initials)
        layout.addRow("Farbe", color_row)
        layout.addRow("Status", self.enabled)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        style_dialog_buttons(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        _make_labels_copyable(self)

    def _choose_color(self) -> None:
        color = QColorDialog.getColor(QColor(self.color.text()), self)
        if color.isValid():
            self.color.setText(color.name())


class _SupplierDialog(QDialog):
    def __init__(
        self,
        *,
        label: str = "",
        payee: str = "",
        iban: str = "",
        url: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Lieferantenportal bearbeiten" if url else "Lieferantenportal anlegen")
        layout = QFormLayout(self)
        layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.label = QLineEdit(label)
        self.payee = QLineEdit(payee)
        self.iban = QLineEdit(iban)
        self.url = QLineEdit(url or "https://")
        self.url.setMinimumWidth(300)
        self._url_fields = [self.url]
        self._url_layout = QVBoxLayout()
        self._url_layout.setContentsMargins(0, 0, 0, 0)
        self._url_layout.setSpacing(6)
        self._url_layout.addWidget(self.url)
        self._add_url_button = QPushButton("+ Weiteres Portal")
        self._add_url_button.setAccessibleName("Weiteren Lieferantenportal-Link hinzufügen")
        self._add_url_button.setToolTip("Weiteren Lieferantenportal-Link hinzufügen")
        self._add_url_button.clicked.connect(self._add_url_field)
        url_widget = QWidget()
        url_widget.setLayout(self._url_layout)
        layout.addRow("Bezeichnung", self.label)
        layout.addRow("Empfänger exakt", self.payee)
        layout.addRow("IBAN optional", self.iban)
        scroll = QScrollArea()
        self._url_scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setWidget(url_widget)
        scroll.setMinimumHeight(110)
        layout.addRow("Websites (HTTPS)", scroll)
        layout.addRow("", self._add_url_button)
        hint = QLabel("Optional: IBAN leeren, um das Portal für alle Zahlungen dieses Empfängers zu verwenden.")
        hint.setWordWrap(True)
        layout.addRow("", hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        style_dialog_buttons(buttons)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.resize(min(850, self.screen().availableGeometry().width() - 80), 340)
        for editor in (self.label, self.payee, self.iban, self.url):
            editor.setCursorPosition(0)
        _make_labels_copyable(self)

    def _add_url_field(self) -> None:
        field = QLineEdit("https://")
        field.setMinimumWidth(300)
        self._url_fields.append(field)
        self._url_layout.addWidget(field)
        field.setFocus()
        QTimer.singleShot(0, lambda: self._url_scroll.ensureWidgetVisible(field))

    def _accept_if_valid(self) -> None:
        try:
            ExpenseReviewView._supplier_urls_from_dialog(self)
        except ValueError as exc:
            _show_copyable_message(self, "Lieferantenportal", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        self.accept()

    def urls(self) -> list[str]:
        return list(dict.fromkeys([
            field.text().strip()
            for field in self._url_fields
            if field.text().strip() and field.text().strip() != "https://"
        ]))


class _PurposeRuleDialog(QDialog):
    def __init__(
        self,
        *,
        label: str = "",
        payee: str = "",
        remove_text: str = "",
        sample: str = "",
        original_details: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Verwendungszweck bereinigen")
        layout = QFormLayout(self)
        layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.label = QLineEdit(label)
        self.payee = QLineEdit(payee)
        self.remove_text = QLineEdit(remove_text)
        self.remove_text.setPlaceholderText("Text, der künftig ausgeblendet wird")
        layout.addRow("Bezeichnung", self.label)
        layout.addRow("Empfänger", self.payee)
        layout.addRow("Text entfernen", self.remove_text)
        if sample:
            original = QPlainTextEdit(sample)
            original.setReadOnly(True)
            original.setFixedHeight(85)
            layout.addRow("Aktuelle Anzeige", original)
            select_text = QPushButton("Markierten Text ausblenden")
            select_text.clicked.connect(
                lambda: self.remove_text.setText(original.textCursor().selectedText())
            )
            layout.addRow("", select_text)
            self.preview = QPlainTextEdit()
            self.preview.setReadOnly(True)
            self.preview.setFixedHeight(85)
            layout.addRow("Vorschau", self.preview)
            self.remove_text.textChanged.connect(
                lambda value: self.preview.setPlainText(remove_purpose_text(sample, value))
            )
            self.preview.setPlainText(remove_purpose_text(sample, remove_text))
        if original_details:
            details = QPlainTextEdit(original_details)
            details.setReadOnly(True)
            details.setFixedHeight(100)
            layout.addRow("Bank-Original", details)
        hint = QLabel("Nur die Anzeige wird geändert. Die Regel gilt für diesen Empfänger im ausgewählten Mandanten.")
        hint.setWordWrap(True)
        layout.addRow("", hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        style_dialog_buttons(buttons)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        _make_labels_copyable(self)
        self._sample = sample
        for line_edit in (self.label, self.payee, self.remove_text):
            line_edit.setCursorPosition(0)
            line_edit.textChanged.connect(self._fit_fields_to_contents)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit_fields_to_contents()

    def _fit_fields_to_contents(self) -> None:
        layout = cast(QFormLayout, self.layout())
        margins = layout.contentsMargins()
        label_width = max(
            (
                widget.sizeHint().width()
                for line_edit in (self.label, self.payee, self.remove_text)
                if (widget := layout.labelForField(line_edit)) is not None
            ),
            default=0,
        )
        spacing = max(
            layout.horizontalSpacing(),
            self.style().pixelMetric(QStyle.PixelMetric.PM_LayoutHorizontalSpacing),
        )
        max_dialog_width = self.screen().availableGeometry().width() - 80
        overhead = margins.left() + margins.right() + label_width + spacing
        required_width = 0
        for line_edit in (self.label, self.payee, self.remove_text):
            metrics = line_edit.fontMetrics()
            text_width = max(
                metrics.horizontalAdvance(line_edit.text() or line_edit.placeholderText()),
                min(metrics.horizontalAdvance(self._sample), 480),
            )
            option = QStyleOptionFrame()
            line_edit.initStyleOption(option)
            width = line_edit.style().sizeFromContents(
                QStyle.ContentsType.CT_LineEdit, option,
                QSize(text_width + 24, metrics.height()), line_edit,
            ).width()
            required_width = max(required_width, width)
        field_width = min(required_width, max(1, max_dialog_width - overhead))
        for line_edit in (self.label, self.payee, self.remove_text):
            line_edit.setMinimumWidth(field_width)
        self.resize(
            min(max(self.width(), self.sizeHint().width()), max_dialog_width),
            min(self.sizeHint().height(), self.screen().availableGeometry().height() - 64),
        )

    def _accept_if_valid(self) -> None:
        if not self.payee.text().strip() or not self.remove_text.text().strip():
            _show_copyable_message(self, "Zweckbereinigung", "Empfänger und Text sind erforderlich.")
            return
        self.accept()


class _StandaloneRuleDialog(QDialog):
    def __init__(self, positions: list[ExpensePositionView], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Kategorienregel anlegen")
        layout = QFormLayout(self)
        self.position = QComboBox()
        for item in positions:
            self.position.addItem(f"{item.initials} · {item.label}", item.key)
        self.label = QLineEdit()
        self.payee = QLineEdit()
        self.iban = QLineEdit()
        self.purpose = QLineEdit()
        layout.addRow("Kategorie", self.position)
        layout.addRow("Bezeichnung", self.label)
        layout.addRow("Empfänger exakt", self.payee)
        layout.addRow("IBAN exakt", self.iban)
        layout.addRow("Zweck enthält", self.purpose)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        style_dialog_buttons(buttons)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        _make_labels_copyable(self)

    def _accept_if_valid(self) -> None:
        if not any((self.payee.text().strip(), self.iban.text().strip(), self.purpose.text().strip())):
            _show_copyable_message(self, "Zuordnungsregel", "Bitte mindestens ein Kriterium eingeben.")
            return
        self.accept()


class ExpenseReviewView(QWidget):
    """Review outgoing XeisWorks transactions with configurable positions."""

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._workers: dict[str, BackgroundWorker] = {}
        self._manual_workers: dict[str, BackgroundWorker] = {}
        self._assignment_workers: list[BackgroundWorker] = []
        self._tenant_loads: dict[
            str, tuple[list[BankExpenseRow], list[ExpensePositionView], tuple[date, date]]
        ] = {}
        self._tenant_period_states: dict[str, tuple[date, date]] = {}
        self._tenant_custom_periods: set[str] = set()
        self._document_refresh_tenants: set[str] = set()
        self._rule_reload_tenants: set[str] = set()
        self._missing_refresh_button: QPushButton | None = None
        self._invoice_button: QPushButton | None = None
        self._missing_refresh_icon = QIcon()
        self._missing_refresh_angle = 0
        self._missing_refresh_timer = QTimer(self)
        self._missing_refresh_timer.setInterval(90)
        self._missing_refresh_timer.timeout.connect(self._advance_missing_refresh_icon)
        self._period_reload_timer = QTimer(self)
        self._period_reload_timer.setSingleShot(True)
        self._period_reload_timer.setInterval(250)
        self._period_reload_timer.timeout.connect(self._load_cached_then_sync)
        self._cache_poll_timer = QTimer(self)
        self._cache_poll_timer.setInterval(60_000)
        self._cache_poll_timer.timeout.connect(self._poll_cache)
        self._cache_poll_timer.start()
        self._tenant_key = "xw"
        self._tenant_tabs = QTabBar()
        self._tenant_tabs.setObjectName("expenseTenantTabs")
        self._tenant_tabs.setAccessibleName("Mandant für die Ausgabenüberprüfung")
        self._tenant_tabs.setExpanding(True)
        self._tenant_tabs.setDrawBase(False)
        self._tenant_tabs.setMinimumHeight(36)
        self._tenant_tabs.addTab("XeisWorks")
        self._tenant_tabs.addTab("WüdaraMusi")
        self._rows: list[BankExpenseRow] = []
        self._all_rows: list[BankExpenseRow] = []
        self._positions: list[ExpensePositionView] = []
        self._manual_expenses: list[FlowExpense] = []
        self._shared_bank_expenses: list[BankExpenseRow] = []
        self._source_reload_pending = False
        self._period = QComboBox()
        self._period_sync = False
        self._start = QDateEdit()
        self._end = QDateEdit()
        self._account_label = QLabel()
        self._status = QLabel("Noch nicht geladen")
        self._sync_status = QLabel()
        self._sync_status.setWordWrap(True)
        self._category_filter = QComboBox()
        self._category_label = QLabel("Kategorie:")
        self._category_filter.addItem("Alle Kategorien", None)
        self._category_filter.addItem("Ohne Kategorie", "")
        self._missing_only = QCheckBox("Nur fehlende Belege anzeigen")
        self._unassigned_only = QCheckBox("Nur offene Zuordnungen anzeigen")
        self._table = DataTable(_HEADERS)
        self._manual_table = DataTable(ADDITIONAL_EXPENSE_HEADERS)
        self._manual_heading = QLabel("Zusätzliche Ausgaben – bar oder privat bezahlt")
        self._position_table = DataTable(["Kürzel", "Kategorie", "Farbe", "Aktiv"])
        self._position_table.apply_compact_density()
        self._rule_table = DataTable(["Kategorie", "Bezeichnung", "Empfänger", "IBAN", "Zweck", "Aktiv"])
        self._rule_table.apply_compact_density()
        self._supplier_table = DataTable(["Bezeichnung", "Empfänger", "IBAN", "Website", "Aktiv"])
        self._supplier_table.apply_compact_density()
        self._purpose_rule_table = DataTable(["Bezeichnung", "Empfänger", "Text entfernen", "Aktiv"])
        self._purpose_rule_table.apply_compact_density()
        for table in (self._position_table, self._rule_table, self._supplier_table, self._purpose_rule_table):
            header = table.horizontalHeader()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            header.setResizeContentsPrecision(-1)
        self._position_delegate = _PositionDelegate(self, diameter=19)
        self._document_delegate = _DocumentDelegate(self)
        self._bank_document_delegate = _DocumentDelegate(self, mode="receipt")
        self._portal_delegate = _DocumentDelegate(self, mode="portal")
        self._build_ui()
        self._start.dateChanged.connect(self._queue_period_reload)
        self._end.dateChanged.connect(self._queue_period_reload)
        QTimer.singleShot(0, self._load_cached_then_sync)

    @property
    def service(self) -> ExpenseAuditService:
        service = self._container.resolve(ExpenseAuditService)
        for_tenant = getattr(service, "for_tenant", None)
        return for_tenant(self._tenant_key) if callable(for_tenant) else service

    @property
    def flow_expense_client(self) -> XwFlowExpenseClient:
        return XwFlowExpenseClient(
            self._container.config,
            self._container.resolve(SecretService),
        )

    @property
    def _tenant_label(self) -> str:
        return "WüdaraMusi" if self._tenant_key == "wuedara" else "XeisWorks"

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self._tenant_tabs.currentChanged.connect(self._on_tenant_changed)
        root.addWidget(self._tenant_tabs)
        controls = QHBoxLayout()
        self._account_label.setText(f"Konto: {self._tenant_label}")
        controls.addWidget(self._account_label)
        self._start.setCalendarPopup(True)
        self._end.setCalendarPopup(True)
        today = datetime.now(tz=ZoneInfo("Europe/Vienna")).date()
        self._setup_period_selector(today)
        controls.addWidget(QLabel("Zeitraum:"))
        controls.addWidget(self._period)
        controls.addWidget(QLabel("Von:"))
        controls.addWidget(self._start)
        controls.addWidget(QLabel("Bis:"))
        controls.addWidget(self._end)
        overlap_label = QLabel("± 5 Tage bei Auswahl")
        self._overlap_label = overlap_label
        controls.addWidget(overlap_label)
        self._period.currentIndexChanged.connect(self._apply_period_preset)
        self._start.dateChanged.connect(self._mark_custom_period)
        self._end.dateChanged.connect(self._mark_custom_period)
        self._apply_period_preset(self._period.currentIndex())
        reload_button = ActionButton("Aktualisieren", "refresh")
        reload_button.clicked.connect(lambda: self._load(refresh=True))
        controls.addWidget(reload_button)
        controls.addStretch()
        root.addLayout(controls)
        root.addWidget(self._sync_status)
        root.addWidget(self._build_bank_tab(), stretch=1)
        self._settings_dialog = QDialog(self)
        screen = self.screen().availableGeometry()
        self._settings_dialog.resize(min(1000, screen.width() - 60), min(650, screen.height() - 80))
        settings_layout = QVBoxLayout(self._settings_dialog)
        settings_layout.addWidget(self._build_settings_tab())
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        style_dialog_buttons(close)
        close.rejected.connect(self._settings_dialog.reject)
        settings_layout.addWidget(close)
        self._apply_tenant_controls()

    def _setup_period_selector(self, today: date) -> None:
        self._period.clear()
        if self._tenant_key == "wuedara":
            year = today.year
            quarter = (today.month - 1) // 3 + 1
            for _ in range(3):
                self._period.addItem(f"Quartal {quarter} / {year}", ("quarter", year, quarter))
                if quarter == 1:
                    year -= 1
                    quarter = 4
                else:
                    quarter -= 1
            self._period.addItem("Benutzerdefiniert", _CUSTOM_PERIOD)
            self._period.setCurrentIndex(1)
            return
        month = today.replace(day=1)
        for _ in range(6):
            self._period.addItem(
                f"{_GERMAN_MONTHS[month.month - 1]} {month.year}",
                (month.year, month.month),
            )
            month = (month - timedelta(days=1)).replace(day=1)
        self._period.addItem("Benutzerdefiniert", _CUSTOM_PERIOD)
        self._period.setCurrentIndex(1)

    def _apply_period_preset(self, index: int) -> None:
        period = self._period_range(self._period.itemData(index))
        if period is None:
            self._queue_period_reload()
            return
        start, end = period
        self._period_sync = True
        try:
            self._start.setDate(QDate(start.year, start.month, start.day))
            self._end.setDate(QDate(end.year, end.month, end.day))
        finally:
            self._period_sync = False
        self._queue_period_reload()

    @staticmethod
    def _period_range(value: object) -> tuple[date, date] | None:
        if not isinstance(value, tuple):
            return None
        if len(value) == 2:
            year, month = value
            if not isinstance(year, int) or not isinstance(month, int):
                return None
            start = date(year, month, 1)
            next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
            return start, next_month - timedelta(days=1)
        if len(value) == 3 and value[0] == "quarter":
            _, year, quarter = value
            if not isinstance(year, int) or not isinstance(quarter, int) or not 1 <= quarter <= 4:
                return None
            start = date(year, (quarter - 1) * 3 + 1, 1)
            next_quarter = date(year + 1, 1, 1) if quarter == 4 else date(year, quarter * 3 + 1, 1)
            return start, next_quarter - timedelta(days=1)
        return None

    def _save_period_state(self) -> None:
        self._tenant_period_states[self._tenant_key] = self._selected_period()
        if self._period.currentData() == _CUSTOM_PERIOD:
            self._tenant_custom_periods.add(self._tenant_key)
        else:
            self._tenant_custom_periods.discard(self._tenant_key)

    def _selected_period(self) -> tuple[date, date]:
        return (
            cast(date, self._start.date().toPython()),
            cast(date, self._end.date().toPython()),
        )

    def _query_period(self) -> tuple[date, date]:
        start, end = self._selected_period()
        if self._period_range(self._period.currentData()) == (start, end):
            overlap = timedelta(days=_PERIOD_OVERLAP_DAYS)
            return start - overlap, end + overlap
        return start, end

    def _restore_period_state(self) -> None:
        saved = self._tenant_period_states.get(self._tenant_key)
        self._period_sync = True
        try:
            with QSignalBlocker(self._period):
                self._setup_period_selector(datetime.now(tz=ZoneInfo("Europe/Vienna")).date())
                if saved is None:
                    saved = self._period_range(self._period.currentData())
                if saved is None:
                    return
                matching_index = next(
                    (
                        index
                        for index in range(self._period.count())
                        if self._period_range(self._period.itemData(index)) == saved
                    ),
                    self._period.findData(_CUSTOM_PERIOD),
                )
                self._period.setCurrentIndex(
                    self._period.findData(_CUSTOM_PERIOD)
                    if self._tenant_key in self._tenant_custom_periods else matching_index
                )
            self._start.setDate(QDate(saved[0].year, saved[0].month, saved[0].day))
            self._end.setDate(QDate(saved[1].year, saved[1].month, saved[1].day))
        finally:
            self._period_sync = False

    def _mark_custom_period(self, _: QDate) -> None:
        if self._period_sync or self._period.currentData() == _CUSTOM_PERIOD:
            return
        self._period.setCurrentIndex(self._period.findData(_CUSTOM_PERIOD))

    def _configure_expense_table(self, table: DataTable) -> None:
        table.apply_compact_density(row_height=28)
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        for column in (0, 3):
            table.setItemDelegateForColumn(column, _ExpenseValueDelegate(table))
        table.setItemDelegateForColumn(4, self._position_delegate)
        table.setItemDelegateForColumn(5, self._bank_document_delegate)
        table.setItemDelegateForColumn(6, self._portal_delegate)
        header.setMinimumSectionSize(28)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setResizeContentsPrecision(-1)
        table.sortByColumn(0, Qt.SortOrder.AscendingOrder)

    def _build_bank_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self._category_label)
        self._category_filter.setAccessibleName("Kontobewegungen nach Kategorie filtern")
        self._category_filter.currentIndexChanged.connect(self._apply_bank_filters)
        toolbar.addWidget(self._category_filter)
        self._missing_only.setToolTip(
            "Nur geprüfte Kontobewegungen mit Lieferantenportal, aber ohne sevDesk-Beleg."
        )
        self._missing_only.toggled.connect(self._apply_bank_filters)
        toolbar.addWidget(self._missing_only)
        self._unassigned_only.toggled.connect(self._apply_bank_filters)
        toolbar.addWidget(self._unassigned_only)
        toolbar.addSpacing(12)
        toolbar.addWidget(self._status)
        toolbar.addStretch()
        self._add_button = ActionButton("Ausgabe", "draft")
        self._add_button.setToolTip("Neue zusätzliche Ausgabe")
        self._add_button.clicked.connect(self._add_manual_expense)
        self._missing_refresh_button = ActionButton("Belege", "refresh")
        self._missing_refresh_icon = self._missing_refresh_button.icon()
        self._missing_refresh_button.setIcon(self._missing_refresh_icon)
        self._missing_refresh_button.setToolTip(
            "Kontobewegungen, neue/geänderte sevDesk-Belege und zusätzliche Ausgaben aktualisieren"
        )
        self._missing_refresh_button.clicked.connect(self._refresh_receipts_and_manual_expenses)
        self._invoice_button = ActionButton("Rechnungen", "file")
        self._invoice_button.setToolTip("Rechnungen aus aktiven Verbindungen sammeln")
        self._invoice_button.clicked.connect(self._open_invoice_collector)
        self._settings_button = ActionButton("Einstellungen", "settings")
        self._settings_button.setToolTip("Einstellungen zur Ausgabenprüfung")
        self._settings_button.clicked.connect(self._open_settings)
        action_row = QHBoxLayout()
        for button in (self._add_button, self._missing_refresh_button, self._settings_button):
            button.setAccessibleName(button.toolTip())
            action_row.addWidget(button)
        action_row.insertWidget(action_row.count() - 1, self._invoice_button)
        action_row.addStretch()
        layout.addLayout(toolbar)
        layout.addLayout(action_row)
        self._configure_expense_table(self._table)
        self._table.doubleClicked.connect(self._on_bank_double_clicked)
        for table in (self._table, self._manual_table):
            table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            table.customContextMenuRequested.connect(
                lambda point, target=table: self._open_row_menu(target, point)
            )
        layout.addWidget(self._table, stretch=1)
        manual_header = QHBoxLayout()
        manual_header.addWidget(self._manual_heading)
        manual_header.addStretch()
        layout.addLayout(manual_header)
        self._configure_manual_table()
        layout.addWidget(self._manual_table)
        self._position_delegate.position_clicked.connect(self._assign_position)
        for delegate in (self._document_delegate, self._bank_document_delegate, self._portal_delegate):
            delegate.url_clicked.connect(self._open_url)
        self._portal_delegate.supplier_link_requested.connect(self._add_supplier_link_from_row)
        self._document_delegate.attachment_requested.connect(self._open_manual_attachment)
        return page

    def _open_invoice_collector(self) -> None:
        secret_service = self._container.resolve(SecretService)
        dialog = InvoiceCollectorDialog(
            tenant_id=self._tenant_key,
            graph_config_getter=secret_service.get_secret,
            parent=self,
        )
        dialog.exec()

    def _configure_manual_table(self) -> None:
        self._manual_table.apply_compact_density(row_height=32)
        header = self._manual_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setResizeContentsPrecision(-1)
        self._manual_table.setItemDelegateForColumn(3, _ExpenseValueDelegate(self._manual_table))
        self._manual_table.setItemDelegateForColumn(6, self._position_delegate)
        self._manual_table.setItemDelegateForColumn(7, self._document_delegate)
        self._manual_table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        header.geometriesChanged.connect(self._resize_manual_table)
        self._manual_table.horizontalScrollBar().rangeChanged.connect(self._resize_manual_table)
        self._resize_manual_table()

    def _resize_manual_table(self) -> None:
        table = self._manual_table
        scrollbar = table.horizontalScrollBar()
        scroll_height = scrollbar.sizeHint().height() if scrollbar.maximum() > 0 else 0
        table.setFixedHeight(
            table.horizontalHeader().height()
            + 2 * table.verticalHeader().defaultSectionSize()
            + 2 * table.frameWidth()
            + scroll_height
        )

    def _open_row_menu(self, table: DataTable, point: QPoint) -> None:
        index = table.indexAt(point)
        if not index.isValid():
            index = table.currentIndex()
        if not index.isValid():
            return
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        table.selectRow(index.row())
        menu = QMenu(table)
        for number, document in enumerate(row.get("__documents") or [], 1):
            action = menu.addAction(f"sevDesk: {document.get('document_number') or number}")
            action.triggered.connect(lambda checked=False, url=document.get("url", ""): self._open_url(url))
        urls = row.get("__supplier_urls") or ((row["__supplier_url"],) if row.get("__supplier_url") else ())
        for number, url in enumerate(urls, 1):
            action = menu.addAction(f"Portal {number} öffnen")
            action.setToolTip(url)
            action.triggered.connect(lambda checked=False, value=url: self._open_url(value))
        for number, attachment_id in enumerate(row.get("__manual_attachment_ids") or [], 1):
            action = menu.addAction(f"Anhang {number} öffnen")
            action.triggered.connect(lambda checked=False, value=attachment_id: self._open_manual_attachment(
                {**row, "__attachment_id": value}
            ))
        if table is self._table:
            menu.addSeparator()
            menu.addAction("Lieferantenportal hinzufügen …", lambda: self._add_supplier_link_from_row(row))
            menu.addAction("Lieferantenportale verwalten …", lambda: self._open_settings_tab(2))
            menu.addAction("Zweck / Referenz bereinigen …", self._add_purpose_rule_from_selected)
            menu.addAction("Zweckregeln verwalten …", lambda: self._open_settings_tab(3))
        if not menu.isEmpty():
            menu.exec(table.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _open_settings_tab(self, index: int) -> None:
        self._settings_tabs.setCurrentIndex(index)
        self._open_settings()

    def _on_bank_double_clicked(self, index: QModelIndex) -> None:
        if index.column() == 2:
            self._table.selectRow(index.row())
            self._add_purpose_rule_from_selected()

    def _open_settings(self) -> None:
        self._settings_dialog.setWindowTitle(f"Ausgabenprüfung – {self._tenant_label} – Einstellungen")
        self._refresh_settings()
        self._settings_dialog.exec()

    def _refresh_receipts_and_manual_expenses(self) -> None:
        self._refresh_missing_receipts()
        self._load_manual_expenses()

    def _build_settings_tab(self) -> QWidget:
        tabs = QTabWidget()
        self._settings_tabs = tabs
        positions = QWidget()
        position_layout = QVBoxLayout(positions)
        position_layout.addWidget(self._position_table)
        position_actions = QHBoxLayout()
        add_position = ActionButton("Kategorie", "draft")
        add_position.clicked.connect(lambda: self._edit_position(None))
        edit_position = ActionButton("Bearbeiten", "file")
        edit_position.clicked.connect(self._edit_selected_position)
        position_actions.addWidget(add_position)
        position_actions.addWidget(edit_position)
        position_actions.addStretch()
        position_layout.addLayout(position_actions)
        tabs.addTab(positions, "Kategorien")

        rules = QWidget()
        rule_layout = QVBoxLayout(rules)
        rule_layout.addWidget(self._rule_table)
        rule_actions = QHBoxLayout()
        add_rule = ActionButton("Regel", "draft")
        add_rule.clicked.connect(self._add_rule)
        toggle_rule = ActionButton("Aktiv / Inaktiv", "check")
        toggle_rule.clicked.connect(self._toggle_selected_rule)
        rule_actions.addWidget(add_rule)
        rule_actions.addWidget(toggle_rule)
        rule_actions.addStretch()
        rule_layout.addLayout(rule_actions)
        tabs.addTab(rules, "Zuordnungsregeln")

        suppliers = QWidget()
        self._supplier_table.doubleClicked.connect(lambda _index: self._edit_selected_supplier())
        supplier_layout = QVBoxLayout(suppliers)
        supplier_layout.addWidget(self._supplier_table)
        supplier_actions = QHBoxLayout()
        add_supplier = ActionButton("Portal", "draft")
        add_supplier.clicked.connect(self._add_supplier)
        toggle_supplier = ActionButton("Aktiv / Inaktiv", "check")
        toggle_supplier.clicked.connect(self._toggle_selected_supplier)
        edit_supplier = ActionButton("Bearbeiten", "file")
        edit_supplier.clicked.connect(self._edit_selected_supplier)
        supplier_actions.addWidget(add_supplier)
        supplier_actions.addWidget(edit_supplier)
        supplier_actions.addWidget(toggle_supplier)
        supplier_actions.addStretch()
        supplier_layout.addLayout(supplier_actions)
        tabs.addTab(suppliers, "Lieferantenportale")

        purpose_rules = QWidget()
        self._purpose_rule_table.doubleClicked.connect(lambda _index: self._edit_selected_purpose_rule())
        purpose_layout = QVBoxLayout(purpose_rules)
        purpose_layout.addWidget(self._purpose_rule_table)
        purpose_actions = QHBoxLayout()
        add_purpose = ActionButton("Zweckregel", "draft")
        add_purpose.clicked.connect(self._add_purpose_rule)
        edit_purpose = ActionButton("Bearbeiten", "file")
        edit_purpose.clicked.connect(self._edit_selected_purpose_rule)
        toggle_purpose = ActionButton("Aktiv / Inaktiv", "check")
        toggle_purpose.clicked.connect(self._toggle_selected_purpose_rule)
        purpose_actions.addWidget(add_purpose)
        purpose_actions.addWidget(edit_purpose)
        purpose_actions.addWidget(toggle_purpose)
        purpose_actions.addStretch()
        purpose_layout.addLayout(purpose_actions)
        tabs.addTab(purpose_rules, "Verwendungszwecke")
        return tabs

    def _load(
        self,
        *,
        refresh: bool = True,
        load_manual_expenses: bool = True,
        sync_after: bool = False,
        automatic: bool = False,
    ) -> None:
        tenant_key = self._tenant_key
        existing_worker = self._workers.get(tenant_key)
        if existing_worker is not None:
            return
        service = self.service
        self._sync_status.setText(
            "Gespeicherter Stand bleibt sichtbar · Aktualisierung im Hintergrund …"
            if refresh else "Gespeicherte Kontobewegungen werden geladen …"
        )
        period = self._query_period()
        start, end = period
        if refresh:
            self._document_refresh_tenants.add(tenant_key)
            self._sync_missing_refresh_indicator()

        def load_data() -> _ReviewLoad:
            if refresh:
                bank = service.synchronize_bank_expenses(start=start, end=end, force=not automatic)
            else:
                rows = service.list_bank_expenses(
                    start=start, end=end, refresh=False, outgoing_only=False
                )
                bank = BankExpenseLoad(
                    rows, document_scan_complete=all(row.document_link_scan_complete for row in rows)
                )
            shared_bank = (
                service.list_wuedara_shared_bank_expenses(start=start, end=end)
                if tenant_key == "wuedara" else []
            )
            positions = service.list_positions(enabled_only=False) if tenant_key == "xw" else []
            return _ReviewLoad(bank, positions, shared_bank)

        succeeded = False

        def loaded(payload: object) -> None:
            nonlocal succeeded
            if not isValid(self):
                return
            if not isinstance(payload, _ReviewLoad):
                self._on_load_error(tenant_key, TypeError("Ungültiges Ergebnis der Ausgabenprüfung."))
                return
            self._on_loaded(tenant_key, payload, period, refresh=refresh)
            succeeded = True

        worker = BackgroundWorker(load_data)
        self._workers[tenant_key] = worker
        worker.signals.result.connect(loaded)
        worker.signals.error.connect(
            lambda exc: self._on_load_error(tenant_key, exc)
            if isValid(self) and (
                tenant_key != self._tenant_key or period == self._query_period()
            )
            else None
        )
        worker.signals.finished.connect(
            lambda: self._on_load_finished(
                tenant_key, worker, period, sync_after=sync_after and succeeded
            )
        )
        worker.start()
        if load_manual_expenses:
            self._load_manual_expenses()

    def _load_cached_then_sync(self) -> None:
        if not isValid(self):
            return
        self._period_reload_timer.stop()
        if self._start.date() > self._end.date():
            self._sync_status.setText("Bitte einen gültigen Zeitraum wählen: Von darf nicht nach Bis liegen.")
            return
        cached = self._tenant_loads.get(self._tenant_key)
        if cached is not None and cached[2] != self._query_period():
            self._manual_expenses = []
            self._shared_bank_expenses = []
            self._manual_table.set_data([])
        self._load(refresh=False, sync_after=True)

    def _queue_period_reload(self) -> None:
        if not self._period_sync:
            self._update_overlap_label()
            self._period_reload_timer.start()

    def _update_overlap_label(self) -> None:
        start, end = self._query_period()
        overlap = (start, end) != self._selected_period()
        self._overlap_label.setText("± 5 Tage" if overlap else "Exakt")
        self._overlap_label.setToolTip(f"Anzeige und Synchronisierung: {start:%d.%m.%Y} – {end:%d.%m.%Y}")

    def _poll_cache(self) -> None:
        if self.isVisible() and self._tenant_key not in self._workers:
            self._load_cached_then_sync()

    def _load_manual_expenses(self) -> None:
        if not hasattr(self._container, "config"):
            return
        tenant_key = self._tenant_key
        existing_worker = self._manual_workers.get(tenant_key)
        if existing_worker is not None:
            return
        period = self._query_period()
        start, end = period
        client = self.flow_expense_client
        service = self.service

        def fetch_manual() -> list[FlowExpense]:
            positions = (
                service.list_positions(enabled_only=False) if tenant_key == "xw"
                else [WUEDARA_EXPENSE_POSITION]
            )
            category_snapshot = [position.__dict__ for position in positions]
            try:
                client.sync_categories(tenant_key=tenant_key, positions=category_snapshot)
            except httpx.HTTPError as exc:
                # Category mirroring is additive; a temporary bridge problem must
                # not hide already captured expenses.
                logger.warning("Ausgabenkategorien für %s nicht synchronisiert: %s", tenant_key, exc)
            return client.fetch_for_review(tenant_key=tenant_key, start=start, end=end)

        worker = BackgroundWorker(fetch_manual)
        self._manual_workers[tenant_key] = worker
        worker.signals.result.connect(
            lambda payload: self._on_manual_loaded(tenant_key, payload)
            if isValid(self) and period == self._query_period() else None
        )
        worker.signals.error.connect(
            lambda exc: self._on_manual_error(tenant_key, exc)
            if isValid(self) and period == self._query_period() else None
        )
        worker.signals.finished.connect(
            lambda: self._on_manual_load_finished(tenant_key, worker, period)
        )
        worker.start()

    def _on_manual_load_finished(
        self, tenant_key: str, worker: BackgroundWorker, period: tuple[date, date]
    ) -> None:
        if self._manual_workers.get(tenant_key) is not worker:
            return
        self._manual_workers.pop(tenant_key)
        if isValid(self) and tenant_key == self._tenant_key and period != self._query_period():
            self._load_manual_expenses()
        self._reload_shared_sources_if_ready()

    def _on_manual_error(self, tenant_key: str, exc: Exception) -> None:
        if isValid(self) and tenant_key == self._tenant_key:
            self._sync_status.setText(f"Zusätzliche Ausgaben nicht geladen: {exc}")

    def _on_manual_loaded(self, tenant_key: str, payload: object) -> None:
        if not isValid(self) or tenant_key != self._tenant_key:
            return
        self._manual_expenses = (
            [item for item in payload if isinstance(item, FlowExpense)]
            if isinstance(payload, list) else []
        )
        self._render_additional_expenses()

    def _render_additional_expenses(self) -> None:
        rows = manual_expense_rows(
            self._manual_expenses, self._positions, tenant_key=self._tenant_key
        )
        if self._tenant_key == "wuedara":
            rows.extend(shared_bank_expense_rows(self._shared_bank_expenses))
        self._manual_table.set_data(rows)
        self._manual_table.resizeColumnsToContents()

    def _open_manual_attachment(self, row: object) -> None:
        data = row if isinstance(row, dict) else {}
        expense_id = str(data.get("__manual_id") or "")
        attachment_ids = [str(item) for item in data.get("__manual_attachment_ids") or []]
        if not expense_id or not attachment_ids:
            return
        worker = BackgroundWorker(
            lambda: self.flow_expense_client.attachment_view_url(
                expense_id=expense_id, attachment_id=str(data.get("__attachment_id") or attachment_ids[0])
            )
        )
        worker.signals.result.connect(lambda url: self._open_url(url) if isValid(self) else None)
        worker.signals.error.connect(lambda exc: self._on_error(exc) if isValid(self) else None)
        worker.start()

    def _on_load_finished(
        self,
        tenant_key: str,
        worker: BackgroundWorker,
        period: tuple[date, date],
        *,
        sync_after: bool,
    ) -> None:
        if self._workers.get(tenant_key) is not worker:
            return
        self._workers.pop(tenant_key)
        self._document_refresh_tenants.discard(tenant_key)
        if not isValid(self):
            return
        if tenant_key == self._tenant_key:
            self._sync_missing_refresh_indicator()
            if period != self._query_period():
                self._load_cached_then_sync()
            elif tenant_key in self._rule_reload_tenants:
                self._rule_reload_tenants.discard(tenant_key)
                self._load(refresh=False, sync_after=sync_after, load_manual_expenses=False)
            elif sync_after:
                self._load(refresh=True, automatic=True, load_manual_expenses=False)
        self._reload_shared_sources_if_ready()

    def _on_load_error(self, tenant_key: str, exc: Exception) -> None:
        if isValid(self) and tenant_key == self._tenant_key:
            self._sync_status.setText(f"Aktualisierung fehlgeschlagen · Gespeicherter Stand bleibt sichtbar: {exc}")

    def _on_loaded(
        self,
        tenant_key: str,
        payload: _ReviewLoad,
        period: tuple[date, date],
        *,
        refresh: bool,
    ) -> None:
        all_rows = payload.bank.rows
        positions = payload.positions
        self._tenant_loads[tenant_key] = (all_rows, positions, period)
        if tenant_key != self._tenant_key or self._query_period() != period:
            return
        self._shared_bank_expenses = payload.shared_bank
        self._apply_tenant_load(all_rows, positions)
        if not refresh:
            self._sync_status.setText("Gespeicherter Stand")
        elif not payload.bank.document_scan_complete:
            self._sync_status.setText("Belegscan unvollständig · Vorhandene Belegverknüpfungen bleiben erhalten.")
        elif payload.bank.synced_at is not None:
            local_time = payload.bank.synced_at.astimezone(ZoneInfo("Europe/Vienna"))
            self._sync_status.setText(f"Gemeinsamer Cache · Stand {local_time:%d.%m.%Y %H:%M}")
        else:
            self._sync_status.setText("Kontobewegungen und Belegverknüpfungen aktualisiert")

    def _apply_tenant_load(
        self, all_rows: list[BankExpenseRow], positions: list[ExpensePositionView]
    ) -> None:
        self._positions = [position for position in positions if position.enabled]
        self._all_rows = all_rows
        self._rows = [row for row in all_rows if row.amount < 0]
        self._status.setText(f"{len(self._rows)} ausgehende Zahlungen")
        self._status.setToolTip(f"Konto {self._tenant_label}")
        self._refresh_category_filter(positions)
        self._render_additional_expenses()

    def _apply_bank_filters(self) -> None:
        categories_enabled = self._tenant_key == "xw"
        category = self._category_filter.currentData() if categories_enabled else None
        missing_only = self._missing_only.isChecked()
        rows = self._all_rows if missing_only else self._rows
        filtered = [
            row for row in rows
            if (category is None or row.position_key == category)
            and (
                not categories_enabled or not self._unassigned_only.isChecked()
                or not row.position_key
            )
            and (
                not missing_only
                or (row.supplier_url and row.document_link_scan_complete and not row.documents)
            )
        ]
        self._populate(self._table, filtered, receipt_mode=missing_only)

    def _on_tenant_changed(self, index: int) -> None:
        tenant_key = "wuedara" if index == 1 else "xw"
        if tenant_key == self._tenant_key:
            return
        self._save_period_state()
        self._tenant_key = tenant_key
        self._source_reload_pending = False
        self._account_label.setText(f"Konto: {self._tenant_label}")
        self._restore_period_state()
        self._update_overlap_label()
        self._period_reload_timer.stop()
        for table in (self._table, self._manual_table):
            table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self._apply_tenant_controls()
        self._manual_expenses = []
        self._shared_bank_expenses = []
        cached = self._tenant_loads.get(tenant_key)
        has_cached_period = cached is not None and cached[2] == self._query_period()
        if cached is not None and has_cached_period:
            self._apply_tenant_load(cached[0], cached[1])
        else:
            self._rows = []
            self._all_rows = []
            self._table.set_data([])
            self._status.setText("Noch nicht geladen")
        self._manual_table.set_data([])
        self._sync_missing_refresh_indicator()
        worker = self._workers.get(tenant_key)
        if worker is None:
            self._load_cached_then_sync()
        else:
            self._sync_status.setText(f"Konto {self._tenant_label} wird geladen …")
        self._load_manual_expenses()

    def _apply_tenant_controls(self) -> None:
        categories_enabled = self._tenant_key == "xw"
        self._category_label.setVisible(categories_enabled)
        self._category_filter.setVisible(categories_enabled)
        self._unassigned_only.setVisible(categories_enabled)
        self._table.setColumnHidden(4, not categories_enabled)
        self._manual_table.setColumnHidden(6, not categories_enabled)
        self._settings_tabs.setTabVisible(0, categories_enabled)
        self._settings_tabs.setTabVisible(1, categories_enabled)
        if not categories_enabled and self._settings_tabs.currentIndex() < 2:
            self._settings_tabs.setCurrentIndex(2)
        self._manual_heading.setText(
            "Zusätzliche Ausgaben – bar, privat oder über XeisWorks bezahlt"
            if not categories_enabled else "Zusätzliche Ausgaben – bar oder privat bezahlt"
        )

    def _populate(
        self, table: DataTable, rows: list[BankExpenseRow], *, receipt_mode: bool = False
    ) -> None:
        position_payload = [position.__dict__ for position in self._positions]
        period_start, period_end = self._selected_period()
        table.set_data(
            [
                {
                    "Datum": row.value_date.strftime("%d.%m.%Y"),
                    "__sort__Datum": row.value_date.isoformat(),
                    "__tooltip__Datum": "Überlappender Zeitraum (± 5 Tage)"
                    if not period_start <= row.value_date <= period_end else row.value_date.strftime("%d.%m.%Y"),
                    "__semantic__Datum": "warning" if not period_start <= row.value_date <= period_end else "",
                    "__sort__Betrag": row.amount,
                    "Empfänger": row.payee,
                    "Zweck / Referenz": _short_reference(row.purpose),
                    "__sort__Zweck / Referenz": row.purpose,
                    "Betrag": self._amount_text(row, receipt_mode=receipt_mode),
                    "Kategorie": "",
                    "Beleg": self._document_text(row),
                    "+": "",
                    "__sort__Beleg": len(row.documents),
                    "__sort__+": 0 if row.documents else 1 if (row.supplier_urls or row.supplier_url) else 2,
                    "__transaction_id": row.transaction_id,
                    "__iban": row.iban,
                    "__payee": row.payee,
                    "__purpose": row.purpose,
                    "__raw_payee": row.raw_payee,
                    "__original_details": format_expense_original_details(
                        raw_payee=row.raw_payee,
                        raw_payment_reference=row.raw_payment_reference,
                        raw_purpose=row.raw_purpose,
                        source=row.display_source,
                        confidence=row.display_confidence,
                    ),
                    "__positions": position_payload,
                    "__position_key": row.position_key,
                    "__documents": [document.__dict__ for document in row.documents],
                    "__supplier_url": row.supplier_url,
                    "__supplier_urls": row.supplier_urls,
                    "__tooltip__Empfänger": _wrapped_tooltip(format_expense_original_details(
                        raw_payee=row.raw_payee,
                        raw_payment_reference=row.raw_payment_reference,
                        raw_purpose=row.raw_purpose,
                        source=row.display_source,
                        confidence=row.display_confidence,
                    )),
                    "__tooltip__Zweck / Referenz": _wrapped_tooltip(f"Anzeige: {row.purpose or '—'}\n" + format_expense_original_details(
                        raw_payee=row.raw_payee,
                        raw_payment_reference=row.raw_payment_reference,
                        raw_purpose=row.raw_purpose,
                        source=row.display_source,
                        confidence=row.display_confidence,
                    ) + "\nDoppelklick: Verwendungszweck für diesen Empfänger bereinigen"),
                    "__tooltip__Kategorie": self._position_tooltip(row),
                    "__tooltip__Beleg": _wrapped_tooltip(self._document_tooltip(row)),
                    "__tooltip__+": _wrapped_tooltip(self._portal_tooltip(row)) if not row.documents else "",
                    "__align__Beleg": "center",
                    "__align__Betrag": "right",
                    "__align__Kategorie": "center",
                    "__semantic__Betrag": "danger" if row.amount < 0 else "success" if row.amount > 0 else "",
                }
                for row in rows
            ]
        )
        table.resizeColumnsToContents()

    @staticmethod
    def _amount_text(row: BankExpenseRow, *, receipt_mode: bool) -> str:
        amount = format_euro_amount(row.amount)
        return f"+{amount}" if receipt_mode and row.amount > 0 else amount

    @staticmethod
    def _document_text(row: BankExpenseRow) -> str:
        return "" if row.documents else "-"

    @staticmethod
    def _document_tooltip(row: BankExpenseRow) -> str:
        parts = ["Belegscan unvollständig" if not row.document_link_scan_complete
                 else "Beleg vorhanden" if row.documents else "Kein sevDesk-Beleg verknüpft"]
        parts.extend(f"sevDesk öffnen: {doc.document_number}" for doc in row.documents)
        if len(row.documents) > 1:
            parts.append("Klick: Beleg auswählen")
        return "\n".join(parts)

    @staticmethod
    def _portal_tooltip(row: BankExpenseRow) -> str:
        if row.documents:
            return ""
        supplier_urls = row.supplier_urls or ((row.supplier_url,) if row.supplier_url else ())
        if not supplier_urls:
            return "Lieferantenportal-Link hinzufügen"
        return "\n".join(
            ["Lieferantenportal öffnen" if len(supplier_urls) == 1 else "Lieferantenportal auswählen"]
            + list(supplier_urls)
        )

    @staticmethod
    def _position_tooltip(row: BankExpenseRow) -> str:
        if not row.position_key:
            return "Noch nicht zugeordnet"
        suffix = f" · {row.position_rule_label}" if row.position_rule_label else ""
        return f"{row.position_source or 'zugeordnet'}{suffix}"

    def _assign_position(self, transaction_id: str, position_key: str) -> None:
        if self._tenant_key != "xw":
            _show_copyable_message(
                self, "Kategorie", "Kategorien werden nur im Bereich XeisWorks zugeordnet."
            )
            return
        if transaction_id.startswith("manual:"):
            self._assign_manual_position(transaction_id.removeprefix("manual:"), position_key)
            return
        self._all_rows = [
            replace(row, position_key=position_key, position_source="manual")
            if row.transaction_id == transaction_id
            else row
            for row in self._all_rows
        ]
        self._rows = [row for row in self._all_rows if row.amount < 0]
        self._tenant_loads[self._tenant_key] = (
            self._all_rows,
            self._positions,
            self._query_period(),
        )
        self._apply_bank_filters()
        self._table.clearSelection()
        QTimer.singleShot(0, self._table.clearSelection)

        service = self.service
        worker = BackgroundWorker(
            lambda: service.assign_transaction_position(
                transaction_id=transaction_id, position_key=position_key
            )
        )
        worker.signals.error.connect(self._on_error)
        worker.signals.result.connect(lambda _: self._on_assignment_saved(manual=False))
        worker.signals.finished.connect(lambda: self._assignment_workers.remove(worker))
        self._assignment_workers.append(worker)
        worker.start()

    def _assign_manual_position(self, expense_id: str, position_key: str) -> None:
        selected = next(
            (row for row in self._manual_table.source_rows_data() if row.get("__manual_id") == expense_id),
            None,
        )
        if not selected:
            return
        position = next((item for item in self._positions if item.key == position_key), None)
        if position is None:
            return
        client = self.flow_expense_client
        worker = BackgroundWorker(
            lambda: client.update_category(
                expense_id=expense_id,
                version=int(selected.get("__manual_version") or 1),
                category_key=position_key,
                category_label=position.label,
            )
        )
        worker.signals.result.connect(lambda _: self._on_assignment_saved(manual=True))
        worker.signals.error.connect(lambda exc: self._on_manual_error("xw", exc))
        worker.signals.finished.connect(lambda: self._assignment_workers.remove(worker))
        self._assignment_workers.append(worker)
        worker.start()

    def _on_assignment_saved(self, *, manual: bool) -> None:
        if not isValid(self):
            return
        if self._tenant_key == "wuedara":
            self._source_reload_pending = True
            self._reload_shared_sources_if_ready()
        elif manual:
            self._load_manual_expenses()

    def _reload_shared_sources_if_ready(self) -> None:
        if (
            isValid(self) and self._tenant_key == "wuedara" and self._source_reload_pending
            and self._tenant_key not in self._workers
            and self._tenant_key not in self._manual_workers
        ):
            self._source_reload_pending = False
            self._load_cached_then_sync()

    def _refresh_missing_receipts(self) -> None:
        worker = self._workers.get(self._tenant_key)
        if worker is not None:
            return
        self._load(refresh=True, load_manual_expenses=False)

    def _sync_missing_refresh_indicator(self) -> None:
        self._set_missing_refresh_pending(self._tenant_key in self._document_refresh_tenants)

    def _set_missing_refresh_pending(self, pending: bool) -> None:
        if self._missing_refresh_button is None:
            return
        self._missing_refresh_button.setEnabled(not pending)
        if pending:
            self._missing_refresh_angle = 0
            self._missing_refresh_timer.start()
            return
        self._missing_refresh_timer.stop()
        self._missing_refresh_button.setIcon(self._missing_refresh_icon)

    def _advance_missing_refresh_icon(self) -> None:
        if self._missing_refresh_button is None:
            return
        self._missing_refresh_angle = (self._missing_refresh_angle + 45) % 360
        pixmap = self._missing_refresh_icon.pixmap(QSize(16, 16))
        if pixmap.isNull():
            return
        self._missing_refresh_button.setIcon(
            QIcon(pixmap.transformed(QTransform().rotate(self._missing_refresh_angle)))
        )

    def _remember_selected_rule(self) -> None:
        selected = self._table.selected_row_data()
        if not selected:
            _show_copyable_message(self, "Ausgabenprüfung", "Bitte zuerst eine Zahlung auswählen.")
            return
        dialog = _RuleDialog(
            self._positions,
            position_key=str(selected.get("__position_key") or ""),
            payee=str(selected.get("__payee") or ""),
            iban=str(selected.get("__iban") or ""),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.service.remember_position_rule(
            transaction_id=str(selected.get("__transaction_id") or ""),
            position_key=str(dialog.position.currentData()),
            payee=str(selected.get("__payee") or "") if dialog.use_payee.isChecked() else "",
            iban=str(selected.get("__iban") or "") if dialog.use_iban.isChecked() else "",
            purpose_contains=dialog.keyword.text().strip(),
        )
        self._load(refresh=False)

    def _refresh_category_filter(self, positions: list[ExpensePositionView]) -> None:
        if self._tenant_key != "xw":
            self._apply_bank_filters()
            return
        category = self._category_filter.currentData()
        with QSignalBlocker(self._category_filter):
            self._category_filter.clear()
            self._category_filter.addItem("Alle Kategorien", None)
            self._category_filter.addItem("Ohne Kategorie", "")
            for position in positions:
                self._category_filter.addItem(
                    f"{position.initials} · {position.label}", position.key
                )
            self._category_filter.setCurrentIndex(
                max(0, self._category_filter.findData(category))
            )
        self._apply_bank_filters()

    def _refresh_settings(self) -> None:
        positions = (
            self.service.list_positions(enabled_only=False) if self._tenant_key == "xw" else []
        )
        self._refresh_category_filter(positions)
        self._position_table.set_data(
            [
                {
                    "Kürzel": item.initials,
                    "Kategorie": item.label,
                    "Farbe": item.color,
                    "Aktiv": "ja" if item.enabled else "nein",
                    "__key": item.key,
                }
                for item in positions
            ]
        )
        self._rule_table.set_data(
            [
                {
                    "Kategorie": str(getattr(item, "position_key", "")).upper(),
                    "Bezeichnung": str(getattr(item, "label", "")),
                    "Empfänger": str(getattr(item, "payee_normalized", "")),
                    "IBAN": _RuleDialog._masked_iban(str(getattr(item, "counterparty_iban", ""))),
                    "Zweck": str(getattr(item, "purpose_contains", "")),
                    "Aktiv": "ja" if getattr(item, "enabled", False) else "nein",
                    "__id": str(getattr(item, "id", "")),
                    "__enabled": bool(getattr(item, "enabled", False)),
                }
                for item in (
                    self.service.list_position_rules() if self._tenant_key == "xw" else []
                )
            ]
        )
        self._supplier_table.set_data(
            [
                {
                    "Bezeichnung": str(getattr(item, "label", "")),
                    "Empfänger": str(getattr(item, "payee_normalized", "")),
                    "IBAN": _RuleDialog._masked_iban(str(getattr(item, "counterparty_iban", ""))),
                    "Website": _short_reference(str(getattr(item, "url", ""))),
                    "__tooltip__Website": _wrapped_tooltip(str(getattr(item, "url", ""))),
                    "__sort__Website": str(getattr(item, "url", "")),
                    "Aktiv": "ja" if getattr(item, "enabled", False) else "nein",
                    "__id": str(getattr(item, "id", "")),
                    "__enabled": bool(getattr(item, "enabled", False)),
                }
                for item in self.service.list_supplier_links()
            ]
        )
        self._purpose_rule_table.set_data(
            [
                {
                    "Bezeichnung": str(getattr(item, "label", "")),
                    "Empfänger": str(getattr(item, "payee_normalized", "")),
                    "Text entfernen": _short_reference(str(getattr(item, "remove_text", ""))),
                    "__tooltip__Text entfernen": _wrapped_tooltip(str(getattr(item, "remove_text", ""))),
                    "__sort__Text entfernen": str(getattr(item, "remove_text", "")),
                    "Aktiv": "ja" if getattr(item, "enabled", False) else "nein",
                    "__id": str(getattr(item, "id", "")),
                    "__enabled": bool(getattr(item, "enabled", False)),
                }
                for item in self.service.list_purpose_rules()
            ]
        )

    def _edit_selected_position(self) -> None:
        selected = self._position_table.selected_row_data()
        if not selected:
            return
        position = next(
            (
                item
                for item in self.service.list_positions(enabled_only=False)
                if item.key == selected.get("__key")
            ),
            None,
        )
        self._edit_position(position)

    def _edit_position(self, position: ExpensePositionView | None) -> None:
        dialog = _PositionDialog(position, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.service.save_position(
            key=dialog.key.text().strip().lower(),
            label=dialog.label.text().strip(),
            initials=dialog.initials.text().strip(),
            color=dialog.color.text().strip(),
            enabled=dialog.enabled.isChecked(),
        )
        self._positions = self.service.list_positions()
        self._tenant_loads[self._tenant_key] = (
            self._all_rows,
            self._positions,
            self._query_period(),
        )
        self._apply_tenant_load(self._all_rows, self._positions)

    def _toggle_selected_rule(self) -> None:
        selected = self._rule_table.selected_row_data()
        if selected and self.service.set_position_rule_enabled(
            str(selected.get("__id") or ""), not bool(selected.get("__enabled"))
        ):
            self._refresh_settings()

    def _add_rule(self) -> None:
        dialog = _StandaloneRuleDialog(self._positions, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.service.add_position_rule(
            position_key=str(dialog.position.currentData()),
            label=dialog.label.text(),
            payee=dialog.payee.text(),
            iban=dialog.iban.text(),
            purpose_contains=dialog.purpose.text(),
        )
        self._refresh_settings()

    def _add_supplier(self) -> None:
        dialog = _SupplierDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self._save_new_supplier_links(dialog)
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Lieferantenportal", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        self._refresh_rules_in_table()

    def _add_supplier_link_from_row(self, row: object) -> None:
        data = row if isinstance(row, dict) else {}
        payee = str(data.get("__raw_payee") or data.get("__payee") or "")
        dialog = _SupplierDialog(label=str(data.get("__payee") or payee), payee=payee, iban=str(data.get("__iban") or ""), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self._save_new_supplier_links(dialog)
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Lieferantenportal", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        self._refresh_rules_in_table()

    def _edit_selected_supplier(self) -> None:
        selected = self._supplier_table.selected_row_data()
        if not selected:
            return
        supplier = next(
            (item for item in self.service.list_supplier_links() if str(item.id) == selected.get("__id")),
            None,
        )
        if supplier is None:
            return
        dialog = _SupplierDialog(
            label=supplier.label,
            payee=supplier.payee_normalized,
            iban=supplier.counterparty_iban,
            url=supplier.url,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.save_supplier_links(
                link_id=str(supplier.id), payee=dialog.payee.text(),
                iban=dialog.iban.text(), label=dialog.label.text(),
                urls=self._supplier_urls_from_dialog(dialog),
            )
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Lieferantenportal", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        self._refresh_rules_in_table()

    def _save_new_supplier_links(self, dialog: _SupplierDialog) -> None:
        self.service.save_supplier_links(
            payee=dialog.payee.text(), iban=dialog.iban.text(),
            label=dialog.label.text(), urls=self._supplier_urls_from_dialog(dialog),
        )

    @staticmethod
    def _supplier_urls_from_dialog(dialog: _SupplierDialog) -> list[str]:
        urls = dialog.urls()
        if not urls:
            raise ValueError("Bitte mindestens einen Lieferantenlink eingeben")
        if not dialog.payee.text().strip():
            raise ValueError("Bitte einen Empfänger eingeben")
        if any(not QUrl(url).isValid() or QUrl(url).scheme() != "https" or not QUrl(url).host() for url in urls):
            raise ValueError("Bitte vollständige HTTPS-Adressen eingeben (z. B. https://portal.example.com)")
        return urls

    def _refresh_rules_in_table(self) -> None:
        """Reload persisted portal and purpose rules, even during an in-flight sync."""
        self._refresh_settings()
        self._rule_reload_tenants.add(self._tenant_key)
        if self._tenant_key not in self._workers:
            self._rule_reload_tenants.discard(self._tenant_key)
            self._load(refresh=False, load_manual_expenses=False)

    def _toggle_selected_supplier(self) -> None:
        selected = self._supplier_table.selected_row_data()
        if not selected:
            return
        try:
            changed = self.service.set_supplier_link_enabled(
                str(selected.get("__id") or ""), not bool(selected.get("__enabled"))
            )
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Lieferantenportal", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        if changed:
            self._refresh_rules_in_table()

    def _add_purpose_rule_from_selected(self) -> None:
        selected = self._table.selected_row_data()
        if not selected:
            _show_copyable_message(self, "Zweckbereinigung", "Bitte zuerst eine Zahlung auswählen.")
            return
        payee = str(selected.get("__raw_payee") or selected.get("__payee") or "")
        dialog = _PurposeRuleDialog(
            label=payee,
            payee=payee,
            sample=str(selected.get("__purpose") or ""),
            original_details=str(selected.get("__original_details") or ""),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.add_purpose_rule(
                payee=dialog.payee.text(),
                remove_text=dialog.remove_text.text(),
                label=dialog.label.text(),
            )
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Zweckbereinigung", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        self._refresh_rules_in_table()

    def _add_purpose_rule(self) -> None:
        dialog = _PurposeRuleDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.add_purpose_rule(
                payee=dialog.payee.text(),
                remove_text=dialog.remove_text.text(),
                label=dialog.label.text(),
            )
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Zweckbereinigung", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        self._refresh_rules_in_table()

    def _edit_selected_purpose_rule(self) -> None:
        selected = self._purpose_rule_table.selected_row_data()
        if not selected:
            return
        rule = next(
            (item for item in self.service.list_purpose_rules() if str(item.id) == selected.get("__id")),
            None,
        )
        if rule is None:
            return
        dialog = _PurposeRuleDialog(
            label=rule.label,
            payee=rule.payee_normalized,
            remove_text=rule.remove_text,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.update_purpose_rule(
                rule_id=str(rule.id),
                payee=dialog.payee.text(),
                remove_text=dialog.remove_text.text(),
                label=dialog.label.text(),
            )
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Zweckbereinigung", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        self._refresh_rules_in_table()

    def _toggle_selected_purpose_rule(self) -> None:
        selected = self._purpose_rule_table.selected_row_data()
        if not selected:
            return
        try:
            changed = self.service.set_purpose_rule_enabled(
                str(selected.get("__id") or ""), not bool(selected.get("__enabled"))
            )
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            _show_copyable_message(self, "Zweckbereinigung", _rule_error_text(exc), QMessageBox.Icon.Warning)
            return
        if changed:
            self._refresh_rules_in_table()

    def _add_manual_expense(self) -> None:
        if not hasattr(self._container, "config"):
            _show_copyable_message(self, "Zusätzliche Ausgabe", "XW-Flow Ausgaben-Bridge ist in diesem Testcontainer nicht verfügbar.", QMessageBox.Icon.Warning)
            return
        if not self.flow_expense_client.is_configured():
            _show_copyable_message(self, "Zusätzliche Ausgabe", "XW-Flow Ausgaben-Bridge ist nicht konfiguriert.", QMessageBox.Icon.Warning)
            return
        dialog = ManualExpenseDialog(self.flow_expense_client, self._tenant_key, self._positions, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._load_manual_expenses()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._tenant_key in self._tenant_loads and self._tenant_key not in self._workers:
            QTimer.singleShot(0, self._load_cached_then_sync)

    @staticmethod
    def _open_url(url: str) -> None:
        if url.startswith("https://"):
            QDesktopServices.openUrl(QUrl(url))

    def _on_error(self, exc: Exception) -> None:
        self._sync_status.setText("Abruf fehlgeschlagen")
        _show_copyable_message(self, "Ausgabenprüfung", str(exc), QMessageBox.Icon.Warning)
