"""Opt-in outbound station worker for the existing local print center."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx

from xw_office.core.printer_detect import printer_is_ready
from xw_office.print_center.models import PrintArticle, article_profiles, article_version
from xw_office.print_center.service import PrintCenterService
from xw_office.services.printing.planned_pdf_printer import PrintPlanPartialFailure

logger = logging.getLogger(__name__)


class RemotePrintAgent:
    def __init__(self, service: PrintCenterService, client: httpx.Client, station_id: str, journal: Path) -> None:
        self._service = service
        self._client = client
        self._base = f"/api/v1/copilot-print/stations/{quote(station_id, safe='')}"
        self._journal = journal
        self._catalog: dict[str, PrintArticle] = {}
        self._published_at = 0.0
        self._heartbeat_at = 0.0
        self._enabled = False

    def _post(self, path: str, payload: dict[str, Any] | None = None) -> Any:
        response = self._client.post(f"{self._base}/{path}", json=payload)
        response.raise_for_status()
        return response.json()

    def _ready_profiles(self) -> list[str]:
        return [profile.id for profile in self._service.printing_settings().all_profiles()
                if profile.backend == "pdf_xchange" and profile.printer_name and printer_is_ready(profile.printer_name)]

    def heartbeat(self, *, refresh: bool = False) -> None:
        now = time.monotonic()
        payload: dict[str, Any] = {"profiles": self._ready_profiles()}
        if refresh or not self._catalog or now - self._published_at >= 120:
            articles = self._service.list_articles()
            self._catalog = {article.id: article for article in articles if article_profiles(article)}
            payload["catalog"] = [
                {"id": article.id, "name": article.name, "sku": article.sku, "version": article_version(article),
                 "profiles": article_profiles(article)} for article in self._catalog.values()
            ]
        response = self._post("heartbeat", payload)
        self._enabled = response.get("enabled") is True
        self._heartbeat_at = now
        if "catalog" in payload:
            self._published_at = now

    def _store_and_report(self, job: dict[str, Any], status: str, receipt_ids: list[str] | None = None) -> None:
        # A receipt is written before the network response, so a failed upload never repeats printing.
        job_id = str(UUID(job["id"]))
        record = {"job_id": job_id, "lease_id": str(UUID(job["lease_id"])), "status": status,
                  "receipt_ids": receipt_ids or []}
        self._journal.mkdir(parents=True, exist_ok=True)
        path = self._journal / f"{job_id}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record), encoding="utf-8")
        os.replace(temporary, path)
        self._post("result", record)
        path.unlink()

    def flush_receipts(self) -> None:
        if not self._journal.exists():
            return
        for path in self._journal.glob("*.json"):
            if not re.fullmatch(r"[0-9a-f-]{36}\.json", path.name):
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            try:
                self._post("result", data)
            except httpx.HTTPStatusError as error:
                if error.response.status_code not in {403, 404, 409}:
                    raise
                path.replace(path.with_suffix(".unresolved"))
                logger.warning("CoPilot print receipt requires manual reconciliation")
            else:
                path.unlink()

    def tick(self) -> None:
        self.flush_receipts()
        if not self._heartbeat_at or time.monotonic() - self._heartbeat_at >= 20:
            self.heartbeat()
        if not self._enabled:
            return
        job = self._post("claim")
        if job is None:
            return
        article = self._catalog.get(job["article_id"])
        try:
            if (article is None or article_version(article) != job["version"]
                    or article_profiles(article) != sorted(job["profiles"]) or not set(job["profiles"]) <= set(self._ready_profiles())):
                raise ValueError("Katalog oder Profile wurden geändert.")
            self._service.validate_remote_print(article, job["copies"], job["version"])
        except (ValueError, RuntimeError, OSError):
            self._store_and_report(job, "failed")
            return
        # Only a successfully observed, single-use begin grant permits the local spooler call.
        self._post("begin", {"job_id": job["id"], "lease_id": job["lease_id"]})
        try:
            receipt = self._service.print_article(article, job["copies"], expected_version=job["version"])
        except PrintPlanPartialFailure as error:
            self._store_and_report(job, "unknown", list(error.job_ids))
        except (ValueError, RuntimeError, OSError):
            self._store_and_report(job, "unknown")
        else:
            self._store_and_report(job, "submitted", list(receipt.job_ids))


def start_configured_agent(service: PrintCenterService, journal: Path) -> threading.Event | None:
    if os.getenv("XW_COPILOT_PRINT_AGENT_ENABLED", "") != "1":
        return None
    origin = urlsplit(os.getenv("XW_COPILOT_PRINT_AGENT_ORIGIN", "").rstrip("/"))
    station_id = os.getenv("XW_COPILOT_PRINT_AGENT_STATION_ID", "").strip()
    token = os.getenv("XW_COPILOT_PRINT_AGENT_TOKEN", "").strip()
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.path
            or origin.query or origin.fragment or not station_id or len(token) < 32):
        logger.warning("CoPilot print station configuration is incomplete")
        return None
    stopped = threading.Event()

    def run() -> None:
        with httpx.Client(base_url=origin.geturl(), headers={"Authorization": f"Bearer {token}"},
                          follow_redirects=False, timeout=15) as client:
            agent = RemotePrintAgent(service, client, station_id, journal)
            while not stopped.is_set():
                try:
                    agent.tick()
                except Exception:  # noqa: BLE001 - prevent silent agent shutdown and secret-bearing provider dumps
                    logger.warning("CoPilot print station tick failed; no automatic spooler retry")
                stopped.wait(5)

    threading.Thread(target=run, daemon=True, name="copilot-print-station").start()
    return stopped
