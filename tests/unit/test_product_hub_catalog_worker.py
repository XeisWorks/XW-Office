"""Actual catalog CLI startup against an isolated DB; no provider transport."""
import json
import logging
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.repositories.product_hub_sync import append_outbox_event
from xw_office.services.product_hub import catalog_worker_cli as cli
from xw_office.services.product_hub.operation_status import operation_status


@pytest.mark.parametrize("severity, level", [(logging.INFO, "info"), (logging.WARNING, "warn"), (logging.ERROR, "error")])
def test_catalog_log_retains_severity(severity, level):
    record = logging.LogRecord("xw.catalog-worker", severity, "", 0, "Cycle %s\nnext line", ("test",), None)
    formatted = cli._CatalogLogFormatter().format(record)
    assert len(formatted.splitlines()) == 1
    assert json.loads(formatted) == {"level": level, "logger": "xw.catalog-worker", "message": "Cycle test\nnext line"}


@pytest.mark.parametrize("apply", [False, True])
def test_catalog_worker_default_and_restart_have_zero_external_writes(tmp_path, monkeypatch, apply):
    url = f"sqlite:///{tmp_path / 'worker.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setenv("DOPPLER_PROJECT", "isolated-test")
    monkeypatch.setenv("DATABASE_URL", url)
    for flag in ("WIX_API_KEY", "WIX_SITE_ID", "SEVDESK_API_TOKEN", "XW_PRODUCT_HUB_SYNC_PUSH_ENABLED",
                 "XW_PRODUCT_HUB_SEVDESK_PROJECTION_ENABLED", "XW_PRODUCT_HUB_SEVDESK_TENANT_ID",
                 "XW_PRODUCT_HUB_ONBOARDING_ENABLED", "XW_PRODUCT_HUB_ASSET_WORKER_ENABLED"):
        monkeypatch.setenv(flag, "")
    monkeypatch.setattr(cli, "WixProductDetailsClient", lambda **_: object())
    monkeypatch.setattr(cli, "WixProductsClient", lambda **_: object())
    monkeypatch.setattr(cli, "PartClient", lambda _: object())
    monkeypatch.setattr(cli, "build_sevdesk_connection", lambda _: object())
    scans = []
    monkeypatch.setattr(cli.WixSnapshotService, "run", lambda self: (scans.append(True) or SimpleNamespace(as_dict=lambda: {"errors": []})))
    # A real queued event must survive read-only execution and disabled gates.
    with factory.begin() as session:
        event = append_outbox_event(session, aggregate_type="product", aggregate_id=uuid.uuid4(),
                                    event_type=cli.WIX_EVENT, payload={})
    args = ["--apply"] if apply else []
    assert cli.main([*args, "--once"]) == 0
    assert operation_status(factory)["catalog_worker"]["state"] == "missing"

    class StopAfterHeartbeat(Exception):
        pass

    def stop(_seconds):
        raise StopAfterHeartbeat

    monkeypatch.setattr(cli.time, "sleep", stop)
    for _ in range(2):
        with pytest.raises(StopAfterHeartbeat):
            cli.main(args)
        status = operation_status(factory)["catalog_worker"]
        assert status["state"] == "online" and status["apply"] is apply
    from xw_office.repositories.product_hub_sync import SyncRepository
    retained = SyncRepository(factory).get_outbox_event(event.id)
    assert retained.processed_at is None and retained.attempts == 0
    assert len(scans) == 3


def test_outbox_audit_has_no_provider_calls_or_writes(tmp_path, monkeypatch, capsys):
    import datetime as dt
    import json
    from xw_office.models.product_hub_sync import OutboxEvent
    url = f"sqlite:///{tmp_path / 'audit.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    now = dt.datetime.now(dt.UTC)
    with factory.begin() as session:
        for kind, attrs in [("product.updated", {}), ("price.changed", {"attempts": 8}),
                            ("conflict.wix_apply", {"processed_at": now}),
                            (cli.WIX_EVENT, {"claimed_at": now}),
                            (cli.ONBOARDING_EVENT, {"available_at": now + dt.timedelta(days=1)}),
                            ("private-event-name", {})]:
            event = append_outbox_event(session, aggregate_type="product", aggregate_id=uuid.uuid4(),
                event_type=kind, payload={"private": "sensitive-content"})
            for key, value in attrs.items():
                setattr(event, key, value)
    monkeypatch.setenv("DOPPLER_PROJECT", "isolated-test")
    monkeypatch.setenv("DATABASE_URL", url)
    def forbid(**_):
        pytest.fail("provider constructed during DB-only audit")
    monkeypatch.setattr(cli, "WixProductDetailsClient", forbid)
    assert cli.main(["--audit-outbox"]) == 0
    raw = capsys.readouterr().out
    assert "sensitive-content" not in raw and "private-event-name" not in raw
    assert json.loads(raw) == {"legacy_compare_only": {"due": 1, "exhausted": 1},
        "legacy_requires_new_review": {"settled": 1}, "reviewed_wix": {"claimed": 1},
        "onboarding": {"deferred": 1}, "other_not_catalog": {"due": 1}}
    with factory() as session:
        assert session.query(OutboxEvent).count() == 6
    with pytest.raises(SystemExit):
        cli.main(["--audit-outbox", "--apply"])
