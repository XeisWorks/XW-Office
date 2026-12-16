"""Operational CLI for local invoice-collection setup and visible browser login."""
from __future__ import annotations

import argparse
import calendar
from datetime import date, datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

import httpx

from xw_office.core.app_paths import (
    chrome_user_data_dir,
    default_invoice_target_dir,
    find_repo_root,
)
from xw_office.services.invoice_collection.connectors.amazon_documents import (
    AmazonDocumentsClient,
    AmazonReportImport,
)
from xw_office.services.invoice_collection.domain import DateRange, DocumentType, ProviderConnection, TenantId
from xw_office.services.invoice_collection.errors import InvoiceCollectionError, InvoiceErrorCode
from xw_office.services.invoice_collection.journal import InvoiceJournal
from xw_office.services.invoice_collection.orchestrator import CollectionOrchestrator
from xw_office.services.invoice_collection.pipeline import DocumentPipeline
from xw_office.services.invoice_collection.playwright_session import PlaywrightPersistentSession
from xw_office.services.invoice_collection.registry import ProviderCatalog, ProviderManifest, RouteManifest
from xw_office.services.invoice_collection.security import ensure_invoice_collection_dirs
from xw_office.services.invoice_collection.sinks.onedrive_local import OneDriveLocalSink


_SAFE_PART = re.compile(r"[^A-Za-z0-9._-]+")
_DEFAULT_PROVIDER_ORDER = (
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
)


def registry_path() -> Path:
    return find_repo_root() / "markdowns" / "rechnungsautomat_ausgabenpruefung_2026-11" / "PROVIDER_REGISTRY.yaml"


def load_catalog() -> ProviderCatalog:
    return ProviderCatalog.from_yaml(registry_path())


def browser_route(catalog: ProviderCatalog, provider_id: str) -> tuple[ProviderManifest, RouteManifest]:
    provider = next((item for item in catalog.providers if item.provider_id == provider_id), None)
    if provider is None:
        raise ValueError(f"Unbekannter Provider: {provider_id}")
    route = next((item for item in provider.routes if item.method == "browser"), None)
    if route is None or not route.allowed_hosts:
        raise ValueError(f"Provider besitzt keine browser route mit Host-Allowlist: {provider_id}")
    return provider, route


def profile_path(provider_id: str, tenant: str, account_alias: str) -> Path:
    parts = [_SAFE_PART.sub("-", value.strip()).strip(".-") or "unknown" for value in (tenant, provider_id, account_alias)]
    return ensure_invoice_collection_dirs()["profiles"].joinpath(*parts)


def login_profile(args: argparse.Namespace, provider_id: str) -> Path:
    if args.browser_mode == "system_chrome_existing_profile":
        return chrome_user_data_dir()
    return profile_path(provider_id, args.tenant, args.account_alias)


def command_doctor(_: argparse.Namespace) -> int:
    catalog = load_catalog()
    browser_count = sum(1 for provider in catalog.providers for route in provider.routes if route.method == "browser")
    playwright_ok = True
    try:
        import playwright  # noqa: F401
    except ImportError:
        playwright_ok = False
    print(f"registry={registry_path()}")
    print(f"browser_routes={browser_count}")
    print(f"playwright={'ok' if playwright_ok else 'missing'}")
    try:
        target = default_invoice_target_dir()
    except ValueError as exc:
        print(f"onedrive_target_error={exc}")
        print("default_target_exists=False")
    else:
        print(f"onedrive_target={target}")
        print(f"default_target_exists={target.is_dir()}")
    return 0 if playwright_ok else 2


def command_catalog(_: argparse.Namespace) -> int:
    catalog = load_catalog()
    for provider in catalog.providers:
        for route in provider.routes:
            if route.method == "browser":
                print(f"{provider.provider_id}\t{route.connector}\t{','.join(route.allowed_hosts)}")
    return 0


