"""Code-owned connector registrations for the desktop invoice collector."""
from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
import httpx

from xw_office.services.invoice_collection.auth.graph import (
    GraphTokenProvider,
    MsalInteractiveGraphTokenProvider,
)
from xw_office.services.invoice_collection.auth.secrets import KeyringSecretStore, SecretStore
from xw_office.services.invoice_collection.connectors.amazon_documents import (
    AMAZON_LWA_KEYS, AMAZON_XW_START_DATE, AmazonBusinessConnector, AmazonDocumentsClient,
)
from xw_office.services.invoice_collection.connectors.graph_mail import (
    GraphMailAttachmentConnector,
    MailMatchPolicy,
)
from xw_office.services.invoice_collection.connectors.graph_reader import (
    GraphMailAttachmentReader,
)
from xw_office.services.invoice_collection.connectors.mollie_invoices import (
    MollieInvoiceApi,
    MollieInvoicesConnector,
    MollieInvoicesHttpClient,
)
from xw_office.services.invoice_collection.domain import (
    DateRange,
    DocumentType,
    ProviderConnection,
    RouteSettings,
    TenantId,
)
from xw_office.services.invoice_collection.errors import (
    InvoiceCollectionError,
    InvoiceErrorCode,
)
from xw_office.services.invoice_collection.factories import ConnectorFactoryRegistry
from xw_office.services.invoice_collection.journal import InvoiceJournal
from xw_office.services.invoice_collection.security import ensure_invoice_collection_dirs
from xw_office.services.invoice_collection.sinks.onedrive_local import OneDriveLocalSink


