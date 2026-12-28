"""Provider-independent invoice collector dialog for the expense review module."""
from __future__ import annotations

from xw_office.ui.widgets.actions import ActionButton

from pathlib import Path
import calendar
from datetime import date, datetime
from html import escape
import ipaddress
import re
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from typing import TypeVar
from zoneinfo import ZoneInfo

from PySide6.QtCore import QDate, QSettings, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDateEdit,
    QFileDialog,
    QFrame,
    QScrollArea,
    QWidget,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QInputDialog,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from xw_office.core.app_paths import DEFAULT_INVOICE_TARGET, find_repo_root
from xw_office.core.onedrive_paths import portable_onedrive_path, resolve_account_path
from xw_office.core.worker import BackgroundWorker
from xw_office.services.invoice_collection.auth.secrets import KeyringSecretStore, SecretStore
from xw_office.services.invoice_collection.connectors.amazon_documents import AMAZON_XW_START_DATE
from xw_office.services.invoice_collection.connectors.manual_import import (
    ManualImportConnector,
    open_invoice_zip,
)
from xw_office.services.invoice_collection.connections import ConnectionRepository
from xw_office.services.invoice_collection.domain import (
    DateRange,
    DocumentCandidate,
    DocumentType,
    ProviderConnection,
    RouteSettings,
    TenantId,
)
from xw_office.services.invoice_collection.errors import (
    InvoiceCollectionError,
    InvoiceErrorCode,
)
from xw_office.services.invoice_collection.journal import CollectionRunSummary, InvoiceJournal
from xw_office.services.invoice_collection.bootstrap import build_connector_factories
from xw_office.services.invoice_collection.pipeline import DocumentPipeline
from xw_office.services.invoice_collection.ports import CancelToken
from xw_office.services.invoice_collection.registry import ProviderCatalog, RouteManifest
from xw_office.services.invoice_collection.security import ensure_invoice_collection_dirs
from xw_office.services.invoice_collection.service import InvoiceCollectionService, CollectionRun
from xw_office.services.invoice_collection.review import (
    InvoiceReviewService,
    ReviewResolutionResult,
)
from xw_office.services.invoice_collection.sinks.onedrive_local import OneDriveLocalSink


class InvoiceRunHistoryDialog(QDialog):
    """Show recent local runs and let the user reuse a prior billing period."""

    def __init__(self, journal: InvoiceJournal, parent: QDialog | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Laufverlauf")
        self.resize(760, 500)
        self._journal = journal
        self._runs = journal.list_recent_runs()
        self.selected_period: tuple[date, date] | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                "Ein unvollständiger Lauf wird beim Abruf fortgesetzt, wenn Zeitraum, "
                "Zielordner und aktive Verbindungen unverändert sind."
            )
        )
        self._runs_table = QTableWidget(len(self._runs), 4)
        self._runs_table.setHorizontalHeaderLabels(
            ["Lauf", "Status", "Rechnungszeitraum", "Zuletzt aktualisiert"]
        )
        self._runs_table.horizontalHeader().setStretchLastSection(True)
        for row, run in enumerate(self._runs):
            period_label = (
                f"{run.period_start.isoformat()} bis {run.period_end.isoformat()}"
                if run.period_start and run.period_end
                else "Nicht angegeben"
            )
            values = (
                run.run_id[:8],
                run.status,
                period_label,
                run.updated_at.astimezone().strftime("%Y-%m-%d %H:%M"),
            )
            for column, value in enumerate(values):
                self._runs_table.setItem(row, column, QTableWidgetItem(value))
        self._runs_table.currentCellChanged.connect(self._select_run)
        layout.addWidget(self._runs_table, stretch=1)
        self._routes_table = QTableWidget(0, 4)
        self._routes_table.setHorizontalHeaderLabels(
            ["Verbindung", "Route", "Status / Fehler", "Verarbeitet"]
        )
        self._routes_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._routes_table, stretch=1)
        actions = QHBoxLayout()
        self._use_period_button = ActionButton("Zeitraum abrufen", "refresh")
        self._use_period_button.setEnabled(False)
        self._use_period_button.clicked.connect(self._use_selected_period)
        actions.addWidget(self._use_period_button)
        close_button = ActionButton("Schließen", "close")
        close_button.clicked.connect(self.reject)
        actions.addWidget(close_button)
        layout.addLayout(actions)
        if self._runs:
            self._runs_table.setCurrentCell(0, 0)

    def _select_run(self, row: int, _column: int, *_previous: int) -> None:
        if not 0 <= row < len(self._runs):
            self._routes_table.setRowCount(0)
            self._use_period_button.setEnabled(False)
            return
        run = self._runs[row]
        routes = self._journal.list_route_statuses(run_id=run.run_id)
        self._routes_table.setRowCount(len(routes))
        for route_row, route in enumerate(routes):
            values = (
                route.connection_id[:8],
                route.route_key,
                ": ".join(value for value in (route.status, route.error_code) if value),
                str(route.completed_candidates),
            )
            for column, value in enumerate(values):
                self._routes_table.setItem(route_row, column, QTableWidgetItem(value))
        self._use_period_button.setEnabled(
            run.period_start is not None and run.period_end is not None
        )

    def _use_selected_period(self) -> None:
        row = self._runs_table.currentRow()
        if not 0 <= row < len(self._runs):
            return
        run: CollectionRunSummary = self._runs[row]
        if run.period_start is None or run.period_end is None:
            return
        self.selected_period = (run.period_start, run.period_end)
        self.accept()


