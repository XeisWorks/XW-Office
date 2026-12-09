"""Security and health contract for the Phase-1 Content web service."""
from fastapi.testclient import TestClient

from xw_office.web import ContentWebSettings, create_app


def test_health_and_landing_are_public_and_data_free() -> None:
    client = TestClient(create_app(ContentWebSettings()))

    health = client.get("/health")
    landing = client.get("/")

    assert health.status_code == 200
    assert health.json()["service"] == "xw-content-web"
    assert landing.status_code == 200
    assert "XeisWorks" in landing.text
    assert "noch nicht konfiguriert" in landing.text


def test_content_api_fails_closed_without_configured_token() -> None:
    client = TestClient(create_app(ContentWebSettings()))

    response = client.get("/api/v1/content/brands")

    assert response.status_code == 503


def test_content_api_rejects_wrong_token() -> None:
    client = TestClient(create_app(ContentWebSettings(bootstrap_token="correct-token")))

    response = client.get(
        "/api/v1/content/brands",
        headers={"Authorization": "Bearer wrong-token"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_content_api_returns_validated_brand_profiles() -> None:
    client = TestClient(create_app(ContentWebSettings(bootstrap_token="correct-token")))

    response = client.get(
        "/api/v1/content/brands",
        headers={"Authorization": "Bearer correct-token"},
    )

    assert response.status_code == 200
    assert [brand["id"] for brand in response.json()] == ["xeisworks", "musikheroes"]


def test_operations_requires_token_and_never_returns_secret_values(tmp_path, monkeypatch):
    import json
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from xw_office.models.base import Base
    from xw_office.repositories.settings_kv import SettingKvRepository
    from xw_office.services.product_hub.operation_status import worker_heartbeat
    url = f"sqlite:///{tmp_path / 'ops.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(255))"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('040_draft_submission')"))
    monkeypatch.setenv("WIX_API_KEY", "private-secret")
    monkeypatch.setenv("WIX_SITE_ID", "private-site")
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "a"*40)
    monkeypatch.setenv("XW_PRODUCT_HUB_SYNC_PUSH_ENABLED", "true")
    repo = SettingKvRepository(sessionmaker(bind=engine))
    client = TestClient(create_app(ContentWebSettings(database_url=url, bootstrap_token="correct-token")))
    path = "/api/v1/product-hub/operations"
    assert client.get(path).status_code == 401
    headers = {"Authorization": "Bearer correct-token"}
    response = client.get(path, headers=headers)
    assert response.json()["catalog_worker"]["state"] == "missing"
    worker_heartbeat(repo, apply=False, auto_correct=False, render_assets=False, poll_interval=60, success=False, scanned=True)
    worker_heartbeat(repo, apply=False, auto_correct=False, render_assets=False, poll_interval=60, success=True, scanned=False)
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert response.json()["catalog_worker"]["state"] == "degraded"
    assert response.json()["database_revisions"] == ["040_draft_submission"]
    assert response.json()["configured"]["wix"] is True
    assert response.json()["features"]["wix_write"] is True
    assert "private-secret" not in response.text and "private-site" not in response.text
    assert client.get("/health").json()["build_sha"] == "a"*40
    worker_heartbeat(repo, apply=False, auto_correct=False, render_assets=False, poll_interval=60, success=True, scanned=True)
    assert client.get(path, headers=headers).json()["catalog_worker"]["state"] == "online"
    value = json.loads(repo.get_value_json("product_hub.catalog_worker.heartbeat"))
    value["at"] = "2020-01-01T00:00:00+00:00"
    repo.set_value_json("product_hub.catalog_worker.heartbeat", json.dumps(value))
    assert client.get(path, headers=headers).json()["catalog_worker"]["state"] == "stale"