def build_connector_factories(
    *,
    token_provider_factory: Callable[..., GraphTokenProvider] | None = None,
    graph_config_getter: Callable[[str], str | None] | None = None,
    allow_empty_sender_domains_for_probe: bool = False,
    secret_store_factory: Callable[[], SecretStore] | None = None,
    mollie_api_factory: Callable[[str], MollieInvoiceApi] | None = None,
    amazon_config_getter: Callable[[str], str | None] | None = None,
    amazon_progress: Callable[[int, str], None] | None = None,
    amazon_journal: InvoiceJournal | None = None,
    amazon_target_root: Path | None = None,
) -> ConnectorFactoryRegistry:
    """Register generic adapters; provider manifests never select executable imports."""
    factories = ConnectorFactoryRegistry()

    def graph_mail(
        connection: ProviderConnection,
        settings: RouteSettings,
        period: DateRange | None,
    ) -> GraphMailAttachmentConnector:
        options = settings.options
        mailbox = str(options.get("mailbox") or "").strip()
        sender_domains = frozenset(
            item.strip().casefold()
            for item in str(options.get("sender_domains") or "").split(",")
            if item.strip()
        )
        sender_addresses = frozenset(
            item.strip().casefold()
            for item in str(options.get("sender_addresses") or "").split(",")
            if item.strip()
        )
        mailbox_mode = str(options.get("mailbox_mode") or "user").strip().casefold()
        if mailbox_mode not in {"user", "shared"}:
            raise InvoiceCollectionError(
                InvoiceErrorCode.CONFIGURATION_ERROR,
                "Unbekannter Rechnungs-Postfachtyp",
            )
        if not mailbox or (not sender_domains and not allow_empty_sender_domains_for_probe):
            raise InvoiceCollectionError(
                InvoiceErrorCode.CONFIGURATION_ERROR,
                "Rechnungs-Postfach oder bestätigte Absenderdomains fehlen",
            )
        client_id = _graph_config_value(graph_config_getter, "MS_GRAPH_CLIENT_ID")
        tenant_id = _graph_config_value(graph_config_getter, "MS_GRAPH_TENANT_ID")
        if not client_id or not tenant_id:
            raise InvoiceCollectionError(
                InvoiceErrorCode.CONFIGURATION_ERROR,
                "Microsoft Graph Client-ID oder Mandanten-ID ist nicht eingerichtet",
            )
        mailbox_key = hashlib.sha256(mailbox.casefold().encode("utf-8")).hexdigest()[:20]
        cache_path = (
            ensure_invoice_collection_dirs()["auth"]
            / f"graph-{connection.tenant_id.value}-{mailbox_key}.cache"
        )
        provider_factory = token_provider_factory or MsalInteractiveGraphTokenProvider
        token_provider = provider_factory(
            client_id=client_id,
            authority=f"https://login.microsoftonline.com/{tenant_id}",
            scopes=("Mail.Read.Shared" if mailbox_mode == "shared" else "Mail.Read",),
            cache_path=cache_path,
        )
        raw_type = str(options.get("document_type") or DocumentType.UNKNOWN.value)
        try:
            document_type = DocumentType(raw_type)
        except ValueError as exc:
            raise InvoiceCollectionError(
                InvoiceErrorCode.CONFIGURATION_ERROR,
                "Unbekannter Dokumenttyp für die Mailroute",
            ) from exc
        date_start = period.start if period else None
        date_end = period.end if period else None
        reader = GraphMailAttachmentReader(mailbox=mailbox, token_provider=token_provider)
        return GraphMailAttachmentConnector(
            connection=connection,
            reader=reader,
            policy=MailMatchPolicy(
                sender_domains=sender_domains,
                sender_addresses=sender_addresses,
                document_type=document_type,
            ),
            start=date_start,
            end=date_end,
        )

    factories.register("graph_mail_attachment", graph_mail)

    def mollie_invoices(
        connection: ProviderConnection,
        settings: RouteSettings,
        period: DateRange | None,
    ) -> MollieInvoicesConnector:
        if not settings.secret_ref:
            raise InvoiceCollectionError(
                InvoiceErrorCode.AUTH_REQUIRED,
                "Mollie-Zugang muss lokal im geschützten Speicher hinterlegt werden",
            )
        store = (secret_store_factory or KeyringSecretStore)()
        token = store.get(settings.secret_ref)
        api = (mollie_api_factory or MollieInvoicesHttpClient)(token)
        return MollieInvoicesConnector(
            connection=connection,
            api=api,
            start=period.start if period else None,
            end=period.end if period else None,
        )

    factories.register("mollie_invoices_v2", mollie_invoices)

    def amazon_documents(
        connection: ProviderConnection,
        settings: RouteSettings,
        period: DateRange | None,
    ) -> AmazonBusinessConnector:
        if connection.tenant_id != TenantId.XW or connection.provider_id != "amazon_business":
            raise InvoiceCollectionError(
                InvoiceErrorCode.UNSUPPORTED_ACCOUNT,
                "Der zentrale Amazon-Business-Zugang ist für XeisWorks vorgesehen",
            )
        if period is None:
            raise InvoiceCollectionError(InvoiceErrorCode.CONFIGURATION_ERROR, "Rechnungszeitraum fehlt")
        if period.end < AMAZON_XW_START_DATE:
            raise InvoiceCollectionError(
                InvoiceErrorCode.OUT_OF_PERIOD, "Amazon-Abruf für XeisWorks beginnt am 01.12.2026",
            )
        period = DateRange(max(period.start, AMAZON_XW_START_DATE), period.end)
        environment = {
            key: _graph_config_value(amazon_config_getter, key)
            for key in (*AMAZON_LWA_KEYS, "AMAZON_BUSINESS_DOCUMENT_HOST")
        }
        if not environment["AMAZON_BUSINESS_DOCUMENT_HOST"]:
            del environment["AMAZON_BUSINESS_DOCUMENT_HOST"]
        client = httpx.Client(timeout=20)
        try:
            api = AmazonDocumentsClient(client, environment)
        except Exception:
            client.close()
            raise
        return AmazonBusinessConnector(
            connection, api, period, client, amazon_progress, amazon_journal,
            OneDriveLocalSink(amazon_target_root) if amazon_target_root is not None else None,
        )

    factories.register("amazon_business_document_api", amazon_documents)
    return factories


def _graph_config_value(
    getter: Callable[[str], str | None] | None,
    key: str,
) -> str:
    configured = str(getter(key) or "").strip() if getter is not None else ""
    return configured or str(os.environ.get(key) or "").strip()