def command_amazon_invoice(args: argparse.Namespace) -> int:
    try:
        sink = OneDriveLocalSink(default_invoice_target_dir())
    except ValueError as exc:
        raise InvoiceCollectionError(InvoiceErrorCode.DESTINATION_UNAVAILABLE, str(exc)) from None
    # httpx otherwise logs request URLs at INFO or DEBUG, including signed downloads.
    for logger in ("httpx", "httpcore"):
        logging.getLogger(logger).setLevel(logging.WARNING)
    with httpx.Client(timeout=20) as client:
        amazon = AmazonDocumentsClient(client, os.environ)
        sink.preflight()
        report_id, archive = amazon.invoice_archive(args.order_id, credits=args.credits)
    with archive:
        connection = ProviderConnection.create(
            provider_id="amazon_business", tenant_id=TenantId(args.tenant), account_alias="amazon-de"
        )
        connector = AmazonReportImport(
            connection=connection,
            files=[],
            document_type=DocumentType.CREDIT_NOTE if args.credits else DocumentType.EXPENSE_INVOICE,
            archive=archive,
            archive_source_id=report_id,
        )
        pipeline = DocumentPipeline(sink=sink, journal=InvoiceJournal(), period=args.month)
        summary = CollectionOrchestrator(
            pipeline, ensure_invoice_collection_dirs()["tmp"], max_workers=1
        ).collect([connector])
    print(
        f"Amazon-PDFs: {summary.new_count} neu, {summary.existing_count} bereits vorhanden, "
        f"{summary.review_count} zur Prüfung, {summary.out_of_period_count} außerhalb Zeitraum, "
        f"{summary.error_count} fehlgeschlagen."
    )
    for item in summary.items:
        if item.error and not item.error.startswith("OUT_OF_PERIOD:"):
            print(item.error, file=sys.stderr)
    return 2 if summary.error_count else 0


def _amazon_order(value: str) -> str:
    if not re.fullmatch(r"[0-9]{3}-[0-9]{7}-[0-9]{7}", value):
        raise argparse.ArgumentTypeError("Bitte eine Amazon-Bestellnummer wie 123-1234567-1234567 angeben.")
    return value


def _calendar_month(value: str) -> DateRange:
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        try:
            start = date.fromisoformat(f"{value}-01")
            return DateRange(start, start.replace(day=calendar.monthrange(start.year, start.month)[1]))
        except ValueError:
            pass
    raise argparse.ArgumentTypeError("Bitte einen Monat im Format JJJJ-MM angeben.")


def command_login(args: argparse.Namespace) -> int:
    catalog = load_catalog()
    provider, route = browser_route(catalog, args.provider)
    if args.tenant not in {tenant.value for tenant in TenantId}:
        raise ValueError(f"Unbekannter Mandant: {args.tenant}")
    profile = login_profile(args, provider.provider_id)
    host = route.allowed_hosts[0]
    login_url = f"https://{host}/"
    session = PlaywrightPersistentSession(
        profile_dir=profile,
        login_url=login_url,
        probe_url=login_url,
        allowed_hosts=frozenset(route.allowed_hosts),
        browser_mode=args.browser_mode,
        probe_callback=lambda page: True,
        discover_callback=lambda page: [],
        download_callback=lambda page, candidate, destination: None,
    )
    try:
        session.open_login()
        print(f"Sichtbarer Login geÃ¶ffnet: {provider.provider_id} ({route.connector})")
        print("Nach Login/2FA Enter drÃ¼cken; keine Zugangsdaten im Chat oder Terminal eingeben.")
        input()
    finally:
        session.close()
    return 0


def _login_progress_path() -> Path:
    return ensure_invoice_collection_dirs()["journal"] / "browser_login_progress.json"


