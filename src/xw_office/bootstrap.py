"""Register application services on the DI container."""
from __future__ import annotations

from sqlalchemy.orm import sessionmaker as SessionMaker

from xw_office.core.container import Container
from xw_office.core.database import create_session_factory
from xw_office.repositories import (
    ApiSecretRepository,
    CustomerAftercareRepository,
    DigitalLicenseFulfillmentRepository,
    ExpenseCheckRepository,
    ExpensePipelineRepository,
    PcRegistryRepository,
    PlcShipmentRepository,
    SettingKvRepository,
    TaxFollowupDispatchRepository,
)
from xw_office.repositories.invoice_search_index import InvoiceSearchIndexRepository
from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.services.b2b_credit import B2bCreditService
from xw_office.services.b2b_credit.prepayment import PrepaymentService, PrepaymentStore
from xw_office.services.background_jobs.service import BackgroundJobManager
from xw_office.services.calculation.service import CalculationService
from xw_office.services.clearing.gateways import (
    MollieClearingGateway,
    SevdeskClearingGateway,
    StripeClearingGateway,
    WixClearingGateway,
)
from xw_office.services.clearing.service import PaymentClearingService
from xw_office.services.clickup.client import ClickUpClient
from xw_office.services.commission.service import CommissionService, SevdeskCommissionProvider
from xw_office.services.crm.service import CrmService
from xw_office.services.customer_aftercare.inbox_service import CustomerAftercareInboxService
from xw_office.services.customer_aftercare.invoice_service import CustomerAftercareInvoiceService
from xw_office.services.customer_aftercare.pricing_policy import CustomerAftercarePricingPolicy
from xw_office.services.customer_aftercare.redelivery import CustomerAftercareRedeliveryService
from xw_office.services.customer_aftercare.service import CustomerAftercareService
from xw_office.services.customer_aftercare.trigger_service import CustomerAftercareTriggerService
from xw_office.services.customer_aftercare.wrong_delivery import WrongDeliveryService
from xw_office.services.daily_business.service import DailyBusinessService
from xw_office.services.digital_licenses import DigitalLicenseService
from xw_office.services.draft_invoice.service import DraftInvoiceService
from xw_office.services.drucke.service import OffeneDruckeService
from xw_office.services.drucke.xw_flow_client import XwFlowPrintClient
from xw_office.services.expenses.bank_provider import SevdeskExpenseProvider
from xw_office.services.expenses.service import ExpenseAuditService
from xw_office.services.filename_generator.mh_tracks_cms_import import MhTracksCmsImportService
from xw_office.services.filename_generator.service import FilenameGeneratorService
from xw_office.services.filename_generator.wix_media_upload import WixMediaUploadService
from xw_office.services.finanzonline import (
    FilingStatusStore,
    FinanzOnlineClient,
    OssQuarterSnapshotStore,
    OssService,
    SevdeskOssDocumentProvider,
    SevdeskUvaPreviewProvider,
    SevdeskZmInvoiceProvider,
    TaxMonthlySnapshotStore,
    UvaDocumentSelector,
    UvaPayloadService,
    UvaPreviewService,
    UvaService,
    ZmService,
)
from xw_office.services.finanzonline.tax_followup_service import TaxFollowupService
from xw_office.services.flow_api import FlowAnalyticsClient, FlowRefundsClient
from xw_office.services.http_client import SevdeskConnection, build_sevdesk_connection
from xw_office.services.ideas.stores import (
    MARKETING_IDEAS_KEY,
    NOTATION_IDEAS_KEY,
    MarketingIdeasStore,
    NotationIdeasStore,
    default_marketing_ideas_path,
    default_notation_ideas_path,
)
from xw_office.services.inventory.service import InventoryService
from xw_office.services.invoice_processing.service import InvoiceProcessingService
from xw_office.services.invoice_processing.edu_routing import EduInvoiceClient
from xw_office.services.invoice_processing.order_mail import OrderMailService
from xw_office.services.layout.sample_pages_service import SamplePageExportService
from xw_office.services.layout.service import LayoutToolsService
from xw_office.services.mailing.service import MailDeliveryService
from xw_office.services.plc.service import PlcShipmentService
from xw_office.services.plc.statistics import PlcStatisticsService
from xw_office.services.plc.webservice import PlcWebserviceClient
from xw_office.services.printer_status.service import PrinterStatusService
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.services.product_hub.desktop_client import ProductHubDesktopClient
from xw_office.services.product_hub.inventory import InventoryV2Service, LegacyInventoryShadowBridge
from xw_office.services.product_hub.inventory_alert_tasks import InventoryAlertTaskService
from xw_office.services.product_hub.inventory_count import InventoryCountService
from xw_office.services.product_hub.sevdesk_inventory_reconciliation import (
    SevdeskInventoryReconciliationService,
)
from xw_office.services.products.brand_service import ProductBrandService
from xw_office.services.products.catalog import ProductCatalogService
from xw_office.services.product_hub.invoice_inventory import InvoiceInventoryBookingService
from xw_office.services.products.field_bulk_service import ProductFieldBulkService
from xw_office.services.products.print_decision import PrintDecisionEngine
from xw_office.services.qr_codes.service import QrCodeService
from xw_office.services.secrets.service import SecretService
from xw_office.services.sendungen.delivery_note import DeliveryNoteService
from xw_office.services.sendungen.service import OffeneSendungenService
from xw_office.services.sendungen.xw_flow_client import XwFlowShipmentClient
from xw_office.services.sevdesk.contact_client import ContactClient
from xw_office.services.sevdesk.invoice_client import InvoiceClient
from xw_office.services.sevdesk.invoice_search_index import InvoiceSearchIndexService
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.sevdesk.refund_client import SevDeskRefundClient
from xw_office.services.sevdesk.tax_policy import CustomerAftercareTaxPolicy
from xw_office.services.sevdesk.tax_set_client import TaxSetClient
from xw_office.services.special_orders import SpecialOrderService
from xw_office.services.statistics.service import StatisticsService
from xw_office.services.transfers.service import OffeneUeberweisungenService
from xw_office.services.wix.client import WixOrdersClient, WixProductsClient
from xw_office.services.wix.data_client import WixDataClient
from xw_office.services.wix.order_cache import WixOrderCache
from xw_office.services.wix.product_details_client import WixProductDetailsClient
from xw_office.services.xw_copilot.dry_run import XWCopilotDryRunService
from xw_office.services.xw_copilot.ingress import XWCopilotIngress
from xw_office.services.xw_copilot.live_dispatch import XWCopilotLiveDispatcher
from xw_office.services.xw_copilot.service import XWCopilotService


