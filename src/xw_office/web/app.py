"""Minimal, secure-by-default FastAPI foundation for the Content Studio."""

from __future__ import annotations

import os
import json
import secrets
import tempfile
import uuid
from collections.abc import Generator
from dataclasses import dataclass, field, replace
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

from xw_office import __version__
from xw_office.content import BrandProfile, BrandProfileCatalog
from xw_office.core.config import AppConfig, load_config
from xw_office.core.database import session_scope
from xw_office.models.product_hub_sync import OutboxEvent
from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_drafts import ProductDraftRepository
from xw_office.repositories.product_hub_inventory import InventoryRepository
from xw_office.repositories.product_hub_sharing import SharingRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.repositories.api_secret import ApiSecretRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.http_client import build_sevdesk_connection
from xw_office.services.clearing.gateways import (
    MollieClearingGateway, SevdeskClearingGateway, StripeClearingGateway, WixClearingGateway,
)
from xw_office.services.clearing.service import PaymentClearingService
from xw_office.services.flow_api.refunds import FlowRefundsClient
from xw_office.services.secrets.service import SecretService
from xw_office.services.product_hub.conflicts import ConflictAdviceService, ConflictWizardService
from xw_office.services.product_hub.content_generation import ContentGenerationService
from xw_office.services.product_hub.editing import EditingService
from xw_office.services.product_hub.inventory import InventoryV2Service
from xw_office.services.product_hub.inventory_forecast_refresh import InventoryForecastRefreshService
from xw_office.services.product_hub.sevdesk_history_audit import sevdesk_history_provider_from_connection
from xw_office.services.product_hub.inventory_count import InventoryCountService
from xw_office.services.product_hub.inventory_alert_tasks import InventoryAlertTaskService
from xw_office.services.mailing.service import MailDeliveryService
from xw_office.services.product_hub.onboarding import ProductOnboardingService
from xw_office.services.product_hub.onboarding_queue import OnboardingQueue
from xw_office.services.product_hub.draft_submission import DraftSubmissionService
from xw_office.services.product_hub.onedrive import OneDriveAssetClient
from xw_office.services.product_hub.onedrive_assets import OneDriveAssetService
from xw_office.services.product_hub.asset_jobs import ProductAssetJobService
from xw_office.services.product_hub.cover_templates import CoverTemplateService
from xw_office.services.product_hub.outbox_worker import OutboxWorker
from xw_office.services.product_hub.operation_status import build_sha, operation_status
from xw_office.services.product_hub.sharing import SharingService
from xw_office.services.product_hub.wix_push import WixPushService, wix_push_handler
from xw_office.services.product_hub.wix_catalog_edit import EVENT_TYPE, WixCatalogEditService
from xw_office.services.product_hub.sevdesk_master_projection import EVENT_TYPE as SEVDESK_PROJECTION_EVENT, SevdeskMasterProjection
from xw_office.services.product_hub.sevdesk_article_review import SevdeskArticleReview
from xw_office.web.routers.sevdesk_projection import build_sevdesk_projection_router
from xw_office.web.routers.wix_catalog_edit import build_wix_catalog_edit_router
from xw_office.services.product_hub.wix_snapshot import WixSnapshotService
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.sevdesk.invoice_client import InvoiceClient
from xw_office.services.wix.client import WixOrdersClient, WixProductsClient
from xw_office.services.wix.product_details_client import WixProductDetailsClient
from xw_office.web.routers.conflicts import build_conflicts_router
from xw_office.web.routers.copyright_catalog import build_copyright_catalog_router
from xw_office.web.routers.covers import build_covers_router
from xw_office.web.routers.inventory import build_inventory_router
from xw_office.web.routers.inventory_count import build_inventory_count_router
from xw_office.web.routers.inventory_alert_tasks import build_inventory_alert_task_router
from xw_office.web.routers.products import build_products_router
from xw_office.services.product_hub.catalog_export import CatalogExportService
from xw_office.web.routers.catalog_export import build_catalog_export_router
from xw_office.services.product_hub.layout_assets import ProductLayoutService
from xw_office.web.routers.product_layout import build_product_layout_router
from xw_office.web.routers.share_public import build_share_public_router
from xw_office.web.routers.sharing_admin import build_sharing_admin_router
from xw_office.web.routers.sync import build_sync_router
from xw_office.web.routers.payment_clearing import ClearingRunCoordinator, build_clearing_router
from xw_office.web.routers.order_mail import build_order_mail_router
from xw_office.web.routers.copilot_case import build_copilot_case_router
from xw_office.repositories.customer_aftercare import CustomerAftercareRepository
from xw_office.web.routers.copilot_coupon import build_copilot_coupon_router
from xw_office.web.routers.copilot_print import build_copilot_print_router
from xw_office.services.invoice_processing.order_mail import ORDER_MAILBOX

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_bearer = HTTPBearer(auto_error=False)


