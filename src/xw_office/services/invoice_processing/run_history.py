"""Merge completed START snapshots from the desktop and shared settings."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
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


def _pack_revision(run: dict[str, Any]) -> int:
    try:
        return max(0, int(run.get("pack_revision") or 0))
    except (ValueError, TypeError, OverflowError):
        return 0


def _quality(run: dict[str, Any]) -> tuple[int, bool, bool, bool]:
    return (
        _pack_revision(run),
        bool(run.get("pack_rows")),
        bool(run.get("membership_verified")),
        bool(run.get("products_complete")),
    )


def has_open_pack(run: dict[str, Any]) -> bool:
    rows = run.get("pack_rows")
    if not isinstance(rows, list):
        return False
    return any(
        isinstance(row, dict) and any((row.get("issue"), row.get("open_qty"), row.get("open_invoices")))
        for row in rows
    )


def retained_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep five normal tabs plus older unresolved packing exceptions."""
    return [*runs[:START_HISTORY_LIMIT], *(run for run in runs[START_HISTORY_LIMIT:] if has_open_pack(run))]


def _merge_run(previous: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    selected = incoming if _quality(incoming) >= _quality(previous) else previous
    if previous.get("pack_rows") and _pack_revision(incoming) <= _pack_revision(previous):
        return {**selected, "pack_rows": previous["pack_rows"], "pack_revision": _pack_revision(previous)}
    return selected


def merge_start_history(
    stored: dict[str, object], incoming: dict[str, object],
) -> dict[str, object]:
    """Keep recent runs and unresolved packing exceptions, including legacy snapshots."""
    previous_runs = _runs(stored)
    if not previous_runs and "runs" not in incoming:
        return incoming
    by_id: dict[tuple[object, ...], dict[str, Any]] = {}
    for run in [*previous_runs, *_runs(incoming)]:
        key = start_run_identity(run)
        prior = by_id.get(key)
        by_id[key] = run if prior is None else _merge_run(prior, run)
    runs = retained_runs(sorted(by_id.values(), key=_saved_at, reverse=True))
    return {
        "schema_version": max(_schema_version(stored), _schema_version(incoming)),
        "saved_at": runs[0].get("saved_at", "") if runs else "",
        "runs": runs,
    }


def recover_run_membership_from_logs(payload: dict[str, object], log_paths: list[Path]) -> dict[str, object]:
    """Repair legacy success-only snapshots only with an exact local START receipt.

    A known member, matching timestamp, finalized count and missing count must
    all agree. Never guess membership from a neighboring run or from open invoices.
    """
    runs = _runs(payload)
    if not any(run.get("failures") and not run.get("membership_verified") for run in runs):
        return payload
    receipts: list[tuple[datetime, int, int, set[str], set[str]]] = []
    finalized: set[str] | None = None
    physical: set[str] = set()
    phase = re.compile(r"START phase invoice=(\S+) phase=(\w+) .*outcome=(\w+)")
    end = re.compile(r"START metric total_ms=\d+ processed=(\d+) failures=(\d+) full_mode=True")
    for path in log_paths:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if "xw_office.services.invoice_processing.service:" not in line:
                        continue
                    if "START execution plan:" in line:
                        finalized, physical = set(), set()
                    elif finalized is not None and (match := phase.search(line)):
                        invoice_id, step, outcome = match.groups()
                        if step == "finalize" and outcome == "ok":
                            finalized.add(invoice_id)
                        if step in {"aftercare_delivery_note", "invoice_print", "label_print", "delivery_note_generate"}:
                            physical.add(invoice_id)
                    elif finalized is not None and (match := end.search(line)):
                        try:
                            stamp = datetime.fromisoformat(line[:19])
                        except ValueError:
                            finalized = None
                            continue
                        receipts.append((stamp, int(match[1]), int(match[2]), finalized, physical))
                        finalized = None
        except OSError:
            continue
    changed = False
    for run in runs:
        if not run.get("failures") or run.get("membership_verified"):
            continue
        raw_customers = run.get("customers")
        customers = [row for row in raw_customers if isinstance(row, dict)] if isinstance(raw_customers, list) else []
        known = {str(row.get("invoice_id") or "") for row in customers} - {""}
        if not known:
            continue
        try:
            stamp = _saved_at(run).astimezone().replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            continue
        candidates = [receipt for receipt in receipts if (
            timedelta(0) <= stamp - receipt[0] <= timedelta(minutes=10)
            and receipt[2] > 0 and len(receipt[3]) == receipt[1]
            and known <= receipt[3] and len(receipt[3] - known) == receipt[2]
        )]
        if len(candidates) != 1:
            continue
        _, count, failures, ids, print_ids = candidates[0]
        missing = sorted(ids - known)
        run["customers"] = [*customers, *({"invoice_id": invoice_id} for invoice_id in missing)]
        for field in ("invoice_print_ids", "label_print_ids"):
            previous = run.get(field)
            targets = [str(item) for item in previous if item] if isinstance(previous, list) else []
            run[field] = list(dict.fromkeys([*targets, *sorted(print_ids.intersection(missing))]))
        run.update(processed=count, failures=failures, products_complete=False, membership_verified=True)
        changed = True
    return {**payload, "runs": runs, "_legacy_repaired": True} if changed else payload