class InvoiceCollectorDialog(QDialog):
    """Small first-slice dialog; provider-specific actions come from capabilities later."""

    def __init__(
        self,
        *,
        tenant_id: str,
        parent: object | None = None,
        connection_repository: ConnectionRepository | None = None,
        collection_service: InvoiceCollectionService | None = None,
        secret_store: SecretStore | None = None,
        graph_config_getter: Callable[[str], str | None] | None = None,
        invoice_journal: InvoiceJournal | None = None,
    ) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self.setWindowTitle("Rechnungen abrufen")
        self.resize(900, 560)
        self._settings = QSettings("XeisWorks", "XW Office")
        self._connection_repository = connection_repository or ConnectionRepository()
        self._secret_store = secret_store
        self._editing_connection: ProviderConnection | None = None
        self._saved_connections_by_id: dict[str, ProviderConnection] = {}
        self._collection_service = collection_service
        self._graph_config_getter = graph_config_getter
        self._invoice_journal = invoice_journal
        self._fetch_worker: BackgroundWorker | None = None
        self._mail_test_worker: BackgroundWorker | None = None
        self._manual_worker: BackgroundWorker | None = None
        self._review_worker: BackgroundWorker | None = None
        self._fetch_generation = 0
        self._retry_targets: set[tuple[str, str]] = set()
        self._pending_retry_targets: set[tuple[str, str]] | None = None
        self._folder = QLineEdit()
        self._folder.setReadOnly(True)
        self._folder.setAccessibleName("OneDrive-Zielordner")
        self._status = QLabel("Bitte einen OneDrive-Zielordner auswählen.")
        self._status.setWordWrap(True)
        self._tenant = QComboBox()
        self._tenant.addItem("XeisWorks", TenantId.XW.value)
        self._tenant.addItem("WüdaraMusi", TenantId.WUEDARA.value)
        index = self._tenant.findData(tenant_id)
        if index >= 0:
            self._tenant.setCurrentIndex(index)
        self._provider = QComboBox()
        self._route = QComboBox()
        self._account_alias = QLineEdit("default")
        self._account_alias.setAccessibleName("Kontoalias")
        self._mailbox = QLineEdit()
        self._mailbox_label = QLabel("Graph-Mailbox")
        self._mailbox.setPlaceholderText("Postfach für Lieferantenbelege")
        self._mailbox.setAccessibleName("Microsoft Graph Rechnungs-Postfach")
        self._mailbox_mode = QComboBox()
        self._mailbox_mode.addItem("Eigenes Postfach", "user")
        self._mailbox_mode.addItem("Freigegebenes Postfach (Mail.Read.Shared)", "shared")
        self._mailbox_mode.setAccessibleName("Typ des Rechnungs-Postfachs")
        self._mailbox_mode_label = QLabel("Postfachtyp")
        self._sender_domains = QLineEdit()
        self._sender_domains_label = QLabel("Bestätigte Absenderdomains")
        self._sender_domains.setPlaceholderText("Nur bestätigte Domains, kommasepariert")
        self._sender_domains.setAccessibleName("Bestätigte Rechnungs-Absenderdomains")
        self._sender_addresses = QLineEdit()
        self._sender_addresses_label = QLabel("Absenderadressen (optional)")
        self._sender_addresses.setPlaceholderText("Exakte Absenderadressen, kommasepariert")
        self._sender_addresses.setAccessibleName("Optionale exakte Rechnungs-Absenderadressen")
        now = datetime.now(ZoneInfo("Europe/Vienna")).date()
        month_start = now.replace(day=1)
        month_end = now.replace(day=calendar.monthrange(now.year, now.month)[1])
        self._period_start = _date_edit(month_start)
        self._period_end = _date_edit(month_end)
        self._document_type = QComboBox()
        self._document_type_label = QLabel("Dokumenttyp")
        for item in DocumentType:
            self._document_type.addItem(item.value, item)
        self._api_token_label = QLabel("API-Zugang")
        self._api_token = QLineEdit()
        self._api_token.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_token.setPlaceholderText("Nur lokal im Windows Credential Manager")
        self._api_token_label.setVisible(False)
        self._api_token.setVisible(False)
        self._amazon_guidance = QLabel(
            "Amazon-Pilot für XeisWorks: Rechnungen und Gutschriften ab 01.12.2026. "
            "OAuth-Zugang mit Business Purchase Reconciliation erforderlich. "
            "Digitale Bestellungen weiterhin als PDF/ZIP importieren."
        )
        self._amazon_guidance.setWordWrap(True)
        self._amazon_guidance.setVisible(False)
        self._table = QTableWidget(0, 6)
        self._table.verticalHeader().setDefaultSectionSize(28)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setFixedHeight(30)
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.setHorizontalHeaderLabels(
            ["Provider/Konto", "Route", "Mandant", "Datei", "Ergebnis", "Belegquellen"]
        )
        self._table.horizontalHeader().setStretchLastSection(False)
        for column, width in ((0, 155), (1, 105), (2, 95), (4, 120)):
            self._table.setColumnWidth(column, width)
        for column in (3, 5):
            self._table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self._load_catalog()
        self._provider.currentIndexChanged.connect(self._provider_changed)
        self._route.currentIndexChanged.connect(self._route_changed)
        self._provider_changed()
        self._build_ui()
        self._provider_changed()
        self._route_changed()
        self._load_saved_connections()
        if tenant_id == TenantId.XW.value:
            amazon_connection = next(
                (
                    connection for connection in self._saved_connections_by_id.values()
                    if connection.enabled and connection.provider_id == "amazon_business"
                    and connection.tenant_id == TenantId.XW
                    and any(route.enabled and route.route_key == "invoices_api"
                            for route in connection.route_settings)
                ),
                None,
            )
            if amazon_connection is not None:
                self._saved_connections.setCurrentIndex(
                    self._saved_connections.findData(str(amazon_connection.connection_id))
                )
            else:
                self._provider.setCurrentIndex(self._provider.findData("amazon_business"))
            self._period_start.setDate(QDate(
                AMAZON_XW_START_DATE.year, AMAZON_XW_START_DATE.month, AMAZON_XW_START_DATE.day,
            ))
            self._period_end.setDate(QDate(now.year, now.month, now.day))
        saved = str(self._settings.value("invoice_collection/target_folder") or "").strip()
        self._set_folder(saved or DEFAULT_INVOICE_TARGET)

    def _load_catalog(self) -> None:
        path = (
            find_repo_root()
            / "markdowns"
            / "rechnungsautomat_ausgabenpruefung_2026-11"
            / "PROVIDER_REGISTRY.yaml"
        )
        try:
            catalog = ProviderCatalog.from_yaml(path)
        except Exception as exc:  # noqa: BLE001 - surface safe setup error in the dialog
            self._status.setText(f"Provider-Registry konnte nicht geladen werden: {exc}")
            return
        for provider in catalog.providers:
            self._provider.addItem(provider.label, provider.provider_id)
        self._catalog = catalog

    def _provider_changed(self) -> None:
        self._route.clear()
        catalog = getattr(self, "_catalog", None)
        if catalog is None:
            self._update_provider_portals(())
            return
        provider_id = str(self._provider.currentData() or "")
        provider = next(
            (item for item in catalog.providers if item.provider_id == provider_id), None
        )
        if provider is None:
            self._update_provider_portals(())
            return
        self._update_provider_portals(provider.portal_hosts)
        if provider_id == "amazon_business" and self._selected_document_type() is DocumentType.FEE_INVOICE:
            self._document_type.setCurrentIndex(self._document_type.findData(DocumentType.EXPENSE_INVOICE))
        for route in provider.routes:
            label = (
                "Amazon API – Pilot: Rechnungen und Gutschriften"
                if route.auth == "amazon_business_api" and route.can_collect
                else f"{route.route_key} ({route.method}, {route.maturity})"
            )
            self._route.addItem(
                label, route
            )
        self._route_changed()

    def _route_changed(self, *_args: object) -> None:
        route = self._route.currentData()
        capabilities = route.capabilities if route is not None else None
        mail_test_button = getattr(self, "_mail_test_button", None)
        if mail_test_button is not None:
            mail_test_button.setEnabled(
                capabilities is not None
                and capabilities.mailbox_probe
                and not (
                    self._mail_test_worker is not None
                    and self._mail_test_worker.isRunning()
                )
            )
        self._api_token.clear()
        visible = capabilities is not None and capabilities.protected_credential
        self._api_token_label.setVisible(visible)
        self._api_token.setVisible(visible)
        amazon_api = bool(route and route.auth == "amazon_business_api")
        self._amazon_guidance.setVisible(amazon_api)
        self._document_type_label.setText("Import-Belegart" if amazon_api else "Dokumenttyp")
        self._mailbox.setVisible(bool(capabilities and capabilities.mailbox_probe))
        self._mailbox_mode.setVisible(bool(capabilities and capabilities.mailbox_probe))
        self._sender_domains.setVisible(bool(capabilities and capabilities.mailbox_probe))
        self._sender_addresses.setVisible(bool(capabilities and capabilities.mailbox_probe))
        self._mailbox_label.setVisible(bool(capabilities and capabilities.mailbox_probe))
        self._mailbox_mode_label.setVisible(bool(capabilities and capabilities.mailbox_probe))
        self._sender_domains_label.setVisible(bool(capabilities and capabilities.mailbox_probe))
        self._sender_addresses_label.setVisible(bool(capabilities and capabilities.mailbox_probe))
        scope = route.required_scope if route is not None else None
        self._api_token_label.setText(
            f"API-Zugang ({scope})" if scope else "API-Zugang"
        )
        existing_setting = next(
            (
                setting
                for setting in (
                    self._editing_connection.route_settings
                    if self._editing_connection is not None
                    else ()
                )
                if route is not None and setting.route_key == route.route_key
            ),
            None,
        )
        self._api_token.setPlaceholderText(
            "Zugang hinterlegt; leer lassen zum Beibehalten"
            if existing_setting is not None and existing_setting.secret_ref
            else (
                f"Credential mit {scope} lokal hinterlegen"
                if scope
                else "Route-spezifisches Credential lokal hinterlegen"
            )
        )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self._folder, stretch=1)
        choose = ActionButton("Ordner wählen", "file")
        choose.clicked.connect(self._choose_folder)
        folder_row.addWidget(choose)
        open_folder = ActionButton("Ordner", "external")
        open_folder.clicked.connect(self._open_folder)
        folder_row.addWidget(open_folder)
        self._review_folder_button = ActionButton("Prüfablage", "external")
        self._review_folder_button.clicked.connect(self._open_review_folder)
        folder_row.addWidget(self._review_folder_button)
        self._resolve_review_button = ActionButton("Beleg zuordnen", "file")
        self._resolve_review_button.clicked.connect(self._resolve_review_file)
        folder_row.addWidget(self._resolve_review_button)
        root.addLayout(folder_row)
        form = QFormLayout()
        self._saved_connections = QComboBox()
        self._saved_connections.currentIndexChanged.connect(self._saved_connection_changed)
        form.addRow("Gespeicherte Verbindung", self._saved_connections)
        form.addRow("Mandant", self._tenant)
        form.addRow("Rechnungsdatum von", self._period_start)
        form.addRow("Rechnungsdatum bis", self._period_end)
        form.addRow("Provider", self._provider)
        form.addRow("Abrufroute", self._route)
        form.addRow("Kontoalias", self._account_alias)
        form.addRow(self._mailbox_label, self._mailbox)
        form.addRow(self._mailbox_mode_label, self._mailbox_mode)
        form.addRow(self._sender_domains_label, self._sender_domains)
        form.addRow(self._sender_addresses_label, self._sender_addresses)
        form.addRow(self._document_type_label, self._document_type)
        form.addRow(self._api_token_label, self._api_token)
        form.addRow(self._amazon_guidance)
        form_widget = QWidget()
        form_widget.setLayout(form)
        form_scroll = QScrollArea()
        form_scroll.setWidgetResizable(True)
        form_scroll.setFrameShape(QFrame.Shape.NoFrame)
        form_scroll.setMinimumHeight(150)
        form_scroll.setMaximumHeight(360)
        form_scroll.setWidget(form_widget)
        root.addWidget(form_scroll, stretch=2)
        actions = QHBoxLayout()
        connection_actions = QHBoxLayout()
        manual_actions = QHBoxLayout()
        self._portal_menu = QMenu(self)
        self._portal_button = ActionButton("Portal", "external")
        self._portal_button.setMenu(self._portal_menu)
        self._portal_button.setEnabled(False)
        connection_actions.addWidget(self._portal_button)
        self._fetch_button = ActionButton("Alle abrufen", "refresh")
        self._fetch_button.clicked.connect(self._fetch_active)
        actions.addWidget(self._fetch_button)
        self._history_button = ActionButton("Laufverlauf", "chart")
        self._history_button.clicked.connect(self._show_run_history)
        actions.addWidget(self._history_button)
        self._retry_button = ActionButton("Fehler erneut abrufen", "refresh")
        self._retry_button.setEnabled(False)
        self._retry_button.clicked.connect(self._retry_failed_routes)
        actions.addWidget(self._retry_button)
        self._cancel_button = ActionButton("Abruf abbrechen", "stop")
        self._cancel_button.setEnabled(False)
        self._cancel_button.clicked.connect(self._cancel_fetch)
        actions.addWidget(self._cancel_button)
        save = ActionButton("Verbindung speichern", "save")
        save.clicked.connect(self._save_connection)
        connection_actions.addWidget(save)
        self._connection_toggle_button = ActionButton("Verbindung deaktivieren", "check")
        self._connection_toggle_button.setEnabled(False)
        self._connection_toggle_button.clicked.connect(self._toggle_saved_connection)
        connection_actions.addWidget(self._connection_toggle_button)
        self._mail_test_button = ActionButton("Mailbox testen", "mail")
        self._mail_test_button.clicked.connect(self._test_mailbox_access)
        connection_actions.addWidget(self._mail_test_button)
        self._manual_button = ActionButton("PDF / ZIP importieren", "draft")
        self._manual_button.setToolTip(
            "Einzelne Beleg-PDFs oder einen ZIP-Export mit Rechnungs-PDFs auswählen."
        )
        self._manual_button.clicked.connect(self._manual_import)
        manual_actions.addWidget(self._manual_button)
        self._manual_cancel_button = ActionButton("Import abbrechen", "stop")
        self._manual_cancel_button.setEnabled(False)
        self._manual_cancel_button.clicked.connect(self._cancel_manual_import)
        manual_actions.addWidget(self._manual_cancel_button)
        actions.addStretch()
        connection_actions.addStretch()
        manual_actions.addStretch()
        root.addLayout(connection_actions)
        root.addLayout(actions)
        root.addLayout(manual_actions)
        root.addWidget(self._status)
        root.addWidget(self._table, stretch=1)
        close = ActionButton("Schließen", "close")
        close.clicked.connect(self.reject)
        root.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def _update_provider_portals(self, hosts: tuple[str, ...]) -> None:
        menu = getattr(self, "_portal_menu", None)
        button = getattr(self, "_portal_button", None)
        if menu is None or button is None:
            return
        menu.clear()
        for host in hosts:
            action = menu.addAction(host)
            action.triggered.connect(
                lambda _checked=False, current_host=host: self._open_provider_portal(
                    current_host
                )
            )
        button.setEnabled(bool(hosts))

    def _open_provider_portal(self, host: str) -> None:
        url = _provider_portal_url(host)
        if url is None:
            self._status.setText("Das Provider-Portalziel ist ungültig und wurde nicht geöffnet.")
            return
        if not QDesktopServices.openUrl(url):
            self._status.setText("Das Provider-Portal konnte nicht geöffnet werden.")
            return
        self._status.setText(
            "Provider-Website geöffnet. Anmeldung und Belegdownload bleiben manuell; "
            "der OneDrive-Cloudstatus wird dadurch nicht bestätigt."
        )

    def _choose_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "OneDrive-Business-Ordner auswählen", self._folder.text()
        )
        if selected:
            self._set_folder(Path(selected))

    def _open_folder(self) -> None:
        target = self._available_target_folder()
        if target is None:
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve()))):
            self._status.setText("Der Zielordner konnte nicht geöffnet werden.")
            return
        self._status.setText(
            "OneDrive-Ordner geöffnet. Der Cloud-Syncstatus wird dadurch nicht bestätigt."
        )

    def _open_review_folder(self) -> None:
        review_folder = self._selected_review_folder()
        if review_folder is None:
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(review_folder))):
            self._status.setText("Die Prüfablage konnte nicht geöffnet werden.")
            return
        self._status.setText(
            "Prüfablage geöffnet. Datum und Belegart müssen manuell geprüft werden; "
            "der Cloud-Syncstatus wird dadurch nicht bestätigt."
        )

    def _selected_review_folder(self) -> Path | None:
        target_root = self._available_target_folder()
        if target_root is None:
            return None
        tenant_id = str(self._tenant.currentData() or "")
        if tenant_id not in {tenant.value for tenant in TenantId}:
            self._status.setText("Der ausgewählte Mandant ist ungültig.")
            return None
        root = target_root.resolve(strict=False)
        review_folder = (root / tenant_id / "_needs_review").resolve(strict=False)
        try:
            review_folder.relative_to(root)
        except ValueError:
            self._status.setText("Die Prüfablage liegt außerhalb des Zielordners.")
            return None
        if not review_folder.is_dir():
            self._status.setText("Für diesen Mandanten ist noch keine Prüfablage vorhanden.")
            return None
        return review_folder

    def _resolve_review_file(self) -> None:
        if self._review_worker is not None and self._review_worker.isRunning():
            return
        review_folder = self._selected_review_folder()
        if review_folder is None:
            return
        selected, _filter = QFileDialog.getOpenFileName(
            self, "Prüfbeleg auswählen", str(review_folder), "PDF-Dateien (*.pdf)"
        )
        if not selected:
            return
        source_path = Path(selected).expanduser().resolve(strict=False)
        try:
            relative_path = source_path.relative_to(Path(self._folder.text()).expanduser().resolve())
        except ValueError:
            self._status.setText("Der ausgewählte Beleg liegt außerhalb des Zielordners.")
            return
        journal = self._journal_for_review()
        tenant_id = str(self._tenant.currentData())
        review_document = journal.review_document_by_path(
            tenant_id=tenant_id,
            sink_id=OneDriveLocalSink.sink_id,
            relative_path=relative_path,
        )
        if review_document is None:
            self._status.setText(
                "Der ausgewählte PDF-Pfad gehört nicht zu einem offenen Journaleintrag."
            )
            return
        date_text, accepted = QInputDialog.getText(
            self,
            "Rechnungsdatum bestätigen",
            "Geprüftes Rechnungsdatum im Format JJJJ-MM-TT:",
        )
        if not accepted:
            return
        try:
            normalized_date = date_text.strip()
            invoice_date = date.fromisoformat(normalized_date)
            if invoice_date.isoformat() != normalized_date:
                raise ValueError("date must use the displayed ISO format")
        except ValueError:
            self._status.setText("Das Rechnungsdatum muss im Format JJJJ-MM-TT vorliegen.")
            return
        choices = [item.value for item in DocumentType if item is not DocumentType.UNKNOWN]
        type_text, accepted = QInputDialog.getItem(
            self,
            "Belegart bestätigen",
            "Geprüfte Belegart:",
            ["Belegart auswählen …", *choices],
            0,
            False,
        )
        if not accepted:
            return
        if type_text not in choices:
            self._status.setText("Bitte eine konkrete Belegart auswählen.")
            return
        document_type = DocumentType(type_text)
        target_root = Path(self._folder.text()).expanduser()
        worker: BackgroundWorker

        def resolve() -> ReviewResolutionResult:
            return _run_collector_operation_safely(
                lambda: InvoiceReviewService(
                    journal=journal,
                    sink=OneDriveLocalSink(target_root),
                ).resolve(
                    document=review_document,
                    document_date=invoice_date,
                    document_type=document_type,
                )
            )

        worker = BackgroundWorker(resolve)
        self._review_worker = worker
        worker.signals.result.connect(self._on_review_result)
        worker.signals.error.connect(self._on_review_error)
        worker.signals.finished.connect(
            lambda current=worker: self._on_review_finished(current)
        )
        self._resolve_review_button.setEnabled(False)
        self._fetch_button.setEnabled(False)
        self._manual_button.setEnabled(False)
        self._status.setText("PDF wird geprüft und in den Monatsordner verschoben …")
        worker.start()

    def _journal_for_review(self) -> InvoiceJournal:
        if self._invoice_journal is not None:
            return self._invoice_journal
        if self._collection_service is not None:
            service_journal = getattr(self._collection_service, "journal", None)
            if isinstance(service_journal, InvoiceJournal):
                return service_journal
        self._invoice_journal = InvoiceJournal()
        return self._invoice_journal

    def _build_collection_service(
        self, progress: Callable[[int, str], None] | None = None,
    ) -> InvoiceCollectionService:
        journal = self._journal_for_review()
        target_root = Path(self._folder.text())
        return InvoiceCollectionService(
            connections=self._connection_repository,
            factories=build_connector_factories(
                secret_store_factory=self._secret_store_for_ui,
                graph_config_getter=self._graph_config_getter,
                amazon_config_getter=self._graph_config_getter,
                amazon_progress=progress,
                amazon_journal=journal,
                amazon_target_root=target_root,
            ),
            target_root=target_root,
            journal=journal,
            catalog=getattr(self, "_catalog", None),
        )

    def _on_review_result(self, result: object) -> None:
        if not isinstance(result, ReviewResolutionResult):
            self._status.setText("Review-Auflösung lieferte ein ungültiges Ergebnis.")
            return
        document = result.document
        self._append_collection_result(
            provider_id=document.provider_id,
            account_alias=document.account_alias,
            route_key=document.route_key,
            tenant_id=document.tenant_id,
            display_name=result.resolved_path.name,
            outcome=f"REVIEW_RESOLVED; {result.sync_status.value}",
        )
        self._status.setText(
            "Review-Beleg zugeordnet und nach Rechnungsdatum abgelegt. "
            f"{result.sync_status.value}; "
            + (
                "Prüfkopie entfernt."
                if result.review_copy_removed
                else "Alte Prüfkopie konnte nicht entfernt werden; bitte manuell prüfen."
            )
        )

    def _on_review_error(self, error: Exception) -> None:
        safe_error = _safe_collector_error(error)
        self._status.setText(
            f"Review-Beleg konnte nicht zugeordnet werden ({safe_error.code.value}): "
            f"{safe_error}"
        )

    def _on_review_finished(self, worker: BackgroundWorker) -> None:
        if self._review_worker is worker:
            self._review_worker = None
        self._resolve_review_button.setEnabled(True)
        if self._fetch_worker is None and self._manual_worker is None:
            self._fetch_button.setEnabled(True)
            self._manual_button.setEnabled(True)

    def _load_saved_connections(self, *, select_id: str | None = None) -> None:
        connections, _issues = self._connection_repository.list_all_with_issues()
        self._saved_connections.blockSignals(True)
        self._saved_connections.clear()
        self._saved_connections.addItem("Neue Verbindung", "")
        self._saved_connections_by_id = {}
        for connection in connections:
            connection_id = str(connection.connection_id)
            state = "aktiv" if connection.enabled else "deaktiviert"
            label = (
                f"{connection.provider_id} / {connection.account_alias} "
                f"({connection.tenant_id.value}, {state})"
            )
            self._saved_connections.addItem(label, connection_id)
            self._saved_connections_by_id[connection_id] = connection
        index = self._saved_connections.findData(select_id or "")
        self._saved_connections.setCurrentIndex(max(index, 0))
        self._saved_connections.blockSignals(False)
        self._saved_connection_changed(self._saved_connections.currentIndex())

    def _saved_connection_changed(self, index: int) -> None:
        connection_id = str(self._saved_connections.itemData(index) or "")
        self._editing_connection = self._saved_connections_by_id.get(connection_id)
        if self._editing_connection is None:
            self._provider.setEnabled(True)
            self._tenant.setEnabled(True)
            self._account_alias.setText("default")
            self._mailbox.clear()
            self._mailbox_mode.setCurrentIndex(self._mailbox_mode.findData("user"))
            self._sender_domains.clear()
            self._sender_addresses.clear()
            self._api_token.clear()
            self._connection_toggle_button.setEnabled(False)
            self._route_changed()
            return

        connection = self._editing_connection
        self._provider.setEnabled(False)
        self._tenant.setEnabled(False)
        self._provider.setCurrentIndex(self._provider.findData(connection.provider_id))
        self._tenant.setCurrentIndex(self._tenant.findData(connection.tenant_id.value))
        self._account_alias.setText(connection.account_alias)
        route_settings = connection.route_settings[0] if connection.route_settings else None
        if route_settings is not None:
            route_index = next(
                (
                    i for i in range(self._route.count())
                    if (route := self._route.itemData(i)) is not None
                    and route.route_key == route_settings.route_key
                ),
                -1,
            )
            if route_index >= 0:
                self._route.setCurrentIndex(route_index)
            options = route_settings.options
            self._mailbox.setText(options.get("mailbox", ""))
            mailbox_mode = options.get("mailbox_mode", "user")
            self._mailbox_mode.setCurrentIndex(self._mailbox_mode.findData(mailbox_mode))
            self._sender_domains.setText(options.get("sender_domains", ""))
            self._sender_addresses.setText(options.get("sender_addresses", ""))
            type_index = next(
                (
                    i for i in range(self._document_type.count())
                    if (document_type := self._document_type.itemData(i)) is not None
                    and str(getattr(document_type, "value", document_type))
                    == options.get("document_type")
                ),
                -1,
            )
            if type_index >= 0:
                self._document_type.setCurrentIndex(type_index)
        self._route_changed()
        self._connection_toggle_button.setText(
            "Verbindung deaktivieren" if connection.enabled else "Verbindung aktivieren"
        )
        self._connection_toggle_button.setEnabled(True)

    def _toggle_saved_connection(self) -> None:
        connection = self._editing_connection
        if connection is None:
            return
        enabled = not connection.enabled
        if enabled:
            catalog = getattr(self, "_catalog", None)
            if catalog is None:
                self._status.setText(
                    "Die Verbindung kann erst aktiviert werden, wenn alle aktiven Routen live verifiziert sind."
                )
                return
            for settings in connection.route_settings:
                if not settings.enabled:
                    continue
                route = catalog.route(connection.provider_id, settings.route_key)
                if route is None or not route.can_collect:
                    self._status.setText(
                        "Die Verbindung kann erst aktiviert werden, wenn alle aktiven Routen live verifiziert sind."
                    )
                    return
                if route.auth == "amazon_business_api" and connection.tenant_id != TenantId.XW:
                    self._status.setText("Der Amazon-API-Zugang ist für XeisWorks vorgesehen.")
                    return
                if route.capabilities.protected_credential:
                    try:
                        if not settings.secret_ref:
                            raise ValueError("missing secret reference")
                        self._secret_store_for_ui().get(settings.secret_ref)
                    except Exception:  # noqa: BLE001 - never expose keyring/provider details
                        self._status.setText(
                            "Für diese API-Route fehlt ein Zugang im geschützten lokalen Speicher."
                        )
                        return
        if self._connection_repository.set_enabled(connection.connection_id, enabled):
            self._load_saved_connections(select_id=str(connection.connection_id))
            self._status.setText(
                "Verbindung aktiviert." if enabled else "Verbindung deaktiviert."
            )

    def _set_folder(self, path: Path | str) -> None:
        value = str(path)
        setting = portable_onedrive_path(value) or value
        try:
            target = Path(resolve_account_path(setting))
        except ValueError as exc:
            self._folder.clear()
            self._folder.setPlaceholderText(setting)
            self._status.setText(str(exc))
            return
        self._folder.setPlaceholderText("")
        self._folder.setText(str(target))
        self._folder.setToolTip(setting)
        self._settings.setValue("invoice_collection/target_folder", setting)
        if self._available_target_folder() is not None:
            self._status.setText("OneDrive-Ordner ausgewählt; Cloudstatus wird erst remote bestätigt.")

    def _available_target_folder(self) -> Path | None:
        value = self._folder.text().strip()
        if value:
            target = Path(value)
            if target.is_absolute() and target.is_dir():
                return target
            self._status.setText("Der ausgewählte Zielordner ist nicht verfügbar.")
        elif not self._folder.placeholderText():
            self._status.setText("Bitte zuerst einen Zielordner auswählen.")
        return None

    def _fetch_active(self) -> None:
        if self._fetch_worker is not None and self._fetch_worker.isRunning():
            return
        route_targets = self._pending_retry_targets
        self._pending_retry_targets = None
        if self._review_worker is not None and self._review_worker.isRunning():
            return
        if self._manual_worker is not None and self._manual_worker.isRunning():
            return
        if self._available_target_folder() is None:
            return
        connections, invalid_records = self._connection_repository.list_enabled_with_issues()
        if route_targets is not None:
            active_routes = {
                (str(connection.connection_id), route.route_key)
                for connection in connections
                for route in connection.route_settings
                if route.enabled
            }
            route_targets.intersection_update(active_routes)
            if not route_targets:
                self._retry_targets.clear()
                self._retry_button.setEnabled(False)
                self._status.setText(
                    "Die fehlgeschlagenen Routen sind nicht mehr aktiv. "
                    "Bitte Verbindungen prüfen und erneut abrufen."
                )
                return
        if not connections and not invalid_records:
            self._status.setText(
                "Keine aktiven Provider-Verbindungen eingerichtet. "
                "Für Amazon Business den API-Pilot speichern oder „PDF / ZIP importieren“ nutzen."
            )
            return
        if not any(route.enabled for connection in connections for route in connection.route_settings) and not invalid_records:
            self._status.setText(
                "Keine aktivierte Abrufroute eingerichtet. Nicht live verifizierte Routen "
                "bleiben gesperrt; Belege können manuell hinzugefügt werden."
            )
            return
        worker: BackgroundWorker
        service = self._collection_service
        if service is None:
            service = self._build_collection_service(
                lambda percent, message: worker.signals.progress.emit(percent, message)
            )
        self._fetch_generation += 1
        generation = self._fetch_generation
        self._fetch_button.setEnabled(False)
        self._retry_button.setEnabled(False)
        self._manual_button.setEnabled(False)
        self._cancel_button.setEnabled(True)
        if route_targets is not None:
            self._status.setText(
                f"{len(route_targets)} fehlgeschlagene Route(n) werden erneut geprüft …"
            )
        else:
            self._status.setText(
                f"{len(connections)} aktive Verbindung(en), "
                f"{len(invalid_records)} fehlerhafte Konfiguration(en) werden geprüft …"
            )
        try:
            period = self._selected_period()
        except ValueError:
            self._fetch_button.setEnabled(True)
            self._retry_button.setEnabled(bool(self._retry_targets))
            self._manual_button.setEnabled(True)
            self._cancel_button.setEnabled(False)
            self._status.setText("Das Enddatum muss am oder nach dem Startdatum liegen.")
            return
        # The closure is evaluated only after the worker has started, so the
        # worker itself can serve as the cooperative CancelToken.
        worker = BackgroundWorker(
            lambda: _collect_active_safely(
                service,
                cancel=worker,
                period=period,
                route_targets=route_targets,
            )
        )
        self._fetch_worker = worker
        worker.signals.progress.connect(
            lambda _percent, message: self._on_fetch_progress(generation, message)
        )
        worker.signals.result.connect(
            lambda result, token=generation: self._on_collection_finished(token, result)
        )
        worker.signals.error.connect(
            lambda error, token=generation: self._on_collection_error(token, error)
        )
        worker.signals.finished.connect(
            lambda token=generation, current=worker: self._on_fetch_finished(token, current)
        )
        worker.start()

    def _retry_failed_routes(self) -> None:
        if not self._retry_targets:
            return
        self._pending_retry_targets = set(self._retry_targets)
        self._retry_button.setEnabled(False)
        self._fetch_active()

    def _show_run_history(self) -> None:
        history = InvoiceRunHistoryDialog(self._journal_for_review(), self)
        if history.exec() != QDialog.DialogCode.Accepted or history.selected_period is None:
            return
        start, end = history.selected_period
        self._period_start.setDate(QDate(start.year, start.month, start.day))
        self._period_end.setDate(QDate(end.year, end.month, end.day))
        self._fetch_active()

    def _test_mailbox_access(self) -> None:
        route = self._route.currentData()
        mailbox = self._mailbox.text().strip()
        domains = _parse_sender_domains(self._sender_domains.text())
        addresses = _parse_sender_addresses(self._sender_addresses.text())
        if route is None or not route.capabilities.mailbox_probe:
            self._status.setText("Bitte zuerst eine Mailroute auswählen.")
            return
        if not _looks_like_mailbox(mailbox) or addresses is None:
            self._status.setText(
                "Bitte ein gültiges Rechnungs-Postfach eintragen."
            )
            return
        if self._mail_test_worker is not None and self._mail_test_worker.isRunning():
            return
        options = {
            "connector": str(route.connector),
            "mailbox": mailbox,
            "mailbox_mode": str(self._mailbox_mode.currentData() or "user"),
            "sender_domains": ",".join(sorted(domains)),
            "sender_addresses": ",".join(sorted(addresses)),
            "document_type": self._selected_document_type().value,
        }
        connection = ProviderConnection.create(
            provider_id=str(self._provider.currentData()),
            tenant_id=TenantId(str(self._tenant.currentData())),
            account_alias=self._account_alias.text().strip() or "mailbox-test",
            route_settings=(RouteSettings(route_key=route.route_key, options=options),),
        )
        factories = build_connector_factories(
            graph_config_getter=self._graph_config_getter,
            allow_empty_sender_domains_for_probe=True,
        )
        try:
            connector = factories.create(str(route.connector), connection, connection.route_settings[0])
        except Exception as exc:  # noqa: BLE001 - show safe configuration failure
            self._status.setText(f"Mailbox-Test nicht vorbereitet: {type(exc).__name__}")
            return
        self._mail_test_button.setEnabled(False)
        self._status.setText(
            "Microsoft-Anmeldung wird geöffnet. Nach Zustimmung prüfe ich nur den Mailboxzugriff."
        )

        def probe() -> bool:
            try:
                probe_method = getattr(connector, "probe", None)
                if not callable(probe_method):
                    raise RuntimeError("Mailbox-Probe wird vom Connector nicht unterstützt")
                probe_method()
                return True
            except Exception as exc:  # noqa: BLE001 - keep provider details out of worker logs
                raise _safe_collector_error(exc) from None
            finally:
                close_method = getattr(connector, "close", None)
                if callable(close_method):
                    try:
                        close_method()
                    except Exception as exc:  # noqa: BLE001 - cleanup errors can contain URLs
                        raise _safe_collector_error(exc) from None

        worker = BackgroundWorker(probe)
        self._mail_test_worker = worker
        worker.signals.result.connect(self._on_mail_test_result)
        worker.signals.error.connect(self._on_mail_test_error)
        worker.signals.finished.connect(lambda current=worker: self._on_mail_test_finished(current))
        worker.start()

    def _on_mail_test_result(self, result: object) -> None:
        if result is True:
            self._status.setText(
                "Mailboxzugriff bestätigt. Für Speichern und Rechnungsabruf musst du zusätzlich "
                "mindestens eine bestätigte Anbieter-Absenderdomain eintragen. Dieser Probe "
                "markiert keine Rechnungsroute als verified."
            )

    def _on_mail_test_error(self, error: Exception) -> None:
        safe_error = _safe_collector_error(error)
        if safe_error.code is InvoiceErrorCode.CONFIGURATION_ERROR:
            self._status.setText(
                "Mailbox-Test nicht eingerichtet. Prüfe die optionale MSAL-/DPAPI-Laufzeit "
                "und das Paket xw-office[invoice-collection]."
            )
        else:
            self._status.setText(
                f"Mailbox-Test fehlgeschlagen ({safe_error.code.value}): {safe_error}"
            )

    def _on_mail_test_finished(self, worker: BackgroundWorker) -> None:
        if self._mail_test_worker is worker:
            self._mail_test_worker = None
        self._route_changed()

    def _cancel_fetch(self) -> None:
        worker = self._fetch_worker
        if worker is not None and worker.isRunning():
            self._fetch_generation += 1
            worker.cancel()
            self._status.setText("Abruf wird abgebrochen …")
            self._cancel_button.setEnabled(False)

    def _selected_period(self) -> DateRange:
        start = date.fromisoformat(self._period_start.date().toString("yyyy-MM-dd"))
        end = date.fromisoformat(self._period_end.date().toString("yyyy-MM-dd"))
        return DateRange(start=start, end=end)

    def _selected_document_type(self) -> DocumentType:
        value = self._document_type.currentData()
        if isinstance(value, DocumentType):
            return value
        return DocumentType(str(value))

    def _secret_store_for_ui(self) -> SecretStore:
        if self._secret_store is None:
            self._secret_store = KeyringSecretStore()
        return self._secret_store

    def _on_fetch_progress(self, generation: int, message: str) -> None:
        if generation == self._fetch_generation and self._fetch_worker is not None:
            if not self._fetch_worker.cancelled:
                self._status.setText(message)

    def _on_collection_finished(self, generation: int, result: object) -> None:
        if generation != self._fetch_generation:
            return
        if not isinstance(result, CollectionRun):
            self._status.setText("Abruf lieferte ein ungültiges Ergebnis.")
            return
        self._retry_targets = {
            (item.connection_id, item.route_key)
            for item in result.summary.items
            if item.connection_id
            and item.route_key
            and _is_retryable_collection_error(item.error)
        }
        self._retry_targets.update(
            (issue.connection_id, issue.route_key)
            for issue in result.issues
            if issue.route_key != "connection_configuration"
            and _is_retryable_collection_error(issue.message)
        )
        self._retry_button.setEnabled(bool(self._retry_targets))
        issue_count = len(result.issues)
        error_count = result.summary.error_count
        successful_count = result.summary.new_count + result.summary.existing_count
        self._table.setRowCount(0)
        for item in result.summary.items:
            if item.error:
                outcome = (
                    "Außerhalb des gewählten Zeitraums"
                    if item.error.startswith("OUT_OF_PERIOD:")
                    else item.error
                )
            elif item.review_reason:
                outcome = f"NEEDS_REVIEW: {item.review_reason}"
            elif item.outcome is not None:
                outcome = item.outcome.value
            else:
                outcome = "Keine passenden Dokumente"
            self._append_collection_result(
                provider_id=item.provider_id,
                account_alias=item.account_alias,
                route_key=item.route_key,
                tenant_id=item.tenant_id,
                display_name=item.display_name,
                outcome=outcome,
                provenance=item.provenance,
            )
        for issue in result.issues:
            self._append_collection_result(
                provider_id=issue.provider_id,
                account_alias=issue.account_alias,
                route_key=issue.route_key,
                tenant_id=issue.tenant_id,
                display_name=None,
                outcome=issue.message,
                provenance=(),
            )
        if successful_count == 0 and (issue_count or error_count):
            errors = [
                item.error for item in result.summary.items
                if item.error and not item.error.startswith("OUT_OF_PERIOD:")
            ] + [issue.message for issue in result.issues]
            self._status.setText(
                f"Kein Dokument verarbeitet. {issue_count + error_count} Fehler. "
                + (errors[0] if len(errors) == 1 else "Details stehen in der Ergebnistabelle.")
            )
            return
        if successful_count == 0:
            prefix = "Lauf fortgesetzt" if result.resumed else "Abruf abgeschlossen"
            out_of_period = result.summary.out_of_period_count
            filtered = f" {out_of_period} Dokument(e) lagen außerhalb des Zeitraums." if out_of_period else ""
            self._status.setText(
                f"{prefix}; keine passenden Dokumente gefunden.{filtered}"
            )
            return
        prefix = "Lauf fortgesetzt" if result.resumed else "Abruf beendet"
        self._status.setText(
            f"{prefix}: {result.summary.new_count} neu, "
            f"{result.summary.existing_count} bereits vorhanden, "
            f"{result.summary.review_count} zur Prüfung, "
            f"{result.summary.out_of_period_count} außerhalb Zeitraum, "
            f"{issue_count + error_count} Fehler. "
            "Lokal gespeicherte Dateien bleiben SYNC_PENDING."
        )

    def _append_collection_result(
        self,
        *,
        provider_id: str | None,
        account_alias: str | None,
        route_key: str | None,
        tenant_id: str | None,
        display_name: str | None,
        outcome: str,
        provenance: tuple[str, ...] = (),
    ) -> None:
        row = self._table.rowCount()
        self._table.insertRow(row)
        provider_account = provider_id or "—"
        if account_alias:
            provider_account = f"{provider_account} / {account_alias}"
        values = [
            provider_account,
            route_key or "—",
            tenant_id or "—",
            display_name or "—",
            outcome,
            " · ".join(provenance) if provenance else "—",
        ]
        for column, value in enumerate(values):
            cell = QTableWidgetItem(value)
            cell.setToolTip(value)
            self._table.setItem(row, column, cell)

    def _on_collection_error(self, generation: int, error: Exception) -> None:
        if generation != self._fetch_generation:
            return
        safe_error = _safe_collector_error(error)
        self._status.setText(
            f"Abruf fehlgeschlagen ({safe_error.code.value}): {safe_error}"
        )

    def _on_fetch_finished(self, generation: int, worker: BackgroundWorker) -> None:
        if self._fetch_worker is not worker:
            return
        self._fetch_worker = None
        self._fetch_button.setEnabled(True)
        self._retry_button.setEnabled(bool(self._retry_targets))
        self._manual_button.setEnabled(self._manual_worker is None)
        self._cancel_button.setEnabled(False)
        if worker.cancelled:
            self._status.setText("Abruf abgebrochen; bereits gespeicherte Dokumente bleiben erhalten.")

    def closeEvent(self, event: object) -> None:
        if self._review_worker is not None and self._review_worker.isRunning():
            self._status.setText("Review-Auflösung läuft; bitte nach Abschluss schließen.")
            event.ignore()  # type: ignore[attr-defined]
            return
        self._cancel_fetch()
        if self._mail_test_worker is not None and self._mail_test_worker.isRunning():
            self._mail_test_worker.cancel()
        self._cancel_manual_import()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _validated_route_options(self, selected_route: RouteManifest) -> dict[str, str] | None:
        route_options = {"connector": str(selected_route.connector)}
        if selected_route.capabilities.mailbox_probe:
            mailbox = self._mailbox.text().strip()
            domains = _parse_sender_domains(self._sender_domains.text())
            addresses = _parse_sender_addresses(self._sender_addresses.text())
            if not _looks_like_mailbox(mailbox) or not domains or addresses is None:
                self._status.setText(
                    "Für Mailabruf müssen ein Rechnungs-Postfach und mindestens eine "
                    "bestätigte Absenderdomain eingetragen sein."
                )
                return None
            route_options.update(
                {
                    "mailbox": mailbox,
                    "mailbox_mode": str(self._mailbox_mode.currentData() or "user"),
                    "sender_domains": ",".join(sorted(domains)),
                    "sender_addresses": ",".join(sorted(addresses)),
                }
            )
        route_options["document_type"] = self._selected_document_type().value
        return route_options

    def _route_credentials(
        self, selected_route: RouteManifest, connection_id: uuid.UUID, secret_ref: str | None,
    ) -> tuple[str | None, bool] | None:
        credential_ready = True
        if selected_route.capabilities.protected_credential:
            api_token = self._api_token.text().strip()
            if api_token:
                secret_ref = secret_ref or (
                    f"invoice-collection:{connection_id}:{selected_route.route_key}"
                )
                try:
                    self._secret_store_for_ui().set(secret_ref, api_token)
                except Exception as exc:  # noqa: BLE001 - do not surface secret-bearing errors
                    self._status.setText(
                        f"API-Zugang konnte nicht geschützt gespeichert werden: {type(exc).__name__}."
                    )
                    return None
            elif secret_ref:
                try:
                    self._secret_store_for_ui().get(secret_ref)
                except Exception:  # noqa: BLE001 - keep disabled if secret cannot be read
                    credential_ready = False
            else:
                credential_ready = False
        return secret_ref, credential_ready

    def _save_connection(self) -> None:
        provider_id = str(self._provider.currentData() or "").strip()
        account_alias = self._account_alias.text().strip()
        if not provider_id or not account_alias:
            self._status.setText("Provider und Kontoalias müssen ausgefüllt sein.")
            return
        selected_route = self._route.currentData()
        if selected_route is None:
            self._status.setText(
                "Für diesen Provider ist noch keine automatisierte Route verfügbar. "
                "Sie können Belege über den manuellen PDF-Import ablegen."
            )
            return
        route_collectable = selected_route.can_collect
        amazon_pilot = selected_route.auth == "amazon_business_api" and route_collectable
        if amazon_pilot and self._tenant.currentData() != TenantId.XW.value:
            self._status.setText("Der Amazon-API-Zugang ist für XeisWorks vorgesehen.")
            return
        route_options = self._validated_route_options(selected_route)
        if route_options is None:
            return
        connection_id = (
            self._editing_connection.connection_id
            if self._editing_connection is not None
            else uuid.uuid4()
        )
        route_settings_by_key = {
            setting.route_key: setting
            for setting in (
                self._editing_connection.route_settings
                if self._editing_connection is not None
                else ()
            )
        }
        previous_setting = route_settings_by_key.get(str(selected_route.route_key))
        secret_ref = previous_setting.secret_ref if previous_setting is not None else None
        credentials = self._route_credentials(selected_route, connection_id, secret_ref)
        if credentials is None:
            return
        secret_ref, credential_ready = credentials
        route_settings_by_key[str(selected_route.route_key)] = RouteSettings(
            route_key=str(selected_route.route_key),
            options=route_options,
            secret_ref=secret_ref,
        )
        connection = ProviderConnection(
            connection_id=connection_id,
            provider_id=provider_id,
            tenant_id=TenantId(str(self._tenant.currentData())),
            account_alias=account_alias,
            enabled=(
                route_collectable
                and credential_ready
                and (
                    self._editing_connection.enabled
                    if self._editing_connection is not None
                    else True
                )
            ),
            route_settings=tuple(route_settings_by_key.values()),
        )
        self._connection_repository.save(connection)
        self._api_token.clear()
        self._load_saved_connections(select_id=str(connection.connection_id))
        self._show_connection_status(connection, selected_route, credential_ready)

    def _show_connection_status(
        self, connection: ProviderConnection, route: RouteManifest, credential_ready: bool,
    ) -> None:
        if not route.can_collect:
            self._status.setText(
                "Verbindung als deaktivierter Entwurf gespeichert. Aktivierung erst nach "
                "Live-Verifikation der Route; Secretwerte werden separat hinterlegt."
            )
        elif not credential_ready:
            self._status.setText(
                "Verbindung gespeichert und deaktiviert; für die API-Route fehlt ein geschützter Zugang."
            )
        elif not connection.enabled:
            self._status.setText(
                "Verbindung lokal gespeichert und deaktiviert; Secretwerte werden separat hinterlegt."
            )
        elif route.auth == "amazon_business_api":
            self._status.setText(
                "Amazon-Pilot aktiviert. Mit „Alle abrufen“ werden Rechnungen und Gutschriften "
                "über den zentralen OAuth-Zugang geladen. Live-Abgleich steht noch aus."
            )
        else:
            self._status.setText(
                "Verbindung lokal gespeichert; Secretwerte werden separat hinterlegt."
            )

    def _manual_import(self) -> None:
        if (
            (self._fetch_worker is not None and self._fetch_worker.isRunning())
            or (self._review_worker is not None and self._review_worker.isRunning())
        ):
            return
        target_root = self._available_target_folder()
        if target_root is None:
            return
        try:
            period = self._selected_period()
        except ValueError:
            self._status.setText("Das Enddatum muss am oder nach dem Startdatum liegen.")
            return
        files, _ = QFileDialog.getOpenFileNames(
            self, "Belege auswählen", filter="Belege (*.pdf *.zip)"
        )
        if not files:
            return
        if self._manual_worker is not None and self._manual_worker.isRunning():
            return
        try:
            connection = ProviderConnection.create(
                provider_id=str(self._provider.currentData() or "manual"),
                tenant_id=TenantId(str(self._tenant.currentData())),
                account_alias="manual",
            )
            selected_files = [Path(item) for item in files]
            document_type = self._selected_document_type()
            provider_id = str(self._provider.currentData() or "manual")
            tenant_id = str(self._tenant.currentData())
            worker: BackgroundWorker

            def import_files() -> list[tuple[str, str, str, str]]:
                return _run_collector_operation_safely(
                    lambda: _run_manual_import(
                        files=selected_files,
                        connection=connection,
                        document_type=document_type,
                        target_root=target_root,
                        period=period,
                        provider_id=provider_id,
                        tenant_id=tenant_id,
                        cancel=worker,
                    )
                )

            worker = BackgroundWorker(import_files, publish_result_on_cancel=True)
            self._manual_worker = worker
            worker.signals.result.connect(self._on_manual_import_result)
            worker.signals.error.connect(self._on_manual_import_error)
            worker.signals.finished.connect(
                lambda current=worker: self._on_manual_import_finished(current)
            )
            self._fetch_button.setEnabled(False)
            self._manual_button.setEnabled(False)
            self._manual_cancel_button.setEnabled(True)
            self._status.setText("Ausgewählte Belegdateien werden geprüft …")
            worker.start()
        except Exception as exc:  # noqa: BLE001 - show safe local setup/import error
            self._status.setText(f"Import konnte nicht gestartet werden: {type(exc).__name__}")

    def _on_manual_import_result(self, result: object) -> None:
        if not isinstance(result, list):
            self._status.setText("Import lieferte ein ungültiges Ergebnis.")
            return
        for row in result:
            if not isinstance(row, tuple) or len(row) != 4:
                continue
            provider_id, tenant_id, filename, outcome = row
            display_outcome = (
                "Außerhalb des gewählten Zeitraums"
                if outcome == InvoiceErrorCode.OUT_OF_PERIOD.value
                else str(outcome)
            )
            self._append_result(
                str(filename),
                display_outcome,
                provider_id=str(provider_id),
                tenant_id=str(tenant_id),
            )
        new_count = sum(row[3] == "NEW" for row in result if isinstance(row, tuple) and len(row) == 4)
        existing_count = sum(
            row[3] == "ALREADY_PRESENT"
            for row in result
            if isinstance(row, tuple) and len(row) == 4
        )
        review_count = sum(
            str(row[3]).startswith("NEEDS_REVIEW:")
            for row in result
            if isinstance(row, tuple) and len(row) == 4
        )
        out_of_period_count = sum(
            row[3] == InvoiceErrorCode.OUT_OF_PERIOD.value
            for row in result
            if isinstance(row, tuple) and len(row) == 4
        )
        total_count = sum(isinstance(row, tuple) and len(row) == 4 for row in result)
        error_count = total_count - new_count - existing_count - review_count - out_of_period_count
        self._status.setText(
            f"Import abgeschlossen: {new_count} neu, {existing_count} bereits vorhanden, "
            f"{review_count} zur Prüfung, {out_of_period_count} außerhalb Zeitraum, "
            f"{error_count} fehlgeschlagen. "
            "Lokal gespeicherte Dateien bleiben SYNC_PENDING."
        )

    def _on_manual_import_error(self, error: Exception) -> None:
        self._status.setText(f"Import fehlgeschlagen: {type(error).__name__}")

    def _on_manual_import_finished(self, worker: BackgroundWorker) -> None:
        if self._manual_worker is worker:
            self._manual_worker = None
        self._manual_cancel_button.setEnabled(False)
        if self._fetch_worker is None:
            self._fetch_button.setEnabled(True)
            self._manual_button.setEnabled(True)
        if worker.cancelled:
            self._status.setText(
                "Import abgebrochen; bereits gespeicherte Dokumente bleiben erhalten."
            )

    def _cancel_manual_import(self) -> None:
        worker = self._manual_worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            self._manual_cancel_button.setEnabled(False)
            self._status.setText("Import wird abgebrochen …")

    def _append_result(
        self,
        filename: str,
        outcome: str,
        *,
        provider_id: str | None = None,
        tenant_id: str | None = None,
    ) -> None:
        row = self._table.rowCount()
        self._table.insertRow(row)
        values = [
            provider_id or str(self._provider.currentData() or "manual"),
            "manual_import",
            tenant_id or str(self._tenant.currentData()),
            filename,
            outcome,
        ]
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(f"<qt>{escape(value)}</qt>")
            self._table.setItem(row, column, item)


