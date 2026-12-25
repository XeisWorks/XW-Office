"""Rechnungen module — invoice list from sevDesk."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
import html
import logging
import math
import os
import re
import time
from tempfile import TemporaryDirectory
from pathlib import Path
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QSortFilterProxyModel,
    QRect,
    QSize,
    QSizeF,
    QTimer,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCloseEvent,
    QDesktopServices,
    QFont,
    QHideEvent,
    QHelpEvent,
    QIcon,
    QImage,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHeaderView,
    QStyledItemDelegate,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOptionViewItem,
    QTableView,
    QTabWidget,
    QTextBrowser,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from xw_office.core.performance_metrics import performance_metrics
from xw_office.core.signals import AppSignals
from xw_office.core.types import ModuleKey
from xw_office.core.worker import BackgroundWorker
from xw_office.services.background_jobs.service import BackgroundJobManager, CancelToken, JobHandle
from xw_office.services.daily_business.service import DailyBusinessService
from xw_office.services.draft_invoice.service import (
    DraftInvoiceService,
    ProductIssueDecision,
    ProductPreflightApplyResult,
    ProductPreflightPlan,
    UnreleasedTitleIssue,
)
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.invoice_processing.run_history import (
    START_HISTORY_LIMIT, merge_start_history, recover_run_membership_from_logs, start_run_identity,
)
from xw_office.core.app_paths import find_repo_root
from xw_office.services.invoice_processing.shipping_plan import (
    compact_customer_name,
    missing_customer_name,
    valid_iso_date,
)
from xw_office.ui.widgets.semantic_text import set_text_role
from xw_office.ui.modules.rechnungen.start_hold_dialog import StartHoldDialog
from xw_office.ui.modules.rechnungen.design import (
    ACCENT, BORDER, CANVAS, DANGER, MUTED, RAISED, SELECTION, SUCCESS, SURFACE, TABLE_STYLE,
    TEXT, WARNING, WORKSPACE_STYLE, action_icon, configure_button,
)
from xw_office.services.invoice_processing.context import InvoiceWorkContext
from xw_office.services.digital_licenses import DigitalLicenseCase, DigitalLicenseService
from xw_office.services.inventory import InventoryService
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.mailing.outlook_compose import open_classic_outlook_draft
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.ui.modules.rechnungen.plc_evidence_dialog import PlcEvidenceDialog
from xw_office.services.printer_status.service import PrinterStatusService
from xw_office.services.products.catalog import (
    ProductCatalogService,
    StockStatus,
    clean_unreleased_match_title,
    normalize_legacy_title,
)
from xw_office.services.invoice_processing.operation_claims import OperationClaim
from xw_office.services.products.print_decision import (
    MISSING_PART_AFTER_PRINT,
    PieceBlock,
    PrintDecisionEngine,
    resolve_piece_print_config,
)
from xw_office.services.customer_aftercare.service import CustomerAftercareService
from xw_office.services.customer_aftercare.redelivery import (
    CustomerAftercareRedeliveryService,
    RedeliveryContext,
)
from xw_office.repositories.customer_aftercare import CustomerAftercareRepository
from xw_office.services.secrets.service import SecretService
from xw_office.services.sendungen.service import OffeneSendungenService
from xw_office.services.drucke.service import OffeneDruckeService
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.sevdesk.urls import sevdesk_invoice_url
from xw_office.ui.modules.rechnungen.offene_ueberweisungen_dialog import OffeneUeberweisungenDialog
from xw_office.services.wix.client import WixOrdersClient
from xw_office.ui.modules.rechnungen.customer_aftercare_manager_dialog import (
    CustomerAftercareManagerDialog,
)
from xw_office.ui.modules.rechnungen.digital_licenses_dialog import DigitalLicensesDialog
from xw_office.ui.modules.rechnungen.offene_sendungen_dialog import OffeneSendungenDialog
from xw_office.ui.modules.rechnungen.redelivery_dialog import RedeliveryDialog, RedeliveryDialogOutcome
from xw_office.ui.modules.rechnungen.offene_drucke_dialog import OffeneDruckeDialog
from xw_office.ui.modules.rechnungen.special_order_dialog import SpecialOrderDialog
from xw_office.ui.modules.rechnungen.open_invoice_overview import (
    _cached_order_customer_name,
    BuyerNote,
    OpenInvoiceOverview,
    PrintProductAggregate,
    UnreleasedAssignment,
    open_invoice_overview_key,
    overview_from_visible_summaries,
    overview_payload_from_object,
    plan_open_print_products,
    resolve_open_invoice_overview,
)
from xw_office.ui.modules.rechnungen.plc_label_dialog import (
    PlcLabelPrintDialog,
    queue_archived_plc_customs,
    queue_archived_plc_label,
    queue_packing_lists,
)
from xw_office.ui.modules.rechnungen.plc_statistics_dialog import PlcStatisticsDialog
from xw_office.ui.modules.rechnungen.product_preflight_dialog import ProductPreflightDialog
from xw_office.ui.dialogs.unreleased_title_dialog import (
    UnreleasedProductEditDialog,
    UnreleasedTitleDialog,
    UnreleasedTitleSplitDialog,
)
from xw_office.ui.modules.rechnungen.refunds_dialog import RefundsDialog
from xw_office.ui.modules.rechnungen.inventory_alerts_dialog import InventoryAlertsDialog
from xw_office.ui.widgets.data_table import DataTable
from xw_office.ui.widgets.progress_overlay import ProgressOverlay
from xw_office.ui.widgets.busy_spinner import SearchStatusBanner
from xw_office.ui.widgets.search_bar import SearchBar
from xw_office.ui.widgets.toolbar import Toolbar

if TYPE_CHECKING:
    from xw_office.core.container import Container

logger = logging.getLogger(__name__)


def _int_or_default(value: object, default: int) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _list_payload(value: object) -> list[object]:
    return value if isinstance(value, list) else []


@dataclass
class _PrintRunSnapshot:
    print_products: list[PrintProductAggregate]
    buyer_notes: list[BuyerNote]
    unreleased_assignments: list[UnreleasedAssignment]
    customers: list[dict[str, str]]
    products_complete: bool
    saved_at: str
    invoice_print_ids: list[str]
    label_print_ids: list[str]
    run_id: str = ""
    mode_label: str = "START"
    processed: int = 0
    failures: int = 0
    blocked_mail_claims: int = 0
    deferred_outputs: int = 0
    membership_verified: bool = False
    selected_only: bool = False


@dataclass(frozen=True)
class _PlcArchiveLookup:
    key: tuple[str, str]
    generation: int
    label_path: str
    label_paths: tuple[str, ...]
    customs_path: str
    packing_list_paths: tuple[str, ...]


@dataclass(frozen=True)
class _ArchivedPlcReprintResult:
    label_job_id: str
    customs_job_id: str


@dataclass(frozen=True)
class _RunOutputPrintRequest:
    invoice_ids: tuple[str, ...]
    labels: bool


_TABLE_COLUMNS = [
    "sevDesk",
    "WIX",
    "Datum",
    "Versand",
    "🔎",
    "BETRAG",
    "Kunde",
    "AKTIONEN",
    "FULFILLMENT",
    "START",
    "ID",
]

_PAGE_SIZE = 10
_DRAFT_STATUS = 100
_OPEN_STATUS: int | None = None
_DRAFT_INITIAL_LOAD_LIMIT = 50
_OPEN_AUTO_LOAD_LIMIT = 50
_RECENT_INVOICE_LOAD_TIMEOUT_SECONDS = 12.0
# Contexts are immutable enough for one application session.  The persistent
# Wix snapshot cache is retained for 180 days; dropping the UI representation
# after 75 seconds only caused needless conversion work when users revisited a
# row in the same list.
_WIX_CONTEXT_CACHE_TTL_SECONDS = 6 * 60 * 60
# Warmup must never compete noticeably with a user's row selection. One
# reference per idle slice keeps cache fill useful without multi-second bursts
# of JSON/product mapping work that starve the Qt event loop.
_WIX_WARM_BATCH_SIZE = 1
_WIX_WARM_IDLE_DELAY_MS = 1000
_WIX_WARM_QUEUE_LIMIT = 8
_SIDE_JOB_QUEUE = "rechnungen-side"
_PRIORITY_OPEN_OVERVIEW = 10
_PRIORITY_HINT_PREFETCH = 20
_PRIORITY_WIX_WARMUP = 30
# Rows are resolved concurrently within a batch (see _create_open_overview_worker),
# so a larger batch cuts the number of sequential job round-trips without adding
# more concurrent Wix requests per round-trip than before.
_OPEN_OVERVIEW_BATCH_SIZE = 4


def _paint_invoice_row_background(
    painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
) -> None:
    if option.state & QStyle.StateFlag.State_Selected:
        color = SELECTION
    elif option.state & QStyle.StateFlag.State_MouseOver:
        color = RAISED
    else:
        color = SURFACE if index.row() % 2 else CANVAS
    painter.fillRect(option.rect, QColor(color))


class _HintsIconDelegate(QStyledItemDelegate):
    """Paint invoice hint icons in a compact row-friendly style."""

    _ICON_FILES = {
        "print": "print.png",
        "note": "",
        "alternateshippingaddress": "alternateshippingaddress.png",
        "country": "country.png",
        "plc": "plc.png",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cache: dict[str, QPixmap] = {}
        self._tinted_cache: dict[str, QPixmap] = {}
        self._icons_dir = Path(__file__).resolve().parents[5] / "icons"

    def _icon_for_key(self, key: str) -> QPixmap | None:
        if key in self._cache:
            pix = self._cache[key]
            return pix if not pix.isNull() else None
        file_name = self._ICON_FILES.get(key)
        if not file_name:
            self._cache[key] = QPixmap()
            return None
        pix = QPixmap(str(self._icons_dir / file_name))
        self._cache[key] = pix
        return pix if not pix.isNull() else None

    def _tinted_icon_for_key(self, key: str, size: int) -> QPixmap | None:
        cache_key = f"{key}:{size}"
        if cache_key in self._tinted_cache:
            pix = self._tinted_cache[cache_key]
            return pix if not pix.isNull() else None
        source = self._icon_for_key(key)
        if source is None:
            self._tinted_cache[cache_key] = QPixmap()
            return None
        scaled = source.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        image = QImage(scaled.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        icon_painter = QPainter(image)
        icon_painter.drawPixmap(0, 0, scaled)
        icon_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        icon_painter.fillRect(image.rect(), QColor("white"))
        icon_painter.end()
        tinted = QPixmap.fromImage(image)
        self._tinted_cache[cache_key] = tinted
        return tinted if not tinted.isNull() else None

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row_data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row_data, dict):
            super().paint(painter, option, index)
            return
        icon_keys = row_data.get("__icons__Hinweise")
        if not isinstance(icon_keys, list) or not icon_keys:
            super().paint(painter, option, index)
            return

        _paint_invoice_row_background(painter, option, index)
        painter.save()
        size = min(14, max(12, option.rect.height() - 8))
        gap = 3
        total_width = len(icon_keys) * size + max(0, len(icon_keys) - 1) * gap
        x = option.rect.x() + max(4, (option.rect.width() - total_width) // 2)
        y = option.rect.y() + max(2, (option.rect.height() - size) // 2)

        for key in icon_keys:
            target = option.rect.adjusted(0, 0, 0, 0)
            target.setX(x)
            target.setY(y)
            target.setWidth(size)
            target.setHeight(size)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#87672d"))
            painter.drawEllipse(target)
            painter.restore()
            if str(key) == "note":
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                font = QFont(painter.font())
                font.setBold(True)
                font.setPixelSize(max(9, size - 7))
                painter.setFont(font)
                painter.setPen(QColor("white"))
                painter.drawText(target, Qt.AlignmentFlag.AlignCenter, "N")
                painter.restore()
                x += size + gap
                continue
            icon_size = max(8, size - 7)
            pix = self._tinted_icon_for_key(str(key), icon_size)
            if pix is None:
                x += size + gap
                continue
            icon_x = x + (size - pix.width()) // 2
            icon_y = y + (size - pix.height()) // 2
            painter.drawPixmap(icon_x, icon_y, pix)
            x += size + gap
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        base = super().sizeHint(option, index)
        if base.height() < 22:
            base.setHeight(22)
        return base


class _InvoiceStatusDelegate(QStyledItemDelegate):
    """Paint consistent round invoice status indicators."""

    _DEFAULT_COLOR = "#94a3b8"

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row_data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row_data, dict):
            super().paint(painter, option, index)
            return

        column = _TABLE_COLUMNS[index.column()]
        raw_color = str(row_data.get(f"__status_color__{column}") or self._DEFAULT_COLOR).strip()
        color = {"#22c55e": SUCCESS, "#facc15": WARNING, "#ef4444": DANGER,
                 "#94a3b8": MUTED}.get(raw_color, raw_color)
        _paint_invoice_row_background(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        size = min(12, max(10, option.rect.height() - 10))
        x = option.rect.x() + (option.rect.width() - size) // 2
        y = option.rect.y() + (option.rect.height() - size) // 2
        target = option.rect.adjusted(0, 0, 0, 0)
        target.setX(x)
        target.setY(y)
        target.setWidth(size)
        target.setHeight(size)
        painter.setPen(QColor(CANVAS))
        painter.setBrush(QColor(color or self._DEFAULT_COLOR))
        painter.drawEllipse(target)
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        base = super().sizeHint(option, index)
        if base.height() < 22:
            base.setHeight(22)
        return base


class _StartReleaseDelegate(QStyledItemDelegate):
    """Compact, persistent START eligibility checkbox."""

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row = index.data(Qt.ItemDataRole.UserRole)
        painter.save()
        _paint_invoice_row_background(painter, option, index)
        if isinstance(row, dict) and row.get("__start_selectable__"):
            checked = bool(row.get("__start_checked__"))
            size = 16
            x = option.rect.center().x() - size // 2
            y = option.rect.center().y() - size // 2
            box = QRect(x, y, size, size)
            due = bool(row.get("__start_due__"))
            painter.setPen(QPen(QColor("#15803d" if checked else "#dc2626" if due else "#d97706"), 1.5))
            painter.setBrush(QColor("#15803d" if checked else "#fff7ed"))
            painter.drawRoundedRect(box, 3, 3)
            if checked:
                painter.setPen(QPen(QColor("white"), 2))
                painter.drawLine(x + 3, y + 8, x + 7, y + 12)
                painter.drawLine(x + 7, y + 12, x + 13, y + 4)
        painter.restore()


class _SevdeskDraftActionDelegate(QStyledItemDelegate):
    """Render a red remove button for drafts without invoice number."""

    @staticmethod
    def _button_geometry(width: int, height: int) -> tuple[int, int, int]:
        size = min(18, max(14, height - 6))
        x = max(4, (width - size) // 2)
        y = max(2, (height - size) // 2)
        return x, y, size

    @classmethod
    def hit_remove_action(cls, *, local_x: float, local_y: float, width: int, height: int) -> bool:
        x, y, size = cls._button_geometry(width, height)
        return x <= int(local_x) <= x + size and y <= int(local_y) <= y + size

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row_data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row_data, dict) or not bool(row_data.get("__draft_remove_enabled__")):
            super().paint(painter, option, index)
            return

        painter.save()
        _paint_invoice_row_background(painter, option, index)
        x, y, size = self._button_geometry(option.rect.width(), option.rect.height())
        target = option.rect.adjusted(0, 0, 0, 0)
        target.setX(option.rect.x() + x)
        target.setY(option.rect.y() + y)
        target.setWidth(size)
        target.setHeight(size)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#dc2626"))
        painter.drawEllipse(target)
        painter.setPen(QColor("white"))
        painter.drawLine(target.left() + 4, target.top() + 4, target.right() - 4, target.bottom() - 4)
        painter.drawLine(target.left() + 4, target.bottom() - 4, target.right() - 4, target.top() + 4)
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        base = super().sizeHint(option, index)
        if base.height() < 22:
            base.setHeight(22)
        return base


class _ActionsDelegate(QStyledItemDelegate):
    """Paint per-invoice actions (PLC, customs and redelivery)."""

    # Keep the legacy tuple as a compatibility surface for plugins/tests.
    # Only _VISIBLE_ACTION_KEYS are painted and hit-tested in the table.
    _ACTION_KEYS = ("post", "customs", "wix", "mail")
    _VISIBLE_ACTION_KEYS = ("post", "customs", "redelivery")
    _ACTION_COLORS = {
        "post": QColor(ACCENT),
        "customs": QColor("#93bde6"),
        "redelivery": QColor("#c3a9f2"),
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rendered_cache: dict[str, QPixmap] = {}

    def _rendered_icon_for_key(self, key: str, size: int) -> QPixmap | None:
        """Render crisp vector symbols that remain legible at table size."""
        cache_key = f"{key}:{size}"
        if cache_key in self._rendered_cache:
            pix = self._rendered_cache[cache_key]
            return pix if not pix.isNull() else None
        color = self._ACTION_COLORS.get(key)
        if color is None or size < 1:
            self._rendered_cache[cache_key] = QPixmap()
            return None

        rendered = action_icon(key, color.name(), size=size).pixmap(size, size)
        self._rendered_cache[cache_key] = rendered
        return rendered

    @staticmethod
    def _layout(width: int, height: int) -> list[tuple[str, int, int]]:
        size = min(18, max(14, height - 6))
        gap = 6
        total_width = len(_ActionsDelegate._ACTION_KEYS) * size + max(0, len(_ActionsDelegate._ACTION_KEYS) - 1) * gap
        x = max(4, (width - total_width) // 2)
        out: list[tuple[str, int, int]] = []
        for key in _ActionsDelegate._ACTION_KEYS:
            out.append((key, x, size))
            x += size + gap
        return out

    @staticmethod
    def action_at_x(local_x: float, width: int, height: int) -> str:
        # Legacy coordinate contract retained for callers outside the table.
        for key, x, size in _ActionsDelegate._layout(width, height):
            if x <= int(local_x) <= x + size:
                return key
        return ""

    @staticmethod
    def visible_action_at_x(local_x: float, width: int, height: int) -> str:
        for key, x, size in _ActionsDelegate._visible_layout(width, height):
            if x <= int(local_x) <= x + size:
                return key
        return ""

    @staticmethod
    def _visible_layout(width: int, height: int) -> list[tuple[str, int, int]]:
        size = min(18, max(14, height - 6))
        gap = 6
        total_width = len(_ActionsDelegate._VISIBLE_ACTION_KEYS) * size + max(0, len(_ActionsDelegate._VISIBLE_ACTION_KEYS) - 1) * gap
        x = max(4, (width - total_width) // 2)
        out: list[tuple[str, int, int]] = []
        for key in _ActionsDelegate._VISIBLE_ACTION_KEYS:
            out.append((key, x, size))
            x += size + gap
        return out

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row_data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row_data, dict):
            super().paint(painter, option, index)
            return

        _paint_invoice_row_background(painter, option, index)
        painter.save()
        y = option.rect.y() + max(2, (option.rect.height() - min(18, max(14, option.rect.height() - 6))) // 2)
        for key, x_local, size in self._visible_layout(option.rect.width(), option.rect.height()):
            pix = self._rendered_icon_for_key(key, size)
            if pix is None:
                continue
            painter.setOpacity(1.0)
            target = option.rect.adjusted(0, 0, 0, 0)
            target.setX(option.rect.x() + x_local)
            target.setY(y)
            target.setWidth(size)
            target.setHeight(size)
            painter.drawPixmap(target, pix)
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        base = super().sizeHint(option, index)
        if base.height() < 22:
            base.setHeight(22)
        return base


class _FulfillmentDelegate(QStyledItemDelegate):
    """Paint clickable status chips for fulfillment steps in one column."""

    _CHIPS = (
        ("label_printed", "label"),
        ("invoice_printed", "print"),
        ("product_ready", "package"),
        ("mail_sent", "mail"),
        ("wix_fulfilled", "wix"),
        ("payment_booked", "wallet"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cache: dict[str, QPixmap] = {}

    @classmethod
    def _layout(cls, width: int, height: int) -> list[tuple[str, str, int, int]]:
        size = min(18, max(14, height - 6))
        gap = 4
        total = len(cls._CHIPS) * size + max(0, len(cls._CHIPS) - 1) * gap
        x = max(4, (width - total) // 2)
        out: list[tuple[str, str, int, int]] = []
        for key, label in cls._CHIPS:
            out.append((key, label, x, size))
            x += size + gap
        return out

    @classmethod
    def chip_at_x(cls, local_x: float, width: int, height: int) -> str:
        for key, _file, x, size in cls._layout(width, height):
            if key == "payment_booked":
                continue
            if x <= int(local_x) <= x + size:
                return key
        return ""

    @classmethod
    def tooltip_at_x(cls, local_x: float, width: int, height: int, payload: dict[str, object]) -> str:
        for key, _icon, x, size in cls._layout(width, height):
            if x <= int(local_x) <= x + size:
                return cls.chip_tooltip(key, payload)
        return ""

    @staticmethod
    def status_for_chip(key: str, payload: dict[str, object]) -> str:
        known = bool(payload.get("last_run_iso") or payload.get("state_recorded"))
        applicable = {"product_ready": "product_applicable", "wix_fulfilled": "wix_applicable",
                      "payment_booked": "payment_applicable", "mail_sent": "mail_applicable"}.get(key)
        # An explicit success is evidence even if old records have no run timestamp.
        # Product-ready on an unprocessed invoice is only an applicability default.
        if payload.get(key) and (key != "product_ready" or known):
            return "done"
        if applicable and payload.get(applicable) is False:
            return "not_applicable"
        return "pending" if known else "unknown"

    @classmethod
    def chip_tooltip(cls, key: str, payload: dict[str, object]) -> str:
        names = {"label_printed": "Adresslabel-Druck", "invoice_printed": "Rechnungsdruck",
                 "product_ready": "Produktbereitstellung (kein Drucknachweis)", "mail_sent": "Rechnungsmail",
                 "wix_fulfilled": "Wix-Fulfillment", "payment_booked": "Zahlungsbuchung"}
        state = cls.status_for_chip(key, payload)
        text = {"done": "bestätigt", "pending": "nicht bestätigt", "unknown": "kein gespeicherter Nachweis",
                "not_applicable": "nicht anwendbar"}[state]
        warning = str(payload.get("payment_warning") or "") if key == "payment_booked" and state != "done" else ""
        return f"{names[key]}: {text}" + (f"\n{warning}" if warning else "")

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row_data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row_data, dict):
            super().paint(painter, option, index)
            return
        payload = row_data.get("__fulfillment__")
        if not isinstance(payload, dict):
            super().paint(painter, option, index)
            return

        _paint_invoice_row_background(painter, option, index)
        painter.save()
        for key, icon_name, x_local, size in self._layout(option.rect.width(), option.rect.height()):
            status = self.status_for_chip(key, payload)
            tint, bg, opacity = {
                "done": (SUCCESS, "#263b34", 1.0),
                "pending": (WARNING, "#3a3025", 1.0),
                "unknown": (MUTED, RAISED, 0.72),
                "not_applicable": (MUTED, RAISED, 0.32),
            }[status]
            target = option.rect.adjusted(0, 0, 0, 0)
            target.setX(option.rect.x() + x_local)
            target.setY(option.rect.y() + max(2, (option.rect.height() - size) // 2))
            target.setWidth(size)
            target.setHeight(size)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(target, 6, 6)
            cache_key = f"{icon_name}:{tint}:{size}"
            pix = self._cache.get(cache_key)
            if pix is None:
                pix = action_icon(icon_name, tint, size=size - 2).pixmap(size - 2, size - 2)
                self._cache[cache_key] = pix
            painter.setOpacity(opacity if opacity < 1 else 1.0)
            painter.drawPixmap(target.adjusted(1, 1, -1, -1), pix)
            painter.setOpacity(1.0)
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        base = super().sizeHint(option, index)
        if base.height() < 22:
            base.setHeight(22)
        return base


class _DraftInvoiceDialog(QDialog):
    """Collect Wix order number for draft invoice creation."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rechnungs-Entwurf erstellen")
        self.setMinimumWidth(560)
        self.setMinimumHeight(420)
        self._preview_ok = False

        layout = QVBoxLayout(self)
        info = QLabel(
            "Wix-Order-Nr eingeben (keine ID).\n"
            "Es wird daraus ein sevDesk-Rechnungsentwurf erzeugt."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        self._order_number = QLineEdit(self)
        self._order_number.setPlaceholderText("z.B. 10023")
        self._order_number.setClearButtonEnabled(True)
        layout.addWidget(self._order_number)

        self._btn_preview = QPushButton("Vorschau laden")
        self._btn_preview.setToolTip("Wix-Order laden und Positionen/Mappings prüfen")
        layout.addWidget(self._btn_preview)

        self._preview = QPlainTextEdit(self)
        self._preview.setReadOnly(True)
        self._preview.setMinimumHeight(190)
        self._preview.setPlainText("Noch keine Vorschau geladen.")
        layout.addWidget(self._preview)

        self._open_in_sevdesk = QCheckBox("Nach Erstellung in sevDesk öffnen", self)
        self._open_in_sevdesk.setChecked(True)
        layout.addWidget(self._open_in_sevdesk)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        set_text_role(self._status, "muted")
        layout.addWidget(self._status)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._order_number.textChanged.connect(self._invalidate_preview)

    def _invalidate_preview(self, _text: str) -> None:
        self._preview_ok = False
        self._status.setText("Eingabe geändert. Bitte Vorschau erneut laden.")
        set_text_role(self._status, "danger")

    @property
    def wix_order_number(self) -> str:
        return self._order_number.text().strip()

    @property
    def open_in_sevdesk(self) -> bool:
        return self._open_in_sevdesk.isChecked()

    @property
    def preview_ok(self) -> bool:
        return self._preview_ok

    def on_preview_requested(self, callback: Any) -> None:
        self._btn_preview.clicked.connect(callback)

    def set_preview_result(self, text: str, *, ok: bool) -> None:
        self._btn_preview.setEnabled(True)
        self._btn_preview.setText("Vorschau laden")
        self._preview.setPlainText(text)
        self._preview_ok = ok
        if ok:
            self._status.setText("Vorschau OK: Entwurf kann erstellt werden.")
            set_text_role(self._status, "success")
        else:
            self._status.setText("Vorschau enthält Probleme. Entwurf wird blockiert.")
            set_text_role(self._status, "danger")

    def set_preview_loading(self) -> None:
        """Show immediate feedback while Wix data is loaded."""
        self._preview_ok = False
        self._btn_preview.setEnabled(False)
        self._btn_preview.setText("Vorschau wird geladen...")
        self._preview.setPlainText("Wix-Order und Produktzuordnungen werden geladen...")
        self._status.setText("Bitte warten...")
        set_text_role(self._status, "muted")

    def _accept_if_valid(self) -> None:
        value = self.wix_order_number
        if not value:
            self._status.setText("Bitte eine Wix-Order-Nr eingeben.")
            self._order_number.setFocus()
            return
        if not self._preview_ok:
            self._status.setText("Bitte zuerst eine gültige Vorschau laden.")
            set_text_role(self._status, "danger")
            return
        self.accept()


class _CustomLabelDialog(QDialog):
    def __init__(self, container: Container, initial_lines: list[str] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._worker: BackgroundWorker | None = None
        self.setWindowTitle("CUSTOM-LABEL")
        self.setModal(True)
        self.resize(420, 260)

        layout = QVBoxLayout(self)
        info = QLabel("Lieferadresse zeilenweise eingeben und direkt auf dem Labeldrucker ausgeben.")
        info.setWordWrap(True)
        layout.addWidget(info)

        self._editor = QPlainTextEdit(self)
        self._editor.setPlaceholderText("Name\nStrasse Hausnummer\nPLZ Ort\nLand")
        self._editor.setPlainText("\n".join(line for line in (initial_lines or []) if str(line).strip()))
        layout.addWidget(self._editor, stretch=1)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        set_text_role(self._status, "muted")
        layout.addWidget(self._status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, parent=self)
        self._btn_print = QPushButton("PRINT")
        buttons.addButton(self._btn_print, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.rejected.connect(self.reject)
        self._btn_print.clicked.connect(self._on_print_clicked)
        layout.addWidget(buttons)

    def _on_print_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        lines = [str(line).strip() for line in self._editor.toPlainText().splitlines() if str(line).strip()]
        if len(lines) < 2:
            QMessageBox.information(
                self,
                "CUSTOM-LABEL",
                "Bitte eine Lieferadresse mit mindestens zwei Zeilen eingeben.",
            )
            return
        self._btn_print.setEnabled(False)
        self._status.setText("Etikett wird gedruckt...")

        def job() -> None:
            from xw_office.services.printing.label_printer import LabelPrinter
            from xw_office.services.printing.print_queue import PrintQueueService

            LabelPrinter(
                self._container.config.printing,
                print_queue=self._container.resolve(PrintQueueService),
            ).print_address(lines, wait=True)

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_print_result)
        self._worker.signals.error.connect(self._on_print_error)
        self._worker.signals.finished.connect(self._on_print_finished)
        self._worker.start()

    def _on_print_result(self, _payload: object) -> None:
        self.accept()

    def _on_print_error(self, exc: Exception) -> None:
        self._status.setText("")
        QMessageBox.warning(self, "CUSTOM-LABEL", f"Label konnte nicht gedruckt werden:\n\n{exc}")

    def _on_print_finished(self) -> None:
        self._worker = None
        self._btn_print.setEnabled(True)


class _PieceListModel(QAbstractListModel):
    """List model for Wix order product details in the invoice panel."""

    BLOCK_ROLE = int(Qt.ItemDataRole.UserRole) + 1
    FLAGGED_ROLE = int(Qt.ItemDataRole.UserRole) + 2
    QUANTITY_ROLE = int(Qt.ItemDataRole.UserRole) + 3
    DETAILS_ROLE = int(Qt.ItemDataRole.UserRole) + 4
    STOCK_ROLE = int(Qt.ItemDataRole.UserRole) + 5
    STOCK_COLOR_ROLE = int(Qt.ItemDataRole.UserRole) + 6
    PRINT_ENABLED_ROLE = int(Qt.ItemDataRole.UserRole) + 7
    SELECTED_ROLE = int(Qt.ItemDataRole.UserRole) + 8
    PRINT_CONFIRMED_ROLE = int(Qt.ItemDataRole.UserRole) + 9

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, object]] = []

    def set_pieces(self, rows: list[dict[str, object]]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()
    ) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        block = row.get("block")
        if not isinstance(block, PieceBlock):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return str(row.get("header") or "")
        if role == Qt.ItemDataRole.ToolTipRole:
            return str(block.name or block.sku or "")
        if role == self.BLOCK_ROLE:
            return block
        if role == self.FLAGGED_ROLE:
            return bool(row.get("flagged"))
        if role == self.QUANTITY_ROLE:
            return _int_or_default(row.get("quantity") or 1, 1)
        if role == self.DETAILS_ROLE:
            details = row.get("details")
            return list(details) if isinstance(details, list) else []
        if role == self.STOCK_ROLE:
            return str(row.get("stock") or "")
        if role == self.STOCK_COLOR_ROLE:
            return str(row.get("stock_color") or "#64748b")
        if role == self.PRINT_ENABLED_ROLE:
            return bool(row.get("print_enabled"))
        if role == self.SELECTED_ROLE:
            return bool(row.get("selected", row.get("flagged")))
        if role == self.PRINT_CONFIRMED_ROLE:
            return bool(row.get("print_confirmed"))
        return None

    def rows(self) -> list[tuple[PieceBlock, int, bool]]:
        result: list[tuple[PieceBlock, int, bool]] = []
        for row in self._rows:
            block = row.get("block")
            if isinstance(block, PieceBlock):
                result.append(
                    (
                        block,
                        _int_or_default(row.get("quantity") or 1, 1),
                        bool(row.get("selected", row.get("flagged"))),
                    )
                )
        return result

    def set_print_enabled(self, enabled: bool) -> None:
        if not self._rows:
            return
        for row in self._rows:
            row["print_enabled"] = bool(enabled)
        self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, 0), [self.PRINT_ENABLED_ROLE])

    def adjust_quantity(self, source_row: int, delta: int) -> None:
        if not (0 <= source_row < len(self._rows)):
            return
        row = self._rows[source_row]
        row["quantity"] = max(
            1,
            min(999, max(1, _int_or_default(row.get("quantity") or 1, 1)) + int(delta)),
        )
        idx = self.index(source_row, 0)
        self.dataChanged.emit(idx, idx, [self.QUANTITY_ROLE])

    def quantity_for_block(self, block: PieceBlock) -> int:
        for row in self._rows:
            if row.get("block") is block:
                return max(1, _int_or_default(row.get("quantity") or 1, 1))
        return 1

    def toggle_selected(self, source_row: int) -> None:
        if not (0 <= source_row < len(self._rows)):
            return
        row = self._rows[source_row]
        if not bool(row.get("flagged")):
            return
        row["selected"] = not bool(row.get("selected", True))
        idx = self.index(source_row, 0)
        self.dataChanged.emit(idx, idx, [self.SELECTED_ROLE])

    def show_print_confirmation(self, block: PieceBlock, duration_ms: int = 4000) -> None:
        for source_row, row in enumerate(self._rows):
            if row.get("block") is not block:
                continue
            token = _int_or_default(row.get("print_confirmation_token") or 0, 0) + 1
            row["print_confirmation_token"] = token
            row["print_confirmed"] = True
            idx = self.index(source_row, 0)
            self.dataChanged.emit(idx, idx, [self.PRINT_CONFIRMED_ROLE])

            def clear_confirmation(target_row: int = source_row, expected_token: int = token) -> None:
                if not (0 <= target_row < len(self._rows)):
                    return
                target = self._rows[target_row]
                if target.get("block") is not block:
                    return
                if _int_or_default(target.get("print_confirmation_token") or 0, 0) != expected_token:
                    return
                target["print_confirmed"] = False
                target_idx = self.index(target_row, 0)
                self.dataChanged.emit(target_idx, target_idx, [self.PRINT_CONFIRMED_ROLE])

            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(clear_confirmation)
            timer.timeout.connect(timer.deleteLater)
            timer.start(max(1, int(duration_ms)))
            return


class _PieceDelegate(QStyledItemDelegate):
    """Paint product detail rows and handle lightweight row actions."""

    print_clicked = Signal(object, int)
    manage_clicked = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        icons_dir = Path(__file__).resolve().parents[5] / "icons"
        self._print_icon = QIcon(str(icons_dir / "print.png"))
        self._manage_icon = QIcon(str(icons_dir / "printondemand.png"))

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = option.rect.adjusted(3, 3, -3, -3)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.setPen(QColor(ACCENT) if selected else QColor(BORDER))
        painter.setBrush(QColor(SELECTION) if selected else QColor(SURFACE))
        painter.drawRoundedRect(rect, 6, 6)

        flagged = bool(index.data(_PieceListModel.FLAGGED_ROLE))
        selected_for_print = bool(index.data(_PieceListModel.SELECTED_ROLE))
        print_confirmed = bool(index.data(_PieceListModel.PRINT_CONFIRMED_ROLE))
        enabled = bool(index.data(_PieceListModel.PRINT_ENABLED_ROLE))
        quantity = int(index.data(_PieceListModel.QUANTITY_ROLE) or 1)
        details = index.data(_PieceListModel.DETAILS_ROLE)
        detail_lines = [str(line) for line in details] if isinstance(details, list) else []
        stock = str(index.data(_PieceListModel.STOCK_ROLE) or "")
        stock_color = QColor(str(index.data(_PieceListModel.STOCK_COLOR_ROLE) or "#64748b"))
        block = index.data(_PieceListModel.BLOCK_ROLE)
        has_print_config = isinstance(block, PieceBlock) and block.has_direct_print_config
        if not isinstance(block, PieceBlock):
            painter.restore()
            return

        check_width = 24 if flagged else 0
        if flagged:
            check_rect = self._checkbox_rect(option.rect)
            painter.setPen(QColor(ACCENT))
            painter.setBrush(QColor(ACCENT) if selected_for_print else QColor(CANVAS))
            painter.drawRoundedRect(check_rect, 3, 3)
            if selected_for_print:
                painter.setPen(QColor(CANVAS))
                check_font = painter.font()
                check_font.setBold(True)
                painter.setFont(check_font)
                painter.drawText(check_rect, Qt.AlignmentFlag.AlignCenter, "✓")

        qty_rect = QRect(rect.left() + 8 + check_width, rect.top() + 5, 32, 20)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(qty_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{quantity}x")

        qty_button_width = 60 if flagged else 0
        action_width = (40 if flagged else 0) + qty_button_width
        sku_width = 76
        text_left = qty_rect.right() + 4
        text_width = max(80, rect.right() - text_left - sku_width - action_width - 14)
        title_rect = QRect(text_left, rect.top() + 4, text_width, 20)
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(
                str(block.name or block.sku or "Unbenanntes Produkt"), Qt.TextElideMode.ElideRight, text_width
            ),
        )

        font.setBold(False)
        font.setPointSize(max(8, font.pointSize() - 1))
        painter.setFont(font)
        description = " | ".join(line for line in detail_lines if line)
        next_line_top = title_rect.bottom()
        if description:
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(
                QRect(text_left, next_line_top, text_width, 16),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(description, Qt.TextElideMode.ElideRight, text_width),
            )
            next_line_top += 16
        painter.setPen(stock_color)
        painter.drawText(
            QRect(text_left, next_line_top, text_width, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            stock,
        )

        sku_right = rect.right() - action_width - 8
        painter.setPen(QColor("#93c5fd"))
        painter.drawText(
            QRect(sku_right - sku_width, rect.top() + 8, sku_width, 24),
            Qt.AlignmentFlag.AlignCenter,
            str(block.sku or "-"),
        )

        if flagged:
            key = "print" if has_print_config else "manage"
            rects = self._button_rects(option.rect, has_print_config=has_print_config)
            minus_rect = rects["qty_minus"]
            plus_rect = rects["qty_plus"]
            painter.setPen(QColor("#64748b") if enabled else QColor(RAISED))
            painter.setBrush(QColor(RAISED) if enabled else QColor(SURFACE))
            painter.drawRoundedRect(minus_rect, 4, 4)
            painter.drawRoundedRect(plus_rect, 4, 4)
            painter.setPen(QColor("#ffffff") if enabled else QColor("#64748b"))
            step_font = painter.font()
            step_font.setBold(True)
            step_font.setPointSize(max(11, step_font.pointSize() + 2))
            painter.setFont(step_font)
            painter.drawText(minus_rect, Qt.AlignmentFlag.AlignCenter, "-")
            painter.drawText(plus_rect, Qt.AlignmentFlag.AlignCenter, "+")

            button_rect = rects[key]
            active = enabled if key == "print" else True
            confirmed = key == "print" and print_confirmed
            painter.setBrush(
                QColor("#15803d") if confirmed else (QColor(RAISED) if active else QColor(SURFACE))
            )
            painter.setPen(
                QColor("#22c55e") if confirmed else (QColor("#64748b") if active else QColor(RAISED))
            )
            painter.drawRoundedRect(button_rect, 4, 4)
            if confirmed:
                painter.setPen(QColor("#ffffff"))
                confirmed_font = painter.font()
                confirmed_font.setBold(True)
                confirmed_font.setPointSize(max(11, confirmed_font.pointSize()))
                painter.setFont(confirmed_font)
                painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter, "✓")
            else:
                icon = self._print_icon if key == "print" else self._manage_icon
                pixmap = icon.pixmap(18, 18)
                if not pixmap.isNull():
                    painter.setOpacity(1.0 if active else 0.45)
                    painter.drawPixmap(
                        button_rect.center().x() - pixmap.width() // 2,
                        button_rect.center().y() - pixmap.height() // 2,
                        pixmap,
                    )
        painter.restore()

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> QSize:
        details = index.data(_PieceListModel.DETAILS_ROLE)
        has_details = bool(isinstance(details, list) and any(str(line).strip() for line in details))
        return QSize(option.rect.width(), 62 if has_details else 48)

    def editorEvent(
        self,
        event: QEvent,
        model: QAbstractItemModel,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        if (
            event.type() != QEvent.Type.MouseButtonRelease
            or not index.isValid()
            or not isinstance(event, QMouseEvent)
        ):
            return super().editorEvent(event, model, option, index)
        pos = event.position().toPoint()
        mouse_button = event.button()
        block = index.data(_PieceListModel.BLOCK_ROLE)
        if not isinstance(block, PieceBlock):
            return False
        if (
            mouse_button == Qt.MouseButton.LeftButton
            and bool(index.data(_PieceListModel.FLAGGED_ROLE))
            and self._checkbox_rect(option.rect).contains(pos)
        ):
            if isinstance(model, _PieceListModel):
                model.toggle_selected(index.row())
            return True
        rects = self._button_rects(option.rect, has_print_config=block.has_direct_print_config)
        enabled = bool(index.data(_PieceListModel.PRINT_ENABLED_ROLE))
        if (
            mouse_button == Qt.MouseButton.LeftButton
            and enabled
            and "qty_minus" in rects
            and rects["qty_minus"].contains(pos)
        ):
            if isinstance(model, _PieceListModel):
                model.adjust_quantity(index.row(), -1)
            return True
        if (
            mouse_button == Qt.MouseButton.LeftButton
            and enabled
            and "qty_plus" in rects
            and rects["qty_plus"].contains(pos)
        ):
            if isinstance(model, _PieceListModel):
                model.adjust_quantity(index.row(), 1)
            return True
        action_rect = rects.get("print") or rects.get("manage")
        if action_rect is not None and action_rect.contains(pos):
            if mouse_button == Qt.MouseButton.RightButton:
                self.manage_clicked.emit(block)
                return True
            if "print" in rects and enabled and mouse_button == Qt.MouseButton.LeftButton:
                qty = int(index.data(_PieceListModel.QUANTITY_ROLE) or 1)
                self.print_clicked.emit(block, qty)
                return True
            if "manage" in rects and mouse_button == Qt.MouseButton.LeftButton:
                self.manage_clicked.emit(block)
                return True
        return super().editorEvent(event, model, option, index)

    @staticmethod
    def _button_rects(row_rect: QRect, *, has_print_config: bool) -> dict[str, QRect]:
        top = row_rect.top() + 6
        right = row_rect.right() - 8
        height = 26
        action = "print" if has_print_config else "manage"
        action_rect = QRect(right - 33, top, 34, height)
        plus_rect = QRect(action_rect.left() - 25, top, 22, height)
        minus_rect = QRect(plus_rect.left() - 25, top, 22, height)
        return {action: action_rect, "qty_minus": minus_rect, "qty_plus": plus_rect}

    @staticmethod
    def _checkbox_rect(row_rect: QRect) -> QRect:
        return QRect(row_rect.left() + 10, row_rect.top() + 10, 18, 18)


class RechnungenView(QWidget):
    """Load and display sevDesk invoices (non-blocking)."""

    def __init__(self, container: Container, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._container = container
        self._background_jobs = container.resolve(BackgroundJobManager)
        self._worker: BackgroundWorker | None = None
        self._search_workers: set[BackgroundWorker] = set()
        self._index_sync_worker: BackgroundWorker | None = None
        self._index_sync_started = False
        self._pending_batch_cache_invalidation = False
        self._pending_detail_cache_invalidation_id = ""
        self._draft_worker: BackgroundWorker | None = None
        self._draft_product_worker: BackgroundWorker | None = None
        self._draft_preview_worker: BackgroundWorker | None = None
        self._mollie_badge_worker: BackgroundWorker | None = None
        self._inventory_alert_worker: BackgroundWorker | None = None
        self._stuecke_worker: BackgroundWorker | None = None
        self._piece_config_worker: BackgroundWorker | None = None
        self._piece_config_seq = 0
        self._sevdesk_context_workers: list[BackgroundWorker] = []
        self._sevdesk_context_seq = 0
        self._wix_meta_worker: BackgroundWorker | None = None
        self._wix_context_worker: BackgroundWorker | None = None
        self._wix_download_worker: BackgroundWorker | None = None
        self._customer_mail_worker: BackgroundWorker | None = None
        self._redelivery_prepare_worker: BackgroundWorker | None = None
        self._redelivery_apply_worker: BackgroundWorker | None = None
        self._wix_warm_worker: BackgroundWorker | None = None
        self._wix_context_handle: JobHandle | None = None
        self._wix_warm_handle: JobHandle | None = None
        self._hint_worker: BackgroundWorker | None = None
        self._fulfillment_step_worker: BackgroundWorker | None = None
        self._run_output_worker: BackgroundWorker | None = None
        self._run_output_active_request: _RunOutputPrintRequest | None = None
        self._run_output_pending_requests: list[_RunOutputPrintRequest] = []
        self._invoice_mail_worker: BackgroundWorker | None = None
        self._start_hold_worker: BackgroundWorker | None = None
        self._start_hold_refresh_pending = False
        self._start_hold_worker_is_refresh = False
        self._start_hold_error: Exception | None = None
        self._invoice_pdf_preview_worker: BackgroundWorker | None = None
        self._delete_draft_worker: BackgroundWorker | None = None
        self._archived_packing_list_worker: BackgroundWorker | None = None
        self._archived_plc_reprint_worker: BackgroundWorker | None = None
        self._open_overview_worker: BackgroundWorker | None = None
        self._open_product_preparation_worker: BackgroundWorker | None = None
        self._open_product_preparation_seq = 0
        self._open_product_preparation_target: tuple[object, ...] | None = None
        self._open_product_preparation_pending: OpenInvoiceOverview | None = None
        self._open_product_current_overview: OpenInvoiceOverview | None = None
        self._open_product_prepared_target: tuple[object, ...] | None = None
        self._open_product_prepared_blocks: dict[tuple[str, str, str], PieceBlock] = {}
        self._open_product_ready_cache: dict[tuple[str, str, str], bool] = {}
        self._product_print_worker: BackgroundWorker | None = None
        self._product_print_handles: list[JobHandle] = []
        self._active_individual_print_keys: set[str] = set()
        self._did_initial_load = False
        self._print_allowed = False
        self._open_draft_after_create = False
        self._pending_draft_order_number = ""
        self._mollie_alert_count = 0
        self._sendungen_alert_count = 0
        self._drucke_alert_count = 0
        self._digital_licenses_alert_count = 0
        self._inventory_alert_timer = QTimer(self)
        self._inventory_alert_timer.setInterval(60000)
        self._inventory_alert_timer.timeout.connect(self._refresh_inventory_alert_count)
        self._search_index: list[dict[str, str]] = []
        self._loaded_rows: list[dict[str, Any]] = []
        self._loaded_summaries: list[InvoiceSummary] = []
        self._active_load_status: int | None = _DRAFT_STATUS
        self._draft_offset = 0
        self._open_offset = 0
        self._draft_has_more = False
        self._open_has_more = False
        self._open_loaded = False
        self._pending_auto_open_load = False
        self._pending_reload_preserve_print_tab: bool | None = None
        self._load_started_at = 0.0
        self._wix_warm_started_at = 0.0
        self._selected_wix_started_at = 0.0
        self._search_active = False
        self._search_seq = 0
        self._wix_digital_cache: dict[str, bool] = {}
        self._pending_wix_reference = ""
        self._pending_stuecke_reference = ""
        self._wix_context_cache: dict[str, dict[str, object]] = {}
        self._unreleased_catalog_worker: BackgroundWorker | None = None
        self._print_history_worker: BackgroundWorker | None = None
        self._pending_print_history_payload: dict[str, object] | None = None
        self._shipping_address_overrides: dict[str, list[str]] = {}
        self._shipping_source_lines: list[str] = []
        self._wix_context_seq = 0
        self._wix_warm_queue: list[str] = []
        self._wix_warm_inflight_refs: set[str] = set()
        self._wix_warm_timer = QTimer(self)
        self._wix_warm_timer.setSingleShot(True)
        self._wix_warm_timer.timeout.connect(self._launch_next_wix_warm_batch)
        self._start_workflow_running = False
        self._start_product_print_running = False
        self._deferred_selection_detail: tuple[InvoiceSummary, int] | None = None
        self._last_detail_selection_key: tuple[int, str] | None = None
        self._shutting_down = False
        self._open_overview_seq = 0
        self._pending_open_overview_rows: list[InvoiceSummary] = []
        self._open_overview_all_rows: list[InvoiceSummary] = []
        self._open_overview_base: OpenInvoiceOverview | None = None
        self._open_overview_batch_results: list[OpenInvoiceOverview] = []
        self._hint_seq = 0
        self._hint_draft_queue: list[str] = []
        self._hint_rest_queue: list[str] = []
        self._hint_inflight_ref = ""
        self._badge_refresh_managed_externally = False
        self._mollie_timer = QTimer(self)
        self._mollie_timer.setInterval(120000)
        self._mollie_timer.timeout.connect(self._refresh_mollie_alert_count)
        self._last_plc_invoice = "—"
        self._summaries: list[InvoiceSummary] = []
        self._current_piece_blocks: list[PieceBlock] = []
        self._piece_print_buttons: list[QPushButton | QToolButton] = []
        self._piece_quantity_inputs: list[QSpinBox] = []
        self._piece_quantity_controls: list[tuple[PieceBlock, QSpinBox]] = []
        self._piece_model = _PieceListModel(self)
        self._piece_delegate = _PieceDelegate(self)
        self._piece_delegate.print_clicked.connect(self._on_product_print_clicked)
        self._piece_delegate.manage_clicked.connect(self._on_product_manage_clicked)
        self._append_mode = False
        self._queued_wix_context_ref = ""
        self._detail_context_seq = 0
        self._table_layout_initialized = False
        self._open_overview_key = ""
        self._open_overview_visible_key = ""
        self._open_overview_cached_physical = 0
        self._open_overview_cached_digital = 0
        self._open_overview_cached_note = 0
        self._open_overview_cached_plc = 0
        self._open_overview_complete = False
        self._open_overview_products_text = ""
        self._open_overview_products: list[PrintProductAggregate] = []
        self._open_overview_buyer_notes: list[BuyerNote] = []
        self._open_overview_unreleased: list[UnreleasedAssignment] = []
        self._session_print_products: list[PrintProductAggregate] = []
        self._session_buyer_notes: list[BuyerNote] = []
        self._session_unreleased: list[UnreleasedAssignment] = []
        self._last_run_print_products: list[PrintProductAggregate] = []
        self._last_run_buyer_notes: list[BuyerNote] = []
        self._last_run_unreleased: list[UnreleasedAssignment] = []
        self._print_products_last_run = False
        self._print_run_history: list[_PrintRunSnapshot] = []
        self._shipping_dates_cache: dict[str, dict[str, str]] = {}
        self._shipping_dates_revision = 0
        self._run_shipping_worker: BackgroundWorker | None = None
        self._history_shipping_refresh_worker: BackgroundWorker | None = None
        self._active_print_history_index: int | None = None
        self._print_products_tabs: QTabWidget | None = None
        self._print_product_tab_pages: list[QWidget] = []
        self._open_product_checks: dict[tuple[str, str, str], bool] = {}
        # Store manual corrections relative to the discovered quantity.  An
        # absolute override would swallow products found by later overview
        # batches (for example: 5 -> user removes 2 -> another 2 arrive must
        # result in 5, not remain frozen at 3).
        self._open_product_quantity_adjustments: dict[tuple[str, str, str], int] = {}
        self._last_print_all_products_key: tuple[tuple[str, str, str, int], ...] | None = None
        self._plc_label_archive = PlcLabelArchive()
        self._plc_archive_index_handle: JobHandle | None = None
        self._plc_archive_lookup_handle: JobHandle | None = None
        self._plc_archive_lookup_pending_key: tuple[str, str] | None = None
        self._plc_archive_generation = 0
        self._plc_archive_index_ready = False
        self._pending_plc_archive_popup: InvoiceSummary | None = None
        self._selected_plc_label_path = ""
        self._selected_plc_label_paths: list[str] = []
        self._selected_plc_customs_path = ""
        self._selected_packing_list_paths: list[str] = []
        self._plc_archive_lookup_cache: dict[tuple[str, str], _PlcArchiveLookup] = {}
        self._invoice_preview_tempdir = TemporaryDirectory(prefix="xw-office-invoice-preview-")
        self._printer_status_initialized = False
        self._post_load_prefetch_seq = 0
        self._deferred_load_payload: tuple[
            list[dict[str, Any]],
            list[InvoiceSummary],
            bool,
            int | None,
            bool,
        ] | None = None
        self._build_ui()
        # Parent stylesheet/font inheritance is final only after attaching the editor.
        self._shipping_editor.ensurePolished()
        self._adjust_shipping_editor_height()
        QTimer.singleShot(0, self._restore_last_start_overview)

    def _build_ui(self) -> None:
        self.setObjectName("invoiceWorkspace")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(WORKSPACE_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._toolbar = Toolbar()
        refresh = self._toolbar.add_button(
            "refresh",
            "Aktualisieren",
            tooltip="Erste Seite neu laden",
        )
        refresh.clicked.connect(self._reload_first_page)
        self._btn_draft = self._toolbar.add_button(
            "draft",
            "Entwurf",
            tooltip="Neuen sevDesk-Rechnungsentwurf aus Wix-Order-Nr erstellen",
        )
        self._btn_draft.clicked.connect(self._on_create_draft_clicked)
        self._btn_shipping = self._toolbar.add_button(
            "shipping",
            "Versand",
            tooltip="Offene Sendungen und Nachlieferungen bearbeiten",
        )
        self._btn_shipping.clicked.connect(self.open_sendungen_dialog)
        self._btn_custom_label = self._toolbar.add_button(
            "label",
            "Adresslabel",
            tooltip="Freie Lieferadresse eingeben und direkt als Label drucken",
        )
        self._btn_custom_label.clicked.connect(self._on_custom_label_clicked)
        self._btn_manual_plc_label = self._toolbar.add_button(
            "manual_plc_label",
            "PLC-Label",
            tooltip="PLC-Label mit manuell eingegebener Empfängeradresse erstellen",
        )
        self._btn_manual_plc_label.clicked.connect(self._on_manual_plc_label_clicked)
        self._btn_plc_statistics = self._toolbar.add_button(
            "plc_statistics",
            "PLC-Statistik",
            tooltip="Wochen-, Monats- und Jahresstatistik der gedruckten PLC-Labels",
        )
        self._btn_plc_statistics.clicked.connect(self._on_plc_statistics_clicked)
        self._btn_special_order = self._toolbar.add_button(
            "special_order",
            "Sonderauftrag",
            tooltip="Wix Payment Link fuer Sonderauftrag erstellen",
        )
        self._btn_special_order.clicked.connect(self._on_special_order_clicked)
        self._toolbar.add_stretch()
        self._btn_sendungen_alert = self._toolbar.add_button(
            "sendungen_alert",
            "Lieferung",
            tooltip="Offene Versandaufträge anzeigen",
        )
        self._btn_sendungen_alert.clicked.connect(self._on_sendungen_alert_clicked)
        self._btn_sendungen_alert.hide()
        self._btn_wrong_alert = self._toolbar.add_button(
            "wrong_alert", "Falschlieferung", tooltip="Ersatz und Zusatzrechnung prüfen",
        )
        self._btn_wrong_alert.clicked.connect(lambda: self.open_sendungen_dialog(kind="wrong_delivery"))
        self._btn_wrong_alert.hide()
        self._btn_redelivery_alert = self._toolbar.add_button(
            "redelivery_alert", "Nachlieferung", tooltip="Fällige Nachlieferungen prüfen",
        )
        self._btn_redelivery_alert.clicked.connect(lambda: self.open_sendungen_dialog(kind="aftercare"))
        self._btn_redelivery_alert.hide()
        self._btn_drucke_alert = self._toolbar.add_button(
            "drucke_alert",
            "Drucke",
            tooltip="Offene Druckaufträge anzeigen",
        )
        self._btn_drucke_alert.clicked.connect(self._on_drucke_alert_clicked)
        self._btn_drucke_alert.hide()
        self._btn_digital_licenses_alert = self._toolbar.add_button(
            "digital_licenses_alert",
            "Digital",
            tooltip="Bezahlte externe digitale Bestellungen anzeigen",
        )
        self._btn_digital_licenses_alert.clicked.connect(self._on_digital_licenses_alert_clicked)
        self._btn_digital_licenses_alert.hide()
        self._btn_mollie_alert = self._toolbar.add_button(
            "mollie_alert",
            "Mollie",
            tooltip="Offene Mollie-Authorisierungen anzeigen",
        )
        self._btn_mollie_alert.clicked.connect(self._on_mollie_alert_clicked)
        self._btn_mollie_alert.hide()
        self._btn_inventory_alert = self._toolbar.add_button(
            "inventory_alert",
            "Lageralarme",
            tooltip="Aktive Lageralarme, Alarmbestand und Tasks anzeigen",
        )
        self._btn_inventory_alert.clicked.connect(self._on_inventory_alert_clicked)
        self._btn_inventory_alert.hide()
        layout.addWidget(self._toolbar)

        self._search = SearchBar("Suchen…", debounce_ms=220, min_chars=2, max_suggestions=12)
        self._search.setFixedHeight(32)
        self._search.set_suggestion_provider(self._invoice_search_suggestions)
        layout.addWidget(self._search)
        self._search_banner = SearchStatusBanner()
        self._search_banner.setFixedHeight(30)
        self._search_banner.setStyleSheet(
            f"#searchStatusBanner {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 5px; }}"
            f"#searchStatusBanner QLabel {{ color: {MUTED}; }}"
            f"#searchStatusBanner QPushButton {{ color: {ACCENT}; background: transparent; "
            "border: none; padding: 2px 7px; text-transform: none; }"
        )
        self._search_banner.reset_requested.connect(self._reset_search)
        layout.addWidget(self._search_banner)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left_panel = QWidget()
        left_panel.setStyleSheet(f"background: {CANVAS};")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        self._table = DataTable(_TABLE_COLUMNS)
        self._table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self._table.setStyleSheet(TABLE_STYLE)
        self._table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self._table.verticalHeader().setDefaultSectionSize(28)
        self._table.horizontalHeader().setFixedHeight(30)
        self._table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._table.set_header_labels({"WIX": "Wix", "🔎": "Status", "BETRAG": "Betrag",
                                       "AKTIONEN": "Aktionen", "FULFILLMENT": "Fulfillment",
                                       "Datum": "", "Versand": ""})
        self._table.set_header_icons({"Datum": (action_icon("invoice", MUTED), "Rechnungsdatum"),
                                      "Versand": (action_icon("ship", MUTED), "Versanddatum")})
        self._status_delegate = _InvoiceStatusDelegate(self._table)
        self._start_release_delegate = _StartReleaseDelegate(self._table)
        self._sevdesk_delegate = _SevdeskDraftActionDelegate(self._table)
        self._actions_delegate = _ActionsDelegate(self._table)
        self._fulfillment_delegate = _FulfillmentDelegate(self._table)
        sevdesk_col = _TABLE_COLUMNS.index("sevDesk")
        status_col = _TABLE_COLUMNS.index("🔎")
        fulfillment_col = _TABLE_COLUMNS.index("FULFILLMENT")
        start_col = _TABLE_COLUMNS.index("START")
        actions_col = _TABLE_COLUMNS.index("AKTIONEN")
        self._table.setItemDelegateForColumn(sevdesk_col, self._sevdesk_delegate)
        self._table.setItemDelegateForColumn(status_col, self._status_delegate)
        self._table.setItemDelegateForColumn(fulfillment_col, self._fulfillment_delegate)
        self._table.setItemDelegateForColumn(start_col, self._start_release_delegate)
        self._table.setItemDelegateForColumn(actions_col, self._actions_delegate)
        self._table.clicked.connect(self._on_table_clicked)
        self._table.viewport().installEventFilter(self)
        self._table.setMouseTracking(True)
        self._table.viewport().setMouseTracking(True)
        self._table.setSortingEnabled(False)
        self._table.horizontalHeader().setSectionsClickable(False)
        self._table.horizontalHeader().resizeSection(status_col, 48)
        self._table.horizontalHeader().resizeSection(actions_col, 145)
        self._table.horizontalHeader().resizeSection(fulfillment_col, 170)
        self._table.horizontalHeader().resizeSection(start_col, 58)
        self._table.setColumnHidden(_TABLE_COLUMNS.index("ID"), True)
        left_layout.addWidget(self._table, stretch=1)

        load_more_row = QHBoxLayout()
        load_more_row.addStretch()
        self._btn_more = QPushButton("Weitere Rechnungen laden")
        self._btn_more.setToolTip(f"Naechste bis zu {_PAGE_SIZE} Entwuerfe anhaengen")
        configure_button(self._btn_more, "more", height=28)
        self._btn_more.clicked.connect(self._load_more)
        load_more_row.addWidget(self._btn_more)
        left_layout.addLayout(load_more_row)

        splitter.addWidget(left_panel)

        # --- Structured detail panel ---
        detail_scroll = QScrollArea()
        self._detail_scroll = detail_scroll
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setMinimumWidth(350)
        detail_scroll.setMaximumWidth(560)

        detail_content = QWidget()
        detail_content.setObjectName("invoiceDetail")
        detail_main = QVBoxLayout(detail_content)
        detail_main.setContentsMargins(9, 7, 9, 7)
        detail_main.setSpacing(6)

        self._gb_open = QGroupBox("Offene Rechnungen")
        form_open = QGridLayout(self._gb_open)
        form_open.setContentsMargins(9, 5, 9, 6)
        form_open.setHorizontalSpacing(9)
        form_open.setVerticalSpacing(4)
        form_open.setColumnStretch(1, 1)
        form_open.setColumnStretch(3, 1)
        self._open_total = QLabel("—")
        self._open_physical = QLabel("—")
        self._open_digital = QLabel("—")
        self._open_with_ref = QLabel("—")
        self._open_plc = QLabel("—")
        self._open_note = QLabel("—")
        for row, col, metric_label, value in (
            (0, 0, "Gesamt", self._open_total), (0, 2, "Wix-Ref.", self._open_with_ref),
            (1, 0, "Physisch", self._open_physical), (1, 2, "Nur digital", self._open_digital),
            (2, 0, "PLC", self._open_plc), (2, 2, "Käufernotiz", self._open_note),
        ):
            form_open.addWidget(QLabel(metric_label), row, col)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value.setStyleSheet("font-weight: 700;")
            form_open.addWidget(value, row, col + 1)
        detail_main.addWidget(self._gb_open)

        self._gb_open_products = QGroupBox("Druckprodukte")
        open_products_layout = QVBoxLayout(self._gb_open_products)
        open_products_layout.setContentsMargins(10, 8, 10, 10)
        open_products_header = QHBoxLayout()
        open_products_header.setContentsMargins(0, 0, 0, 0)
        open_products_header.addStretch(1)
        self._btn_print_all_products = QPushButton("Produkte")
        self._btn_print_all_products.setToolTip(
            "Nur die aktivierten Print-Produkte in der angezeigten Menge drucken"
        )
        configure_button(self._btn_print_all_products, "print", height=28)
        self._btn_print_all_products.clicked.connect(self._on_print_all_open_products_clicked)
        self._btn_print_run_invoices = QPushButton("Rechnungen")
        self._btn_print_run_invoices.setToolTip(
            "Alle Rechnungen des angezeigten START-Laufs gesammelt drucken"
        )
        configure_button(self._btn_print_run_invoices, "print", height=28)
        self._btn_print_run_invoices.setEnabled(False)
        self._btn_print_run_invoices.clicked.connect(self._on_print_run_invoices_clicked)
        self._btn_print_run_labels = QPushButton("Labels")
        self._btn_print_run_labels.setToolTip(
            "Alle Versandetiketten des angezeigten START-Laufs gesammelt drucken"
        )
        configure_button(self._btn_print_run_labels, "print", height=28)
        self._btn_print_run_labels.setEnabled(False)
        self._btn_print_run_labels.clicked.connect(self._on_print_run_labels_clicked)
        open_products_header.addWidget(self._btn_print_run_invoices)
        open_products_header.addWidget(self._btn_print_run_labels)
        open_products_header.addWidget(self._btn_print_all_products, alignment=Qt.AlignmentFlag.AlignRight)
        open_products_layout.addLayout(open_products_header)
        self._open_products_spinner = QProgressBar()
        self._open_products_spinner.setRange(0, 0)
        self._open_products_spinner.setFixedHeight(4)
        self._open_products_spinner.setTextVisible(False)
        open_products_layout.addWidget(self._open_products_spinner)
        self._open_products_status = QLabel("Print-Produkte werden ermittelt...")
        self._open_products_status.setWordWrap(True)
        set_text_role(self._open_products_status, "muted")
        open_products_layout.addWidget(self._open_products_status)
        self._open_products_rows = QWidget()
        self._open_products_rows.setObjectName("invoiceOverviewRows")
        self._open_products_rows_layout = QVBoxLayout(self._open_products_rows)
        self._open_products_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._open_products_rows_layout.setSpacing(6)
        open_products_layout.addWidget(self._open_products_rows)
        self._open_products_text = QTextBrowser()
        self._open_products_text.setReadOnly(True)
        self._open_products_text.hide()

        self._gb_run_customers = QGroupBox("Kunden · aktuelle Seite")
        self._gb_run_customers.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        run_customers_layout = QVBoxLayout(self._gb_run_customers)
        run_customers_layout.setContentsMargins(6, 4, 6, 4)
        self._run_customers_text = QTextBrowser()
        self._run_customers_text.setReadOnly(True)
        self._run_customers_text.setOpenLinks(False)
        self._run_customers_text.anchorClicked.connect(self._on_run_customer_link)
        self._run_customers_text.setFixedHeight(64)
        self._run_customers_text.document().documentLayout().documentSizeChanged.connect(
            self._resize_run_customers
        )
        run_customers_layout.addWidget(self._run_customers_text)

        self._gb_unreleased = QGroupBox("Unreleased")
        unreleased_layout = QVBoxLayout(self._gb_unreleased)
        unreleased_layout.setContentsMargins(10, 8, 10, 10)
        unreleased_layout.setSpacing(5)

        self._unreleased_spinner = QProgressBar()
        self._unreleased_spinner.setRange(0, 0)
        self._unreleased_spinner.setFixedHeight(4)
        self._unreleased_spinner.setTextVisible(False)
        unreleased_layout.addWidget(self._unreleased_spinner)
        self._unreleased_status = QLabel("Unreleased-Zuordnungen werden ermittelt...")
        self._unreleased_status.setWordWrap(True)
        set_text_role(self._unreleased_status, "muted")
        unreleased_layout.addWidget(self._unreleased_status)
        self._unreleased_rows = QWidget()
        self._unreleased_rows.setObjectName("invoiceOverviewRows")
        self._unreleased_rows_layout = QVBoxLayout(self._unreleased_rows)
        self._unreleased_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._unreleased_rows_layout.setSpacing(5)
        unreleased_layout.addWidget(self._unreleased_rows)
        self._unreleased_text = QTextBrowser()
        self._unreleased_text.setReadOnly(True)
        self._unreleased_text.hide()

        self._gb_buyer_notes = QGroupBox("Käufernotizen")
        buyer_notes_layout = QVBoxLayout(self._gb_buyer_notes)
        buyer_notes_layout.setContentsMargins(10, 8, 10, 10)
        buyer_notes_layout.setSpacing(5)
        self._buyer_notes_status = QLabel("Käufernotizen werden ermittelt...")
        self._buyer_notes_status.setWordWrap(True)
        set_text_role(self._buyer_notes_status, "muted")
        buyer_notes_layout.addWidget(self._buyer_notes_status)
        self._buyer_notes_rows = QWidget()
        self._buyer_notes_rows.setObjectName("invoiceOverviewRows")
        self._buyer_notes_rows_layout = QVBoxLayout(self._buyer_notes_rows)
        self._buyer_notes_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._buyer_notes_rows_layout.setSpacing(5)
        buyer_notes_layout.addWidget(self._buyer_notes_rows)
        self._buyer_notes_text = QTextBrowser()
        self._buyer_notes_text.setReadOnly(True)
        self._buyer_notes_text.hide()

        # A single run selector drives all three operational panels.
        self._print_products_tabs = QTabWidget()
        self._print_products_tabs.setDocumentMode(True)
        self._print_products_tabs.currentChanged.connect(self._on_print_products_tab_changed)
        current_page = QWidget()
        current_page.setObjectName("invoiceOverviewPage")
        current_layout = QVBoxLayout(current_page)
        current_layout.setContentsMargins(0, 0, 0, 0)
        current_layout.setSpacing(6)
        current_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        current_layout.addWidget(self._gb_open_products)
        current_layout.addWidget(self._gb_run_customers)
        current_layout.addWidget(self._gb_buyer_notes)
        current_layout.addWidget(self._gb_unreleased)
        self._print_product_tab_pages = [current_page]
        self._print_products_tabs.addTab(current_page, "AKTUELL")
        self._rebuild_print_product_tabs()
        detail_main.addWidget(self._print_products_tabs)

        self._detail_invoice_header = QWidget()
        self._detail_invoice_header.setObjectName("invoiceDetailHeader")
        header_stack = QVBoxLayout(self._detail_invoice_header)
        header_stack.setContentsMargins(0, 0, 0, 0)
        header_stack.setSpacing(4)
        detail_invoice_header_layout = QHBoxLayout()
        header_stack.addLayout(detail_invoice_header_layout)
        detail_invoice_header_layout.setContentsMargins(2, 0, 2, 0)
        detail_invoice_header_layout.setSpacing(8)
        detail_invoice_title = QLabel("Rechnung")
        detail_invoice_title.setStyleSheet("font-size: 15px; font-weight: 700;")
        detail_invoice_header_layout.addWidget(detail_invoice_title)
        detail_invoice_header_layout.addStretch(1)
        self._btn_close_detail = QToolButton()
        self._btn_close_detail.setText("×")
        self._btn_close_detail.setAccessibleName("Rechnungsinfos schließen")
        self._btn_close_detail.setToolTip("Rechnungsinfos schließen und zur Übersicht zurückkehren")
        self._btn_close_detail.setFixedSize(30, 30)
        self._btn_close_detail.setText("")
        configure_button(self._btn_close_detail, "close", height=28)
        self._btn_close_detail.setFixedWidth(28)
        self._btn_close_detail.setStyleSheet(
            self._btn_close_detail.styleSheet() + "QToolButton { padding: 2px; }"
        )
        self._btn_close_detail.clicked.connect(self._close_invoice_detail)
        detail_invoice_header_layout.addWidget(self._btn_close_detail)
        self._detail_invoice_header.hide()
        detail_main.addWidget(self._detail_invoice_header)

        self._gb_info = QGroupBox("Weitere Details")
        self._gb_info.setCheckable(True)
        self._gb_info.setChecked(False)
        info_outer_layout = QVBoxLayout(self._gb_info)
        info_outer_layout.setContentsMargins(8, 4, 8, 6)
        self._info_content = QWidget(self._gb_info)
        info_layout = QGridLayout(self._info_content)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setHorizontalSpacing(12)
        info_layout.setVerticalSpacing(3)
        info_layout.setColumnStretch(1, 1)
        self._dl_number = QLabel("—")
        self._dl_date = QLabel("—")
        self._dl_shipping_date = QLabel("—")
        self._dl_status = QLabel("—")
        self._dl_brutto = QLabel("—")
        self._dl_contact = QLabel("—")
        self._dl_contact.setWordWrap(True)
        self._dl_contact.setMaximumWidth(260)
        self._dl_country = QLabel("—")
        self._dl_order_ref = QLabel("—")
        self._dl_order_ref.setWordWrap(True)
        self._dl_order_ref.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._wix_order_no = QLabel("—")
        self._wix_customer = QLabel("—")
        self._wix_customer_email = QLabel("—")
        info_labels = (
            self._dl_number,
            self._dl_date,
            self._dl_shipping_date,
            self._dl_status,
            self._dl_brutto,
            self._dl_contact,
            self._dl_country,
            self._dl_order_ref,
            self._wix_order_no,
            self._wix_customer,
            self._wix_customer_email,
        )
        for lbl in info_labels:
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        summary_grid = QGridLayout()
        summary_grid.setContentsMargins(3, 0, 3, 4)
        summary_grid.setHorizontalSpacing(9)
        summary_grid.setVerticalSpacing(3)
        summary_grid.setColumnStretch(1, 1)
        summary_grid.setColumnStretch(3, 1)
        self._dl_number.setStyleSheet(f"color: {ACCENT}; font-weight: 700;")
        self._dl_brutto.setStyleSheet("font-weight: 700;")
        self._dl_shipping_date.setWordWrap(True)
        summary_grid.addWidget(self._dl_number, 0, 0, 1, 2)
        summary_grid.addWidget(self._dl_brutto, 0, 2, 1, 2, Qt.AlignmentFlag.AlignRight)
        summary_grid.addWidget(QLabel("Datum"), 1, 0)
        summary_grid.addWidget(self._dl_date, 1, 1)
        summary_grid.addWidget(self._dl_status, 1, 2, 1, 2, Qt.AlignmentFlag.AlignRight)
        summary_grid.addWidget(QLabel("Versand"), 2, 0)
        date_controls = QHBoxLayout()
        date_controls.setSpacing(3)
        date_controls.addWidget(self._dl_shipping_date)
        self._shipping_date_buttons: dict[str, QToolButton] = {}
        for key, icon, tip in (("shipminus", "minus", "Versanddatum einen Tag zurueck"),
                               ("shipplus", "plus", "Versanddatum einen Tag vor"),
                               ("ship", "check", "Angezeigtes Versanddatum verbindlich bestaetigen")):
            date_button = QToolButton()
            configure_button(date_button, icon, height=22)
            date_button.setFixedWidth(25)
            date_button.setStyleSheet(date_button.styleSheet() + "QToolButton { padding: 0; }")
            date_button.setToolTip(tip)
            date_button.setAccessibleName(tip)
            date_button.clicked.connect(lambda _checked=False, action=key: self._change_selected_shipping_date(action))
            date_button.setEnabled(False)
            date_controls.addWidget(date_button)
            self._shipping_date_buttons[key] = date_button
        date_controls.addStretch(1)
        summary_grid.addLayout(date_controls, 2, 1, 1, 3)
        header_stack.addLayout(summary_grid)

        info_fields = (
            ("Kunde:", self._dl_contact, 0, 0),
            ("Land:", self._dl_country, 1, 0),
            ("Order-Ref:", self._dl_order_ref, 2, 0),
        )
        for text, value_widget, row, col in info_fields:
            label = QLabel(text)
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            info_layout.addWidget(label, row, col, alignment=Qt.AlignmentFlag.AlignTop)
            info_layout.addWidget(value_widget, row, col + 1, alignment=Qt.AlignmentFlag.AlignTop)
        info_outer_layout.addWidget(self._info_content)
        self._info_content.hide()
        self._gb_info.toggled.connect(self._info_content.setVisible)
        self._gb_info.hide()
        detail_main.addWidget(self._gb_info)

        self._gb_shipping = QGroupBox("Versandadresse")
        shipping_layout = QVBoxLayout(self._gb_shipping)
        shipping_layout.setContentsMargins(8, 6, 8, 8)
        shipping_layout.setSpacing(3)
        shipping_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._shipping_status = QLabel("—", self._gb_shipping)
        self._shipping_status.setWordWrap(True)
        self._shipping_status.setStyleSheet(f"color: {MUTED};")
        self._shipping_status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._shipping_status.hide()
        self._shipping_editor = QPlainTextEdit()
        self._shipping_editor.setPlaceholderText("Lieferadresse Zeile für Zeile bearbeiten")
        self._shipping_editor.setMaximumWidth(16777215)
        self._shipping_editor.setMinimumWidth(0)
        self._shipping_editor.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._shipping_editor.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._shipping_editor.textChanged.connect(self._on_shipping_editor_changed)
        self._adjust_shipping_editor_height()
        shipping_layout.addWidget(self._shipping_editor)
        self._gb_shipping.hide()
        detail_main.addWidget(self._gb_shipping)

        self._gb_note = QGroupBox("Käufernotiz")
        note_layout = QVBoxLayout(self._gb_note)
        self._dl_note = QLabel()
        self._dl_note.setWordWrap(True)
        note_layout.addWidget(self._dl_note)
        self._gb_note.hide()
        detail_main.addWidget(self._gb_note)

        self._gb_actions = QGroupBox("Aktionen")
        actions_layout = QGridLayout(self._gb_actions)
        self._actions_layout = actions_layout
        self._actions_columns = 4
        actions_layout.setContentsMargins(6, 6, 6, 6)
        actions_layout.setHorizontalSpacing(4)
        actions_layout.setVerticalSpacing(5)
        actions_layout.setColumnStretch(0, 1)
        actions_layout.setColumnStretch(1, 1)
        actions_layout.setColumnStretch(2, 1)
        actions_layout.setColumnStretch(3, 1)
        self._action_state = QLabel("Keine Rechnung ausgewählt")
        self._action_state.setWordWrap(True)
        self._action_state.setStyleSheet(f"color: {MUTED};")
        actions_layout.addWidget(self._action_state, 4, 0, 1, 4)
        self._plc_last = QLabel("Letzter PLC-Druck: —")
        self._plc_last.setStyleSheet(f"color: {MUTED}; font-size: 11px;")
        actions_layout.addWidget(self._plc_last, 5, 0, 1, 4)
        self._action_state.hide()
        self._plc_last.hide()

        self._print_invoice_action = QAction("Rechnung", self)
        self._print_invoice_action.setToolTip("Rechnung drucken")
        self._print_invoice_action.triggered.connect(self._on_print_clicked)
        self._print_label_action = QAction("Versandlabel", self)
        self._print_label_action.setToolTip("Versandlabel mit der angezeigten Wix-Adresse drucken")
        self._print_label_action.triggered.connect(self._on_print_label_clicked)
        self._print_plc_action = QAction("PLC-Label", self)
        self._print_plc_action.setToolTip("PLC-Label drucken")
        self._print_plc_action.triggered.connect(self._on_print_plc_selected)
        self._print_packing_lists_menu = QMenu("Archivierte Packlisten", self)
        self._print_packing_lists_menu.setToolTip("Archivierte Packlisten erneut drucken")
        self._print_packing_lists_menu.aboutToShow.connect(self._populate_packing_list_menus)
        self._print_music_action = QAction("Noten / Produkte", self)
        self._print_music_action.setToolTip("Noten und Produkt-PDFs drucken")
        self._print_music_action.triggered.connect(self._on_print_music_clicked)
        for action, icon in (
            (self._print_invoice_action, "file"), (self._print_label_action, "label"),
            (self._print_plc_action, "ship"), (self._print_music_action, "print"),
        ):
            action.setIcon(action_icon(icon))
        self._print_menu = QMenu(self)
        self._print_menu.addActions((
            self._print_invoice_action,
            self._print_label_action,
            self._print_plc_action,
        ))
        self._print_menu.addMenu(self._print_packing_lists_menu)
        self._print_menu.addSeparator()
        self._print_menu.addAction(self._print_music_action)
        for action in (
            self._print_invoice_action,
            self._print_label_action,
            self._print_plc_action,
            self._print_music_action,
        ):
            action.setEnabled(False)

        self._btn_print = QToolButton()
        self._btn_print.setText("Drucken")
        self._btn_print.setIconSize(QSize(18, 18))
        self._btn_print.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._btn_print.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._btn_print.setMenu(self._print_menu)
        self._btn_print.setToolTip("Druckart auswählen")
        configure_button(self._btn_print, "print")
        self._btn_print.setEnabled(False)
        actions_layout.addWidget(self._btn_print, 0, 0)

        self._view_invoice_action = QAction("Rechnungs-PDF", self)
        self._view_invoice_action.setToolTip("Rechnungs-PDF ansehen")
        self._view_invoice_action.triggered.connect(self._on_open_invoice_pdf_clicked)
        self._view_plc_action = QAction("PLC-Label", self)
        self._view_plc_action.setToolTip("Archiviertes PLC-Label ansehen")
        self._view_plc_action.triggered.connect(self._on_open_plc_label_clicked)
        self._view_customs_action = QAction("Zolldokument", self)
        self._view_customs_action.setToolTip("Archiviertes PLC-Zolldokument ansehen")
        self._view_customs_action.triggered.connect(self._on_open_plc_customs_clicked)
        self._view_packing_lists_menu = QMenu("Archivierte Packlisten", self)
        self._view_packing_lists_menu.setToolTip("Inhalte historischer Pakete ansehen")
        self._view_packing_lists_menu.aboutToShow.connect(self._populate_packing_list_menus)
        self._view_plc_evidence_action = QAction("Paketinhalt & Tracking", self)
        self._view_plc_evidence_action.triggered.connect(self._open_plc_evidence)
        for action, icon in (
            (self._view_invoice_action, "file"), (self._view_plc_action, "label"),
            (self._view_customs_action, "file"), (self._view_plc_evidence_action, "ship"),
        ):
            action.setIcon(action_icon(icon))
        self._view_menu = QMenu(self)
        self._view_menu.addActions((
            self._view_invoice_action,
            self._view_plc_action,
            self._view_customs_action,
        ))
        self._view_menu.addMenu(self._view_packing_lists_menu)
        self._view_menu.addAction(self._view_plc_evidence_action)
        for action in (
            self._view_invoice_action,
            self._view_plc_action,
            self._view_customs_action,
        ):
            action.setEnabled(False)
        self._print_packing_lists_menu.setEnabled(False)
        self._view_packing_lists_menu.setEnabled(False)

        self._btn_view = QToolButton()
        self._btn_view.setText("PDF")
        self._btn_view.setIconSize(QSize(18, 18))
        self._btn_view.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._btn_view.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._btn_view.clicked.connect(self._on_open_invoice_pdf_clicked)
        self._btn_view.setMenu(self._view_menu)
        self._btn_view.setToolTip("Rechnungs-PDF ansehen · Pfeil: weitere Dokumente")
        configure_button(self._btn_view, "eye")
        self._btn_view.setEnabled(False)
        actions_layout.addWidget(self._btn_view, 0, 1)

        self._btn_open_sevdesk_invoice = QPushButton()
        self._btn_open_sevdesk_invoice.setIconSize(QSize(18, 18))
        self._btn_open_sevdesk_invoice.setText("sevDesk")
        self._btn_open_sevdesk_invoice.setToolTip("Ausgewaehlte Rechnung in sevDesk oeffnen")
        configure_button(self._btn_open_sevdesk_invoice, "sevdesk")
        self._btn_open_sevdesk_invoice.clicked.connect(self._on_open_sevdesk_invoice_clicked)
        self._btn_open_sevdesk_invoice.setEnabled(False)
        actions_layout.addWidget(self._btn_open_sevdesk_invoice, 0, 2)

        self._btn_open_wix_order = QPushButton("WIX")
        self._btn_open_wix_order.setToolTip("Wix-Bestellung im Dashboard öffnen")
        configure_button(self._btn_open_wix_order, "external")
        self._btn_open_wix_order.clicked.connect(lambda: self._run_selected_row_action("wix"))
        self._btn_open_wix_order.setEnabled(False)
        actions_layout.addWidget(self._btn_open_wix_order, 0, 3)

        self._btn_customer_mail = QPushButton("Kundenmail")
        self._btn_customer_mail.setToolTip("Kundenmail wie über die Aktion in der Rechnungsliste öffnen")
        configure_button(self._btn_customer_mail, "mail")
        self._btn_customer_mail.clicked.connect(lambda: self._run_selected_row_action("mail"))
        self._btn_customer_mail.setEnabled(False)
        actions_layout.addWidget(self._btn_customer_mail, 1, 0, 1, 2)

        self._btn_send_invoice = QPushButton("Senden")
        self._btn_send_invoice.setText("Senden")
        self._btn_send_invoice.setToolTip("Rechnung per E-Mail senden")
        configure_button(self._btn_send_invoice, "send")
        self._btn_send_invoice.clicked.connect(self._on_send_invoice_clicked)
        self._btn_send_invoice.setEnabled(False)
        actions_layout.addWidget(self._btn_send_invoice, 1, 2)

        self._btn_refunds = QPushButton("STORNO")
        self._btn_refunds.setToolTip("Refunds aus Wix und die zugehörigen sevDesk-Dokumente öffnen")
        configure_button(self._btn_refunds, "refund")
        self._btn_refunds.clicked.connect(self._open_refunds_dialog)
        actions_layout.addWidget(self._btn_refunds, 1, 3)

        self._multi_shipment_menu = QMenu(self)
        self._multi_shipment_labels_menu = QMenu("PLC-Labels", self._multi_shipment_menu)
        self._multi_shipment_packing_menu = QMenu("Packlisten", self._multi_shipment_menu)
        self._multi_shipment_menu.addMenu(self._multi_shipment_labels_menu)
        self._multi_shipment_menu.addMenu(self._multi_shipment_packing_menu)
        self._multi_shipment_menu.aboutToShow.connect(self._populate_multi_shipment_menu)
        self._btn_multi_shipments = QToolButton()
        self._btn_multi_shipments.setText("Sendungen & Packlisten")
        self._btn_multi_shipments.setToolTip("Alle PLC-Labels und Packlisten dieser Bestellung öffnen")
        self._btn_multi_shipments.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._btn_multi_shipments.setMenu(self._multi_shipment_menu)
        configure_button(self._btn_multi_shipments, "ship")
        self._btn_multi_shipments.setVisible(False)
        actions_layout.addWidget(self._btn_multi_shipments, 2, 0, 1, 4)

        for button in (self._btn_print, self._btn_view, self._btn_open_sevdesk_invoice,
                       self._btn_open_wix_order, self._btn_customer_mail, self._btn_send_invoice, self._btn_refunds):
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setStyleSheet(button.styleSheet() +
                                 'QPushButton { padding-left: 4px; padding-right: 4px; }'
                                 'QToolButton { padding-left: 4px; padding-right: 5px; }'
                                 'QToolButton[popupMode="1"] { padding-right: 19px; }')
        self._gb_actions.hide()
        detail_main.addWidget(self._gb_actions)

        self._gb_stuecke = QGroupBox("Produkte")
        self._stuecke_layout = QVBoxLayout(self._gb_stuecke)
        self._stuecke_layout.setContentsMargins(6, 4, 6, 6)
        self._stuecke_layout.setSpacing(3)
        self._stuecke_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._stuecke_hint = QLabel("—")
        self._stuecke_hint.setWordWrap(True)
        self._stuecke_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._stuecke_layout.addWidget(self._stuecke_hint)
        self._piece_list = QListView(self._gb_stuecke)
        self._piece_list.setModel(self._piece_model)
        self._piece_list.setItemDelegate(self._piece_delegate)
        self._piece_list.setUniformItemSizes(False)
        self._piece_list.setSpacing(0)
        self._piece_list.setSelectionMode(QListView.SelectionMode.SingleSelection)
        self._piece_list.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self._piece_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._piece_list.setFixedHeight(56)
        self._piece_model.modelReset.connect(self._resize_piece_list)
        self._piece_list.hide()
        self._stuecke_layout.addWidget(self._piece_list, alignment=Qt.AlignmentFlag.AlignTop)
        self._gb_stuecke.hide()
        detail_main.addWidget(self._gb_stuecke)

        self._gb_start_summary = QGroupBox("START-Zusammenfassung")
        summary_layout = QVBoxLayout(self._gb_start_summary)
        summary_layout.setContentsMargins(10, 8, 10, 10)
        self._start_summary_label = QLabel("")
        self._start_summary_label.setWordWrap(True)
        self._start_summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._start_summary_label.setStyleSheet(f"color: {TEXT};")
        summary_layout.addWidget(self._start_summary_label)
        self._gb_start_summary.hide()
        detail_main.addWidget(self._gb_start_summary)
        detail_main.addStretch()
        detail_scroll.setWidget(detail_content)
        detail_scroll.viewport().installEventFilter(self)
        self._reflow_detail_actions()

        splitter.addWidget(detail_scroll)
        self._main_splitter = splitter
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(5)
        splitter.setStyleSheet(
            f"QSplitter::handle {{ background: {BORDER}; }}"
            f"QSplitter::handle:hover {{ background: {ACCENT}; }}"
        )
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([980, 390])
        layout.addWidget(splitter, stretch=1)

        self._apply_table_column_layout()
        for key, icon in (
            ("refresh", "refresh"), ("draft", "draft"), ("shipping", "ship"),
            ("label", "label"), ("manual_plc_label", "label"), ("plc_statistics", "chart"),
            ("special_order", "order"), ("sendungen_alert", "ship"), ("drucke_alert", "print"),
            ("wrong_alert", "exchange"), ("redelivery_alert", "redelivery"),
            ("digital_licenses_alert", "file"), ("mollie_alert", "wallet"), ("inventory_alert", "alert"),
        ):
            toolbar_button = self._toolbar.button(key)
            if toolbar_button is not None:
                toolbar_button.setMinimumHeight(0)
                configure_button(toolbar_button, icon, role="warning" if key.endswith("_alert") else "secondary")
        self._overlay = ProgressOverlay(self)
        self._overlay.hide()

        self._search.search_changed.connect(self._on_search)
        self._search.textChanged.connect(self._on_search_text_changed)
        sel = self._table.selectionModel()
        if sel is not None:
            sel.selectionChanged.connect(self._on_table_selection_changed)

        signals: AppSignals = self._container.resolve(AppSignals)
        signals.printer_status_changed.connect(self._on_printer_status)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._refresh_inventory_alert_count()
        self._inventory_alert_timer.start()
        if not self._printer_status_initialized:
            self._printer_status_initialized = True
            QTimer.singleShot(0, self._initialize_printer_status)
        self._prime_plc_archive_index()
        if not self._did_initial_load:
            self._did_initial_load = True
            self._reload_first_page()
            QTimer.singleShot(4000, self._start_search_index_sync)
        if self._deferred_load_payload is not None:
            rows, summaries, has_more, status_filter, append = self._deferred_load_payload
            self._deferred_load_payload = None
            self._apply_load_result_data(
                rows,
                summaries,
                has_more,
                status_filter,
                append,
                allow_background_prefetch=True,
            )
        self._start_pending_open_load()
        if not self._badge_refresh_managed_externally:
            self._refresh_mollie_alert_count()
            self._mollie_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._post_load_prefetch_seq += 1
        self._mollie_timer.stop()
        self._inventory_alert_timer.stop()
        self._stop_mollie_worker()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            global_pos = self.mapToGlobal(event.position().toPoint())
            if self._should_clear_selection_for_global_pos(global_pos):
                sel = self._table.selectionModel()
                if sel is not None:
                    sel.clearSelection()
                self._refresh_detail_for_selection()
        super().mousePressEvent(event)

    def _should_clear_selection_for_global_pos(self, global_pos: QPoint) -> bool:
        if self._global_pos_inside_widget(self._table, global_pos):
            return False
        if self._global_pos_inside_widget(self._detail_scroll, global_pos):
            return False
        return True

    @staticmethod
    def _global_pos_inside_widget(widget: QWidget, global_pos: QPoint) -> bool:
        local_pos = widget.mapFromGlobal(global_pos)
        return widget.isVisible() and widget.rect().contains(local_pos)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.prepare_shutdown()
        super().closeEvent(event)

    def prepare_shutdown(self) -> bool:
        self.request_shutdown()
        return self.shutdown_complete()

    def request_shutdown(self) -> None:
        """Cancel page work without waiting in the GUI thread."""
        self._shutting_down = True
        self._post_load_prefetch_seq += 1
        self._hint_seq += 1
        self._wix_context_seq += 1
        self._detail_context_seq += 1
        self._sevdesk_context_seq += 1
        self._mollie_timer.stop()
        self._inventory_alert_timer.stop()
        self._wix_warm_timer.stop()
        self._wix_warm_queue.clear()
        self._wix_warm_inflight_refs.clear()
        if self._wix_warm_handle is not None:
            self._wix_warm_handle.cancel()
        if self._wix_context_handle is not None:
            self._wix_context_handle.cancel()
        self._background_jobs.cancel_owner(self)
        self._background_jobs.cancel_key("wix-warmup")
        for worker in self._shutdown_workers():
            if worker.isRunning():
                worker.cancel()

    def shutdown_complete(self) -> bool:
        return self._pending_print_history_payload is None and not any(
            worker.isRunning() for worker in self._shutdown_workers()
        )

    def _shutdown_workers(self) -> tuple[BackgroundWorker, ...]:
        return tuple(
            worker
            for worker in (
                self._worker,
                *self._search_workers,
                self._index_sync_worker,
                self._draft_worker,
                self._draft_product_worker,
                self._draft_preview_worker,
                self._mollie_badge_worker,
                self._inventory_alert_worker,
                self._stuecke_worker,
                self._piece_config_worker,
                self._wix_meta_worker,
                self._wix_context_worker,
                self._wix_download_worker,
                self._customer_mail_worker,
                self._wix_warm_worker,
                self._hint_worker,
                self._fulfillment_step_worker,
                self._run_output_worker,
                self._invoice_mail_worker,
                self._start_hold_worker,
                self._invoice_pdf_preview_worker,
                self._delete_draft_worker,
                self._archived_packing_list_worker,
                self._archived_plc_reprint_worker,
                self._open_overview_worker,
                self._open_product_preparation_worker,
                self._product_print_worker,
                self._unreleased_catalog_worker,
                self._print_history_worker,
                self._run_shipping_worker,
                self._history_shipping_refresh_worker,
                self._redelivery_prepare_worker,
                self._redelivery_apply_worker,
                *self._sevdesk_context_workers,
            )
            if worker is not None
        )

    def set_badge_refresh_managed_externally(self, enabled: bool) -> None:
        """Switch badge refresh to parent-managed mode to avoid duplicate polling."""
        self._badge_refresh_managed_externally = bool(enabled)
        if self._badge_refresh_managed_externally:
            self._mollie_timer.stop()
            self._stop_mollie_worker()

    def set_top_actions_managed_externally(self, enabled: bool) -> None:
        """Hide the embedded toolbar when the parent view owns those actions."""
        self._toolbar.setVisible(not bool(enabled))

    def set_start_workflow_running(self, running: bool, *, product_print: bool = False) -> None:
        """Keep row navigation light while the START workflow owns heavy I/O."""
        next_state = bool(running)
        self._start_product_print_running = bool(next_state and product_print)
        if self._start_workflow_running == next_state:
            return
        self._start_workflow_running = next_state
        if next_state:
            # A new START run owns a fresh in-memory snapshot.  Keep showing
            # the already resolved open rows while further Wix batches arrive.
            self._active_print_history_index = None
            self._print_products_last_run = False
            if self._print_products_tabs is not None:
                self._print_products_tabs.setCurrentIndex(0)
            self._session_print_products = list(self._open_overview_products)
            self._session_buyer_notes = list(self._open_overview_buyer_notes)
            self._session_unreleased = list(self._open_overview_unreleased)
            self._gb_open_products.setTitle("Druckprodukte")
            self._gb_buyer_notes.setTitle("Käufernotizen")
            self._gb_unreleased.setTitle("Unreleased")
            current_overview = OpenInvoiceOverview(
                key=self._open_overview_key,
                total=0,
                with_ref=0,
                physical=0,
                digital=0,
                unknown=0,
                with_note=0,
                plc=0,
                complete=self._open_overview_complete,
                print_products=list(self._session_print_products),
                buyer_notes=list(self._session_buyer_notes),
                unreleased_assignments=list(self._session_unreleased),
            )
            self._render_open_print_products(current_overview)
            self._render_buyer_notes(current_overview)
            self._render_unreleased_assignments(current_overview)
            note = (
                "START + Noten läuft: Mengen und Druckplan bleiben bearbeitbar. "
                "Änderungen am Druckplan gelten ab dem nächsten noch nicht gestarteten Druckauftrag."
                if self._start_product_print_running
                else
                "START läuft: Mengen und Druckplan bleiben bearbeitbar; neu erkannte Stücke werden weiter addiert."
            )
            self._set_open_products_feedback(note)
            self._container.resolve(AppSignals).status_message.emit(note, 5000)
            selected = self._selected_summary()
            self._deferred_selection_detail = (
                (selected, self._detail_context_seq) if selected is not None else None
            )
            self._wix_warm_timer.stop()
            self._background_jobs.cancel_key("selected-wix-context")
            self._background_jobs.cancel_key("wix-warmup")
            return

        pending = self._deferred_selection_detail
        self._deferred_selection_detail = None
        if pending is None or self._shutting_down:
            self._start_next_wix_warm_batch()
            return
        summary, seq = pending
        QTimer.singleShot(0, lambda s=summary, token=seq: self._hydrate_detail_for_selection(s, token))

    def reload_first_page(self) -> None:
        self._reload_first_page()

    def create_draft_from_wix_order(self) -> None:
        self._on_create_draft_clicked()

    def open_custom_label_dialog(self) -> None:
        self._on_custom_label_clicked()

    def open_manual_plc_label_dialog(self) -> None:
        self._on_manual_plc_label_clicked()

    def open_plc_statistics_dialog(self) -> None:
        self._on_plc_statistics_clicked()

    def open_special_order_dialog(self) -> None:
        self._on_special_order_clicked()

    def open_sendungen_dialog(self, *, kind: str = "", case_id: str = "") -> int:
        dlg = OffeneSendungenDialog(self._container, self)
        dlg.focus_shipment(kind, case_id)
        dlg.exec()
        count = dlg.open_count()
        self._refresh_mollie_alert_count()
        return count

    def open_drucke_dialog(self) -> int:
        dlg = OffeneDruckeDialog(self._container, self)
        dlg.exec()
        count = dlg.open_count()
        self.update_drucke_alert_count(count)
        return count

    def open_digital_licenses_dialog(self, *, initial_cases: list[DigitalLicenseCase] | None = None) -> int:
        dlg = DigitalLicensesDialog(self._container, self, initial_cases=initial_cases)
        dlg.exec()
        count = dlg.open_count()
        self.update_digital_licenses_alert_count(count)
        return count

    def open_ueberweisungen_dialog(self) -> int:
        dlg = OffeneUeberweisungenDialog(self._container, self)
        dlg.exec()
        return dlg.open_count()

    def open_lieferkorrekturen_dialog(self, *, initial_filter: str = "alle") -> None:
        dlg = CustomerAftercareManagerDialog(self._container, self, initial_filter=initial_filter)
        dlg.exec()

    def open_queue_dialog(self, queue_name: str, title: str, fallback_count: int = 0) -> None:
        from xw_office.ui.modules.rechnungen.tagesgeschaeft_view import QueuePopupDialog

        dlg = QueuePopupDialog(
            self._container,
            queue_name=queue_name,
            title=title,
            fallback_count=max(0, int(fallback_count)),
            parent=self,
        )
        dlg.exec()

    def show_start_summary(self, lines: list[str]) -> None:
        text = "\n".join(str(line).strip() for line in lines if str(line).strip())
        if not text:
            self._gb_start_summary.hide()
            self._start_summary_label.setText("")
            return
        self._start_summary_label.setText(text)
        self._gb_start_summary.show()

    def _stop_mollie_worker(self) -> None:
        # Never block module switches on background badge refresh.
        if self._mollie_badge_worker is None:
            return
        if not self._mollie_badge_worker.isRunning():
            self._mollie_badge_worker = None

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._overlay.isVisible():
            self._overlay.setGeometry(self.rect())

    def _start_search_index_sync(self) -> None:
        """Fill the shared invoice search index in the background (once per session)."""
        if self._index_sync_started or self._shutting_down:
            return
        self._index_sync_started = True

        def job() -> str:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            sync = getattr(service, "sync_search_index", None)
            if not callable(sync):
                return ""
            worker = self._index_sync_worker
            return str(sync(should_abort=lambda: worker is not None and worker.cancelled))

        self._index_sync_worker = BackgroundWorker(job)
        self._index_sync_worker.signals.error.connect(
            lambda exc: logger.warning("Invoice search index sync failed: %s", exc)
        )
        self._index_sync_worker.signals.finished.connect(
            lambda: setattr(self, "_index_sync_worker", None)
        )
        self._index_sync_worker.start()

    def _reset_search(self) -> None:
        self._search.clear()

    def _on_search_text_changed(self, text: str) -> None:
        if self._search_active and not text.strip():
            self._on_search("")

    def _on_search(self, text: str) -> None:
        if self._shutting_down:
            return
        query = str(text or "").strip()
        for worker in self._search_workers:
            worker.cancel()
        if not query:
            if not self._search_active:
                return
            self._search_active = False
            self._search_seq += 1
            self._search_banner.hide()
            self._restore_loaded_invoice_list()
            return
        self._search_active = True
        self._update_load_more_button()
        self._search_seq += 1
        seq = self._search_seq
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit("Suche in sevDesk läuft…", 2500)
        self._search_banner.show_busy(f"Suche nach „{query}“ in sevDesk … (ältere Rechnungen können länger dauern)")

        def job() -> tuple[list[dict[str, str]], list[InvoiceSummary], int, str, int]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            rows, summaries, searched_days = service.search_invoice_batch(query)
            return rows, summaries, searched_days, query, seq

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_search_result)
        worker.signals.error.connect(lambda exc: self._on_search_error(exc, query, seq))
        worker.signals.finished.connect(lambda: self._search_workers.discard(worker))
        self._search_workers.add(worker)
        worker.start()

    def _on_printer_status(self, printing_allowed: bool) -> None:
        self._print_allowed = printing_allowed
        self._set_piece_print_controls_enabled(printing_allowed)
        self._update_print_all_products_button()
        self._update_print_run_output_buttons()
        self._update_plc_controls()

    def _initialize_printer_status(self) -> None:
        if self._shutting_down:
            return
        service: PrinterStatusService = self._container.resolve(PrinterStatusService)
        self._on_printer_status(service.snapshot().printing_allowed)

    def _reload_first_page(self, *, preserve_print_tab: bool = False) -> None:
        if self._worker is not None:
            self._pending_reload_preserve_print_tab = (
                self._pending_reload_preserve_print_tab is not False and preserve_print_tab
            )
            return
        self._deferred_load_payload = None
        selected = self._selected_summary()
        self._open_overview_visible_key = ""
        self._pending_batch_cache_invalidation = True
        self._pending_detail_cache_invalidation_id = (
            str(selected.id or "").strip() if selected is not None else ""
        )
        if not preserve_print_tab:
            self._active_print_history_index = None
            self._print_products_last_run = False
            if self._print_products_tabs is not None:
                self._print_products_tabs.setCurrentIndex(0)
        self._pending_auto_open_load = False
        self._active_load_status = _DRAFT_STATUS
        self._draft_offset = 0
        self._open_offset = 0
        self._draft_has_more = False
        self._open_has_more = False
        self._open_loaded = False
        self._append_mode = False
        self._start_load(limit=_DRAFT_INITIAL_LOAD_LIMIT)
        self._refresh_history_shipping_dates()

    def _load_more(self) -> None:
        if self._worker is not None or self._search_active:
            return
        if self._active_load_status == _DRAFT_STATUS and not self._draft_has_more:
            self._active_load_status = _OPEN_STATUS
        self._append_mode = True
        self._start_load()

    def _start_load(self, *, limit: int | None = None) -> None:
        if self._worker is not None:
            return

        status_filter = self._active_load_status
        page_limit = max(1, int(limit or _PAGE_SIZE))
        offset = (
            self._draft_offset if status_filter == _DRAFT_STATUS else self._open_offset
        ) if self._append_mode else 0
        append = self._append_mode
        self._btn_more.setEnabled(False)
        invalidate_batch = self._pending_batch_cache_invalidation
        invalidate_detail_id = self._pending_detail_cache_invalidation_id
        self._pending_batch_cache_invalidation = False
        self._pending_detail_cache_invalidation_id = ""
        self._load_started_at = time.perf_counter()
        logger.info(
            "Rechnungen phase=%s start limit=%s offset=%s append=%s",
            self._load_phase_label(status_filter),
            page_limit,
            offset,
            append,
        )

        if not append:
            self._overlay.show_with_message("Rechnungen werden geladen…")
            self._overlay.setGeometry(self.rect())
            self._overlay.raise_()
        else:
            self._container.resolve(AppSignals).status_message.emit(
                "Weitere Rechnungen werden im Hintergrund geladen…",
                0,
            )

        def job() -> tuple[list[dict[str, str]], list[InvoiceSummary], bool, int | None]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            if invalidate_batch:
                invalidate = getattr(service, "invalidate_invoice_batch_cache", None)
                if callable(invalidate):
                    invalidate()
            if invalidate_detail_id:
                invalidate = getattr(service, "invalidate_invoice_detail_cache", None)
                if callable(invalidate):
                    invalidate(invalidate_detail_id)
            # SecretService may need a database read on its first access. Keep
            # both that read and lazy service construction off the GUI thread.
            if not self._has_sevdesk_token():
                return [], [], False, status_filter
            if status_filter == _DRAFT_STATUS:
                rows, sums = service.load_invoice_batch(
                    status=status_filter,
                    limit=page_limit,
                    offset=offset,
                )
            else:
                recent_loader = getattr(service, "load_recent_non_draft_batch", None)
                if callable(recent_loader):
                    try:
                        rows, sums = recent_loader(
                            limit=page_limit,
                            offset=offset,
                            request_timeout=_RECENT_INVOICE_LOAD_TIMEOUT_SECONDS,
                            max_retries=0,
                        )
                    except TypeError as exc:
                        # Keep custom/test service implementations compatible
                        # while the production service uses the short timeout.
                        if "request_timeout" not in str(exc) and "max_retries" not in str(exc):
                            raise
                        rows, sums = recent_loader(limit=page_limit, offset=offset)
                else:
                    rows, sums = service.load_invoice_batch(
                        status=status_filter,
                        limit=page_limit,
                        offset=offset,
                    )
            has_more = sum(not row.get("__prepayment_injected__") for row in rows) >= page_limit
            return rows, sums, has_more, status_filter

        self._worker = BackgroundWorker(job)
        self._worker.signals.result.connect(self._on_load_result)
        self._worker.signals.error.connect(self._on_load_error)
        self._worker.signals.finished.connect(self._on_load_finished)
        self._worker.start()

    @staticmethod
    def _blank_hint_patch() -> dict[str, object]:
        return {
            "Hinweise": "",
            "__icons__Hinweise": [],
            "__tooltip__Hinweise": "",
            "__fg__Hinweise": "",
        }

    def _prepare_rows_for_hint_prefetch(
        self,
        rows: list[dict[str, Any]],
        summaries: list[InvoiceSummary],
    ) -> None:
        service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
        for row, summary in zip(rows, summaries):
            row.update(self._blank_hint_patch())
            row.update(self._shipping_date_patch(str(summary.id)))
            cached = service.get_cached_invoice_list_hints(summary.order_reference)
            if cached is not None:
                row.update(cached.as_row_patch())

    def _current_sevdesk_token(self) -> str:
        service: SecretService = self._container.resolve(SecretService)
        return service.get_secret("SEVDESK_API_TOKEN").strip()

    def _has_sevdesk_token(self) -> bool:
        return bool(self._current_sevdesk_token())

    def _on_load_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        if not isinstance(payload, tuple) or len(payload) != 4:
            logger.warning("Unexpected invoice load payload: %s", type(payload))
            return
        rows_obj, sums_obj, has_more_obj, status_obj = payload
        if not isinstance(rows_obj, list) or not isinstance(sums_obj, list):
            return
        rows: list[dict[str, Any]] = [r for r in rows_obj if isinstance(r, dict)]
        summaries: list[InvoiceSummary] = [s for s in sums_obj if isinstance(s, InvoiceSummary)]
        has_more = bool(has_more_obj)
        status_filter = None if status_obj is None else int(status_obj)
        elapsed_ms = int((time.perf_counter() - self._load_started_at) * 1000) if self._load_started_at else 0
        logger.info(
            "Rechnungen phase=%s result rows=%s has_more=%s elapsed_ms=%s",
            self._load_phase_label(status_filter),
            len(summaries),
            has_more,
            elapsed_ms,
        )
        append = bool(self._append_mode)
        if not self.isVisible():
            self._deferred_load_payload = (rows, summaries, has_more, status_filter, append)
            self._append_mode = False
            signals: AppSignals = self._container.resolve(AppSignals)
            signals.status_message.emit(
                f"{len(rows)} Rechnungen im Hintergrund geladen",
                3500,
            )
            return

        self._apply_load_result_data(
            rows,
            summaries,
            has_more,
            status_filter,
            append,
            allow_background_prefetch=True,
        )

    def _apply_load_result_data(
        self,
        rows: list[dict[str, Any]],
        summaries: list[InvoiceSummary],
        has_more: bool,
        status_filter: int | None,
        append: bool,
        *,
        allow_background_prefetch: bool,
    ) -> None:
        apply_started = time.perf_counter()
        self._prepare_rows_for_hint_prefetch(rows, summaries)
        prepare_ms = int((time.perf_counter() - apply_started) * 1000)

        table_started = time.perf_counter()
        if not append:
            self._draft_offset = 0
            self._open_offset = 0
        original_page_size = sum(not row.get("__prepayment_injected__") for row in rows)
        combined_rows = self._loaded_rows + rows if append else rows
        combined_summaries = self._loaded_summaries + summaries if append else summaries
        self._loaded_rows, self._loaded_summaries = self._sort_rows_by_actuality(
            combined_rows, combined_summaries
        )
        if not self._search_active:
            self._show_loaded_invoice_list()
        table_ms = int((time.perf_counter() - table_started) * 1000)

        if status_filter == _DRAFT_STATUS:
            self._draft_offset += original_page_size
            self._draft_has_more = has_more
        elif status_filter == _OPEN_STATUS:
            self._pending_auto_open_load = False
            self._open_loaded = True
            self._open_offset += original_page_size
            self._open_has_more = has_more

        auto_load_open = (
            status_filter == _DRAFT_STATUS
            and not self._draft_has_more
            and not self._open_loaded
        )
        self._apply_table_column_layout()
        self._table_layout_initialized = True
        self._schedule_open_overview_refresh()

        self._update_load_more_button()

        if not self._search_active:
            signals: AppSignals = self._container.resolve(AppSignals)
            mode = "angehängt" if append else "geladen"
            signals.status_message.emit(
                f"{len(rows)} Rechnungen {mode} ({len(self._loaded_summaries)} gesamt in Liste)",
                5000,
            )
        self._append_mode = False
        total_ms = int((time.perf_counter() - apply_started) * 1000)
        if total_ms >= 100:
            logger.info(
                "Rechnungen apply metric rows=%s append=%s prepare_ms=%s table_ms=%s "
                "ui_ms=%s total_ms=%s",
                len(rows),
                append,
                prepare_ms,
                table_ms,
                max(0, total_ms - prepare_ms - table_ms),
                total_ms,
            )
        if allow_background_prefetch:
            self._schedule_post_load_prefetch(status_filter, list(self._loaded_summaries))
        if auto_load_open:
            logger.info("Rechnungen auto-open-load queued limit=%s", _OPEN_AUTO_LOAD_LIMIT)
            self._pending_auto_open_load = True

    def _sort_rows_by_actuality(
        self,
        rows: list[dict[str, Any]],
        summaries: list[InvoiceSummary],
    ) -> tuple[list[dict[str, Any]], list[InvoiceSummary]]:
        if not rows or not summaries:
            return list(rows), list(summaries)

        count = min(len(rows), len(summaries))
        paired_by_id = {}
        for row, summary in zip(rows[:count], summaries[:count], strict=False):
            paired_by_id[summary.id] = (row, summary)
        paired = list(paired_by_id.values())
        has_pending = any(row.get("__prepayment__") for row, _ in paired)
        paired.sort(
            key=lambda pair: ((2 if pair[1].status_code == _DRAFT_STATUS else 1 if pair[0].get("__prepayment__") else 0) if has_pending else 0, self._summary_actuality_key(pair[1])),
            reverse=True,
        )

        sorted_rows = [row for row, _summary in paired]
        sorted_summaries = [summary for _row, summary in paired]

        if len(summaries) > count:
            sorted_summaries.extend(summaries[count:])
            sorted_rows.extend(summary.as_table_row() for summary in summaries[count:])
        elif len(rows) > count:
            sorted_rows.extend(rows[count:])

        return sorted_rows, sorted_summaries

    def _summary_actuality_key(self, summary: InvoiceSummary) -> tuple[float, int]:
        raw_date = str(summary.invoice_date or "").strip()
        timestamp = 0.0
        if raw_date:
            normalized = raw_date.replace("Z", "+00:00")
            try:
                timestamp = datetime.fromisoformat(normalized).timestamp()
            except ValueError:
                timestamp = 0.0
        id_rank = int(summary.id) if str(summary.id).isdigit() else -1
        return (timestamp, id_rank)

    def _schedule_open_overview_refresh(self) -> None:
        def run_refresh() -> None:
            if not self.isVisible():
                return
            try:
                self._refresh_open_invoice_overview()
            except Exception:  # noqa: BLE001 - a best-effort overview must not abort the Qt event loop.
                logger.exception("Open-invoice overview refresh failed; keeping the invoice list usable")

        QTimer.singleShot(0, run_refresh)

    def _schedule_post_load_prefetch(self, status_filter: int | None, summaries: list[InvoiceSummary]) -> None:
        self._post_load_prefetch_seq += 1
        seq = self._post_load_prefetch_seq
        snapshot = list(summaries)

        def run_prefetch() -> None:
            if seq != self._post_load_prefetch_seq:
                return
            if not self.isVisible() or self._search_active:
                return
            if self._worker is not None and self._worker.isRunning():
                return
            self._warm_wix_context_for_summaries(snapshot)
            self._background_jobs.submit_callable(
                queue="network-background",
                priority=_PRIORITY_WIX_WARMUP + 5,
                key="sendungen-summary-prefetch",
                fn=self._prefetch_sendungen_summaries,
                owner=self,
                replace="coalesce_pending",
                can_start=lambda: not self._shutting_down and self.isVisible(),
            )
            if status_filter != _OPEN_STATUS:
                self._restart_hint_prefetch()

        # Delay side-jobs slightly so navigation/interaction stays snappy
        # right after a fresh table update.
        QTimer.singleShot(2500, run_prefetch)

    def _prefetch_sendungen_summaries(self, token: CancelToken) -> None:
        token.raise_if_cancelled()
        service: OffeneSendungenService = self._container.resolve(OffeneSendungenService)
        service.prefetch_open_case_details(limit=2, check_cancelled=token.raise_if_cancelled)

    def _submit_side_job(
        self,
        *,
        coalesce_key: str,
        priority: int,
        start_fn: Callable[[], BackgroundWorker | None],
        can_start: Callable[[], bool] | None = None,
    ) -> None:
        self._background_jobs.submit(
            queue=_SIDE_JOB_QUEUE,
            priority=priority,
            coalesce_key=coalesce_key,
            start_fn=start_fn,
            can_start=can_start,
        )

    def _update_load_more_button(self) -> None:
        if self._search_active or self._worker is not None:
            self._btn_more.setEnabled(False)
            return
        if self._active_load_status == _DRAFT_STATUS:
            if self._draft_has_more:
                self._btn_more.setText("Weitere Rechnungen laden")
                self._btn_more.setToolTip(f"Naechste bis zu {_PAGE_SIZE} Entwuerfe anhaengen")
                self._btn_more.setEnabled(True)
            elif not self._open_loaded:
                self._btn_more.setText("Weitere Rechnungen laden")
                self._btn_more.setToolTip("Neueste Rechnungen laden")
                self._btn_more.setEnabled(True)
            else:
                self._btn_more.setText("Keine weiteren")
                self._btn_more.setToolTip("Keine weiteren Rechnungen in dieser Ansicht")
                self._btn_more.setEnabled(False)
            return
        if self._open_has_more or not self._open_loaded:
            self._btn_more.setText("Weitere Rechnungen laden")
            self._btn_more.setToolTip(f"Naechste bis zu {_PAGE_SIZE} neueste Rechnungen anhaengen")
            self._btn_more.setEnabled(True)
        else:
            self._btn_more.setText("Keine weiteren")
            self._btn_more.setToolTip("Keine weiteren neueren Rechnungen")
            self._btn_more.setEnabled(False)

    def _apply_table_column_layout(self) -> None:
        if self._table_layout_initialized:
            return
        header = self._table.horizontalHeader()
        header.setStretchLastSection(False)
        for idx in range(len(_TABLE_COLUMNS)):
            header.setSectionResizeMode(idx, QHeaderView.ResizeMode.Interactive)
        # Keep layout deterministic and cheap; ResizeToContents on large batches
        # can stall the UI thread for seconds.
        header.setMinimumSectionSize(44)
        for column, width in enumerate((99, 62, 76, 76, 48, 90, 190, 80, 138, 51)):
            self._table.setColumnWidth(column, width)
        self._update_customer_column_width()

    def _update_customer_column_width(self) -> None:
        """Keep customer names readable in compact master/detail windows."""
        header = self._table.horizontalHeader()
        customer_col = _TABLE_COLUMNS.index("Kunde")
        other_width = sum(
            header.sectionSize(col) for col in range(header.count())
            if col != customer_col and not header.isSectionHidden(col)
        )
        available = self._table.viewport().width() - other_width
        minimum = 128
        mode = (QHeaderView.ResizeMode.Stretch if available >= minimum
                else QHeaderView.ResizeMode.Interactive)
        if header.sectionResizeMode(customer_col) != mode:
            header.setSectionResizeMode(customer_col, mode)
        if mode == QHeaderView.ResizeMode.Interactive and header.sectionSize(customer_col) < minimum:
            header.resizeSection(customer_col, minimum)

    def _refresh_mollie_alert_count(self) -> None:
        if self._shutting_down:
            return
        self._background_jobs.submit(
            queue="badge-refresh",
            priority=20,
            coalesce_key="rechnungen-mollie-badges",
            start_fn=self._create_mollie_badge_worker,
            can_start=lambda: self._mollie_badge_worker is None or not self._mollie_badge_worker.isRunning(),
        )

    def _create_mollie_badge_worker(self) -> BackgroundWorker | None:
        if self._mollie_badge_worker is not None and self._mollie_badge_worker.isRunning():
            return None

        def job() -> dict[str, int]:
            worker.raise_if_cancelled()
            service: DailyBusinessService = self._container.resolve(DailyBusinessService)
            counts = service.load_counts(open_invoice_count=0)
            worker.raise_if_cancelled()
            sendungen_service: OffeneSendungenService = self._container.resolve(OffeneSendungenService)
            sendungen_service.refresh_count_from_graph_silent()
            shipment_counts = sendungen_service.shipment_alert_counts()
            worker.raise_if_cancelled()
            drucke_service: OffeneDruckeService = self._container.resolve(OffeneDruckeService)
            drucke_count = drucke_service.refresh_count_from_graph_silent()
            worker.raise_if_cancelled()
            digital_licenses: DigitalLicenseService = self._container.resolve(DigitalLicenseService)
            return {
                "mollie": max(0, int(counts.get("mollie", 0))),
                **shipment_counts,
                "drucke": max(0, int(drucke_count)),
                "digital_licenses": max(0, int(digital_licenses.open_count(limit=30, use_cache=True))),
            }

        worker = BackgroundWorker(job)
        self._mollie_badge_worker = worker
        self._mollie_badge_worker.signals.result.connect(self._on_mollie_badge_result)
        self._mollie_badge_worker.signals.finished.connect(lambda: setattr(self, "_mollie_badge_worker", None))
        return self._mollie_badge_worker

    def _on_mollie_badge_result(self, result: object) -> None:
        if self._shutting_down:
            return
        if isinstance(result, dict):
            mollie = max(0, int(result.get("mollie") or 0))
            sendungen = max(0, int(result.get("sendungen") or 0))
            drucke = max(0, int(result.get("drucke") or 0))
            digital_licenses = max(0, int(result.get("digital_licenses") or 0))
        else:
            mollie = max(0, int(result)) if isinstance(result, int) else 0
            sendungen = 0
            drucke = 0
            digital_licenses = 0
        self.update_mollie_alert_count(mollie)
        self.update_sendungen_alert_count(sendungen)
        for key, label, button in (
            ("wrong_delivery", "Falschlieferung", self._btn_wrong_alert),
            ("lieferkorrektur_due", "Nachlieferung", self._btn_redelivery_alert),
        ):
            count = int(result.get(key) or 0) if isinstance(result, dict) else 0
            button.setText(f"{label} ({count})")
            button.setVisible(count > 0)
        self.update_drucke_alert_count(drucke)
        self.update_digital_licenses_alert_count(digital_licenses)

    def update_mollie_alert_count(self, count: int) -> None:
        self._mollie_alert_count = max(0, int(count))
        if self._mollie_alert_count > 0:
            self._btn_mollie_alert.setText(f"Mollie ({self._mollie_alert_count})")
            self._btn_mollie_alert.show()
            return
        self._btn_mollie_alert.hide()

    def update_sendungen_alert_count(self, count: int) -> None:
        self._sendungen_alert_count = max(0, int(count))
        if self._sendungen_alert_count > 0:
            self._btn_sendungen_alert.setText(f"Lieferung ({self._sendungen_alert_count})")
            self._btn_sendungen_alert.show()
            return
        self._btn_sendungen_alert.hide()

    def update_drucke_alert_count(self, count: int) -> None:
        self._drucke_alert_count = max(0, int(count))
        if self._drucke_alert_count > 0:
            self._btn_drucke_alert.setText(f"Drucke ({self._drucke_alert_count})")
            self._btn_drucke_alert.show()
            return
        self._btn_drucke_alert.hide()

    def update_digital_licenses_alert_count(self, count: int) -> None:
        self._digital_licenses_alert_count = max(0, int(count))
        if self._digital_licenses_alert_count > 0:
            self._btn_digital_licenses_alert.setText(
                f"Digital ({self._digital_licenses_alert_count})"
            )
            self._btn_digital_licenses_alert.show()
            return
        self._btn_digital_licenses_alert.hide()

    def _on_mollie_alert_clicked(self) -> None:
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.navigate_to_module.emit(ModuleKey.MOLLIE.value)

    def _on_sendungen_alert_clicked(self) -> None:
        self.open_sendungen_dialog(kind="delivery")

    def _on_drucke_alert_clicked(self) -> None:
        dlg = OffeneDruckeDialog(self._container, self)
        dlg.exec()
        self.update_drucke_alert_count(dlg.open_count())

    def _on_digital_licenses_alert_clicked(self) -> None:
        dlg = DigitalLicensesDialog(self._container, self)
        dlg.exec()
        self.update_digital_licenses_alert_count(dlg.open_count())

    def _refresh_inventory_alert_count(self) -> None:
        if self._shutting_down:
            return
        if self._inventory_alert_worker is not None and self._inventory_alert_worker.isRunning():
            return

        def job() -> int:
            service = self._container.resolve(InventoryV2Service)
            return service.count_open_alerts()

        worker = BackgroundWorker(job)
        self._inventory_alert_worker = worker
        worker.signals.result.connect(self._on_inventory_alert_count)
        worker.signals.error.connect(self._on_inventory_alert_error)
        worker.signals.finished.connect(self._on_inventory_alert_finished)
        worker.start()

    def _on_inventory_alert_count(self, payload: object) -> None:
        if self._shutting_down:
            return
        if not isinstance(payload, int):
            return
        count = payload
        self._btn_inventory_alert.setToolTip("Aktuelle Lageralarme anzeigen")
        if count:
            self._btn_inventory_alert.setText(f"Lageralarme ({count})")
            self._btn_inventory_alert.show()
        else:
            self._btn_inventory_alert.hide()

    def _on_inventory_alert_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        logger.warning("Inventory alert count could not be loaded: %s", exc)
        self._btn_inventory_alert.setText("Lageralarme (?)")
        self._btn_inventory_alert.setToolTip(f"Lageralarme konnten nicht geladen werden: {exc}")
        self._btn_inventory_alert.show()

    def _on_inventory_alert_finished(self) -> None:
        self._inventory_alert_worker = None

    def _on_inventory_alert_clicked(self) -> None:
        try:
            dlg = InventoryAlertsDialog(self._container, self)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Lageralarme", str(exc))
            return
        dlg.alerts_changed.connect(self._refresh_inventory_alert_count)
        dlg.exec()
        self._refresh_inventory_alert_count()

    def _on_special_order_clicked(self) -> None:
        dlg = SpecialOrderDialog(self._container, self)
        dlg.exec()

    def _selected_summary(self) -> InvoiceSummary | None:
        row = self._table.selected_source_row()
        if row is None or row < 0 or row >= len(self._summaries):
            return None
        return self._summaries[row]

    def selected_summaries(self) -> list[InvoiceSummary]:
        """Return selected invoice summaries in source-model order."""
        selected: list[InvoiceSummary] = []
        for row in self._table.selected_source_rows():
            if 0 <= row < len(self._summaries):
                selected.append(self._summaries[row])
        return selected

    def _require_selected_invoice(self) -> InvoiceSummary | None:
        summary = self._selected_summary()
        if summary is not None:
            return summary
        QMessageBox.information(
            self,
            "Aktion",
            "Bitte zuerst eine Rechnung in der Liste auswählen.",
        )
        return None

    def _invoice_search_suggestions(self, query: str) -> list[str]:
        q = query.lower().strip()
        if len(q) < 2:
            return []
        exact: list[str] = []
        starts: list[str] = []
        contains: list[str] = []
        for row in self._search_index:
            inv = row.get("inv", "")
            customer = row.get("customer", "")
            order_nr = row.get("order", "")
            label = row.get("label", "")

            if inv == q or customer == q or order_nr == q:
                exact.append(label)
                continue
            if inv.startswith(q) or customer.startswith(q) or order_nr.startswith(q):
                starts.append(label)
                continue
            if q in inv or q in customer or q in order_nr:
                contains.append(label)

        out: list[str] = []
        for bucket in (exact, starts, contains):
            for item in bucket:
                if item not in out:
                    out.append(item)
                if len(out) >= 12:
                    return out
        return out

    def _rebuild_search_index(self) -> None:
        self._search_index = []
        for summary in self._summaries:
            inv = str(summary.invoice_number or "").strip().lower()
            customer = str(summary.contact_name or "").strip().lower()
            order_ref = str(summary.order_reference or "").strip().lower()
            numeric_order = "".join(ch for ch in order_ref if ch.isdigit())
            order_search = numeric_order if numeric_order else order_ref
            label = f"{summary.invoice_number or '—'} - {summary.contact_name or '—'}"
            self._search_index.append(
                {
                    "inv": inv,
                    "customer": customer,
                    "order": order_search,
                    "label": label,
                }
            )

    def _on_load_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        logger.error("Invoice load failed: %s", exc)
        self._pending_auto_open_load = False
        if self._append_mode:
            self._container.resolve(AppSignals).status_message.emit(
                f"Weitere Rechnungen konnten nicht geladen werden: {exc}",
                10000,
            )
            self._append_mode = False
            return
        QMessageBox.warning(
            self,
            "Fehler",
            f"Rechnungen konnten nicht geladen werden:\n\n{exc}",
        )
        self._append_mode = False

    def _on_load_finished(self) -> None:
        self._worker = None
        if self._shutting_down:
            return
        self._overlay.hide()
        if self._pending_reload_preserve_print_tab is not None:
            preserve = self._pending_reload_preserve_print_tab
            self._pending_reload_preserve_print_tab = None
            self._reload_first_page(preserve_print_tab=preserve)
            return
        self._update_load_more_button()
        self._start_pending_open_load()

    def _start_pending_open_load(self) -> None:
        if self._pending_auto_open_load and self.isVisible() and self._worker is None:
            self._pending_auto_open_load = False
            self._active_load_status = _OPEN_STATUS
            self._append_mode = True
            logger.info("Rechnungen auto-open-load starting after draft worker finished")
            self._start_load(limit=_OPEN_AUTO_LOAD_LIMIT)

    def _show_loaded_invoice_list(self) -> None:
        self._summaries = list(self._loaded_summaries)
        self._table.set_data(self._loaded_rows)
        self._rebuild_search_index()
        self._search.refresh_suggestions()
        self._refresh_detail_for_selection()

    def _restore_loaded_invoice_list(self) -> None:
        self._show_loaded_invoice_list()
        self._update_load_more_button()
        message = f"{len(self._loaded_summaries)} Rechnungen angezeigt"
        if self._worker is None and self._btn_more.isEnabled():
            message += " · Weitere Rechnungen laden"
        signals = self._container.resolve(AppSignals)
        signals.status_message.emit(message, 5000)

    def _on_search_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        if not isinstance(payload, tuple) or len(payload) != 5:
            return
        rows_obj, summaries_obj, searched_days_obj, query_obj, seq_obj = payload
        if int(seq_obj) != self._search_seq or query_obj != self._search.text().strip():
            return
        rows = [row for row in rows_obj if isinstance(row, dict)] if isinstance(rows_obj, list) else []
        summaries = [summary for summary in summaries_obj if isinstance(summary, InvoiceSummary)] if isinstance(summaries_obj, list) else []
        searched_days = max(100, int(searched_days_obj or 100))
        query = str(query_obj or "").strip()
        self._prepare_rows_for_hint_prefetch(rows, summaries)
        self._summaries = summaries
        self._table.set_data(rows)
        self._btn_more.setEnabled(False)
        self._rebuild_search_index()
        self._search.refresh_suggestions()
        if len(summaries) == 1:
            self._table.select_source_row(0)
        else:
            self._refresh_detail_for_selection()
        self._restart_hint_prefetch()
        signals: AppSignals = self._container.resolve(AppSignals)
        if summaries:
            self._search_banner.show_result(
                f"Suchergebnisse für „{query}“: {len(summaries)} Treffer "
                f"(letzte {searched_days} Tage) – nicht die komplette Rechnungsliste"
            )
            signals.status_message.emit(
                f"{len(summaries)} Treffer für '{query}' in den letzten {searched_days} Tagen",
                5000,
            )
        else:
            self._search_banner.show_result(
                f"Keine Treffer für „{query}“ (Suche über {searched_days} Tage)"
            )
            signals.status_message.emit(
                f"Keine Treffer für '{query}' nach Suche über {searched_days} Tage",
                5000,
            )

    def _on_search_error(self, exc: Exception, query: str = "", seq: int | None = None) -> None:
        if self._shutting_down or (
            seq is not None and (seq != self._search_seq or query != self._search.text().strip())
        ):
            return
        logger.error("Invoice search failed: %s", exc)
        self._search_banner.show_result("Suche fehlgeschlagen")
        QMessageBox.warning(
            self,
            "Suche",
            f"Rechnungssuche fehlgeschlagen:\n\n{exc}",
        )

    def _refresh_open_invoice_overview(self) -> None:
        open_rows = [s for s in self._summaries if s.status_code == 100]
        # A search filters the invoice table, not AKTUELL's whole-workload
        # inventory. Keep a complete overview independent of that search.
        if self._search_active and self._open_overview_complete and self._open_overview_all_rows:
            return
        overview = overview_from_visible_summaries(
            open_rows,
            digital_cache=self._wix_digital_cache,
            # Both the persistent Wix cache and persisted SKU flags can read
            # SQLite/SettingKV. Resolve them in the background overview worker.
            wix_client=None,
            include_print_products=False,
        )

        if overview.total == 0 and not self._search_active:
            self._open_overview_seq += 1
            self._pending_open_overview_rows = []
            self._open_overview_all_rows = []
            self._apply_open_invoice_overview(overview)
            self._open_physical.setText("0")
            self._open_digital.setText("0")
            self._open_overview_key = ""
            self._open_overview_visible_key = ""
            self._open_overview_cached_physical = 0
            self._open_overview_cached_digital = 0
            self._open_overview_cached_note = 0
            self._open_overview_cached_plc = 0
            self._open_overview_complete = True
            self._open_overview_products_text = ""
            self._open_overview_products = []
            self._open_overview_buyer_notes = []
            self._open_overview_unreleased = []
            return

        if (
            overview.key
            and overview.key == self._open_overview_visible_key
            and self._open_overview_complete
        ):
            for key, value in overview.cache_updates.items():
                self._wix_digital_cache[str(key)] = bool(value)
            self._open_total.setText(str(len(self._open_overview_all_rows)))
            self._open_with_ref.setText(str(sum(bool(row.order_reference.strip()) for row in self._open_overview_all_rows)))
            self._open_physical.setText(str(self._open_overview_cached_physical))
            self._open_digital.setText(str(self._open_overview_cached_digital))
            self._open_plc.setText(str(self._open_overview_cached_plc))
            self._open_note.setText(str(self._open_overview_cached_note))
            if self._open_overview_products or self._open_overview_unreleased or self._print_products_last_run:
                cached_overview = OpenInvoiceOverview(
                    key=self._open_overview_key,
                    total=overview.total,
                    with_ref=overview.with_ref,
                    physical=self._open_overview_cached_physical,
                    digital=self._open_overview_cached_digital,
                    unknown=0,
                    with_note=self._open_overview_cached_note,
                    plc=self._open_overview_cached_plc,
                    complete=True,
                    print_products=list(self._open_overview_products),
                    buyer_notes=list(self._open_overview_buyer_notes),
                    unreleased_assignments=list(self._open_overview_unreleased),
                )
                self._render_open_print_products(self._print_product_display_overview(cached_overview))
                self._render_buyer_notes(cached_overview)
                self._render_unreleased_assignments(cached_overview)
            return

        # Keep the key for the currently visible invoice page separate from the
        # full cross-page result produced by the background worker.  This lets a
        # later table reload start a new full scan when the visible page changes.
        self._open_overview_visible_key = overview.key
        self._open_overview_all_rows = list(open_rows)
        self._apply_open_invoice_overview(overview)
        self._open_overview_products_text = "Print-Produkte werden ermittelt..."
        self._start_open_invoice_overview(open_rows)

    def _start_open_invoice_overview(
        self,
        open_rows: list[InvoiceSummary],
    ) -> None:
        key = open_invoice_overview_key(open_rows)
        if self._open_overview_visible_key and key != self._open_overview_visible_key:
            return
        self._open_overview_visible_key = key
        unknown_rows = [
            summary
            for summary in open_rows
            if str(summary.order_reference or "").strip()
            and str(summary.order_reference or "").strip() not in self._wix_digital_cache
        ]
        self._open_overview_seq += 1
        self._open_overview_all_rows = list(open_rows)
        self._open_overview_base = overview_from_visible_summaries(
            open_rows,
            digital_cache=self._wix_digital_cache,
            # Wix cache and SKU flags are resolved by the background worker.
            include_print_products=False,
        )
        self._open_overview_batch_results = []
        self._pending_open_overview_rows = [
            *unknown_rows,
        ]
        self._submit_side_job(
            coalesce_key="open-overview",
            priority=_PRIORITY_OPEN_OVERVIEW,
            start_fn=self._create_open_overview_worker,
            can_start=self._can_run_open_overview_job,
        )

    def _can_run_open_overview_job(self) -> bool:
        if self._open_overview_worker is not None and self._open_overview_worker.isRunning():
            return False
        if self._wix_context_worker is not None and self._wix_context_worker.isRunning():
            return False
        return True

    def _create_open_overview_worker(self) -> BackgroundWorker | None:
        seq = self._open_overview_seq
        snapshot = list(self._pending_open_overview_rows[:_OPEN_OVERVIEW_BATCH_SIZE])
        del self._pending_open_overview_rows[:_OPEN_OVERVIEW_BATCH_SIZE]
        loaded_rows = list(self._open_overview_all_rows)
        is_final_batch = not self._pending_open_overview_rows
        digital_cache = dict(self._wix_digital_cache)
        logger.debug(
            "Rechnungen phase=open-overview batch rows=%s remaining=%s",
            len(snapshot),
            len(self._pending_open_overview_rows),
        )

        def job() -> dict[str, object]:
            worker.raise_if_cancelled()
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            wix_client: WixOrdersClient = self._container.resolve(WixOrdersClient)
            batch = resolve_open_invoice_overview(
                snapshot,
                seq=seq,
                invoice_service=service,
                wix_client=wix_client,
                digital_cache=digital_cache,
                sku_filter=service.is_flagged_sku,
                check_cancelled=worker.raise_if_cancelled,
            )
            payload: dict[str, object] = {"batch": batch}
            if is_final_batch:
                worker.raise_if_cancelled()
                all_rows = loaded_rows
                pagination_complete = True
                try:
                    fetched_rows = service.load_all_open_invoice_summaries(
                        limit_per_page=100,
                        max_pages=100,
                        check_cancelled=worker.raise_if_cancelled,
                    )
                    by_id = {
                        str(summary.id or "").strip(): summary
                        for summary in fetched_rows
                        if str(summary.id or "").strip()
                    }
                    all_rows = list(by_id.values())
                except Exception:  # noqa: BLE001 - retain the visible-page fallback.
                    pagination_complete = False
                    worker.raise_if_cancelled()
                    logger.exception(
                        "Rechnungen open-overview full sevDesk pagination failed; "
                        "using currently loaded rows"
                    )
                worker.raise_if_cancelled()
                final = resolve_open_invoice_overview(
                    all_rows,
                    seq=seq,
                    invoice_service=service,
                    wix_client=wix_client,
                    digital_cache=digital_cache,
                    sku_filter=service.is_flagged_sku,
                    check_cancelled=worker.raise_if_cancelled,
                )
                payload["final"] = replace(final, complete=final.complete and pagination_complete)
                payload["all_rows"] = all_rows
            return payload

        worker = BackgroundWorker(job)
        self._open_overview_worker = worker
        self._open_overview_worker.signals.result.connect(self._on_open_overview_result)
        self._open_overview_worker.signals.error.connect(self._on_open_overview_error)
        self._open_overview_worker.signals.finished.connect(self._on_open_overview_finished)
        return self._open_overview_worker

    def _on_open_overview_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        batch = overview_payload_from_object(data.get("batch"))
        if batch is None:
            return
        if batch.seq != self._open_overview_seq:
            return
        self._open_overview_batch_results.append(batch)
        final = overview_payload_from_object(data.get("final"))
        all_rows = data.get("all_rows")
        if final is not None and isinstance(all_rows, list):
            self._open_overview_all_rows = [row for row in all_rows if isinstance(row, InvoiceSummary)]
        overview = final or self._merge_open_overview_batches()
        if overview is None:
            return
        logger.debug(
            "Rechnungen phase=open-overview result total=%s physical=%s digital=%s unknown=%s",
            overview.total,
            overview.physical,
            overview.digital,
            overview.unknown,
        )
        self._apply_open_invoice_overview(overview)

    def _merge_open_overview_batches(self) -> OpenInvoiceOverview | None:
        base = self._open_overview_base
        if base is None:
            return None
        physical = base.physical + sum(result.physical for result in self._open_overview_batch_results)
        digital = base.digital + sum(result.digital for result in self._open_overview_batch_results)
        unknown = len(self._pending_open_overview_rows) + sum(
            result.unknown for result in self._open_overview_batch_results
        )
        products: dict[tuple[str, str, str, str], int] = {}
        for row in [*base.print_products, *(item for result in self._open_overview_batch_results for item in result.print_products)]:
            key = (row.sku, row.title, row.description, row.category_label)
            products[key] = products.get(key, 0) + row.quantity
        print_products = sorted(
            (
                PrintProductAggregate(
                    sku=sku,
                    title=title,
                    description=description,
                    category_label=category_label,
                    quantity=quantity,
                )
                for (sku, title, description, category_label), quantity in products.items()
            ),
            key=lambda row: (row.title.casefold(), row.description.casefold(), row.category_label.casefold(), row.sku),
        )
        updates = dict(base.cache_updates)
        for result in self._open_overview_batch_results:
            updates.update(result.cache_updates)
        unreleased: dict[tuple[str, str, str], UnreleasedAssignment] = {}
        for assignment in [
            *base.unreleased_assignments,
            *(item for result in self._open_overview_batch_results for item in result.unreleased_assignments),
        ]:
            assignment_key = (
                assignment.title.casefold(),
                assignment.shipping_name.casefold(),
                assignment.order_reference.casefold(),
            )
            unreleased[assignment_key] = assignment
        return OpenInvoiceOverview(
            key=base.key,
            total=base.total,
            with_ref=base.with_ref,
            physical=physical,
            digital=digital,
            unknown=unknown,
            with_note=base.with_note,
            plc=base.plc,
            complete=unknown == 0,
            cache_updates=updates,
            print_products=print_products,
            unreleased_assignments=sorted(
                unreleased.values(),
                key=lambda row: (
                    row.shipping_name.casefold(),
                    row.title.casefold(),
                    row.order_reference.casefold(),
                ),
            ),
            seq=self._open_overview_seq,
        )

    def _on_open_overview_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        logger.warning("Open-overview digital classification failed: %s", exc)
        with_ref = int(self._open_with_ref.text() or "0") if self._open_with_ref.text().isdigit() else 0
        self._open_overview_cached_physical = 0
        self._open_overview_cached_digital = 0
        self._open_overview_complete = False
        suffix = "+" if with_ref else ""
        self._open_physical.setText(f"0{suffix}")
        self._open_digital.setText(f"0{suffix}")

    def _on_open_overview_finished(self) -> None:
        self._open_overview_worker = None
        if self._shutting_down:
            return
        if self._pending_open_overview_rows:
            self._submit_side_job(
                coalesce_key="open-overview",
                priority=_PRIORITY_OPEN_OVERVIEW,
                start_fn=self._create_open_overview_worker,
                can_start=self._can_run_open_overview_job,
            )

    def _plan_open_print_overview(self, overview: OpenInvoiceOverview) -> OpenInvoiceOverview:
        stock_by_sku: dict[str, int] = {}
        article_kind_by_sku: dict[str, str] = {}
        for item in overview.print_products:
            block = self._piece_block_from_open_product(item)
            sku = str(item.sku or "").strip().upper()
            if not sku or block.product is None:
                continue
            article_kind_by_sku[sku] = str(block.product.article_kind or "external_print").strip().lower()
            if block.stock_status is not None:
                stock_by_sku[sku] = int(block.stock_status.on_hand)
        planned = plan_open_print_products(
            list(overview.print_products),
            stock_by_sku=stock_by_sku,
            article_kind_by_sku=article_kind_by_sku,
        )
        # Product-Hub stock is currently informational.  Keep the calculated
        # allocation on each row, but never let it reduce the editable and
        # printable open order quantity.
        informational = [
            replace(
                item,
                quantity=max(
                    0,
                    int(
                        item.ordered_quantity
                        if item.ordered_quantity is not None
                        else item.quantity or 0
                    ),
                ),
            )
            for item in planned
        ]
        return replace(overview, print_products=informational)

    def _apply_open_invoice_overview(self, overview: OpenInvoiceOverview) -> None:
        self._ensure_open_product_preparation(overview)
        overview = self._plan_open_print_overview(overview)
        for key, value in overview.cache_updates.items():
            self._wix_digital_cache[str(key)] = bool(value)
        self._open_total.setText(str(max(0, overview.total)))
        self._open_with_ref.setText(str(max(0, overview.with_ref)))
        self._open_physical.setText(f"{max(0, overview.physical)}{overview.suffix}")
        self._open_digital.setText(f"{max(0, overview.digital)}{overview.suffix}")
        self._open_note.setText(str(max(0, overview.with_note)))
        self._open_plc.setText(str(max(0, overview.plc)))
        self._open_overview_key = overview.key
        self._open_overview_cached_physical = max(0, overview.physical)
        self._open_overview_cached_digital = max(0, overview.digital)
        self._open_overview_cached_note = max(0, overview.with_note)
        self._open_overview_cached_plc = max(0, overview.plc)
        self._open_overview_complete = overview.complete
        self._open_overview_products_text = self._format_open_print_products(overview)
        self._open_overview_products = list(overview.print_products)
        self._open_overview_buyer_notes = list(overview.buyer_notes)
        self._open_overview_unreleased = list(overview.unreleased_assignments)
        self._merge_session_print_products(overview.print_products)
        self._merge_session_buyer_notes(overview.buyer_notes)
        self._merge_session_unreleased(overview.unreleased_assignments)
        self._render_open_print_products(self._print_product_display_overview(overview))
        self._render_run_customers()
        self._render_buyer_notes(overview)
        self._render_unreleased_assignments(overview)

    def _open_product_preparation_key(
        self, overview: OpenInvoiceOverview
    ) -> tuple[object, ...]:
        return (
            overview.key,
            self._active_print_history_index,
            tuple(self._open_product_check_key(item) for item in overview.print_products),
        )

    def _ensure_open_product_preparation(self, overview: OpenInvoiceOverview) -> None:
        target = self._open_product_preparation_key(overview)
        self._open_product_current_overview = overview
        if target == self._open_product_prepared_target or target == self._open_product_preparation_target:
            return
        worker = self._open_product_preparation_worker
        if worker is not None and worker.isRunning():
            self._open_product_preparation_seq += 1
            self._open_product_preparation_target = target
            self._open_product_preparation_pending = overview
            return
        self._open_product_preparation_seq += 1
        seq = self._open_product_preparation_seq
        self._open_product_preparation_target = target
        items = list(overview.print_products)

        def job() -> tuple[int, tuple[object, ...], dict[tuple[str, str, str], PieceBlock], dict[tuple[str, str, str], bool]]:
            blocks = self._resolve_piece_blocks_from_open_products(items)
            ready: dict[tuple[str, str, str], bool] = {}
            for item in items:
                key = self._open_product_check_key(item)
                ready[key] = self._resolve_open_print_product_ready(item)
            return seq, target, blocks, ready

        worker = BackgroundWorker(job)
        self._open_product_preparation_worker = worker
        worker.signals.result.connect(self._on_open_product_preparation_result)
        worker.signals.error.connect(
            lambda exc, worker_seq=seq, worker_target=target: self._on_open_product_preparation_error(
                exc, worker_seq, worker_target
            )
        )
        worker.signals.finished.connect(self._on_open_product_preparation_finished)
        worker.start()

    def _on_open_product_preparation_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        if not isinstance(payload, tuple) or len(payload) != 4:
            return
        seq, target, blocks, ready = payload
        if seq != self._open_product_preparation_seq or target != self._open_product_preparation_target:
            return
        if isinstance(blocks, dict) and isinstance(ready, dict):
            self._open_product_prepared_blocks = blocks
            self._open_product_ready_cache = ready
            self._open_product_prepared_target = target
            overview = self._open_product_current_overview
            if overview is not None and self._open_product_preparation_key(overview) == target:
                self._render_open_print_products(self._print_product_display_overview(overview))

    def _on_open_product_preparation_error(
        self, exc: Exception, seq: int, target: tuple[object, ...]
    ) -> None:
        if self._shutting_down:
            return
        logger.warning("Open print product preparation failed: %s", exc)
        if seq != self._open_product_preparation_seq or target != self._open_product_preparation_target:
            return
        overview = self._open_product_current_overview
        if target is not None and overview is not None:
            self._open_product_prepared_target = target
            self._open_product_prepared_blocks = {}
            self._open_product_ready_cache = {}
            self._render_open_print_products(self._print_product_display_overview(overview))

    def _on_open_product_preparation_finished(self) -> None:
        self._open_product_preparation_worker = None
        if self._shutting_down:
            return
        pending = self._open_product_preparation_pending
        self._open_product_preparation_pending = None
        if pending is not None:
            self._ensure_open_product_preparation(pending)

    def mark_print_products_last_run(
        self,
        *,
        processed: int = 0,
        failures: int = 0,
        blocked_mail_claims: int = 0,
        deferred_outputs: int = 0,
        selected_only: bool = False,
        mode_label: str = "START",
        invoice_print_ids: list[str] | None = None,
        label_print_ids: list[str] | None = None,
        run_overview: object = None,
        run_summaries: object = None,
        customer_names: dict[str, str] | None = None,
        shipping_dates: dict[str, str] | None = None,
    ) -> None:
        """Freeze, rotate and persist the PRINT/UNRELEASED dashboard after START."""
        exact_run = isinstance(run_summaries, list)
        overview = run_overview if isinstance(run_overview, OpenInvoiceOverview) else None
        summaries = (
            [row for row in run_summaries if isinstance(row, InvoiceSummary)]
            if isinstance(run_summaries, list) else []
        )
        customers = [
            {
                "invoice_id": str(row.id),
                "date": row.formatted_date_short,
                "name": (
                    (customer_names or {}).get(str(row.id), "")
                    if not missing_customer_name((customer_names or {}).get(str(row.id)))
                    else row.contact_name or "—"
                ),
                "gross": row.formatted_brutto,
                "planned_date": (shipping_dates or {}).get(str(row.id), ""),
                "shipped_date": "",
            }
            for row in dict((str(row.id), row) for row in summaries).values()
        ]
        if shipping_dates:
            self._shipping_dates_revision += 1
        for invoice_id, planned in (shipping_dates or {}).items():
            self._shipping_dates_cache.setdefault(invoice_id, {})["planned_date"] = planned
        self._refresh_shipping_column()
        products = list(overview.print_products) if overview else []
        notes = list(overview.buyer_notes) if overview else []
        assignments = list(overview.unreleased_assignments) if overview else []
        snapshot = _PrintRunSnapshot(
            print_products=products if exact_run else list(self._session_print_products),
            buyer_notes=notes if exact_run else list(self._session_buyer_notes),
            unreleased_assignments=assignments if exact_run else list(self._session_unreleased),
            customers=customers,
            products_complete=not exact_run or bool(overview and overview.complete),
            saved_at=datetime.now().astimezone().isoformat(timespec="microseconds"),
            invoice_print_ids=list(dict.fromkeys(invoice_print_ids or [])),
            label_print_ids=list(dict.fromkeys(label_print_ids or [])),
            run_id=uuid4().hex,
            mode_label=mode_label,
            processed=max(0, int(processed or 0)),
            failures=max(0, int(failures or 0)),
            blocked_mail_claims=max(0, int(blocked_mail_claims or 0)),
            deferred_outputs=max(0, int(deferred_outputs or 0)),
            membership_verified=exact_run,
            selected_only=bool(selected_only),
        )
        self._print_run_history.insert(0, snapshot)
        self._print_run_history = self._print_run_history[:START_HISTORY_LIMIT]
        self._last_run_print_products = list(snapshot.print_products)
        self._last_run_buyer_notes = list(snapshot.buyer_notes)
        self._last_run_unreleased = list(snapshot.unreleased_assignments)
        self._active_print_history_index = 0
        self._print_products_last_run = True
        self._rebuild_print_product_tabs(select_history=True)
        self._render_active_print_tab()
        self._persist_print_run_history()

    def _print_tab_label(self, index: int) -> str:
        if index == 0:
            return "AKTUELL"
        if index == 1:
            return "LAST RUN"
        return f"RUN −{index}"

    def _print_tab_tooltip(self, index: int) -> str:
        if index == 0:
            return "Aktuelle Rechnungsentwürfe (alle Seiten)"
        if index > len(self._print_run_history):
            return "Für diesen Platz ist noch kein START-Lauf gespeichert."
        snapshot = self._print_run_history[index - 1]
        scope = "SELECTED" if snapshot.selected_only else "ALL DRAFTS"
        saved_at = snapshot.saved_at.split(".", 1)[0] if "." in snapshot.saved_at else snapshot.saved_at
        tooltip = (
            f"{saved_at} · {snapshot.mode_label} · {scope} · "
            f"{snapshot.processed} verarbeitet, {snapshot.failures} Fehler"
        )
        if snapshot.blocked_mail_claims:
            tooltip += f", {snapshot.blocked_mail_claims} ungeklärte Mails"
        if snapshot.deferred_outputs:
            tooltip += f", {snapshot.deferred_outputs} beim Lauf ohne vollständigen Druck"
        return tooltip

    def _rebuild_print_product_tabs(self, *, select_history: bool = False) -> None:
        tabs = self._print_products_tabs
        if tabs is None:
            return
        while tabs.count() <= START_HISTORY_LIMIT:
            page = QWidget()
            page.setObjectName("invoiceOverviewPage")
            layout = QVBoxLayout(page)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            self._print_product_tab_pages.append(page)
            tabs.addTab(page, "")
        for index in range(tabs.count()):
            tabs.setTabText(index, self._print_tab_label(index))
            tabs.setTabToolTip(index, self._print_tab_tooltip(index))
            tabs.setTabEnabled(index, index <= len(self._print_run_history))
        if select_history and self._print_run_history:
            tabs.setCurrentIndex(1)

    def _on_print_products_tab_changed(self, index: int) -> None:
        if not hasattr(self, "_gb_unreleased") or not hasattr(self, "_gb_buyer_notes"):
            return
        if index > len(self._print_run_history):
            if self._print_products_tabs is not None:
                self._print_products_tabs.setCurrentIndex(0)
            return
        if self._print_products_tabs is not None and 0 <= index < len(self._print_product_tab_pages):
            page = self._print_product_tab_pages[index]
            layout = page.layout()
            if layout is not None and self._gb_open_products.parentWidget() is not page:
                for panel in (
                    self._gb_open_products,
                    self._gb_run_customers,
                    self._gb_buyer_notes,
                    self._gb_unreleased,
                ):
                    panel.setParent(page)
                    layout.addWidget(panel)
        self._active_print_history_index = index - 1 if index > 0 else None
        self._print_products_last_run = self._active_print_history_index is not None
        self._render_active_print_tab()

    def _render_active_print_tab(self) -> None:
        if self._active_print_history_index is None:
            self._gb_open_products.setTitle("Druckprodukte")
            self._gb_run_customers.setTitle("Kunden · aktuell")
            self._gb_buyer_notes.setTitle("Käufernotizen")
            self._gb_unreleased.setTitle("Unreleased")
            overview = OpenInvoiceOverview(
                key=self._open_overview_key,
                total=0,
                with_ref=0,
                physical=0,
                digital=0,
                unknown=0 if self._open_overview_complete else 1,
                with_note=0,
                plc=0,
                complete=self._open_overview_complete,
                print_products=list(self._open_overview_products),
                buyer_notes=list(self._open_overview_buyer_notes),
                unreleased_assignments=list(self._open_overview_unreleased),
            )
        else:
            snapshot = self._print_run_history[self._active_print_history_index]
            title = "last run" if self._active_print_history_index == 0 else f"run −{self._active_print_history_index + 1}"
            self._gb_open_products.setTitle(f"Druckprodukte ({title})")
            self._gb_run_customers.setTitle(f"Kunden ({title})")
            self._gb_buyer_notes.setTitle(f"Käufernotizen ({title})")
            self._gb_unreleased.setTitle(f"Unreleased ({title})")
            overview = OpenInvoiceOverview(
                key=f"history-{self._active_print_history_index}",
                total=0,
                with_ref=0,
                physical=0,
                digital=0,
                unknown=0,
                with_note=0,
                plc=0,
                complete=snapshot.products_complete,
                print_products=list(snapshot.print_products),
                buyer_notes=list(snapshot.buyer_notes),
                unreleased_assignments=list(snapshot.unreleased_assignments),
            )
        self._render_open_print_products(overview)
        self._render_run_customers()
        self._render_buyer_notes(overview)
        self._render_unreleased_assignments(overview)
        self._update_print_run_output_buttons()

    def _render_run_customers(self) -> None:
        if self._active_print_history_index is None:
            customers = [
                {
                    "invoice_id": str(row.id),
                    "date": row.formatted_date_short,
                    "name": compact_customer_name(row.contact_name) or "—",
                    "gross": row.formatted_brutto,
                    "planned_date": "",
                    "shipped_date": "",
                }
                for row in self._open_overview_all_rows if row.status_code == 100
            ]
            empty = "Keine offenen Rechnungen."
        else:
            customers = self._print_run_history[self._active_print_history_index].customers
            empty = "Für diesen Lauf wurden keine Kundendaten gespeichert."
        if not customers:
            self._run_customers_text.setPlainText(empty)
            self._resize_run_customers(self._run_customers_text.document().size())
            return
        def shipping_cell(row: dict[str, str]) -> str:
            invoice_id = html.escape(row.get("invoice_id", ""), quote=True)
            record = self._shipping_dates_cache.get(row.get("invoice_id", ""), {})
            actual = str(record.get("shipped_date") or row.get("shipped_date") or "")
            candidate = str(record.get("planned_date") or row.get("planned_date") or "")
            value = actual or candidate
            if not value or not invoice_id:
                return "—"
            label = html.escape(self._short_shipping_date(value))
            date_html = f"<span style='color:{SUCCESS}'>{label}</span>" if actual else (
                f"<a href='ship:{invoice_id}' title='Dieses Datum verbindlich bestaetigen'>{label}</a>"
            )
            return (f"<a href='shipminus:{invoice_id}' title='Ein Tag zurueck'>−</a>&nbsp;"
                    f"{date_html}&nbsp;<a href='shipplus:{invoice_id}' title='Ein Tag vor'>+</a>")

        rows = "".join(
            "<tr>"
            f"<td>{html.escape(row.get('date', ''))}</td>"
            f"<td>{html.escape(compact_customer_name(row.get('name', '')))}</td>"
            f"<td>{shipping_cell(row)}</td>"
            f"<td align='right'>{html.escape(row.get('gross', ''))}</td>"
            "</tr>"
            for row in customers
        )
        self._run_customers_text.document().setDefaultStyleSheet(f"a {{ color: {ACCENT}; }}")
        self._run_customers_text.setHtml(
            "<table width='100%' cellspacing='2' cellpadding='1'>"
            "<tr><th align='left'>Rechnung</th><th align='left'>Name</th>"
            "<th align='left'>Versand</th>"
            "<th align='right'>Brutto</th></tr>"
            f"{rows}</table>"
        )
        self._resize_run_customers(self._run_customers_text.document().size())

    def _resize_run_customers(self, document_size: QSizeF) -> None:
        """Fit real rendered rows, not an estimated pixel count at one DPI."""
        browser = self._run_customers_text
        frame_and_padding = max(12, browser.height() - browser.viewport().height())
        target = min(156, max(40, math.ceil(document_size.height()) + frame_and_padding + 4))
        if target != browser.height():
            browser.setFixedHeight(target)

    @staticmethod
    def _short_shipping_date(value: str) -> str:
        try:
            return date.fromisoformat(value).strftime("%d.%m.%y")
        except ValueError:
            return value

    def _shipping_date_patch(self, invoice_id: str) -> dict[str, object]:
        record = self._shipping_dates_cache.get(invoice_id, {})
        actual = str(record.get("shipped_date") or "")
        candidate = str(record.get("planned_date") or "")
        value = actual or candidate
        return {"Versand": self._short_shipping_date(value) if value else "—",
                "__sort__Versand": value, "__align__Versand": "center",
                "__semantic__Versand": "success" if actual else "warning" if candidate else "",
                "__tooltip__Versand": ("Versanddatum bestaetigt" if actual else
                                       "Datum aus dem Run; noch zu bestaetigen" if candidate else "Kein Versanddatum erfasst")}

    def _refresh_shipping_column(self) -> None:
        rows = self._table.source_rows_data()
        for row_index, summary in enumerate(self._summaries):
            patch = self._shipping_date_patch(str(summary.id))
            if row_index < len(rows) and any(rows[row_index].get(k) != v for k, v in patch.items()):
                self._table.update_source_row_data(row_index, patch)
        for row, summary in zip(self._loaded_rows, self._loaded_summaries):
            row.update(self._shipping_date_patch(str(summary.id)))

    def _render_detail_shipping_date(self) -> None:
        if not hasattr(self, "_dl_shipping_date"):
            return
        selected = self._selected_summary()
        record = self._shipping_dates_cache.get(str(selected.id), {}) if selected is not None else {}
        shipped = str(record.get("shipped_date") or "")
        candidate = str(record.get("planned_date") or "")
        value = shipped or candidate
        self._dl_shipping_date.setText(self._short_shipping_date(value) if value else "Nicht erfasst")
        self._dl_shipping_date.setStyleSheet(f"color: {SUCCESS if shipped else WARNING if candidate else MUTED}; font-weight: 600;")
        self._dl_shipping_date.setToolTip("Versanddatum bestaetigt" if shipped else "Datum aus dem Run; noch zu bestaetigen" if candidate else "Kein Versanddatum erfasst")
        for key, button in self._shipping_date_buttons.items():
            button.setVisible(key != "ship" or not shipped)
            button.setEnabled(bool(value) and (key != "ship" or not shipped) and self._run_shipping_worker is None)

    def _change_selected_shipping_date(self, action: str) -> None:
        selected = self._selected_summary()
        if selected is not None:
            self._on_run_customer_link(QUrl(f"{action}:{selected.id}"))

    def _on_run_customer_link(self, url: QUrl) -> None:
        if self._run_shipping_worker is not None:
            return
        invoice_id = url.path().lstrip("/")
        action = url.scheme()
        if action not in {"ship", "shipminus", "shipplus"} or not invoice_id:
            return
        record = self._shipping_dates_cache.get(invoice_id, {})
        # Older run snapshots may be the only source for a date.
        fallback = next((row for snapshot in self._print_run_history for row in snapshot.customers
                         if row.get("invoice_id") == invoice_id), {})
        actual = str(record.get("shipped_date") or fallback.get("shipped_date") or "")
        candidate = str(record.get("planned_date") or fallback.get("planned_date") or "")
        value = actual or candidate
        if not valid_iso_date(value):
            return
        if action == "ship":
            if actual:
                return
            field, updated = "shipped_date", value
        else:
            field = "shipped_date" if actual else "planned_date"
            try:
                updated = (date.fromisoformat(value) + timedelta(days=-1 if action == "shipminus" else 1)).isoformat()
            except (ValueError, OverflowError):
                return

        def job() -> None:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            service.update_shipping_dates({invoice_id: {field: updated}})

        worker = BackgroundWorker(job)
        self._run_shipping_worker = worker
        self._render_detail_shipping_date()
        worker.signals.result.connect(lambda _result: self._apply_run_shipping_date(invoice_id, field, updated))
        worker.signals.error.connect(lambda exc: QMessageBox.warning(
            self, "Versanddatum", f"Versanddatum konnte nicht gespeichert werden:\n{exc}"
        ))
        worker.signals.finished.connect(self._on_run_shipping_finished)
        worker.start()

    def _on_run_shipping_finished(self) -> None:
        self._run_shipping_worker = None
        self._render_detail_shipping_date()

    def _apply_run_shipped_date(self, invoice_id: str, shipped: str) -> None:
        self._apply_run_shipping_date(invoice_id, "shipped_date", shipped)

    def _apply_run_shipping_date(self, invoice_id: str, field: str, value: str) -> None:
        self._shipping_dates_revision += 1
        self._shipping_dates_cache.setdefault(invoice_id, {})[field] = value
        for snapshot in self._print_run_history:
            for row in snapshot.customers:
                if row.get("invoice_id") == invoice_id:
                    row[field] = value
        self._refresh_shipping_column()
        self._render_run_customers()
        self._render_detail_shipping_date()
        self._persist_print_run_history()

    def _refresh_history_shipping_dates(self) -> None:
        if self._history_shipping_refresh_worker is not None and self._history_shipping_refresh_worker.isRunning():
            return

        revision = self._shipping_dates_revision

        def job() -> dict[str, dict[str, str]] | None:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            reader = getattr(service, "read_shipping_dates", None)
            return reader() if callable(reader) else None

        worker = BackgroundWorker(job)
        self._history_shipping_refresh_worker = worker
        worker.signals.result.connect(lambda ledger: self._apply_history_shipping_dates(ledger)
                                      if revision == self._shipping_dates_revision else None)
        worker.signals.error.connect(lambda exc: logger.warning("Shipping history refresh failed: %s", exc))
        worker.signals.finished.connect(lambda: setattr(self, "_history_shipping_refresh_worker", None))
        worker.start()

    def _apply_history_shipping_dates(self, ledger: object) -> None:
        if not isinstance(ledger, dict):
            return
        for key, record in ledger.items():
            if isinstance(record, dict):
                self._shipping_dates_cache.setdefault(str(key), {}).update(record)
        changed = False
        for snapshot in self._print_run_history:
            for row in snapshot.customers:
                record = ledger.get(row.get("invoice_id"))
                if not isinstance(record, dict):
                    continue
                for field in ("planned_date", "shipped_date"):
                    value = str(record.get(field) or "")
                    if value and row.get(field) != value:
                        row[field] = value
                        changed = True
        if changed:
            self._render_run_customers()
            self._persist_print_run_history()
        self._refresh_shipping_column()
        self._render_detail_shipping_date()

    def _merge_session_print_products(self, products: list[PrintProductAggregate]) -> None:
        """Append new products and retain the largest quantity seen this session."""
        positions = {
            self._print_product_session_key(item): index
            for index, item in enumerate(self._session_print_products)
        }
        for item in products:
            key = self._print_product_session_key(item)
            index = positions.get(key)
            if index is None:
                positions[key] = len(self._session_print_products)
                self._session_print_products.append(item)
                continue
            previous = self._session_print_products[index]
            if int(item.quantity or 0) > int(previous.quantity or 0):
                self._session_print_products[index] = item

    def _merge_session_unreleased(self, assignments: list[UnreleasedAssignment]) -> None:
        positions = {
            self._unreleased_session_key(item): index
            for index, item in enumerate(self._session_unreleased)
        }
        for item in assignments:
            key = self._unreleased_session_key(item)
            if key not in positions:
                positions[key] = len(self._session_unreleased)
                self._session_unreleased.append(item)

    def _merge_session_buyer_notes(self, notes: list[BuyerNote]) -> None:
        positions = {
            self._buyer_note_session_key(item): index
            for index, item in enumerate(self._session_buyer_notes)
        }
        for item in notes:
            key = self._buyer_note_session_key(item)
            if key not in positions:
                positions[key] = len(self._session_buyer_notes)
                self._session_buyer_notes.append(item)

    @staticmethod
    def _unreleased_session_key(item: UnreleasedAssignment) -> tuple[str, str, str]:
        return (
            str(item.title or "").strip().casefold(),
            str(item.shipping_name or "").strip().casefold(),
            str(item.order_reference or "").strip().casefold(),
        )

    @staticmethod
    def _print_product_session_key(item: PrintProductAggregate) -> tuple[str, str, str, str]:
        return (
            str(item.sku or "").strip().casefold(),
            str(item.title or "").strip().casefold(),
            str(item.description or "").strip().casefold(),
            str(item.category_label or "").strip().casefold(),
        )

    def _print_product_display_overview(self, overview: OpenInvoiceOverview) -> OpenInvoiceOverview:
        if self._active_print_history_index is None:
            return overview
        snapshot = self._print_run_history[self._active_print_history_index]
        return OpenInvoiceOverview(
            key=overview.key,
            total=overview.total,
            with_ref=overview.with_ref,
            physical=overview.physical,
            digital=overview.digital,
            unknown=0,
            with_note=overview.with_note,
            plc=overview.plc,
            complete=overview.complete,
            cache_updates=overview.cache_updates,
            print_products=list(snapshot.print_products),
            buyer_notes=list(snapshot.buyer_notes),
            unreleased_assignments=list(snapshot.unreleased_assignments),
            seq=overview.seq,
        )

    @staticmethod
    def _buyer_note_session_key(item: BuyerNote) -> tuple[str, str, str]:
        return (
            str(item.customer_name or "").strip().casefold(),
            str(item.note or "").strip().casefold(),
            str(item.order_reference or "").strip().casefold(),
        )

    def _snapshot_payload(self, snapshot: _PrintRunSnapshot) -> dict[str, object]:
        return {
            "run_id": snapshot.run_id,
            "saved_at": snapshot.saved_at,
            "mode_label": snapshot.mode_label,
            "processed": snapshot.processed,
            "failures": snapshot.failures,
            "blocked_mail_claims": snapshot.blocked_mail_claims,
            "deferred_outputs": snapshot.deferred_outputs,
            "membership_verified": snapshot.membership_verified,
            "selected_only": snapshot.selected_only,
            "invoice_print_ids": list(snapshot.invoice_print_ids),
            "label_print_ids": list(snapshot.label_print_ids),
            "customers": list(snapshot.customers),
            "products_complete": snapshot.products_complete,
            "print_products": [
                {
                    "sku": item.sku,
                    "title": item.title,
                    "description": item.description,
                    "quantity": item.quantity,
                    "category_label": item.category_label,
                }
                for item in snapshot.print_products
            ],
            "buyer_notes": [
                {
                    "customer_name": item.customer_name,
                    "note": item.note,
                    "order_reference": item.order_reference,
                    "source": item.source,
                    "source_label": item.source_label,
                }
                for item in snapshot.buyer_notes
            ],
            "unreleased_assignments": [
                {
                    "title": item.title,
                    "shipping_name": item.shipping_name,
                    "order_reference": item.order_reference,
                }
                for item in snapshot.unreleased_assignments
            ],
        }

    @staticmethod
    def _repair_legacy_run_history(
        payload: dict[str, object],
        service: InvoiceProcessingService,
        wix_client: WixOrdersClient,
    ) -> dict[str, object]:
        """Recover run products and customer names from exact invoice IDs."""
        schema_version = _int_or_default(payload.get("schema_version"), 0)
        raw_runs = payload.get("runs")
        if not isinstance(raw_runs, list):
            if not str(payload.get("saved_at") or "").strip():
                return payload
            raw_runs = [payload]
        repaired: list[object] = []
        changed = False
        retry_needed = False
        for raw in raw_runs:
            if not isinstance(raw, dict):
                repaired.append(raw)
                continue
            run = dict(raw)
            raw_ids = [
                *[row.get("invoice_id") for row in _list_payload(run.get("customers")) if isinstance(row, dict)],
                *_list_payload(run.get("invoice_print_ids")),
                *_list_payload(run.get("label_print_ids")),
            ]
            ids = list(dict.fromkeys(
                str(item).strip() for item in raw_ids
                if item is not None and str(item).strip()
            ))
            customer_ids = {str(row.get("invoice_id") or "") for row in _list_payload(run.get("customers")) if isinstance(row, dict)}
            if schema_version >= 3 and run.get("products_complete", True) and set(ids) <= customer_ids:
                repaired.append(run)
                continue
            if not ids:
                repaired.append(run)
                continue
            summaries: list[InvoiceSummary] = []
            for invoice_id in ids:
                try:
                    summaries.append(service.load_invoice_summary_by_id(invoice_id))
                except Exception as exc:  # noqa: BLE001 - preserve every other recoverable invoice.
                    logger.warning("Historical START invoice %s could not be loaded: %s", invoice_id, exc)
            old_customers = _list_payload(run.get("customers"))
            old_by_id = {str(row.get("invoice_id")): row for row in old_customers if isinstance(row, dict) and row.get("invoice_id")}
            unmapped = [row for row in old_customers if isinstance(row, dict) and not row.get("invoice_id")]
            if len(unmapped) == len(ids) and not old_by_id:
                # Legacy rows had no ID; the ordered print IDs were their only
                # identity and the equal cardinality is required for mapping.
                old_by_id = {invoice_id: {**row, "invoice_id": invoice_id} for invoice_id, row in zip(ids, unmapped)}
                unmapped = []
            # Customer reconstruction is independent of the Wix item lookup;
            # retain exact rows even when the product list cannot be rebuilt.
            rebuilt_by_id = dict(old_by_id)
            for summary in summaries:
                row = {
                    "invoice_id": str(summary.id), "date": summary.formatted_date_short,
                    "name": _cached_order_customer_name(wix_client, summary.order_reference) or summary.contact_name or "—",
                    "gross": summary.formatted_brutto,
                }
                rebuilt_by_id[str(summary.id)] = {**row, **old_by_id.get(str(summary.id), {})}
            rebuilt_customers = [*rebuilt_by_id.values(), *unmapped]
            if rebuilt_by_id and rebuilt_customers != old_customers:
                run["customers"] = rebuilt_customers
                changed = True
            overview: OpenInvoiceOverview | None = None
            if summaries:
                try:
                    overview = resolve_open_invoice_overview(
                        summaries,
                        seq=0,
                        invoice_service=service,
                        wix_client=wix_client,
                        sku_filter=service.is_flagged_sku,
                    )
                except Exception:
                    logger.exception("Historical START products could not be reconstructed")
            if overview is None or not overview.complete or len(summaries) != len(ids):
                retry_needed = True
                repaired.append(run)
                continue
            rebuilt_products = [
                {
                    "sku": item.sku, "title": item.title,
                    "description": item.description, "quantity": item.quantity,
                    "category_label": item.category_label,
                }
                for item in overview.print_products
            ]
            if not rebuilt_products and overview.physical and _list_payload(run.get("print_products")):
                retry_needed = True
                repaired.append(run)
                continue
            # An overview can classify every order while Wix still lacks its
            # line items. Never replace a saved run's nonempty work list with
            # that partial reconstruction.
            if rebuilt_products or not _list_payload(run.get("print_products")):
                run["print_products"] = rebuilt_products
            rebuilt_notes = [
                {
                    "customer_name": item.customer_name, "note": item.note,
                    "order_reference": item.order_reference, "source": item.source,
                    "source_label": item.source_label,
                }
                for item in overview.buyer_notes
            ]
            if rebuilt_notes and not _list_payload(run.get("buyer_notes")):
                run["buyer_notes"] = rebuilt_notes
            rebuilt_assignments = [
                {
                    "title": item.title, "shipping_name": item.shipping_name,
                    "order_reference": item.order_reference,
                }
                for item in overview.unreleased_assignments
            ]
            if rebuilt_assignments and not _list_payload(run.get("unreleased_assignments")):
                run["unreleased_assignments"] = rebuilt_assignments
            run["products_complete"] = True
            if not run["products_complete"]:
                retry_needed = True
            repaired.append(run)
            changed = True
        if not changed and schema_version >= 4:
            return payload
        if retry_needed:
            return {**payload, "runs": repaired, "_legacy_repaired": changed or bool(payload.get("_legacy_repaired"))}
        return {**payload, "runs": repaired, "schema_version": 4, "_legacy_repaired": True}

    @staticmethod
    def _enrich_run_history_customer_names(
        payload: dict[str, object],
        service: InvoiceProcessingService,
        wix_client: WixOrdersClient,
        ledger: dict[str, dict[str, str]],
    ) -> dict[str, object]:
        """Fill old blank buyer rows without rewriting products or other run data."""
        raw_runs = payload.get("runs")
        if not isinstance(raw_runs, list):
            return payload
        updated_runs: list[object] = []
        changed = False
        for raw in raw_runs:
            if not isinstance(raw, dict):
                updated_runs.append(raw)
                continue
            run = dict(raw)
            customers = _list_payload(run.get("customers"))
            ids = [str(item).strip() for item in _list_payload(run.get("invoice_print_ids"))]
            if not ids:
                ids = [str(item).strip() for item in _list_payload(run.get("label_print_ids"))]
            mapped_ids = ids if len(ids) == len(customers) else []
            fixed_customers: list[object] = []
            for index, item in enumerate(customers):
                if not isinstance(item, dict):
                    fixed_customers.append(item)
                    continue
                row = dict(item)
                invoice_id = str(row.get("invoice_id") or "").strip()
                if not invoice_id and mapped_ids:
                    invoice_id = mapped_ids[index]
                    row["invoice_id"] = invoice_id
                    changed = True
                if invoice_id and missing_customer_name(row.get("name")):
                    record = ledger.get(invoice_id, {})
                    name = str(record.get("customer_name") or "").strip()
                    if missing_customer_name(name):
                        load_summary = getattr(service, "load_invoice_summary_by_id", None)
                        summary: InvoiceSummary | None = None
                        if callable(load_summary):
                            try:
                                summary = load_summary(invoice_id)
                            except Exception as exc:  # noqa: BLE001 - preserve other rows.
                                logger.warning("Run customer lookup failed id=%s: %s", invoice_id, exc)
                        if summary is not None:
                            name = str(summary.contact_name or "").strip()
                            if missing_customer_name(name) and summary.order_reference:
                                resolve_order = getattr(wix_client, "resolve_order_summary", None)
                                if callable(resolve_order):
                                    try:
                                        wix = resolve_order(summary.order_reference)
                                        if isinstance(wix, dict):
                                            name = str(
                                                wix.get("wix_customer_company")
                                                or wix.get("wix_customer_name") or ""
                                            ).strip()
                                    except Exception as exc:  # noqa: BLE001
                                        logger.warning("Wix customer lookup failed ref=%s: %s", summary.order_reference, exc)
                    if not missing_customer_name(name):
                        row["name"] = name
                        changed = True
                fixed_customers.append(row)
            run["customers"] = fixed_customers
            updated_runs.append(run)
        if not changed:
            return payload
        return {**payload, "runs": updated_runs, "_legacy_repaired": True}

    def _persist_print_run_history(self) -> None:
        payload = {
            "schema_version": 4,
            "saved_at": self._print_run_history[0].saved_at if self._print_run_history else "",
            "runs": [self._snapshot_payload(snapshot) for snapshot in self._print_run_history],
        }
        if self._print_history_worker is not None:
            self._pending_print_history_payload = payload
            return
        self._start_print_history_write(payload)

    def _start_print_history_write(self, payload: dict[str, object]) -> None:
        container = self._container

        def write() -> dict[str, object] | None:
            service: InvoiceProcessingService = container.resolve(InvoiceProcessingService)
            writer = getattr(service, "write_last_start_overview", None)
            return writer(payload) if callable(writer) else None

        worker = BackgroundWorker(write)
        self._print_history_worker = worker
        worker.signals.result.connect(self._apply_print_run_history)
        worker.signals.error.connect(
            lambda exc: logger.warning("PRINT run history persistence failed: %s", exc)
        )
        worker.signals.finished.connect(
            lambda current=worker: self._on_print_history_worker_finished(current)
        )
        worker.start()

    def _on_print_history_worker_finished(self, worker: BackgroundWorker) -> None:
        if self._print_history_worker is not worker:
            return
        self._print_history_worker = None
        pending = self._pending_print_history_payload
        self._pending_print_history_payload = None
        if pending is not None:
            self._start_print_history_write(pending)

    def _restore_last_start_overview(self, payload: object | None = None) -> None:
        if self._shutting_down:
            return
        if payload is not None:
            self._apply_print_run_history(payload)
            return
        if self._print_history_worker is not None:
            return
        container = self._container

        def read() -> dict[str, object]:
            service: InvoiceProcessingService = container.resolve(InvoiceProcessingService)
            reader = getattr(service, "read_last_start_overview", None)
            result = reader() if callable(reader) else {}
            if not isinstance(result, dict):
                return {}
            try:
                shipping_reader = getattr(service, "read_shipping_dates", None)
                ledger = shipping_reader() if callable(shipping_reader) else {}
                result = {**result, "_shipping_dates": ledger}
                logs = find_repo_root() / "logs"
                result = recover_run_membership_from_logs(result, [logs / "xw_office.log.1", logs / "xw_office.log"])
                wix_client: WixOrdersClient = container.resolve(WixOrdersClient)
                repaired = self._repair_legacy_run_history(result, service, wix_client)
                repaired = self._enrich_run_history_customer_names(
                    repaired, service, wix_client, ledger if isinstance(ledger, dict) else {},
                )
                return {**repaired, "_shipping_dates": ledger}
            except Exception as exc:
                logger.warning("PRINT run history enrichment failed: %s", exc)
                return result

        worker = BackgroundWorker(read)
        self._print_history_worker = worker
        worker.signals.result.connect(self._apply_print_run_history)
        worker.signals.error.connect(
            lambda exc: logger.warning("PRINT run history restore failed: %s", exc)
        )
        worker.signals.finished.connect(
            lambda current=worker: self._on_print_history_worker_finished(current)
        )
        worker.start()

    def _apply_print_run_history(self, payload: object) -> None:
        if self._shutting_down or not isinstance(payload, dict):
            return
        legacy_repaired = payload.get("_legacy_repaired")
        local_runs = [self._snapshot_payload(run) for run in self._print_run_history]
        selected = self._active_print_history_index
        selected_id = start_run_identity(local_runs[selected]) if selected is not None and local_runs else None
        ledger_payload = payload.get("_shipping_dates")
        if isinstance(ledger_payload, dict):
            incoming_dates = {
                str(key): row for key, row in ledger_payload.items() if isinstance(row, dict)
            }
            for key, cached_row in self._shipping_dates_cache.items():
                incoming_dates.setdefault(key, {}).update(cached_row)
            self._shipping_dates_cache = incoming_dates
            self._refresh_shipping_column()
            self._render_detail_shipping_date()
        if local_runs:
            payload = merge_start_history(payload, {"schema_version": 4, "runs": local_runs})
            if not legacy_repaired and not isinstance(ledger_payload, dict) and payload["runs"] == local_runs:
                return
        raw_runs = payload.get("runs")
        if not isinstance(raw_runs, list):
            raw_runs = [payload] if str(payload.get("saved_at") or "").strip() else []
        restored: list[_PrintRunSnapshot] = []
        shipping_dates = self._shipping_dates_cache
        selected_tab = 0
        for raw in raw_runs[:START_HISTORY_LIMIT]:
            if not isinstance(raw, dict) or not raw:
                continue
            products: list[PrintProductAggregate] = []
            for row in _list_payload(raw.get("print_products")):
                if not isinstance(row, dict):
                    continue
                sku = str(row.get("sku") or "").strip()
                title = str(row.get("title") or "").strip()
                if not sku and not title:
                    continue
                try:
                    quantity = max(0, int(row.get("quantity") or 0))
                except (TypeError, ValueError):
                    quantity = 0
                products.append(PrintProductAggregate(
                    sku=sku,
                    title=title,
                    description=str(row.get("description") or "").strip(),
                    quantity=quantity,
                    category_label=str(row.get("category_label") or "").strip(),
                ))
            buyer_notes: list[BuyerNote] = []
            for row in _list_payload(raw.get("buyer_notes")):
                if not isinstance(row, dict):
                    continue
                note = str(row.get("note") or "").strip()
                if note:
                    buyer_notes.append(BuyerNote(
                        customer_name=str(row.get("customer_name") or "").strip() or "Käufer nicht verfügbar",
                        note=note,
                        order_reference=str(row.get("order_reference") or "").strip(),
                        source=str(row.get("source") or "unknown").strip() or "unknown",
                        source_label=str(row.get("source_label") or "Quelle unbekannt").strip() or "Quelle unbekannt",
                    ))
            assignments: list[UnreleasedAssignment] = []
            for row in _list_payload(raw.get("unreleased_assignments")):
                if not isinstance(row, dict):
                    continue
                title = str(row.get("title") or "").strip()
                if title:
                    assignments.append(UnreleasedAssignment(
                        title=title,
                        shipping_name=str(row.get("shipping_name") or "").strip() or "Versandname nicht verfÃ¼gbar",
                        order_reference=str(row.get("order_reference") or "").strip(),
                    ))
            try:
                processed = max(0, int(raw.get("processed") or 0))
            except (TypeError, ValueError):
                processed = 0
            try:
                failures = max(0, int(raw.get("failures") or 0))
            except (TypeError, ValueError):
                failures = 0
            restored.append(_PrintRunSnapshot(
                print_products=products,
                buyer_notes=buyer_notes,
                unreleased_assignments=assignments,
                customers=[
                    {
                        "invoice_id": str(row.get("invoice_id") or "").strip(),
                        "date": str(row.get("date") or "").strip(),
                        "name": str(row.get("name") or "").strip(),
                        "gross": str(row.get("gross") or "").strip(),
                        "planned_date": str(
                            (shipping_dates.get(str(row.get("invoice_id") or "")) or {}).get("planned_date")
                            or row.get("planned_date") or ""
                        ).strip(),
                        "shipped_date": str(
                            (shipping_dates.get(str(row.get("invoice_id") or "")) or {}).get("shipped_date")
                            or row.get("shipped_date") or ""
                        ).strip(),
                    }
                    for row in _list_payload(raw.get("customers")) if isinstance(row, dict)
                ],
                products_complete=bool(raw.get(
                    "products_complete",
                    _int_or_default(payload.get("schema_version"), 0) >= 3,
                )),
                saved_at=str(raw.get("saved_at") or ""),
                run_id=str(raw.get("run_id") or ""),
                invoice_print_ids=[
                    str(item).strip()
                    for item in (_list_payload(raw.get("invoice_print_ids")))
                    if str(item).strip()
                ],
                label_print_ids=[
                    str(item).strip()
                    for item in (_list_payload(raw.get("label_print_ids")))
                    if str(item).strip()
                ],
                mode_label=str(raw.get("mode_label") or "START"),
                processed=processed,
                failures=failures,
                blocked_mail_claims=max(0, _int_or_default(raw.get("blocked_mail_claims"), 0)),
                deferred_outputs=max(0, _int_or_default(raw.get("deferred_outputs"), 0)),
                membership_verified=bool(raw.get("membership_verified")),
                selected_only=bool(raw.get("selected_only")),
            ))
            if selected_id == start_run_identity(raw):
                selected_tab = len(restored)
        if not restored:
            return
        self._print_run_history = restored
        self._last_run_print_products = list(restored[0].print_products)
        self._last_run_buyer_notes = list(restored[0].buyer_notes)
        self._last_run_unreleased = list(restored[0].unreleased_assignments)
        if not local_runs and not self._start_workflow_running and not self._open_overview_products:
            selected_tab = 1
        self._rebuild_print_product_tabs()
        if self._print_products_tabs is not None:
            self._print_products_tabs.setCurrentIndex(selected_tab)
        self._active_print_history_index = selected_tab - 1 if selected_tab else None
        self._print_products_last_run = bool(selected_tab)
        self._render_active_print_tab()
        if legacy_repaired:
            self._persist_print_run_history()

    def _clear_unreleased_rows(self) -> None:
        while self._unreleased_rows_layout.count():
            item = self._unreleased_rows_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def _set_unreleased_message(self, message: str, *, loading: bool = False) -> None:
        self._clear_unreleased_rows()
        self._unreleased_status.setText(message)
        self._unreleased_status.show()
        self._unreleased_spinner.setVisible(loading)
        self._unreleased_text.setPlainText(message)

    def _build_unreleased_row(
        self,
        buyer_name: str,
        assignments: list[UnreleasedAssignment],
    ) -> QWidget:
        row = QWidget()
        row.setStyleSheet(
            f"QWidget {{ background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 4px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        layout = QHBoxLayout(row)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(7)

        titles_column = QVBoxLayout()
        titles_column.setContentsMargins(0, 0, 0, 0)
        titles_column.setSpacing(2)
        for item in assignments:
            title = QLabel(item.title)
            title.setWordWrap(True)
            title.setStyleSheet("color: #ffffff; font-weight: 600;")
            titles_column.addWidget(title)
            if item.order_reference:
                reference = QLabel(f"Wix {item.order_reference}")
                reference.setStyleSheet("color: #93c5fd; font-size: 10px;")
                titles_column.addWidget(reference)
        layout.addLayout(titles_column, stretch=3)

        arrow = QLabel("→")
        arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        arrow.setStyleSheet("color: #93c5fd; font-weight: 700; font-size: 15px;")
        layout.addWidget(arrow)

        recipient_column = QVBoxLayout()
        recipient_column.setContentsMargins(0, 0, 0, 0)
        recipient_column.setSpacing(0)
        recipient = QLabel(buyer_name or "Versandname nicht verfügbar")
        recipient.setWordWrap(True)
        recipient.setStyleSheet("color: #ffffff; font-weight: 700;")
        recipient_column.addWidget(recipient)
        layout.addLayout(recipient_column, stretch=2)
        return row

    def _render_unreleased_assignments(self, overview: OpenInvoiceOverview) -> None:
        history_index = self._active_print_history_index
        historical = history_index is not None
        assignments = (
            self._print_run_history[history_index].unreleased_assignments
            if history_index is not None and history_index < len(self._print_run_history)
            else list(overview.unreleased_assignments)
        )
        if overview.unknown and not assignments and not historical:
            self._set_unreleased_message("Unreleased-Zuordnungen werden ermittelt...", loading=True)
            return
        if not assignments:
            message = (
                "Keine Unreleased-Zuordnungen im gewÃ¤hlten Lauf gefunden."
                if historical
                else "Keine Unreleased-Zuordnungen in offenen Rechnungen gefunden."
            )
            self._set_unreleased_message(message)
            return

        self._clear_unreleased_rows()
        self._unreleased_status.hide()
        self._unreleased_spinner.hide()
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(8, 0, 8, 0)
        header_layout.setSpacing(7)
        left = QLabel("PRODUKTE UND BEMERKUNGEN")
        left.setStyleSheet("color: #94a3b8; font-size: 10px; font-weight: 700;")
        right = QLabel("KÄUFER")
        right.setStyleSheet("color: #94a3b8; font-size: 10px; font-weight: 700;")
        header_layout.addWidget(left, stretch=3)
        header_layout.addSpacing(20)
        header_layout.addWidget(right, stretch=2)
        self._unreleased_rows_layout.addWidget(header)
        plain_lines: list[str] = []
        by_buyer: dict[str, list[UnreleasedAssignment]] = {}
        for item in assignments:
            buyer = item.shipping_name or "Versandname nicht verfügbar"
            by_buyer.setdefault(buyer, []).append(item)
        for buyer, buyer_assignments in by_buyer.items():
            self._unreleased_rows_layout.addWidget(self._build_unreleased_row(buyer, buyer_assignments))
            for item in buyer_assignments:
                reference = f" [{item.order_reference}]" if item.order_reference else ""
                plain_lines.append(f"{item.title} -> {buyer}{reference}")
        self._unreleased_rows_layout.addStretch(1)
        self._unreleased_text.setPlainText("\n".join(plain_lines))

    def _clear_buyer_note_rows(self) -> None:
        while self._buyer_notes_rows_layout.count():
            item = self._buyer_notes_rows_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def _set_buyer_notes_message(self, message: str) -> None:
        self._clear_buyer_note_rows()
        self._buyer_notes_status.setText(message)
        self._buyer_notes_status.show()
        self._buyer_notes_text.setPlainText(message)

    def _build_buyer_note_row(self, item: BuyerNote) -> QWidget:
        row = QWidget()
        row.setStyleSheet(
            f"QWidget {{ background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 4px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        layout = QVBoxLayout(row)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(2)
        header = QHBoxLayout()
        customer = QLabel(item.customer_name or "Käufer nicht verfügbar")
        customer.setStyleSheet("color: #ffffff; font-weight: 700;")
        header.addWidget(customer)
        header.addStretch(1)
        if item.order_reference:
            reference = QLabel(f"Wix {item.order_reference}")
            reference.setStyleSheet("color: #93c5fd; font-size: 10px;")
            header.addWidget(reference)
        source = QLabel(item.source_label or "Quelle unbekannt")
        source.setStyleSheet("color: #fbbf24; font-size: 10px; font-weight: 600;")
        header.addWidget(source)
        layout.addLayout(header)
        note = QLabel(item.note)
        note.setWordWrap(True)
        set_text_role(note, "muted")
        layout.addWidget(note)
        return row

    def _render_buyer_notes(self, overview: OpenInvoiceOverview) -> None:
        history_index = self._active_print_history_index
        historical = history_index is not None
        notes = (
            self._print_run_history[history_index].buyer_notes
            if history_index is not None and history_index < len(self._print_run_history)
            else list(overview.buyer_notes)
        )
        if not notes:
            self._set_buyer_notes_message(
                "Keine Käufernotizen im gewählten Lauf gefunden."
                if historical
                else "Keine Käufernotizen in offenen Rechnungen gefunden."
            )
            return
        self._clear_buyer_note_rows()
        self._buyer_notes_status.hide()
        plain_lines: list[str] = []
        for item in notes:
            self._buyer_notes_rows_layout.addWidget(self._build_buyer_note_row(item))
            reference = f" [{item.order_reference}]" if item.order_reference else ""
            plain_lines.append(f"{item.customer_name}: {item.note}{reference}")
        self._buyer_notes_rows_layout.addStretch(1)
        self._buyer_notes_text.setPlainText("\n".join(plain_lines))

    def _clear_open_print_product_rows(self) -> None:
        while self._open_products_rows_layout.count():
            item = self._open_products_rows_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def _set_open_products_message(self, message: str, *, loading: bool = False) -> None:
        self._clear_open_print_product_rows()
        self._open_products_status.setText(message)
        self._open_products_status.show()
        self._open_products_spinner.setVisible(loading)
        self._open_products_text.setPlainText(message)

    def _render_open_print_products(self, overview: OpenInvoiceOverview) -> None:
        if self._active_print_history_index is not None and self._active_print_history_index < len(self._print_run_history):
            snapshot = self._print_run_history[self._active_print_history_index]
            overview = replace(
                overview,
                unknown=0,
                complete=snapshot.products_complete,
                print_products=list(snapshot.print_products),
                unreleased_assignments=list(snapshot.unreleased_assignments),
            )
        self._ensure_open_product_preparation(overview)
        if overview.unknown and not overview.print_products:
            self._set_open_products_message("Print-Produkte werden ermittelt...", loading=True)
            self._update_print_all_products_button()
            return
        if not overview.print_products:
            incomplete_history = (
                self._active_print_history_index is not None
                and not self._print_run_history[self._active_print_history_index].products_complete
            )
            message = (
                "Print-Produkte dieses Laufs konnten nicht vollständig ermittelt werden."
                if incomplete_history else
                "Keine geflaggten Print-Produkte in den offenen Rechnungen gefunden."
            )
            self._set_open_products_message(message)
            self._update_print_all_products_button()
            return
        self._clear_open_print_product_rows()
        self._open_products_status.hide()
        self._open_products_spinner.hide()
        plain_lines: list[str] = []
        for item in overview.print_products:
            display_item = self._open_product_with_quantity(item)
            # Keep the discovered quantity as the row's baseline.  The spinbox
            # displays the adjusted amount, but later discoveries are added to
            # that baseline instead of being hidden by an absolute override.
            row = self._build_open_print_product_row(item)
            self._open_products_rows_layout.addWidget(row)
            plain_lines.append(self._plain_open_print_product_line(display_item))
        if overview.unknown:
            note = QLabel("Weitere Print-Produkte werden noch ermittelt.")
            note.setStyleSheet("color: #94a3b8; font-size: 11px;")
            self._open_products_rows_layout.addWidget(note)
            plain_lines.append("Weitere Print-Produkte werden noch ermittelt.")
        if (
            self._active_print_history_index is not None
            and not self._print_run_history[self._active_print_history_index].products_complete
        ):
            message = "Historische Produktliste ist möglicherweise unvollständig."
            note = QLabel(message)
            note.setStyleSheet("color: #fbbf24; font-size: 11px;")
            self._open_products_rows_layout.addWidget(note)
            plain_lines.append(message)
        self._open_products_rows_layout.addStretch(1)
        self._open_products_text.setPlainText("\n".join(plain_lines))
        self._update_print_all_products_button()

    def _displayed_print_products(self) -> list[PrintProductAggregate]:
        if self._active_print_history_index is not None and self._active_print_history_index < len(self._print_run_history):
            products = self._print_run_history[self._active_print_history_index].print_products
        else:
            products = self._open_overview_products
        return [self._open_product_with_quantity(item) for item in products if str(item.sku or "").strip()]

    def _open_product_check_key(self, item: PrintProductAggregate) -> tuple[str, str, str]:
        context = "current" if self._active_print_history_index is None else f"history:{self._active_print_history_index}"
        return (
            f"{context}|{str(item.sku or '').strip().casefold()}",
            str(item.title or "").strip().casefold(),
            str(item.description or "").strip().casefold(),
        )

    def _selected_displayed_print_products(self) -> list[PrintProductAggregate]:
        return [
            item
            for item in self._displayed_print_products()
            if (
                self._open_product_checks.get(self._open_product_check_key(item), True)
                and int(item.quantity or 0) > 0
            )
        ]

    def _on_open_product_check_changed(self, item: PrintProductAggregate, checked: bool) -> None:
        self._open_product_checks[self._open_product_check_key(item)] = bool(checked)
        self._update_print_all_products_button()

    def _open_product_quantity(self, item: PrintProductAggregate) -> int:
        discovered = max(0, int(item.quantity or 0))
        adjustment = int(
            self._open_product_quantity_adjustments.get(self._open_product_check_key(item), 0)
        )
        return max(0, min(999, discovered + adjustment))

    def _open_product_with_quantity(self, item: PrintProductAggregate) -> PrintProductAggregate:
        quantity = self._open_product_quantity(item)
        if quantity == int(item.quantity or 0):
            return item
        return PrintProductAggregate(
            sku=item.sku,
            title=item.title,
            description=item.description,
            quantity=quantity,
            category_label=item.category_label,
            ordered_quantity=item.ordered_quantity,
            on_hand=item.on_hand,
            from_stock=item.from_stock,
            print_quantity=item.print_quantity,
            disposition=item.disposition,
            article_kind=item.article_kind,
        )

    def _on_open_product_quantity_changed(self, item: PrintProductAggregate, quantity: int) -> None:
        key = self._open_product_check_key(item)
        discovered = max(0, int(item.quantity or 0))
        requested = max(0, min(999, int(quantity or 0)))
        adjustment = requested - discovered
        if adjustment:
            self._open_product_quantity_adjustments[key] = adjustment
        else:
            self._open_product_quantity_adjustments.pop(key, None)
        self._open_products_text.setPlainText(
            "\n".join(self._plain_open_print_product_line(product) for product in self._displayed_print_products())
        )
        change = f"{adjustment:+d}" if adjustment else "±0"
        self._container.resolve(AppSignals).status_message.emit(
            f"{item.sku}: Druckmenge auf {requested} angepasst ({change}); "
            "neu erkannte Stücke werden addiert.",
            5000,
        )
        self._update_print_all_products_button()

    def _set_open_products_feedback(self, message: str) -> None:
        """Compatibility hook; inline feedback is intentionally not rendered."""
        return

    def _update_print_all_products_button(self) -> None:
        if not hasattr(self, "_btn_print_all_products"):
            return
        running = self._product_print_worker is not None and self._product_print_worker.isRunning()
        self._btn_print_all_products.setEnabled(
            bool(self._print_allowed and self._selected_displayed_print_products() and not running)
        )

    def _active_run_output_ids(self, *, labels: bool) -> list[str]:
        index = self._active_print_history_index
        if index is None or not 0 <= index < len(self._print_run_history):
            return []
        snapshot = self._print_run_history[index]
        values = snapshot.label_print_ids if labels else snapshot.invoice_print_ids
        return list(dict.fromkeys(str(item).strip() for item in values if str(item).strip()))

    def _update_print_run_output_buttons(self) -> None:
        if not hasattr(self, "_btn_print_run_invoices"):
            return
        queued_labels = {
            request.labels
            for request in self._run_output_pending_requests
        }
        if self._run_output_active_request is not None:
            queued_labels.add(self._run_output_active_request.labels)
        self._btn_print_run_invoices.setEnabled(
            bool(self._print_allowed and self._active_run_output_ids(labels=False) and False not in queued_labels)
        )
        self._btn_print_run_labels.setEnabled(
            bool(self._print_allowed and self._active_run_output_ids(labels=True) and True not in queued_labels)
        )

    def _on_print_run_invoices_clicked(self) -> None:
        self._start_run_output_print(labels=False)

    def _on_print_run_labels_clicked(self) -> None:
        self._start_run_output_print(labels=True)

    def _start_run_output_print(self, *, labels: bool) -> None:
        if not self._print_allowed:
            return
        if any(request.labels == labels for request in self._run_output_pending_requests):
            return
        if self._run_output_active_request is not None and self._run_output_active_request.labels == labels:
            return
        invoice_ids = self._active_run_output_ids(labels=labels)
        if not invoice_ids:
            return
        output_label = "Versandetiketten" if labels else "Rechnungen"
        answer = QMessageBox.question(
            self,
            f"PRINT {'LABELS' if labels else 'INVOICES'}",
            f"{len(invoice_ids)} {output_label} dieses START-Laufs gesammelt drucken?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        request = _RunOutputPrintRequest(invoice_ids=tuple(invoice_ids), labels=labels)
        runs_before = len(self._run_output_pending_requests) + int(self._run_output_active_request is not None)
        self._run_output_pending_requests.append(request)
        self._update_print_run_output_buttons()
        output_label = "Versandetiketten" if labels else "Rechnungen"
        if runs_before:
            self._container.resolve(AppSignals).status_message.emit(
                f"{output_label} wurden hinter dem laufenden Sammeldruck eingereiht.",
                5000,
            )
        self._start_next_run_output_print()

    def _start_next_run_output_print(self) -> None:
        if self._run_output_worker is not None and self._run_output_worker.isRunning():
            return
        if not self._run_output_pending_requests:
            self._run_output_active_request = None
            self._update_print_run_output_buttons()
            return

        request = self._run_output_pending_requests.pop(0)
        self._run_output_active_request = request

        def job() -> dict[str, object]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            return service.print_run_documents(list(request.invoice_ids), labels=request.labels)

        self._run_output_worker = BackgroundWorker(job)
        self._run_output_worker.signals.result.connect(self._on_print_run_output_result)
        self._run_output_worker.signals.error.connect(self._on_print_run_output_error)
        self._run_output_worker.signals.finished.connect(self._on_print_run_output_finished)
        self._update_print_run_output_buttons()
        self._run_output_worker.start()

    def _on_print_run_output_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        requested = max(0, int(data.get("requested") or 0))
        printed = max(0, int(data.get("printed") or 0))
        labels = str(data.get("kind") or "") == "labels"
        failures = data.get("failures") if isinstance(data.get("failures"), list) else []
        output_label = "Versandetiketten" if labels else "Rechnungen"
        message = f"{printed}/{requested} {output_label} wurden gedruckt."
        self._container.resolve(AppSignals).status_message.emit(message, 8000)
        if failures:
            details = "\n".join(
                f"- {str(item.get('invoice_id') or 'unbekannt')}: {str(item.get('error') or 'Fehler')}"
                for item in failures
                if isinstance(item, dict)
            )
            QMessageBox.warning(
                self,
                f"PRINT {'LABELS' if labels else 'INVOICES'}",
                f"{message}\n\nFehlgeschlagen:\n{details}",
            )

    def _on_print_run_output_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Sammeldruck",
            f"Sammeldruck konnte nicht ausgefuehrt werden:\n\n{exc}",
        )

    def _on_print_run_output_finished(self) -> None:
        self._run_output_worker = None
        self._run_output_active_request = None
        if self._shutting_down:
            return
        self._start_next_run_output_print()

    @staticmethod
    def _print_all_products_key(products: list[PrintProductAggregate]) -> tuple[tuple[str, str, str, int], ...]:
        return tuple(
            (
                str(item.sku or "").strip().casefold(),
                str(item.title or "").strip().casefold(),
                str(item.description or "").strip().casefold(),
                max(0, int(item.quantity or 0)),
            )
            for item in products
        )

    def _on_print_all_open_products_clicked(self) -> None:
        if not self._print_allowed or (self._product_print_worker is not None and self._product_print_worker.isRunning()):
            return
        products = self._selected_displayed_print_products()
        if not products:
            QMessageBox.information(
                self,
                "PRINT SELECTED PRODUCTS",
                "Keine aktivierten Print-Produkte in der aktuellen Liste gefunden.",
            )
            return
        if self._active_print_history_index is not None:
            answer = QMessageBox.question(
                self,
                "PRINT HISTORICAL RUN",
                "Diese Produkte stammen aus einem abgeschlossenen Lauf.\n\nErneut drucken?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        products_key = self._print_all_products_key(products)
        if products_key == self._last_print_all_products_key:
            answer = QMessageBox.question(
                self,
                "PRINT SELECTED PRODUCTS",
                "Produkte bereits gedruckt.\n\nErneut drucken?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        from xw_office.ui.modules.rechnungen.product_print_controller import (
            InvoiceProductPrintController,
        )
        from xw_office.ui.modules.rechnungen.print_dialog import (
            _configure_missing_piece_print,
            prepare_piece_pdf_print,
            warmed_product_catalog_for_print,
        )

        prepared_jobs: list[tuple[PieceBlock, int, Callable[[], None]]] = []
        pieces = [self._piece_block_from_open_product(item) for item in products]
        with warmed_product_catalog_for_print(self, self._container, pieces) as catalog_settings_refreshed:
            for item, block in zip(products, pieces, strict=True):
                # This quantity is explicitly visible and editable in the panel.
                # Inventory hints must not recalculate or veto it at print time.
                qty = max(0, int(item.quantity or 0))
                if qty <= 0:
                    continue
                if not self._open_print_product_ready(item) and not _configure_missing_piece_print(
                    self,
                    self._container,
                    block,
                ):
                    signals = self._container.resolve(AppSignals)
                    signals.status_message.emit(
                        f"PRINT SELECTED PRODUCTS abgebrochen: {block.sku} wurde nicht konfiguriert.",
                        8000,
                    )
                    return
                job = prepare_piece_pdf_print(
                    self,
                    self._container,
                    piece=block,
                    copies=qty,
                    wait=True,
                    catalog_settings_refreshed=catalog_settings_refreshed,
                )
                if job is None:
                    signals = self._container.resolve(AppSignals)
                    signals.status_message.emit(
                        f"PRINT SELECTED PRODUCTS abgebrochen: {block.sku} ist nicht druckbereit.",
                        8000,
                    )
                    return
                prepared_jobs.append((block, qty, job))

        if not prepared_jobs:
            return

        self._btn_print_all_products.setEnabled(False)
        total_copies = sum(qty for _block, qty, _job in prepared_jobs)
        signals = self._container.resolve(AppSignals)
        signals.status_message.emit(
            f"PRINT SELECTED PRODUCTS gestartet: {len(prepared_jobs)} Produkt(e), {total_copies}x.",
            5000,
        )

        def worker_job() -> dict[str, object]:
            engine: PrintDecisionEngine = self._container.resolve(PrintDecisionEngine)
            inventory: InventoryService = self._container.resolve(InventoryService)
            batch = InvoiceProductPrintController(engine, inventory).execute_many(prepared_jobs)
            return {
                "sku": f"{len(batch.printed)} Produkt(e)",
                "quantity": total_copies,
                "stock_warning": "\n".join(batch.warnings),
                "claim_warning": "; ".join(batch.claim_warnings),
                "printed": ", ".join(batch.printed),
                "print_all_key": products_key,
            }

        self._product_print_worker = BackgroundWorker(worker_job)
        self._product_print_worker.signals.result.connect(self._on_product_print_result)
        self._product_print_worker.signals.result.connect(self._on_print_all_open_products_result)
        self._product_print_worker.signals.error.connect(self._on_product_print_error)
        self._product_print_worker.signals.finished.connect(self._on_product_print_finished)
        self._product_print_worker.start()

    def _on_print_all_open_products_result(self, payload: object) -> None:
        if isinstance(payload, dict) and isinstance(payload.get("print_all_key"), tuple):
            self._last_print_all_products_key = payload["print_all_key"]

    def _build_open_print_product_row(self, item: PrintProductAggregate) -> QWidget:
        row = QWidget()
        row.setStyleSheet(
            f"QWidget {{ background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 4px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        layout = QHBoxLayout(row)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(6)

        checkbox = QCheckBox()
        checkbox.setFixedWidth(28)
        checkbox.setChecked(self._open_product_checks.get(self._open_product_check_key(item), True))
        checkbox.setToolTip("Produkt in PRINT SELECTED PRODUCTS einbeziehen")
        checkbox.setStyleSheet("QCheckBox { background: transparent; border: none; }")
        checkbox.stateChanged.connect(
            lambda state, aggregate=item: self._on_open_product_check_changed(
                aggregate,
                state == Qt.CheckState.Checked.value,
            )
        )
        layout.addWidget(checkbox)

        qty_input = QSpinBox()
        qty_input.setRange(0, 999)
        qty_input.setValue(self._open_product_quantity(item))
        qty_input.setFixedWidth(54)
        qty_input.setEnabled(self._print_allowed)
        qty_input.setToolTip(
            "Offene Druckmenge. Manuelle Korrekturen bleiben relativ; später erkannte Stücke werden addiert."
        )
        qty_input.valueChanged.connect(
            lambda value, aggregate=item: self._on_open_product_quantity_changed(aggregate, value)
        )
        layout.addWidget(qty_input)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)

        sku_clean = str(item.sku or "").strip().upper()
        raw_title = str(item.title or item.sku or "Unbenanntes Produkt")
        prepared_block = self._open_product_prepared_blocks.get(
            self._open_product_check_key(item)
        )
        resolved_title = str(prepared_block.name or raw_title) if prepared_block is not None else raw_title
        title = QLabel(resolved_title)
        title.setWordWrap(True)
        title.setStyleSheet("color: #ffffff; font-weight: 700;")
        text_col.addWidget(title)
        if resolved_title != raw_title:
            sub = QLabel(f"Kundenangabe: {raw_title}")
            sub.setWordWrap(True)
            sub.setStyleSheet("color: #94a3b8; font-size: 11px; font-style: italic;")
            text_col.addWidget(sub)
        description_text = self._open_product_description(item)
        if description_text:
            description = QLabel(description_text)
            description.setWordWrap(True)
            description.setStyleSheet("color: #cbd5e1; font-size: 11px;")
            text_col.addWidget(description)
        policy_block = self._piece_block_from_open_product(item)
        if item.ordered_quantity is not None and item.disposition:
            suggested = max(0, int(item.print_quantity or 0))
            plan_hint = QLabel(
                f"Bestand (nur Hinweis): bestellt {item.ordered_quantity} · "
                f"aus Lager {item.from_stock} · Druckvorschlag {suggested} · "
                f"{item.disposition}"
            )
            plan_hint.setWordWrap(True)
            plan_hint.setStyleSheet("color: #a7f3d0; font-size: 11px;")
            text_col.addWidget(plan_hint)
            allocation_hint = QLabel(
                f"Im Lager: {item.on_hand if item.on_hand is not None else '?'} · "
                f"bereits für andere offene Vorgänge eingeplant: {item.planned_for_other}"
            )
            allocation_hint.setWordWrap(True)
            allocation_hint.setStyleSheet("color: #93c5fd; font-size: 11px;")
            text_col.addWidget(allocation_hint)
        if policy_block.stock_status is not None:
            stock_hint = QLabel(policy_block.stock_label)
            stock_hint.setWordWrap(True)
            stock_hint.setStyleSheet("color: #fbbf24; font-size: 11px;")
            text_col.addWidget(stock_hint)
        layout.addLayout(text_col, stretch=1)

        sku_label = QLabel(sku_clean or "-")
        sku_label.setStyleSheet("color: #93c5fd; font-size: 10px;")
        sku_label.setMinimumWidth(60)
        layout.addWidget(sku_label)

        if sku_clean == "XW-010":
            add_unreleased_btn = QPushButton("+")
            add_unreleased_btn.setFixedSize(22, 22)
            add_unreleased_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            add_unreleased_btn.setToolTip("Unreleased-Produkt erfassen & Druckplan festlegen")
            add_unreleased_btn.setStyleSheet(
                "QPushButton {"
                "  background-color: #16a34a;"
                "  color: #ffffff;"
                "  border: none;"
                "  border-radius: 11px;"
                "  font-size: 15px;"
                "  font-weight: 700;"
                "  padding: 0 0 2px 0;"
                "}"
                "QPushButton:hover {"
                "  background-color: #22c55e;"
                "}"
                "QPushButton:pressed {"
                "  background-color: #15803d;"
                "}"
            )
            add_unreleased_btn.clicked.connect(
                lambda _checked=False, aggregate=item: self._on_add_unreleased_from_item(aggregate)
            )
            layout.addWidget(add_unreleased_btn)

        action = QToolButton()
        action.setFixedSize(28, 26)
        # The button also owns the print-settings context menu.  It must remain
        # interactive even when stock suggests zero copies or no printer is
        # currently ready.
        action.setEnabled(True)
        action.setStyleSheet(
            f"QToolButton {{ background-color: {RAISED}; border: 1px solid {BORDER}; border-radius: 4px; }}"
            f"QToolButton:hover {{ background-color: {SELECTION}; border-color: {ACCENT}; }}"
            f"QToolButton:disabled {{ background-color: {SURFACE}; border-color: {BORDER}; }}"
        )
        # Right-click always reaches the print settings, even once a plan exists.
        action.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        action.customContextMenuRequested.connect(
            lambda _pos, aggregate=item: self._on_open_product_manage_clicked(aggregate)
        )
        if self._open_print_product_ready(item):
            action.setIcon(QIcon(str(Path(__file__).resolve().parents[5] / "icons" / "print.png")))
            action.setToolTip(
                "Linksklick: Druckplan ohne Rueckfrage ausfuehren\n"
                "Rechtsklick: Druckeinstellungen oeffnen"
            )
            action.clicked.connect(
                lambda _checked=False, aggregate=item, button=action: self._on_open_product_print_clicked(
                    aggregate,
                    button,
                )
            )
        else:
            action.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView))
            action.setToolTip("Druckplan/PDF fuer dieses Produkt einrichten")
            action.clicked.connect(lambda _checked=False, aggregate=item: self._on_open_product_manage_clicked(aggregate))
        layout.addWidget(action)
        return row

    @staticmethod
    def _open_product_description(item: PrintProductAggregate) -> str:
        desc_raw = str(item.description or "").strip()
        desc_parts = [part.strip() for part in desc_raw.split("|") if part.strip()]
        desc_parts = [part for part in desc_parts if "rabatt" not in part.casefold()]
        normalized_parts: list[str] = []
        for part in desc_parts:
            prefix, separator, value = part.partition(":")
            if separator and prefix.strip().casefold() == "besetzung":
                part = value.strip()
            if part:
                normalized_parts.append(part)
        desc_parts = normalized_parts
        if str(item.sku or "").strip().upper() == "XW-010":
            cleaned_parts: list[str] = []
            for part in desc_parts:
                normalized = part.casefold()
                if "name des stückes" in normalized or "name des stueckes" in normalized:
                    # The individual piece title is already the row heading.
                    note_marker = "sonstige bemerkungen:"
                    note_index = normalized.find(note_marker)
                    if note_index < 0:
                        continue
                    part = part[note_index + len(note_marker):].strip()
                prefix, separator, value = part.partition(":")
                if separator and "sonstige bemerkungen" in prefix.casefold():
                    part = value.strip()
                if part:
                    cleaned_parts.append(part)
            desc_parts = cleaned_parts
        if desc_parts:
            return " | ".join(desc_parts)
        if str(item.sku or "").strip().upper() == "XW-010":
            return ""
        category = str(getattr(item, "category_label", "") or "").strip()
        return category

    def _plain_open_print_product_line(self, item: PrintProductAggregate) -> str:
        plan = ""
        if item.ordered_quantity is not None and item.disposition:
            suggested = max(0, int(item.print_quantity or 0))
            plan = (
                f" bestellt {item.ordered_quantity}, aus Lager {item.from_stock}, "
                f"bereits eingeplant {item.planned_for_other}, "
                f"Druckvorschlag {suggested} ({item.disposition}; nur Hinweis)"
            )
        return (
            f"{max(0, int(item.quantity or 0))}x "
            f"{str(item.title or item.sku or 'Unbenanntes Produkt').strip()} "
            f"{str(item.sku or '-').strip()} "
            f"{self._open_product_description(item)}{plan}"
        )

    def _open_print_product_ready(self, item: PrintProductAggregate) -> bool:
        return self._open_product_ready_cache.get(self._open_product_check_key(item), False)

    def _resolve_open_print_product_ready(self, item: PrintProductAggregate) -> bool:
        try:
            catalog: ProductCatalogService = self._container.resolve(ProductCatalogService)
            config = catalog.resolve_print_config(item.sku, title=item.title)
        except Exception as exc:  # noqa: BLE001 - invalid config should show settings.
            logger.debug("Open print product config lookup failed sku=%s: %s", item.sku, exc)
            return False
        path = str(config.get("path") or "").strip()
        plan = config.get("print_plan")
        profile_id = str(config.get("profile_id") or "").strip()
        if not path or not Path(path).exists():
            return False
        return bool(profile_id or (isinstance(plan, list) and any(isinstance(entry, dict) for entry in plan)))

    def _piece_block_from_open_product(self, item: PrintProductAggregate) -> PieceBlock:
        return self._open_product_prepared_blocks.get(
            self._open_product_check_key(item), self._basic_piece_block_from_open_product(item)
        )

    def _basic_piece_block_from_open_product(self, item: PrintProductAggregate) -> PieceBlock:
        sku = str(item.sku or "").strip().upper()
        title = str(item.title or "").strip() or sku
        description = str(item.description or "").strip()
        block = PieceBlock(
            sku=sku,
            name=title,
            qty_needed=max(0, int(item.quantity or 0)),
            note=description,
            is_unreleased=True,
            stock_status=None,
        )
        return block

    def _resolve_piece_block_from_open_product(self, item: PrintProductAggregate) -> PieceBlock:
        key = self._open_product_check_key(item)
        return self._resolve_piece_blocks_from_open_products([item]).get(
            key, self._basic_piece_block_from_open_product(item)
        )

    def _resolve_piece_blocks_from_open_products(
        self, items: list[PrintProductAggregate]
    ) -> dict[tuple[str, str, str], PieceBlock]:
        blocks: dict[tuple[str, str, str], PieceBlock] = {}
        sku_keys: dict[tuple[str, str, str], str] = {}
        catalog: ProductCatalogService | None = None
        hub: InventoryV2Service | None = None
        try:
            catalog = self._container.resolve(ProductCatalogService)
        except Exception as exc:  # noqa: BLE001 - legacy configuration remains usable.
            logger.debug("Open print product catalog unavailable: %s", exc)
        try:
            hub = self._container.resolve(InventoryV2Service)
        except Exception as exc:  # noqa: BLE001 - legacy configuration remains usable.
            logger.debug("Open print product inventory service unavailable: %s", exc)

        if catalog is not None:
            try:
                catalog.warm_hub_products([item.sku for item in items])
            except Exception as exc:  # noqa: BLE001 - individual lookup remains the fallback.
                logger.debug("Open print product batch catalog lookup failed: %s", exc)

        for item in items:
            key = self._open_product_check_key(item)
            block = self._basic_piece_block_from_open_product(item)
            blocks[key] = block
            try:
                if catalog is None:
                    continue
                block = resolve_piece_print_config(catalog, block)
                blocks[key] = block
                if block.product is None or block.product.is_digital:
                    continue
                if hub is None:
                    self._apply_open_product_cached_stock(block)
                    continue
                sku_keys[key] = block.sku
            except Exception as exc:  # noqa: BLE001 - fall back to cached sevDesk stock.
                logger.debug("Open print product catalog lookup failed sku=%s: %s", block.sku, exc)
                self._apply_open_product_cached_stock(block)

        if catalog is not None:
            catalog.clear_warmed_hub_products()

        if hub is not None and sku_keys:
            try:
                resolved_by_sku = hub.resolve_variants_by_skus(list(sku_keys.values()))
                variant_ids = {
                    key: resolved_by_sku[sku.strip().upper()].variant.id
                    for key, sku in sku_keys.items()
                    if sku.strip().upper() in resolved_by_sku
                }
                stock_by_variant = hub.variant_on_hand_many(list(variant_ids.values()))
            except Exception as exc:  # noqa: BLE001 - preserve cached-stock fallback.
                logger.debug("Open print product batch variant/stock lookup failed: %s", exc)
                for key in sku_keys:
                    self._apply_open_product_cached_stock(blocks[key])
            else:
                for key, variant_id in variant_ids.items():
                    block = blocks[key]
                    product = block.product
                    on_hand = stock_by_variant.get(variant_id)
                    if product is None or on_hand is None:
                        continue
                    block.stock_status = StockStatus(
                        sku=block.sku,
                        product_name=product.name,
                        is_digital=False,
                        on_hand=on_hand,
                        min_stock_target=product.print_rule.min_stock_target,
                        reprint_batch_qty=product.print_rule.reprint_batch_qty,
                    )
        return blocks

    def _apply_open_product_cached_stock(self, block: PieceBlock) -> None:
        product = block.product
        if product is None or product.is_digital:
            return
        part_id = str(product.sevdesk_part_id or "").strip()
        if not part_id:
            return
        try:
            parts: PartClient = self._container.resolve(PartClient)
            cached_stock = parts.get_cached_part_stock(part_id)
        except Exception as exc:  # noqa: BLE001 - cached stock is optional display data.
            logger.debug("Open print product cached stock lookup failed sku=%s: %s", block.sku, exc)
            return
        if cached_stock is not None:
            block.stock_status = StockStatus(
                sku=block.sku,
                product_name=product.name,
                is_digital=False,
                on_hand=int(cached_stock),
                min_stock_target=product.print_rule.min_stock_target,
                reprint_batch_qty=product.print_rule.reprint_batch_qty,
            )

    def _on_open_product_manage_clicked(self, item: PrintProductAggregate) -> None:
        from xw_office.ui.modules.rechnungen.print_dialog import _configure_missing_piece_print

        block = self._piece_block_from_open_product(item)
        signals: AppSignals = self._container.resolve(AppSignals)
        if _configure_missing_piece_print(self, self._container, block):
            if self._start_product_print_running:
                feedback = (
                    f"Druckplan für {block.sku} gespeichert. Er gilt ab dem nächsten noch nicht "
                    "gestarteten Druckauftrag; ein bereits laufender Druck bleibt unverändert."
                )
            elif self._start_workflow_running:
                feedback = (
                    f"Druckplan für {block.sku} gespeichert. Er gilt für die nächste manuelle "
                    "Druckaktion; START läuft unabhängig weiter."
                )
            else:
                feedback = f"Druckplan für {block.sku} gespeichert und ab der nächsten Druckaktion aktiv."
            self._set_open_products_feedback(feedback)
            signals.status_message.emit(feedback, 8000)
        else:
            feedback = f"Druckplan für {block.sku} nicht geändert."
            self._set_open_products_feedback(feedback)
            signals.status_message.emit(feedback, 5000)
        self._refresh_open_invoice_overview()

    def _on_open_product_print_clicked(
        self,
        item: PrintProductAggregate,
        button: QToolButton | None = None,
    ) -> None:
        requested_quantity = self._open_product_quantity(item)
        block = self._piece_block_from_open_product(item)
        quantity = requested_quantity
        if quantity <= 0:
            self._container.resolve(AppSignals).status_message.emit(
                f"{item.sku}: Menge ist 0 – kein Druckauftrag gestartet.",
                5000,
            )
            return
        if not self._print_allowed:
            self._container.resolve(AppSignals).status_message.emit(
                f"{item.sku}: Drucker derzeit nicht bereit; "
                "Druckeinstellungen sind per Rechtsklick erreichbar.",
                7000,
            )
            return
        self._on_product_print_clicked(
            block,
            quantity,
            on_accepted=(lambda: self._show_toolbutton_print_confirmation(button)) if button is not None else None,
        )

    def _show_toolbutton_print_confirmation(self, button: QToolButton) -> None:
        try:
            button.setEnabled(False)
            button.setIcon(QIcon())
            button.setText("✓")
            button.setStyleSheet(
                "QToolButton { background-color: #15803d; color: white; border: 1px solid #22c55e; "
                "border-radius: 4px; font-weight: 800; font-size: 16px; }"
            )
        except RuntimeError:
            return

        def restore() -> None:
            try:
                button.setText("")
                button.setIcon(QIcon(str(Path(__file__).resolve().parents[5] / "icons" / "print.png")))
                button.setStyleSheet(
                    f"QToolButton {{ background-color: {RAISED}; border: 1px solid {BORDER}; border-radius: 4px; }}"
                    f"QToolButton:hover {{ background-color: {SELECTION}; border-color: {ACCENT}; }}"
                    f"QToolButton:disabled {{ background-color: {SURFACE}; border-color: {BORDER}; }}"
                )
                # The settings context menu must remain reachable even when a
                # printer goes offline after the print confirmation.
                button.setEnabled(True)
            except RuntimeError:
                return

        QTimer.singleShot(4000, restore)

    @staticmethod
    def _format_open_print_products(overview: OpenInvoiceOverview) -> str:
        style = (
            "<style>"
            "body { color: #e2e8f0; font-family: 'Segoe UI', sans-serif; font-size: 12px; }"
            "table { width: 100%; border-collapse: collapse; }"
            "td { vertical-align: top; padding: 3px 0; }"
            "td.qty { width: 56px; color: #e2e8f0; font-weight: 600; white-space: nowrap; }"
            "td.main { padding-right: 10px; }"
            "td.sku { width: 110px; color: #93c5fd; white-space: nowrap; text-align: right; }"
            "div.title { font-weight: 700; color: #ffffff; }"
            "div.desc { margin-top: 1px; color: #cbd5e1; font-size: 11px; }"
            "div.msg { color: #cbd5e1; }"
            "</style>"
        )
        if overview.unknown and not overview.print_products:
            return f"{style}<div class='msg'>Print-Produkte werden ermittelt...</div>"
        if not overview.print_products:
            return f"{style}<div class='msg'>Keine physischen Print-Produkte in den offenen Rechnungen gefunden.</div>"
        rows: list[str] = []
        for item in overview.print_products:
            title_raw = str(item.title or "").strip() or str(item.sku or "").strip() or "Unbenanntes Produkt"
            desc_raw = RechnungenView._open_product_description(item)
            sku_raw = str(item.sku or "").strip() or "-"
            rows.append(
                "<tr>"
                f"<td class='qty'>{max(1, int(item.quantity))}x</td>"
                "<td class='main'>"
                f"<div class='title'>{html.escape(title_raw)}</div>"
                f"<div class='desc'>{html.escape(desc_raw)}</div>"
                "</td>"
                f"<td class='sku'>{html.escape(sku_raw)}</td>"
                "</tr>"
            )
        if overview.unknown:
            rows.append("<tr><td colspan='3'><div class='desc'>Weitere Print-Produkte werden noch ermittelt.</div></td></tr>")
        return f"{style}<table>{''.join(rows)}</table>"

    def _warm_wix_context_for_summaries(self, summaries: list[InvoiceSummary]) -> None:
        """Prefetch full Wix contexts without delaying the invoice list.

        Visible rows are warmed in bounded batches so row-to-row selection in
        the right-hand panel is fast without flooding the Wix API.
        """
        if self._shutting_down:
            return
        service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
        added = 0
        prioritized = self._prioritize_summaries_for_background_prefetch(summaries)
        for summary in prioritized[:_WIX_WARM_QUEUE_LIMIT]:
            ref = str(summary.order_reference or "").strip()
            if not ref or ref in self._wix_warm_queue or ref in self._wix_warm_inflight_refs:
                continue
            if (
                self._get_cached_wix_context(ref) is not None
                and service.get_cached_invoice_list_hints(ref) is not None
            ):
                continue
            self._wix_warm_queue.append(ref)
            added += 1
            if len(self._wix_warm_queue) >= _WIX_WARM_QUEUE_LIMIT:
                break
        if added:
            logger.info(
                "Wix context warmup queued refs=%s pending=%s",
                added,
                len(self._wix_warm_queue),
            )
        self._start_next_wix_warm_batch()

    def _start_next_wix_warm_batch(self) -> None:
        if self._shutting_down:
            return
        if not self._can_run_wix_warm_job():
            return
        if self._wix_warm_timer.isActive():
            return
        if not self._wix_warm_queue:
            return
        self._wix_warm_timer.start(_WIX_WARM_IDLE_DELAY_MS)

    def _launch_next_wix_warm_batch(self) -> None:
        """Run one speculative Wix context only after a short idle window."""
        if self._shutting_down or not self._can_run_wix_warm_job():
            return
        refs = self._wix_warm_queue[:_WIX_WARM_BATCH_SIZE]
        if not refs:
            return
        del self._wix_warm_queue[:_WIX_WARM_BATCH_SIZE]
        self._wix_warm_inflight_refs = set(refs)
        self._wix_warm_started_at = time.perf_counter()
        logger.info("Wix context warmup start refs=%s pending=%s", len(refs), len(self._wix_warm_queue))
        def run_batch(token: CancelToken) -> list[dict[str, object]]:
            return self._run_wix_warm_batch(tuple(refs), token)

        handle = self._background_jobs.submit_callable(
            queue="network-background",
            priority=_PRIORITY_WIX_WARMUP,
            key="wix-warmup",
            fn=run_batch,
            on_result=self._on_wix_warm_result,
            on_error=self._on_wix_warm_error,
            on_finished=self._on_wix_warm_finished,
            owner=self,
            replace="coalesce_pending",
            can_start=self._can_run_wix_warm_job,
        )
        self._wix_warm_handle = handle
        self._wix_warm_worker = handle.worker

    def _can_run_wix_warm_job(self) -> bool:
        if self._shutting_down or self._start_workflow_running:
            return False
        if self._wix_warm_worker is not None and self._wix_warm_worker.isRunning():
            return False
        if self._wix_context_worker is not None and self._wix_context_worker.isRunning():
            return False
        return True

    def _run_wix_warm_batch(self, refs: tuple[str, ...], token: CancelToken) -> list[dict[str, object]]:
        token.raise_if_cancelled()
        wix_client: WixOrdersClient = self._container.resolve(WixOrdersClient)
        if not wix_client.has_credentials():
            return [
                {
                    "reference": ref,
                    "status": "Kein Wix-API-Key konfiguriert.",
                    "meta": {},
                    "items": [],
                    "patch": self._blank_hint_patch(),
                }
                for ref in refs
            ]

        engine: PrintDecisionEngine = self._container.resolve(PrintDecisionEngine)
        invoice_service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
        rows: list[dict[str, object]] = []
        for ref in refs:
            token.raise_if_cancelled()
            try:
                # All three operations share WixOrdersClient's persistent
                # read-through cache, so only the first one can hit Wix.
                meta = self._resolve_wix_order_summary(wix_client, ref, token)
                token.raise_if_cancelled()
                wix_items = self._fetch_wix_order_line_items(wix_client, ref, token)
                token.raise_if_cancelled()
                pieces = engine.get_piece_blocks(wix_items, invoice_ref=ref)
                token.raise_if_cancelled()
                hints = invoice_service.resolve_invoice_list_hints(ref)
                rows.append(
                    {
                        "reference": ref,
                        "status": "" if meta else "Wix-Order nicht gefunden",
                        "meta": meta if isinstance(meta, dict) else {},
                        "items": pieces,
                        "patch": hints.as_row_patch(),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - warmup must not affect the list.
                if token.cancelled:
                    raise
                logger.warning("Wix warmup failed ref=%s: %s", ref, exc)
                rows.append(
                    {
                        "reference": ref,
                        "status": f"Wix-Fehler: {exc}",
                        "meta": {},
                        "items": [],
                        "patch": self._blank_hint_patch(),
                    }
                )
        return rows

    def _on_wix_warm_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        rows = payload if isinstance(payload, list) else []
        elapsed_ms = int((time.perf_counter() - self._wix_warm_started_at) * 1000) if self._wix_warm_started_at else 0
        logger.info("Wix context warmup result refs=%s elapsed_ms=%s", len(rows), elapsed_ms)
        selected = self._selected_summary()
        selected_ref = selected.order_reference.strip() if selected is not None else ""
        for row in rows:
            data = row if isinstance(row, dict) else {}
            ref = str(data.get("reference") or "").strip()
            if not ref:
                continue
            status = str(data.get("status") or "").strip()
            raw_meta = data.get("meta")
            meta = (
                {str(key): str(value) for key, value in raw_meta.items()}
                if isinstance(raw_meta, dict)
                else {}
            )
            raw_items = data.get("items")
            items = [item for item in raw_items if isinstance(item, PieceBlock)] if isinstance(raw_items, list) else []
            raw_patch = data.get("patch")
            patch = (
                {str(key): value for key, value in raw_patch.items()}
                if isinstance(raw_patch, dict)
                else self._blank_hint_patch()
            )
            self._put_cached_wix_context(ref, status=status, meta=meta, items=items)
            self._apply_hint_patch_to_visible_rows(ref, patch)
            if ref == selected_ref and not status:
                self._on_wix_meta_loaded({**meta, "__requested_ref": ref})
                self._on_stuecke_loaded({"__requested_ref": ref, "items": items})

    def _on_wix_warm_error(self, exc: Exception) -> None:
        logger.warning("Wix context warmup failed: %s", exc)

    def _on_wix_warm_finished(self) -> None:
        self._wix_warm_worker = None
        self._wix_warm_handle = None
        self._wix_warm_inflight_refs.clear()
        if self._shutting_down:
            return
        self._start_next_wix_warm_batch()

    def _restart_hint_prefetch(self) -> None:
        self._hint_seq += 1
        service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
        draft_refs: list[str] = []
        seen: set[str] = set()
        for summary in self._prioritize_summaries_for_background_prefetch(self._summaries):
            ref = str(summary.order_reference or "").strip()
            if not ref or ref in seen:
                continue
            seen.add(ref)
            if ref in self._wix_warm_queue or ref in self._wix_warm_inflight_refs:
                continue
            if service.get_cached_invoice_list_hints(ref) is not None:
                continue
            if summary.status_code == 100:
                draft_refs.append(ref)
        self._hint_draft_queue = draft_refs
        # Historical rows receive hints on selection. Their speculative
        # background loading previously consumed several minutes after startup.
        self._hint_rest_queue = []
        self._hint_inflight_ref = ""
        self._start_next_hint_prefetch()

    def _prioritize_summaries_for_background_prefetch(
        self,
        summaries: list[InvoiceSummary],
    ) -> list[InvoiceSummary]:
        if not summaries:
            return []

        ordered_rows: list[int] = []
        seen_rows: set[int] = set()

        selected_row = self._table.selected_source_row()
        if selected_row is not None and 0 <= selected_row < len(summaries):
            ordered_rows.append(selected_row)
            seen_rows.add(selected_row)
            for delta in (1, -1, 2, -2):
                neighbor = selected_row + delta
                if 0 <= neighbor < len(summaries) and neighbor not in seen_rows:
                    ordered_rows.append(neighbor)
                    seen_rows.add(neighbor)

        for row in self._table.visible_source_rows(limit=_WIX_WARM_QUEUE_LIMIT):
            if 0 <= row < len(summaries) and row not in seen_rows:
                ordered_rows.append(row)
                seen_rows.add(row)

        for row, _summary in enumerate(summaries):
            if row not in seen_rows:
                ordered_rows.append(row)

        return [summaries[row] for row in ordered_rows if 0 <= row < len(summaries)]

    def _prioritize_hint_prefetch_for_summary(self, summary: InvoiceSummary) -> None:
        ref = str(summary.order_reference or "").strip()
        if (
            not ref
            or summary.status_code == 100
            or self._hint_draft_queue
            or ref in self._wix_warm_queue
            or ref in self._wix_warm_inflight_refs
        ):
            return
        service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
        if service.get_cached_invoice_list_hints(ref) is not None or ref == self._hint_inflight_ref:
            return
        if ref in self._hint_rest_queue:
            self._hint_rest_queue.remove(ref)
        self._hint_rest_queue.insert(0, ref)
        self._start_next_hint_prefetch()

    def _start_next_hint_prefetch(self) -> None:
        self._submit_side_job(
            coalesce_key="hint-prefetch",
            priority=_PRIORITY_HINT_PREFETCH,
            start_fn=self._create_next_hint_prefetch_worker,
        )

    def _create_next_hint_prefetch_worker(self) -> BackgroundWorker | None:
        if self._hint_worker is not None and self._hint_worker.isRunning():
            return None
        ref = ""
        if self._hint_draft_queue:
            ref = self._hint_draft_queue.pop(0)
        elif self._hint_rest_queue:
            ref = self._hint_rest_queue.pop(0)
        if not ref:
            self._hint_inflight_ref = ""
            return None
        seq = self._hint_seq
        self._hint_inflight_ref = ref

        def job() -> dict[str, object]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            hints = service.resolve_invoice_list_hints(ref)
            return {
                "seq": seq,
                "reference": ref,
                "patch": hints.as_row_patch(),
            }

        self._hint_worker = BackgroundWorker(job)
        self._hint_worker.signals.result.connect(self._on_hint_prefetch_result)
        self._hint_worker.signals.error.connect(self._on_hint_prefetch_error)
        self._hint_worker.signals.finished.connect(self._on_hint_prefetch_finished)
        return self._hint_worker

    def _on_hint_prefetch_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        seq = int(data.get("seq") or 0)
        if seq != self._hint_seq:
            return
        ref = str(data.get("reference") or "").strip()
        raw_patch = data.get("patch")
        patch = (
            {str(key): value for key, value in raw_patch.items()}
            if isinstance(raw_patch, dict)
            else self._blank_hint_patch()
        )
        self._apply_hint_patch_to_visible_rows(ref, patch)

    def _on_hint_prefetch_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        logger.warning("Invoice hint prefetch failed: %s", exc)

    def _on_hint_prefetch_finished(self) -> None:
        self._hint_worker = None
        self._hint_inflight_ref = ""
        if self._shutting_down:
            return
        self._start_next_hint_prefetch()

    def _apply_hint_patch_to_visible_rows(self, reference: str, patch: dict[str, object]) -> None:
        ref = str(reference or "").strip()
        if not ref:
            return
        normalized_patch = dict(self._blank_hint_patch())
        normalized_patch.update(patch or {})
        for row_index, summary in enumerate(self._summaries):
            if str(summary.order_reference or "").strip() != ref:
                continue
            self._table.update_source_row_data(row_index, normalized_patch)

    def _set_detail_actions_busy(self, message: str) -> None:
        self._overlay.show_with_message(message)
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()
        for button in (
            self._btn_print,
            self._btn_view,
            self._btn_open_sevdesk_invoice,
            self._btn_open_wix_order,
            self._btn_customer_mail,
            self._btn_send_invoice,
        ):
            button.setEnabled(False)
        for action in (
            self._print_invoice_action,
            self._print_label_action,
            self._print_plc_action,
            self._print_music_action,
            self._view_invoice_action,
            self._view_plc_action,
            self._view_customs_action,
        ):
            action.setEnabled(False)

    def _clear_detail_actions_busy(self) -> None:
        self._overlay.hide()
        self._update_plc_controls()

    def _apply_fulfillment_flags_to_row(self, invoice_id: str, flags: object) -> None:
        if not isinstance(flags, dict):
            return
        target_id = str(invoice_id or "").strip()
        if not target_id:
            return
        for row_index, summary in enumerate(self._summaries):
            if str(summary.id or "").strip() != target_id:
                continue
            self._table.update_source_row_data(
                row_index,
                {
                    "FULFILLMENT": "",
                    "__fulfillment__": dict(flags),
                    "__tooltip__FULFILLMENT": self._fulfillment_tooltip(flags),
                    "__align__FULFILLMENT": "center",
                },
            )
            selected = self._selected_summary()
            if selected is not None and str(selected.id or "").strip() == target_id:
                self._update_action_state()
            return

    @staticmethod
    def _fulfillment_tooltip(flags: dict[str, object]) -> str:
        tooltip = "Label | Rechnung | Produkt | Mail | Wix | Zahlung"
        if not bool(flags.get("product_applicable", flags.get("product_ready", False))):
            tooltip += "\nProdukt: nicht anwendbar"
        if not bool(flags.get("wix_applicable", flags.get("wix_fulfilled", False))):
            tooltip += "\nWix: nicht anwendbar"
        if not bool(flags.get("mail_applicable", True)):
            tooltip += "\nMail: nicht anwendbar"
        if not bool(flags.get("payment_applicable")):
            tooltip += "\nZahlung: nicht anwendbar"
        payment_warning = str(flags.get("payment_warning") or "").strip()
        if payment_warning and not bool(flags.get("payment_booked")):
            tooltip += f"\n\nZahlung: {payment_warning}"
        return tooltip

    def _on_print_clicked(self) -> None:
        if not self._print_allowed:
            return
        summary = self._require_selected_invoice()
        if summary is None:
            return
        if self._fulfillment_step_worker is not None and self._fulfillment_step_worker.isRunning():
            return

        self._set_detail_actions_busy("Rechnungsdruck laeuft...")

        def job() -> dict[str, object]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            flags = service.print_invoice_for_invoice(summary.id)
            return {
                "invoice_id": summary.id,
                "invoice": summary.invoice_number or summary.id,
                "flags": flags.as_row_payload(),
            }

        self._fulfillment_step_worker = BackgroundWorker(job)
        self._fulfillment_step_worker.signals.result.connect(self._on_direct_invoice_print_result)
        self._fulfillment_step_worker.signals.error.connect(self._on_direct_invoice_print_error)
        self._fulfillment_step_worker.signals.finished.connect(self._on_fulfillment_step_finished)
        self._fulfillment_step_worker.start()

    def _on_print_label_clicked(self) -> None:
        if not self._print_allowed:
            return
        summary = self._require_selected_invoice()
        if summary is None:
            return
        shipping_lines = self._current_shipping_lines()
        if len(shipping_lines) < 2:
            QMessageBox.information(
                self,
                "Labeldruck",
                "Bitte zuerst eine vollständige Lieferadresse mit mindestens zwei Zeilen eingeben.",
            )
            return
        if self._fulfillment_step_worker is not None and self._fulfillment_step_worker.isRunning():
            return

        self._set_detail_actions_busy("Labeldruck laeuft...")

        def job() -> dict[str, object]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            flags = service.print_label_for_invoice(summary.id, override_lines=shipping_lines)
            return {
                "invoice_id": summary.id,
                "invoice": summary.invoice_number or summary.id,
                "flags": flags.as_row_payload(),
            }

        self._fulfillment_step_worker = BackgroundWorker(job)
        self._fulfillment_step_worker.signals.result.connect(self._on_direct_label_print_result)
        self._fulfillment_step_worker.signals.error.connect(self._on_direct_label_print_error)
        self._fulfillment_step_worker.signals.finished.connect(self._on_fulfillment_step_finished)
        self._fulfillment_step_worker.start()

    def _on_custom_label_clicked(self) -> None:
        initial_lines = self._current_shipping_lines()
        if not initial_lines:
            selected = self._selected_summary()
            if selected is not None:
                initial_lines = list(self._shipping_address_overrides.get(selected.id, []))
        dlg = _CustomLabelDialog(self._container, initial_lines=initial_lines, parent=self)
        if not self._print_allowed:
            dlg._status.setText("Druckerstatus ist derzeit nicht bestaetigt. Druckversuch ist trotzdem moeglich.")  # noqa: SLF001
        dlg.exec()

    def _on_manual_plc_label_clicked(self) -> None:
        PlcLabelPrintDialog(self._container, None, self).exec()
        self._refresh_history_shipping_dates()

    def _on_plc_statistics_clicked(self) -> None:
        PlcStatisticsDialog(self._container, self).exec()

    def _on_print_plc_selected(self) -> None:
        self._run_selected_row_action("post")

    def _open_plc_post_popup(self, summary: InvoiceSummary) -> None:
        popup_started_at = time.perf_counter()
        if not self._plc_archive_index_ready:
            self._pending_plc_archive_popup = summary
            self._prime_plc_archive_index()
            signals: AppSignals = self._container.resolve(AppSignals)
            signals.status_message.emit("PLC-Archiv wird vorbereitet…", 2500)
            performance_metrics.record_elapsed("plc_click_to_index_wait_ms", popup_started_at)
            return
        archive_key = self._plc_archive_key(summary)
        archive_lookup = (
            self._plc_archive_lookup_cache.get(archive_key)
            if archive_key is not None
            else _PlcArchiveLookup(("", ""), -1, "", (), "", ())
        )
        if archive_lookup is None:
            self._pending_plc_archive_popup = summary
            if archive_key is not None:
                self._start_plc_archive_lookup(archive_key)
            archive_status_signals: AppSignals = self._container.resolve(AppSignals)
            archive_status_signals.status_message.emit("PLC-Archiv wird durchsucht...", 2500)
            return
        existing_label_path = archive_lookup.label_path
        performance_metrics.record_elapsed("plc_click_to_dialog_setup_ms", popup_started_at)
        if existing_label_path:
            existing_customs_path = archive_lookup.customs_path
            # The calibrated A5 derivative is generated only when the user
            # actually queues a customs reprint.  Parsing/regenerating PDFs
            # here delays the dialog shell on the Qt main thread.
            existing_customs_print_path = ""
            box = QMessageBox(self)
            box.setWindowTitle("PLC-Dokumente vorhanden")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("Für diese Rechnung existieren bereits lokale PLC-Dokumente.")
            archive_lines = [f"Label: {existing_label_path}"]
            if existing_customs_path:
                archive_lines.append(f"Zollformular (PLC-Original): {existing_customs_path}")
            if existing_customs_print_path:
                archive_lines.append(f"Zollformular (A5-Druck): {existing_customs_print_path}")
            box.setInformativeText(
                "Die archivierten PDFs können ohne neue PLC-Sendung erneut gedruckt werden.\n\n"
                + "\n".join(archive_lines)
            )
            reprint_label = "Beide PDFs erneut drucken" if existing_customs_path else "Label erneut drucken"
            reprint_btn = box.addButton(reprint_label, QMessageBox.ButtonRole.AcceptRole)
            open_btn = box.addButton("Label-PDF öffnen", QMessageBox.ButtonRole.ActionRole)
            customs_open_btn = None
            customs_print_open_btn = None
            if existing_customs_path:
                customs_open_btn = box.addButton("Zoll-Original öffnen", QMessageBox.ButtonRole.ActionRole)
            if existing_customs_print_path:
                customs_print_open_btn = box.addButton(
                    "Zoll-A5 öffnen",
                    QMessageBox.ButtonRole.ActionRole,
                )
            new_btn = box.addButton("Neues Label erstellen", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(reprint_btn)
            box.exec()
            clicked = box.clickedButton()
            if clicked is reprint_btn:
                reference = str(summary.order_reference or summary.invoice_number or summary.id or "").strip()
                self._reprint_archived_plc_documents(
                    existing_label_path,
                    existing_customs_print_path or existing_customs_path,
                    reference,
                )
                return
            if clicked is open_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(existing_label_path))
                return
            if customs_open_btn is not None and clicked is customs_open_btn and existing_customs_path:
                QDesktopServices.openUrl(QUrl.fromLocalFile(existing_customs_path))
                return
            if (
                customs_print_open_btn is not None
                and clicked is customs_print_open_btn
                and existing_customs_print_path
            ):
                QDesktopServices.openUrl(QUrl.fromLocalFile(existing_customs_print_path))
                return
            if clicked is not new_btn:
                return

        selected = self._selected_summary()
        if selected is not None and selected.id == summary.id:
            address_lines = self._current_shipping_lines()
        else:
            address_lines = list(self._shipping_address_overrides.get(summary.id, []))
        dlg = PlcLabelPrintDialog(
            self._container,
            summary,
            self,
            address_override_lines=address_lines,
        )
        dlg.exec()
        self._refresh_history_shipping_dates()
        self._plc_archive_generation += 1
        if self._plc_archive_lookup_handle is not None:
            self._plc_archive_lookup_handle.cancel()
        self._plc_archive_lookup_handle = None
        self._plc_archive_lookup_pending_key = None
        self._plc_archive_lookup_cache.clear()
        self._plc_archive_index_ready = False
        self._prime_plc_archive_index()
        # The dialog can create a versioned packlist while this invoice stays
        # selected.  Refresh its document-menu state immediately on return.
        self._update_plc_controls()

    def _open_customs_declaration_dialog(self, summary: InvoiceSummary) -> None:
        """Create a new CN23 from the selected Wix order without label printing."""
        selected = self._selected_summary()
        if selected is not None and selected.id == summary.id:
            address_lines = self._current_shipping_lines()
        else:
            address_lines = list(self._shipping_address_overrides.get(summary.id, []))
        dlg = PlcLabelPrintDialog(
            self._container,
            summary,
            self,
            address_override_lines=address_lines,
            customs_only=True,
        )
        dlg.exec()
        self._update_plc_controls()

    def _on_print_music_clicked(self) -> None:
        if not self._print_allowed:
            return
        if self._require_selected_invoice() is None:
            return
        if self._product_print_worker is not None and self._product_print_worker.isRunning():
            return
        from xw_office.ui.modules.rechnungen.product_print_controller import (
            InvoiceProductPrintController,
        )
        from xw_office.ui.modules.rechnungen.print_dialog import (
            prepare_piece_pdf_print,
            warmed_product_catalog_for_print,
        )

        selected_jobs: list[tuple[PieceBlock, int, Callable[[], None]]] = []
        skipped: list[str] = []
        selected_rows = [row for row in self._piece_model.rows() if row[2]]
        with warmed_product_catalog_for_print(
            self,
            self._container,
            [block for block, _qty, _selected in selected_rows],
        ) as catalog_settings_refreshed:
            for block, qty, _selected_for_print in selected_rows:
                qty = max(1, int(qty or self._default_piece_print_qty(block)))
                if not block.has_direct_print_config:
                    skipped.append(block.sku)
                    continue
                job = prepare_piece_pdf_print(
                    self,
                    self._container,
                    piece=block,
                    copies=qty,
                    catalog_settings_refreshed=catalog_settings_refreshed,
                )
                if job is None:
                    skipped.append(block.sku)
                    continue
                selected_jobs.append((block, qty, job))

        if not selected_jobs:
            message = "Keine druckfaehigen Produkte fuer diese Rechnung gefunden."
            if skipped:
                message += "\n\nOhne vollstaendige Druckkonfiguration:\n" + ", ".join(skipped)
            QMessageBox.information(self, "Noten drucken", message)
            return

        row = self._table.selected_source_row()
        invoice_ref = ""
        if row is not None and 0 <= row < len(self._summaries):
            invoice_ref = self._summaries[row].invoice_number or self._summaries[row].id

        self._print_music_action.setEnabled(False)
        signals: AppSignals = self._container.resolve(AppSignals)
        total_copies = sum(qty for _block, qty, _job in selected_jobs)
        signals.status_message.emit(
            f"Notendruck fuer {len(selected_jobs)} Produkt(e) gestartet ({total_copies}x).",
            5000,
        )

        def worker_job() -> dict[str, object]:
            engine: PrintDecisionEngine = self._container.resolve(PrintDecisionEngine)
            inventory: InventoryService = self._container.resolve(InventoryService)
            batch = InvoiceProductPrintController(engine, inventory).execute_many(
                selected_jobs,
                invoice_ref=invoice_ref,
            )
            return {
                "sku": f"{len(batch.printed)} Produkt(e)",
                "quantity": total_copies,
                "stock_warning": "\n".join(batch.warnings),
                "claim_warning": "; ".join(batch.claim_warnings),
                "printed": ", ".join(batch.printed),
                "skipped": ", ".join(skipped),
            }

        self._product_print_worker = BackgroundWorker(worker_job)
        self._product_print_worker.signals.result.connect(self._on_product_print_result)
        self._product_print_worker.signals.error.connect(self._on_product_print_error)
        self._product_print_worker.signals.finished.connect(self._on_product_print_finished)
        self._product_print_worker.start()

    def _on_send_invoice_clicked(self) -> None:
        summary = self._require_selected_invoice()
        if summary is None:
            return
        if self._invoice_mail_worker is not None and self._invoice_mail_worker.isRunning():
            return
        answer = QMessageBox.question(
            self,
            "Rechnung senden",
            f"Rechnung {summary.invoice_number or summary.id} wirklich an den Kunden senden?\n\n"
            "Der Versand wird danach sofort gestartet.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self._set_detail_actions_busy("Rechnungsmail wird gesendet...")

        def job() -> dict[str, object]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            flags, recipient, subject = service.send_invoice_mail_for_invoice(summary)
            return {
                "invoice_id": summary.id,
                "invoice": summary.invoice_number or summary.id,
                "recipient": recipient,
                "subject": subject,
                "flags": flags.as_row_payload(),
            }

        self._invoice_mail_worker = BackgroundWorker(job)
        self._invoice_mail_worker.signals.result.connect(self._on_send_invoice_result)
        self._invoice_mail_worker.signals.error.connect(self._on_send_invoice_error)
        self._invoice_mail_worker.signals.finished.connect(self._on_send_invoice_finished)
        self._invoice_mail_worker.start()

    def _on_table_selection_changed(
        self,
        _selected: Any,
        _deselected: Any,
    ) -> None:
        self._refresh_detail_for_selection()

    def _on_table_clicked(self, index: Any) -> None:
        row = int(index.row()) if hasattr(index, "row") else -1
        if row < 0:
            return
        self._select_visible_table_row(row)

    def refresh_start_holds(self) -> None:
        """Refresh the compact START column without reading SettingsKV on the UI thread."""
        if self._shutting_down:
            return
        if self._start_hold_worker is not None:
            self._start_hold_refresh_pending = True
            return

        def job() -> object:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            return service.list_start_holds()

        self._start_hold_refresh_pending = False
        self._start_hold_worker_is_refresh = True
        self._start_hold_error = None
        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._apply_start_holds)
        worker.signals.error.connect(self._on_start_hold_worker_error)
        worker.signals.finished.connect(self._on_start_hold_worker_finished)
        self._start_hold_worker = worker
        worker.start()

    def _apply_start_holds(self, payload: object) -> None:
        if not isinstance(payload, dict):
            self._start_hold_error = RuntimeError("Ung\u00fcltige START-Haltepunkt-Antwort")
            return
        holds = payload
        existing_rows = self._table.source_rows_data()
        for row_index, summary in enumerate(self._summaries):
            if row_index < len(existing_rows) and existing_rows[row_index].get("__prepayment__"):
                continue
            hold = holds.get(str(summary.id))
            selectable = int(summary.status_code or 0) == 100 or hold is not None
            if hold is not None:
                reminder = (
                    " \u00b7 Wiedervorlage "
                    + ("f\u00e4llig: " if hold.review_due else "")
                    + hold.review_on
                    if hold.review_on else ""
                )
                detail = f"\n{hold.note}" if hold.note else ""
                tooltip = f"Zur\u00fcckgestellt: {hold.reason_label}{reminder}{detail}"
            else:
                tooltip = "F\u00fcr START freigegeben" if selectable else ""
            patch = {
                "__start_selectable__": selectable,
                "__start_checked__": selectable and hold is None,
                "__start_due__": bool(hold and hold.review_due),
                "__tooltip__START": tooltip,
            }
            self._table.update_source_row_data(row_index, patch)
            for loaded_row in self._loaded_rows:
                if str(loaded_row.get("ID") or "") == str(summary.id):
                    loaded_row.update(patch)

    def _toggle_start_hold(self, summary: InvoiceSummary, *, expected_checked: bool) -> None:
        if self._shutting_down:
            return
        if self._start_workflow_running:
            QMessageBox.information(
                self, "START-Freigabe", "START l\u00e4uft. Bitte zuerst STOP verwenden."
            )
            return
        if self._start_hold_worker is not None:
            return
        reason = note = review_on = ""
        if expected_checked:
            dialog = StartHoldDialog(
                invoice_label=summary.invoice_number or summary.order_reference or summary.id,
                parent=self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            reason, note, review_on = dialog.reason, dialog.note, dialog.review_on
        invoice_id = str(summary.id)
        status_code = int(summary.status_code or 0)

        def job() -> object:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            existing = service.get_start_hold(invoice_id)
            if (existing is None) != expected_checked:
                raise RuntimeError(
                    "Der Status wurde auf einem anderen PC ge\u00e4ndert. Bitte erneut klicken."
                )
            if existing is not None:
                service.release_invoice_for_start(
                    invoice_id, expected_updated_at=existing.updated_at,
                )
            elif status_code == 100:
                service.defer_invoice_from_start(
                    invoice_id, reason, note=note, review_on=review_on, expected_ready=True,
                )
            return service.list_start_holds()

        self._start_hold_error = None
        self._start_hold_worker_is_refresh = False
        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._apply_start_holds)
        worker.signals.error.connect(self._on_start_hold_worker_error)
        worker.signals.finished.connect(self._on_start_hold_worker_finished)
        self._start_hold_worker = worker
        worker.start()

    def _on_start_hold_worker_error(self, exc: Exception) -> None:
        self._start_hold_error = exc
        if not self._start_hold_worker_is_refresh:
            self._start_hold_refresh_pending = True

    def _on_start_hold_worker_finished(self) -> None:
        self._start_hold_worker = None
        self._start_hold_worker_is_refresh = False
        if self._start_hold_error is not None and not self._shutting_down:
            QMessageBox.warning(self, "START-Freigabe", str(self._start_hold_error))
        if self._start_hold_refresh_pending and not self._shutting_down:
            self._start_hold_refresh_pending = False
            self.refresh_start_holds()

    def _select_visible_table_row(self, row: int) -> None:
        if row < 0:
            return
        selection_model = self._table.selectionModel()
        selected_before = (
            [(int(index.row()), int(index.column())) for index in selection_model.selectedRows()]
            if selection_model is not None
            else []
        )
        self._table.selectRow(row)
        model = self._table.model()
        if model is not None:
            index = model.index(row, 0)
            if index.isValid():
                self._table.setCurrentIndex(index)
        self._table.viewport().update()
        selected_after = (
            [(int(index.row()), int(index.column())) for index in selection_model.selectedRows()]
            if selection_model is not None
            else []
        )
        if selected_after == selected_before:
            self._refresh_detail_for_selection()

    def _reflow_detail_actions(self) -> None:
        columns = 4 if self._detail_scroll.viewport().width() >= 420 else 3
        if columns == self._actions_columns:
            return
        self._actions_columns = columns
        layout = self._actions_layout
        buttons = (self._btn_print, self._btn_view, self._btn_open_sevdesk_invoice,
                   self._btn_open_wix_order, self._btn_customer_mail, self._btn_send_invoice,
                   self._btn_refunds, self._btn_multi_shipments, self._action_state, self._plc_last)
        for button in buttons:
            layout.removeWidget(button)
        layout.setColumnStretch(3, 1 if columns == 4 else 0)
        for col, action_widget in enumerate(buttons[:3]):
            layout.addWidget(action_widget, 0, col)
        if columns == 4:
            layout.addWidget(self._btn_open_wix_order, 0, 3)
            layout.addWidget(self._btn_customer_mail, 1, 0, 1, 2)
            layout.addWidget(self._btn_send_invoice, 1, 2)
            layout.addWidget(self._btn_refunds, 1, 3)
            layout.addWidget(self._btn_multi_shipments, 2, 0, 1, 4)
        else:
            layout.addWidget(self._btn_open_wix_order, 1, 0)
            layout.addWidget(self._btn_customer_mail, 1, 1)
            layout.addWidget(self._btn_send_invoice, 1, 2)
            layout.addWidget(self._btn_refunds, 2, 0)
            layout.addWidget(self._btn_multi_shipments, 2, 1, 1, 2)
        layout.addWidget(self._action_state, 4, 0, 1, columns)
        layout.addWidget(self._plc_last, 5, 0, 1, columns)

    def eventFilter(self, watched: Any, event: QEvent) -> bool:
        if (hasattr(self, "_detail_scroll") and watched is self._detail_scroll.viewport()
                and event.type() == QEvent.Type.Resize):
            self._reflow_detail_actions()
        if watched is self._table.viewport() and event.type() == QEvent.Type.Resize:
            self._update_customer_column_width()
        if watched is self._table.viewport() and isinstance(event, QHelpEvent):
            index = self._table.indexAt(event.pos())
            if index.isValid():
                rect = self._table.visualRect(index)
                if index.column() == _TABLE_COLUMNS.index("FULFILLMENT"):
                    row = index.data(Qt.ItemDataRole.UserRole)
                    flags = row.get("__fulfillment__", {}) if isinstance(row, dict) else {}
                    tip = self._fulfillment_delegate.tooltip_at_x(event.pos().x() - rect.x(), rect.width(), rect.height(), flags)
                    if tip:
                        QToolTip.showText(event.globalPos(), tip, self._table.viewport())
                        return True
                elif index.column() == _TABLE_COLUMNS.index("AKTIONEN"):
                    key = self._actions_delegate.visible_action_at_x(event.pos().x() - rect.x(), rect.width(), rect.height())
                    tip = {"post": "Post / PLC-Versandlabel", "customs": "Zollerklärung", "redelivery": "Nachlieferung"}.get(key, "")
                    if tip:
                        QToolTip.showText(event.globalPos(), tip, self._table.viewport())
                        return True
        if watched is self._table.viewport() and event.type() in (
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.Leave,
        ):
            if event.type() == QEvent.Type.Leave:
                self._table.viewport().unsetCursor()
                return super().eventFilter(watched, event)
            if isinstance(event, QMouseEvent):
                index = self._table.indexAt(event.position().toPoint())
                if index.isValid():
                    if event.type() == QEvent.Type.MouseButtonPress:
                        multi_select_modifier = event.modifiers() & (
                            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
                        )
                        if (
                            event.button() == Qt.MouseButton.LeftButton
                            and not multi_select_modifier
                        ):
                            self._select_visible_table_row(int(index.row()))
                        return super().eventFilter(watched, event)
                    actions_col = _TABLE_COLUMNS.index("AKTIONEN")
                    sevdesk_col = _TABLE_COLUMNS.index("sevDesk")
                    start_col = _TABLE_COLUMNS.index("START")
                    if event.type() == QEvent.Type.MouseMove:
                        if int(index.column()) == start_col:
                            row_data = index.data(Qt.ItemDataRole.UserRole)
                            self._table.viewport().setCursor(
                                Qt.CursorShape.PointingHandCursor
                                if isinstance(row_data, dict) and row_data.get("__start_selectable__")
                                else Qt.CursorShape.ArrowCursor
                            )
                        elif int(index.column()) == sevdesk_col:
                            rect = self._table.visualRect(index)
                            row_data = index.data(Qt.ItemDataRole.UserRole)
                            can_remove = bool(isinstance(row_data, dict) and row_data.get("__draft_remove_enabled__"))
                            hovered_remove = can_remove and self._sevdesk_delegate.hit_remove_action(
                                local_x=event.position().x() - rect.x(),
                                local_y=event.position().y() - rect.y(),
                                width=rect.width(),
                                height=rect.height(),
                            )
                            if hovered_remove:
                                self._table.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                            else:
                                self._table.viewport().unsetCursor()
                        elif int(index.column()) == actions_col:
                            rect = self._table.visualRect(index)
                            action = self._actions_delegate.visible_action_at_x(
                                local_x=event.position().x() - rect.x(),
                                width=rect.width(),
                                height=rect.height(),
                            )
                            if action:
                                self._table.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                            else:
                                self._table.viewport().unsetCursor()
                        else:
                            self._table.viewport().unsetCursor()
                        return super().eventFilter(watched, event)

                    self._select_visible_table_row(int(index.row()))
                    if int(index.column()) == start_col:
                        if event.button() != Qt.MouseButton.LeftButton:
                            return super().eventFilter(watched, event)
                        row_data = index.data(Qt.ItemDataRole.UserRole)
                        if isinstance(row_data, dict) and row_data.get("__start_selectable__"):
                            model = self._table.model()
                            source_index = model.mapToSource(index) if isinstance(model, QSortFilterProxyModel) else index
                            row = int(source_index.row())
                            if 0 <= row < len(self._summaries):
                                self._toggle_start_hold(
                                    self._summaries[row],
                                    expected_checked=bool(row_data.get("__start_checked__")),
                                )
                        return True
                    if int(index.column()) == sevdesk_col:
                        rect = self._table.visualRect(index)
                        row_data = index.data(Qt.ItemDataRole.UserRole)
                        can_remove = bool(isinstance(row_data, dict) and row_data.get("__draft_remove_enabled__"))
                        if can_remove and self._sevdesk_delegate.hit_remove_action(
                            local_x=event.position().x() - rect.x(),
                            local_y=event.position().y() - rect.y(),
                            width=rect.width(),
                            height=rect.height(),
                        ):
                            model = self._table.model()
                            source_index = model.mapToSource(index) if isinstance(model, QSortFilterProxyModel) else index
                            row = int(source_index.row())
                            if 0 <= row < len(self._summaries):
                                self._confirm_delete_draft(self._summaries[row])
                            return True
                    fulfillment_col = _TABLE_COLUMNS.index("FULFILLMENT")
                    if int(index.column()) == fulfillment_col:
                        rect = self._table.visualRect(index)
                        chip = self._fulfillment_delegate.chip_at_x(
                            local_x=event.position().x() - rect.x(),
                            width=rect.width(),
                            height=rect.height(),
                        )
                        if chip:
                            model = self._table.model()
                            source_index = model.mapToSource(index) if isinstance(model, QSortFilterProxyModel) else index
                            row = int(source_index.row())
                            if 0 <= row < len(self._summaries):
                                row_payload = self._table.selected_row_data() or {}
                                flags = row_payload.get("__fulfillment__")
                                self._run_fulfillment_chip_action(self._summaries[row], chip, flags)
                    if int(index.column()) == actions_col:
                        rect = self._table.visualRect(index)
                        action = self._actions_delegate.visible_action_at_x(
                            local_x=event.position().x() - rect.x(),
                            width=rect.width(),
                            height=rect.height(),
                        )
                        if action:
                            model = self._table.model()
                            source_index = model.mapToSource(index) if isinstance(model, QSortFilterProxyModel) else index
                            row = int(source_index.row())
                            if 0 <= row < len(self._summaries):
                                self._run_row_action(self._summaries[row], action)
                else:
                    self._table.viewport().unsetCursor()
        return super().eventFilter(watched, event)

    def _run_fulfillment_chip_action(
        self,
        summary: InvoiceSummary,
        chip: str,
        flags: object,
    ) -> None:
        if self._fulfillment_step_worker is not None and self._fulfillment_step_worker.isRunning():
            return

        payload = flags if isinstance(flags, dict) else {}
        applicable_key = {
            "product_ready": "product_applicable",
            "wix_fulfilled": "wix_applicable",
            "mail_sent": "mail_applicable",
            "payment_booked": "payment_applicable",
        }.get(chip)
        if applicable_key and not bool(payload.get(applicable_key, True)):
            return

        labels = {
            "label_printed": "Label",
            "invoice_printed": "Rechnung",
            "product_ready": "Produkt",
            "mail_sent": "Mail",
            "wix_fulfilled": "Wix",
            "payment_booked": "Zahlung",
        }
        self._set_detail_actions_busy(f"Retry {labels.get(chip, chip)} laeuft...")

        invoice_id = summary.id

        def job() -> dict[str, object]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            updated = service.retry_fulfillment_step(invoice_id, chip)
            payload = updated.as_row_payload() if hasattr(updated, "as_row_payload") else {}
            return {
                "invoice_id": invoice_id,
                "invoice": summary.invoice_number or summary.id,
                "chip": chip,
                "flags": payload,
            }

        self._fulfillment_step_worker = BackgroundWorker(job)
        self._fulfillment_step_worker.signals.result.connect(self._on_fulfillment_step_result)
        self._fulfillment_step_worker.signals.error.connect(self._on_fulfillment_step_error)
        self._fulfillment_step_worker.signals.finished.connect(self._on_fulfillment_step_finished)
        self._fulfillment_step_worker.start()

    def _on_fulfillment_step_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        invoice_id = str(data.get("invoice_id") or "").strip()
        invoice = str(data.get("invoice") or "—")
        chip = str(data.get("chip") or "")
        self._apply_fulfillment_flags_to_row(invoice_id, data.get("flags"))
        QMessageBox.information(
            self,
            "Fulfillment aktualisiert",
            f"Rechnung {invoice}: Schritt '{chip}' wurde erneut ausgeführt.",
        )

    def _on_fulfillment_step_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Fulfillment-Fehler",
            f"Schritt konnte nicht ausgeführt werden:\n\n{exc}",
        )

    def _on_fulfillment_step_finished(self) -> None:
        self._fulfillment_step_worker = None
        if not self._shutting_down:
            self._clear_detail_actions_busy()

    def _run_row_action(self, summary: InvoiceSummary, action: str) -> None:
        if action == "post":
            self._open_plc_post_popup(summary)
            return
        if action == "customs":
            self._open_customs_declaration_dialog(summary)
            return
        if action == "redelivery":
            self._open_redelivery_popup(summary)
            return
        # Kept for programmatic callers and the detail-panel buttons. These
        # actions are intentionally no longer painted in the table column.
        if action == "wix":
            self._open_wix_download_links(summary)
            return
        if action == "mail":
            self._open_customer_mail(summary)
            return

    def _open_redelivery_popup(self, summary: InvoiceSummary) -> None:
        if self._redelivery_prepare_worker is not None and self._redelivery_prepare_worker.isRunning():
            return
        self._set_detail_actions_busy("Nachlieferung wird vorbereitet...")

        def job() -> RedeliveryContext:
            service: CustomerAftercareRedeliveryService = self._container.resolve(
                CustomerAftercareRedeliveryService
            )
            return service.prepare_from_invoice(summary)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._show_redelivery_dialog)
        worker.signals.error.connect(self._on_redelivery_prepare_error)
        worker.signals.finished.connect(lambda: setattr(self, "_redelivery_prepare_worker", None))
        self._redelivery_prepare_worker = worker
        worker.start()

    def _show_redelivery_dialog(self, payload: object) -> None:
        if self._shutting_down:
            return
        self._clear_detail_actions_busy()
        if not isinstance(payload, RedeliveryContext):
            return
        dialog = RedeliveryDialog(
            payload.case,
            list(payload.items),
            address_lines=payload.address_lines,
            address_source=payload.address_source,
            parent=self,
        )
        dialog.exec()
        outcome = dialog.outcome()
        if outcome is not None and outcome.action == "save":
            self._apply_redelivery_outcome(payload, outcome)

    def _on_redelivery_prepare_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        self._clear_detail_actions_busy()
        QMessageBox.warning(self, "Nachlieferung", f"Rechnungskontext konnte nicht geladen werden:\n\n{exc}")

    def _apply_redelivery_outcome(
        self, context: RedeliveryContext, outcome: RedeliveryDialogOutcome
    ) -> None:
        if self._redelivery_apply_worker is not None and self._redelivery_apply_worker.isRunning():
            return
        self._set_detail_actions_busy("Nachlieferung wird gespeichert...")

        def job() -> object:
            repo: CustomerAftercareRepository = self._container.resolve(CustomerAftercareRepository)
            repo.replace_items(context.case.id, outcome.items)
            repo.update_case_details(
                context.case.id,
                note=outcome.note,
                address_lines=outcome.address_lines,
                address_source="manual" if outcome.address_lines != context.address_lines else context.address_source,
                shipping_mode=outcome.shipping_mode,
            )
            service: CustomerAftercareService = self._container.resolve(CustomerAftercareService)
            return service.confirm_manual_redelivery(
                context.case.id,
                shipping_mode=outcome.shipping_mode,
                note=outcome.note,
            )

        worker = BackgroundWorker(job)
        worker.signals.result.connect(lambda _payload: self._on_redelivery_applied())
        worker.signals.error.connect(self._on_redelivery_apply_error)
        worker.signals.finished.connect(lambda: setattr(self, "_redelivery_apply_worker", None))
        self._redelivery_apply_worker = worker
        worker.start()

    def _on_redelivery_applied(self) -> None:
        if self._shutting_down:
            return
        self._clear_detail_actions_busy()
        QMessageBox.information(
            self,
            "Nachlieferung gespeichert",
            "Die Nachlieferung wurde angelegt und wartet auf den gewählten Versandmodus.",
        )

    def _on_redelivery_apply_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        self._clear_detail_actions_busy()
        QMessageBox.warning(self, "Nachlieferung", f"Speichern fehlgeschlagen:\n\n{exc}")

    def _run_selected_row_action(self, action: str) -> None:
        summary = self._require_selected_invoice()
        if summary is not None:
            self._run_row_action(summary, action)

    def _confirm_delete_draft(self, summary: InvoiceSummary) -> None:
        if self._delete_draft_worker is not None and self._delete_draft_worker.isRunning():
            return
        if summary.status_code != _DRAFT_STATUS or str(summary.invoice_number or "").strip():
            return
        answer = QMessageBox.question(
            self,
            "Rechnungsentwurf löschen",
            "Rechnungsentwurf wirklich löschen?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self._overlay.show_with_message("Rechnungsentwurf wird gelöscht…")
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()

        def job() -> dict[str, str]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            service.delete_draft_invoice(summary.id)
            return {
                "label": str(summary.order_reference or summary.id or "").strip(),
            }

        self._delete_draft_worker = BackgroundWorker(job)
        self._delete_draft_worker.signals.result.connect(self._on_delete_draft_result)
        self._delete_draft_worker.signals.error.connect(self._on_delete_draft_error)
        self._delete_draft_worker.signals.finished.connect(self._on_delete_draft_finished)
        self._delete_draft_worker.start()

    def _on_delete_draft_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        label = str(data.get("label") or "Entwurf").strip() or "Entwurf"
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit(f"Entwurf gelöscht: {label}", 5000)
        self._reload_first_page()

    def _on_delete_draft_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Rechnungsentwurf löschen",
            f"Der Rechnungsentwurf konnte nicht gelöscht werden:\n\n{exc}",
        )

    def _on_delete_draft_finished(self) -> None:
        self._delete_draft_worker = None
        if not self._shutting_down:
            self._overlay.hide()

    @staticmethod
    def _plc_archive_key(summary: InvoiceSummary) -> tuple[str, str] | None:
        order_ref = str(summary.order_reference or "").strip()
        invoice_no = str(summary.invoice_number or summary.id or "").strip()
        return (order_ref, invoice_no) if order_ref and invoice_no else None

    def _start_plc_archive_lookup(self, key: tuple[str, str]) -> None:
        if self._plc_archive_lookup_pending_key == key:
            existing_handle = self._plc_archive_lookup_handle
            if existing_handle is not None and existing_handle.running:
                return
        order_ref, invoice_no = key
        generation = self._plc_archive_generation

        def job(token: CancelToken) -> _PlcArchiveLookup:
            token.raise_if_cancelled()
            label = self._plc_label_archive.find_for_invoice(
                order_reference=order_ref,
                invoice_number=invoice_no,
                refresh=False,
            )
            token.raise_if_cancelled()
            labels = self._plc_label_archive.find_all_for_invoice(
                order_reference=order_ref,
                invoice_number=invoice_no,
                refresh=False,
            )
            token.raise_if_cancelled()
            customs = self._plc_label_archive.find_customs_for_invoice(
                order_reference=order_ref,
                invoice_number=invoice_no,
                refresh=False,
            )
            token.raise_if_cancelled()
            packing_lists = self._plc_label_archive.find_packing_lists_for_invoice(
                order_reference=order_ref,
                invoice_number=invoice_no,
            )
            token.raise_if_cancelled()
            return _PlcArchiveLookup(
                key=key,
                generation=generation,
                label_path=os.fspath(label) if label is not None else "",
                label_paths=tuple(os.fspath(path) for path in labels),
                customs_path=os.fspath(customs) if customs is not None else "",
                packing_list_paths=tuple(os.fspath(path) for path in packing_lists),
            )

        lookup_handle: JobHandle

        def on_result(payload: object) -> None:
            if (
                self._shutting_down
                or not isValid(self._table)
                or not isinstance(payload, _PlcArchiveLookup)
                or payload.key != key
                or payload.generation != self._plc_archive_generation
            ):
                return
            self._plc_archive_lookup_cache[key] = payload
            selected = self._selected_summary()
            if selected is not None and self._plc_archive_key(selected) == key:
                self._apply_plc_archive_lookup(payload)
            pending = self._pending_plc_archive_popup
            if pending is not None and self._plc_archive_key(pending) == key and not self._shutting_down:
                self._pending_plc_archive_popup = None
                QTimer.singleShot(0, lambda summary=pending: self._open_plc_post_popup(summary))

        def on_error(exc: Exception) -> None:
            if self._plc_archive_lookup_pending_key == key:
                logger.warning("PLC archive lookup failed for invoice %s: %s", invoice_no, exc)
            pending = self._pending_plc_archive_popup
            if pending is not None and self._plc_archive_key(pending) == key and not self._shutting_down:
                self._pending_plc_archive_popup = None
                QMessageBox.warning(
                    self,
                    "PLC-Archiv",
                    "Die vorhandenen PLC-Dokumente konnten nicht geprueft werden. "
                    "Aus Sicherheitsgruenden wurde kein neuer PLC-Auftrag geoeffnet.",
                )

        def on_finished() -> None:
            if self._plc_archive_lookup_handle is lookup_handle:
                self._plc_archive_lookup_handle = None
                self._plc_archive_lookup_pending_key = None

        try:
            lookup_handle = self._background_jobs.submit_callable(
                queue="cpu",
                priority=5,
                key="plc-selected-invoice-archive",
                fn=job,
                on_result=on_result,
                on_error=on_error,
                on_finished=on_finished,
                owner=self,
                replace="cancel_previous",
            )
        except Exception as exc:  # noqa: BLE001 - archive menus must not block invoice selection.
            logger.warning("Could not schedule PLC archive lookup for invoice %s: %s", invoice_no, exc)
            return
        self._plc_archive_lookup_pending_key = key
        self._plc_archive_lookup_handle = lookup_handle

    def _apply_plc_archive_lookup(self, lookup: _PlcArchiveLookup) -> None:
        self._selected_plc_label_path = lookup.label_path
        self._selected_plc_label_paths = list(lookup.label_paths)
        self._selected_plc_customs_path = lookup.customs_path
        self._selected_packing_list_paths = list(lookup.packing_list_paths)
        self._btn_multi_shipments.setVisible(len(lookup.label_paths) > 1)
        self._view_plc_action.setEnabled(bool(lookup.label_path))
        self._view_customs_action.setEnabled(bool(lookup.customs_path))
        has_packing_lists = bool(lookup.packing_list_paths)
        self._view_packing_lists_menu.setEnabled(has_packing_lists)
        self._print_packing_lists_menu.setEnabled(has_packing_lists)

    @staticmethod
    def _packing_list_menu_label(path: str, position: int) -> str:
        try:
            timestamp = re.search(r"(\d{8}_\d{6})(?=\.pdf$)", Path(path).name)
            if timestamp is None:
                raise ValueError("Packlistenname enthaelt keinen Erstellungszeitpunkt")
            created = datetime.strptime(timestamp.group(1), "%Y%m%d_%H%M%S").strftime("%d.%m.%Y %H:%M")
        except ValueError:
            created = "unbekanntes Datum"
        return f"Packliste {position} – erstellt {created}"

    def _populate_packing_list_menus(self) -> None:
        """Show each saved package allocation in both document menus."""
        selected = self._selected_summary()
        reference = str(
            selected.order_reference or selected.invoice_number or selected.id or ""
        ).strip() if selected is not None else ""
        paths = list(self._selected_packing_list_paths)
        for menu, callback in (
            (self._view_packing_lists_menu, self._open_archived_packing_list),
            (self._print_packing_lists_menu, self._reprint_archived_packing_list),
        ):
            menu.clear()
            for position, path in enumerate(paths, start=1):
                action = menu.addAction(self._packing_list_menu_label(path, position))
                action.triggered.connect(
                    lambda _checked=False, selected_path=path, selected_reference=reference, handler=callback:
                    handler(selected_path, selected_reference)
                )

    def _populate_multi_shipment_menu(self) -> None:
        """Expose every archived label and packing-list version from one button."""
        labels_menu = self._multi_shipment_labels_menu
        packing_menu = self._multi_shipment_packing_menu
        labels_menu.clear()
        packing_menu.clear()
        for position, path in enumerate(self._selected_plc_label_paths, start=1):
            reference = Path(path).stem.replace(" - ", " / ", 1)
            action = labels_menu.addAction(f"PLC-Label {position} – {reference}")
            action.triggered.connect(
                lambda _checked=False, selected_path=path: self._open_archived_plc_label(selected_path)
            )
        for position, path in enumerate(self._selected_packing_list_paths, start=1):
            action = packing_menu.addAction(self._packing_list_menu_label(path, position))
            action.triggered.connect(
                lambda _checked=False, selected_path=path: self._open_archived_packing_list(selected_path)
            )
        packing_menu.setEnabled(bool(self._selected_packing_list_paths))

    def _open_plc_evidence(self) -> None:
        summary = self._selected_summary()
        if summary is None:
            return
        try:
            dialog = PlcEvidenceDialog(
                self._container, invoice_id=str(summary.id or ""),
                invoice_number=str(summary.invoice_number or ""), parent=self,
            )
            dialog.exec()
        except Exception as exc:  # noqa: BLE001 - DB problems must not break invoice selection.
            logger.exception("PLC parcel evidence could not be opened")
            QMessageBox.warning(self, "PLC-Nachweis", f"Der Paketnachweis konnte nicht geladen werden: {exc}")

    def _open_archived_packing_list(self, path: str, _reference: str = "") -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.warning(self, "Packliste öffnen", "Die archivierte Packliste konnte nicht geöffnet werden.")

    def _reprint_archived_packing_list(self, path: str, reference: str) -> None:
        if self._archived_packing_list_worker is not None:
            return

        def job() -> str:
            return queue_packing_lists(self._container, path, reference)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_archived_packing_list_reprinted)
        worker.signals.error.connect(self._on_archived_packing_list_reprint_error)
        worker.signals.finished.connect(
            lambda current=worker: self._on_archived_packing_list_reprint_finished(current)
        )
        self._archived_packing_list_worker = worker
        worker.start()

    def _reprint_archived_plc_documents(
        self, label_path: str, customs_path: str, reference: str
    ) -> None:
        if self._shutting_down or self._archived_plc_reprint_worker is not None:
            return

        def job() -> _ArchivedPlcReprintResult:
            label_job_id = queue_archived_plc_label(self._container, label_path, reference)
            customs_job_id = (
                queue_archived_plc_customs(self._container, customs_path, reference)
                if customs_path
                else ""
            )
            return _ArchivedPlcReprintResult(label_job_id, customs_job_id)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_archived_plc_reprint_result)
        worker.signals.error.connect(self._on_archived_plc_reprint_error)
        worker.signals.finished.connect(
            lambda current=worker: self._on_archived_plc_reprint_finished(current)
        )
        self._archived_plc_reprint_worker = worker
        worker.start()

    def _on_archived_plc_reprint_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        if not isinstance(payload, _ArchivedPlcReprintResult):
            self._on_archived_plc_reprint_error(
                RuntimeError("Ungueltige PLC-Nachdruckantwort")
            )
            return
        job_text = payload.label_job_id[:8] + "…"
        if payload.customs_job_id:
            job_text += " / " + payload.customs_job_id[:8] + "…"
        QMessageBox.information(
            self,
            "PLC-Nachdruck",
            f"Archivierter Nachdruck eingereiht: {job_text}",
        )

    def _on_archived_plc_reprint_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "PLC-Nachdruck",
            "Der Nachdruck konnte nicht vollständig eingereiht werden. "
            f"Die archivierten PDFs bleiben erhalten.\n\n{exc}",
        )

    def _on_archived_plc_reprint_finished(self, worker: BackgroundWorker) -> None:
        if self._archived_plc_reprint_worker is worker:
            self._archived_plc_reprint_worker = None

    def _on_archived_packing_list_reprinted(self, payload: object) -> None:
        if self._shutting_down:
            return
        job_id = str(payload or "").strip()
        if not job_id:
            self._on_archived_packing_list_reprint_error(
                RuntimeError("Druckwarteschlange lieferte keine Auftrags-ID")
            )
            return
        QMessageBox.information(
            self,
            "Packliste drucken",
            f"Archivierte Packliste zum Druck eingereiht: {job_id[:8]}…",
        )

    def _on_archived_packing_list_reprint_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Packliste drucken",
            "Der Nachdruck der archivierten Packliste konnte nicht eingereiht werden.\n\n"
            f"{exc}",
        )

    def _on_archived_packing_list_reprint_finished(self, worker: BackgroundWorker) -> None:
        if self._archived_packing_list_worker is worker:
            self._archived_packing_list_worker = None

    def _prime_plc_archive_index(self) -> None:
        if self._plc_archive_index_ready:
            return
        if self._plc_archive_index_handle is not None and self._plc_archive_index_handle.running:
            return

        def job(token: CancelToken) -> tuple[int, int]:
            token.raise_if_cancelled()
            result = self._plc_label_archive.refresh_index()
            token.raise_if_cancelled()
            return result

        self._plc_archive_index_handle = self._background_jobs.submit_callable(
            queue="cpu",
            priority=5,
            key="plc-archive-index",
            fn=job,
            on_result=self._on_plc_archive_index_ready,
            on_error=self._on_plc_archive_index_error,
            on_finished=lambda: setattr(self, "_plc_archive_index_handle", None),
            owner=self,
            replace="coalesce_pending",
        )

    def _on_plc_archive_index_ready(self, payload: object) -> None:
        counts = payload if isinstance(payload, tuple) else (0, 0)
        self._plc_archive_generation += 1
        if self._plc_archive_lookup_handle is not None:
            self._plc_archive_lookup_handle.cancel()
        self._plc_archive_lookup_handle = None
        self._plc_archive_lookup_pending_key = None
        self._plc_archive_index_ready = True
        self._plc_archive_lookup_cache.clear()
        logger.debug("PLC archive index ready labels=%s customs=%s", counts[0], counts[1])
        self._update_plc_controls()
        pending = self._pending_plc_archive_popup
        self._pending_plc_archive_popup = None
        if pending is not None and not self._shutting_down:
            QTimer.singleShot(0, lambda summary=pending: self._open_plc_post_popup(summary))

    def _on_plc_archive_index_error(self, exc: Exception) -> None:
        logger.warning("PLC archive index build failed: %s", exc)
        pending = self._pending_plc_archive_popup
        self._pending_plc_archive_popup = None
        if pending is not None and not self._shutting_down:
            QMessageBox.warning(
                self,
                "PLC-Archiv",
                "Das PLC-Archiv konnte nicht durchsucht werden. "
                "Aus Sicherheitsgruenden wurde kein neuer PLC-Auftrag geoeffnet.",
            )

    def _on_open_plc_label_clicked(self) -> None:
        path = str(self._selected_plc_label_path or "").strip()
        if not path:
            return
        self._open_archived_plc_label(path)

    def _open_archived_plc_label(self, path: str) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.warning(self, "PLC-PDF öffnen", "Das PLC-Label konnte nicht geöffnet werden.")

    def _on_open_plc_customs_clicked(self) -> None:
        path = str(self._selected_plc_customs_path or "").strip()
        if not path:
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.warning(self, "Zolldokument oeffnen", "Das Zolldokument konnte nicht geoeffnet werden.")

    def _on_open_invoice_pdf_clicked(self) -> None:
        summary = self._require_selected_invoice()
        if summary is None:
            return
        if self._invoice_pdf_preview_worker is not None and self._invoice_pdf_preview_worker.isRunning():
            return

        self._set_detail_actions_busy("Rechnungs-PDF wird geladen...")
        invoice_id = str(summary.id or "").strip()
        target_dir = self._invoice_preview_tempdir.name

        def job() -> dict[str, str]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            path = service.export_invoice_preview_pdf(invoice_id, target_dir)
            return {"invoice": summary.invoice_number or invoice_id, "path": os.fspath(path)}

        self._invoice_pdf_preview_worker = BackgroundWorker(job)
        self._invoice_pdf_preview_worker.signals.result.connect(self._on_invoice_pdf_preview_result)
        self._invoice_pdf_preview_worker.signals.error.connect(self._on_invoice_pdf_preview_error)
        self._invoice_pdf_preview_worker.signals.finished.connect(self._on_invoice_pdf_preview_finished)
        self._invoice_pdf_preview_worker.start()

    def _on_invoice_pdf_preview_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        path = str(data.get("path") or "").strip()
        if not path or not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.warning(
                self,
                "Rechnungs-PDF ansehen",
                "Das Rechnungs-PDF konnte nicht geoeffnet werden.",
            )

    def _on_invoice_pdf_preview_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Rechnungs-PDF ansehen",
            f"Rechnungs-PDF konnte nicht geladen werden:\n\n{exc}",
        )

    def _on_invoice_pdf_preview_finished(self) -> None:
        self._invoice_pdf_preview_worker = None
        if not self._shutting_down:
            self._clear_detail_actions_busy()

    def _on_open_sevdesk_invoice_clicked(self) -> None:
        summary = self._require_selected_invoice()
        if summary is None:
            return
        url = self._sevdesk_invoice_url(summary.id, edit=summary.status_code == _DRAFT_STATUS)
        if not QDesktopServices.openUrl(QUrl(url)):
            QMessageBox.warning(
                self,
                "sevDesk oeffnen",
                "Die Rechnung konnte nicht in sevDesk geoeffnet werden.",
            )

    def _sevdesk_invoice_url(self, invoice_id: str, *, edit: bool = False) -> str:
        return sevdesk_invoice_url(self._container.config.sevdesk.base_url, invoice_id, edit=edit)

    def _open_customer_mail(self, summary: InvoiceSummary) -> None:
        if self._customer_mail_worker is not None and self._customer_mail_worker.isRunning():
            QMessageBox.information(self, "Kunden-Mail", "Eine Kunden-Mail wird bereits vorbereitet.")
            return

        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit("Kunden-Mail wird vorbereitet…", 2500)
        email_hint = self._customer_email_from_loaded_context(summary)
        subject = self._customer_mail_subject(summary)

        def job() -> dict[str, str]:
            resolved_email = email_hint
            if not resolved_email:
                try:
                    service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
                    context = service.get_invoice_detail_context(summary)
                    resolved_email = self._clean_email_value(context.get("customer_email"))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Customer mail context load failed for invoice %s: %s", summary.id, exc)
            if not resolved_email and summary.order_reference.strip():
                try:
                    wix_orders: WixOrdersClient = self._container.resolve(WixOrdersClient)
                    meta = wix_orders.resolve_order_summary(summary.order_reference)
                    resolved_email = self._clean_email_value(meta.get("wix_customer_email"))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Customer mail Wix lookup failed for invoice %s: %s", summary.id, exc)
            outlook_opened = False
            outlook_error = ""
            if resolved_email:
                try:
                    outlook_opened = self._open_customer_mail_outlook(resolved_email, subject)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Outlook customer mail compose failed: %s", exc)
                    outlook_error = str(exc).strip() or type(exc).__name__
            return {
                "invoice_id": str(summary.id or "").strip(),
                "email": resolved_email,
                "subject": subject,
                "outlook_opened": "1" if outlook_opened else "",
                "outlook_error": outlook_error,
            }

        self._customer_mail_worker = BackgroundWorker(job)
        self._customer_mail_worker.signals.result.connect(lambda payload: self._on_customer_mail_ready(summary, payload))
        self._customer_mail_worker.signals.error.connect(self._on_customer_mail_error)
        self._customer_mail_worker.signals.finished.connect(lambda: setattr(self, "_customer_mail_worker", None))
        self._customer_mail_worker.start()

    def _on_customer_mail_ready(self, summary: InvoiceSummary, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        email = self._clean_email_value(data.get("email"))
        if not email:
            QMessageBox.information(
                self,
                "Kunden-Mail",
                "Für diese Rechnung konnte keine Kunden-E-Mail-Adresse ermittelt werden.",
            )
            return
        if str(data.get("outlook_opened") or "").strip():
            signals: AppSignals = self._container.resolve(AppSignals)
            signals.status_message.emit("Kunden-Mail in Outlook geöffnet.", 3000)
            return
        error = str(data.get("outlook_error") or "").strip()
        detail = f"\n\nDetails: {error}" if error else ""
        QMessageBox.warning(
            self,
            "Kunden-Mail",
            "Der Mail-Entwurf konnte nicht in Outlook Classic geöffnet werden."
            f"{detail}",
        )

    def _on_customer_mail_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(self, "Kunden-Mail", f"Mail konnte nicht vorbereitet werden:\n\n{exc}")

    def _open_customer_mail_outlook(self, email: str, subject: str) -> bool:
        sender_email = self._outlook_sender_email()
        if not sender_email:
            raise RuntimeError("OUTLOOK_SENDER_EMAIL fehlt")
        open_classic_outlook_draft(
            to_email=email,
            subject=subject,
            sender_smtp=sender_email,
        )
        return True

    def _outlook_sender_email(self) -> str:
        try:
            secrets: SecretService = self._container.resolve(SecretService)
            return self._clean_email_value(secrets.get_secret("OUTLOOK_SENDER_EMAIL"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("OUTLOOK_SENDER_EMAIL resolve failed: %s", exc)
            return ""

    @staticmethod
    def _customer_mail_subject(summary: InvoiceSummary) -> str:
        order_ref = str(summary.order_reference or "").strip() or "—"
        invoice_no = str(summary.invoice_number or "").strip() or str(summary.id or "").strip() or "—"
        if not str(summary.order_reference or "").strip():
            return f"sevDesk-Rechnung {invoice_no}"
        return f"Wix-Order-Nr. {order_ref} | sevDesk-Rechnungsnr. {invoice_no}"

    def _customer_email_from_loaded_context(self, summary: InvoiceSummary) -> str:
        selected = self._selected_summary()
        if selected is not None and str(selected.id or "").strip() == str(summary.id or "").strip():
            email = self._clean_email_value(self._wix_customer_email.text())
            if email:
                return email
        if summary.order_reference.strip():
            cached = self._get_cached_wix_context(summary.order_reference)
            if cached is not None:
                raw_meta = cached.get("meta")
                meta = raw_meta if isinstance(raw_meta, dict) else {}
                email = self._clean_email_value(meta.get("wix_customer_email"))
                if email:
                    return email
        try:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            context = service.get_cached_invoice_detail_context(summary)
            if isinstance(context, dict):
                return self._clean_email_value(context.get("customer_email"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Customer mail cache lookup failed for invoice %s: %s", summary.id, exc)
        return ""

    @staticmethod
    def _clean_email_value(value: object) -> str:
        email = str(value or "").strip()
        if not email or email in {"—", "---", "-"}:
            return ""
        return email if "@" in email and "." in email.rsplit("@", 1)[-1] else ""

    def _open_wix_download_links(self, summary: InvoiceSummary) -> None:
        if not summary.order_reference.strip():
            QMessageBox.information(
                self,
                "Wix-Bestellung",
                "Für diese Rechnung ist keine Wix-Bestellnummer hinterlegt.",
            )
            return
        if self._wix_download_worker is not None:
            return

        order_reference = summary.order_reference.strip()

        def job() -> str:
            wix_orders: WixOrdersClient = self._container.resolve(WixOrdersClient)
            return wix_orders.resolve_order_dashboard_url(order_reference)

        self._wix_download_worker = BackgroundWorker(job)
        self._wix_download_worker.signals.result.connect(self._on_wix_download_links_ready)
        self._wix_download_worker.signals.error.connect(self._on_wix_download_links_error)
        self._wix_download_worker.signals.finished.connect(self._on_wix_download_links_finished)
        self._btn_open_wix_order.setEnabled(False)
        self._wix_download_worker.start()

    def _on_wix_download_links_ready(self, payload: object) -> None:
        if self._shutting_down:
            return
        url = str(payload or "").strip()
        if not url:
            QMessageBox.warning(
                self,
                "Wix-Bestellung",
                "Die Bestellung konnte in Wix nicht gefunden werden. "
                "Prüfe die Wix-Bestellnummer und versuche es erneut.",
            )
            return
        if not QDesktopServices.openUrl(QUrl(url)):
            logger.warning("Wix dashboard URL could not be handed to the default browser")
            QMessageBox.warning(self, "Wix-Bestellung", "Der Standardbrowser konnte nicht geöffnet werden.")

    def _on_wix_download_links_error(self, exc: Exception) -> None:
        if not self._shutting_down:
            QMessageBox.warning(self, "Wix-Bestellung", f"Die Bestellung konnte nicht geladen werden:\n\n{exc}")

    def _on_wix_download_links_finished(self) -> None:
        self._wix_download_worker = None
        if not self._shutting_down:
            self._update_wix_order_button(self._selected_summary())

    def _open_refund_dialog(self, summary: InvoiceSummary) -> None:
        QMessageBox.information(
            self,
            "Refund in Wix erstellen",
            "Refunds werden ausschließlich in Wix erstellt. Den aktuellen Beleg- und Prüfstatus findest du unter ‚Stornos & Gutschriften‘.",
        )

    def _open_refunds_dialog(self) -> None:
        RefundsDialog(self._container, self).exec()

    def _refresh_detail_for_selection(self) -> None:
        selection_started_at = time.perf_counter()
        # Restart the idle window for every user selection. Speculative cache
        # fills are useful only after the user has stopped navigating rows.
        self._wix_warm_timer.stop()
        summary = self._selected_summary()
        selection_key = (id(summary), str(summary.id or "")) if summary is not None else (0, "")
        if selection_key == self._last_detail_selection_key:
            return
        self._last_detail_selection_key = selection_key
        self._detail_context_seq += 1
        self._sevdesk_context_seq += 1
        seq = self._detail_context_seq
        if summary is None:
            self._reset_detail()
            return
        self._populate_detail_for_summary(summary)
        elapsed_ms = performance_metrics.record_elapsed(
            "invoice_select_to_immediate_paint_ms", selection_started_at
        )
        logger.info(
            "Rechnungen metric invoice_select_to_immediate_paint_ms=%s invoice_id=%s",
            elapsed_ms,
            summary.id,
        )
        if self._start_workflow_running:
            self._deferred_selection_detail = (summary, seq)
            self._reset_stuecke()
            self._shipping_status.setText("Details werden nach START geladen...")
            self._stuecke_hint.setText("Details werden nach START geladen...")
            self._stuecke_hint.show()
            self._gb_stuecke.show()
            return
        QTimer.singleShot(0, lambda s=summary, token=seq: self._hydrate_detail_for_selection(s, token))

    def _populate_detail_for_summary(self, summary: InvoiceSummary) -> None:
        self._gb_open.hide()
        if self._print_products_tabs is not None:
            self._print_products_tabs.hide()
        self._gb_open_products.hide()
        self._gb_buyer_notes.hide()
        self._gb_unreleased.hide()
        self._detail_invoice_header.show()
        self._gb_info.show()
        self._gb_shipping.show()
        self._dl_number.setText(summary.invoice_number or "")
        self._dl_date.setText(summary.formatted_date)
        self._render_detail_shipping_date()
        self._dl_status.setText(summary.status_label())
        self._dl_brutto.setText(summary.formatted_brutto)
        self._dl_contact.setText(summary.contact_name or "")
        self._dl_country.setText(summary.display_country or "")
        if summary.buyer_note.strip():
            self._dl_note.setText(summary.buyer_note)
            self._gb_note.show()
        else:
            self._dl_note.setText("")
            self._gb_note.hide()
        self._dl_order_ref.setText(summary.order_reference or "")
        self._reset_wix_meta("Lade Wix-Daten…")
        self._update_action_state()
        self._gb_actions.show()
        self._update_plc_controls()
        self._prioritize_hint_prefetch_for_summary(summary)

    def _hydrate_detail_for_selection(self, summary: InvoiceSummary, seq: int) -> None:
        selected = self._selected_summary()
        if (
            seq != self._detail_context_seq
            or selected is None
            or str(selected.id or "").strip() != str(summary.id or "").strip()
        ):
            return
        self._prefill_detail_from_invoice_cache(summary)
        if summary.order_reference:
            cached_context = self._get_cached_wix_context(summary.order_reference)
            has_memory_context = cached_context is not None
            cached_status = str((cached_context or {}).get("status") or "").strip()
            if cached_status:
                self._reset_wix_meta(cached_status)
                self._load_sevdesk_context(summary, seq)
                self._start_next_wix_warm_batch()
                return
            if has_memory_context:
                self._load_wix_context(summary.order_reference, show_loading=False)
            else:
                # Persistent Wix snapshots use SQLite and can initialize their
                # schema on first access. Resolve them through the same worker
                # as network misses so row selection never performs disk I/O.
                self._load_wix_context(summary.order_reference, show_loading=True)
        else:
            self._reset_wix_meta("Keine Wix-Order-Referenz")
            self._load_sevdesk_context(summary, seq)
        self._start_next_wix_warm_batch()

    def _load_sevdesk_context(self, summary: InvoiceSummary, detail_seq: int) -> None:
        """Load positions for a manual sevDesk invoice without touching Wix."""
        context_seq = self._sevdesk_context_seq
        if self._stuecke_worker is not None and self._stuecke_worker.isRunning():
            self._stuecke_worker.cancel()
        self._reset_stuecke()
        self._stuecke_hint.setText("sevDesk-Positionen werden geladen…")
        self._stuecke_hint.show()
        self._gb_stuecke.show()

        def job() -> dict[str, object]:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
            context = service.load_invoice_work_context(summary, load_positions=True)
            pieces = service.load_invoice_piece_blocks(summary)
            return {
                "detail_seq": detail_seq,
                "context_seq": context_seq,
                "invoice_id": summary.id,
                "context": context,
                "items": pieces,
            }

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_sevdesk_context_loaded)
        worker.signals.error.connect(
            lambda exc: self._on_sevdesk_context_error(exc)
            if context_seq == self._sevdesk_context_seq and not self._shutting_down
            else None
        )
        worker.signals.finished.connect(lambda: self._on_sevdesk_context_finished(worker))
        self._stuecke_worker = worker
        self._sevdesk_context_workers.append(worker)
        worker.start()

    def _on_sevdesk_context_finished(self, worker: BackgroundWorker) -> None:
        if worker in self._sevdesk_context_workers:
            self._sevdesk_context_workers.remove(worker)
        if self._stuecke_worker is worker:
            self._stuecke_worker = None

    def _on_sevdesk_context_loaded(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        if int(data.get("context_seq") or 0) != self._sevdesk_context_seq:
            return
        selected = self._selected_summary()
        if selected is None or str(selected.id or "") != str(data.get("invoice_id") or ""):
            return
        context = data.get("context")
        if isinstance(context, InvoiceWorkContext):
            self._wix_customer.setText(context.customer_name or selected.contact_name or "—")
            self._wix_customer_email.setText(context.customer_email or "—")
            self._shipping_source_lines = list(context.shipping_address_lines)
            override_lines = list(self._shipping_address_overrides.get(selected.id, []))
            self._set_shipping_editor_lines(override_lines or list(context.shipping_address_lines))
            self._shipping_status.setText(
                "Adresse aus Rechnungsadresse übernommen"
                if context.shipping_address_source == "billing_fallback"
                else "Adresse aus sevDesk"
            )
            self._dl_order_ref.setText("Keine externe Bestellung")
        self._on_stuecke_loaded({"__requested_ref": "", "items": data.get("items") or []})
        if isinstance(context, InvoiceWorkContext) and context.positions:
            position_lines = ["sevDesk-Positionen (vollstaendiger Kontext):"]
            for position in context.positions:
                title = position.name.strip() or "Unbenannte Position"
                position_lines.append(
                    f"Pos. {position.position_number}: {title} | Art: {position.kind}"
                )
                position_lines.append(
                    f"  Menge: {position.quantity} | SKU: {position.sku or '—'} "
                    f"({position.sku_source or 'keine'}) | druckbar: "
                    f"{'ja' if position.printable else 'nein'}"
                )
                if position.description.strip():
                    position_lines.append(f"  Beschreibung: {position.description.strip()}")
                position_lines.append(
                    f"  InvoicePos-ID: {position.source_id or '—'} | Part-ID: {position.part_id or '—'}"
                )
                details = []
                if position.unit_weight_kg is not None:
                    details.append(f"Gewicht: {position.unit_weight_kg:g} kg")
                if (
                    position.unit_value is not None
                    and position.unit_price_net is None
                    and position.unit_price_gross is None
                ):
                    details.append(f"Einzelwert: {position.unit_value} {position.currency}")
                if position.unit:
                    details.append(f"Einheit: {position.unit}")
                if position.unit_price_net is not None:
                    details.append(f"Einzelpreis netto: {position.unit_price_net} {position.currency}")
                if position.unit_price_gross is not None:
                    details.append(f"Einzelpreis brutto: {position.unit_price_gross} {position.currency}")
                if position.unit_tax is not None:
                    details.append(f"Einzelsteuer: {position.unit_tax} {position.currency}")
                if position.tax_rate is not None:
                    details.append(f"Steuersatz: {position.tax_rate}%")
                if position.discount is not None:
                    details.append(f"Rabatt: {position.discount}%")
                for label, amount in (
                    ("Rabattbetrag", position.sum_discount),
                    ("Positionssumme netto", position.sum_net_accounting),
                    ("Positionssteuer", position.sum_tax_accounting),
                    ("Positionssumme brutto", position.sum_gross_accounting),
                ):
                    if amount is not None:
                        details.append(f"{label}: {amount} {position.currency}")
                if details:
                    position_lines.append("  " + " | ".join(details))
                if position.warnings:
                    position_lines.append(f"  Klaerbedarf: {'; '.join(position.warnings)}")
            self._stuecke_hint.setText("\n".join(position_lines))
            self._stuecke_hint.show()
            self._gb_stuecke.show()
        self._update_plc_controls()

    def _on_sevdesk_context_error(self, exc: Exception) -> None:
        self._stuecke_hint.setText(f"sevDesk-Positionen konnten nicht geladen werden: {exc}")
        self._stuecke_hint.show()
        self._gb_stuecke.show()

    def _reset_detail(self) -> None:
        self._gb_open.show()
        if self._print_products_tabs is not None:
            self._print_products_tabs.show()
        self._gb_open_products.show()
        self._gb_buyer_notes.show()
        self._gb_unreleased.show()
        self._detail_invoice_header.hide()
        self._gb_info.hide()
        self._gb_shipping.hide()
        for lbl in (
            self._dl_number, self._dl_date, self._dl_status, self._dl_brutto,
            self._dl_contact, self._dl_country,
        ):
            lbl.setText("—")
        self._dl_note.setText("")
        self._gb_note.hide()
        self._dl_order_ref.setText("—")
        self._reset_wix_meta("—")
        self._action_state.setText("Keine Rechnung ausgewählt")
        self._action_state.setStyleSheet(f"color: {MUTED};")
        self._gb_actions.hide()
        self._update_plc_controls()
        self._reset_stuecke()

    def _close_invoice_detail(self) -> None:
        """Deselect the current invoice and restore the overview in the detail pane."""
        selection_model = self._table.selectionModel()
        if selection_model is not None:
            selection_model.clearSelection()
        self._refresh_detail_for_selection()

    def _update_action_state(self) -> None:
        row_data = self._table.selected_row_data() or {}
        payload = row_data.get("__fulfillment__")
        flags = payload if isinstance(payload, dict) else {}
        last_error = str(flags.get("last_error") or "").strip()
        last_warning = str(flags.get("last_warning") or "").strip()
        payment_warning = str(flags.get("payment_warning") or "").strip()
        if last_error:
            self._action_state.setText(f"Letzter Fulfillment-Fehler: {last_error}")
            self._action_state.setStyleSheet("color: #ef5350; font-weight: 600;")
            return
        if last_warning:
            self._action_state.setText(f"Wix-/Fulfillment-Hinweis: {last_warning}")
            self._action_state.setStyleSheet("color: #f59e0b; font-weight: 600;")
            return
        if payment_warning and not bool(flags.get("payment_booked")):
            self._action_state.setText(f"Zahlungs-Hinweis: {payment_warning}")
            self._action_state.setStyleSheet("color: #f59e0b; font-weight: 600;")
            return
        self._action_state.setText("Aktionen für die ausgewählte Rechnung verfügbar.")
        self._action_state.setStyleSheet(f"color: {MUTED};")

    def _reset_wix_meta(self, text: str) -> None:
        self._pending_wix_reference = ""
        self._wix_order_no.setText(text)
        self._wix_customer.setText("—")
        self._wix_customer_email.setText("—")
        self._shipping_source_lines = []
        self._shipping_status.setText(text)
        self._set_shipping_editor_lines([])

    def _prefill_detail_from_invoice_cache(self, summary: InvoiceSummary) -> None:
        """Apply cached sevDesk details without turning row selection into I/O."""
        override_lines = list(self._shipping_address_overrides.get(summary.id, []))
        current_lines = self._current_shipping_lines()
        if not current_lines:
            self._wix_order_no.setText(summary.order_reference or "---")
            self._wix_customer.setText(summary.contact_name or "---")
            self._wix_customer_email.setText("---")
            if summary.order_reference:
                self._shipping_status.setText("Lade Wix-Daten...")
            else:
                self._shipping_status.setText("Keine Versandadresse verfuegbar")
            self._set_shipping_editor_lines(override_lines)
        try:
            service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Invoice detail service unavailable for %s: %s", summary.id, exc)
            return

        try:
            context = service.get_cached_invoice_detail_context(summary)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Invoice detail cache read failed for %s: %s", summary.id, exc)
            context = None
        if context is not None:
            self._apply_invoice_detail_context(summary.id, summary, context)

    def _apply_invoice_detail_context(
        self,
        invoice_id: str,
        summary: InvoiceSummary,
        context: dict[str, object],
    ) -> None:
        selected = self._selected_summary()
        if selected is None or str(selected.id or "").strip() != str(invoice_id or "").strip():
            return
        customer_name = str(context.get("customer_name") or "").strip() or summary.contact_name or "---"
        customer_email = str(context.get("customer_email") or "").strip() or "---"
        shipping_lines = self._normalize_shipping_lines(context.get("shipping_lines"))  # type: ignore[arg-type]
        current_customer = str(self._wix_customer.text() or "").strip()
        current_email = str(self._wix_customer_email.text() or "").strip()
        if not current_customer or current_customer in {"---", "â€”", "Ã¢â‚¬â€"}:
            self._wix_customer.setText(customer_name)
        if not current_email or current_email in {"---", "â€”", "Ã¢â‚¬â€"}:
            self._wix_customer_email.setText(customer_email)
        override_lines = list(self._shipping_address_overrides.get(summary.id, []))
        current_lines = self._current_shipping_lines()
        if shipping_lines and not current_lines:
            self._shipping_source_lines = shipping_lines
            self._shipping_status.setText("Adresse aus sevDesk")
            self._set_shipping_editor_lines(override_lines or shipping_lines)
        elif summary.order_reference:
            if not current_lines:
                self._shipping_status.setText("Lade Wix-Daten...")
                self._set_shipping_editor_lines(override_lines)
        elif not current_lines:
            self._shipping_status.setText("Keine Versandadresse in sevDesk")
            self._set_shipping_editor_lines(override_lines)

    def _load_wix_context(self, order_reference: str, *, show_loading: bool = True) -> None:
        ref = order_reference.strip()
        if not ref:
            self._reset_wix_meta("Keine Wix-Order-Referenz")
            self._reset_stuecke()
            return

        cached = self._get_cached_wix_context(ref)
        if cached is not None:
            self._wix_context_seq += 1
            seq = self._wix_context_seq
            self._pending_wix_reference = ref
            self._pending_stuecke_reference = ref
            status = str(cached.get("status") or "").strip()
            if status:
                self._reset_wix_meta(status)
                self._reset_stuecke()
                self._stuecke_hint.setText(status)
                self._stuecke_hint.show()
                self._gb_stuecke.show()
                return
            raw_meta = cached.get("meta")
            meta = raw_meta if isinstance(raw_meta, dict) else {}
            items = _list_payload(cached.get("items"))
            self._on_wix_meta_loaded({**meta, "__requested_ref": ref, "seq": seq})
            self._on_stuecke_loaded({"__requested_ref": ref, "items": items, "seq": seq})
            return

        # A selected row takes precedence over speculative background work.  A
        # queued reference can be loaded now instead of waiting for all earlier
        # warmup entries; the direct load will still populate both cache tiers.
        if ref in self._wix_warm_queue:
            self._wix_warm_queue.remove(ref)
            logger.debug("Wix context warmup reprioritized ref=%s", ref)

        # A queued warmup is entirely speculative. A direct selection always
        # wins, including the short idle window before the warmup starts.
        self._wix_warm_timer.stop()

        if self._wix_context_worker is not None and self._wix_context_worker.isRunning():
            self._background_jobs.cancel_key("selected-wix-context")
        if self._wix_warm_handle is not None and self._wix_warm_handle.running:
            self._background_jobs.cancel_key("wix-warmup")

        self._wix_context_seq += 1
        seq = self._wix_context_seq
        self._selected_wix_started_at = time.perf_counter()
        logger.debug("Rechnungen phase=selected-wix-context start ref=%s", ref)
        if show_loading:
            self._reset_wix_meta("Lade Wix-Daten...")
        self._pending_wix_reference = ref
        self._pending_stuecke_reference = ref
        self._reset_stuecke()
        self._stuecke_hint.setText("Wird geladen…")
        self._gb_stuecke.show()

        def job(token: CancelToken) -> dict[str, object]:
            token.raise_if_cancelled()
            wix_client: WixOrdersClient = self._container.resolve(WixOrdersClient)
            if not wix_client.has_credentials():
                return {
                    "seq": seq,
                    "__requested_ref": ref,
                    "status": "Kein Wix-API-Key konfiguriert.",
                    "meta": {},
                    "items": [],
                }

            meta = self._resolve_wix_order_summary(wix_client, ref, token)
            token.raise_if_cancelled()
            wix_items = self._fetch_wix_order_line_items(wix_client, ref, token)
            token.raise_if_cancelled()
            part_client = self._container.resolve(PartClient)
            part_client.ensure_parts_cache()
            token.raise_if_cancelled()
            engine: PrintDecisionEngine = self._container.resolve(PrintDecisionEngine)
            pieces = engine.get_piece_blocks(wix_items, invoice_ref=ref)
            token.raise_if_cancelled()
            return {
                "seq": seq,
                "__requested_ref": ref,
                "status": "",
                "meta": meta,
                "items": pieces,
            }

        handle = self._background_jobs.submit_callable(
            queue="ui-critical-network",
            priority=0,
            key="selected-wix-context",
            fn=job,
            on_result=self._on_wix_context_loaded,
            on_error=lambda exc: self._on_wix_context_error(exc, ref, seq),
            on_finished=self._on_wix_context_finished,
            owner=self,
            replace="cancel_previous",
        )
        self._wix_context_handle = handle
        self._wix_context_worker = handle.worker

    @staticmethod
    def _resolve_wix_order_summary(
        wix_client: WixOrdersClient,
        ref: str,
        token: CancelToken,
    ) -> dict[str, str]:
        try:
            return wix_client.resolve_order_summary(ref, cancel_token=token)
        except TypeError as exc:
            if "cancel_token" not in str(exc):
                raise
            token.raise_if_cancelled()
            return wix_client.resolve_order_summary(ref)

    @staticmethod
    def _fetch_wix_order_line_items(
        wix_client: WixOrdersClient,
        ref: str,
        token: CancelToken,
    ) -> list[Any]:
        try:
            return list(wix_client.fetch_order_line_items(ref, cancel_token=token))
        except TypeError as exc:
            if "cancel_token" not in str(exc):
                raise
            token.raise_if_cancelled()
            return list(wix_client.fetch_order_line_items(ref))

    def _on_wix_context_loaded(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        seq = int(data.get("seq") or 0)
        requested_ref = str(data.get("__requested_ref") or "").strip()
        status = str(data.get("status") or "").strip()
        raw_meta = data.get("meta")
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        items = [item for item in _list_payload(data.get("items")) if isinstance(item, PieceBlock)]
        self._put_cached_wix_context(
            requested_ref,
            status=status,
            meta=meta if not status else {},
            items=items if not status else [],
        )
        if seq != self._wix_context_seq:
            return
        selected = self._selected_summary()
        current_ref = selected.order_reference.strip() if selected is not None else ""
        if requested_ref and requested_ref != current_ref:
            return

        if status:
            self._wix_order_no.setText(requested_ref or "â€”")
            if not self._current_shipping_lines():
                self._shipping_status.setText(status)
            self._reset_stuecke()
            self._stuecke_hint.setText(status)
            self._stuecke_hint.show()
            self._gb_stuecke.show()
            if selected is not None:
                self._load_sevdesk_context(selected, self._detail_context_seq)
            return

        if not meta:
            not_found = "Wix-Order nicht gefunden; sevDesk-Positionen werden verwendet"
            self._put_cached_wix_context(
                requested_ref,
                status="Wix-Order nicht gefunden",
                meta={},
                items=[],
            )
            self._reset_wix_meta(not_found)
            if selected is not None:
                self._load_sevdesk_context(selected, self._detail_context_seq)
            return

        self._on_wix_meta_loaded({**meta, "__requested_ref": requested_ref})
        self._on_stuecke_loaded({"__requested_ref": requested_ref, "items": items})

    def _on_wix_context_error(
        self,
        exc: Exception,
        order_reference: str = "",
        seq: int = 0,
    ) -> None:
        if seq and seq != self._wix_context_seq:
            return
        selected = self._selected_summary()
        if (
            order_reference
            and (selected is None or selected.order_reference.strip() != order_reference)
        ):
            return
        if not self._current_shipping_lines():
            self._shipping_status.setText(f"Wix-Fehler: {exc}")
        self._reset_stuecke()
        self._stuecke_hint.setText(f"Fehler: {exc}")
        self._stuecke_hint.show()
        self._gb_stuecke.show()
        if selected is not None:
            self._load_sevdesk_context(selected, self._detail_context_seq)

    def _on_wix_context_finished(self) -> None:
        if self._selected_wix_started_at:
            elapsed_ms = performance_metrics.record_elapsed(
                "invoice_selected_wix_context_load_ms", self._selected_wix_started_at
            )
            logger.info("Rechnungen metric invoice_selected_wix_context_load_ms=%s", elapsed_ms)
            self._selected_wix_started_at = 0.0
        self._wix_context_worker = None
        queued_ref = self._queued_wix_context_ref.strip()
        self._queued_wix_context_ref = ""
        if not queued_ref:
            self._start_next_wix_warm_batch()
            if self._pending_open_overview_rows:
                self._start_open_invoice_overview(list(self._pending_open_overview_rows))
            return
        selected = self._selected_summary()
        current_ref = selected.order_reference.strip() if selected is not None else ""
        if not current_ref or queued_ref != current_ref:
            self._start_next_wix_warm_batch()
            if self._pending_open_overview_rows:
                self._start_open_invoice_overview(list(self._pending_open_overview_rows))
            return
        self._load_wix_context(queued_ref)

    @staticmethod
    def _load_phase_label(status_filter: int | None) -> str:
        if status_filter == _DRAFT_STATUS:
            return "draft-load"
        if status_filter is None:
            return "recent-non-draft-load"
        return f"status-{status_filter}-load"

    def _get_cached_wix_context(self, reference: str) -> dict[str, object] | None:
        ref = str(reference or "").strip()
        if not ref:
            return None
        cached = self._wix_context_cache.get(ref)
        if not cached:
            return None
        try:
            ts = float(str(cached.get("ts") or 0.0))
        except ValueError:
            ts = 0.0
        if (time.monotonic() - ts) > _WIX_CONTEXT_CACHE_TTL_SECONDS:
            self._wix_context_cache.pop(ref, None)
            return None
        return cached

    def _put_cached_wix_context(
        self,
        reference: str,
        *,
        status: str,
        meta: dict[str, str],
        items: list[PieceBlock],
    ) -> None:
        ref = str(reference or "").strip()
        if not ref:
            return
        self._wix_context_cache[ref] = {
            "ts": time.monotonic(),
            "status": status,
            "meta": dict(meta),
            "items": list(items),
        }

    def _load_wix_meta(self, order_reference: str) -> None:
        self._load_wix_context(order_reference)

    def _on_wix_meta_loaded(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        requested_ref = str(data.get("__requested_ref") or "").strip()
        selected = self._selected_summary()
        current_ref = selected.order_reference.strip() if selected is not None else ""
        if requested_ref and requested_ref != current_ref:
            return
        if not data:
            self._reset_wix_meta("Wix-Order nicht gefunden")
            return
        if data.get("status"):
            self._reset_wix_meta(str(data.get("status")))
            return
        self._wix_order_no.setText(data.get("wix_order_number") or data.get("wix_order_id") or "—")
        self._wix_customer.setText(data.get("wix_customer_name") or "—")
        self._wix_customer_email.setText(data.get("wix_customer_email") or "—")
        selected = self._selected_summary()
        sevdesk_note = str(selected.buyer_note or "").strip() if selected is not None else ""
        wix_note = str(data.get("wix_buyer_note") or "").strip()
        note_blocks = []
        if sevdesk_note:
            note_blocks.append(f"sevDesk-Rechnung:\n{sevdesk_note}")
        if wix_note:
            note_blocks.append(f"Wix-Bestellung:\n{wix_note}")
        if note_blocks:
            self._dl_note.setText("\n\n".join(note_blocks))
            self._gb_note.setTitle("Käufernotiz · Quellen")
            self._gb_note.show()
        elif selected is not None and not sevdesk_note:
            self._dl_note.setText("")
            self._gb_note.hide()
        shipping_country = str(data.get("wix_shipping_country") or "").strip()
        if shipping_country:
            self._dl_country.setText(shipping_country)
        wix_shipping_lines = self._normalize_shipping_lines(
            str(data.get("wix_shipping_address") or "").splitlines()
        )
        shipping_lines = wix_shipping_lines
        if not shipping_lines:
            city = data.get("wix_shipping_city") or ""
            country = data.get("wix_shipping_country") or ""
            shipping_lines = self._normalize_shipping_lines(
                [" ".join(part for part in (city, country) if part)]
            )
        shipping_country = str(data.get("wix_shipping_country") or "").strip()
        if not str(self._dl_country.text() or "").strip():
            if shipping_country:
                self._dl_country.setText(shipping_country)
            elif shipping_lines:
                self._dl_country.setText(str(shipping_lines[-1] or "").strip())
        selected = self._selected_summary()
        override_lines: list[str] = []
        if selected is not None:
            override_lines = list(self._shipping_address_overrides.get(selected.id, []))
        current_lines = self._current_shipping_lines()
        if override_lines:
            self._shipping_source_lines = wix_shipping_lines or self._shipping_source_lines
            self._set_shipping_editor_lines(override_lines)
            self._shipping_status.setText("Adresse manuell angepasst; Wix-Versandadresse geladen")
        elif wix_shipping_lines:
            # Wix is authoritative for an order's shipping destination.  The
            # sevDesk address is only a fast prefill while the Wix context is
            # loading and must not win merely because it has a similar score.
            self._shipping_source_lines = wix_shipping_lines
            self._set_shipping_editor_lines(wix_shipping_lines)
            self._shipping_status.setText("Adresse aus Wix")
        elif self._should_replace_shipping_lines(current_lines, shipping_lines):
            self._shipping_source_lines = shipping_lines
            self._set_shipping_editor_lines(shipping_lines)
            self._shipping_status.setText("Nur Ort/Land aus Wix verfügbar")
        elif current_lines:
            self._shipping_status.setText("Keine vollständige Wix-Versandadresse; Adresse aus Rechnung verwendet")
        else:
            self._shipping_status.setText("Keine Wix-Versandadresse verfügbar")

    def _on_wix_meta_error(self, exc: Exception) -> None:
        if not self._current_shipping_lines():
            self._shipping_status.setText(f"Wix-Fehler: {exc}")
        logger.warning("Wix meta load failed: %s", exc)

    def _update_wix_order_button(self, selected: InvoiceSummary | None) -> None:
        reference = selected.order_reference.strip() if selected is not None else ""
        checking = self._wix_download_worker is not None
        self._btn_open_wix_order.setEnabled(bool(reference) and not checking)
        if checking:
            tooltip = "Wix-Bestellung wird gesucht …"
        elif reference:
            tooltip = f"Wix-Bestellung #{reference} im Dashboard öffnen"
        else:
            tooltip = "Für diese Rechnung ist keine Wix-Bestellnummer hinterlegt."
        self._btn_open_wix_order.setToolTip(tooltip)

    def _update_plc_controls(self) -> None:
        selected = self._selected_summary()
        enabled = self._print_allowed and (selected is not None)
        has_selection = selected is not None
        self._btn_print.setEnabled(has_selection)
        self._print_invoice_action.setEnabled(enabled)
        self._print_label_action.setEnabled(enabled and len(self._current_shipping_lines()) >= 2)
        self._print_plc_action.setEnabled(has_selection)
        self._print_music_action.setEnabled(enabled)
        self._btn_view.setEnabled(has_selection)
        self._view_invoice_action.setEnabled(has_selection)
        self._btn_open_sevdesk_invoice.setEnabled(has_selection)
        self._update_wix_order_button(selected)
        self._btn_customer_mail.setEnabled(selected is not None)
        self._btn_send_invoice.setEnabled(selected is not None)

        self._selected_plc_label_path = ""
        self._selected_plc_label_paths = []
        self._selected_plc_customs_path = ""
        self._selected_packing_list_paths = []
        archive_key = self._plc_archive_key(selected) if selected is not None else None
        archive_lookup = self._plc_archive_lookup_cache.get(archive_key) if archive_key is not None else None
        if archive_lookup is not None:
            self._apply_plc_archive_lookup(archive_lookup)
        else:
            self._btn_multi_shipments.setVisible(False)
            self._view_plc_action.setEnabled(False)
            self._view_customs_action.setEnabled(False)
            self._view_packing_lists_menu.setEnabled(False)
            self._print_packing_lists_menu.setEnabled(False)
            if archive_key is not None:
                if self._plc_archive_index_ready:
                    self._start_plc_archive_lookup(archive_key)
                else:
                    self._prime_plc_archive_index()
        if selected is not None and selected.status_code == _DRAFT_STATUS:
            self._btn_open_sevdesk_invoice.setText("sevDesk")
            self._btn_open_sevdesk_invoice.setToolTip("Rechnungsentwurf in sevDesk bearbeiten")
        else:
            self._btn_open_sevdesk_invoice.setText("sevDesk")
            self._btn_open_sevdesk_invoice.setToolTip(
                "Rechnung in sevDesk oeffnen; Bearbeitung haengt von der Festschreibung ab"
            )

    @staticmethod
    def _normalize_shipping_lines(lines: list[str] | None) -> list[str]:
        normalized: list[str] = []
        for line in lines or []:
            text = str(line or "").strip()
            if text and text != "—":
                normalized.append(text)
        return normalized

    def _set_shipping_editor_lines(self, lines: list[str] | None) -> None:
        content = "\n".join(self._normalize_shipping_lines(lines))
        self._shipping_editor.blockSignals(True)
        self._shipping_editor.setPlainText(content)
        self._shipping_editor.blockSignals(False)
        self._adjust_shipping_editor_height()
        self._update_plc_controls()

    def _current_shipping_lines(self) -> list[str]:
        return self._normalize_shipping_lines(self._shipping_editor.toPlainText().splitlines())

    @classmethod
    def _should_replace_shipping_lines(cls, current_lines: list[str], candidate_lines: list[str]) -> bool:
        current = cls._normalize_shipping_lines(current_lines)
        candidate = cls._normalize_shipping_lines(candidate_lines)
        if not candidate:
            return False
        if not current:
            return True
        return cls._address_quality_score(candidate) > cls._address_quality_score(current)

    @staticmethod
    def _address_quality_score(lines: list[str]) -> int:
        normalized = [str(line or "").strip() for line in lines if str(line or "").strip()]
        if not normalized:
            return 0
        score = min(len(normalized), 5)
        has_street = any(re.search(r"\d", line) and not re.match(r"^\d{4,6}\b", line) for line in normalized[1:])
        has_postal_city = any(re.search(r"\b\d{4,6}\b", line) and re.search(r"[A-Za-z]", line) for line in normalized)
        has_country = len(normalized) >= 3 and bool(re.match(r"^[A-Z][A-Z\s.-]{1,}$", normalized[-1]))
        if has_street:
            score += 5
        if has_postal_city:
            score += 4
        if has_country:
            score += 2
        if len(normalized) <= 1:
            score -= 8
        return score

    def _adjust_shipping_editor_height(self) -> None:
        line_height = self._shipping_editor.fontMetrics().lineSpacing()
        # Fit typical addresses; exceptionally long or wrapped addresses remain scrollable.
        target = 24 + (min(6, max(3, self._shipping_editor.blockCount())) * line_height)
        self._shipping_editor.setFixedHeight(target)

    def _on_shipping_editor_changed(self) -> None:
        summary = self._selected_summary()
        self._adjust_shipping_editor_height()
        if summary is None:
            self._update_plc_controls()
            return
        edited = self._current_shipping_lines()
        original = self._normalize_shipping_lines(self._shipping_source_lines)
        if edited and edited != original:
            self._shipping_address_overrides[summary.id] = edited
            self._shipping_status.setText("Adresse manuell angepasst")
        else:
            self._shipping_address_overrides.pop(summary.id, None)
            if original:
                self._shipping_status.setText("")
        self._update_plc_controls()

    def _on_direct_label_print_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        invoice_id = str(data.get("invoice_id") or "").strip()
        invoice = str(data.get("invoice") or "---")
        self._apply_fulfillment_flags_to_row(invoice_id, data.get("flags"))
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit(f"Label fuer Rechnung {invoice} wurde gesendet.", 5000)

    def _on_direct_label_print_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Labeldruck",
            f"Label konnte nicht gedruckt werden:\n\n{exc}",
        )

    def _on_direct_invoice_print_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        invoice_id = str(data.get("invoice_id") or "").strip()
        invoice = str(data.get("invoice") or "---")
        self._apply_fulfillment_flags_to_row(invoice_id, data.get("flags"))
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit(f"Rechnung {invoice} wurde an den Drucker gesendet.", 5000)

    def _on_direct_invoice_print_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Rechnungsdruck",
            f"Rechnung konnte nicht gedruckt werden:\n\n{exc}",
        )

    def _on_send_invoice_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        invoice_id = str(data.get("invoice_id") or "").strip()
        invoice = str(data.get("invoice") or "---")
        recipient = str(data.get("recipient") or "---")
        self._apply_fulfillment_flags_to_row(invoice_id, data.get("flags"))
        QMessageBox.information(
            self,
            "Rechnung gesendet",
            f"Rechnung {invoice} wurde an {recipient} gesendet.",
        )

    def _on_send_invoice_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.warning(
            self,
            "Rechnung senden",
            f"Rechnung konnte nicht gesendet werden:\n\n{exc}",
        )

    def _on_send_invoice_finished(self) -> None:
        self._invoice_mail_worker = None
        self._clear_detail_actions_busy()

    def _on_create_draft_clicked(self) -> None:
        if (
            (self._draft_worker is not None and self._draft_worker.isRunning())
            or (self._draft_product_worker is not None and self._draft_product_worker.isRunning())
        ):
            return
        dlg = _DraftInvoiceDialog(self)
        dlg.on_preview_requested(lambda: self._run_draft_preview(dlg))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        order_number = dlg.wix_order_number
        self._open_draft_after_create = dlg.open_in_sevdesk
        self._pending_draft_order_number = order_number
        self._overlay.show_with_message("Produktprüfung wird vorbereitet…")
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()

        def job() -> ProductPreflightPlan:
            service: DraftInvoiceService = self._container.resolve(DraftInvoiceService)
            return service.build_missing_product_plan([order_number])

        self._draft_product_worker = BackgroundWorker(job)
        self._draft_product_worker.signals.result.connect(self._on_draft_product_plan_ready)
        self._draft_product_worker.signals.error.connect(self._on_create_draft_error)
        self._draft_product_worker.signals.finished.connect(self._on_draft_product_plan_finished)
        self._draft_product_worker.start()

    def _on_create_draft_result(self, payload: object) -> None:
        if self._shutting_down:
            return
        data = payload if isinstance(payload, dict) else {}
        raw_draft = data.get("draft")
        draft_payload = raw_draft if isinstance(raw_draft, dict) else data
        apply_result = data.get("apply")
        invoice_id = str(draft_payload.get("invoice_id") or "").strip()
        invoice_number = str(draft_payload.get("invoice_number") or "").strip()
        wix_order_number = str(draft_payload.get("wix_order_number") or "").strip()
        positions = str(draft_payload.get("positions") or "0")
        self._container.resolve(InvoiceProcessingService).invalidate_invoice_batch_cache()
        message_lines = [
            f"Wix-Order-Nr: {wix_order_number}",
            f"Rechnung: {invoice_number}",
            f"sevDesk-ID: {invoice_id}",
            f"Positionen: {positions}",
        ]
        if isinstance(apply_result, ProductPreflightApplyResult):
            if apply_result.created_skus:
                message_lines.append("")
                message_lines.append("Neu in sevDesk angelegt:")
                for sku in apply_result.created_skus:
                    message_lines.append(f"- {sku}")
            if apply_result.warnings:
                message_lines.append("")
                message_lines.append("Hinweise:")
                for warning in apply_result.warnings:
                    message_lines.append(f"- {warning}")
        QMessageBox.information(
            self,
            "Rechnungs-Entwurf erstellt",
            "\n".join(message_lines),
        )
        if self._open_draft_after_create and invoice_id:
            QDesktopServices.openUrl(QUrl(self._sevdesk_invoice_url(invoice_id, edit=True)))
        self._reload_first_page()

    def _on_create_draft_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        self._overlay.hide()
        QMessageBox.warning(
            self,
            "Rechnungs-Entwurf fehlgeschlagen",
            f"Der Entwurf konnte nicht erstellt werden:\n\n{exc}",
        )

    def _on_create_draft_finished(self) -> None:
        if not self._shutting_down:
            self._overlay.hide()

    def _on_draft_product_plan_ready(self, result: object) -> None:
        if self._shutting_down:
            return
        plan = result if isinstance(result, ProductPreflightPlan) else ProductPreflightPlan(issues=[], part_categories=[])
        decisions = self._run_product_preflight_dialogs(plan)
        self._overlay.show_with_message("Rechnungsentwurf wird erstellt…")
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()

        def job() -> dict[str, object]:
            service: DraftInvoiceService = self._container.resolve(DraftInvoiceService)
            apply_result = service.apply_missing_product_plan(plan, decisions) if plan.issues else ProductPreflightApplyResult()
            draft_result = service.create_draft_from_wix_order_number(self._pending_draft_order_number)
            return {"draft": draft_result, "apply": apply_result}

        self._draft_worker = BackgroundWorker(job)
        self._draft_worker.signals.result.connect(self._on_create_draft_result)
        self._draft_worker.signals.error.connect(self._on_create_draft_error)
        self._draft_worker.signals.finished.connect(self._on_create_draft_finished)
        self._draft_worker.start()

    def _on_draft_product_plan_finished(self) -> None:
        self._draft_product_worker = None

    def _run_product_preflight_dialogs(self, plan: ProductPreflightPlan) -> dict[str, ProductIssueDecision]:
        decisions: dict[str, ProductIssueDecision] = {}
        for issue in plan.issues:
            dialog = ProductPreflightDialog(issue, part_categories=plan.part_categories, parent=self)
            decision = dialog.show_dialog()
            if decision is None:
                decision = ProductIssueDecision(action="skip", draft=issue.draft)
            decisions[issue.sku] = decision
        return decisions

    def _run_draft_preview(self, dlg: _DraftInvoiceDialog) -> None:
        reference = dlg.wix_order_number
        if not reference:
            dlg.set_preview_result("Bitte zuerst eine Wix-Order-Nr eingeben.", ok=False)
            return

        if self._draft_preview_worker is not None and self._draft_preview_worker.isRunning():
            self._draft_preview_worker.cancel()
        dlg.set_preview_loading()

        def job() -> tuple[str, dict[str, object]]:
            service: DraftInvoiceService = self._container.resolve(DraftInvoiceService)
            preview = service.preview_wix_order_number(reference)
            return reference, preview

        self._draft_preview_worker = BackgroundWorker(job)
        worker = self._draft_preview_worker
        worker.signals.result.connect(lambda payload: self._on_draft_preview_result(dlg, payload))
        worker.signals.error.connect(
            lambda exc: self._on_draft_preview_error(dlg, exc)
        )
        worker.signals.finished.connect(
            lambda current=worker: self._on_draft_preview_finished(current)
        )
        worker.start()

    def _on_draft_preview_finished(self, worker: BackgroundWorker) -> None:
        if self._draft_preview_worker is worker:
            self._draft_preview_worker = None

    def _on_draft_preview_result(self, dlg: _DraftInvoiceDialog, payload: object) -> None:
        if self._shutting_down:
            return
        if not isinstance(payload, tuple) or len(payload) != 2:
            dlg.set_preview_result("Keine gueltige Vorschau erhalten.", ok=False)
            return
        reference, preview = payload
        if str(reference) != dlg.wix_order_number or not isinstance(preview, dict):
            dlg.set_preview_result("Eingabe wurde geaendert. Bitte Vorschau erneut laden.", ok=False)
            return

        lines: list[str] = []
        lines.append(f"Wix-Order: {preview.get('wix_order_number', '—')}")
        lines.append(f"Kunde: {preview.get('customer', '—')}")
        lines.append(f"E-Mail: {preview.get('email', '—')}")
        lines.append("")
        lines.append("Positionen:")
        items = _list_payload(preview.get("items"))
        for item in items:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- {item.get('qty', '1')}x [{item.get('sku', '—')}] {item.get('name', '—')} -> {item.get('status', '—')}"
            )

        missing = preview.get("missing_skus") if isinstance(preview.get("missing_skus"), list) else []
        if missing:
            lines.append("")
            lines.append("Fehlende/ungültige SKU-Mappings:")
            for sku in missing:
                lines.append(f"- {sku}")

        auto_create = preview.get("auto_create_skus") if isinstance(preview.get("auto_create_skus"), list) else []
        if auto_create:
            lines.append("")
            lines.append("Öffnen vor dem Entwurf den Produktdialog:")
            for sku in auto_create:
                lines.append(f"- {sku}")

        can_create = bool(preview.get("can_create"))
        dlg.set_preview_result("\n".join(lines), ok=can_create)

    def _on_draft_preview_error(self, dlg: _DraftInvoiceDialog, exc: Exception) -> None:
        if self._shutting_down:
            return
        dlg.set_preview_result(f"Vorschau fehlgeschlagen:\n{exc}", ok=False)

    def _reset_stuecke(self) -> None:
        self._piece_config_seq += 1
        if self._piece_config_worker is not None and self._piece_config_worker.isRunning():
            self._piece_config_worker.cancel()
        self._current_piece_blocks = []
        self._piece_print_buttons = []
        self._piece_quantity_inputs = []
        self._piece_quantity_controls = []
        self._piece_model.set_pieces([])
        self._piece_list.hide()
        self._stuecke_hint.setText("—")
        self._stuecke_hint.show()
        self._gb_stuecke.hide()

    def _load_stuecke(self, order_reference: str) -> None:
        self._load_wix_context(order_reference)

    def _create_unreleased_product_from_alias(
        self,
        *,
        raw_title: str,
        quantity: int = 1,
        note: str = "",
    ) -> str | None:
        """Create an XW-010 work from a Wix alias, then collect its print plan."""
        current_worker = self._unreleased_catalog_worker
        if current_worker is not None and current_worker.isRunning():
            signals: AppSignals = self._container.resolve(AppSignals)
            signals.status_message.emit("Unreleased-Katalog wird gerade aktualisiert.", 3000)
            return None

        raw_input = str(raw_title or "").strip()
        lines = [line.strip() for line in raw_input.splitlines() if line.strip()]
        first_line = lines[0] if lines else raw_input
        container = self._container

        def prepare() -> tuple[ProductCatalogService, str, str, list[str]]:
            catalog: ProductCatalogService = container.resolve(ProductCatalogService)
            resolution = catalog.resolve_unreleased_title(first_line)
            if resolution.is_resolved and resolution.canonical_name:
                initial_canonical = resolution.canonical_name
                initial_owner = resolution.owner
                existing = next(
                    (
                        product
                        for product in catalog.list_unreleased_products()
                        if product.canonical_name.casefold() == initial_canonical.casefold()
                    ),
                    None,
                )
                existing_aliases = list(existing.aliases) if existing else []
                initial_aliases = list(dict.fromkeys([*existing_aliases, *lines, raw_input]))
            else:
                initial_canonical = clean_unreleased_match_title(first_line) or first_line
                initial_owner = ""
                initial_aliases = list(dict.fromkeys([*lines, raw_input])) if raw_input else []
            return catalog, initial_canonical, initial_owner, initial_aliases

        worker = BackgroundWorker(prepare)
        self._unreleased_catalog_worker = worker

        def on_prepared(payload: object) -> None:
            if self._shutting_down:
                return
            if not isinstance(payload, tuple) or len(payload) != 4:
                QMessageBox.warning(
                    self, "Unreleased-Katalog", "Der Katalog lieferte ungueltige Daten."
                )
                return
            catalog, initial_canonical, initial_owner, initial_aliases = payload
            if not isinstance(catalog, ProductCatalogService):
                QMessageBox.warning(
                    self, "Unreleased-Katalog", "Der Katalogservice ist nicht verfuegbar."
                )
                return
            if self._unreleased_catalog_worker is worker:
                self._unreleased_catalog_worker = None

            dialog = UnreleasedProductEditDialog(
                catalog,
                canonical_name=str(initial_canonical),
                owner=str(initial_owner),
                aliases=list(initial_aliases),
                source_aliases=[raw_input] if raw_input else [],
                continue_label="NEXT",
                title=(
                    f"Unreleased-Produkt anlegen \u2013 Schritt 1 von 2 ({first_line})"
                    if first_line
                    else "Unreleased-Produkt anlegen \u2013 Schritt 1 von 2"
                ),
                parent=self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return

            canonical_name, owner, aliases = dialog.get_data()

            def saved(ok: bool, error: str, _result: object) -> None:
                if not ok:
                    QMessageBox.warning(
                        self,
                        "Unreleased-Produkt",
                        f"Das Produkt konnte nicht dauerhaft gespeichert werden.\n\n{error}",
                    )
                    return
                signals = self._container.resolve(AppSignals)
                signals.status_message.emit(
                    f"Unreleased-Produkt '{canonical_name}' gespeichert.",
                    5000,
                )
                self._cache_unreleased_product_title(raw_input, canonical_name)
                self._render_active_print_tab()
                from xw_office.ui.modules.rechnungen.print_dialog import (
                    _configure_missing_piece_print,
                )

                piece_block = PieceBlock(
                    sku="XW-010",
                    name=canonical_name,
                    qty_needed=max(1, int(quantity or 1)),
                    note=str(note or "").strip(),
                    is_unreleased=True,
                    stock_status=None,
                )
                _configure_missing_piece_print(self, self._container, piece_block)
                self._refresh_open_invoice_overview()

            self._run_unreleased_settings_write(
                lambda: catalog.add_or_update_unreleased_product(
                    canonical_name,
                    owner=owner,
                    aliases=aliases,
                ),
                saved,
            )

        def on_error(exc: Exception) -> None:
            if self._unreleased_catalog_worker is worker:
                self._unreleased_catalog_worker = None
            if not self._shutting_down:
                QMessageBox.warning(
                    self,
                    "Unreleased-Katalog",
                    f"Der Katalog konnte nicht geladen werden.\n\n{exc}",
                )

        worker.signals.result.connect(on_prepared)
        worker.signals.error.connect(on_error)
        worker.signals.finished.connect(
            lambda current=worker: setattr(self, "_unreleased_catalog_worker", None)
            if self._unreleased_catalog_worker is current
            else None
        )
        worker.start()
        return None

    def _cache_unreleased_product_title(self, raw_input: str, canonical_name: str) -> None:
        aliases = {line.strip().casefold() for line in raw_input.splitlines() if line.strip()}
        if raw_input.strip():
            aliases.add(raw_input.strip().casefold())
        candidates = [*self._open_overview_products, *self._session_print_products]
        for item in candidates:
            if (
                str(item.sku or "").strip().upper() != "XW-010"
                or str(item.title or "").strip().casefold() not in aliases
            ):
                continue
            key = self._open_product_check_key(item)
            block = self._open_product_prepared_blocks.get(key)
            if block is None:
                block = self._basic_piece_block_from_open_product(item)
            block.name = canonical_name
            self._open_product_prepared_blocks[key] = block

    def _on_add_unreleased_from_item(self, item: PrintProductAggregate) -> None:
        self._create_unreleased_product_from_alias(
            raw_title=str(item.title or "").strip(),
            quantity=max(1, int(self._open_product_quantity(item) or 1)),
            note=str(item.description or "").strip(),
        )

    def clarify_unreleased_start_issues(
        self,
        issues: object,
        *,
        on_complete: Callable[[bool, str], None] | None = None,
        should_abort: Callable[[], bool] | None = None,
    ) -> None:
        """Clarify START aliases and persist each choice off the UI thread."""
        if not isinstance(issues, (list, tuple)):
            if on_complete is not None:
                on_complete(True, "")
            return
        try:
            catalog: ProductCatalogService = self._container.resolve(ProductCatalogService)
        except KeyError:
            if on_complete is not None:
                on_complete(True, "")
            return
        unique_issues: list[object] = []
        seen: set[str] = set()
        for issue in issues:
            raw_title = str(getattr(issue, "raw_title", "") or "").strip()
            if not raw_title:
                continue
            key = raw_title.casefold()
            if key in seen:
                continue
            seen.add(key)
            unique_issues.append(issue)

        def finish(ok: bool, error: str = "") -> None:
            if on_complete is not None:
                on_complete(ok, error)

        if self._unreleased_catalog_worker is not None and self._unreleased_catalog_worker.isRunning():
            finish(False, "Eine andere Unreleased-Katalogaktion ist noch aktiv.")
            return

        def clarify_issue(index: int) -> None:
            if self._shutting_down or (should_abort is not None and should_abort()):
                finish(False, "Rechnungsansicht wird geschlossen.")
                return
            if index >= len(unique_issues):
                finish(True)
                return
            issue = unique_issues[index]
            raw_title = str(getattr(issue, "raw_title", "") or "").strip()
            order_reference = str(getattr(issue, "wix_order_number", "") or "").strip()
            piece = PieceBlock(
                sku="XW-010",
                name=raw_title,
                qty_needed=max(1, int(getattr(issue, "quantity", 1) or 1)),
                note=str(getattr(issue, "wix_description", "") or "").strip(),
                is_unreleased=True,
            )
            split_pieces = self._split_unreleased_piece(piece, catalog, order_reference)

            def clarify_piece(piece_index: int) -> None:
                if piece_index >= len(split_pieces):
                    clarify_issue(index + 1)
                    return
                split_piece = split_pieces[piece_index]
                resolution = catalog.resolve_unreleased_title(split_piece.name)
                if resolution.is_resolved:
                    split_piece.name = resolution.canonical_name
                    clarify_piece(piece_index + 1)
                    return
                dialog = UnreleasedTitleDialog(
                    catalog,
                    raw_title=split_piece.name,
                    context=f"Wix-Bestellung: {order_reference or 'unbekannt'} · SKU: {split_piece.sku}",
                    parent=self,
                )
                decision = dialog.decision()
                if decision is None:
                    finish(False, "Unreleased-Zuordnung wurde abgebrochen.")
                    return

                if decision.create_product:
                    product_dialog = UnreleasedProductEditDialog(
                        catalog,
                        canonical_name=clean_unreleased_match_title(decision.raw_title)
                        or decision.raw_title,
                        owner="",
                        aliases=[decision.raw_title],
                        source_aliases=[decision.raw_title],
                        continue_label="NEXT",
                        title=f"Unreleased-Produkt anlegen – Schritt 1 von 2 ({decision.raw_title})",
                        parent=self,
                    )
                    if product_dialog.exec() != QDialog.DialogCode.Accepted:
                        finish(False, "Anlage des Unreleased-Produkts wurde abgebrochen.")
                        return
                    canonical_name, owner, aliases = product_dialog.get_data()

                    def write() -> None:
                        catalog.add_or_update_unreleased_product(
                            canonical_name,
                            owner=owner,
                            aliases=aliases,
                        )

                    saved_name = canonical_name
                else:

                    def write() -> None:
                        catalog.save_unreleased_resolution(
                            decision.raw_title,
                            canonical_name=decision.canonical_name,
                            owner=decision.owner,
                        )

                    saved_name = decision.canonical_name

                def saved(ok: bool, error: str, _result: object) -> None:
                    if not ok:
                        QMessageBox.warning(
                            self,
                            "Unreleased-Zuordnung",
                            f"Die Zuordnung konnte nicht dauerhaft gespeichert werden. START wurde angehalten.\n\n{error}",
                        )
                        finish(False, error)
                        return
                    split_piece.name = saved_name
                    if should_abort is not None and should_abort():
                        finish(False, "START wurde gestoppt.")
                        return
                    if decision.create_product:
                        signals: AppSignals = self._container.resolve(AppSignals)
                        signals.status_message.emit(
                            f"Unreleased-Produkt '{saved_name}' gespeichert.", 5000
                        )
                        self._render_active_print_tab()
                        from xw_office.ui.modules.rechnungen.print_dialog import (
                            _configure_missing_piece_print,
                        )

                        _configure_missing_piece_print(self, self._container, split_piece)
                        self._refresh_open_invoice_overview()
                    clarify_piece(piece_index + 1)

                self._run_unreleased_settings_write(write, saved)

            clarify_piece(0)

        if catalog.unreleased_products_loaded:
            clarify_issue(0)
            return

        worker_error = ""
        worker = BackgroundWorker(catalog.list_unreleased_products)
        self._unreleased_catalog_worker = worker

        def warm_error(exc: Exception) -> None:
            nonlocal worker_error
            worker_error = str(exc)

        def warm_finished() -> None:
            if self._unreleased_catalog_worker is not worker:
                return
            self._unreleased_catalog_worker = None
            if self._shutting_down or worker.cancelled:
                return
            if worker_error:
                QMessageBox.warning(
                    self,
                    "Unreleased-Katalog",
                    f"Der Katalog konnte nicht geladen werden. START wurde angehalten.\n\n{worker_error}",
                )
                finish(False, worker_error)
                return
            clarify_issue(0)

        worker.signals.error.connect(warm_error)
        worker.signals.finished.connect(warm_finished)
        worker.start()

    def _run_unreleased_settings_write(
        self,
        write: Callable[[], object | None],
        on_done: Callable[[bool, str, object], None],
    ) -> None:
        """Persist a user-approved catalog decision without blocking Qt."""
        if self._unreleased_catalog_worker is not None and self._unreleased_catalog_worker.isRunning():
            on_done(False, "Eine andere Unreleased-Einstellung wird gerade gespeichert.", None)
            return
        result: object = None
        error = ""
        worker = BackgroundWorker(write)
        self._unreleased_catalog_worker = worker
        self._table.setEnabled(False)

        def on_result(value: object) -> None:
            nonlocal result
            result = value

        def on_error(exc: Exception) -> None:
            nonlocal error
            error = str(exc)

        def on_finished() -> None:
            if self._unreleased_catalog_worker is not worker:
                return
            self._unreleased_catalog_worker = None
            if not self._shutting_down:
                self._table.setEnabled(True)
            if self._shutting_down or worker.cancelled:
                return
            on_done(not error, error, result)

        worker.signals.result.connect(on_result)
        worker.signals.error.connect(on_error)
        worker.signals.finished.connect(on_finished)
        worker.start()

    def _split_unreleased_piece(
        self,
        piece: PieceBlock,
        catalog: ProductCatalogService,
        order_reference: str,
    ) -> list[PieceBlock]:
        if not piece.is_unreleased or int(piece.qty_needed or 0) <= 1:
            return [piece]
        quantity = max(1, int(piece.qty_needed))
        titles = catalog.split_unreleased_titles([piece.name], quantity)
        if len(titles) != quantity:
            dialog = UnreleasedTitleSplitDialog(
                quantity=quantity,
                initial_text="\n".join(titles),
                context=f"Wix-Bestellung: {order_reference or 'unbekannt'} · SKU: {piece.sku}",
                parent=self,
            )
            clarified = dialog.titles()
            if clarified is None:
                return [piece]
            titles = clarified
        return [replace(piece, name=title, qty_needed=1) for title in titles]

    def _on_stuecke_loaded(
        self,
        items: object,
        *,
        catalog_warmed: bool = False,
        preexpanded_pieces: list[PieceBlock] | None = None,
        aliases_clarified: bool = False,
    ) -> None:
        requested_ref = ""
        payload_items: object = items
        if isinstance(items, dict):
            requested_ref = str(items.get("__requested_ref") or "").strip()
            payload_items = items.get("items")
        selected = self._selected_summary()
        current_ref = selected.order_reference.strip() if selected is not None else ""
        if requested_ref and requested_ref != current_ref:
            return
        if not catalog_warmed:
            catalog_to_warm = self._container.get_if_resolved(ProductCatalogService)
            if catalog_to_warm is None or not catalog_to_warm.unreleased_products_loaded:
                self._piece_config_seq += 1
                config_seq = self._piece_config_seq
                if self._piece_config_worker is not None and self._piece_config_worker.isRunning():
                    self._piece_config_worker.cancel()
                self._stuecke_hint.setText("Katalogdaten werden geladen...")
                self._stuecke_hint.show()
                self._gb_stuecke.show()

                def warm_catalog() -> object:
                    try:
                        catalog: ProductCatalogService = self._container.resolve(
                            ProductCatalogService
                        )
                    except KeyError:
                        return None
                    return catalog.list_unreleased_products()

                worker = BackgroundWorker(warm_catalog)
                worker.signals.result.connect(
                    lambda _products, source=items, token=config_seq: self._on_unreleased_catalog_warmed(
                        source, token
                    )
                )
                worker.signals.error.connect(
                    lambda exc, token=config_seq: self._on_piece_config_error(token, exc)
                )
                worker.signals.finished.connect(
                    lambda current=worker: self._on_piece_config_finished(current)
                )
                self._piece_config_worker = worker
                worker.start()
                return
        self._piece_config_seq += 1
        config_seq = self._piece_config_seq
        if self._piece_config_worker is not None and self._piece_config_worker.isRunning():
            self._piece_config_worker.cancel()

        self._gb_stuecke.show()
        self._piece_print_buttons = []
        self._piece_quantity_inputs = []
        self._piece_quantity_controls = []
        self._piece_model.set_pieces([])
        self._piece_list.hide()
        self._stuecke_hint.hide()
        if not isinstance(payload_items, list) or not payload_items:
            self._stuecke_hint.setText("Keine Positionen gefunden.")
            self._stuecke_hint.show()
            return
        deduped: list[PieceBlock] = []
        seen: set[tuple[str, str, int, str]] = set()
        try:
            catalog: ProductCatalogService | None = self._container.resolve(ProductCatalogService)
        except KeyError:
            catalog = None
        expanded_pieces: list[PieceBlock] = list(preexpanded_pieces or [])
        if preexpanded_pieces is None:
            for piece in payload_items:
                if not isinstance(piece, PieceBlock):
                    continue
                if catalog is not None:
                    expanded_pieces.extend(
                        self._split_unreleased_piece(piece, catalog, requested_ref or current_ref)
                    )
                else:
                    expanded_pieces.append(piece)
        if catalog is not None and not aliases_clarified:
            unresolved = [
                piece
                for piece in expanded_pieces
                if piece.is_unreleased
                and not catalog.resolve_unreleased_title(piece.name).is_resolved
            ]
            if unresolved:
                issues = [
                    UnreleasedTitleIssue(
                        raw_title=piece.name,
                        wix_order_number=requested_ref or current_ref,
                        quantity=1,
                        wix_description=piece.note,
                    )
                    for piece in unresolved
                ]
                self._stuecke_hint.setText("Unreleased-Titel werden geklärt...")
                self._stuecke_hint.show()

                def aliases_ready(
                    _ok: bool,
                    _error: str,
                    *,
                    source: object = items,
                    pieces: list[PieceBlock] = expanded_pieces,
                ) -> None:
                    for candidate in pieces:
                        resolution = catalog.resolve_unreleased_title(candidate.name)
                        if resolution.is_resolved:
                            candidate.name = resolution.canonical_name
                    self._on_stuecke_loaded(
                        source,
                        catalog_warmed=True,
                        preexpanded_pieces=pieces,
                        aliases_clarified=True,
                    )

                self.clarify_unreleased_start_issues(
                    issues,
                    on_complete=aliases_ready,
                )
                return
        for piece in expanded_pieces:
            if not isinstance(piece, PieceBlock):
                continue
            key = (
                str(piece.sku or "").strip().upper(),
                str(piece.name or "").strip(),
                int(piece.qty_needed or 0),
                str(piece.note or "").strip(),
            )
            if key in seen:
                continue
            seen.add(key)
            deduped.append(piece)

        print_enabled = self._print_allowed
        self._stuecke_hint.setText("Produkt- und Druckdaten werden geladen...")
        self._stuecke_hint.show()

        def job() -> dict[str, object]:
            catalog_service: ProductCatalogService | None
            try:
                catalog_service = self._container.resolve(ProductCatalogService)
            except KeyError:
                catalog_service = None
            invoice_service: InvoiceProcessingService = self._container.resolve(
                InvoiceProcessingService
            )
            model_rows: list[dict[str, object]] = []
            for item in deduped:
                if catalog_service is not None:
                    resolve_piece_print_config(catalog_service, item)
                flagged_for_print = bool(
                    item.is_unreleased or invoice_service.is_flagged_sku(item.sku)
                )
                show_print_controls = not (item.product is not None and item.product.is_digital)
                model_rows.append(
                    {
                        "block": item,
                        "flagged": bool(flagged_for_print and show_print_controls),
                        "quantity": self._default_piece_print_qty(item),
                        "header": self._piece_header_text(item, flagged_for_print),
                        "details": self._piece_detail_lines(item),
                        "stock": self._piece_stock_text(item),
                        "stock_color": self._piece_stock_color(item),
                        "print_enabled": print_enabled,
                    }
                )
            return {
                "seq": config_seq,
                "requested_ref": requested_ref,
                "pieces": deduped,
                "rows": model_rows,
            }

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_piece_configured)
        worker.signals.error.connect(
            lambda exc, token=config_seq: self._on_piece_config_error(token, exc)
        )
        worker.signals.finished.connect(
            lambda current=worker: self._on_piece_config_finished(current)
        )
        self._piece_config_worker = worker
        worker.start()

    def _on_unreleased_catalog_warmed(self, items: object, sequence: int) -> None:
        if sequence != self._piece_config_seq or self._shutting_down:
            return
        requested_ref = ""
        if isinstance(items, dict):
            requested_ref = str(items.get("__requested_ref") or "").strip()
        selected = self._selected_summary()
        current_ref = selected.order_reference.strip() if selected is not None else ""
        if requested_ref and requested_ref != current_ref:
            return
        self._on_stuecke_loaded(items, catalog_warmed=True)

    def _on_piece_configured(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        try:
            sequence = int(data.get("seq") or 0)
        except (TypeError, ValueError):
            return
        if sequence != self._piece_config_seq or self._shutting_down:
            return
        requested_ref = str(data.get("requested_ref") or "").strip()
        selected = self._selected_summary()
        current_ref = selected.order_reference.strip() if selected is not None else ""
        if requested_ref and requested_ref != current_ref:
            return
        pieces = data.get("pieces")
        rows = data.get("rows")
        if not isinstance(pieces, list) or not isinstance(rows, list):
            self._on_piece_config_error(sequence, RuntimeError("Ungueltige Produktdaten"))
            return
        self._current_piece_blocks = [piece for piece in pieces if isinstance(piece, PieceBlock)]
        self._piece_model.set_pieces([row for row in rows if isinstance(row, dict)])
        self._stuecke_hint.hide()
        self._piece_list.show()

    def _resize_piece_list(self) -> None:
        """Only occupy space for existing products, up to five visible rows."""
        heights = [
            self._piece_list.sizeHintForRow(row)
            for row in range(min(5, self._piece_model.rowCount()))
        ]
        self._piece_list.setFixedHeight(max(56, sum(max(0, h) for h in heights) + 4))

    def _on_piece_config_error(self, sequence: int, exc: Exception) -> None:
        if sequence != self._piece_config_seq or self._shutting_down:
            return
        logger.warning("Invoice product data could not be prepared: %s", exc)
        self._stuecke_hint.setText(f"Produktdaten konnten nicht geladen werden: {exc}")
        self._stuecke_hint.show()

    def _on_piece_config_finished(self, worker: BackgroundWorker) -> None:
        if self._piece_config_worker is worker:
            self._piece_config_worker = None

    def _on_product_print_clicked(
        self,
        block: PieceBlock,
        quantity: int | None = None,
        *,
        on_accepted: Callable[[], None] | None = None,
    ) -> None:
        if not self._print_allowed:
            return
        from xw_office.ui.modules.rechnungen.print_dialog import prepare_piece_pdf_print

        print_key = str(
            (block.product.sevdesk_part_id if block.product is not None else "")
            or block.sku
            or block.name
        ).strip().casefold()
        if print_key in self._active_individual_print_keys:
            self._container.resolve(AppSignals).status_message.emit(
                f"Produktdruck fuer {block.sku or block.name} laeuft bereits.", 5000
            )
            return
        self._active_individual_print_keys.add(print_key)
        qty = max(1, int(quantity or self._default_piece_print_qty(block)))
        prepare_started_at = time.perf_counter()
        try:
            job = prepare_piece_pdf_print(self, self._container, piece=block, copies=qty, wait=True)
        except Exception:
            logger.info(
                "Product print phase=prepare sku=%s elapsed_ms=%d outcome=error",
                block.sku,
                int((time.perf_counter() - prepare_started_at) * 1000),
            )
            self._active_individual_print_keys.discard(print_key)
            raise
        logger.info(
            "Product print phase=prepare sku=%s elapsed_ms=%d outcome=%s",
            block.sku,
            int((time.perf_counter() - prepare_started_at) * 1000),
            "ready" if job is not None else "cancelled_or_unavailable",
        )
        if job is None:
            self._active_individual_print_keys.discard(print_key)
            return

        row = self._table.selected_source_row()
        invoice_ref = ""
        if row is not None and 0 <= row < len(self._summaries):
            invoice_ref = self._summaries[row].invoice_number or self._summaries[row].id

        self._piece_model.show_print_confirmation(block)
        if on_accepted is not None:
            on_accepted()
        signals: AppSignals = self._container.resolve(AppSignals)
        signals.status_message.emit(f"Produktdruck fuer {block.sku} eingereiht ({qty}x).", 5000)

        def worker_job() -> dict[str, object]:
            engine: PrintDecisionEngine = self._container.resolve(PrintDecisionEngine)
            inventory: InventoryService = self._container.resolve(InventoryService)
            from xw_office.ui.modules.rechnungen.product_print_controller import (
                InvoiceProductPrintController,
            )

            return InvoiceProductPrintController(engine, inventory).execute(
                block,
                qty,
                invoice_ref=invoice_ref,
                print_job=job,
            )

        handle: JobHandle

        def finished() -> None:
            self._on_individual_product_print_finished(handle, print_key)

        try:
            handle = self._background_jobs.submit_callable(
                queue="printing",
                priority=20,
                key=f"product-print:{block.sku}:{time.monotonic_ns()}",
                fn=lambda _token: worker_job(),
                on_result=self._on_product_print_result,
                on_error=self._on_product_print_error,
                on_finished=finished,
                owner=self,
                replace="allow_parallel",
            )
        except Exception:
            self._active_individual_print_keys.discard(print_key)
            raise
        self._product_print_handles.append(handle)

    def _on_product_print_result(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        sku = str(data.get("sku") or "").strip() or "Produkt"
        qty = str(data.get("quantity") or "").strip() or "?"
        claim_warning = str(data.get("claim_warning") or "").strip()
        printed = str(data.get("printed") or "").strip()
        warning = str(data.get("stock_warning") or "").strip()
        local_warning = str(data.get("local_warning") or "").strip()
        print_warning = str(data.get("print_warning") or "").strip()
        signals: AppSignals = self._container.resolve(AppSignals)
        if claim_warning:
            details = [claim_warning]
            if warning:
                details.append(warning)
            if local_warning:
                details.append(local_warning)
            message = f"{sku}: Druck gesperrt: {'; '.join(details)}"
            if printed:
                message += f" Erfolgreich gedruckt: {printed}"
            signals.status_message.emit(message, 12000)
            blocked_claim = data.get("blocked_claim")
            if isinstance(blocked_claim, OperationClaim) and not self._shutting_down:
                self._show_product_print_blocked(sku, blocked_claim, message)
        elif print_warning and warning:
            signals.status_message.emit(
                f"{sku}: nur {qty}x gedruckt, Bestand nicht gebucht ({warning}). Rest abgebrochen: {print_warning}",
                12000,
            )
        elif print_warning:
            signals.status_message.emit(
                f"{sku}: nur {qty}x gedruckt und gebucht, Rest abgebrochen: {print_warning}",
                12000,
            )
        elif warning:
            signals.status_message.emit(f"{sku}: Druckauftrag {qty}x bestaetigt; Bestand nicht gebucht.", 8000)
        elif local_warning:
            signals.status_message.emit(
                f"{sku}: Druck bestaetigt und sevDesk gebucht; lokaler Spiegel konnte nicht aktualisiert werden.",
                10000,
            )
        else:
            signals.status_message.emit(f"{sku}: Druckauftrag {qty}x bestaetigt; Bestand aktualisiert.", 5000)

    def _show_product_print_blocked(self, sku: str, claim: OperationClaim, message: str) -> None:
        """Do not silently release a previously confirmed, unbooked production run."""
        if claim.state != "unknown" or claim.error != MISSING_PART_AFTER_PRINT:
            QMessageBox.warning(self, "Produktdruck gesperrt", message)
            return
        answer = QMessageBox.question(
            self,
            "Vorherigen Produktdruck abgleichen",
            f"{sku}: Ein vorheriger Druck wurde vom Drucksystem bestaetigt, aber nicht im Bestand gebucht, "
            "weil die sevDesk-Verknuepfung fehlte.\n\n"
            "Bitte zuerst den Papierausdruck, die Windows-Druckwarteschlange und den sevDesk-Bestand "
            "abgleichen und den Bestand bei Bedarf korrigieren.\n\n"
            "Sind der vorherige Druck und der Bestand abgeglichen und keine alten Druckauftraege mehr offen?\n\n"
            "Ja hebt nur die Sperre auf. Ein neuer Druck startet erst bei einem weiteren Klick.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        from xw_office.ui.modules.rechnungen.print_dialog import _run_worker_with_ui_pump

        engine = self._container.resolve(PrintDecisionEngine)
        _result, failure = _run_worker_with_ui_pump(self, engine.reconcile_missing_part_print, claim)
        if failure is not None:
            QMessageBox.warning(self, "Produktdruck gesperrt", str(failure))
            return
        self._container.resolve(AppSignals).status_message.emit(
            f"{sku}: Vorheriger Druck abgeglichen. Neuer Druck kann gestartet werden.", 12000
        )

    def _on_product_print_error(self, exc: Exception) -> None:
        if self._shutting_down:
            return
        QMessageBox.critical(
            self,
            "Produktdruck fehlgeschlagen",
            f"Die Produkt-PDF konnte nicht ueber den hinterlegten Druckplan gedruckt werden:\n\n{exc}",
        )

    def _on_product_print_finished(self) -> None:
        self._product_print_worker = None
        if self._shutting_down:
            return
        self._set_piece_print_controls_enabled(self._print_allowed)
        self._update_print_all_products_button()
        self._update_plc_controls()

    def _on_individual_product_print_finished(self, handle: JobHandle, print_key: str) -> None:
        if handle in self._product_print_handles:
            self._product_print_handles.remove(handle)
        self._active_individual_print_keys.discard(print_key)
        if not self._shutting_down:
            self._update_print_all_products_button()

    @staticmethod
    def _default_piece_print_qty(block: PieceBlock) -> int:
        return max(1, int(block.qty_needed or 1))

    def _set_piece_print_controls_enabled(self, enabled: bool) -> None:
        self._piece_model.set_print_enabled(enabled)
        self._piece_list.viewport().update()
        for button in self._piece_print_buttons:
            button.setEnabled(enabled)
        for qty_input in self._piece_quantity_inputs:
            qty_input.setEnabled(enabled)

    def _on_product_manage_clicked(self, block: PieceBlock) -> None:
        from xw_office.ui.modules.rechnungen.print_dialog import _configure_missing_piece_print

        if _configure_missing_piece_print(self, self._container, block):
            signals: AppSignals = self._container.resolve(AppSignals)
            signals.status_message.emit(f"Druckkonfiguration fuer {block.sku} gespeichert.", 5000)
            self._on_stuecke_loaded(self._current_piece_blocks)
            return
        signals = self._container.resolve(AppSignals)
        signals.status_message.emit(
            f"Druckkonfiguration fuer {block.sku} nicht geaendert.",
            5000,
        )

    @staticmethod
    def _piece_header_text(block: PieceBlock, flagged_for_print: bool) -> str:
        marker = " ★" if flagged_for_print else ""
        return f"×{block.qty_needed}  [{block.sku}]  {block.name}{marker}"

    @staticmethod
    def _piece_detail_lines(block: PieceBlock) -> list[str]:
        note = str(block.note or "").strip()
        if not note:
            return []
        parts = [part.strip() for part in note.split(" | ") if part.strip()]
        sku = str(block.sku or "").strip().upper()
        if sku in {"XW-010", "XW-011"}:
            return [
                part
                for part in parts
                if not normalize_legacy_title(part).startswith("name des stuckes der stucke")
            ]
        return parts

    @staticmethod
    def _piece_stock_text(block: PieceBlock) -> str:
        if block.product is None:
            return "Produkt im neuen Repo noch nicht gepflegt"
        if block.product.is_digital:
            return "Digital"
        if block.stock_status is None:
            qty = max(1, int(block.print_qty or block.qty_needed or 1))
            return f"Bestand unbekannt – {qty}x drucken"
        on_hand = int(block.stock_status.on_hand)
        if on_hand <= 0:
            qty = max(1, int(block.print_qty or block.qty_needed or 1))
            return f"Leer – {qty}x drucken"
        if block.needs_print:
            qty = max(1, int(block.print_qty or block.qty_needed or 1))
            return f"Zu wenig ({on_hand} Stk) – {qty}x drucken"
        if block.stock_status.needs_reprint:
            return f"Niedriger Bestand ({on_hand} Stk)"
        return f"Im Lager ({on_hand} Stk)"

    @staticmethod
    def _piece_stock_color(block: PieceBlock) -> str:
        if block.product is None:
            return "#9e9e9e"
        if block.product.is_digital:
            return "#64748b"
        if block.needs_print:
            return "#ef4444"
        if block.stock_status is not None and block.stock_status.needs_reprint:
            return "#f59e0b"
        return "#16a34a"

    @staticmethod
    def _describe_piece_print_config(block: PieceBlock) -> str:
        path = block.print_file_path
        if path is None:
            return "kein PDF-Pfad hinterlegt"
        if block.print_plan:
            parts: list[str] = []
            for entry in block.print_plan:
                if not isinstance(entry, dict):
                    continue
                range_text = str(entry.get("range") or "").strip() or "Alle Seiten"
                profile_id = str(entry.get("profile_id") or "").strip() or "?"
                parts.append(f"{range_text} -> {profile_id}")
            return " / ".join(parts) if parts else "Print-Plan vorhanden"
        if str(block.print_profile_id or "").strip():
            return f"Profil {block.print_profile_id}"
        return "PDF vorhanden, aber kein Druckplan"

    def _on_stuecke_error(self, exc: Exception) -> None:
        logger.warning("Stücke fetch failed: %s", exc)
        self._stuecke_hint.setText(f"Fehler: {exc}")
        self._stuecke_hint.show()