class _EnvSecretSource:
    """Minimal ``SecretService``-shaped adapter reading straight from the process
    environment — this lean web service has no DB-backed encrypted secret store
    (that's desktop-only, see ``services/secrets/service.py``), and deliberately does
    *not* fall back to bare ``os.getenv`` inside ``WixProductDetailsClient`` itself
    (that was tried and reverted: it made the *shared* client's "no credentials"
    behavior depend on ambient env vars, breaking tests and risking picking up the
    wrong tenant's Wix credentials for any other caller constructed without this
    adapter). Passing this in explicitly keeps that opt-in and web-service-local."""

    def get_secret(self, name: str) -> str:
        return os.getenv(name, "").strip()


def _env_flag(name: str, *, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "ja", "on"}


def _print_station_tokens() -> dict[str, str]:
    try:
        value = json.loads(os.getenv("XW_COPILOT_PRINT_STATION_TOKENS", "{}"))
        return {key: token for key, token in value.items() if isinstance(token, str)} if isinstance(value, dict) else {}
    except ValueError:
        return {}


@dataclass(frozen=True)
class ContentWebSettings:
    """Small environment boundary for the Phase-1 web service."""

    bootstrap_token: str = ""
    copyright_catalog_read_token: str = ""
    public_url: str = "http://127.0.0.1:8000"
    environment: str = "development"
    brand_config_path: Path = _REPOSITORY_ROOT / "config" / "content_brands.yaml"
    #: Railway's internal Postgres URL. Empty means "no DB" — Product Hub endpoints
    #: then fail closed with 503, same pattern as the bootstrap token below.
    database_url: str = ""
    #: Kill switch independent of code changes; see docs/product_hub/ build-plan §4.
    #: Defaults to on *given* a configured database_url, since PR07 is the first
    #: consumer of `product_hub.catalog_read_enabled` — the desktop AppConfig's own
    #: copy of this flag (core/config.py) defaults to off for the same reason in
    #: reverse: nothing read it before this PR existed.
    product_hub_catalog_read_enabled: bool = True
    #: Separate kill switch for the PR09 edit API (PATCH/POST/PUT/DELETE routes) —
    #: defaults to *off*, unlike the read flag above, since this is the first
    #: write-capable HTTP surface this service exposes. Flip on deliberately once the
    #: WebUI editing flow has been exercised against a real deploy.
    product_hub_edit_enabled: bool = False
    #: PR11: gates WixPushService actually calling Wix (patch_product_field_with_
    #: conflict_detection). Defaults off, same reasoning as product_hub_edit_enabled —
    #: this is the first outbound-write channel this service has. When off,
    #: push_product() is a pure no-op (no HTTP calls), which is what the outbox
    #: worker needs so disabled-push events still resolve to a clean terminal state
    #: instead of retrying forever.
    sync_push_enabled: bool = False
    #: Conflict Wizard read UI is independently deployable. Scans and mutations have
    #: separate switches so the queue can be inspected safely before enabling work.
    conflict_wizard_enabled: bool = False
    conflict_scan_enabled: bool = False
    conflict_channel_apply_enabled: bool = False
    #: PR15 remains opt-in. The readiness screen may report these flags, but cannot
    #: enable the master through HTTP.
    inventory_shadow_enabled: bool = False
    inventory_master_enabled: bool = False
    #: Built PR08 React/PWA bundle (`npm run build` output of web/product-hub/).
    #: Served same-origin at /app/ when present; absent in plain-API deployments
    #: and in most local dev setups, where the mount below is simply skipped.
    product_hub_web_dist: Path = _REPOSITORY_ROOT / "web" / "product-hub" / "dist"
    flow_clearing_secret: str = ""
    flow_clearing_database_url: str = ""
    flow_clearing_read_enabled: bool = False
    flow_clearing_write_enabled: bool = False
    order_mail_token: str = ""
    order_mail_status_read_token: str = ""
    copilot_order_mail_assign_token: str = field(default="", repr=False)
    copilot_case_read_token: str = ""
    copilot_redelivery_token: str = field(default="", repr=False)
    copilot_redelivery_enabled: bool = False
    copilot_print_enabled: bool = False
    copilot_print_user_token: str = field(default="", repr=False)
    copilot_print_station_tokens: dict[str, str] = field(default_factory=dict, repr=False)
    order_mail_mailbox: str = ORDER_MAILBOX

    @classmethod
    def from_environment(cls) -> "ContentWebSettings":
        return cls(
            bootstrap_token=os.getenv("XW_CONTENT_BOOTSTRAP_TOKEN", "").strip(),
            copyright_catalog_read_token=os.getenv("XW_COPYRIGHT_CATALOG_READ_TOKEN", "").strip(),
            public_url=os.getenv("XW_CONTENT_PUBLIC_URL", "http://127.0.0.1:8000").strip(),
            environment=os.getenv("XW_CONTENT_ENVIRONMENT", "development").strip(),
            database_url=os.getenv("DATABASE_URL", "").strip(),
            product_hub_catalog_read_enabled=_env_flag(
                "XW_PRODUCT_HUB_CATALOG_READ_ENABLED", default=True
            ),
            product_hub_edit_enabled=_env_flag("XW_PRODUCT_HUB_EDIT_ENABLED", default=False),
            sync_push_enabled=_env_flag("XW_PRODUCT_HUB_SYNC_PUSH_ENABLED", default=False),
            conflict_wizard_enabled=_env_flag(
                "XW_PRODUCT_HUB_CONFLICT_WIZARD_ENABLED", default=False
            ),
            conflict_scan_enabled=_env_flag("XW_PRODUCT_HUB_CONFLICT_SCAN_ENABLED", default=False),
            conflict_channel_apply_enabled=_env_flag(
                "XW_PRODUCT_HUB_CONFLICT_CHANNEL_APPLY_ENABLED", default=False
            ),
            inventory_shadow_enabled=_env_flag(
                "XW_PRODUCT_HUB_INVENTORY_SHADOW_ENABLED", default=False
            ),
            inventory_master_enabled=_env_flag(
                "XW_PRODUCT_HUB_INVENTORY_MASTER_ENABLED", default=False
            ),
            product_hub_web_dist=Path(
                os.getenv("XW_PRODUCT_HUB_WEB_DIST", "").strip()
                or (_REPOSITORY_ROOT / "web" / "product-hub" / "dist")
            ),
            flow_clearing_secret=os.getenv("XW_FLOW_CLEARING_SECRET", "").strip(),
            flow_clearing_database_url=os.getenv("XW_FLOW_CLEARING_DATABASE_URL", "").strip(),
            flow_clearing_read_enabled=_env_flag("XW_FLOW_CLEARING_READ_ENABLED", default=False),
            flow_clearing_write_enabled=_env_flag("XW_FLOW_CLEARING_WRITE_ENABLED", default=False),
            order_mail_token=os.getenv("XW_ORDER_MAIL_ADDIN_TOKEN", "").strip(),
            order_mail_status_read_token=os.getenv("XW_ORDER_MAIL_STATUS_READ_TOKEN", "").strip(),
            copilot_order_mail_assign_token=os.getenv("XW_COPILOT_ORDER_MAIL_ASSIGN_TOKEN", "").strip(),
            copilot_case_read_token=os.getenv("XW_COPILOT_CASE_READ_TOKEN", "").strip(),
            copilot_redelivery_token=os.getenv("XW_COPILOT_REDELIVERY_TOKEN", "").strip(),
            copilot_redelivery_enabled=_env_flag("XW_COPILOT_REDELIVERY_ENABLED", default=False),
            copilot_print_enabled=_env_flag("XW_COPILOT_PRINT_ENABLED", default=False),
            copilot_print_user_token=os.getenv("XW_COPILOT_PRINT_USER_TOKEN", "").strip(),
            copilot_print_station_tokens=_print_station_tokens(),
            order_mail_mailbox=os.getenv("MS_GRAPH_ORDER_MAILBOX", ORDER_MAILBOX).strip().lower(),
        )