_ResultT = TypeVar("_ResultT")


def _run_collector_operation_safely(operation: Callable[[], _ResultT]) -> _ResultT:
    """Convert unexpected failures before the generic worker logs them."""
    try:
        return operation()
    except Exception as exc:  # noqa: BLE001 - exceptions may contain secrets or signed URLs
        raise _safe_collector_error(exc) from None


def _collect_active_safely(
    service: InvoiceCollectionService,
    *,
    cancel: CancelToken,
    period: DateRange,
    route_targets: set[tuple[str, str]] | None = None,
) -> CollectionRun:
    """Convert fatal collection failures before the generic worker logs them."""
    return _run_collector_operation_safely(
        lambda: service.collect_active(
            cancel=cancel,
            period=period,
            route_targets=route_targets,
        )
    )


_RETRYABLE_COLLECTION_ERRORS = {
    InvoiceErrorCode.AUTH_REQUIRED,
    InvoiceErrorCode.RATE_LIMITED,
    InvoiceErrorCode.TRANSIENT_NETWORK,
    InvoiceErrorCode.DESTINATION_UNAVAILABLE,
}


def _is_retryable_collection_error(message: str | None) -> bool:
    if not message:
        return False
    error_code = message.split(":", 1)[0].strip()
    try:
        code = InvoiceErrorCode(error_code)
    except ValueError:
        return False
    return code in _RETRYABLE_COLLECTION_ERRORS


