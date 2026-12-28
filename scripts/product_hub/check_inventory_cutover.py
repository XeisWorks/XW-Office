"""Evaluate Product-Hub inventory cutover readiness without changing state.

The command is intentionally read-only and fails closed.  It is suitable for a
deployment/operations gate before a human enables the inventory master flag.

Usage::

    python scripts/product_hub/check_inventory_cutover.py \
        --database-url postgresql://... --shadow-enabled --json

When ``--database-url`` is omitted, the command resolves the connection from
``XW_INVENTORY_DATABASE_URL``, then ``DATABASE_PUBLIC_URL`` and finally
``DATABASE_URL``.  This keeps Railway runs from exposing a DSN in the process
arguments while retaining the explicit argument for local use.

Exit codes: 0 when every readiness check is ``ready``; 2 when any check is
blocked or manual; 1 for configuration/runtime errors.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import json
import os
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from xw_office.services.product_hub.inventory import InventoryV2Service  # noqa: E402
from xw_office.services.product_hub.inventory_opening import OpeningReport, OpeningRow, opening, opening_report  # noqa: E402
from xw_office.services.product_hub.opening_reconciliation import LegacyBalance, reconcile_legacy  # noqa: E402
from xw_office.repositories.settings_kv import SettingKvRepository  # noqa: E402
from xw_office.services.product_hub.sevdesk_feed_checkpoint import resolve_invoice_feed_since  # noqa: E402


def assess_cutover(
    database_url: str,
    *,
    shadow_enabled: bool = False,
    master_enabled: bool = False,
    include_runtime_configuration: bool = True,
) -> dict[str, Any]:
    """Return the same readiness evidence as the web endpoint, without writes."""
    factory = _factory(database_url)
    checks = _legacy_checks(factory, shadow_enabled, master_enabled)
    if include_runtime_configuration:
        checks.extend(_runtime_configuration_checks())
    return _report(factory, checks, shadow_enabled, master_enabled)


def assess_internal_cutover(
    database_url: str, *, master_enabled: bool = False, include_runtime_configuration: bool = True
) -> dict[str, Any]:
    factory = _factory(database_url)
    checks = _internal_runtime() if include_runtime_configuration else []
    report = _report(factory, checks, False, master_enabled)
    checks.append(_feed_check(factory, report["opening_report"]))
    report["eligible"] = all(check["state"] == "ready" for check in checks)
    return report


def _factory(database_url: str) -> sessionmaker[Session]:
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    return sessionmaker(bind=engine, class_=Session, autoflush=False, expire_on_commit=False, future=True)


def _report(
    factory: sessionmaker[Session], checks: list[dict[str, str]], shadow_enabled: bool, master_enabled: bool
) -> dict[str, Any]:
    rows = opening(factory)
    report = opening_report(factory)
    legacy = reconcile_legacy(factory)
    checks.extend(_opening_checks(rows, report, legacy))
    return {
        "master_enabled": master_enabled,
        "shadow_enabled": shadow_enabled,
        "eligible": all(check["state"] == "ready" for check in checks),
        "assessed_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "opening_preview": [row.__dict__ for row in rows],
        "opening_counts": dict(Counter(row.status for row in rows)),
        "opening_report": report,
        "legacy_counts": dict(Counter(item.status for item in legacy)),
        "legacy_balances": [item.__dict__ for item in legacy],
    }


def _legacy_checks(
    factory: sessionmaker[Session], shadow_enabled: bool, master_enabled: bool
) -> list[dict[str, str]]:
    readiness = InventoryV2Service(
        factory, shadow_enabled=shadow_enabled, master_enabled=master_enabled,
    ).cutover_readiness()
    return [
        {"code": check.code, "label": check.label, "state": check.state, "detail": check.detail}
        for check in readiness.checks
    ]


def _opening_checks(
    rows: list[OpeningRow], report: OpeningReport | None, legacy: list[LegacyBalance]
) -> list[dict[str, str]]:
    conflicts = [item for item in legacy if item.status != "exact"]
    review = [row.sku for row in rows if row.status == "review"]
    if report:
        review.extend(report["review"])
        review.extend(report["errors"])
    return [
        {
            "code": "legacy_balance_coverage", "label": "Altbestände",
            "state": "blocked" if conflicts else "ready",
            "detail": f"{len(legacy)} Altbestände · {len(conflicts)} prüfen",
        },
        {
            "code": "opening_preview", "label": "Erstbelegung MAIN",
            "state": "blocked" if review else "ready",
            "detail": f"{len(rows)} Varianten, {sum(bool(row.delta) for row in rows)} Zugänge, "
                      f"{len(review)} prüfen. " + ", ".join(review),
        },
    ]


def _feed_check(factory: sessionmaker[Session], report: OpeningReport | None) -> dict[str, str]:
    settings = SettingKvRepository(factory)
    start = resolve_invoice_feed_since(settings, requested_since=date.min)
    ready = bool(report and report["counts"] and start != date.min)
    return {
        "code": "internal_feed", "label": "Erstbelegung und Verkaufsstichtag",
        "state": "ready" if ready else "blocked",
        "detail": f"Verkäufe ab {start}" if ready else "Erstbelegung oder Verkaufsstichtag fehlt.",
    }


def _internal_runtime() -> list[dict[str, str]]:
    enabled = {"1", "true", "yes", "on"}
    projections = [
        key for key in ("XW_INVENTORY_PROJECT_SEVDESK", "XW_INVENTORY_PROJECT_WIX")
        if os.getenv(key, "").strip().lower() in enabled
    ]
    token = bool(os.getenv("SEVDESK_API_TOKEN", "").strip())
    worker = os.getenv("XW_INVENTORY_WORKER_ACTIVE", "").strip().lower() in enabled
    return [
        {"code": "sales_feed", "label": "sevDesk-Verkaufsabruf", "state": "ready" if token else "blocked",
         "detail": "SEVDESK_API_TOKEN vorhanden" if token else "SEVDESK_API_TOKEN fehlt"},
        {"code": "projections_disabled", "label": "Externe Lagerprojektionen",
         "state": "blocked" if projections else "ready", "detail": ", ".join(projections) or "Aus"},
        {"code": "inventory_worker_service", "label": "Inventar-Worker",
         "state": "ready" if worker else "manual", "detail": "Aktiv markiert" if worker else "Aktivierung prüfen"},
    ]


def assess_runtime_configuration(*, internal: bool = False) -> dict[str, Any]:
    """Return only deployment/runtime checks; no database connection is needed."""
    checks = _internal_runtime() if internal else _runtime_configuration_checks()
    return {
        "master_enabled": False,
        "shadow_enabled": False,
        "eligible": all(check["state"] == "ready" for check in checks),
        "checks": checks,
    }


def _runtime_configuration_checks() -> list[dict[str, str]]:
    """Return credential/service gates without exposing secret values."""
    missing_sevdesk = not str(os.getenv("SEVDESK_API_TOKEN") or "").strip()
    missing_graph = [
        key
        for key in ("MS_GRAPH_TENANT_ID", "MS_GRAPH_CLIENT_ID", "MS_GRAPH_MAILBOX")
        if not str(os.getenv(key) or "").strip()
    ]
    missing = (["SEVDESK_API_TOKEN"] if missing_sevdesk else []) + missing_graph
    missing_wix = [
        key for key in ("WIX_API_KEY", "WIX_SITE_ID")
        if not str(os.getenv(key) or "").strip()
    ]
    worker_active = str(os.getenv("XW_INVENTORY_WORKER_ACTIVE") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    checks = [
        {
            "code": "provider_credentials",
            "label": "sevDesk-/Graph-Zugangsdaten sind gesetzt",
            "state": "blocked" if missing_sevdesk or missing_graph else "ready",
            "detail": (
                "Fehlende Variablen: " + ", ".join(missing)
                if missing
                else "sevDesk- und Graph-Grundkonfiguration ist vorhanden."
            ),
        },
        {
            "code": "channel_projection_credentials",
            "label": "Wix-Bestandsprojektion ist konfiguriert",
            "state": "blocked" if missing_wix else "ready",
            "detail": (
                "Fehlende Variablen: " + ", ".join(missing_wix)
                if missing_wix
                else "Wix-API-Key und Site-ID sind vorhanden."
            ),
        },
        {
            "code": "inventory_worker_service",
            "label": "Separater xw-inventory-worker ist aktiviert",
            "state": "ready" if worker_active else "manual",
            "detail": (
                "Railway-Service xw-inventory-worker ist als aktiv konfiguriert."
                if worker_active
                else "Railway-Service-Aktivierung muss im Deployment nachgewiesen werden."
            ),
        },
    ]
    return checks


def _resolve_database_url(explicit: str = "") -> str:
    """Resolve a database URL without requiring it in process arguments."""
    return (
        str(explicit or "").strip()
        or str(os.getenv("XW_INVENTORY_DATABASE_URL") or "").strip()
        or str(os.getenv("DATABASE_PUBLIC_URL") or "").strip()
        or str(os.getenv("DATABASE_URL") or "").strip()
    )


def _assess(args: argparse.Namespace, parser: argparse.ArgumentParser) -> dict[str, Any]:
    if args.runtime_only:
        return assess_runtime_configuration(internal=args.internal)
    database_url = _resolve_database_url(str(args.database_url))
    if not database_url:
        parser.error("DATABASE_URL/DATABASE_PUBLIC_URL oder --database-url ist erforderlich")
    runtime = not args.skip_runtime_configuration
    if args.internal:
        return assess_internal_cutover(
            database_url, master_enabled=args.master_enabled, include_runtime_configuration=runtime,
        )
    return assess_cutover(
        database_url, shadow_enabled=args.shadow_enabled, master_enabled=args.master_enabled,
        include_runtime_configuration=runtime,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default="")
    parser.add_argument("--shadow-enabled", action="store_true")
    parser.add_argument("--master-enabled", action="store_true")
    parser.add_argument("--internal", action="store_true", help="Interne Lagerführung ohne Kanalprojektionen prüfen")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument(
        "--skip-runtime-configuration",
        action="store_true",
        help="Nur Datenbank-/Cutover-Gates prüfen (für Railway Postgres-Service).",
    )
    parser.add_argument(
        "--runtime-only",
        action="store_true",
        help="Nur Credential-/Worker-Gates prüfen; keine Datenbankverbindung öffnen.",
    )
    args = parser.parse_args()
    try:
        payload = _assess(args, parser)
    except Exception as exc:  # noqa: BLE001 - CLI must expose a stable failure code
        print(f"Cutover-Readiness konnte nicht ermittelt werden: {type(exc).__name__}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"eligible={payload['eligible']} shadow_enabled={payload['shadow_enabled']} master_enabled={payload['master_enabled']}")
        for check in payload["checks"]:
            print(f"[{check['state']}] {check['code']}: {check['detail']}")
    return 0 if payload["eligible"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
