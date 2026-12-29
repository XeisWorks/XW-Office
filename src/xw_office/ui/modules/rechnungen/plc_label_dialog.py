"""PLC label export dialog (ported from legacy Tkinter flow)."""
from __future__ import annotations

import math
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QTabWidget
from xw_office.ui.modules.rechnungen.plc_evidence_dialog import PlcEvidenceDialog
from xw_office.services.plc.archived_reprint import verified_pair
from xw_office.services.plc import allocation, documents, shipment_documents
from xw_office.ui.modules.rechnungen import packing_distribution, packing_draft, shipping_release, shipping_remainder
from xw_office.repositories.plc_shipment import PlcShipmentRepository

from xw_office.ui.widgets.semantic_text import set_text_role
from xw_office.ui.widgets.actions import ActionButton

import json
import logging
import os
import re
import time
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QStyle,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QLineEdit,
)

from xw_office.core.worker import BackgroundWorker
from xw_office.repositories.shipping_print import print_job_id
from xw_office.services.plc.polling import (
    DEFAULT_PLC_IMPORT_DIR,
    DEFAULT_TEST_PLC_IMPORT_DIR,
    PlcConfig,
    ShipmentAddress,
    write_import_file,
)
from xw_office.services.plc.models import (
    PlcCustomsArticle,
    PlcParcel,
    PlcShipmentDraft,
    build_polling_lines,
    clean_reference,
    parse_shipment_address_lines,
    requires_customs_declaration,
)
from xw_office.services.plc.pricing import quote_plc_price
from xw_office.services.plc.customs_document import (
    PlcCustomsPrintDetails,
    customs_signature_path,
    ensure_customs_a5_print_file,
    load_customs_signature,
)
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.services.plc.packing_list import PackingListContext, PackingListItem
from xw_office.services.plc.partial_fulfillment import PartialFulfillmentStore
from xw_office.services.plc.service import PlcDuplicateShipmentError, PlcShipmentService, ShipmentArchive
from xw_office.services.plc.webservice import PlcWebserviceResult, webservice_settings_from_secrets
from xw_office.services.printing.print_jobs import (
    PageOrientationName,
    PageSizeName,
    PdfPrintJob,
)
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.secrets.service import SecretService
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.ui.modules.rechnungen.shipping_context import DialogContext as _PlcDialogContext, load_context
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.shipping.countries import (
    country_name_en,
    country_names_en,
    country_search_names,
)
from xw_office.services.wix.client import WixOrderItem

if TYPE_CHECKING:
    from xw_office.core.container import Container
    from xw_office.ui.modules.rechnungen.shipping_workspace import PrintStatus

logger = logging.getLogger(__name__)

_EU_PRODUCT_ID = "45"
_CUSTOMS_DESCRIPTION = "Printed sheet music books"
_CUSTOMS_ARTICLE_NAME = "Printed sheet music book"
_CUSTOMS_ORIGIN_ISO2 = "AT"
_CUSTOMS_HS_TARIFF = "49040000"
_SUCCESS_OVERLAY_MS = 700
_MAX_PARCEL_GROSS_WEIGHT_KG = 12.0
_PACKING_WEIGHT_RESERVE_KG = 0.8
_PACKING_TARGET_NET_WEIGHT_KG = _MAX_PARCEL_GROSS_WEIGHT_KG - _PACKING_WEIGHT_RESERVE_KG
_PACKAGE_QUANTITY_PATTERN = re.compile(r"^(\d+)(?:\s*\+\s*(\d+))?$")
_PAGE_SIZES: dict[str, PageSizeName] = {"": "", "A4": "A4", "A5": "A5"}
_PAGE_ORIENTATIONS: dict[str, PageOrientationName] = {
    "": "",
    "portrait": "portrait",
    "landscape": "landscape",
}


def _page_size(value: object, fallback: PageSizeName) -> PageSizeName:
    size = _PAGE_SIZES.get(str(value or ""), fallback)
    return size or fallback


def _page_orientation(value: object, fallback: PageOrientationName) -> PageOrientationName:
    orientation = _PAGE_ORIENTATIONS.get(str(value or ""), fallback)
    return orientation or fallback


def queue_archived_plc_label(
    container: Container,
    pdf_path: str | os.PathLike[str],
    reference: str,
) -> str:
    """Queue an already archived PLC label without contacting PLC again."""
    secrets: SecretService = container.resolve(SecretService)
    printer = secrets.get_secret("PLC_LABEL_PRINTER").strip()
    profile = container.config.printing.resolve_profile("plc_label")
    if not printer and profile is None:
        profile = container.config.printing.resolve_profile("label")
    if not printer and profile is not None:
        printer = profile.printer_name.strip()
    if not printer:
        printer = str(container.config.printing.label_printer or "").strip()
    if not printer:
        raise RuntimeError("PLC-Labeldrucker ist nicht konfiguriert")
    if not os.path.isfile(pdf_path):
        raise RuntimeError(f"Archiviertes PLC-PDF fehlt: {pdf_path}")
    queue: PrintQueueService = container.resolve(PrintQueueService)
    return queue.enqueue(
        PdfPrintJob(
            id=print_job_id(),
            pdf_path=os.fspath(pdf_path),
            printer_name=printer,
            copies=1,
            job_kind="label",
            description=f"PLC-Label {reference}",
            page_size=_page_size(getattr(profile, "page_size", ""), "A5"),
            orientation=_page_orientation(getattr(profile, "orientation", ""), "portrait"),
            placement_mode=str(getattr(profile, "placement_mode", "") or "paper_origin"),  # type: ignore[arg-type]
            scale_mode=str(getattr(profile, "scale_mode", "") or "none"),  # type: ignore[arg-type]
            alignment=str(getattr(profile, "alignment", "") or "center"),  # type: ignore[arg-type]
            dpi=int(profile.dpi) if profile is not None and profile.dpi else None,
            x_offset_mm=float(getattr(profile, "x_offset_mm", 0.0) or 0.0),
            y_offset_mm=float(getattr(profile, "y_offset_mm", 0.0) or 0.0),
            cleanup_paths=(),
        )
    )


def queue_archived_plc_customs(
    container: Container,
    pdf_path: str | os.PathLike[str],
    reference: str,
) -> str:
    """Queue the persistent AF/A5 derivative of an archived PLC customs PDF."""
    profile = container.config.printing.resolve_profile("plc_customs")
    printer = str(getattr(profile, "printer_name", "") or "Zollformular XW 100").strip()
    if not printer:
        raise RuntimeError("Drucker 'Zollformular XW 100' ist nicht konfiguriert")
    if not os.path.isfile(pdf_path):
        raise RuntimeError(f"Archiviertes PLC-Zollformular fehlt: {pdf_path}")
    print_path = ensure_customs_a5_print_file(Path(pdf_path))
    queue: PrintQueueService = container.resolve(PrintQueueService)
    return queue.enqueue(
        PdfPrintJob(
            id=print_job_id(),
            pdf_path=os.fspath(print_path),
            printer_name=printer,
            copies=1,
            job_kind="invoice",
            description=f"Zollformular {reference}",
            page_size=_page_size(getattr(profile, "page_size", ""), "A5"),
            orientation=_page_orientation(getattr(profile, "orientation", ""), "portrait"),
            placement_mode=str(getattr(profile, "placement_mode", "") or "paper_origin"),  # type: ignore[arg-type]
            scale_mode=str(getattr(profile, "scale_mode", "") or "fit"),  # type: ignore[arg-type]
            scale_percent=float(getattr(profile, "scale_percent", 100.0) or 100.0),
            alignment=str(getattr(profile, "alignment", "") or "top_left"),  # type: ignore[arg-type]
            dpi=int(profile.dpi) if profile is not None and profile.dpi else None,
            x_offset_mm=float(getattr(profile, "x_offset_mm", 0.0) or 0.0),
            y_offset_mm=float(getattr(profile, "y_offset_mm", 0.0) or 0.0),
            cleanup_paths=(),
        )
    )


def queue_packing_lists(
    container: Container,
    pdf_path: str | os.PathLike[str],
    reference: str,
) -> str:
    """Queue an A5 landscape sheet containing two A6 portrait packing lists."""
    profile = container.config.printing.resolve_profile("packing_list")
    if profile is None:
        profile = container.config.printing.resolve_profile("plc_label")
    printer = str(getattr(profile, "printer_name", "") or "").strip()
    if not printer:
        raise RuntimeError("Packlisten-Drucker ist nicht konfiguriert")
    if not os.path.isfile(pdf_path):
        raise RuntimeError(f"Packlisten-PDF fehlt: {pdf_path}")
    queue: PrintQueueService = container.resolve(PrintQueueService)
    return queue.enqueue(
        PdfPrintJob(
            id=print_job_id(),
            pdf_path=os.fspath(pdf_path),
            printer_name=printer,
            copies=1,
            job_kind="label",
            description=f"Packlisten {reference}",
            page_size="A5",
            orientation="landscape",
            placement_mode=str(getattr(profile, "placement_mode", "paper_origin") or "paper_origin"),  # type: ignore[arg-type]
            scale_mode="none",
            alignment="center",
            dpi=int(profile.dpi) if profile is not None and profile.dpi else None,
            x_offset_mm=float(getattr(profile, "x_offset_mm", 0.0) or 0.0),
            y_offset_mm=float(getattr(profile, "y_offset_mm", 0.0) or 0.0),
            cleanup_paths=(),
        )
    )


@dataclass(frozen=True)
class _PlcSendResult:
    transport: str
    reference: str
    webservice_result: PlcWebserviceResult | None = None
    polling_path: str = ""
    customs_print_details: PlcCustomsPrintDetails | None = None


@dataclass(frozen=True)
class _PackingPrintResult:
    packing_list_count: int
    job_id: str


@dataclass(frozen=True)
class _PlcFinalizeOutcome:
    reference: str = ""
    archive_path: Path | None = None
    customs_path: Path | None = None
    customs_print_path: Path | None = None
    packing_list_path: Path | None = None
    label_job_id: str = ""
    customs_job_id: str = ""
    packing_list_job_id: str = ""
    tracking: str = ""
    packing_list_count: int = 0
    error: str = ""


@dataclass(frozen=True)
class _ArchivedReprintOutcome:
    customs_only: bool
    label_job_id: str = ""
    customs_job_id: str = ""


