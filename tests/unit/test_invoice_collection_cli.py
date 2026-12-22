from __future__ import annotations

import gzip
from datetime import date
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import parse_qs
from zipfile import ZipFile

import fitz
import httpx
import pytest

from xw_office.core import onedrive_paths
from xw_office.core.app_paths import chrome_user_data_dir
from xw_office.services.invoice_collection import cli
from xw_office.services.invoice_collection.cli import (
    _DEFAULT_PROVIDER_ORDER,
    browser_route,
    build_parser,
    load_catalog,
    profile_path,
)
from xw_office.services.invoice_collection.connectors.amazon_documents import (
    AMAZON_LWA_KEYS,
    AmazonDocumentsClient,
)
from xw_office.services.invoice_collection.errors import InvoiceCollectionError, InvoiceErrorCode
from xw_office.services.invoice_collection.domain import DateRange


def test_cli_catalog_contains_all_browser_routes() -> None:
    catalog = load_catalog()
    providers = {
        provider.provider_id
        for provider in catalog.providers
        for route in provider.routes
        if route.method == "browser"
    }
    assert providers == {
        "railway",
        "browserstack",
        "anthropic_api",
        "anthropic_subscription",
        "stripe_fees",
        "github",
        "perplexity",
        "openai_chatgpt",
        "openai_api",
        "microsoft365",
        "amazon_business",
    }


def test_cli_browser_route_and_profile_are_local_and_allowlisted(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    provider, route = browser_route(load_catalog(), "railway")
    assert provider.provider_id == "railway"
    assert route.connector == "railway_billing_playwright"
    assert route.allowed_hosts == ("railway.com",)
    profile = profile_path("railway", "xw", "primary")
    assert profile.is_relative_to(tmp_path / "localappdata")


def test_cli_login_queue_starts_with_railway_and_contains_all_browser_providers() -> None:
    assert _DEFAULT_PROVIDER_ORDER[0] == "railway"
    assert len(_DEFAULT_PROVIDER_ORDER) == 11
    args = build_parser().parse_args(["login-all"])
    assert args.providers is None


def test_existing_chrome_profile_resolves_below_local_app_data(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    assert chrome_user_data_dir() == tmp_path / "localappdata" / "Google" / "Chrome" / "User Data"


def test_amazon_cli_downloads_an_order_pdf_into_the_current_onedrive_account(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "Redirected sync"
    target = root / "00 Finanzmanagement" / "02 Belege"
    target.mkdir(parents=True)
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [("OneDrive - XeisWorks", root)])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "private"))
    for key in AMAZON_LWA_KEYS:
        monkeypatch.setenv(key, "fixture")
    monkeypatch.delenv("AMAZON_BUSINESS_DOCUMENT_HOST", raising=False)
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Rechnungsdatum: 15.11.2026")
        invoice = pdf.tobytes()
    report_bytes = BytesIO()
    with ZipFile(report_bytes, "w") as archive:
        archive.writestr("invoice.pdf", invoice)
    signed_url = "https://d34o8swod1owfl.cloudfront.net/report?signature=fixture"
    visited: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        visited.append((request.method, request.url.path))
        if request.url.host == "api.amazon.com":
            assert request.url.path == "/auth/o2/token"
            assert parse_qs(request.content.decode()) == {
                "grant_type": ["refresh_token"], "client_id": ["fixture"],
                "client_secret": ["fixture"], "refresh_token": ["fixture"],
            }
            return httpx.Response(200, json={"access_token": "fixture-oauth-token"})
        if str(request.url) == signed_url:
            assert "x-amz-access-token" not in request.headers
            return httpx.Response(200, content=gzip.compress(report_bytes.getvalue()))
        assert request.url.host == "eu.business-api.amazon.com"
        assert request.headers["x-amz-access-token"] == "fixture-oauth-token"
        if request.method == "POST":
            assert json.loads(request.content) == {
                "reportType": "GET_AB_INVOICE_PDF", "marketplaceIds": ["A1PA6795UKMFR9"],
                "reportOptions": {"orderId": "123-1234567-1234567", "documentType": "Invoice"},
            }
            return httpx.Response(202, json={"reportId": "fixture-report"})
        if request.url.path.endswith("/reports/fixture-report"):
            return httpx.Response(200, json={"processingStatus": "DONE", "reportDocumentId": "fixture-document"})
        assert request.url.path.endswith("/documents/fixture-document")
        return httpx.Response(200, json={"url": signed_url, "compressionAlgorithm": "GZIP"})

    client_type = httpx.Client
    monkeypatch.setattr(cli.httpx, "Client", lambda **_: client_type(transport=httpx.MockTransport(handle)))
    args = ["amazon-invoice", "--order-id", "123-1234567-1234567", "--tenant", "xw", "--month", "2026-11"]
    assert cli.main(args) == 0
    assert "1 neu" in capsys.readouterr().out
    stored = list((target / "xw" / "2026" / "11" / "amazon_business").glob("*.pdf"))
    assert len(stored) == 1
    assert stored[0].read_bytes() == invoice
    assert cli.main(args) == 0
    output = capsys.readouterr()
    assert "1 bereits vorhanden" in output.out
    assert "fixture" not in output.out + output.err
    assert len(list(target.rglob("*.pdf"))) == 1
    assert len(visited) == 10


def test_amazon_download_host_is_checked_before_requesting_the_report() -> None:
    def unexpected_http_request(_request: httpx.Request) -> httpx.Response:
        pytest.fail("A URL outside the approved document host must not receive a request")

    with httpx.Client(transport=httpx.MockTransport(unexpected_http_request)) as client:
        amazon = AmazonDocumentsClient(client, dict.fromkeys(AMAZON_LWA_KEYS, "fixture"))
        with pytest.raises(InvoiceCollectionError) as raised:
            amazon._download_archive({"url": "https://d34o8swod1owfl.cloudfront.net.evil.test/report"})
    assert raised.value.code is InvoiceErrorCode.POLICY_BLOCKED


def test_amazon_reconciliation_rejects_repeated_page_token() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.amazon.com":
            return httpx.Response(200, json={"access_token": "fixture"})
        return httpx.Response(200, json={"transactions": [], "nextPageToken": "same"})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        amazon = AmazonDocumentsClient(client, dict.fromkeys(AMAZON_LWA_KEYS, "fixture"), pause=lambda _: None)
        with pytest.raises(InvoiceCollectionError) as raised:
            list(amazon.orders(DateRange(date(2026, 11, 1), date(2026, 11, 30))))
    assert raised.value.code is InvoiceErrorCode.PROVIDER_CHANGED


def test_amazon_report_creation_respects_burst_quota() -> None:
    pauses: list[float] = []
    with httpx.Client() as client:
        amazon = AmazonDocumentsClient(client, dict.fromkeys(AMAZON_LWA_KEYS, "fixture"), pause=pauses.append)
        for _ in range(15):
            amazon._wait_report_slot(None)
        assert not pauses
        amazon._wait_report_slot(None)
        assert 59 <= sum(pauses) <= 61