def _safe_collector_error(error: Exception) -> InvoiceCollectionError:
    """Preserve a stable error code while replacing untrusted exception text."""
    code = (
        error.code
        if isinstance(error, InvoiceCollectionError)
        else InvoiceErrorCode.INTERNAL_ERROR
    )
    message = {
        InvoiceErrorCode.CONFIGURATION_ERROR: "Lokale Collector-Konfiguration ist unvollständig",
        InvoiceErrorCode.DESTINATION_UNAVAILABLE: "Der ausgewählte Zielordner ist nicht verfügbar",
        InvoiceErrorCode.AUTH_REQUIRED: "Anmeldung oder Zustimmung ist erforderlich",
        InvoiceErrorCode.RATE_LIMITED: "Der Anbieter begrenzt Anfragen; bitte später erneut versuchen",
        InvoiceErrorCode.TRANSIENT_NETWORK: "Der Anbieter ist vorübergehend nicht erreichbar",
        InvoiceErrorCode.POLICY_BLOCKED: "Die Anbieterregel blockiert diesen Zugriff",
    }.get(code, "Der Vorgang konnte nicht sicher abgeschlossen werden")
    return InvoiceCollectionError(code, message)


def _provider_portal_url(host: str) -> QUrl | None:
    normalized = host.strip().casefold()
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if len(normalized) > 253 or not re.fullmatch(rf"{label}(?:\.{label})+", normalized):
        return None
    try:
        ipaddress.ip_address(normalized)
    except ValueError:
        pass
    else:
        return None
    url = QUrl(f"https://{normalized}/")
    if (
        not url.isValid()
        or url.scheme() != "https"
        or url.host().casefold() != normalized
        or url.userInfo()
        or url.port(-1) != -1
    ):
        return None
    return url