class PlcLabelPrintDialog(QDialog):
    _tab_selected: bool
    _tabs: QTabWidget
    _history: PlcEvidenceDialog
    _totals: QLabel
    _retry: ActionButton
    _rest: ActionButton
    _packing_page: QWidget
    _print_status: PrintStatus
    _step: ActionButton
    _preview_dir: TemporaryDirectory[str]
    _undo: list[tuple[list[list[str]], list[str]]]
    _bonus_proposal: ActionButton

    _mail_ref_counters: dict[str, int] = {}

    def __init__(
        self,
        container: Container,
        summary: InvoiceSummary | None,
        parent: QWidget | None = None,
        *,
        address_override_lines: list[str] | None = None,
        recipient_email: str = "",
        customs_only: bool = False,
        workspace: bool = False,
        archive: PlcLabelArchive | None = None,
    ) -> None:
        super().__init__(parent)
        self._container = container
        self._customs_only = customs_only
        self._workspace = workspace
        self._packing_only = workspace
        self._warning_rows: list[tuple[str, str, str]] = []
        self._confirmed_split: object = None
        self._release_id = ""
        self._resume: tuple[PlcShipmentDraft, _PlcSendResult] | None = None
        self._manual_entry = summary is None
        self._summary = summary or InvoiceSummary(id="")
        self._load_worker: BackgroundWorker | None = None
        self._send_worker: BackgroundWorker | None = None
        self._finalize_worker: BackgroundWorker | None = None
        self._archived_reprint_worker: BackgroundWorker | None = None
        self._packing_print_worker: BackgroundWorker | None = None
        self._context = _PlcDialogContext(order_number="", address_lines=[], weight_kg=0.0, items=[])
        self._packing_items: list[WixOrderItem] = []
        self._packing_open_quantities: list[int] = []
        self._parcel_weight_edits: list[QLineEdit] = []
        self._parcel_contents_labels: list[QLabel] = []
        self._parcel_delete_buttons: list[tuple[int, QToolButton]] = []
        self._pending_packing_contexts: tuple[PackingListContext, ...] = ()
        self._pending_fulfillment_order = ""
        self._pending_fulfillment_quantities: dict[str, int] = {}
        self._last_allocation_warnings: tuple[str, ...] = ()
        self._label_archive = archive or PlcLabelArchive()
        self._partial_fulfillments: PartialFulfillmentStore | None = None
        self._product_catalog = self._load_products()
        self._product_user_set = False
        self._address_edited = bool(address_override_lines)
        self._order_numbers_edited = False
        self._success_overlay: QFrame | None = None

        self.setWindowTitle("Zollerklärung erstellen" if customs_only else "PLC Label Print")
        self.setMinimumWidth(960)
        self.resize(1180, 680)
        self._build_ui()
        if workspace:
            from xw_office.ui.modules.rechnungen.shipping_workspace import setup_workspace
            setup_workspace(self)
        if self._customs_only:
            # PLC returns the official CN23 only from the direct webservice
            # response.  The import path cannot return that document.
            self._transport_combo.setCurrentIndex(0)
            self._transport_combo.setEnabled(False)
        self._primary_order_number.blockSignals(True)
        initial_reference = self._summary.wix_order_number()
        if not initial_reference and not self._summary.order_reference.strip() and not self._manual_entry:
            initial_reference = (
                self._summary.invoice_number.strip()
                or f"SEVDESK-{self._summary.id.strip()}"
            )
            self._primary_order_label.setText("sevDesk-Referenz / Rechnungs-Nr.:")
            self._primary_order_number.setPlaceholderText("z. B. RE-2026-001 oder SEVDESK-123")
        self._primary_order_number.setText(initial_reference)
        self._primary_order_number.blockSignals(False)
        if self._manual_entry:
            # Header "PLC-Label" button: no invoice/customer context, so the
            # office mailbox is the correct default recipient.
            self._recipient_email.setText(str(recipient_email or "office@xeisworks.at").strip())
        else:
            # Invoice-linked PLC send: leave blank if not yet resolved so the
            # customer's email (from cache or _load_context below) fills it in
            # instead of falling back to the office mailbox.
            self._recipient_email.setText(str(recipient_email or "").strip())
        if address_override_lines and not self._manual_entry:
            self._address_edit.blockSignals(True)
            self._address_edit.setPlainText("\n".join(str(line).strip() for line in address_override_lines if str(line).strip()))
            self._address_edit.blockSignals(False)
            self._status.setText("Adresse aus VERSANDADRESSE übernommen")
        if self._manual_entry:
            self._sync_product_options()
            self._update_customs_visibility()
            self._status.setText("Adresse und Paketgewicht eingeben")
        else:
            self._status.setText("Pakete werden geladen …" if workspace else "Fenster bereit – Wix-Cache wird im Hintergrund gelesen …")
            self._send_btn.setEnabled(False)
            self._packing_print_btn.setEnabled(False)
            # Let the dialog paint before cache I/O or a possible Wix request
            # starts. This keeps opening the popup independent of network speed.
            QTimer.singleShot(0, self._load_context)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        price_row = QHBoxLayout()
        price_row.addStretch()
        self._price_label = QLabel("Preis: —")
        self._price_label.setStyleSheet(
            "font-size: 18px; font-weight: bold; color: #0f766e; padding: 4px 8px;"
        )
        price_row.addWidget(self._price_label)
        root.addLayout(price_row)

        self._form_scroll = QScrollArea(self)
        self._form_scroll.setWidgetResizable(True)
        self._form_scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        self._form_scroll.setWidget(body)
        root.addWidget(self._form_scroll, 1)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._plc_form = form

        customer_type_row = QHBoxLayout()
        self._customer_type_b2b = QRadioButton("B2B")
        self._customer_type_b2c = QRadioButton("B2C")
        self._customer_type_b2b.setChecked(True)
        customer_type_row.addWidget(self._customer_type_b2b)
        customer_type_row.addWidget(self._customer_type_b2c)
        customer_type_row.addStretch()
        customer_type_wrap = QWidget()
        customer_type_wrap.setLayout(customer_type_row)
        form.addRow("Kundentyp:", customer_type_wrap)

        self._transport_combo = QComboBox()
        self._transport_combo.addItem("Webservice (direkt, Standard)", "webservice")
        self._transport_combo.addItem("Dateiimport (Ondot-Fallback)", "polling")
        form.addRow("Übertragungsweg:", self._transport_combo)

        self._product_combo = QComboBox()
        self._product_combo.currentTextChanged.connect(self._on_product_selected)
        form.addRow("Versandprodukt:", self._product_combo)

        self._weight_edit = QLineEdit()
        self._weight_edit.setPlaceholderText("z.B. 0,45")
        self._weight_edit.textChanged.connect(self._on_weight_edit)
        self._weight_label = QLabel("Gewicht (kg):")
        form.addRow(self._weight_label, self._weight_edit)

        self._package_count = QSpinBox()
        self._package_count.setRange(1, 20)
        self._package_count.setValue(1)
        self._package_count.setToolTip("Für mehrere physische Pakete werden je Paket eine PLC-Marke und Packliste erstellt.")
        self._package_count.valueChanged.connect(self._on_package_count_changed)
        form.addRow("Anzahl Pakete:", self._package_count)
        self._auto_distribute_btn = ActionButton(
            f"Verteilen (max. {_PACKING_TARGET_NET_WEIGHT_KG:.1f} kg)", "order"
        )
        self._auto_distribute_btn.setToolTip(
            "Hält gleiche Produkte zusammen, ergänzt bei Bedarf Pakete und lässt je Paket 800 g Reserve bis zur 12-kg-Grenze."
        )
        self._auto_distribute_btn.clicked.connect(self._auto_distribute_by_weight)
        form.addRow("Paketaufteilung:", self._auto_distribute_btn)

        self._primary_order_number = QLineEdit()
        self._primary_order_number.setPlaceholderText("z. B. 21104")
        self._primary_order_number.textChanged.connect(self._on_order_number_edit)
        self._primary_order_label = QLabel("Wix-Order-Nr.:")
        form.addRow(self._primary_order_label, self._primary_order_number)

        self._secondary_order_number = QLineEdit()
        self._secondary_order_number.setPlaceholderText("optional, z. B. 21105")
        self._secondary_order_number.textChanged.connect(self._on_order_number_edit)
        form.addRow("2. Wix-Order-Nr.:", self._secondary_order_number)

        self._customs_edit = QPlainTextEdit()
        self._customs_edit.setPlaceholderText(_CUSTOMS_DESCRIPTION)
        self._customs_edit.setFixedHeight(72)

        if self._manual_entry:
            self._company_edit = QLineEdit()
            self._company_edit.setPlaceholderText("FIRMA (optional)")
            self._company_edit.textChanged.connect(self._on_address_edit)
            form.addRow("Firma:", self._company_edit)

            self._name_edit = QLineEdit()
            self._name_edit.setPlaceholderText("VOR- UND NACHNAME")
            self._name_edit.textChanged.connect(self._on_address_edit)
            form.addRow("Name:", self._name_edit)

            self._street_edit = QLineEdit()
            self._street_edit.setPlaceholderText("STRASSE UND HAUSNUMMER")
            self._street_edit.textChanged.connect(self._on_address_edit)
            form.addRow("Straße:", self._street_edit)

            self._postal_city_edit = QLineEdit()
            self._postal_city_edit.setPlaceholderText("PLZ ORT")
            self._postal_city_edit.textChanged.connect(self._on_address_edit)
            form.addRow("PLZ / Ort:", self._postal_city_edit)

            self._country_combo = QComboBox()
            self._country_combo.setEditable(True)
            self._country_combo.addItems(country_names_en())
            self._country_combo.setCurrentIndex(-1)
            country_line_edit = self._country_combo.lineEdit()
            if country_line_edit is not None:
                country_line_edit.setPlaceholderText("LAND (English) – z. B. Austria")
            country_completer = QCompleter(country_search_names(), self._country_combo)
            country_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            country_completer.setFilterMode(Qt.MatchFlag.MatchStartsWith)
            country_completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            country_completer.activated.connect(self._on_country_completed)
            self._country_combo.setCompleter(country_completer)
            self._country_combo.editTextChanged.connect(self._on_address_edit)
            form.addRow("Land:", self._country_combo)
        else:
            self._address_edit = QPlainTextEdit()
            self._address_edit.setPlaceholderText(
                "FIRMA (optional)\nVOR- UND NACHNAME\nSTRASSE UND HAUSNUMMER\nPLZ ORT\nLAND (English)"
            )
            self._address_edit.setFixedHeight(140)
            self._address_edit.textChanged.connect(self._on_address_edit)
            form.addRow("Lieferadresse:", self._address_edit)

        self._recipient_email = QLineEdit()
        self._recipient_email.setPlaceholderText("office@xeisworks.at")
        form.addRow("Empfänger E-Mail:", self._recipient_email)

        self._status = QLabel("Lade Analyse...")
        self._status.setObjectName("desktopMuted")
        form.addRow("Status:", self._status)

        self._plc_panel = QWidget(self)
        plc_panel_layout = QVBoxLayout(self._plc_panel)
        plc_panel_layout.setContentsMargins(0, 0, 0, 0)
        plc_panel_layout.addLayout(form)
        # The PLC entry form deliberately stays compact; the wider right
        # column is reserved for the package split and its packing-list data.
        self._plc_panel.setMaximumWidth(530)

        self._parcel_group = QGroupBox("Paketaufteilung / Packliste")
        parcel_layout = QVBoxLayout(self._parcel_group)
        parcel_hint = QLabel(
            "Verteile jede physische Position exakt auf die Pakete und trage das tatsächliche Bruttogewicht je Paket ein. "
            "Für jedes Paket wird eine eigene Packliste erstellt. Die Gewichtsverteilung plant höchstens "
            f"{_PACKING_TARGET_NET_WEIGHT_KG:.1f} kg Warengewicht je Paket, damit {int(_PACKING_WEIGHT_RESERVE_KG * 1000)} g "
            "Reserve für Verpackung und ungenaue Wix-Gewichte bleiben. Bei B2B kann ein Gratisstück als 10+1 "
            "eingetragen werden; für die Verteilung zählt dann nur die 10."
        )
        parcel_hint.setWordWrap(True)
        parcel_hint.setObjectName("desktopMuted")
        parcel_layout.addWidget(parcel_hint)
        from xw_office.ui.modules.rechnungen.packing_table import PackingTable

        self._packing_table: QTableWidget = PackingTable() if self._workspace else QTableWidget(0, 0, self._parcel_group)
        self._packing_table.setMinimumHeight(170)
        self._packing_table.verticalHeader().setDefaultSectionSize(28)
        self._packing_table.verticalHeader().setVisible(False)
        self._packing_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self._packing_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._packing_table.itemChanged.connect(self._update_parcel_summaries)
        packing_header = self._packing_table.horizontalHeader()
        packing_header.sectionResized.connect(lambda *_args: self._layout_parcel_header_buttons())
        packing_header.geometriesChanged.connect(self._layout_parcel_header_buttons)
        self._parcel_rendered_package_count = 1
        parcel_layout.addWidget(self._packing_table)
        self._parcel_weights_form = QFormLayout()
        parcel_layout.addLayout(self._parcel_weights_form)
        self._parcel_group.setVisible(False)

        self._main_columns = QHBoxLayout()
        self._main_columns.setSpacing(16)
        self._main_columns.addWidget(self._plc_panel, 0)
        self._main_columns.addWidget(self._parcel_group, 1)
        body_layout.addLayout(self._main_columns, 1)

        self._customs_group = QGroupBox("Zollerklärung (CN23)")
        customs_layout = QVBoxLayout(self._customs_group)
        customs_hint = QLabel(
            "Das manuell korrigierte Paketgewicht ist das Bruttogewicht. Wix liefert automatisch "
            "Anzahl, Einzelpreis und grobes Nettogewicht je Produkt; Einzelgewichte können in den "
            "Artikeldetails korrigiert werden."
        )
        customs_hint.setWordWrap(True)
        customs_hint.setObjectName("desktopMuted")
        customs_layout.addWidget(customs_hint)
        customs_form = QFormLayout()
        customs_form.addRow("Inhaltsangabe (Englisch):", self._customs_edit)
        customs_layout.addLayout(customs_form)

        self._customs_summary = QLabel("Noch keine Zollartikel geladen")
        self._customs_summary.setWordWrap(True)
        self._customs_summary.setStyleSheet("font-weight: 600;")
        customs_layout.addWidget(self._customs_summary)

        self._customs_details_btn = ActionButton("Artikeldetails anzeigen", "eye")
        self._customs_details_btn.setCheckable(True)
        self._customs_details_btn.toggled.connect(self._set_customs_details_visible)
        customs_layout.addWidget(self._customs_details_btn)

        self._customs_details = QWidget(self._customs_group)
        details_layout = QVBoxLayout(self._customs_details)
        details_layout.setContentsMargins(0, 0, 0, 0)

        self._customs_table = QTableWidget(0, 8, self._customs_details)
        self._customs_table.setHorizontalHeaderLabels(
            ["Artikel (Englisch)", "SKU", "Anzahl", "Netto kg/Stk", "Wert/Stk", "Währung", "Ursprung", "Zolltarif-Nr."]
        )
        self._customs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._customs_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._customs_table.setMinimumHeight(190)
        self._customs_table.verticalHeader().setVisible(False)
        header = self._customs_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._customs_table.itemChanged.connect(self._update_customs_summary)
        details_layout.addWidget(self._customs_table)

        customs_buttons = QHBoxLayout()
        add_customs = ActionButton("Artikel hinzufügen", "draft")
        remove_customs = ActionButton("Artikel entfernen", "close")
        add_customs.clicked.connect(self._add_empty_customs_row)
        remove_customs.clicked.connect(self._remove_selected_customs_row)
        customs_buttons.addWidget(add_customs)
        customs_buttons.addWidget(remove_customs)
        customs_buttons.addStretch()
        details_layout.addLayout(customs_buttons)
        customs_layout.addWidget(self._customs_details)
        self._set_customs_details_visible(False)
        body_layout.addWidget(self._customs_group)
        self._customs_group.setVisible(False)

        self._customs_print_options = QWidget(self)
        print_options_layout = QHBoxLayout(self._customs_print_options)
        print_options_layout.setContentsMargins(0, 0, 0, 0)
        self._customs_abandon_check = QCheckBox("Bei Unzustellbarkeit als preisgegeben behandeln")
        self._customs_abandon_check.setChecked(True)
        print_options_layout.addWidget(self._customs_abandon_check)

        signature_path = customs_signature_path()
        signature_status = QLabel(
            "Datum und lokale Unterschrift werden mitgedruckt."
            if signature_path.is_file()
            else "Datum wird mitgedruckt. Bitte von Hand unterschreiben."
        )
        signature_status.setWordWrap(True)
        signature_status.setObjectName("desktopMuted")
        signature_status.setToolTip(str(signature_path))
        print_options_layout.addSpacing(12)
        print_options_layout.addWidget(signature_status, 1)
        root.addWidget(self._customs_print_options)
        self._customs_print_options.hide()

        self._print_actions = QHBoxLayout()
        self._print_actions.addStretch()
        self._send_btn = ActionButton("Senden an PLC", "send", role="secondary" if self._workspace else "primary")
        self._packing_print_btn = ActionButton("Packliste drucken", "print", role="primary" if self._workspace else "secondary")
        cancel_button = ActionButton("Abbrechen", "close")
        self._print_actions.addWidget(self._send_btn)
        self._print_actions.addWidget(self._packing_print_btn)
        self._print_actions.addWidget(cancel_button)
        self._packing_print_btn.clicked.connect(self._print_packing_lists)
        self._send_btn.clicked.connect(self._send_to_plc)
        cancel_button.clicked.connect(self.reject)
        root.addLayout(self._print_actions)
        self._transport_combo.currentIndexChanged.connect(self._update_customs_visibility)
        self._set_multi_parcel_tools_visible(False)

    def _load_context(self) -> None:
        if self._load_worker is not None and self._load_worker.isRunning():
            return
        if self._workspace:
            shipping_remainder.loading(self)

        def job() -> _PlcDialogContext:
            return self._finish_context(load_context(self._container, self._summary))

        self._load_worker = BackgroundWorker(job)
        self._load_worker.signals.result.connect(self._on_context_loaded)
        self._load_worker.signals.error.connect(self._on_context_error)
        self._load_worker.start()

    def _finish_context(self, context: _PlcDialogContext) -> _PlcDialogContext:
        items = context.items
        blocked = context.blocked
        source = context.source
        partial_fulfillments = context.partial_fulfillment_store
        assert partial_fulfillments is not None
        open_quantities = [0] * len(items)
        if not blocked and items and not self._customs_only:
            try:
                open_quantities, bonus_limit = self._safe_quantities(context, partial_fulfillments)
                repo = self._container.resolve(PlcShipmentRepository)
                count = repo.shipment_count(self._summary.id)
                context = replace(context, delivery_index=count + 1, bonus_limit=bonus_limit)
            except (KeyError, ValueError) as exc:
                blocked = f"Belege prüfen · {exc}"
        if source == "none":
            blocked = "Bestelldaten fehlen · Erneut laden"
        weight = sum(qty * float(item.unit_weight_kg or 0)
                     for qty, item in zip(open_quantities, items) if not item.is_digital)
        if any(not item.unit_weight_kg for item in items if not item.is_digital):
            weight = 0.0
        return replace(context, weight_kg=weight, open_quantities=open_quantities, blocked=blocked)

    def _safe_quantities(self, context: _PlcDialogContext, store: PartialFulfillmentStore) -> tuple[list[int], int]:
        items, order = context.items, context.order_number
        lines = [item.line_item_id for item in items if not item.is_digital]
        if not all(lines) or len(set(lines)) != len(lines):
            raise ValueError("Zeilen-ID fehlt oder ist doppelt")
        store.check_history(order, context.order_id)
        repo = self._container.resolve(PlcShipmentRepository)
        repo.check_identity(self._summary.id, self._summary.invoice_number, order)
        source = "sevdesk" if context.source == "sevdesk" else "wix"
        expected = {item.line_item_id: (source, context.order_id, item.qty) for item in items if not item.is_digital}
        sent, used_bonus = repo.packing_progress(self._summary.id, expected)
        shipment_documents.check_archive(
            repo.ledger, repo.scope(self._summary.id), self._label_archive, order, self._summary.invoice_number
        )
        remaining = [item.qty - sent[item.line_item_id] for item in items]
        if min(remaining) < 0:
            raise ValueError("Widersprüchliche Mengen")
        bonus_limit = max(0, sum(value[2] for value in expected.values()) // 10 - used_bonus)
        return remaining, bonus_limit

    def _on_context_loaded(self, result: object) -> None:
        if not isinstance(result, _PlcDialogContext):
            self._status.setText("Analyse unvollständig geladen")
            return
        draft = packing_draft.preserve_draft(self, result)
        self._context = result
        self._partial_fulfillments = result.partial_fulfillment_store
        if result.address_lines and not self._address_edited:
            self._address_edit.blockSignals(True)
            self._address_edit.setPlainText("\n".join(result.address_lines))
            self._address_edit.blockSignals(False)
        if result.weight_kg > 0 and not self._workspace:
            self._weight_edit.setToolTip(f"Warengewicht laut Auftrag: {result.weight_kg:.2f} kg · Bruttogewicht wiegen")
        if result.email and not self._recipient_email.text().strip():
            self._recipient_email.setText(result.email)
        if result.order_number and not self._order_numbers_edited:
            self._primary_order_number.blockSignals(True)
            number = result.order_number
            if result.delivery_index > 1:
                number = self._append_reference_suffix(number, str(result.delivery_index))
            self._primary_order_number.setText(number)
            self._primary_order_number.blockSignals(False)
        self._populate_customs_table(result.items)
        self._packing_items = list(result.items)
        all_open_quantities = result.open_quantities or []
        self._packing_open_quantities = [
            quantity
            for item, quantity in zip(self._packing_items, all_open_quantities)
            if not item.is_digital
        ]
        self._rebuild_parcel_controls(state=draft)
        self._sync_product_options()
        self._update_customs_visibility()
        physical_count = sum(max(1, int(item.qty or 1)) for item in result.items if not item.is_digital)
        source_label = {
            "cache": "Wix-Cache",
            "wix": "Wix",
            "sevdesk": "sevDesk",
        }.get(result.source, "Quelle unbekannt")
        if result.source == "sevdesk":
            self._primary_order_label.setText("sevDesk-Referenz / Rechnungs-Nr.:")
            self._primary_order_number.setPlaceholderText("z. B. RE-2026-001 oder SEVDESK-123")
        self._status.setText(
            f"Bereit ({source_label}) – {physical_count} physische Notenhefte; Paketgewicht/Verpackung prüfen"
            if physical_count
            else f"Bereit ({source_label}) – keine physischen Wix-Positionen gefunden"
        )

        if result.blocked:
            self._status.setText(result.blocked)
        elif not physical_count:
            self._status.setText("Keine versandfähigen Artikel")
        self._send_btn.setEnabled(self._customs_only or bool(physical_count and not result.blocked and any(self._packing_open_quantities)))
        self._packing_print_btn.setEnabled(bool(physical_count and not result.blocked and any(self._packing_open_quantities)))
        if self._workspace:
            self._workspace_loaded()

    def _workspace_loaded(self) -> None:
        from xw_office.ui.modules.rechnungen.shipping_workspace import show_context
        show_context(self)

    def _on_context_error(self, exc: Exception) -> None:
        logger.warning("PLC context load failed: %s", exc)
        self._sync_product_options()
        self._update_customs_visibility()
        if self._workspace:
            shipping_remainder.failed(self)
        self._status.setText(f"Laden fehlgeschlagen · {exc}")

    def _on_product_selected(self, _value: str) -> None:
        self._product_user_set = True
        self._update_customs_visibility()
        self._update_price()

    def _on_address_edit(self) -> None:
        self._address_edited = True
        if not self._product_user_set:
            self._sync_product_options()
        self._update_customs_visibility()
        self._update_price()

    def _on_weight_edit(self, _value: str) -> None:
        self._update_price()
        self._update_customs_summary()

    @staticmethod
    def _packing_item_key(item: WixOrderItem) -> str:
        """Use Wix's stable line identifier, with a deterministic legacy fallback."""
        line_item_id = str(item.line_item_id or "").strip()
        if line_item_id:
            return f"line:{line_item_id}"
        catalog_item_id = str(item.catalog_item_id or "").strip()
        if catalog_item_id:
            return f"catalog:{catalog_item_id}:{str(item.sku or '').strip()}"
        return f"product:{str(item.sku or '').strip()}:{str(item.name or '').strip()}"

    def _partial_fulfillment_order_key(self) -> str:
        return self._primary_order_number.text().strip() or self._summary.order_reference.strip()

    @classmethod
    def _open_quantities_for_items(
        cls,
        items: list[WixOrderItem],
        *,
        order_number: str,
        store: PartialFulfillmentStore,
    ) -> list[int]:
        fulfilled = store.fulfilled_quantities(order_number)
        outstanding: list[int] = []
        consumed_by_key: dict[str, int] = {}
        for item in items:
            ordered = max(1, int(item.qty or 1))
            key = cls._packing_item_key(item)
            already_consumed = consumed_by_key.get(key, 0)
            fulfilled_for_line = min(ordered, max(0, fulfilled.get(key, 0) - already_consumed))
            consumed_by_key[key] = already_consumed + fulfilled_for_line
            outstanding.append(ordered - fulfilled_for_line)
        return outstanding

    def _open_quantity_for_item(self, item_index: int, item: WixOrderItem) -> int:
        if item_index < len(self._packing_open_quantities):
            return max(0, self._packing_open_quantities[item_index])
        return max(1, int(item.qty or 1))

    def _on_package_count_changed(self, _value: int) -> None:
        state = self._snapshot_parcel_state()
        self._rebuild_parcel_controls(state=self._resize_parcel_state(state, self._package_count.value()))
        self._update_customs_visibility()

    def _set_multi_parcel_tools_visible(self, visible: bool) -> None:
        """Keep multi-parcel controls out of the single-parcel workflow."""
        self._parcel_group.setVisible(visible or self._workspace)
        self._auto_distribute_btn.setVisible(visible)
        label = self._plc_form.labelForField(self._auto_distribute_btn)
        if label is not None:
            label.setVisible(visible)
        self._packing_print_btn.setVisible(visible or self._workspace)

    def _snapshot_parcel_state(self) -> tuple[list[list[str]], list[str]] | None:
        """Return current parcel quantities/weights without the controls row."""
        if self._packing_table.rowCount() == 0:
            return None
        physical_items = [item for item in self._packing_items if not item.is_digital]
        if self._packing_table.rowCount() != len(physical_items) + 1:
            return None
        quantities = [
            [
                str(cell.text()) if (cell := self._packing_table.item(row + 1, column)) is not None else "0"
                for column in range(2, 2 + self._parcel_rendered_package_count)
            ]
            for row in range(len(physical_items))
        ]
        weights = [edit.text() for edit in self._parcel_weight_edits]
        if self._workspace and self._parcel_rendered_package_count == 1:
            weights = [self._weight_edit.text()]
        return quantities, weights

    @staticmethod
    def _split_package_quantity(value: str) -> tuple[int, int] | None:
        match = _PACKAGE_QUANTITY_PATTERN.fullmatch(str(value).strip())
        if match is None:
            return None
        return int(match.group(1)), int(match.group(2) or 0)

    @staticmethod
    def _format_package_quantity(ordered: int, bonus: int) -> str:
        return str(ordered) if bonus == 0 else f"{ordered}+{bonus}"

    def _resize_parcel_state(
        self,
        state: tuple[list[list[str]], list[str]] | None,
        package_count: int,
    ) -> tuple[list[list[str]], list[str]] | None:
        """Keep entered values when the spinbox adds/removes a package."""
        if state is None:
            return None
        quantities, weights = state
        old_count = max((len(row) for row in quantities), default=len(weights))
        if self._workspace and package_count > old_count:
            weights.clear()
        if old_count > package_count:
            # A direct spinbox reduction must not silently lose physical pieces.
            # Merge removed values into the first remaining package instead.
            for row in quantities:
                for column in range(package_count, len(row)):
                    source = self._split_package_quantity(row[column])
                    target = self._split_package_quantity(row[0]) if row else None
                    if source is None or target is None:
                        self._package_count.blockSignals(True)
                        self._package_count.setValue(old_count)
                        self._package_count.blockSignals(False)
                        return self._snapshot_parcel_state()
                    row[0] = self._format_package_quantity(target[0] + source[0], target[1] + source[1])
                del row[package_count:]
            del weights[package_count:]
            if self._workspace:
                weights.clear()
        return quantities, weights

    def _set_package_count(
        self,
        package_count: int,
        *,
        state: tuple[list[list[str]], list[str]] | None = None,
    ) -> None:
        self._package_count.blockSignals(True)
        self._package_count.setValue(package_count)
        self._package_count.blockSignals(False)
        self._rebuild_parcel_controls(state=state)

    def _add_parcel(self) -> None:
        current = int(self._package_count.value())
        if current >= self._package_count.maximum():
            QMessageBox.warning(
                self,
                "Paketaufteilung",
                f"Es sind höchstens {self._package_count.maximum()} Pakete möglich.",
            )
            return
        state = self._snapshot_parcel_state()
        if self._workspace and state:
            state[1].clear()
        self._set_package_count(current + 1, state=state)
        self._status.setText(f"Paket {current + 1} hinzugefügt.")

    def _clear_package(self, package_index: int) -> None:
        for row in range(1, self._packing_table.rowCount()):
            cell = self._packing_table.item(row, 2 + package_index)
            if cell is not None:
                cell.setText("0")
        self._status.setText(f"Paket {package_index + 1} geleert.")

    def _delete_parcel(self, package_index: int) -> None:
        package_count = int(self._package_count.value())
        if package_count <= 1:
            return
        state = self._snapshot_parcel_state()
        if state is None:
            return
        quantities, weights = state
        transfer_to = 0 if package_index != 0 else 1
        for row in quantities:
            source = self._split_package_quantity(row[package_index])
            target = self._split_package_quantity(row[transfer_to])
            if source is None or target is None:
                QMessageBox.warning(
                    self,
                    "Paket löschen",
                    "Bitte zuerst alle Mengen als ganze Zahl oder im Format 10+1 eintragen.",
                )
                return
            row[transfer_to] = self._format_package_quantity(target[0] + source[0], target[1] + source[1])
            del row[package_index]
        if package_index < len(weights):
            del weights[package_index]
        if self._workspace:
            weights.clear()
        self._set_package_count(package_count - 1, state=(quantities, weights))
        self._status.setText(
            f"Paket {package_index + 1} gelöscht; dessen Mengen wurden in ein verbleibendes Paket übernommen. "
            "Paketgewicht prüfen."
        )

    def _package_action_widget(self, package_index: int) -> QWidget:
        widget = QWidget(self._packing_table)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(3, 1, 3, 1)
        clear_button = QPushButton("Liste leeren", widget)
        clear_button.setToolTip(f"Alle Produktmengen in Paket {package_index + 1} auf 0 setzen")
        clear_button.setAccessibleName(clear_button.toolTip())
        clear_button.clicked.connect(lambda _checked=False, index=package_index: self._clear_package(index))
        layout.addWidget(clear_button)
        return widget

    def _ordered_open_widget(self, ordered: int, open_quantity: int) -> QWidget:
        """Render the order and remaining quantities as compact coloured values."""
        widget = QWidget(self._packing_table)
        widget.setToolTip(f"Bestellt: {ordered}; offen: {open_quantity}")
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(4)

        ordered_label = QLabel(str(ordered), widget)
        ordered_label.setObjectName("ordered_quantity")
        ordered_label.setStyleSheet("color: #16a34a; font-weight: 600;")
        separator = QLabel("/", widget)
        set_text_role(separator, "muted")
        open_label = QLabel(str(open_quantity), widget)
        open_label.setObjectName("open_quantity")
        open_label.setStyleSheet("color: #dc2626; font-weight: 600;")
        layout.addWidget(ordered_label)
        layout.addWidget(separator)
        layout.addWidget(open_label)
        layout.addStretch()
        return widget

    def _refresh_parcel_header_delete_buttons(self, package_count: int) -> None:
        for _column, button in self._parcel_delete_buttons:
            button.deleteLater()
        self._parcel_delete_buttons = []
        header = self._packing_table.horizontalHeader()
        for package_index in range(package_count):
            column = 2 + package_index
            button = QToolButton(header.viewport())
            button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
            button.setToolTip(f"Paket {package_index + 1} löschen")
            button.setAccessibleName(button.toolTip())
            button.setAutoRaise(True)
            button.setFixedSize(22, 20)
            button.clicked.connect(lambda _checked=False, index=package_index: self._delete_parcel(index))
            button.show()
            self._parcel_delete_buttons.append((column, button))
        self._layout_parcel_header_buttons()

    def _layout_parcel_header_buttons(self) -> None:
        header = self._packing_table.horizontalHeader()
        for column, button in self._parcel_delete_buttons:
            if column >= self._packing_table.columnCount():
                button.hide()
                continue
            x = header.sectionViewportPosition(column) + max(1, header.sectionSize(column) - button.width() - 2)
            y = max(0, (header.height() - button.height()) // 2)
            button.move(x, y)
            button.setVisible(header.sectionSize(column) >= button.width() + 28)

    def _add_parcel_widget(self) -> QWidget:
        widget = QWidget(self._packing_table)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(3, 3, 3, 3)
        add_button = QPushButton("+", widget)
        add_button.setToolTip("Paket hinzufügen")
        add_button.setAccessibleName(add_button.toolTip())
        add_button.clicked.connect(lambda _checked=False: self._add_parcel())
        layout.addWidget(add_button)
        layout.addStretch()
        return widget

    def _rebuild_parcel_controls(self, *, state: tuple[list[list[str]], list[str]] | None = None) -> None:
        package_count = int(self._package_count.value())
        is_multiple = package_count > 1
        self._set_multi_parcel_tools_visible(is_multiple or bool(self._packing_items) or self._workspace)
        self._weight_label.setText("Brutto kg" if self._workspace else "Gesamtgewicht (kg):" if is_multiple else "Gewicht (kg):")
        self._weight_edit.setReadOnly(is_multiple)
        if self._workspace and package_count != self._parcel_rendered_package_count:
            self._weight_edit.clear()
        self._weight_edit.setToolTip(
            "Wird aus den einzelnen Paketgewichten berechnet."
            if is_multiple
            else "Bruttogewicht der Sendung in Kilogramm."
        )
        if not is_multiple and not self._packing_items:
            self._packing_table.clear()
            self._packing_table.setRowCount(0)
            self._packing_table.setColumnCount(0)
            self._refresh_parcel_header_delete_buttons(0)
            self._clear_parcel_weight_inputs()
            self._parcel_rendered_package_count = 1
            return

        physical_items = [item for item in self._packing_items if not item.is_digital]
        saved_quantities, saved_weights = state or ([], [])
        self._packing_table.blockSignals(True)
        self._packing_table.clear()
        add_column = 2 + package_count
        self._packing_table.setColumnCount(add_column + 1 + int(self._workspace))
        self._packing_table.setHorizontalHeaderLabels(
            ["Produkt", "Bestellt / offen", *[f"Paket {number}" for number in range(1, package_count + 1)], "+"]
        )
        if self._workspace:
            self._packing_table.setHorizontalHeaderItem(add_column + 1, QTableWidgetItem("Rest"))
        self._packing_table.setRowCount(len(physical_items) + 1)
        self._packing_table.setRowHeight(0, 32)
        self._packing_table.setRowHidden(0, self._workspace)
        for column in range(add_column + 1):
            controls_cell = QTableWidgetItem("")
            controls_cell.setFlags(controls_cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._packing_table.setItem(0, column, controls_cell)
        for package_index in range(package_count):
            self._packing_table.setCellWidget(0, 2 + package_index, self._package_action_widget(package_index))
        self._packing_table.setCellWidget(0, add_column, self._add_parcel_widget())
        for item_index, item in enumerate(physical_items):
            row = item_index + 1
            item_name = str(item.name or "Produkt").strip()
            if item.custom_piece_titles:
                item_name = f"{item_name} – {', '.join(item.custom_piece_titles)}"
            product_cell = QTableWidgetItem(f"{item.sku}    {item_name}" if self._workspace else item_name)
            product_cell.setToolTip(f"{item.sku} · {item_name} · {item.line_item_id}")
            product_cell.setData(Qt.ItemDataRole.UserRole, item)
            product_cell.setFlags(product_cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._packing_table.setItem(row, 0, product_cell)
            ordered = max(1, int(item.qty or 1))
            open_quantity = self._open_quantity_for_item(item_index, item)
            ordered_cell = QTableWidgetItem(f"{ordered}/{open_quantity}")
            ordered_cell.setData(Qt.ItemDataRole.UserRole, {"ordered": ordered, "open": open_quantity})
            ordered_cell.setFlags(ordered_cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._packing_table.setItem(row, 1, ordered_cell)
            if self._workspace:
                ordered_cell.setText(str(open_quantity))
                ordered_cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                ordered_cell.setToolTip(f"Bestellt {ordered} · zugeteilt {ordered - open_quantity}")
                rest = QTableWidgetItem()
                rest.setFlags(rest.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._packing_table.setItem(row, add_column + 1, rest)
            else:
                self._packing_table.setCellWidget(row, 1, self._ordered_open_widget(ordered, open_quantity))
            for package_column in range(package_count):
                previous = (
                    saved_quantities[item_index][package_column]
                    if item_index < len(saved_quantities) and package_column < len(saved_quantities[item_index])
                    else str(open_quantity if package_column == 0 else 0)
                )
                cell = QTableWidgetItem(previous)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                cell.setData(Qt.ItemDataRole.AccessibleTextRole, f"{item_name} Paket {package_column + 1} {previous}")
                self._packing_table.setItem(row, 2 + package_column, cell)
        header = self._packing_table.horizontalHeader()
        header.setStretchLastSection(False)
        for column in range(add_column):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(add_column, QHeaderView.ResizeMode.Fixed)
        self._packing_table.resizeColumnToContents(0)
        self._packing_table.resizeColumnToContents(1)
        self._packing_table.setColumnWidth(0, min(max(self._packing_table.columnWidth(0) + 24, 280), 520))
        self._packing_table.setColumnWidth(1, max(self._packing_table.columnWidth(1) + 20, 115))
        for column in range(2, add_column):
            self._packing_table.resizeColumnToContents(column)
            self._packing_table.setColumnWidth(column, max(self._packing_table.columnWidth(column) + 16, 118))
        self._packing_table.setColumnWidth(add_column, 52)
        if self._workspace:
            self._packing_table.setHorizontalHeaderItem(1, QTableWidgetItem("Offen"))
            self._packing_table.setColumnWidth(1, 80)
            self._packing_table.setColumnWidth(add_column + 1, 70)
            self._packing_table.setColumnWidth(0, 265)
            for column in range(2, add_column):
                self._packing_table.setColumnHidden(column, False)
            self._packing_table.setColumnHidden(add_column, True)
            self._packing_table.setColumnHidden(add_column + 1, False)
            from xw_office.ui.modules.rechnungen.packing_table import PackingTable
            if isinstance(self._packing_table, PackingTable):
                self._packing_table.refresh_fixed()
        self._refresh_parcel_header_delete_buttons(0 if self._workspace else package_count)
        self._packing_table.blockSignals(False)

        self._clear_parcel_weight_inputs()
        if not is_multiple:
            self._parcel_rendered_package_count = 1
            if self._workspace:
                if saved_weights:
                    self._weight_edit.setText(saved_weights[0])
                self._update_parcel_summaries()
            return
        for number in range(1, package_count + 1):
            row_widget = QWidget(self._parcel_group)
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            edit = QLineEdit()
            edit.setPlaceholderText("z.B. 0,45")
            edit.setMaximumWidth(105)
            if number <= len(saved_weights):
                edit.setText(saved_weights[number - 1])
            contents = QLabel("Keine Produkte zugeordnet")
            contents.setWordWrap(True)
            set_text_role(contents, "muted")
            row_layout.addWidget(edit)
            row_layout.addWidget(contents, 1)
            self._parcel_weight_edits.append(edit)
            self._parcel_contents_labels.append(contents)
            self._parcel_weights_form.addRow(f"Paket {number} (kg):", row_widget)
            edit.textChanged.connect(self._on_parcel_weight_edit)
            if self._workspace:
                edit.textChanged.connect(self._print_status.request)
        self._parcel_rendered_package_count = package_count
        self._update_parcel_summaries()
        self._on_parcel_weight_edit("")

    def _clear_parcel_weight_inputs(self) -> None:
        while self._parcel_weights_form.count():
            child = self._parcel_weights_form.takeAt(0)
            if child is not None:
                widget = child.widget()
                if widget is not None:
                    widget.deleteLater()
        self._parcel_weight_edits = []
        self._parcel_contents_labels = []

    def _update_parcel_summaries(self, _item: QTableWidgetItem | None = None) -> None:
        """Show the actual contents beside each parcel's narrow weight field."""
        package_count = int(self._package_count.value())
        if self._workspace and hasattr(self, "_totals"):
            from xw_office.ui.modules.rechnungen.shipping_workspace import update_totals
            update_totals(self)
        if package_count <= 1 or len(self._parcel_contents_labels) != package_count:
            return
        for package_index, label in enumerate(self._parcel_contents_labels):
            lines: list[str] = []
            for row in range(1, self._packing_table.rowCount()):
                product_cell = self._packing_table.item(row, 0)
                quantity_cell = self._packing_table.item(row, 2 + package_index)
                if product_cell is None or quantity_cell is None:
                    continue
                parsed = self._split_package_quantity(quantity_cell.text())
                if parsed is None or parsed == (0, 0):
                    continue
                lines.append(f"{quantity_cell.text().strip()} × {product_cell.text().strip()}")
            text = "\n".join(lines) if lines else "Keine Produkte zugeordnet"
            if self._workspace:
                label.setToolTip(text)
                label.setText(f"{len(lines)} Positionen")
                continue
            label.setText(text)
            label.setToolTip(text)

    def _on_parcel_weight_edit(self, _value: str) -> None:
        weights: list[float] = []
        for edit in self._parcel_weight_edits:
            try:
                weight = float(edit.text().strip().replace(",", "."))
            except ValueError:
                return
            if weight <= 0:
                return
            weights.append(weight)
        if len(weights) != int(self._package_count.value()):
            return
        self._weight_edit.blockSignals(True)
        self._weight_edit.setText(f"{sum(weights):.2f}".replace(".", ","))
        self._weight_edit.blockSignals(False)
        self._update_price()
        self._update_customs_summary()

    def _auto_distribute_by_weight(self) -> None:
        """Place complete product lines into parcels without crossing the safe target weight.

        The allocation deliberately never splits a product line. A new parcel is
        created when the next complete line no longer fits, rather than spreading
        identical products across cartons.
        """
        physical_items = [item for item in self._packing_items if not item.is_digital]
        if not physical_items:
            QMessageBox.warning(self, "Paketaufteilung", "Keine physischen Produkte zum Verteilen gefunden.")
            return

        # The table normally has one row per Wix item. Wix can, however, return
        # the same SKU in more than one line. Group those lines before packing
        # so every instance of the same product is guaranteed to stay together.
        quantities = packing_distribution.draft(self)
        if not quantities:
            return
        product_groups: dict[str, list[tuple[int, WixOrderItem, float]]] = {}
        missing_weights: list[str] = []
        for row, item in enumerate(physical_items):
            quantity = quantities[row].physical
            if quantity <= 0:
                continue
            unit_weight = float(item.unit_weight_kg or 0)
            title = str(item.name or item.sku or f"Position {row + 1}").strip()
            if unit_weight <= 0:
                missing_weights.append(title)
                continue
            line_weight = quantity * unit_weight
            sku = str(item.sku or "").strip().casefold()
            product_key = sku or str(item.name or "").strip().casefold() or f"row:{row}"
            product_groups.setdefault(product_key, []).append((row, item, line_weight))

        if not product_groups and not missing_weights:
            QMessageBox.information(
                self,
                "Paketaufteilung",
                "Für diese Bestellung sind keine offenen Produkte mehr vorhanden.",
            )
            return
        if missing_weights:
            QMessageBox.warning(
                self,
                "Gewicht fehlt",
                "Die automatische Verteilung benötigt ein Wix-Gewicht für jedes physische Produkt.\n\n"
                "Ohne Gewicht: " + ", ".join(missing_weights),
            )
            return
        weighted_groups = [
            (entries, sum(entry[2] for entry in entries)) for entries in product_groups.values()
        ]
        too_heavy = [
            f"{entries[0][1].name or entries[0][1].sku or 'Produkt'} ({group_weight:.2f} kg)"
            for entries, group_weight in weighted_groups
            if group_weight > _PACKING_TARGET_NET_WEIGHT_KG + 0.0001
        ]
        if too_heavy:
            QMessageBox.warning(
                self,
                "Produkt zu schwer für ein Paket",
                "Dieses Produkt würde allein die sichere Grenze von "
                f"{_PACKING_TARGET_NET_WEIGHT_KG:.1f} kg Warengewicht überschreiten:\n\n"
                + "\n".join(too_heavy)
                + "\n\nSie wird nicht automatisch geteilt, weil gleiche Produkte zusammenbleiben sollen. "
                "Bitte Gewicht oder Paketstrategie manuell prüfen.",
            )
            return

        # First-fit decreasing by complete products: deterministic, fast and
        # easy to verify at the packing station. A group represents all rows
        # with the same SKU, never only a single Wix line.
        bins: list[list[list[tuple[int, WixOrderItem, float]]]] = []
        bin_weights: list[float] = []
        for group, group_weight in sorted(weighted_groups, key=lambda entry: entry[1], reverse=True):
            fitting = [
                index
                for index, weight in enumerate(bin_weights)
                if weight + group_weight <= _PACKING_TARGET_NET_WEIGHT_KG + 0.0001
            ]
            if fitting:
                # Best fit keeps the number of cartons as small as possible.
                target = max(fitting, key=lambda index: bin_weights[index])
                bins[target].append(group)
                bin_weights[target] += group_weight
            else:
                bins.append([group])
                bin_weights.append(group_weight)

        if len(bins) > self._package_count.maximum():
            QMessageBox.warning(
                self,
                "Zu viele Pakete",
                f"Die sichere Verteilung benötigt {len(bins)} Pakete; erlaubt sind höchstens "
                f"{self._package_count.maximum()}.",
            )
            return

        if not packing_distribution.confirm(self, bin_weights):
            return
        self._package_count.blockSignals(True)
        self._package_count.setValue(len(bins))
        self._package_count.blockSignals(False)
        self._rebuild_parcel_controls()
        self._update_customs_visibility()

        if len(bins) == 1 and self._manual_entry:
            estimated_gross = bin_weights[0] + _PACKING_WEIGHT_RESERVE_KG
            self._weight_edit.setText(f"{estimated_gross:.2f}".replace(".", ","))
            self._status.setText(
                f"Gewichtsverteilung: 1 Paket mit {bin_weights[0]:.2f} kg Warengewicht + "
                f"{_PACKING_WEIGHT_RESERVE_KG:.2f} kg Reserve. Tatsächliches Bruttogewicht prüfen."
            )
            return

        self._packing_table.blockSignals(True)
        for row in range(1, self._packing_table.rowCount()):
            for package_index in range(len(bins)):
                cell = self._packing_table.item(row, 2 + package_index)
                if cell is not None:
                    cell.setText("0")
        for package_index, entries in enumerate(bins):
            for product_rows in entries:
                for row, item, _line_weight in product_rows:
                    cell = self._packing_table.item(row + 1, 2 + package_index)
                    if cell is not None:
                        cell.setText(str(quantities[row]))
        self._packing_table.blockSignals(False)
        self._update_parcel_summaries()
        if not self._manual_entry:
            packing_distribution.show_estimates(self, bin_weights, _PACKING_WEIGHT_RESERVE_KG)
            return
        estimated_gross_weights = [weight + _PACKING_WEIGHT_RESERVE_KG for weight in bin_weights]
        for edit, estimated_gross in zip(self._parcel_weight_edits, estimated_gross_weights):
            edit.setText(f"{estimated_gross:.2f}".replace(".", ","))
            edit.setToolTip(
                f"Vorschlag: {estimated_gross - _PACKING_WEIGHT_RESERVE_KG:.2f} kg Warengewicht + "
                f"{_PACKING_WEIGHT_RESERVE_KG:.2f} kg Reserve. Tatsächliches Bruttogewicht prüfen."
            )
        self._weight_edit.setText(f"{sum(estimated_gross_weights):.2f}".replace(".", ","))
        self._status.setText(
            f"Gewichtsverteilung: {len(bins)} Pakete, gleiche Produkte bleiben zusammen; "
            f"je Paket {int(_PACKING_WEIGHT_RESERVE_KG * 1000)} g Reserve eingeplant. "
            "Tatsächliche Bruttogewichte prüfen."
        )

    def _on_order_number_edit(self, _value: str) -> None:
        self._order_numbers_edited = True

    def _on_country_completed(self, value: str) -> None:
        self._country_combo.setEditText(country_name_en(value))

    def _current_mode(self) -> Literal["LIVE", "TEST"]:
        # The direct web-service transfer is the only remaining PLC mode.
        return "LIVE"

    def _build_reference(self) -> str:
        order_numbers = [
            value
            for value in (
                self._primary_order_number.text().strip(),
                self._secondary_order_number.text().strip(),
            )
            if value
        ]
        if order_numbers:
            return clean_reference(" + ".join(order_numbers))
        contact_name = self._name_edit.text().strip() if self._manual_entry else self._summary.contact_name
        slug = re.sub(r"[^A-Za-z0-9]+", "", contact_name or "")[:12]
        day = time.strftime("%Y%m%d")
        count = self._mail_ref_counters.get(day, 0) + 1
        self._mail_ref_counters[day] = count
        value = f"MAIL-{day}-{count:03d}-{slug}" if slug else f"MAIL-{day}-{count:03d}"
        return clean_reference(value)

    def _current_address_lines(self) -> list[str]:
        if self._manual_entry:
            country = country_name_en(self._country_combo.currentText()).strip()
            return [
                value
                for value in (
                    self._company_edit.text().strip(),
                    self._name_edit.text().strip(),
                    self._street_edit.text().strip(),
                    self._postal_city_edit.text().strip(),
                    country,
                )
                if value
            ]
        return [ln.strip() for ln in self._address_edit.toPlainText().splitlines() if ln.strip()]

    def _parse_address(self, lines: list[str]) -> ShipmentAddress:
        return parse_shipment_address_lines(
            lines,
            fallback_name=self._summary.contact_name,
            email=self._recipient_email.text().strip(),
        )

    def _country_group(self, iso2: str, *, postal_code: str = "", city: str = "") -> str:
        code = str(iso2 or "").upper().strip()
        if code == "AT":
            return "AT"
        if code and not requires_customs_declaration(code, postal_code=postal_code, city=city):
            return "EU"
        return "NON_EU"

    def _current_country(self) -> str:
        return self._parse_address(self._current_address_lines()).country_iso2

    def _current_country_group(self) -> str:
        address = self._parse_address(self._current_address_lines())
        return self._country_group(
            address.country_iso2,
            postal_code=address.zip,
            city=address.city,
        )

    def _update_price(self) -> None:
        product = self._find_product()
        package_count = int(self._package_count.value())
        if package_count > 1:
            weights = [edit.text() for edit in self._parcel_weight_edits]
        else:
            weights = [self._weight_edit.text()]
        estimated = self._estimate_price_weight(weights)
        try:
            if not all(math.isfinite(float(weight.replace(",", "."))) for weight in weights):
                raise ValueError
        except ValueError:
            self._price_label.setText("Preis: —")
            return
        quotes = [
            quote_plc_price(
                product_id=product.get("product_id"),
                country_iso2=self._current_country(),
                weight_kg=weight,
            )
            for weight in weights
        ]
        if not quotes or any(quote is None for quote in quotes):
            self._price_label.setText("Preis: —")
            self._price_label.setToolTip(
                "Für mindestens ein Paketgewicht ist kein Tarif hinterlegt oder das Gewicht fehlt."
            )
            return
        parcel_quotes = [quote for quote in quotes if quote is not None]
        total = sum(quote.price_eur for quote in parcel_quotes)
        price = f"{total:.2f}".replace(".", ",")
        suffix = f" ({package_count} Pakete)" if package_count > 1 else ""
        self._price_label.setText(f"Preis: {price} €{suffix}")
        details = ["Tarifvorschau laut Auftragsgewicht · Bruttogewicht wiegen"] if estimated else []
        for index, (weight, quote) in enumerate(zip(weights, parcel_quotes), start=1):
            max_weight = f"{quote.max_weight_kg:f}".replace(".", ",")
            details.append(
                f"Paket {index}: {str(weight).strip()} kg · {quote.price_eur:.2f} € "
                f"({quote.tariff_name}, bis {max_weight} kg)"
            )
        self._price_label.setToolTip("\n".join(details))

    def _estimate_price_weight(self, weights: list[str]) -> bool:
        if self._workspace or self._context.weight_kg <= 0:
            return False
        if weights != [""] or self._package_count.value() != 1:
            return False
        weights[0] = str(self._context.weight_kg)
        return True

    def _sync_product_options(self) -> None:
        group = self._current_country_group()
        options: list[dict[str, object]] = []
        for item in self._product_catalog:
            regions = item.get("regions")
            if isinstance(regions, (set, list, tuple)) and group in regions:
                options.append(item)
        labels = [str(item["label"]) for item in options]
        current = self._product_combo.currentText().strip()
        self._product_combo.blockSignals(True)
        self._product_combo.clear()
        self._product_combo.addItems(labels)
        if labels:
            self._product_combo.setCurrentIndex(labels.index(current) if self._product_user_set and current in labels else 0)
        self._product_combo.blockSignals(False)
        self._update_price()

    def _update_customs_visibility(self) -> None:
        needs_customs = self._current_country_group() == "NON_EU"
        needs_customs = needs_customs and not self._packing_only
        self._customs_group.setVisible(needs_customs)
        self._customs_print_options.setVisible(needs_customs and self._transport_combo.currentData() == "webservice")
        if self._customs_only:
            self._send_btn.setText("Zollerklärung erstellen")
            self._send_btn.setEnabled(needs_customs)
            self._send_btn.setToolTip("Erstellt und druckt nur das CN23; die PLC-Marke wird nicht gedruckt.")
        else:
            self._send_btn.setText(self._dispatch_action(needs_customs))
        if needs_customs and not self._customs_edit.toPlainText().strip():
            self._customs_edit.setPlainText(_CUSTOMS_DESCRIPTION)
        if needs_customs and self._manual_entry and self._customs_table.rowCount() == 0:
            self._add_empty_customs_row()

    def _dispatch_action(self, needs_customs: bool) -> str:
        if self._transport_combo.currentData() == "polling":
            return "Importdatei erstellen"
        if needs_customs:
            return "PLC-Marke + Zollformular drucken"
        if not self._manual_entry and self._package_count.value() > 1:
            return "PLC-Marke + Packlisten drucken"
        return "PLC-Marke drucken"

    def _find_product(self) -> dict[str, object]:
        label = self._product_combo.currentText().strip()
        for item in self._product_catalog:
            if str(item.get("label") or "").strip() == label:
                return item
        return {}

    @staticmethod
    def _customs_cell(value: object) -> QTableWidgetItem:
        return QTableWidgetItem(str(value or ""))

    def _append_customs_row(
        self,
        *,
        name: str = _CUSTOMS_ARTICLE_NAME,
        sku: str = "",
        quantity: int = 1,
        weight_kg: float = 0.0,
        value: float = 0.0,
        currency: str = "EUR",
        origin: str = _CUSTOMS_ORIGIN_ISO2,
        tariff: str = _CUSTOMS_HS_TARIFF,
    ) -> None:
        row = self._customs_table.rowCount()
        self._customs_table.insertRow(row)
        values = (
            name,
            sku,
            str(max(int(quantity or 1), 1)),
            f"{weight_kg:.3f}" if weight_kg > 0 else "",
            f"{value:.2f}" if value > 0 else "",
            currency,
            origin,
            tariff,
        )
        for column, value_text in enumerate(values):
            self._customs_table.setItem(row, column, self._customs_cell(value_text))

    def _populate_customs_table(self, items: list[WixOrderItem]) -> None:
        self._customs_table.blockSignals(True)
        self._customs_table.setRowCount(0)
        for item in items:
            if item.is_digital:
                continue
            title = str(item.name or "").strip()
            description = _CUSTOMS_ARTICLE_NAME
            if title and title.casefold() != _CUSTOMS_ARTICLE_NAME.casefold():
                description = f"{_CUSTOMS_ARTICLE_NAME} - {title}"[:100]
            self._append_customs_row(
                name=description,
                sku=str(item.sku or ""),
                quantity=max(1, int(item.qty or 1)),
                weight_kg=float(item.unit_weight_kg or 0),
                value=float(item.unit_price_gross or 0),
                currency=str(item.currency or "EUR").upper(),
            )
        self._customs_table.blockSignals(False)
        self._update_customs_summary()
        self._set_customs_details_visible(not self._customs_rows_complete())

    def _add_empty_customs_row(self) -> None:
        self._append_customs_row()
        self._update_customs_summary()
        self._set_customs_details_visible(True)

    def _remove_selected_customs_row(self) -> None:
        row = self._customs_table.currentRow()
        if row >= 0:
            self._customs_table.removeRow(row)
        self._update_customs_summary()

    def _customs_text(self, row: int, column: int) -> str:
        cell = self._customs_table.item(row, column)
        return str(cell.text() if cell is not None else "").strip()

    def _set_customs_details_visible(self, visible: bool) -> None:
        expanded = bool(visible)
        self._customs_details.setVisible(expanded)
        self._customs_details_btn.blockSignals(True)
        self._customs_details_btn.setChecked(expanded)
        self._customs_details_btn.setText(
            "Artikeldetails ausblenden" if expanded else "Artikeldetails anzeigen"
        )
        self._customs_details_btn.blockSignals(False)

    def _customs_rows_complete(self) -> bool:
        if self._customs_table.rowCount() == 0:
            return False
        for row in range(self._customs_table.rowCount()):
            if not all(self._customs_text(row, column) for column in (0, 2, 3, 4, 5, 6, 7)):
                return False
            try:
                qty = int(self._customs_text(row, 2))
                weight = float(self._customs_text(row, 3).replace(",", "."))
                value = float(self._customs_text(row, 4).replace(",", "."))
            except ValueError:
                return False
            if qty <= 0 or weight <= 0 or value <= 0:
                return False
        return True

    def _gross_weight_kg(self) -> float | None:
        try:
            value = float(self._weight_edit.text().strip().replace(",", "."))
        except ValueError:
            return None
        return value if value > 0 else None

    def _update_customs_summary(self, _item: object = None) -> None:
        quantity = 0
        net_weight = 0.0
        customs_value = 0.0
        currencies: set[str] = set()
        incomplete = 1 if self._customs_table.rowCount() == 0 else 0
        for row in range(self._customs_table.rowCount()):
            try:
                qty = int(self._customs_text(row, 2))
                weight = float(self._customs_text(row, 3).replace(",", "."))
                value = float(self._customs_text(row, 4).replace(",", "."))
            except ValueError:
                incomplete += 1
                continue
            quantity += max(qty, 0)
            net_weight += max(qty, 0) * max(weight, 0.0)
            customs_value += max(qty, 0) * max(value, 0.0)
            currency = self._customs_text(row, 5).upper()
            if currency:
                currencies.add(currency)
            if (
                qty <= 0
                or weight <= 0
                or value <= 0
                or not all(self._customs_text(row, column) for column in (0, 2, 3, 4, 5, 6, 7))
            ):
                incomplete += 1
        currency_label = (
            next(iter(currencies))
            if len(currencies) == 1
            else "EUR"
            if not currencies
            else "gemischte Währung"
        )
        gross_weight = self._gross_weight_kg()
        summary = f"{quantity} Stk. · Zoll-Netto {net_weight:.3f} kg"
        if gross_weight is not None:
            packaging_weight = gross_weight - net_weight
            summary += (
                f" · Paket-Brutto {gross_weight:.3f} kg"
                f" · Verpackung/Differenz {packaging_weight:.3f} kg"
            )
        else:
            packaging_weight = None
            summary += " · Paket-Brutto fehlt"
        summary += f" · Warenwert {customs_value:.2f} {currency_label}"
        if incomplete:
            summary += f" · {incomplete} Zeile(n) unvollständig"
            self._customs_summary.setStyleSheet("font-weight: 600; color: #b45309;")
        elif packaging_weight is None:
            self._customs_summary.setStyleSheet("font-weight: 600; color: #b45309;")
        elif packaging_weight < -0.001:
            summary += " · Zoll-Netto ist höher als Paket-Brutto – Gewichte prüfen"
            self._customs_summary.setStyleSheet("font-weight: 600; color: #b91c1c;")
        else:
            self._customs_summary.setStyleSheet("font-weight: 600; color: #0f766e;")
        self._customs_summary.setText(summary)

    def _build_customs_articles(self) -> list[PlcCustomsArticle]:
        out: list[PlcCustomsArticle] = []
        for row in range(self._customs_table.rowCount()):
            try:
                qty = int(self._customs_text(row, 2))
                weight = float(self._customs_text(row, 3).replace(",", "."))
                value = float(self._customs_text(row, 4).replace(",", "."))
            except ValueError as exc:
                raise ValueError(f"Zollartikel {row + 1}: Anzahl, Gewicht oder Wert ist ungültig") from exc
            out.append(
                PlcCustomsArticle(
                    sku=self._customs_text(row, 1),
                    name=self._customs_text(row, 0)[:100],
                    quantity=qty,
                    net_weight_kg=round(weight, 3),
                    customs_value_eur=round(value, 2),
                    currency=self._customs_text(row, 5).upper(),
                    origin_iso2=self._customs_text(row, 6).upper(),
                    hs_tariff_number=self._customs_text(row, 7),
                )
            )
        return out

    def _is_b2b_packing_order(self) -> bool:
        return self._customer_type_b2b.isChecked()

    def _allocation_warning_rows(self) -> list[tuple[str, str, str]]:
        return self._warning_rows

    def _confirm_allocation_warnings(self, *, action: str) -> bool:
        if not self._last_allocation_warnings:
            return True
        split = (self._snapshot_parcel_state(), self._weight_edit.text(), self._primary_order_number.text(),
                 tuple(item.unit_weight_kg for item in self._packing_items if not item.is_digital),
                 self._secondary_order_number.text(), self._is_b2b_packing_order(), self._release_id)
        if split == self._confirmed_split:
            return True
        rows = self._allocation_warning_rows()
        assigned_total = sum(int(assigned) for _name, assigned, _open in rows if assigned.isdigit())
        open_total = sum(int(open_quantity) for _name, _assigned, open_quantity in rows if open_quantity.isdigit()) - assigned_total

        dialog = QDialog(self)
        dialog.setWindowTitle("Paketaufteilung prüfen")
        dialog.setMinimumWidth(570)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        warning_icon = QLabel(dialog)
        warning_icon.setPixmap(self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(34, 34))
        title_row.addWidget(warning_icon, alignment=Qt.AlignmentFlag.AlignTop)
        title = QLabel("Paketaufteilung unvollständig", dialog)
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        title_row.addWidget(title, 1)
        layout.addLayout(title_row)

        intro = QLabel("Der Teilversand kann trotzdem gedruckt werden. Nicht verteilte Produkte bleiben offen.", dialog)
        intro.setWordWrap(True)
        set_text_role(intro, "muted")
        layout.addWidget(intro)
        totals = QLabel(
            f'<span style="color:#16a34a; font-weight:700;">{assigned_total} Stk. verteilt</span>'
            f'&nbsp;&nbsp;&nbsp;<span style="color:#dc2626; font-weight:700;">{open_total} Stk. offen</span>',
            dialog,
        )
        layout.addWidget(totals)

        table = QTableWidget(len(rows), 3, dialog)
        table.setObjectName("allocation_warning_table")
        table.setHorizontalHeaderLabels(["Produkt", "Verteilt", "Rest"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for row, (name, assigned, open_quantity) in enumerate(rows):
            table.setItem(row, 0, QTableWidgetItem(name))
            assigned_item = QTableWidgetItem(assigned)
            assigned_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            assigned_item.setForeground(QBrush(QColor("#16a34a")))
            table.setItem(row, 1, assigned_item)
            open_item = QTableWidgetItem(str(int(open_quantity) - int(assigned)))
            open_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            open_item.setForeground(QBrush(QColor("#dc2626")))
            table.setItem(row, 2, open_item)
            table.setRowHeight(row, 25)
        table.setMinimumHeight(88)
        table.setMaximumHeight(min(270, 30 + max(1, len(rows)) * 25))
        layout.addWidget(table)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = ActionButton("Zurück und prüfen", "close")
        cancel.clicked.connect(dialog.reject)
        proceed = ActionButton("Teillieferung bestätigen", "alert", role="warning")
        proceed.setAutoDefault(False)
        cancel.setDefault(True)
        proceed.clicked.connect(dialog.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(proceed)
        layout.addLayout(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._confirmed_split = split
            return True
        return False

    def _capture_pending_fulfillment(self) -> tuple[str, dict[str, int]]:
        quantities: dict[str, int] = {}
        if self._package_count.value() == 1 and not self._packing_table.rowCount():
            physical_items = [item for item in self._packing_items if not item.is_digital]
            for index, item in enumerate(physical_items):
                dispatched = self._open_quantity_for_item(index, item)
                if dispatched:
                    key = self._packing_item_key(item)
                    quantities[key] = quantities.get(key, 0) + dispatched
            return self._partial_fulfillment_order_key(), quantities
        for row in range(1, self._packing_table.rowCount()):
            product_cell = self._packing_table.item(row, 0)
            row_item = product_cell.data(Qt.ItemDataRole.UserRole) if product_cell is not None else None
            if not isinstance(row_item, WixOrderItem):
                continue
            dispatched = 0
            for package_index in range(int(self._package_count.value())):
                cell = self._packing_table.item(row, 2 + package_index)
                parsed = self._split_package_quantity(str(cell.text() if cell is not None else ""))
                if parsed is not None:
                    dispatched += parsed[0]
            if dispatched:
                item_key = self._packing_item_key(row_item)
                quantities[item_key] = quantities.get(item_key, 0) + dispatched
        return self._partial_fulfillment_order_key(), quantities

    def _build_parcels_and_packing_lists(
        self,
        *,
        reference: str,
        package_type: str,
        allow_partial: bool = False,
        list_only: bool = False,
    ) -> tuple[tuple[PlcParcel, ...], tuple[PackingListContext, ...]]:
        """Validate the visible parcel split and retain its exact print content."""
        self._last_allocation_warnings = ()
        package_count = int(self._package_count.value())
        if package_count == 1 and not self._packing_table.rowCount():
            weight = self._gross_weight_kg()
            if weight is None:
                raise ValueError("Bitte Gewicht angeben.")
            physical_items = [item for item in self._packing_items if not item.is_digital]
            items = tuple(
                PackingListItem(
                    quantity=quantity,
                    name=(
                        f"{item.name} – {', '.join(item.custom_piece_titles)}"
                        if item.custom_piece_titles else item.name
                    ),
                    sku=str(item.sku or ""),
                )
                for index, item in enumerate(physical_items)
                if (quantity := self._open_quantity_for_item(index, item)) > 0
            )
            return (
                (PlcParcel(weight_kg=weight, package_type=package_type, reference=reference),),
                (PackingListContext(
                    reference=reference,
                    invoice_number=self._packing_invoice_number(),
                    customer_name=self._summary.contact_name,
                    package_number=1,
                    package_count=1,
                    weight_kg=weight,
                    items=items,
                ),),
            )

        if self._packing_table.rowCount() <= 1:
            raise ValueError("Für mehrere Pakete wurden keine physischen Artikel gefunden.")
        if package_count > 1 and len(self._parcel_weight_edits) != package_count:
            raise ValueError("Paketgewichte bitte erneut eingeben.")

        assignments = self._assignments(package_count, allow_partial)
        weights = self._packing_weights(package_count, list_only)
        self._check_goods_weight(assignments, weights)
        parcels: list[PlcParcel] = []
        contexts: list[PackingListContext] = []
        for package_index, (parcel_items, weight) in enumerate(zip(assignments, weights), start=1):
            parcel_reference = reference if package_count == 1 else clean_reference(f"{reference}-P{package_index}")
            parcels.append(PlcParcel(weight_kg=weight, package_type=package_type, reference=parcel_reference))
            contexts.append(
                PackingListContext(
                    reference=reference,
                    invoice_number=self._packing_invoice_number(),
                    customer_name=self._summary.contact_name,
                    package_number=package_index,
                    package_count=package_count,
                    weight_kg=weight or None,
                    items=tuple(parcel_items),
                )
            )
        return tuple(parcels), tuple(contexts)

    def _packing_invoice_number(self) -> str:
        value = self._summary.invoice_number or self._summary.id
        if self._context.delivery_index > 1:
            return self._append_reference_suffix(value, str(self._context.delivery_index))
        return value

    def _assignments(self, package_count: int, allow_partial: bool) -> list[list[PackingListItem]]:
        assignments: list[list[PackingListItem]] = [[] for _ in range(package_count)]
        rows = []
        available = []
        physical_items = [item for item in self._packing_items if not item.is_digital]
        for index, item in enumerate(physical_items):
            row = []
            for column in range(package_count):
                field = self._packing_table.item(index + 1, column + 2)
                if field is None:
                    raise ValueError("Paketmenge fehlt")
                try:
                    row.append(allocation.parse(field.text()))
                except ValueError:
                    self._packing_table.setCurrentCell(index + 1, column + 2)
                    raise
            rows.append(row)
            available.append(self._open_quantity_for_item(index, item))
        rest = allocation.validate(rows, available, self._is_b2b_packing_order(), self._context.bonus_limit)
        self._warning_rows = []
        for index, (item, row) in enumerate(zip(physical_items, rows)):
            name = item.name or "Produkt"
            if item.custom_piece_titles:
                name += " – " + ", ".join(item.custom_piece_titles)
            if rest[index]:
                self._warning_rows.append((name, str(available[index] - rest[index]), str(available[index])))
            for column, cell in enumerate(row):
                if cell.physical:
                    assignments[column].append(PackingListItem(
                        quantity=cell.physical, base=cell.base, bonus=cell.bonus, ordered=item.qty,
                        release_id=self._release_id,
                        line_id=item.line_item_id or "", order_id=self._context.order_id,
                        source="sevdesk" if self._context.source == "sevdesk" else "wix",
                        display_quantity=str(cell), name=name, sku=str(item.sku or ""),
                    ))
        if self._warning_rows and not allow_partial:
            raise ValueError("Teillieferung bestätigen")
        self._last_allocation_warnings = tuple(
            f"'{name}': aufgeteilt {assigned}, offen {limit}." for name, assigned, limit in self._warning_rows
        )
        return assignments

    def _check_goods_weight(self, packages: list[list[PackingListItem]], weights: list[float]) -> None:
        units = {item.line_item_id: float(item.unit_weight_kg or 0) for item in self._packing_items}
        for index, (items, gross) in enumerate(zip(packages, weights), 1):
            net = sum(item.quantity * units[item.line_id] for item in items)
            if gross and gross + 0.0001 < net:
                raise ValueError(f"Paket {index}: Bruttogewicht liegt unter dem Warengewicht {net:.3f} kg")

    def _packing_weights(self, package_count: int, list_only: bool) -> list[float]:
        weights: list[float] = []
        for package_index, edit in enumerate(self._parcel_weight_edits if package_count > 1 else [self._weight_edit]):
            if list_only and not edit.text().strip():
                weights.append(0.0)
                continue
            try:
                weight = float(edit.text().strip().replace(",", "."))
            except ValueError as exc:
                raise ValueError(f"Paket {package_index + 1}: Gewicht ist ungültig.") from exc
            if weight <= 0 or not math.isfinite(weight):
                raise ValueError(f"Paket {package_index + 1}: Gewicht muss größer als 0 sein.")
            if package_count > 1 and weight > _MAX_PARCEL_GROSS_WEIGHT_KG + 0.0001:
                raise ValueError(
                    f"Paket {package_index + 1}: Gewicht {weight:.2f} kg überschreitet die 12-kg-Grenze."
                )
            weights.append(weight)
        if package_count > 1 and all(weights):
            self._weight_edit.setText(f"{sum(weights):.2f}".replace(".", ","))

        return weights

    def _print_packing_lists(self) -> None:
        """Print the current multi-parcel packing lists without creating a PLC shipment."""
        if self._has_active_write_worker():
            return
        if self._context.blocked:
            return
        product = self._find_product()
        package_type = str(product.get("pakettyp") or "PC").strip() or "PC"
        reference = self._build_reference()
        try:
            _parcels, packing_contexts = self._build_parcels_and_packing_lists(
                reference=reference,
                package_type=package_type,
                allow_partial=True, list_only=True,
            )
            if not self._confirm_allocation_warnings(action="Packliste drucken"):
                return
            output_dir = self._label_archive.packing_lists_dir
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Packliste", f"Packliste konnte nicht vorbereitet werden: {exc}")
            return

        self._packing_print_btn.setEnabled(False)
        self._status.setText("Packlisten-PDF wird erstellt und Druckauftrag eingereiht...")

        def job() -> _PackingPrintResult:
            def submit(path: Path) -> str:
                return queue_packing_lists(self._container, path, reference)

            if self._manual_entry:
                job_id = documents.version(output_dir, reference, packing_contexts).queue(submit)
            else:
                repo = self._container.resolve(PlcShipmentRepository)
                self._verify_current_draft(packing_contexts)
                document = shipment_documents.packing(repo.ledger, repo.scope(self._summary.id), output_dir, packing_contexts)
                job_id = repo.ledger.queue(document, submit)
            return _PackingPrintResult(len(packing_contexts), job_id)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_packing_lists_printed)
        worker.signals.error.connect(self._on_packing_lists_print_error)
        worker.signals.finished.connect(
            lambda current=worker: self._on_packing_lists_print_finished(current)
        )
        self._packing_print_worker = worker
        if self._workspace:
            self._update_send_button_state()
        worker.start()

    def _on_packing_lists_printed(self, payload: object) -> None:
        if not isinstance(payload, _PackingPrintResult):
            self._on_packing_lists_print_error(RuntimeError("Ungueltige Packlisten-Druckantwort"))
            return
        self._status.setText(
            f"{payload.packing_list_count} Packlisten eingereiht "
            f"(Druckauftrag {payload.job_id[:8]}…)."
        )

    def _on_packing_lists_print_error(self, exc: Exception) -> None:
        self._status.setText("Packlisten-Druck fehlgeschlagen.")
        QMessageBox.warning(self, "Packliste", f"Packliste konnte nicht gedruckt werden: {exc}")

    def _on_packing_lists_print_finished(self, worker: BackgroundWorker) -> None:
        if self._packing_print_worker is worker:
            self._packing_print_worker = None
        self._packing_print_btn.setEnabled(not self._context.blocked)
        if self._workspace:
            self._update_send_button_state()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._has_active_write_worker() or (self._workspace and self._history._write_worker is not None):
            event.ignore()
            self._status.setText("Der laufende Versand-/Druckauftrag wird noch abgeschlossen.")
            return
        super().closeEvent(event)

    def reject(self) -> None:
        if self._has_active_write_worker() or (self._workspace and self._history._write_worker is not None):
            self._status.setText("Der laufende Versand-/Druckauftrag wird noch abgeschlossen.")
            return
        super().reject()

    def _has_active_write_worker(self) -> bool:
        return any(
            worker is not None
            for worker in (
                self._send_worker,
                self._finalize_worker,
                self._archived_reprint_worker,
                self._packing_print_worker,
            )
        )

    def _send_to_plc(self) -> None:
        if self._has_active_write_worker():
            return
        if self._resume:
            self._on_send_result(*self._resume)
            return
        if not self._manual_entry and not self._customs_only and (
            self._context.blocked or not self._packing_table.rowCount()
        ):
            return
        if self._manual_entry:
            missing_fields = [
                label
                for label, value in (
                    ("Vor- und Nachname", self._name_edit.text()),
                    ("Straße und Hausnummer", self._street_edit.text()),
                    ("PLZ und Ort", self._postal_city_edit.text()),
                    ("Land", self._country_combo.currentText()),
                )
                if not value.strip()
            ]
            if missing_fields:
                QMessageBox.warning(
                    self,
                    "PLC",
                    "Bitte folgende Empfängerdaten eingeben: " + ", ".join(missing_fields),
                )
                return

        lines = self._current_address_lines()
        if not lines:
            QMessageBox.warning(self, "PLC", "Bitte Lieferadresse eingeben.")
            return

        address = self._parse_address(lines)
        if not address.name1 or not address.city:
            QMessageBox.warning(self, "PLC", "Adresse ist unvollständig.")
            return

        product = self._find_product()
        product_id = str(product.get("product_id") or "").strip()
        pakettyp = str(product.get("pakettyp") or "PC").strip() or "PC"
        address_group = self._country_group(
            address.country_iso2,
            postal_code=address.zip,
            city=address.city,
        )
        if address_group == "EU" and product_id != _EU_PRODUCT_ID:
            product_id = _EU_PRODUCT_ID
        if self._customs_only and address_group != "NON_EU":
            QMessageBox.information(
                self,
                "Zollerklärung",
                "Für dieses Zielland wird keine Zollerklärung benötigt.",
            )
            return
        if not product_id:
            QMessageBox.warning(self, "PLC", "Versandprodukt ist nicht konfiguriert.")
            return

        ref = self._build_reference()
        if self._package_count.value() > 1 and address_group == "NON_EU":
            QMessageBox.warning(
                self,
                "PLC",
                "Mehrpaket-Sendungen außerhalb der EU benötigen eine paketweise Zollartikelaufteilung und sind noch nicht verfügbar.",
            )
            return
        try:
            parcels, packing_contexts = self._build_parcels_and_packing_lists(
                reference=ref,
                package_type=pakettyp,
                allow_partial=True,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "PLC", str(exc))
            return
        if not self._confirm_allocation_warnings(
            action="Zollerklärung erstellen" if self._customs_only else "PLC-Marke drucken"
        ):
            return
        invoice_id = self._summary.id or ref
        invoice_number = self._summary.invoice_number or self._summary.id or ref
        if self._context.delivery_index > 1:
            invoice_number = self._append_reference_suffix(invoice_number, str(self._context.delivery_index))
        articles: list[PlcCustomsArticle] = []
        if address_group == "NON_EU":
            try:
                articles = self._build_customs_articles()
            except ValueError as exc:
                QMessageBox.warning(self, "PLC", str(exc))
                return
            if not articles:
                QMessageBox.warning(self, "PLC", "Für dieses Zielland wird mindestens ein Zollartikel benötigt.")
                return

        if articles and not self._customs_only and not self._manual_entry:
            from collections import Counter
            expected: Counter[str] = Counter()
            actual: Counter[str] = Counter()
            for context in packing_contexts:
                for item in context.items:
                    expected[item.sku] += item.quantity
            for index in range(self._customs_table.rowCount()):
                actual[self._customs_text(index, 1)] += int(self._customs_text(index, 2))
            if "" in expected or actual != expected:
                QMessageBox.warning(self, "Zoll", "Zollpositionen und Paketinhalt stimmen nicht überein")
                return

        shipment = PlcShipmentDraft(
            reference=ref,
            invoice_id=invoice_id,
            invoice_number=invoice_number,
            mode=self._current_mode(),
            product_id=product_id,
            recipient=address,
            parcels=parcels,
            customs_description=self._customs_edit.toPlainText().strip(),
            articles=tuple(articles),
        )
        try:
            shipment.validate()
        except ValueError as exc:
            QMessageBox.warning(self, "PLC", str(exc))
            return

        transport = str(self._transport_combo.currentData() or "webservice")
        self._pending_packing_contexts = () if self._customs_only or self._manual_entry else packing_contexts
        if self._customs_only:
            self._pending_fulfillment_order, self._pending_fulfillment_quantities = "", {}
        else:
            self._pending_fulfillment_order, self._pending_fulfillment_quantities = self._capture_pending_fulfillment()
        self._start_send(shipment, transport)

    def _verify_current_draft(self, contexts: tuple[PackingListContext, ...]) -> None:
        if self._release_id:
            shipping_release.check_draft(self, contexts)
            return
        store = self._partial_fulfillments
        if store is None:
            raise ValueError("Versandstand fehlt")
        source = shipping_release.current_source(self)
        if source.blocked:
            raise ValueError(source.blocked)
        current, _ = self._safe_quantities(source, store)
        physical = [count for item, count in zip(self._context.items, current) if not item.is_digital]
        if physical != self._packing_open_quantities:
            raise ValueError("Versandstand geändert · Rechnung neu öffnen")

    def _start_send(self, shipment: PlcShipmentDraft, transport: str) -> None:
        self._pending_packing_contexts = tuple(
            replace(context, reference=shipment.reference, invoice_number=shipment.invoice_number)
            for context in self._pending_packing_contexts
        )
        packing_contexts = self._pending_packing_contexts
        treat_as_abandoned = self._customs_abandon_check.isChecked()
        self._send_btn.setEnabled(False)
        self._customs_abandon_check.setEnabled(False)
        self._status.setText("Sende an PLC-Webservice..." if transport == "webservice" else "Erzeuge PLC-Importdatei...")

        def job() -> _PlcSendResult:
            if packing_contexts:
                self._verify_current_draft(packing_contexts)
            if transport == "webservice":
                details = None
                if shipment.country_group == "NON_EU":
                    details = PlcCustomsPrintDetails(date.today(), treat_as_abandoned, load_customs_signature())
                secrets: SecretService = self._container.resolve(SecretService)
                settings = webservice_settings_from_secrets(secrets, mode=shipment.mode)
                service: PlcShipmentService = self._container.resolve(PlcShipmentService)
                if packing_contexts:
                    result = service.submit_webservice(
                        settings, shipment, packing_contexts=packing_contexts,
                        archive=ShipmentArchive(self._label_archive, details),
                    )
                else:
                    result = service.submit_webservice(settings, shipment, packing_contexts=())
                return _PlcSendResult(
                    transport="webservice",
                    reference=shipment.reference,
                    webservice_result=result,
                    customs_print_details=details,
                )

            import_dir = str(
                os.getenv("PLC_IMPORT_DIR" if shipment.mode == "LIVE" else "TEST_PLC_IMPORT_DIR") or ""
            ).strip()
            if not import_dir:
                import_dir = DEFAULT_PLC_IMPORT_DIR if shipment.mode == "LIVE" else DEFAULT_TEST_PLC_IMPORT_DIR
            config = PlcConfig(mode=shipment.mode, import_dir=import_dir)
            path = write_import_file(build_polling_lines(config, shipment), import_dir, f"plc_{shipment.reference}")
            return _PlcSendResult(transport="polling", reference=shipment.reference, polling_path=str(path))

        self._send_worker = BackgroundWorker(job)
        self._send_worker.signals.result.connect(lambda result: self._on_send_result(shipment, result))
        self._send_worker.signals.error.connect(lambda exc: self._on_send_error(shipment, exc))
        self._send_worker.signals.finished.connect(
            lambda current=self._send_worker: self._on_send_worker_finished(current)
        )
        self._update_send_button_state()
        self._send_worker.start()

    def _on_send_worker_finished(self, worker: BackgroundWorker | None) -> None:
        if self._send_worker is worker:
            self._send_worker = None
        self._update_send_button_state()

    def _update_send_button_state(self) -> None:
        active = self._has_active_write_worker()
        self._send_btn.setEnabled(not active and not self._context.blocked)
        self._customs_abandon_check.setEnabled(not active)
        if self._workspace:
            from xw_office.ui.modules.rechnungen.shipping_workspace import set_writing
            set_writing(self, active)

    def _on_send_result(self, shipment: PlcShipmentDraft, result: object) -> None:
        if not isinstance(result, _PlcSendResult):
            self._on_send_error(shipment, RuntimeError("PLC lieferte ein ungültiges Ergebnis"))
            return
        if result.transport == "polling":
            if self._customs_only:
                self._on_send_error(
                    shipment,
                    RuntimeError("Eine Zollerklärung kann nur über den PLC-Webservice erstellt werden."),
                )
                return
            self._status.setText(f"Importdatei abgelegt: {result.polling_path}")
            self._show_success_overlay("Importdatei erstellt")
            return

        webservice_result = result.webservice_result
        if webservice_result is None:
            self._on_send_error(
                shipment,
                RuntimeError(
                    "PLC-Webservice lieferte keine Zollerklärung"
                    if self._customs_only
                    else "PLC-Webservice lieferte kein Label"
                ),
            )
            return
        if self._finalize_worker is not None:
            return
        self._resume = (shipment, result)
        packing_contexts = tuple(self._pending_packing_contexts)
        customs_only = self._customs_only
        self._pending_fulfillment_order = ""
        self._pending_fulfillment_quantities = {}
        self._send_btn.setEnabled(False)
        self._status.setText("PLC-Antwort wird archiviert; Druckaufträge werden eingereiht...")

        def job() -> _PlcFinalizeOutcome:
            archive_path = customs_path = customs_print_path = packing_list_path = None
            if packing_contexts and not self._manual_entry:
                return self._finalize_shipment(shipment, result, packing_contexts)
            archive = self._label_archive.for_mode(shipment.mode)
            label_job_id = customs_job_id = packing_list_job_id = ""
            try:
                customs_pdf = webservice_result.shipment_documents
                if shipment.country_group == "NON_EU" and not customs_pdf:
                    raise RuntimeError(
                        "PLC hat trotz angeforderter Zollerklärung kein CN23-PDF zurückgegeben. "
                        "Es wurde noch kein Druckauftrag gestartet."
                    )

                # Persist both remote documents before starting their print jobs.
                if shipment.country_group == "NON_EU":
                    customs_path = archive.save_customs_document(shipment, customs_pdf)
                if not customs_only:
                    archive_path = archive.save(shipment, webservice_result.pdf_bytes)
                if customs_path is not None:
                    customs_print_path = archive.ensure_customs_print_document(
                        shipment, details=result.customs_print_details
                    )

                service: PlcShipmentService | None = None
                if archive_path is not None:
                    label_job_id = documents.archived_job(
                        archive_path, shipment.request_fingerprint(),
                        lambda path: self._queue_webservice_label(path, shipment.reference),
                    )
                    service = self._container.resolve(PlcShipmentService)
                    service.mark_print_queued(shipment, label_job_id)
                    if shipment.mode == "LIVE":
                        try:
                            invoice_service: InvoiceProcessingService = self._container.resolve(InvoiceProcessingService)
                            invoice_service.mark_plc_shipping_lane(shipment.invoice_id)
                        except Exception as exc:  # noqa: BLE001 - a created carrier label must stay successful.
                            logger.warning("PLC dispatch plan could not be synchronized: %s", exc)
                if customs_print_path is not None:
                    customs_job_id = documents.archived_job(
                        customs_print_path, shipment.request_fingerprint(),
                        lambda path: self._queue_customs_document(path, shipment.reference),
                    )

                if packing_contexts and any(context.items for context in packing_contexts):
                    document = documents.existing(
                        archive.packing_lists_dir, shipment.invoice_id, packing_contexts
                    )
                    if document is None and len(shipment.parcels) >= 2:
                        document = documents.version(
                            archive.packing_lists_dir, shipment.invoice_id, packing_contexts
                        )
                    if document is not None:
                        packing_list_path = document.path
                        if service is None:
                            service = self._container.resolve(PlcShipmentService)
                        service.record_packing_pdf(shipment, packing_list_path)
                        if len(shipment.parcels) >= 2:
                            packing_list_job_id = document.queue(
                                lambda path: queue_packing_lists(self._container, path, shipment.reference)
                            )
                tracking = ", ".join(webservice_result.tracking_codes) or "ohne Trackingcode"
                return _PlcFinalizeOutcome(
                    reference=shipment.reference,
                    archive_path=archive_path,
                    customs_path=customs_path,
                    customs_print_path=customs_print_path,
                    packing_list_path=packing_list_path,
                    label_job_id=label_job_id,
                    customs_job_id=customs_job_id,
                    packing_list_job_id=packing_list_job_id,
                    tracking=tracking,
                    packing_list_count=len(packing_contexts),
                )
            except Exception as exc:  # noqa: BLE001 - PLC already created the shipment.
                return _PlcFinalizeOutcome(
                    reference=shipment.reference,
                    archive_path=archive_path,
                    customs_path=customs_path,
                    customs_print_path=customs_print_path,
                    packing_list_path=packing_list_path,
                    label_job_id=label_job_id,
                    customs_job_id=customs_job_id,
                    packing_list_job_id=packing_list_job_id,
                    tracking=", ".join(webservice_result.tracking_codes) or "ohne Trackingcode",
                    packing_list_count=len(packing_contexts),
                    error=str(exc) or exc.__class__.__name__,
                )

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_plc_finalize_result)
        worker.signals.error.connect(self._on_plc_finalize_error)
        worker.signals.finished.connect(
            lambda current=worker: self._on_plc_finalize_finished(current)
        )
        self._finalize_worker = worker
        self._update_send_button_state()
        worker.start()

    def _finalize_shipment(self, shipment: PlcShipmentDraft, result: _PlcSendResult,
                           contexts: tuple[PackingListContext, ...]) -> _PlcFinalizeOutcome:
        from xw_office.services.plc.recovery import Recovery, resume
        import json

        response = result.webservice_result
        assert response is not None
        repo = self._container.resolve(PlcShipmentRepository)
        target = self._label_archive.for_mode(shipment.mode)
        plans = [Recovery(**json.loads(raw)) for raw in repo.pending(shipment.invoice_id, shipment.mode)]
        plan = next(entry for entry in plans if entry.key == shipment.request_fingerprint())
        jobs = resume(repo, self._label_archive, plan, self._submit_document)
        if shipment.mode == "LIVE":
            try:
                self._container.resolve(InvoiceProcessingService).mark_plc_shipping_lane(shipment.invoice_id)
            except Exception as exc:
                logger.warning("PLC dispatch plan could not be synchronized: %s", exc)
        return _PlcFinalizeOutcome(
            reference=shipment.reference, archive_path=target.path_for(shipment),
            tracking=", ".join(response.tracking_codes), packing_list_count=len(contexts),
            label_job_id=jobs["label"], customs_job_id=jobs.get("customs", ""),
            packing_list_job_id=jobs.get("packing_list", ""),
        )

    def _resume_pending(self) -> None:
        from xw_office.services.plc.recovery import Recovery, resume
        import json

        if self._has_active_write_worker():
            return
        def job() -> str:
            repo = self._container.resolve(PlcShipmentRepository)
            plans = repo.pending(self._summary.id)
            if not plans:
                return "Keine offene Nachbereitung"
            if len(plans) > 1:
                raise ValueError("Mehrere offene Sendungen · einzeln prüfen")
            plan = Recovery(**json.loads(plans[0]))
            resume(repo, self._label_archive, plan, self._submit_document)
            return "Nachbereitung abgeschlossen"

        def finished(message: object) -> None:
            self._status.setText(str(message))
            self._history._reload_pending = True
            self._load_context()

        self._history._start_worker(job, finished, blocks_close=True)

    def _submit_document(self, path: Path, reference: str, kind: str) -> str:
        if kind == "label":
            return self._queue_webservice_label(path, reference)
        if kind == "customs":
            return self._queue_customs_document(path, reference)
        return queue_packing_lists(self._container, path, reference)

    def _on_plc_finalize_result(self, payload: object) -> None:
        if not isinstance(payload, _PlcFinalizeOutcome):
            self._on_plc_finalize_error(RuntimeError("Ungültiges PLC-Nachbereitungsergebnis"))
            return
        if payload.error:
            self._send_btn.setText("Nachbereitung fortsetzen")
            self._status.setText(
                "Zollerklärung erstellt, Druckauftrag fehlgeschlagen"
                if self._customs_only
                else "PLC-Sendung erstellt, Druckauftrag fehlgeschlagen"
            )
            archived = "\n".join(
                f"- {path}"
                for path in (
                    payload.archive_path,
                    payload.customs_path,
                    payload.customs_print_path,
                    payload.packing_list_path,
                )
                if path is not None
            )
            archive_note = (
                f"\n\nLokal archiviert:\n{archived}"
                if archived
                else "\n\nDie gelieferten PDFs konnten nicht vollständig lokal archiviert werden."
            )
            failure_message = (
                "Die Zollerklärung wurde von PLC erstellt, aber ihr Druckauftrag konnte nicht eingereiht werden."
                if self._customs_only
                else "Die Sendung wurde von PLC erstellt, aber mindestens ein lokaler Druckauftrag "
                "konnte nicht eingereiht werden."
            )
            QMessageBox.warning(
                self,
                "Zollerklärung erstellt" if self._customs_only else "PLC-Label erstellt",
                f"{failure_message}{archive_note}\n\nDetails: {payload.error}",
            )
            return

        if self._customs_only and payload.customs_job_id:
            self._status.setText(f"Zollerklärung erstellt; Druckauftrag {payload.customs_job_id[:8]}…")
        elif payload.customs_job_id:
            self._status.setText(
                "PLC-Label und Zollformular archiviert; Druckaufträge "
                f"{payload.label_job_id[:8]}… / {payload.customs_job_id[:8]}…"
            )
        elif payload.packing_list_job_id:
            self._status.setText(
                f"PLC-Label und {payload.packing_list_count} Packlisten archiviert; "
                f"Druckaufträge {payload.label_job_id[:8]}… / {payload.packing_list_job_id[:8]}…"
            )
        else:
            self._status.setText(f"PLC-Label archiviert; Druckauftrag {payload.label_job_id[:8]}…")
        logger.info(
            "PLC label/customs created reference=%s tracking=%s archive=%s print_job=%s "
            "customs_archive=%s customs_print_archive=%s customs_job=%s packing_list=%s packing_job=%s",
            payload.reference,
            payload.tracking,
            payload.archive_path,
            payload.label_job_id,
            payload.customs_path,
            payload.customs_print_path,
            payload.customs_job_id,
            payload.packing_list_path,
            payload.packing_list_job_id,
        )
        self._resume = None
        self._show_success_overlay(
            "Zollerklärung erstellt"
            if self._customs_only
            else "PLC-Label + Zollformular erstellt"
            if payload.customs_job_id
            else f"PLC-Label + {payload.packing_list_count} Packlisten erstellt"
            if payload.packing_list_job_id
            else "PLC-Label erstellt"
        )

    def _on_plc_finalize_error(self, exc: Exception) -> None:
        self._status.setText("PLC-Sendung erstellt, lokale Nachbereitung fehlgeschlagen")
        QMessageBox.warning(
            self,
            "PLC-Sendung erstellt",
            f"PLC hat die Sendung erstellt, aber die lokalen Druck-/Archivschritte sind fehlgeschlagen.\n\n{exc}",
        )

    def _on_plc_finalize_finished(self, worker: BackgroundWorker) -> None:
        if self._finalize_worker is worker:
            self._finalize_worker = None
        self._update_send_button_state()

    def _show_success_overlay(self, message: str) -> None:
        if self._success_overlay is not None:
            self._success_overlay.deleteLater()

        overlay = QFrame(self)
        overlay.setObjectName("plcSuccessOverlay")
        overlay.setGeometry(self.rect())
        overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        overlay_layout = QVBoxLayout(overlay)
        overlay_layout.addStretch()
        card = QFrame(overlay)
        card.setObjectName("plcSuccessCard")
        card.setFixedSize(240, 170)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(24, 20, 24, 18)
        check = QLabel("✓", card)
        check.setObjectName("plcSuccessCheck")
        check.setFixedSize(84, 84)
        check.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(check, alignment=Qt.AlignmentFlag.AlignCenter)
        text = QLabel(message, card)
        text.setObjectName("plcSuccessText")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(text)
        overlay_layout.addWidget(card, alignment=Qt.AlignmentFlag.AlignCenter)
        overlay_layout.addStretch()

        self._success_overlay = overlay
        overlay.raise_()
        overlay.show()
        QTimer.singleShot(_SUCCESS_OVERLAY_MS, self.accept)

    def _on_send_error(self, shipment: PlcShipmentDraft, exc: Exception) -> None:
        if isinstance(exc, PlcDuplicateShipmentError):
            archive = self._label_archive.for_mode(shipment.mode)
            archive_path = archive.find(shipment)
            customs_path = archive.find_customs_document(shipment)
            if archive_path is not None or (self._customs_only and customs_path is not None):
                self._handle_duplicate_archived_label(shipment, archive_path)
                return

            self._status.setText("PLC-Sendung besteht bereits; kein lokales Archiv-PDF vorhanden")
            QMessageBox.warning(
                self,
                "Zollerklärung bereits erstellt" if self._customs_only else "PLC-Label bereits erstellt",
                (
                    "PLC sperrt eine zweite Erstellung dieser Zollerklärung. Ein lokales Archiv-PDF wurde noch nicht "
                    "gefunden, daher kann XW-Office keinen sicheren Nachdruck ausführen."
                    if self._customs_only
                    else "PLC sperrt eine zweite Erstellung dieser Sendung. Ein lokales Archiv-PDF wurde noch nicht gefunden, "
                    "daher kann XW-Office keinen sicheren Nachdruck ausführen."
                ),
            )
            return

        logger.warning("PLC send failed invoice=%s: %s", self._summary.id, exc)
        self._status.setText(f"PLC-Fehler: {exc}")
        QMessageBox.critical(self, "PLC Fehler", str(exc))

    def _handle_duplicate_archived_label(
        self,
        shipment: PlcShipmentDraft,
        archive_path: Path | None,
    ) -> None:
        box = QMessageBox(self)
        archive = self._label_archive.for_mode(shipment.mode)
        customs_path = archive.find_customs_document(shipment)
        customs_print_path = archive.find_customs_print_document(shipment)
        box.setWindowTitle("Zollerklärung bereits erstellt" if self._customs_only else "PLC-Sendung bereits erstellt")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(
            "Für diese Bestellung existiert bereits eine lokale Zollerklärung."
            if self._customs_only
            else "Für diese Sendung existieren bereits lokale PLC-Dokumente."
        )
        archive_lines = [] if self._customs_only else [f"Label: {archive_path}"]
        if customs_path is not None:
            archive_lines.append(f"Zollformular (PLC-Original): {customs_path}")
        if customs_print_path is not None:
            archive_lines.append(f"Zollformular (A5-Druck): {customs_print_path}")
        box.setInformativeText(
            "Die archivierten PDFs können ohne neue PLC-Sendung erneut gedruckt werden.\n\n"
            + "\n".join(archive_lines)
        )
        reprint_label = (
            "Zollerklärung erneut drucken"
            if self._customs_only
            else "Beide PDFs erneut drucken"
            if customs_path is not None
            else "Label erneut drucken"
        )
        reprint_btn = box.addButton(reprint_label, QMessageBox.ButtonRole.AcceptRole)
        open_btn = (
            box.addButton("Label-PDF öffnen", QMessageBox.ButtonRole.ActionRole)
            if not self._customs_only and archive_path is not None
            else None
        )
        customs_open_btn = None
        customs_print_open_btn = None
        if customs_path is not None:
            customs_open_btn = box.addButton("Zoll-Original öffnen", QMessageBox.ButtonRole.ActionRole)
        if customs_print_path is not None:
            customs_print_open_btn = box.addButton("Zoll-A5 öffnen", QMessageBox.ButtonRole.ActionRole)
        additional_btn = box.addButton(
            "Neue Zollerklärung erstellen" if self._customs_only else "Neues Label erstellen",
            QMessageBox.ButtonRole.ActionRole,
        )
        cancel = box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is reprint_btn:
            self._start_archived_reprint(
                shipment,
                archive_path=archive_path,
                customs_path=customs_path,
                customs_print_path=customs_print_path,
            )
            return
        if open_btn is not None and clicked is open_btn and archive_path is not None:
            self._open_verified_archive(shipment, archive_path, "label")
            return
        if customs_open_btn is not None and clicked is customs_open_btn and customs_path is not None:
            self._open_verified_archive(shipment, customs_path, "customs")
            return
        if (
            customs_print_open_btn is not None
            and clicked is customs_print_open_btn
            and customs_print_path is not None
        ):
            self._open_verified_archive(shipment, customs_print_path, "customs_print")
            return
        if clicked is additional_btn:
            next_shipment = self._next_additional_shipment(shipment)
            prefix = (
                "Erzeuge neue Zollerklärung mit Referenz "
                if self._customs_only
                else "Erzeuge weiteres PLC-Label mit Referenz "
            )
            self._status.setText(f"{prefix}{next_shipment.reference} / {next_shipment.invoice_number}")
            self._start_send(next_shipment, "webservice")

    def _open_verified_archive(self, shipment: PlcShipmentDraft, path: Path, kind: str) -> None:
        def job() -> Path:
            repo = self._container.resolve(PlcShipmentRepository)
            scope = repo.scope(shipment.invoice_id, shipment.mode)
            return shipment_documents.original_for_print(repo.ledger, scope, path, kind).path

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._display_verified_archive)
        worker.signals.error.connect(self._on_archived_reprint_error)
        worker.start()

    def _display_verified_archive(self, path: Path) -> None:
        if self.isVisible():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _start_archived_reprint(
        self,
        shipment: PlcShipmentDraft,
        *,
        archive_path: Path | None,
        customs_path: Path | None,
        customs_print_path: Path | None,
    ) -> None:
        if self._archived_reprint_worker is not None:
            return
        customs_only = self._customs_only
        self._send_btn.setEnabled(False)
        self._status.setText("Archivierte PLC-Dokumente werden erneut eingereiht...")

        def job() -> _ArchivedReprintOutcome:
            repo = self._container.resolve(PlcShipmentRepository)
            scope = repo.scope(shipment.invoice_id, shipment.mode)
            label, customs = verified_pair(
                repo.ledger, scope, None if customs_only else archive_path, customs_path
            )
            required = customs if customs_only else label
            if required is None:
                raise ValueError("Archiviertes Original fehlt")
            label_job_id = repo.ledger.queue(
                label, lambda path: self._queue_webservice_label(path, shipment.reference), reprint=True
            ) if label else ""
            customs_job_id = repo.ledger.queue(
                customs, lambda path: self._queue_customs_document(path, shipment.reference), reprint=True
            ) if customs else ""
            return _ArchivedReprintOutcome(customs_only, label_job_id, customs_job_id)

        worker = BackgroundWorker(job)
        worker.signals.result.connect(self._on_archived_reprint_result)
        worker.signals.error.connect(self._on_archived_reprint_error)
        worker.signals.finished.connect(
            lambda current=worker: self._on_archived_reprint_finished(current)
        )
        self._archived_reprint_worker = worker
        self._update_send_button_state()
        worker.start()

    def _on_archived_reprint_result(self, payload: object) -> None:
        if not isinstance(payload, _ArchivedReprintOutcome):
            self._on_archived_reprint_error(RuntimeError("Ungültiges Nachdruckergebnis"))
            return
        if payload.customs_only:
            self._status.setText(
                f"Archivierte Zollerklärung eingereiht: {payload.customs_job_id[:8]}…"
            )
            self._show_success_overlay("Zollerklärung erneut eingereiht")
            return
        jobs = payload.label_job_id[:8] + "…"
        if payload.customs_job_id:
            jobs += " / " + payload.customs_job_id[:8] + "…"
        self._status.setText(f"Archivierter PLC-Nachdruck eingereiht: {jobs}")
        self._show_success_overlay("PLC-Dokumente erneut eingereiht")

    def _on_archived_reprint_error(self, exc: Exception) -> None:
        self._status.setText("PLC-Nachdruck fehlgeschlagen.")
        QMessageBox.warning(
            self,
            "PLC-Nachdruck",
            f"Nachdruck konnte nicht eingereiht werden:\n\n{exc}",
        )

    def _on_archived_reprint_finished(self, worker: BackgroundWorker) -> None:
        if self._archived_reprint_worker is worker:
            self._archived_reprint_worker = None
        self._update_send_button_state()

    def _next_additional_shipment(self, shipment: PlcShipmentDraft) -> PlcShipmentDraft:
        for index in range(2, 100):
            suffix = str(index)
            reference = self._append_reference_suffix(shipment.reference, suffix)
            invoice_number = self._append_reference_suffix(shipment.invoice_number, suffix)
            parcels = tuple(
                replace(parcel, reference=self._append_reference_suffix(parcel.reference or shipment.reference, suffix))
                for parcel in shipment.parcels
            )
            candidate = replace(
                shipment,
                reference=reference,
                invoice_number=invoice_number,
                parcels=parcels,
            )
            if self._label_archive.find(candidate) is None:
                return candidate
        raise RuntimeError("Kein freier PLC-Label-Suffix zwischen -2 und -99 gefunden.")

    @staticmethod
    def _append_reference_suffix(value: object, suffix: str) -> str:
        cleaned = clean_reference(value)

        base = cleaned.strip(" -")
        next_value = f"{base}-{suffix}" if base else suffix
        return clean_reference(next_value)

    def _queue_webservice_label(self, pdf_path: str | os.PathLike[str], reference: str) -> str:
        return queue_archived_plc_label(self._container, pdf_path, reference)

    def _queue_customs_document(self, pdf_path: str | os.PathLike[str], reference: str) -> str:
        return queue_archived_plc_customs(self._container, pdf_path, reference)

    @staticmethod
    def _load_products() -> list[dict[str, object]]:
        defaults = {
            "Paket Oesterreich": {"product_id": os.getenv("PLC_PRODUCT_ID_PAKET_OESTERREICH", "10")},
            "Premium Int. Outbound B2B": {"product_id": os.getenv("PLC_PRODUCT_ID_PREMIUM_INT_OUTBOUND_B2B", "45")},
            "Paket Plus Int. Outbound": {"product_id": os.getenv("PLC_PRODUCT_ID_PAKET_PLUS_INT_OUTBOUND", "70")},
        }
        raw = os.getenv("PLC_PRODUCTS_JSON")
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    for item in parsed:
                        if not isinstance(item, dict):
                            continue
                        label = str(item.get("label") or "").strip()
                        pid = str(item.get("product_id") or "").strip()
                        pakettyp = str(item.get("pakettyp") or "").strip() or "PC"
                        if label in defaults and pid:
                            defaults[label]["product_id"] = pid
                            defaults[label]["pakettyp"] = pakettyp
            except Exception:
                pass
        return [
            {
                "label": "Paket Oesterreich",
                "product_id": defaults["Paket Oesterreich"]["product_id"],
                "pakettyp": defaults["Paket Oesterreich"].get("pakettyp", "PC"),
                "regions": {"AT"},
            },
            {
                "label": "Premium Int. Outbound B2B",
                "product_id": defaults["Premium Int. Outbound B2B"]["product_id"],
                "pakettyp": defaults["Premium Int. Outbound B2B"].get("pakettyp", "PC"),
                "regions": {"EU"},
            },
            {
                "label": "Paket Plus Int. Outbound",
                "product_id": defaults["Paket Plus Int. Outbound"]["product_id"],
                "pakettyp": defaults["Paket Plus Int. Outbound"].get("pakettyp", "PC"),
                "regions": {"EU", "NON_EU"},
            },
        ]
