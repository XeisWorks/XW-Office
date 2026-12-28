"""Long-running inventory worker suitable for a dedicated Railway service."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time

from xw_office.services.product_hub.forecast_cli import main as forecast_main
from xw_office.services.product_hub.inventory_projection_cli import main as projection_main
from xw_office.services.product_hub.inventory_sync_cli import main as sync_main

logger = logging.getLogger("xw.inventory-worker")


def _configure_logging() -> None:
    """Make worker lifecycle messages visible in Railway/container logs."""
    level_name = str(os.getenv("XW_INVENTORY_WORKER_LOG_LEVEL") or "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
    for noisy_logger in ("httpx", "httpcore"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)


def run_once(*, forecast_years: int = 5, credit_years: int = 1) -> tuple[int, int]:
    """Run both idempotent jobs once and return their exit codes."""
    forecast_exit = forecast_main(["--years", str(forecast_years)])
    logger.info("Inventory forecast refresh finished exit=%s", forecast_exit)
    logger.info("Inventory sevDesk sync started")
    sync_exit = sync_main(["--years", str(credit_years)])
    logger.info("Inventory sevDesk sync finished exit=%s", sync_exit)
    projection_exit = 0
    if _projection_enabled() and sync_exit == 0:
        logger.info("Inventory channel projection started")
        projection_exit = projection_main(["--write"])
        logger.info("Inventory channel projection finished exit=%s", projection_exit)
    else:
        logger.info(
            "Inventory channel projection skipped master_enabled=%s sync_exit=%s",
            _env_flag("XW_PRODUCT_HUB_INVENTORY_MASTER_ENABLED"),
            sync_exit,
        )
    return forecast_exit, max(sync_exit, projection_exit)


def _projection_enabled() -> bool:
    if not _env_flag("XW_PRODUCT_HUB_INVENTORY_MASTER_ENABLED"):
        return False
    return _env_flag("XW_INVENTORY_PROJECT_SEVDESK") or _env_flag("XW_INVENTORY_PROJECT_WIX")


def _env_flag(name: str) -> bool:
    return str(os.getenv(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run recurring Product-Hub inventory jobs")
    parser.add_argument("--interval-seconds", type=int, default=86400)
    parser.add_argument("--forecast-years", type=int, default=5, choices=range(1, 6))
    parser.add_argument("--credit-years", type=int, default=1, choices=range(1, 6))
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Read sales and calculate forecasts once without writes")
    args = parser.parse_args(argv)
    interval = max(60, int(args.interval_seconds))
    _configure_logging()
    if args.dry_run:
        return forecast_main(["--dry-run", "--summary-only", "--years", str(args.forecast_years)])
    logger.info(
        "Inventory worker started interval_seconds=%s forecast_years=%s credit_years=%s once=%s",
        interval,
        args.forecast_years,
        args.credit_years,
        args.once,
    )
    while True:
        try:
            logger.info("Inventory forecast refresh started")
            forecast_exit, sync_exit = run_once(
                forecast_years=int(args.forecast_years), credit_years=int(args.credit_years)
            )
            logger.info("Inventory cycle finished forecast=%s sync=%s", forecast_exit, sync_exit)
            failed = bool(forecast_exit or sync_exit)
            if failed:
                logger.error("Inventory cycle reported issues: forecast=%s sync=%s", forecast_exit, sync_exit)
        except Exception:  # noqa: BLE001 - worker must survive transient sevDesk/network errors
            logger.exception("Inventory cycle failed; retrying on next interval")
            failed = True
        if args.once:
            return int(failed)
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())