def _run_manual_import(
    *,
    files: list[Path],
    connection: ProviderConnection,
    document_type: DocumentType,
    target_root: Path,
    period: DateRange,
    provider_id: str,
    tenant_id: str,
    cancel: CancelToken,
) -> list[tuple[str, str, str, str]]:
    """Validate PDFs selected directly or in a provider ZIP export off the UI thread."""
    pipeline = DocumentPipeline(
        sink=OneDriveLocalSink(target_root), journal=InvoiceJournal(), period=period
    )
    workspace = ensure_invoice_collection_dirs()["tmp"] / str(uuid.uuid4())
    workspace.mkdir(parents=True, exist_ok=False)
    results: list[tuple[str, str, str, str]] = []
    try:
        for path in files:
            if cancel.cancelled:
                break
            try:
                source = open_invoice_zip(path) if path.suffix.casefold() == ".zip" else nullcontext()
                with source as archive:
                    connector = ManualImportConnector(
                        connection=connection, files=[path], document_type=document_type, archive=archive
                    )
                    for candidate in connector.discover():
                        if cancel.cancelled:
                            break
                        outcome = _import_document(connector, candidate, pipeline, workspace, cancel)
                        results.append((provider_id, tenant_id, candidate.original_filename, outcome))
            except InvoiceCollectionError as exc:
                results.append((provider_id, tenant_id, path.name, f"{exc.code.value}: {exc}"))
        return results
    finally:
        for child in workspace.iterdir():
            if child.is_dir():
                raise RuntimeError("manual import workspace contains an unexpected directory")
            child.unlink(missing_ok=True)
        workspace.rmdir()


