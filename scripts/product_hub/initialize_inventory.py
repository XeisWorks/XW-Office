"""Preview or commit the internal MAIN opening, using the same frozen sales boundary."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import json
import os
from pathlib import Path
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from xw_office.services.product_hub.inventory_opening import (  # noqa: E402
    OpeningPreview, opening, opening_preview, opening_report,
)


def run(
    factory: sessionmaker[Session], first_eligible_date: date, expected_preview: str | None = None,
) -> dict[str, object]:
    preview = opening_preview(factory, first_eligible_date)
    if expected_preview is None:
        return _preview_report(factory, preview)
    booked = opening(factory, apply=True, first_eligible_date=first_eligible_date, expected_preview=expected_preview)
    report = opening_report(factory)
    if report is None or report["errors"]:
        raise ValueError("Erstbelegung und Journal abgleichen")
    return {
        "mode": "applied" if booked else "already_applied", "report": report,
        "movements": sum(bool(row.delta) for row in booked), "units": sum(row.delta for row in booked),
    }


def _preview_report(factory: sessionmaker[Session], preview: OpeningPreview) -> dict[str, object]:
    rows = preview.rows
    return {
        "mode": "preview", "first_eligible_date": preview.first_eligible_date.isoformat(),
        "preview": preview.fingerprint() if rows else None,
        "counts": dict(Counter(row.status for row in rows)),
        "movements": sum(bool(row.delta) for row in rows),
        "units": sum(row.delta for row in rows),
        "review": [row.sku for row in rows if row.status == "review"],
        "report": opening_report(factory) if not rows else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-eligible-date", required=True, type=date.fromisoformat)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-preview")
    args = parser.parse_args(argv)
    if args.apply != bool(args.expected_preview):
        parser.error("--apply und --expected-preview gemeinsam verwenden")
    url = os.getenv("XW_INVENTORY_DATABASE_URL") or os.getenv("DATABASE_PUBLIC_URL") or os.getenv("DATABASE_URL")
    if not url:
        parser.error("Datenbankverbindung fehlt")
    try:
        engine = create_engine(url, pool_pre_ping=True)
        factory = sessionmaker(engine, expire_on_commit=False, autoflush=False)
        payload = run(factory, args.first_eligible_date, args.expected_preview)
    except Exception as exc:  # noqa: BLE001 - avoid printing connection strings or provider payloads
        print(f"Erstbelegung gestoppt ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
