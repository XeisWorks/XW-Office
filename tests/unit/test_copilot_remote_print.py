from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.core.config import PrintingSection
from xw_office.models.copilot_print import CopilotPrintJob, CopilotPrintStation
from xw_office.models.pc_registry import PcRegistry
from xw_office.print_center.models import PrintArticle, PrintReceipt, PrintStep, article_version
from xw_office.print_center.remote_agent import RemotePrintAgent
from xw_office.web.routers.copilot_print import build_copilot_print_router

USER = "synthetic-user-token" * 3
STATION = "synthetic-station-token" * 3
BASE = "/api/v1/copilot-print"


@pytest.fixture
def environment(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    for model in (PcRegistry, CopilotPrintStation, CopilotPrintJob):
        model.__table__.create(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as db:
        db.add(PcRegistry(machine_id="station-1", display_name="Testdrucker", is_print_station=True))
    app = FastAPI()
    app.include_router(build_copilot_print_router(sessions, enabled=True, user_token=USER,
                                                 station_tokens={"station-1": STATION}))
    user_client = TestClient(app, headers={"Authorization": f"Bearer {USER}"})
    station_client = TestClient(app, headers={"Authorization": f"Bearer {STATION}"})
    service = Mock()
    article = PrintArticle(id="score-1", source="official", name="Gleicher Titel", sku="DEMO-A", pdf_path="private.pdf",
                           print_plan=(PrintStep(profile_id="native", range="1-2"),))
    other = article.model_copy(update={"id": "score-2", "sku": "DEMO-B"})
    service.list_articles.return_value = [article, other]
    service.printing_settings.return_value = PrintingSection(print_profiles=[
        {"id": "native", "backend": "pdf_xchange", "printer_name": "Fake-Spooler"},
    ])
    service.print_article.return_value = PrintReceipt(name="Gleicher Titel", copies=2, job_ids=("local-queue-id",))
    monkeypatch.setattr("xw_office.print_center.remote_agent.printer_is_ready", lambda _: True)
    agent = RemotePrintAgent(service, station_client, "station-1", tmp_path)
    agent.heartbeat(refresh=True)
    yield user_client, station_client, service, article, agent, sessions
    engine.dispose()


def create(user, article, **changes):
    body = {"owner": "office@example.test", "request_id": str(uuid4()), "station_id": "station-1",
            "article_id": article.id, "version": article_version(article), "copies": 2, **changes}
    return user.post(f"{BASE}/jobs", json=body), body


def test_catalog_search_and_selected_article_printed_once(environment):
    user, _, service, article, agent, _ = environment
    catalog = user.post(f"{BASE}/catalog", json={"query": "Gleicher Titel", "station_id": "station-1"}).json()
    assert [row["sku"] for row in catalog["articles"]] == ["DEMO-A", "DEMO-B"]
    assert "private.pdf" not in str(catalog)
    response, body = create(user, article)
    assert response.status_code == 200 and response.json()["status"] == "queued"
    agent.tick()
    agent.tick()
    service.print_article.assert_called_once_with(article, 2, expected_version=article_version(article))
    assert user.post(f"{BASE}/jobs", json=body).json()["status"] == "submitted"
    status = user.post(f"{BASE}/jobs/status", json={"owner": body["owner"], "job_id": response.json()["id"]}).json()
    assert status["receipt_ids"] == ["local-queue-id"]


def test_offline_station_invalid_selection_and_cancel(environment):
    user, station, service, article, agent, sessions = environment
    with sessions.begin() as db:
        db.get(CopilotPrintStation, "station-1").heartbeat_at = datetime.now(timezone.utc) - timedelta(minutes=3)
    assert create(user, article)[0].status_code == 409
    assert create(user, article, copies=0)[0].status_code == 422
    assert create(user, article, version="a" * 64)[0].status_code == 409
    assert create(user, article, article_id="unknown")[0].status_code == 409
    assert create(user, article, pdf_path="bad")[0].status_code == 422
    response, body = create(user, article, allow_offline=True)
    assert response.status_code == 200
    assert station.post(f"{BASE}/stations/station-1/claim").json() is None
    assert user.post(f"{BASE}/jobs/cancel", json={"owner": body["owner"], "job_id": response.json()["id"]}).status_code == 200
    agent.heartbeat(refresh=True)
    agent.tick()
    service.print_article.assert_not_called()


def test_submitting_job_not_reclaimed_after_restart(environment):
    user, station, service, article, agent, sessions = environment
    response, body = create(user, article)
    claim = station.post(f"{BASE}/stations/station-1/claim").json()
    assert station.post(f"{BASE}/stations/station-1/begin", json={"job_id": claim["id"], "lease_id": claim["lease_id"]}).status_code == 200
    with sessions.begin() as db:
        db.get(CopilotPrintJob, UUID(claim["id"])).lease_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    agent.tick()
    status = user.post(f"{BASE}/jobs/status", json={"owner": body["owner"], "job_id": response.json()["id"]}).json()
    assert status["status"] == "unknown"
    service.print_article.assert_not_called()


def test_receipt_upload_retries_only_report_not_spooler(environment, tmp_path):
    user, station, service, article, _, _ = environment
    response, body = create(user, article)
    failing = Mock(wraps=station)

    def post(url, **kwargs):
        if url.endswith("/result"):
            raise httpx.ReadTimeout("synthetic receipt upload timeout")
        return station.post(url, **kwargs)

    failing.post.side_effect = post
    first = RemotePrintAgent(service, failing, "station-1", tmp_path)
    with pytest.raises(httpx.ReadTimeout):
        first.tick()
    assert len(list(tmp_path.glob("*.json"))) == 1
    restarted = RemotePrintAgent(service, station, "station-1", tmp_path)
    restarted.tick()
    assert not list(tmp_path.glob("*.json"))
    service.print_article.assert_called_once()
    assert user.post(f"{BASE}/jobs/status", json={"owner": body["owner"], "job_id": response.json()["id"]}).json()["status"] == "submitted"
