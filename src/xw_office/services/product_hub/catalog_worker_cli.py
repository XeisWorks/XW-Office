"""Periodic Wix-led catalog scan and durable master projection worker.

Default is provider-read-only. Explicit --apply plus per-provider gates permit
processing previously reviewed events. Automatic sevDesk corrections additionally
require --auto-correct and the approved field contract flag.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import time
from collections.abc import Callable

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.config import load_config
from xw_office.core.database import create_session_factory
from xw_office.services.http_client import build_sevdesk_connection
from xw_office.services.product_hub.conflicts.service import ConflictWizardService
from xw_office.services.product_hub.asset_jobs import ProductAssetJobService
from xw_office.services.product_hub.outbox_worker import DEFAULT_MAX_ATTEMPTS, OutboxWorker
from xw_office.models.product_hub_sync import OutboxEvent
from xw_office.services.product_hub.operation_status import worker_heartbeat
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.product_hub.onboarding import ProductOnboardingService
from xw_office.services.product_hub.onboarding_queue import EVENT_TYPE as ONBOARDING_EVENT, OnboardingQueue
from xw_office.services.product_hub.sevdesk_master_projection import EVENT_TYPE as SEVDESK_EVENT, SevdeskMasterProjection
from xw_office.services.product_hub.wix_catalog_edit import EVENT_TYPE as WIX_EVENT, WixCatalogEditService
from xw_office.services.product_hub.wix_snapshot import WixSnapshotService
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.wix.client import WixProductsClient
from xw_office.services.wix.product_details_client import WixProductDetailsClient

logger = logging.getLogger("xw.catalog-worker")


class _CatalogLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        level = {"WARNING": "warn", "CRITICAL": "error"}.get(record.levelname, record.levelname.lower())
        return json.dumps({"level": level, "logger": record.name, "message": super().format(record)})


class _EnvironmentSecrets:
    def get_secret(self, name: str) -> str:
        return os.getenv(name, "")


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() == "true"


def run_cycle(*, wix_scan: Callable[[], object], sevdesk: SevdeskMasterProjection,
              worker: OutboxWorker, conflicts: ConflictWizardService,
              apply: bool, auto_correct: bool, scan: bool = True) -> dict[str, object]:
    """Independent source scans; one provider outage cannot stop durable work."""
    result: dict[str, object] = {}
    if scan:
        try:
            result["wix"] = wix_scan()
        except Exception:
            result["wix"] = {"error": "source_scan_failed"}
        try:
            result["sevdesk"] = sevdesk.enqueue_approved_differences() if auto_correct else sevdesk.scan_differences()
        except Exception:
            result["sevdesk"] = {"error": "source_scan_failed"}
    processed = 0
    if apply:
        delivery = worker.process_once(limit=10, registered_only=True)
        processed = delivery.processed
        result["outbox"] = {"processed": processed, "failed": delivery.failed, "lost_claim": delivery.lost_claim}
    if scan or processed:
        result["conflicts"] = conflicts.scan_low_level_conflicts()
    return result



def audit_outbox(factory: sessionmaker[Session]) -> dict[str, dict[str, int]]:
    """Read-only aggregate cutover evidence; never expose IDs, payloads or errors."""
    now = dt.datetime.now(dt.UTC)
    state = case(
        (OutboxEvent.processed_at.is_not(None), "settled"),
        (OutboxEvent.attempts >= DEFAULT_MAX_ATTEMPTS, "exhausted"),
        (OutboxEvent.claimed_at > now - dt.timedelta(minutes=15), "claimed"),
        (OutboxEvent.available_at > now, "deferred"),
        else_="due",
    )
    families = {
        WIX_EVENT: "reviewed_wix", SEVDESK_EVENT: "reviewed_sevdesk", ONBOARDING_EVENT: "onboarding",
        "product.asset_render_requested": "asset_render", "product.updated": "legacy_compare_only",
        "price.changed": "legacy_compare_only", "conflict.wix_apply": "legacy_requires_new_review",
    }
    counts: dict[str, dict[str, int]] = {}
    with factory() as session:
        rows = session.execute(select(OutboxEvent.event_type, state, func.count()).group_by(OutboxEvent.event_type, state))
        for event_type, status, count in rows:
            group = counts.setdefault(families.get(event_type, "other_not_catalog"), {})
            group[status] = group.get(status, 0) + count
    return counts

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--audit-outbox", action="store_true", help="Read aggregate queue counts; no provider calls or local writes")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--auto-correct", action="store_true")
    parser.add_argument("--render-assets", action="store_true")
    parser.add_argument("--scan-interval", type=int, default=3600)
    parser.add_argument("--poll-interval", type=int, default=60)
    args = parser.parse_args(argv)
    if args.audit_outbox and (args.apply or args.auto_correct or args.render_assets or args.once):
        parser.error("Outbox audit must run alone")
    if args.auto_correct and (not args.apply or not _flag("XW_PRODUCT_HUB_SEVDESK_AUTO_CORRECT")):
        parser.error("Automatic correction requires --apply and XW_PRODUCT_HUB_SEVDESK_AUTO_CORRECT=true")
    if args.render_assets and (not args.apply or not _flag("XW_PRODUCT_HUB_ASSET_WORKER_ENABLED")):
        parser.error("Asset rendering requires --apply and XW_PRODUCT_HUB_ASSET_WORKER_ENABLED=true")
    config = load_config()
    if not (config.database_url or "").strip():
        parser.error("DATABASE_URL required")
    tenant = os.getenv("XW_PRODUCT_HUB_SEVDESK_TENANT_ID", "").strip()
    def sevdesk_enabled() -> bool:
        return args.apply and _flag("XW_PRODUCT_HUB_SEVDESK_PROJECTION_ENABLED") and bool(tenant)
    def wix_enabled() -> bool:
        return args.apply and _flag("XW_PRODUCT_HUB_SYNC_PUSH_ENABLED")
    if args.auto_correct and not sevdesk_enabled():
        parser.error("sevDesk projection and tenant ID must be configured")
    factory = create_session_factory(config)
    if args.audit_outbox:
        print(json.dumps(audit_outbox(factory), sort_keys=True))
        return 0
    wix = WixProductDetailsClient(secret_service=_EnvironmentSecrets())  # type: ignore[arg-type]
    catalog = WixProductsClient(secret_service=_EnvironmentSecrets())  # type: ignore[arg-type]
    snapshot = WixSnapshotService(factory, wix_client=wix, wix_catalog_client=catalog)
    sevdesk = SevdeskMasterProjection(factory, wix=wix, parts=PartClient(build_sevdesk_connection(config)),
        write_enabled=sevdesk_enabled, expected_tenant=tenant,
        gross_price_enabled=lambda: _flag("XW_PRODUCT_HUB_SEVDESK_GROSS_PRICE_VERIFIED"),
        receipt_text_enabled=lambda: _flag("XW_PRODUCT_HUB_SEVDESK_RECEIPT_TEXT_VERIFIED"),
        automatic_enabled=lambda: args.auto_correct and _flag("XW_PRODUCT_HUB_SEVDESK_AUTO_CORRECT"))
    worker = OutboxWorker(factory)
    if wix_enabled():
        worker.register_handler(WIX_EVENT, WixCatalogEditService(factory, wix=wix, write_enabled=wix_enabled).dispatch)
    if sevdesk_enabled():
        worker.register_handler(SEVDESK_EVENT, sevdesk.dispatch)
    def onboarding_enabled() -> bool:
        return wix_enabled() and sevdesk_enabled() and _flag("XW_PRODUCT_HUB_ONBOARDING_ENABLED")
    if onboarding_enabled():
        onboarding = ProductOnboardingService(factory, sevdesk_parts=PartClient(build_sevdesk_connection(config)),
            wix_catalog=catalog, wix_details=wix, sevdesk_configured=bool(config.sevdesk.api_token.strip()),
            sevdesk_tenant_id=tenant, sevdesk_unity_id=os.getenv("XW_PRODUCT_HUB_SEVDESK_UNITY_ID", ""),
            sevdesk_gross_verified=lambda: _flag("XW_PRODUCT_HUB_SEVDESK_GROSS_PRICE_VERIFIED"),
            sevdesk_receipt_text_verified=lambda: _flag("XW_PRODUCT_HUB_SEVDESK_RECEIPT_TEXT_VERIFIED"))
        worker.register_handler(ONBOARDING_EVENT, OnboardingQueue(factory, service=onboarding,
            write_enabled=onboarding_enabled).dispatch)
    if args.render_assets:
        worker.register_handler("product.asset_render_requested", ProductAssetJobService(factory).run)
    conflicts = ConflictWizardService(factory)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_CatalogLogFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    next_scan = 0.0
    while True:
        scan = time.monotonic() >= next_scan
        success = False
        try:
            result = run_cycle(wix_scan=lambda: snapshot.run().as_dict(), sevdesk=sevdesk, worker=worker,
                               conflicts=conflicts, apply=args.apply, auto_correct=args.auto_correct, scan=scan)
            success = not any(isinstance(value, dict) and (value.get("error") or value.get("errors") or value.get("failed") or value.get("lost_claim")) for value in result.values())
            # Log counts only; no provider response or product/tenant details.
            logger.log(logging.INFO if success else logging.ERROR, "Catalog cycle %s", json.dumps({key: {k: len(v) if k == "errors" and isinstance(v, list) else v for k, v in value.items() if isinstance(v, (int, bool)) or k in {"error", "errors"}}
                for key, value in result.items() if isinstance(value, dict)}, default=str))
        except Exception:
            logger.error("Catalog cycle failed; retry on next poll")
        if args.once:
            return int(not success)
        try:
            worker_heartbeat(SettingKvRepository(factory), apply=args.apply, auto_correct=args.auto_correct,
                             render_assets=args.render_assets, poll_interval=args.poll_interval, success=success, scanned=scan)
        except Exception:
            logger.error("Catalog heartbeat unavailable")
        if scan:
            next_scan = time.monotonic() + max(60, args.scan_interval)
        time.sleep(max(10, args.poll_interval))


if __name__ == "__main__":
    raise SystemExit(main())