def _build_expense_audit_service(container: Container) -> ExpenseAuditService:
    """Build the expense review with one isolated sevDesk provider per tenant."""
    secrets = container.resolve(SecretService)
    providers = {
        "xw": SevdeskExpenseProvider(
            container.resolve(SevdeskConnection),
            account_name="XeisWorks",
            base_url=container.config.sevdesk.base_url,
        ),
        "wuedara": SevdeskExpenseProvider(
            build_sevdesk_connection(
                container.config,
                api_token=secrets.get_secret("WUEDARA_SEVDESK_API_TOKEN"),
            ),
            account_name="WüdaraMusi",
            base_url=container.config.sevdesk.base_url,
        ),
    }
    has_database = bool((container.config.database_url or "").strip())
    return ExpenseAuditService(
        container.resolve(SettingKvRepository) if has_database else None,
        expense_check_repo=container.resolve(ExpenseCheckRepository) if has_database else None,
        bank_provider=providers["xw"],
        pipeline_repo=container.resolve(ExpensePipelineRepository) if has_database else None,
        tenant_providers=providers,
    )


def register_default_services(container: Container) -> None:
    """Wire default singletons (Phase 1–6 baseline)."""
    container.register(BackgroundJobManager, lambda c: BackgroundJobManager())
    container.register(PrinterStatusService, lambda c: PrinterStatusService(c.config))
    container.register(
        SecretService,
        lambda c: SecretService(
            c.config,
            c.resolve(ApiSecretRepository) if (c.config.database_url or "").strip() else None,
        ),
    )
    container.register(
        SevdeskConnection,
        lambda c: build_sevdesk_connection(
            c.config,
            api_token=c.resolve(SecretService).get_secret("SEVDESK_API_TOKEN"),
        ),
    )
    container.register(
        InvoiceClient,
        lambda c: InvoiceClient(c.resolve(SevdeskConnection)),
    )
    container.register(
        ContactClient,
        lambda c: ContactClient(c.resolve(SevdeskConnection)),
    )
    container.register(
        PartClient,
        lambda c: PartClient(c.resolve(SevdeskConnection)),
    )
    container.register(
        TaxSetClient,
        lambda c: TaxSetClient(c.resolve(SevdeskConnection)),
    )
    container.register(
        SevDeskRefundClient,
        lambda c: SevDeskRefundClient(c.resolve(SevdeskConnection)),
    )
    container.register(
        ProductCatalogService,
        lambda c: ProductCatalogService(
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            hub_client=(
                ProductHubDesktopClient(
                    base_url=c.config.product_hub.desktop_api_url,
                    token=c.config.product_hub.desktop_api_token,
                )
                if c.config.product_hub.catalog_read_enabled
                and c.config.product_hub.desktop_api_url.strip()
                and c.config.product_hub.desktop_api_token.strip()
                else None
            ),
            prefer_hub=c.config.product_hub.catalog_read_enabled,
        ),
    )
    container.register(
        PrintDecisionEngine,
        lambda c: PrintDecisionEngine(
            catalog=c.resolve(ProductCatalogService),
            hub=c.resolve(InventoryV2Service) if c.config.product_hub.inventory_master_enabled else None,
            part_client=c.resolve(PartClient),
            settings_repo=(
                c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None
            ),
        ),
    )
    container.register(
        WixOrderCache,
        lambda c: WixOrderCache(),
    )
    container.register(
        WixOrdersClient,
        lambda c: WixOrdersClient(
            secret_service=c.resolve(SecretService),
            order_cache=c.resolve(WixOrderCache),
            product_details_client=c.resolve(WixProductDetailsClient),
        ),
    )
    container.register(
        DraftInvoiceService,
        lambda c: DraftInvoiceService(
            c.resolve(SevdeskConnection),
            c.resolve(WixOrdersClient),
            c.resolve(PartClient),
            c.resolve(ContactClient),
            c.resolve(InvoiceClient),
        ),
    )
    container.register(
        PrintQueueService,
        lambda c: PrintQueueService(),
    )
    container.register(PlcWebserviceClient, lambda c: PlcWebserviceClient())
    container.register(
        PlcShipmentService,
        lambda c: PlcShipmentService(
            c.resolve(PlcWebserviceClient),
            c.resolve(PlcShipmentRepository) if (c.config.database_url or "").strip() else None,
        ),
    )
    container.register(
        PlcStatisticsService,
        lambda c: PlcStatisticsService(
            c.resolve(PlcShipmentRepository) if (c.config.database_url or "").strip() else None
        ),
    )
    container.register(
        DeliveryNoteService,
        lambda c: DeliveryNoteService(),
    )
    if (container.config.database_url or "").strip():
        container.register(
            OrderMailService,
            lambda c: OrderMailService(
                OrderMailRepository(c.resolve(SessionMaker)),
                c.resolve(SettingKvRepository),
                c.resolve(SecretService),
            ),
        )
    container.register(
        InvoiceProcessingService,
        lambda c: InvoiceProcessingService(
            c.config,
            c.resolve(InvoiceClient),
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(WixOrdersClient),
            c.resolve(MailDeliveryService),
            c.resolve(DraftInvoiceService),
            c.resolve(PrintQueueService),
            c.resolve(InventoryService),
            c.resolve(DeliveryNoteService),
            customer_aftercare=(
                c.resolve(CustomerAftercareService)
                if (c.config.database_url or "").strip()
                else None
            ),
            offene_sendungen=c.resolve(OffeneSendungenService),
            search_index=(
                c.resolve(InvoiceSearchIndexService)
                if (c.config.database_url or "").strip()
                else None
            ),
            print_decision=c.resolve(PrintDecisionEngine),
            edu_client=EduInvoiceClient(c.resolve(SecretService)),
            prepayment=(PrepaymentService(PrepaymentStore(c.resolve(SettingKvRepository)), c.resolve(InvoiceClient), c.resolve(WixOrdersClient))
                        if (c.config.database_url or "").strip() else None),
            digital_license_fulfillment=(
                c.resolve(DigitalLicenseFulfillmentRepository)
                if (c.config.database_url or "").strip()
                else None
            ),
            invoice_inventory=(
                c.resolve(InvoiceInventoryBookingService)
                if (c.config.database_url or "").strip()
                and c.config.inventory.start_stock_booking_enabled
                and c.config.product_hub.inventory_master_enabled
                else None
            ),
        ),
    )
    container.register(
        B2bCreditService,
        lambda c: B2bCreditService(
            c.config.b2b_credit,
            c.resolve(WixOrdersClient),
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
        ),
    )
    container.register(
        OffeneSendungenService,
        lambda c: OffeneSendungenService(
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(SecretService),
            c.resolve(WixOrdersClient),
            c.resolve(XwFlowShipmentClient),
            invoice_client=c.resolve(InvoiceClient),
            aftercare_repo=(
                c.resolve(CustomerAftercareRepository)
                if (c.config.database_url or "").strip()
                else None
            ),
        ),
    )
    container.register(
        XwFlowShipmentClient,
        lambda c: XwFlowShipmentClient(c.config, c.resolve(SecretService)),
    )
    container.register(
        XwFlowPrintClient,
        lambda c: XwFlowPrintClient(c.config, c.resolve(SecretService)),
    )
    container.register(
        OffeneDruckeService,
        lambda c: OffeneDruckeService(
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(SecretService),
            c.resolve(XwFlowPrintClient),
        ),
    )
    container.register(
        CustomerAftercareInboxService,
        lambda c: CustomerAftercareInboxService(
            c.resolve(CustomerAftercareRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(SecretService),
            c.resolve(InvoiceClient),
            c.resolve(WixOrdersClient),
            c.resolve(ProductCatalogService),
        ),
    )
    container.register(
        CustomerAftercareTriggerService,
        lambda c: CustomerAftercareTriggerService(
            c.resolve(CustomerAftercareRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(WixOrdersClient), c.resolve(InvoiceClient),
        ),
    )
    container.register(
        CustomerAftercareService,
        lambda c: CustomerAftercareService(
            c.resolve(CustomerAftercareRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(CustomerAftercareInboxService),
            c.resolve(CustomerAftercareTriggerService),
            c.config,
            c.resolve(OffeneSendungenService),
        ),
    )
    container.register(
        CustomerAftercareRedeliveryService,
        lambda c: CustomerAftercareRedeliveryService(
            c.resolve(CustomerAftercareRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(InvoiceClient),
            c.resolve(WixOrdersClient),
            c.resolve(SecretService),
            c.resolve(ProductCatalogService),
        ),
    )
    container.register(
        CustomerAftercareInvoiceService,
        lambda c: CustomerAftercareInvoiceService(
            c.resolve(CustomerAftercareRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(InvoiceClient),
            c.resolve(TaxSetClient),
            c.resolve(ProductCatalogService),
            CustomerAftercarePricingPolicy(c.config.customer_aftercare),
            CustomerAftercareTaxPolicy(),
        ),
    )
    container.register(
        WrongDeliveryService,
        lambda c: WrongDeliveryService(
            c.resolve(CustomerAftercareRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(InvoiceClient), c.resolve(PartClient),
            c.resolve(CustomerAftercareInvoiceService), c.resolve(OffeneSendungenService),
        ),
    )
    container.register(
        OffeneUeberweisungenService,
        lambda c: OffeneUeberweisungenService(
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(SecretService),
        ),
    )
    container.register(
        SpecialOrderService,
        lambda c: SpecialOrderService(
            secret_service=c.resolve(SecretService),
            wix_products=c.resolve(WixProductsClient),
            settings_repo=c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
        ),
    )

    container.register(
        FinanzOnlineClient,
        lambda c: FinanzOnlineClient(
            c.config,
            secret_service=c.resolve(SecretService),
        ),
    )
    container.register(
        UvaDocumentSelector,
        lambda c: UvaDocumentSelector(),
    )
    container.register(
        UvaPreviewService,
        lambda c: UvaPreviewService(
            SevdeskUvaPreviewProvider(c.resolve(SevdeskConnection)),
            selector=c.resolve(UvaDocumentSelector),
        ),
    )
    container.register(
        UvaPayloadService,
        lambda c: UvaPayloadService(c.resolve(UvaPreviewService)),
    )
    container.register(
        ZmService,
        lambda c: ZmService(SevdeskZmInvoiceProvider(c.resolve(SevdeskConnection))),
    )
    container.register(
        TaxMonthlySnapshotStore,
        lambda c: TaxMonthlySnapshotStore(),
    )
    container.register(
        FilingStatusStore,
        lambda c: FilingStatusStore(),
    )
    container.register(
        UvaService,
        lambda c: UvaService(
            c.config,
            c.resolve(FinanzOnlineClient),
            preview_service=c.resolve(UvaPreviewService),
            payload_service=c.resolve(UvaPayloadService),
            zm_service=c.resolve(ZmService),
            snapshot_store=c.resolve(TaxMonthlySnapshotStore),
            source_connection=c.resolve(SevdeskConnection),
            filing_status_store=c.resolve(FilingStatusStore),
        ),
    )
    container.register(
        OssService,
        lambda c: OssService(
            SevdeskOssDocumentProvider(c.resolve(SevdeskConnection)),
            snapshot_store=c.resolve(OssQuarterSnapshotStore),
            filing_status_store=c.resolve(FilingStatusStore),
        ),
    )
    container.register(
        OssQuarterSnapshotStore,
        lambda c: OssQuarterSnapshotStore(),
    )
    def build_payment_clearing(c: Container) -> PaymentClearingService:
        secrets = c.resolve(SecretService)
        stripe_key = (
            secrets.get_secret("STRIPE_SECRET_KEY")
            or secrets.get_secret("STRIPE_API_KEY")
        )
        mollie_token = secrets.get_secret("MOLLIE_OAUTH_TOKEN")
        settings_repo = (
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None
        )
        return PaymentClearingService(
            settings_repo,
            stripe=StripeClearingGateway(stripe_key),
            mollie=MollieClearingGateway(mollie_token, settings_repo=settings_repo),
            wix=WixClearingGateway(
                secrets.get_secret("WIX_API_KEY"),
                secrets.get_secret("WIX_SITE_ID"),
            ),
            sevdesk=SevdeskClearingGateway(c.resolve(SevdeskConnection)),
            refunds=FlowRefundsClient(c.config, secrets),
            sepa_lookback_days=c.config.clearing.sepa_lookback_days,
            b2b_year_prefixes=c.config.clearing.b2b_year_prefixes,
        )

    container.register(PaymentClearingService, build_payment_clearing)
    container.register(
        ExpenseAuditService,
        lambda c: _build_expense_audit_service(c),
    )
    container.register(
        StatisticsService,
        lambda c: StatisticsService(c.resolve(InvoiceClient)),
    )
    container.register(
        FlowAnalyticsClient,
        lambda c: FlowAnalyticsClient(c.config, c.resolve(SecretService)),
    )
    container.register(
        FlowRefundsClient,
        lambda c: FlowRefundsClient(c.config, c.resolve(SecretService)),
    )
    container.register(
        WixProductsClient,
        lambda c: WixProductsClient(secret_service=c.resolve(SecretService)),
    )
    container.register(
        WixProductDetailsClient,
        lambda c: WixProductDetailsClient(secret_service=c.resolve(SecretService)),
    )
    container.register(
        ClickUpClient,
        lambda c: ClickUpClient(secret_service=c.resolve(SecretService)),
    )
    container.register(
        XWCopilotService,
        lambda c: XWCopilotService(
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
        ),
    )
    container.register(
        XWCopilotLiveDispatcher,
        lambda c: XWCopilotLiveDispatcher(
            crm_service=c.resolve(CrmService) if (c.config.sevdesk.api_token or "").strip() else None,
            invoice_processing=c.resolve(InvoiceProcessingService),
            inventory_service=c.resolve(InventoryService),
        ),
    )
    container.register(
        XWCopilotDryRunService,
        lambda c: XWCopilotDryRunService(
            audit_service=c.resolve(XWCopilotService),
        ),
    )
    container.register(
        XWCopilotIngress,
        lambda c: XWCopilotIngress(c.resolve(XWCopilotDryRunService), c.resolve(XWCopilotService)),
    )
    container.register(
        CrmService,
        lambda c: CrmService(
            c.config,
            c.resolve(ContactClient) if (c.config.sevdesk.api_token or "").strip() else None,
            c.resolve(InvoiceClient) if (c.config.sevdesk.api_token or "").strip() else None,
        ),
    )
    container.register(LayoutToolsService, lambda c: LayoutToolsService())
    container.register(SamplePageExportService, lambda c: SamplePageExportService())
    container.register(FilenameGeneratorService, lambda c: FilenameGeneratorService())
    container.register(
        WixMediaUploadService,
        lambda c: WixMediaUploadService(c.resolve(SecretService)),
    )
    container.register(
        WixDataClient,
        lambda c: WixDataClient(c.resolve(SecretService)),
    )
    container.register(
        MhTracksCmsImportService,
        lambda c: MhTracksCmsImportService(c.resolve(WixMediaUploadService), c.resolve(WixDataClient)),
    )
    container.register(
        QrCodeService,
        lambda c: QrCodeService(
            settings_repo=c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
        ),
    )
    container.register(
        MailDeliveryService,
        lambda c: MailDeliveryService(secret_service=c.resolve(SecretService)),
    )
    container.register(
        CalculationService,
        lambda c: CalculationService(
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
        ),
    )
    container.register(
        CommissionService,
        lambda c: CommissionService(
            SevdeskCommissionProvider(
                c.resolve(SevdeskConnection),
                c.resolve(PartClient),
            ),
            product_catalog=c.resolve(ProductCatalogService),
            wix_orders=c.resolve(WixOrdersClient),
        ),
    )
    container.register(
        DailyBusinessService,
        lambda c: DailyBusinessService(
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(InvoiceProcessingService),
        ),
    )
    container.register(
        DigitalLicenseFulfillmentRepository,
        lambda c: DigitalLicenseFulfillmentRepository(c.resolve(SessionMaker)),
    )
    container.register(
        DigitalLicenseService,
        lambda c: DigitalLicenseService(
            invoices=c.resolve(InvoiceProcessingService),
            wix_orders=c.resolve(WixOrdersClient),
            catalog=c.resolve(ProductCatalogService),
            layout=c.resolve(LayoutToolsService),
            secret_service=c.resolve(SecretService),
            settings_repo=c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            inventory=c.resolve(InventoryService),
            fulfillment_repo=(
                c.resolve(DigitalLicenseFulfillmentRepository)
                if (c.config.database_url or "").strip()
                else None
            ),
            output_dir=c.config.digital_licenses.output_dir,
            approved_legacy_wix_order_ids=c.config.digital_licenses.approved_legacy_wix_order_ids,
        ),
    )
    container.register(
        InventoryService,
        lambda c: InventoryService(
            c.config,
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            c.resolve(PrintQueueService),
            (
                LegacyInventoryShadowBridge(c.resolve(SessionMaker))
                if (
                    c.config.product_hub.inventory_shadow_enabled
                    or c.config.product_hub.inventory_master_enabled
                )
                and (c.config.database_url or "").strip()
                else None
            ),
            master_store=(
                LegacyInventoryShadowBridge(c.resolve(SessionMaker))
                if c.config.product_hub.inventory_master_enabled
                and (c.config.database_url or "").strip()
                else None
            ),
            master_enabled=c.config.product_hub.inventory_master_enabled,
        ),
    )
    container.register(
        ProductBrandService,
        lambda c: ProductBrandService(c.resolve(InventoryService), c.resolve(WixProductsClient)),
    )
    container.register(
        ProductFieldBulkService,
        lambda c: ProductFieldBulkService(c.resolve(InventoryService), c.resolve(WixProductDetailsClient)),
    )

    container.register(
        MarketingIdeasStore,
        lambda c: MarketingIdeasStore(
            default_marketing_ideas_path(),
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            MARKETING_IDEAS_KEY,
        ),
    )
    container.register(
        NotationIdeasStore,
        lambda c: NotationIdeasStore(
            default_notation_ideas_path(),
            c.resolve(SettingKvRepository) if (c.config.database_url or "").strip() else None,
            NOTATION_IDEAS_KEY,
        ),
    )

    # PostgreSQL persistence layer: only register when DATABASE_URL is configured.
    # This keeps local dev/test environments (no DB) working without needing env vars.
    if (container.config.database_url or "").strip():
        container.register(SessionMaker, lambda c: create_session_factory(c.config))
        container.register(
            InventoryV2Service,
            lambda c: InventoryV2Service(
                c.resolve(SessionMaker),
                shadow_enabled=c.config.product_hub.inventory_shadow_enabled,
                master_enabled=c.config.product_hub.inventory_master_enabled,
            ),
        )
        container.register(InventoryCountService, lambda c: InventoryCountService(c.resolve(SessionMaker)))
        container.register(InventoryAlertTaskService, lambda c: InventoryAlertTaskService(c.resolve(SessionMaker)))
        container.register(
            InvoiceInventoryBookingService,
            lambda c: InvoiceInventoryBookingService(c.resolve(SessionMaker)),
        )
        container.register(
            SevdeskInventoryReconciliationService,
            lambda c: SevdeskInventoryReconciliationService(
                c.resolve(SessionMaker),
                c.resolve(PartClient),
                shadow_enabled=c.config.product_hub.inventory_shadow_enabled,
            ),
        )
        container.register(PcRegistryRepository, lambda c: PcRegistryRepository(c.resolve(SessionMaker)))
        container.register(
            PlcShipmentRepository,
            lambda c: PlcShipmentRepository(
                c.resolve(SessionMaker), tenant=":".join(filter(None, (c.config.wix.account_id, c.config.wix.site_id)))
            ),
        )
        container.register(
            SettingKvRepository,
            lambda c: SettingKvRepository(c.resolve(SessionMaker)),
        )
        container.register(
            InvoiceSearchIndexRepository,
            lambda c: InvoiceSearchIndexRepository(c.resolve(SessionMaker)),
        )
        container.register(
            InvoiceSearchIndexService,
            lambda c: InvoiceSearchIndexService(
                c.resolve(InvoiceClient),
                c.resolve(InvoiceSearchIndexRepository),
                c.resolve(SettingKvRepository),
            ),
        )
        container.register(
            ApiSecretRepository,
            lambda c: ApiSecretRepository(c.resolve(SessionMaker)),
        )
        container.register(
            ExpenseCheckRepository,
            lambda c: ExpenseCheckRepository(c.resolve(SessionMaker)),
        )
        container.register(
            ExpensePipelineRepository,
            lambda c: ExpensePipelineRepository(c.resolve(SessionMaker)),
        )
        container.register(
            CustomerAftercareRepository,
            lambda c: CustomerAftercareRepository(c.resolve(SessionMaker)),
        )
        container.register(
            TaxFollowupDispatchRepository,
            lambda c: TaxFollowupDispatchRepository(c.resolve(SessionMaker)),
        )
        container.register(
            TaxFollowupService,
            lambda c: TaxFollowupService(c.resolve(TaxFollowupDispatchRepository)),
        )
