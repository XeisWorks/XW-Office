"""Secret-free Product Hub operation status for API and catalog worker."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session, sessionmaker

from xw_office.repositories.settings_kv import SettingKvRepository

HEARTBEAT_KEY = "product_hub.catalog_worker.heartbeat"


def build_sha() -> str:
    value = os.getenv("RAILWAY_GIT_COMMIT_SHA", "").strip().lower()
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else "unknown"


def _enabled(name: str) -> bool:
    return os.getenv(name, "").strip().casefold() == "true"


def worker_heartbeat(repo: SettingKvRepository, *, apply: bool, auto_correct: bool,
                     render_assets: bool, poll_interval: int, success: bool,
                     scanned: bool) -> None:
    previous: dict[str, Any] = {}
    try:
        value = json.loads(repo.get_value_json(HEARTBEAT_KEY) or "{}")
        if isinstance(value, dict):
            previous = value
    except ValueError:
        pass
    now = dt.datetime.now(dt.UTC).isoformat()
    repo.set_value_json(HEARTBEAT_KEY, json.dumps({
        "at": now, "build_sha": build_sha(), "success": success,
        "last_scan_at": now if scanned else previous.get("last_scan_at"),
        "last_scan_success": success if scanned else previous.get("last_scan_success"),
        "poll_interval": max(10, poll_interval),
        "apply": apply, "auto_correct": auto_correct, "render_assets": render_assets,
    }))


def operation_status(factory: sessionmaker[Session]) -> dict[str, Any]:
    with factory() as session:
        bind = session.get_bind()
        revisions = list(session.scalars(text("SELECT version_num FROM alembic_version"))) if inspect(bind).has_table("alembic_version") else []
        raw, _ = SettingKvRepository(session).get_value_json_with_updated_at(HEARTBEAT_KEY)
    worker: dict[str, Any] = {"state": "missing"}
    if raw:
        try:
            saved = json.loads(raw)
            age = (dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(saved["at"])).total_seconds()
            if age < 0:
                raise ValueError("Invalid time")
            worker = {key: saved.get(key) for key in ("at", "build_sha", "last_scan_at", "last_scan_success", "apply", "auto_correct", "render_assets")}
            worker["state"] = "stale" if age > max(180, 3 * int(saved["poll_interval"])) else "online" if saved["success"] and saved.get("last_scan_success") is not False else "degraded"
        except (ValueError, KeyError, TypeError):
            worker = {"state": "invalid"}
    return {"build_sha": build_sha(), "database_revisions": revisions, "catalog_worker": worker,
            "features": {key: _enabled(env) for key, env in {
                "wix_write": "XW_PRODUCT_HUB_SYNC_PUSH_ENABLED",
                "sevdesk_projection": "XW_PRODUCT_HUB_SEVDESK_PROJECTION_ENABLED",
                "sevdesk_auto_correct": "XW_PRODUCT_HUB_SEVDESK_AUTO_CORRECT",
                "onboarding": "XW_PRODUCT_HUB_ONBOARDING_ENABLED",
                "asset_worker": "XW_PRODUCT_HUB_ASSET_WORKER_ENABLED",
            }.items()},
            "configured": {key: all(bool(os.getenv(env, "").strip()) for env in names) for key, names in {
                "wix": ("WIX_API_KEY", "WIX_SITE_ID"),
                "sevdesk": ("SEVDESK_API_TOKEN", "XW_PRODUCT_HUB_SEVDESK_TENANT_ID", "XW_PRODUCT_HUB_SEVDESK_UNITY_ID"),
                "openai": ("OPENAI_API_KEY",), "gemini": ("GEMINI_API_KEY",),
                "onedrive": ("MS_GRAPH_CLIENT_ID", "MS_GRAPH_CLIENT_SECRET", "MS_GRAPH_TENANT_ID", "XW_ONEDRIVE_ROOT"),
                "r2": ("XW_R2_ACCESS_KEY_ID", "XW_R2_SECRET_ACCESS_KEY", "XW_R2_ACCOUNT_ID", "XW_R2_BUCKET"),
            }.items()}}
