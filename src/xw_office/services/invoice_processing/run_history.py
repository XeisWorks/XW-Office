"""Merge completed START snapshots from the desktop and shared settings."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

START_HISTORY_LIMIT = 5


def start_run_identity(run: dict[str, Any]) -> tuple[object, ...]:
    run_id = str(run.get("run_id") or "").strip()
    if run_id:
        return (run_id,)
    print_targets = []
    for field in ("invoice_print_ids", "label_print_ids"):
        ids = run.get(field)
        print_targets.append(tuple(str(item) for item in ids) if isinstance(ids, list) else ())
    return (str(run.get("saved_at") or ""), *print_targets)


def _saved_at(run: dict[str, Any]) -> datetime:
    try:
        saved = datetime.fromisoformat(str(run.get("saved_at") or ""))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return saved if saved.tzinfo is not None else saved.replace(tzinfo=timezone.utc)


def _schema_version(payload: dict[str, object]) -> int:
    try:
        return int(str(payload.get("schema_version") or 0))
    except ValueError:
        return 0


def _runs(payload: dict[str, object]) -> list[dict[str, Any]]:
    raw_runs = payload.get("runs")
    if not isinstance(raw_runs, list):
        raw_runs = [payload] if payload.get("saved_at") else []
    complete_default = _schema_version(payload) >= 3
    return [
        {"products_complete": complete_default, **run}
        for run in raw_runs if isinstance(run, dict) and run
    ]


def merge_start_history(
    stored: dict[str, object], incoming: dict[str, object],
) -> dict[str, object]:
    """Keep the most recent five distinct runs, including legacy single snapshots."""
    previous_runs = _runs(stored)
    if not previous_runs and "runs" not in incoming:
        return incoming
    by_id: dict[tuple[object, ...], dict[str, Any]] = {}
    for run in [*_runs(incoming), *previous_runs]:
        by_id.setdefault(start_run_identity(run), run)
    runs = sorted(by_id.values(), key=_saved_at, reverse=True)[:START_HISTORY_LIMIT]
    return {
        "schema_version": max(_schema_version(stored), _schema_version(incoming)),
        "saved_at": runs[0].get("saved_at", "") if runs else "",
        "runs": runs,
    }