class _SPAStaticFiles(StaticFiles):
    """Serves the built PR08 bundle, falling back to index.html for client-side
    routes (e.g. /app/products/<id>) so React Router - not a 404 - handles them."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                return await super().get_response("index.html", scope)
            raise


def _landing_page(settings: ContentWebSettings) -> str:
    protected = "konfiguriert" if settings.bootstrap_token else "noch nicht konfiguriert"
    return f"""<!doctype html>
<html lang=\"de\">
<head>
  <meta charset=\"utf-8\">
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
  <title>XeisWorks Content Studio</title>
  <style>
    :root {{ color-scheme: light; font-family: Inter, system-ui, sans-serif; }}
    body {{ margin: 0; background: #f4f1ea; color: #20221f; }}
    main {{ max-width: 44rem; margin: 0 auto; padding: 12vh 1.25rem 3rem; }}
    .eyebrow {{ color: #6a5224; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; }}
    h1 {{ font-size: clamp(2.2rem, 9vw, 4.5rem); line-height: .96; margin: .4rem 0 1.25rem; }}
    p {{ font-size: 1.08rem; line-height: 1.65; }}
    .card {{ margin-top: 2rem; padding: 1.25rem; border: 1px solid #d6cbb6; border-radius: 1rem;
             background: rgba(255,255,255,.72); box-shadow: 0 .8rem 2.5rem rgba(64,48,20,.08); }}
    .status {{ display: inline-block; padding: .35rem .7rem; border-radius: 999px;
               background: #dcebd8; color: #244d27; font-weight: 700; }}
    a {{ color: #664814; }}
  </style>
</head>
<body>
  <main>
    <div class=\"eyebrow\">Phase 1 · Web-Fundament</div>
    <h1>XeisWorks<br>Content Studio</h1>
    <p>Die gemeinsame Weboberfläche für Content-Anlässe, Entwürfe und spätere Freigaben wird
       schrittweise aufgebaut. Operative Rechnungs- und Druckabläufe bleiben in XW-Office Desktop.</p>
    <section class=\"card\">
      <span class=\"status\">Dienst aktiv</span>
      <p>Der öffentliche Dienst enthält noch keine Geschäftsdaten. Der vorläufige API-Schutz ist
         <strong>{protected}</strong>.</p>
      <a href=\"/health\">Technischen Healthcheck öffnen</a>
    </section>
  </main>
</body>
</html>"""


def create_app(settings: ContentWebSettings | None = None) -> FastAPI:
    """Create an isolated app instance for Railway and tests."""
    resolved = settings or ContentWebSettings.from_environment()
    catalog = BrandProfileCatalog(resolved.brand_config_path)
    app = FastAPI(
        title="XeisWorks Content Studio API",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def require_bootstrap_token(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    ) -> None:
        expected = resolved.bootstrap_token
        if not expected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Content API protection is not configured",
            )
        supplied = credentials.credentials if credentials is not None else ""
        if (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not secrets.compare_digest(supplied, expected)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing bearer token",
                headers={"WWW-Authenticate": "Bearer"},
            )

    def require_copyright_catalog_token(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    ) -> None:
        expected = resolved.copyright_catalog_read_token
        if not expected:
            raise HTTPException(503, "Copyright catalog access is not configured")
        supplied = credentials.credentials if credentials is not None else ""
        if (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not secrets.compare_digest(supplied, expected)
        ):
            raise HTTPException(401, "Invalid or missing bearer token")

    # -- Product Hub (PR07): DB session factory, gated by database_url + the kill switch --

    _engine = (
        create_engine(resolved.database_url, pool_pre_ping=True, future=True)
        if resolved.database_url
        else None
    )
    _session_factory: sessionmaker[Session] | None = (
        sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False, future=True)
        if _engine is not None
        else None
    )

    def get_database_session_factory() -> sessionmaker[Session]:
        assert _session_factory is not None  # guarded by require_product_hub_enabled
        return _session_factory

    def require_product_hub_enabled() -> None:
        if _session_factory is None or not resolved.product_hub_catalog_read_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Product Hub API is not configured/enabled",
            )

    def get_product_repo() -> Generator[ProductHubRepository, None, None]:
        assert _session_factory is not None  # guarded by require_product_hub_enabled above
        with session_scope(_session_factory) as session:
            yield ProductHubRepository(session)

    def get_product_draft_repo() -> Generator[ProductDraftRepository, None, None]:
        assert _session_factory is not None  # guarded by require_product_hub_enabled above
        with session_scope(_session_factory) as session:
            yield ProductDraftRepository(session)

    def get_onedrive_assets() -> OneDriveAssetService:
        if _session_factory is None:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="OneDrive asset access is not configured")
        try:
            return OneDriveAssetService(_session_factory, OneDriveAssetClient.from_environment())
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="OneDrive asset access is not configured") from exc

    _asset_job_service = ProductAssetJobService(_session_factory) if _session_factory is not None else None

    def get_asset_jobs() -> ProductAssetJobService:
        if _asset_job_service is None:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="Product asset jobs are not configured")
        return _asset_job_service

    def get_cover_templates() -> CoverTemplateService:
        try:
            return CoverTemplateService.from_environment()
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="Cover templates are not configured") from exc

    def get_editing_service() -> EditingService:
        assert _session_factory is not None  # guarded by require_product_hub_enabled above
        return EditingService(_session_factory)

    def require_product_hub_edit_enabled() -> None:
        if not resolved.product_hub_edit_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Product Hub edit API is not enabled",
            )

    _content_generation_service = ContentGenerationService(
        api_key=_EnvSecretSource().get_secret("OPENAI_API_KEY"),
        gemini_api_key=_EnvSecretSource().get_secret("GEMINI_API_KEY"),
        openai_model=_EnvSecretSource().get_secret("PRODUCT_HUB_OPENAI_MODEL"),
        gemini_model=_EnvSecretSource().get_secret("PRODUCT_HUB_GEMINI_MODEL"),
    )

    def get_content_generation_service() -> ContentGenerationService:
        return _content_generation_service

    _runtime_config = load_config()
    _sevdesk_parts = PartClient(build_sevdesk_connection(_runtime_config))
    _onboarding_wix_details = WixProductDetailsClient(secret_service=_EnvSecretSource())  # type: ignore[arg-type]
    _onboarding_wix_catalog = WixProductsClient(secret_service=_EnvSecretSource())  # type: ignore[arg-type]
    _onboarding_service = (
        ProductOnboardingService(
            _session_factory,
            sevdesk_parts=_sevdesk_parts,
            wix_catalog=_onboarding_wix_catalog,
            wix_details=_onboarding_wix_details,
            sevdesk_configured=bool(_runtime_config.sevdesk.api_token.strip()),
            sevdesk_tenant_id=os.getenv("XW_PRODUCT_HUB_SEVDESK_TENANT_ID", ""),
            sevdesk_unity_id=os.getenv("XW_PRODUCT_HUB_SEVDESK_UNITY_ID", ""),
            sevdesk_gross_verified=lambda: os.getenv("XW_PRODUCT_HUB_SEVDESK_GROSS_PRICE_VERIFIED", "").lower() == "true",
            sevdesk_receipt_text_verified=lambda: os.getenv("XW_PRODUCT_HUB_SEVDESK_RECEIPT_TEXT_VERIFIED", "").lower() == "true",
        )
        if _session_factory is not None
        else None
    )

    def get_onboarding_service() -> ProductOnboardingService:
        assert _onboarding_service is not None
        return _onboarding_service

    def get_onboarding_queue() -> OnboardingQueue:
        assert _session_factory is not None and _onboarding_service is not None
        return OnboardingQueue(_session_factory, service=_onboarding_service,
            write_enabled=lambda: resolved.sync_push_enabled
            and os.getenv("XW_PRODUCT_HUB_ONBOARDING_ENABLED", "").lower() == "true"
            and os.getenv("XW_PRODUCT_HUB_SEVDESK_PROJECTION_ENABLED", "").lower() == "true"
            and bool(os.getenv("XW_PRODUCT_HUB_SEVDESK_TENANT_ID", "").strip()))

    def get_draft_submission() -> DraftSubmissionService:
        assert _session_factory is not None
        return DraftSubmissionService(_session_factory, queue=get_onboarding_queue(),
            verify_source=lambda drive, item, etag: get_onedrive_assets().verify_draft_source(drive, item, etag))

    app.include_router(
        build_products_router(
            get_product_repo,
            get_editing_service,
            require_product_hub_edit_enabled,
            get_content_generation_service,
            get_onboarding_service,
            get_product_draft_repo,
            get_onedrive_assets,
            get_asset_jobs,
            get_onboarding_queue,
            get_draft_submission,
            wix_read=lambda external_id: _wix_client.get_product_raw(external_id),
        ),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)],
    )
    app.include_router(
        build_copyright_catalog_router(get_product_repo),
        dependencies=[Depends(require_copyright_catalog_token), Depends(require_product_hub_enabled)],
    )
    def get_catalog_export_service() -> CatalogExportService:
        assert _session_factory is not None
        return CatalogExportService(_session_factory)

    app.include_router(build_catalog_export_router(get_catalog_export_service, require_product_hub_edit_enabled),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)])
    def get_product_layout_service() -> ProductLayoutService:
        assert _session_factory is not None
        return ProductLayoutService(_session_factory)

    app.include_router(build_product_layout_router(get_product_layout_service, get_cover_templates, get_asset_jobs, require_product_hub_edit_enabled),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)])
    app.include_router(
        build_covers_router(get_cover_templates),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)],
    )

    # -- Product Hub (PR11): Wix push + outbox worker --------------------------------

    _wix_client = WixProductDetailsClient(secret_service=_EnvSecretSource())  # type: ignore[arg-type]
    _wix_catalog_client = WixProductsClient(secret_service=_EnvSecretSource())  # type: ignore[arg-type]
    _wix_push_service = (
        WixPushService(
            _session_factory,
            wix_client=_wix_client,
            push_enabled=lambda: resolved.sync_push_enabled,
        )
        if _session_factory is not None
        else None
    )
    _outbox_worker = OutboxWorker(_session_factory) if _session_factory is not None else None
    _catalog_edit = (
        WixCatalogEditService(_session_factory, wix=_wix_client, write_enabled=lambda: resolved.sync_push_enabled)
        if _session_factory is not None else None
    )
    if _outbox_worker is not None and _catalog_edit is not None:
        _outbox_worker.register_handler(EVENT_TYPE, _catalog_edit.dispatch)

    _sevdesk_projection = (
        SevdeskMasterProjection(
            _session_factory, wix=_wix_client, parts=_sevdesk_parts,
            write_enabled=lambda: (os.getenv("XW_PRODUCT_HUB_SEVDESK_PROJECTION_ENABLED", "").lower() == "true"
                                   and bool(os.getenv("XW_PRODUCT_HUB_SEVDESK_TENANT_ID", "").strip())),
            gross_price_enabled=lambda: os.getenv("XW_PRODUCT_HUB_SEVDESK_GROSS_PRICE_VERIFIED", "").lower() == "true",
            receipt_text_enabled=lambda: os.getenv("XW_PRODUCT_HUB_SEVDESK_RECEIPT_TEXT_VERIFIED", "").lower() == "true",
            automatic_enabled=lambda: os.getenv("XW_PRODUCT_HUB_SEVDESK_AUTO_CORRECT", "").lower() == "true",
            expected_tenant=os.getenv("XW_PRODUCT_HUB_SEVDESK_TENANT_ID", "").strip(),
        ) if _session_factory is not None else None
    )
    if _outbox_worker is not None and _sevdesk_projection is not None:
        _outbox_worker.register_handler(SEVDESK_PROJECTION_EVENT, _sevdesk_projection.dispatch)

    if _outbox_worker is not None and _wix_push_service is not None:
        assert _session_factory is not None  # both constructed only when this holds
        _handler_repo = ProductHubRepository(_session_factory)
        _handler = wix_push_handler(_wix_push_service, _handler_repo)
        _outbox_worker.register_handler("product.updated", _handler)
        _outbox_worker.register_handler("price.changed", _handler)
    if _outbox_worker is not None and _asset_job_service is not None:
        _outbox_worker.register_handler("product.asset_render_requested", _asset_job_service.run)

    # -- Conflict Wizard (CW00-CW07): durable workflow over low-level drift --------

    _conflict_service = (
        ConflictWizardService(_session_factory, wix_preview=_catalog_edit.preview if _catalog_edit else None) if _session_factory is not None else None
    )
    _conflict_advice_service = ConflictAdviceService(
        api_key=_EnvSecretSource().get_secret("OPENAI_API_KEY"),
        model=os.getenv("XW_PRODUCT_HUB_CONFLICT_AI_MODEL", "gpt-4.1-mini").strip()
        or "gpt-4.1-mini",
    )
    _wix_snapshot_service = (
        WixSnapshotService(
            _session_factory, wix_client=_wix_client, wix_catalog_client=_wix_catalog_client
        )
        if _session_factory is not None
        else None
    )

    if (
        _outbox_worker is not None
        and _wix_push_service is not None
        and _conflict_service is not None
    ):

        def _handle_wizard_wix(event: OutboxEvent) -> None:
            # Legacy events lack the immutable revision-bound catalog job.
            # Classify them for fresh human review; never replay their writes.
            _conflict_service.fail_wix_action(event, "Legacy Wix action requires renewed review")

        _outbox_worker.register_handler("conflict.wix_apply", _handle_wizard_wix)

    def require_conflict_wizard_enabled() -> None:
        if not resolved.conflict_wizard_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Conflict Wizard is not enabled",
            )

    def require_conflict_scan_enabled() -> None:
        if not resolved.conflict_scan_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Conflict scan is not enabled",
            )

    def get_conflict_service() -> ConflictWizardService:
        assert _conflict_service is not None
        return _conflict_service

    def get_wix_snapshot_service() -> WixSnapshotService:
        assert _wix_snapshot_service is not None
        return _wix_snapshot_service

    def conflict_channel_apply_enabled() -> bool:
        return resolved.conflict_channel_apply_enabled and resolved.sync_push_enabled

    def get_conflict_advice_service() -> ConflictAdviceService:
        return _conflict_advice_service

    def get_wix_catalog_client() -> WixProductsClient:
        return _wix_catalog_client

    def get_wix_details_client() -> WixProductDetailsClient:
        return _wix_client

    app.include_router(
        build_conflicts_router(
            get_conflict_service,
            get_wix_snapshot_service,
            require_conflict_scan_enabled,
            require_product_hub_edit_enabled,
            conflict_channel_apply_enabled,
            get_conflict_advice_service,
            get_wix_catalog_client,
            get_wix_details_client,
        ),
        dependencies=[
            Depends(require_bootstrap_token),
            Depends(require_product_hub_enabled),
            Depends(require_conflict_wizard_enabled),
        ],
    )

    def get_sync_repo() -> Generator[SyncRepository, None, None]:
        assert _session_factory is not None  # guarded by require_product_hub_enabled below
        with session_scope(_session_factory) as session:
            yield SyncRepository(session)

    def get_outbox_worker() -> OutboxWorker:
        assert _outbox_worker is not None  # guarded by require_product_hub_enabled below
        return _outbox_worker

    def resolve_sync_conflict(conflict_id: uuid.UUID, resolution: str) -> None:
        assert _wix_push_service is not None  # guarded by require_product_hub_enabled below
        _wix_push_service.resolve_conflict(conflict_id, resolution=resolution)

    app.include_router(
        build_sync_router(get_sync_repo, get_outbox_worker, resolve_sync_conflict),
        dependencies=[
            Depends(require_bootstrap_token),
            Depends(require_product_hub_enabled),
            Depends(require_product_hub_edit_enabled),
        ],
    )

    def get_catalog_edit_service() -> WixCatalogEditService:
        assert _catalog_edit is not None
        return _catalog_edit

    app.include_router(
        build_wix_catalog_edit_router(get_catalog_edit_service, get_outbox_worker),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled),
                      Depends(require_product_hub_edit_enabled)],
    )

    def get_sevdesk_projection_service() -> SevdeskMasterProjection:
        assert _sevdesk_projection is not None
        return _sevdesk_projection

    def get_sevdesk_article_review() -> SevdeskArticleReview:
        assert _session_factory is not None
        return SevdeskArticleReview(_session_factory, parts=_sevdesk_parts, wix=_wix_catalog_client,
                                    expected_tenant=os.getenv("XW_PRODUCT_HUB_SEVDESK_TENANT_ID", "").strip())

    app.include_router(
        build_sevdesk_projection_router(get_sevdesk_projection_service, get_outbox_worker,
                                        _conflict_service.scan_low_level_conflicts if _conflict_service else None,
                                        get_sevdesk_article_review),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled),
                      Depends(require_product_hub_edit_enabled)],
    )

    # -- Product Hub (PR12): dealer sharing -------------------------------------------

    def get_sharing_service() -> SharingService:
        assert _session_factory is not None  # guarded by require_product_hub_enabled below
        return SharingService(
            ProductHubRepository(_session_factory), SharingRepository(_session_factory)
        )

    app.include_router(
        build_sharing_admin_router(get_sharing_service, public_base_url=resolved.public_url),
        dependencies=[
            Depends(require_bootstrap_token),
            Depends(require_product_hub_enabled),
            Depends(require_product_hub_edit_enabled),
        ],
    )
    app.include_router(
        build_share_public_router(get_sharing_service),
        dependencies=[Depends(require_product_hub_enabled)],
    )

    # -- Product Hub (PR13/PR14): Inventory V2 shadow mode ----------------------------

    def get_inventory_repo() -> Generator[InventoryRepository, None, None]:
        assert _session_factory is not None  # guarded by require_product_hub_enabled below
        with session_scope(_session_factory) as session:
            yield InventoryRepository(session)

    def get_inventory_service() -> InventoryV2Service:
        assert _session_factory is not None  # guarded by require_product_hub_enabled below
        return InventoryV2Service(
            _session_factory,
            public_base_url=resolved.public_url,
            shadow_enabled=resolved.inventory_shadow_enabled,
            master_enabled=resolved.inventory_master_enabled,
        )

    _forecast_refresh_service = (
        InventoryForecastRefreshService(
            _session_factory,
            sevdesk_history_provider_from_connection(build_sevdesk_connection(_runtime_config)),
        )
        if _session_factory is not None
        else None
    )

    def get_forecast_refresh_service() -> InventoryForecastRefreshService:
        assert _forecast_refresh_service is not None
        return _forecast_refresh_service

    app.include_router(
        build_inventory_router(
            get_inventory_repo,
            get_inventory_service,
            require_product_hub_edit_enabled,
            get_forecast_refresh_service if _forecast_refresh_service is not None else None,
        ),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)],
    )
    app.include_router(
        build_inventory_count_router(
            lambda: InventoryCountService(get_database_session_factory()),
            require_product_hub_edit_enabled,
        ),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)],
    )
    app.include_router(
        build_inventory_alert_task_router(
            lambda: InventoryAlertTaskService(get_database_session_factory()),
            lambda: MailDeliveryService(),
            require_product_hub_edit_enabled,
        ),
        dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)],
    )

    if resolved.product_hub_web_dist.is_dir():
        app.mount(
            "/app",
            _SPAStaticFiles(directory=resolved.product_hub_web_dist, html=True),
            name="product-hub-web",
        )

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def landing() -> str:
        return _landing_page(resolved)

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": "xw-content-web",
            "version": __version__,
            "build_sha": build_sha(),
        }

    @app.get("/api/v1/product-hub/operations", dependencies=[Depends(require_bootstrap_token), Depends(require_product_hub_enabled)])
    def product_hub_operations() -> dict[str, object]:
        try:
            return operation_status(get_database_session_factory())
        except Exception:
            raise HTTPException(503, "Product Hub operation status unavailable") from None

    @app.get(
        "/api/v1/content/brands",
        response_model=list[BrandProfile],
        dependencies=[Depends(require_bootstrap_token)],
    )
    def list_brands() -> tuple[BrandProfile, ...]:
        return catalog.load()

    _register_clearing(app, resolved)
    _register_customer_services(app, resolved, _CustomerServices(_session_factory, _runtime_config, _wix_client))
    return app


def _register_clearing(app: FastAPI, resolved: ContentWebSettings) -> None:
    clearing_engine = (
        create_engine(resolved.flow_clearing_database_url, pool_pre_ping=True, future=True)
        if resolved.flow_clearing_database_url else None
    )
    clearing_session_factory: sessionmaker[Session] | None = (
        sessionmaker(bind=clearing_engine, autoflush=False, expire_on_commit=False, future=True)
        if clearing_engine is not None else None
    )

    def create_clearing_service() -> PaymentClearingService:
        if clearing_session_factory is None:
            raise RuntimeError("Clearing database is not configured")
        config = replace(load_config(), database_url=resolved.flow_clearing_database_url)
        secret_service = SecretService(config, ApiSecretRepository(clearing_session_factory))
        repo = SettingKvRepository(clearing_session_factory)
        stripe_key = secret_service.get_secret("STRIPE_SECRET_KEY") or secret_service.get_secret("STRIPE_API_KEY")
        return PaymentClearingService(
            repo,
            stripe=StripeClearingGateway(stripe_key),
            mollie=MollieClearingGateway(secret_service.get_secret("MOLLIE_OAUTH_TOKEN"), settings_repo=repo),
            wix=WixClearingGateway(secret_service.get_secret("WIX_API_KEY"), secret_service.get_secret("WIX_SITE_ID")),
            sevdesk=SevdeskClearingGateway(build_sevdesk_connection(
                config, api_token=secret_service.get_secret("SEVDESK_API_TOKEN"),
            )),
            refunds=FlowRefundsClient(config, secret_service),
            history_dir=Path(tempfile.gettempdir()) / "xw-office-clearing-runs",
            sepa_lookback_days=config.clearing.sepa_lookback_days,
            b2b_year_prefixes=config.clearing.b2b_year_prefixes,
        )

    clearing_coordinator = (
        ClearingRunCoordinator(SettingKvRepository(clearing_session_factory), create_clearing_service)
        if clearing_session_factory is not None else None
    )
    app.include_router(build_clearing_router(
        clearing_coordinator,
        secret=resolved.flow_clearing_secret,
        read_enabled=resolved.flow_clearing_read_enabled,
        write_enabled=resolved.flow_clearing_write_enabled,
    ))


@dataclass(frozen=True)
class _CustomerServices:
    session_factory: sessionmaker[Session] | None
    runtime_config: AppConfig
    wix_client: WixProductDetailsClient


def _register_customer_services(app: FastAPI, resolved: ContentWebSettings, services: _CustomerServices) -> None:
    session_factory = services.session_factory
    runtime_config = services.runtime_config
    wix_client = services.wix_client
    if resolved.order_mail_token or resolved.order_mail_status_read_token or resolved.copilot_order_mail_assign_token:
        app.include_router(build_order_mail_router(
            OrderMailRepository(session_factory) if session_factory is not None else None,
            WixOrdersClient(secret_service=_EnvSecretSource()),  # type: ignore[arg-type]
            InvoiceClient(build_sevdesk_connection(runtime_config)),
            token=resolved.order_mail_token,
            public_url=resolved.public_url,
            mailbox=resolved.order_mail_mailbox,
            status_read_token=resolved.order_mail_status_read_token,
            copilot_assign_token=resolved.copilot_order_mail_assign_token,
        ))
    if resolved.copilot_case_read_token:
        app.include_router(build_copilot_case_router(
            WixOrdersClient(secret_service=_EnvSecretSource()),  # type: ignore[arg-type]
            InvoiceClient(build_sevdesk_connection(runtime_config)),
            OrderMailRepository(session_factory) if session_factory is not None else None,
            token=resolved.copilot_case_read_token, mailbox=resolved.order_mail_mailbox,
            invoice_base_url=runtime_config.sevdesk.base_url,
            aftercare=CustomerAftercareRepository(session_factory)
                if session_factory is not None and resolved.copilot_redelivery_enabled else None,
            redelivery_token=resolved.copilot_redelivery_token,
            session_factory=session_factory,
            products=ProductHubRepository(session_factory) if session_factory is not None else None,
            site_id=runtime_config.wix.site_id, shipping_tenant=runtime_config.wix.shipping_tenant,
            read_storefront=lambda external_id: wix_client.get_product_raw(external_id),
            search_storefront=wix_client.search_catalog_products,
        ))
    coupon_token = os.getenv("XW_COPILOT_COUPON_TOKEN", "").strip()
    if coupon_token:
        app.include_router(build_copilot_coupon_router(
            token=coupon_token, api_key=os.getenv("WIX_API_KEY", ""), site_id=os.getenv("WIX_SITE_ID", ""),
            read_product=wix_client.get_product_raw,
        ))
    if resolved.copilot_print_user_token or resolved.copilot_print_station_tokens:
        app.include_router(build_copilot_print_router(
            session_factory, enabled=resolved.copilot_print_enabled, user_token=resolved.copilot_print_user_token,
            station_tokens=resolved.copilot_print_station_tokens,
        ))
app = create_app()
