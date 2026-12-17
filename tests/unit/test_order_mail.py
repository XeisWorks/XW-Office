"""Regression coverage for automatic and Outlook-originated START mail review."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.models.order_mail import OrderMail
from xw_office.models.settings_kv import SettingKV
from xw_office.repositories.order_mail import OrderMailRepository
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.invoice_processing.buyer_notes import BuyerNoteCase, BuyerNoteSource
from xw_office.services.invoice_processing.order_mail import (
    ORDER_MAILBOX,
    OrderMailService,
    extract_references,
)
from xw_office.services.mailing import graph_client
from xw_office.services.mailing.graph_client import GraphMailClient
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.web.routers.order_mail import build_order_mail_router

MAIL_URL = "https://outlook.office.com/mail/deeplink/read/example"
TOKEN = "fixture-scoped-token-only-for-offline-tests"
STATUS_TOKEN = "fixture-read-access-only-for-offline-tests"
ORDER_ID = "test-wix-order-id"
INVOICE = InvoiceSummary(id="1", invoiceNumber="RE-262433", order_reference="21427")
OTHER = InvoiceSummary(id="2", invoiceNumber="RE-262434", order_reference="21428")


@pytest.fixture
def stores():
    engine = create_engine(
        "sqlite+pysqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    OrderMail.__table__.create(engine)
    SettingKV.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    yield OrderMailRepository(sessions), SettingKvRepository(sessions)
    engine.dispose()


class GraphStub:
    def __init__(self) -> None:
        self.windows = []
        self.rows = []
        self.unavailable = False

    def list_order_mail(self, start, end, *, folders):
        self.windows.append((start, end, folders))
        if self.unavailable:
            raise RuntimeError("Graph unavailable")
        return self.rows


def graph_mail(identity, body, *, sender="kundin@example.org"):
    return {
        "internetMessageId": identity,
        "subject": "Rückfrage",
        "body": {"contentType": "text", "content": body},
        "from": {"emailAddress": {"address": sender}},
        "receivedDateTime": datetime.now(timezone.utc).isoformat(),
        "webLink": MAIL_URL,
    }


def service_with_graph(stores, graph):
    repo, settings = stores
    secrets = SimpleNamespace(get_secret={
        "MS_GRAPH_ORDER_MAILBOX": ORDER_MAILBOX,
        "MS_GRAPH_ORDER_MAIL_FOLDERS": "routed-folder",
    }.get)
    service = OrderMailService(repo, settings, secrets)
    service.graph_client = lambda _mailbox: graph
    return service


def test_reference_detection_ignores_postcode_and_matches_quoted_references():
    assert extract_references("Adresse 21427 Musterstadt") == (set(), set())
    assert extract_references("Bitte warten\nVon: Shop\nWix-Order-Nr.: #21427 und RE 262433") == (
        {"21427"}, {"RE-262433"},
    )
    assert extract_references("Rechnungsnr.: 262433") == (set(), {"RE-262433"})


def test_graph_scan_follows_next_page_and_extra_inbox_folders(monkeypatch):
    next_page = "https://graph.microsoft.com/v1.0/messages?$skiptoken=fixture"
    replies = iter([
        {"value": [{"id": "a"}], "@odata.nextLink": next_page},
        {"value": [{"id": "b"}]},
        {"value": [{"id": "c"}]},
    ])
    requests = []

    class SessionStub:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def get(self, url, **kwargs):
            requests.append((url, kwargs))
            return SimpleNamespace(status_code=200, json=lambda: next(replies))

    monkeypatch.setattr(graph_client.requests, "Session", SessionStub)
    monkeypatch.setattr(GraphMailClient, "_acquire_token_silent", lambda _self: {"access_token": "fixture"})
    monkeypatch.setattr(GraphMailClient, "_save_cache", lambda _self: None)
    client = GraphMailClient.__new__(GraphMailClient)
    client._mailbox_segment = f"users/{ORDER_MAILBOX}"
    now = datetime.now(timezone.utc)
    assert client.list_order_mail(now - timedelta(days=3), now, folders=("inbox", "rules/id")) == [
        {"id": "a"}, {"id": "b"}, {"id": "c"},
    ]
    assert requests[0][0].endswith("mailFolders/inbox/messages")
    assert "receivedDateTime ge " in requests[0][1]["params"]["$filter"]
    assert requests[1][0] == next_page and requests[1][1]["params"] is None
    assert requests[2][0].endswith("mailFolders/rules%2Fid/messages")


def test_scan_retains_other_orders_and_does_not_advance_after_failure(stores):
    graph = GraphStub()
    graph.rows = [
        graph_mail("<one@example.org>", "Bitte später versenden\nVon: shop\nBestellung #21427"),
        graph_mail("<two@example.org>", "Zu Rechnung RE-262434\nVon: Shop\nWix #21427"),
        graph_mail("<conflict@example.org>", "Wix #21427 und Rechnung RE-262434"),
        graph_mail("<multiple@example.org>", "Wix #21427 und #21428"),
        graph_mail("<system@example.org>", "Wix #21427", sender="no-reply@example.org"),
    ]
    service = service_with_graph(stores, graph)

    first = service.check([INVOICE])
    assert not first.scan_failed
    assert [notice.preview for notice in first.by_invoice["1"]] == ["Bitte später versenden"]
    start, end, folders = graph.windows[-1]
    assert end - start == timedelta(days=3)
    assert folders == ("inbox", "routed-folder")

    graph.unavailable = True
    failed = service.check([OTHER])
    assert failed.scan_failed
    assert [notice.preview for notice in failed.by_invoice["2"]] == ["Zu Rechnung RE-262434"]
    assert graph.windows[-1][0] == end - timedelta(minutes=5)

    graph.unavailable = False
    graph.rows = []
    assert service.check([OTHER]).by_invoice == failed.by_invoice
    assert graph.windows[-1][0] == end - timedelta(minutes=5)


def test_outlook_assignment_uses_same_message_and_rejects_stale_review(stores):
    graph = GraphStub()
    graph.rows = [graph_mail("<original@example.org>", "Wix-Bestellung #21427")]
    service = service_with_graph(stores, graph)
    detected = service.check([INVOICE]).by_invoice["1"][0]
    wix = SimpleNamespace(
        has_credentials=lambda: True,
        resolve_order=lambda number: {"id": ORDER_ID, "number": number},
    )
    invoices = SimpleNamespace(search_by_invoice_number=lambda _number: [INVOICE, OTHER])
    app = FastAPI()
    app.include_router(build_order_mail_router(
        stores[0], wix, invoices, token=TOKEN, mailbox=ORDER_MAILBOX,
        public_url="https://office.example.org", status_read_token=STATUS_TOKEN,
    ))
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TOKEN}"}

    assert client.post("/api/v1/order-mail/lookup", json={}).status_code == 401
    status_path = "/api/v1/order-mail/assignment-status"
    status_headers = {"Authorization": f"Bearer {STATUS_TOKEN}"}
    status_query = {"message_key": detected.id}
    assert client.post(status_path, headers=headers, json=status_query).status_code == 401
    assert client.post(status_path, headers=status_headers, json=status_query).json() is None
    lookup = client.post(
        "/api/v1/order-mail/lookup", headers=headers, json={"thread": "Von: Shop\nRE-262433"},
    )
    assert lookup.status_code == 200
    assert [(row["wix_number"], row["invoice_numbers"]) for row in lookup.json()] == [
        ("21427", ["RE-262433"]),
    ]
    assignment = {
        "internet_message_id": "original@example.org",
        "received_at": datetime.now(timezone.utc).isoformat(),
        "wix_number": "21427",
        "wix_id": ORDER_ID,
        "note": "Interner Versandhinweis",
    }
    assert client.post(
        "/api/v1/order-mail/assign", headers=headers, json={**assignment, "wix_id": "stale"},
    ).status_code == 409
    assert client.post("/api/v1/order-mail/assign", headers=headers, json=assignment).status_code == 200
    assert client.post("/api/v1/order-mail/assign", headers=status_headers, json=assignment).status_code == 401

    service.mark_reviewed({(detected.id, detected.revision)})
    (updated,) = service.check([INVOICE]).by_invoice["1"]
    assert updated.id == detected.id
    assert updated.revision > detected.revision
    assert updated.outlook_url == MAIL_URL
    assert updated.note == assignment["note"]
    assert client.post(status_path, headers=status_headers, json=status_query).json() == {
        "wix_number": "21427", "revision": updated.revision, "review_pending": True,
    }
    case = BuyerNoteCase("1", "RE-262433", "21427", "Kundin", sources=(
        BuyerNoteSource("wix_order", "Wix", "Bitte klingeln"),
    ), order_mail=(updated,))
    assert case.note_text == "Bitte klingeln"

    service.mark_reviewed({(updated.id, updated.revision)})
    assert client.post("/api/v1/order-mail/assign", headers=headers, json=assignment).status_code == 200
    assert service.check([INVOICE]).by_invoice == {}
    assert client.post(status_path, headers=status_headers, json=status_query).json() == {
        "wix_number": "21427", "revision": updated.revision, "review_pending": False,
    }

    manifest = client.get("/outlook/bestellmail/manifest.xml")
    assert manifest.status_code == 200
    assert "https://office.example.org/outlook/bestellmail/taskpane.html" in manifest.text
    assert "<SupportsSharedFolders>true</SupportsSharedFolders>" in manifest.text
    assert TOKEN not in manifest.text
    assert client.get("/outlook/bestellmail/taskpane.js").status_code == 200