def _write_login_progress(entries: list[dict[str, str]]) -> None:
    path = _login_progress_path()
    path.write_text(json.dumps(entries, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def command_login_all(args: argparse.Namespace) -> int:
    catalog = load_catalog()
    providers = list(args.providers or _DEFAULT_PROVIDER_ORDER)
    entries: list[dict[str, str]] = []
    for index, provider_id in enumerate(providers, start=1):
        provider, route = browser_route(catalog, provider_id)
        profile = login_profile(args, provider.provider_id)
        host = route.allowed_hosts[0]
        login_url = f"https://{host}/"
        session = PlaywrightPersistentSession(
            profile_dir=profile,
            login_url=login_url,
            probe_url=login_url,
            allowed_hosts=frozenset(route.allowed_hosts),
            browser_mode=args.browser_mode,
            probe_callback=lambda page: True,
            discover_callback=lambda page: [],
            download_callback=lambda page, candidate, destination: None,
        )
        status = "skipped"
        try:
            session.open_login()
            print(f"[{index}/{len(providers)}] {provider.provider_id}: visible login opened")
            print("Enter=login completed, s=skip (for example rejected Google login), q=stop queue")
            try:
                action = input().strip().casefold()
            except EOFError:
                action = "s"
            if action == "q":
                status = "stopped"
            elif action in {"", "enter", "done", "erledigt", "ok"}:
                status = "authenticated_pending_probe"
            else:
                status = "auth_required_or_skipped"
        except Exception as exc:  # noqa: BLE001 - continue independently per portal
            status = f"setup_error:{type(exc).__name__}"
            print(f"[{index}/{len(providers)}] {provider.provider_id}: {status}", file=sys.stderr)
            if (
                args.browser_mode == "system_chrome_existing_profile"
                and isinstance(exc, InvoiceCollectionError)
                and exc.code.name == "POLICY_BLOCKED"
            ):
                entries.append(
                    {
                        "provider_id": provider.provider_id,
                        "connector": route.connector,
                        "status": status,
                        "recorded_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                _write_login_progress(entries)
                print("Login queue stopped: close all normal Chrome windows and retry.", file=sys.stderr)
                break
        finally:
            session.close()
        entries.append(
            {
                "provider_id": provider.provider_id,
                "connector": route.connector,
                "status": status,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        _write_login_progress(entries)
        if status == "stopped":
            break
    print(f"Login queue progress: {_login_progress_path()}")
    return 0


def _redacted_probe(page: object) -> bool:
    current_url = str(page.url)  # type: ignore[attr-defined]
    title = str(page.title())  # type: ignore[attr-defined]
    links = page.locator("a").evaluate_all(  # type: ignore[attr-defined]
        """els => els.map(e => ({text:(e.innerText || '').trim().toLowerCase(), href:e.href}))
        .filter(x => /log in|sign in|dashboard|project|account|billing/.test(x.text + ' ' + x.href.toLowerCase()))
        .slice(0, 20)"""
    )
    paths = sorted(
        {
            urlparse(str(item.get("href") or "")).path
            for item in links
            if isinstance(item, dict) and urlparse(str(item.get("href") or "")).path
        }
    )
    print(f"host={urlparse(current_url).hostname} title={title[:120]!r} paths={paths}")
    return True


def command_probe(args: argparse.Namespace) -> int:
    catalog = load_catalog()
    provider, route = browser_route(catalog, args.provider)
    profile = profile_path(provider.provider_id, args.tenant, args.account_alias)
    host = route.allowed_hosts[0]
    session = PlaywrightPersistentSession(
        profile_dir=profile,
        login_url=f"https://{host}/",
        probe_url=f"https://{host}/",
        allowed_hosts=frozenset(route.allowed_hosts),
        browser_mode=args.browser_mode,
        probe_callback=_redacted_probe,
        discover_callback=lambda page: [],
        download_callback=lambda page, candidate, destination: None,
    )
    try:
        session.probe()
    finally:
        session.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xw-invoice-collection")
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor", help="validate local runtime and registry")
    doctor.set_defaults(handler=command_doctor)
    amazon = subparsers.add_parser("amazon-invoice", help="retrieve PDF invoices for a German Amazon Business order")
    amazon.add_argument("--order-id", required=True, type=_amazon_order)
    amazon.add_argument("--tenant", required=True, choices=[tenant.value for tenant in TenantId])
    amazon.add_argument("--month", type=_calendar_month, help="optionally restrict filing to this invoice month")
    amazon.add_argument("--credits", action="store_true", help="retrieve credit notes instead of invoices")
    amazon.set_defaults(handler=command_amazon_invoice)
    catalog = subparsers.add_parser("catalog", help="list registry browser routes")
    catalog.set_defaults(handler=command_catalog)
    login = subparsers.add_parser("login", help="open one visible persistent browser login")
    login.add_argument("--provider", required=True)
    login.add_argument("--tenant", default=TenantId.XW.value, choices=[tenant.value for tenant in TenantId])
    login.add_argument("--account-alias", default="primary")
    login.add_argument("--browser-mode", choices=["system_chrome_cdp", "system_chrome_existing_profile", "playwright_chromium"], default="system_chrome_cdp")
    login.set_defaults(handler=command_login)
    login_all = subparsers.add_parser("login-all", help="open all visible logins sequentially")
    login_all.add_argument("--tenant", default=TenantId.XW.value, choices=[tenant.value for tenant in TenantId])
    login_all.add_argument("--account-alias", default="primary")
    login_all.add_argument("--browser-mode", choices=["system_chrome_cdp", "system_chrome_existing_profile", "playwright_chromium"], default="system_chrome_cdp")
    login_all.add_argument("--providers", nargs="*", help="optional provider order override")
    login_all.set_defaults(handler=command_login_all)
    probe = subparsers.add_parser("probe", help="inspect one portal without sensitive page text")
    probe.add_argument("--provider", required=True)
    probe.add_argument("--tenant", default=TenantId.XW.value, choices=[tenant.value for tenant in TenantId])
    probe.add_argument("--account-alias", default="primary")
    probe.add_argument("--browser-mode", choices=["system_chrome_cdp", "system_chrome_existing_profile", "playwright_chromium"], default="system_chrome_cdp")
    probe.set_defaults(handler=command_probe)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except InvoiceCollectionError as exc:
        print(f"invoice-collection: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary emits actionable setup errors
        detail = type(exc).__name__ if args.command == "amazon-invoice" else str(exc)
        print(f"invoice-collection: {detail}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