def _import_document(
    connector: ManualImportConnector,
    candidate: DocumentCandidate,
    pipeline: DocumentPipeline,
    workspace: Path,
    cancel: CancelToken,
) -> str:
    try:
        artifact = connector.download(candidate, workspace, cancel)
        result = pipeline.process(artifact)
    except InvoiceCollectionError as exc:
        if exc.code in {InvoiceErrorCode.QUARANTINED, InvoiceErrorCode.INVALID_DOCUMENT}:
            return f"{exc.code.value}: {exc}"
        return exc.code.value
    except Exception as exc:  # noqa: BLE001 - keep a failed file local to its row
        return f"ERROR: {type(exc).__name__}"
    if result.receipt.review_reason:
        return f"NEEDS_REVIEW: {result.receipt.review_reason}"
    return result.receipt.outcome.value


def _date_edit(value: date) -> QDateEdit:
    edit = QDateEdit(QDate(value.year, value.month, value.day))
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("dd.MM.yyyy")
    return edit


def _looks_like_mailbox(value: str) -> bool:
    local, separator, domain = value.partition("@")
    return bool(separator and local and "." in domain and not any(ch.isspace() for ch in value))


def _parse_sender_domains(value: str) -> frozenset[str]:
    domains = {part.strip().casefold().lstrip("@") for part in value.split(",")}
    domains.discard("")
    if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", item) for item in domains):
        return frozenset()
    return frozenset(domains)


def _parse_sender_addresses(value: str) -> frozenset[str] | None:
    addresses = {part.strip().casefold() for part in value.split(",") if part.strip()}
    if any(not _looks_like_mailbox(address) for address in addresses):
        return None
    return frozenset(addresses)
