"""Contract tests for the invoice-collection vertical foundation slice."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
from pathlib import Path
import logging
import os
import sqlite3
import subprocess
from threading import Barrier

import fitz
import pytest

from xw_office.services.invoice_collection.connectors.manual_import import ManualImportConnector
from xw_office.services.invoice_collection.auth import secrets as secrets_module
from xw_office.services.invoice_collection.auth.secrets import KeyringSecretStore
from xw_office.services.invoice_collection.connections import ConnectionRepository
from xw_office.services.invoice_collection.domain import (
    AuthStatus,
    ConfigurationStatus,
    DateRange,
    DocumentCandidate,
    DocumentOutcome,
    DocumentType,
    DownloadedArtifact,
    ProviderConnection,
    RouteSettings,
    RunStatus,
    TenantId,
    ValidatedDocument,
    utc_now,
)
from xw_office.services.invoice_collection.errors import (
    DocumentValidationError,
    InvoiceCollectionError,
    InvoiceErrorCode,
)
from xw_office.services.invoice_collection.factories import ConnectorFactoryRegistry
from xw_office.services.invoice_collection.journal import InvoiceJournal
from xw_office.services.invoice_collection.invoice_date import extract_invoice_date_from_text
from xw_office.services.invoice_collection.naming import (
    build_relative_path,
    safe_component,
    workspace_download_path,
)
from xw_office.services.invoice_collection.pipeline import DocumentPipeline
from xw_office.services.invoice_collection.pdf_validation import inspect_pdf
from xw_office.services.invoice_collection.registry import (
    ProviderCatalog,
    ProviderManifest,
    RouteManifest,
)
from xw_office.services.invoice_collection.review import InvoiceReviewService
from xw_office.services.invoice_collection import security as invoice_security
from xw_office.services.invoice_collection.security import redact_sensitive_text
from xw_office.services.invoice_collection.sinks.onedrive_local import OneDriveLocalSink
from xw_office.services.invoice_collection.sinks import onedrive_local as sink_module
from xw_office.services.invoice_collection.orchestrator import CollectionOrchestrator
from xw_office.services.invoice_collection.service import InvoiceCollectionService
from xw_office.core.logging_setup import _SecretRedactionFilter


def _pdf(path: Path, text: str = "invoice") -> Path:
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), text)
        document.save(path)
    return path


def _candidate(
    connection: ProviderConnection,
    *,
    source_id: str,
    external_id: str | None = None,
) -> DocumentCandidate:
    return DocumentCandidate(
        connection=connection,
        route_key="manual_import",
        source_id=source_id,
        external_id=external_id,
        document_type=DocumentType.EXPENSE_INVOICE,
        original_filename="invoice.pdf",
        document_date=date(2026, 11, 7),
    )


def _foundation_connection() -> ProviderConnection:
    return ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="billing"
    )


def _validated_document(
    candidate: DocumentCandidate,
    source: Path,
    relative_path: Path,
) -> ValidatedDocument:
    inspection = inspect_pdf(source)
    return ValidatedDocument(
        candidate=candidate,
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        size_bytes=inspection.size_bytes,
        page_count=inspection.page_count,
        relative_path=relative_path,
        validated_at=utc_now(),
    )


def test_registry_parses_secret_free_catalog() -> None:
    root = Path(__file__).resolve().parents[2]
    catalog = ProviderCatalog.from_yaml(
        root / "markdowns" / "rechnungsautomat_ausgabenpruefung_2026-11" / "PROVIDER_REGISTRY.yaml"
    )
    assert len(catalog.providers) == 18
    assert sum(len(provider.routes) for provider in catalog.providers) == 26
    assert [
        (provider.provider_id, route.route_key, route.maturity)
        for provider in catalog.providers
        for route in provider.routes
        if route.maturity != "planned"
    ] == [("amazon_business", "invoices_api", "experimental")]
    codescene = next(provider for provider in catalog.providers if provider.provider_id == "codescene")
    assert codescene.portal_hosts == ("codescene.com", "billing.stripe.com")
    mollie = next(provider for provider in catalog.providers if provider.provider_id == "mollie_fees")
    mail_route = next(route for route in mollie.routes if route.auth == "microsoft_graph_mail")
    api_route = next(route for route in mollie.routes if route.auth == "api_token")
    assert mail_route.capabilities.mailbox_probe
    assert not mail_route.capabilities.protected_credential
    assert api_route.capabilities.protected_credential
    assert not api_route.capabilities.mailbox_probe


def test_registry_rejects_provider_portal_urls_instead_of_hosts(tmp_path: Path) -> None:
    path = tmp_path / "bad_portal.yaml"
    path.write_text(
        """
schema_version: 2
supported_tenants: [xw]
allowed_document_types: [unknown]
allowed_route_methods: [manual_import]
allowed_provider_categories: [expense]
providers:
  - id: fixture
    label: Fixture
    category: expense
    supported_tenants: [xw]
    document_types: [unknown]
    portal_hosts: ["https://evil.example.test/path"]
    routes: []
""",
        encoding="utf-8",
    )

    with pytest.raises(InvoiceCollectionError) as error:
        ProviderCatalog.from_yaml(path)

    assert error.value.code is InvoiceErrorCode.CONFIGURATION_ERROR


def test_workspace_download_path_sanitizes_traversal_and_windows_devices(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    traversal_path = workspace_download_path(workspace, "../../outside.pdf")
    device_path = workspace_download_path(workspace, "CON.pdf")

    assert traversal_path.parent == workspace.resolve()
    assert traversal_path.name == "outside.pdf"
    assert device_path.parent == workspace.resolve()
    assert device_path.name == "_CON.pdf"
    assert safe_component("LPT1.txt").startswith("_LPT1")


def test_registry_rejects_secret_values_and_unknown_tenant(tmp_path: Path) -> None:
    secret_catalog = tmp_path / "secret.yaml"
    secret_catalog.write_text(
        """
schema_version: 2
supported_tenants: [xw]
allowed_document_types: [unknown]
allowed_route_methods: [manual_import]
allowed_provider_categories: [expense]
providers:
  - id: fixture
    label: Fixture
    category: expense
    supported_tenants: [xw]
    document_types: [unknown]
    api_token: should-not-be-here
    routes: []
""",
        encoding="utf-8",
    )
    with pytest.raises(InvoiceCollectionError) as secret_error:
        ProviderCatalog.from_yaml(secret_catalog)
    assert secret_error.value.code == InvoiceErrorCode.CONFIGURATION_ERROR

    tenant_catalog = tmp_path / "tenant.yaml"
    tenant_catalog.write_text(
        secret_catalog.read_text(encoding="utf-8").replace(
            "    api_token: should-not-be-here\n", "    supported_tenants: [other]\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(InvoiceCollectionError) as tenant_error:
        ProviderCatalog.from_yaml(tenant_catalog)
    assert tenant_error.value.code == InvoiceErrorCode.CONFIGURATION_ERROR


def test_domain_exposes_independent_connection_auth_run_document_and_sync_states() -> None:
    assert ConfigurationStatus.READY.value == "READY"
    assert AuthStatus.NEEDS_LOGIN.value == "NEEDS_LOGIN"
    assert RunStatus.WAITING_FOR_USER.value == "WAITING_FOR_USER"


def test_redaction_never_returns_secret_value() -> None:
    message = redact_sensitive_text("Authorization: Bearer abc123 api_token=secret-value")
    assert "abc123" not in message
    assert "secret-value" not in message
    assert "redacted" in message


def test_windows_local_state_acl_is_private_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_kwargs: object) -> object:
        calls.append(command)
        result = type("Result", (), {})()
        if command[0] == "whoami.exe":
            result.returncode = 0
            result.stdout = '"test-user","S-1-5-21-1-2-3-1001"'
        else:
            result.returncode = 0
            result.stdout = ""
        return result

    monkeypatch.setattr(invoice_security.os, "name", "nt")
    monkeypatch.setattr(invoice_security.subprocess, "run", fake_run)
    invoice_security._apply_windows_private_acl(tmp_path)

    assert calls[0] == ["whoami.exe", "/user", "/fo", "csv", "/nh"]
    assert calls[1][0:2] == ["icacls.exe", str(tmp_path)]
    assert "/inheritance:r" in calls[1]
    assert "*S-1-5-21-1-2-3-1001:(OI)(CI)F" in calls[1]
    assert "*S-1-5-18:(OI)(CI)F" in calls[1]
    assert "*S-1-5-32-544:(OI)(CI)F" in calls[1]
    assert "/T" not in calls[1]
    assert calls[2] == ["icacls.exe", str(tmp_path / "*"), "/reset", "/T", "/C", "/L", "/Q"]

    def failed_icacls(command: list[str], **_kwargs: object) -> object:
        result = type("Result", (), {})()
        if command[0] == "whoami.exe":
            result.returncode = 0
            result.stdout = '"test-user","S-1-5-21-1-2-3-1001"'
        else:
            result.returncode = 5
            result.stdout = "private path"
        return result

    monkeypatch.setattr(invoice_security.subprocess, "run", failed_icacls)
    with pytest.raises(RuntimeError, match="Could not secure") as error:
        invoice_security._apply_windows_private_acl(tmp_path / "failed")
    assert "private path" not in str(error.value)


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL inheritance")
def test_default_repository_recovers_a_journal_with_legacy_acl(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = invoice_security.invoice_collection_dir() / "journal" / "invoice_collection.sqlite3"
    repository = ConnectionRepository(path)
    connection = _foundation_connection()
    repository.save(connection)
    subprocess.run(
        ["icacls.exe", str(path), "/inheritance:r", "/Q"],
        check=True,
        capture_output=True,
    )

    assert ConnectionRepository().list_enabled() == [connection]
    assert InvoiceJournal().path == path


def test_global_log_filter_redacts_bearer_token() -> None:
    record = logging.LogRecord(
        "test", logging.INFO, __file__, 1, "Authorization: Bearer %s", ("abc123",), None
    )
    _SecretRedactionFilter().filter(record)
    assert "abc123" not in record.getMessage()
    assert "redacted" in record.getMessage()


def test_keyring_secret_store_uses_secret_ref_without_plaintext_file() -> None:
    class FakeKeyring:
        values: dict[tuple[str, str], str] = {}

        @classmethod
        def get_password(cls, service: str, key: str) -> str | None:
            return cls.values.get((service, key))

        @classmethod
        def set_password(cls, service: str, key: str, value: str) -> None:
            cls.values[(service, key)] = value

    store = KeyringSecretStore(keyring_module=FakeKeyring)
    store.set("provider/connection/token", "secret-value")
    assert store.get("provider/connection/token") == "secret-value"
    assert FakeKeyring.values == {
        ("xw-office/invoice-collection", "provider/connection/token"): "secret-value"
    }


def test_keyring_secret_store_explains_missing_optional_dependency(monkeypatch) -> None:
    def missing_keyring(module_name: str) -> object:
        assert module_name == "keyring"
        raise ImportError("keyring package is not installed")

    monkeypatch.setattr(secrets_module, "import_module", missing_keyring)

    with pytest.raises(InvoiceCollectionError) as error:
        KeyringSecretStore()

    assert error.value.code == InvoiceErrorCode.CONFIGURATION_ERROR
    assert "keyring" in str(error.value).casefold()


def test_pdf_inspection_rejects_html_with_pdf_extension(tmp_path: Path) -> None:
    path = tmp_path / "invoice.pdf"
    path.write_text("<html>not a pdf</html>", encoding="utf-8")
    with pytest.raises(DocumentValidationError):
        inspect_pdf(path)


def test_pdf_inspection_rejects_oversized_artifact(tmp_path: Path) -> None:
    path = _pdf(tmp_path / "invoice.pdf")
    with pytest.raises(DocumentValidationError, match="zulässige Größe"):
        inspect_pdf(path, max_bytes=8)


def test_encrypted_pdf_is_typed_as_quarantined_and_preserved_locally(
    tmp_path: Path,
) -> None:
    path = tmp_path / "encrypted.pdf"
    with fitz.open() as document:
        document.new_page()
        document.save(
            path,
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw="owner-test-only",
            user_pw="user-test-only",
        )
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
    )
    quarantine = tmp_path / "quarantine"
    pipeline = DocumentPipeline(
        sink=OneDriveLocalSink(tmp_path / "onedrive"),
        quarantine_root=quarantine,
    )

    with pytest.raises(InvoiceCollectionError) as error:
        pipeline.process(DownloadedArtifact(_candidate(connection, source_id="encrypted"), path))

    assert error.value.code is InvoiceErrorCode.QUARANTINED
    assert not path.exists()
    assert (quarantine / "encrypted.pdf").is_file()


def test_onedrive_sink_preflight_rejects_unwritable_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "onedrive"
    destination.mkdir()
    sink = OneDriveLocalSink(destination)
    monkeypatch.setattr("xw_office.services.invoice_collection.sinks.onedrive_local.os.access", lambda *_args: False)

    with pytest.raises(InvoiceCollectionError) as error:
        sink.preflight()

    assert error.value.code is InvoiceErrorCode.DESTINATION_UNAVAILABLE


def test_onedrive_sink_copy_fallback_publishes_when_hardlinks_are_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _pdf(tmp_path / "source.pdf", "Invoice date: 2026-11-07")
    destination = tmp_path / "onedrive"
    destination.mkdir()

    def no_hardlinks(*_args: object) -> None:
        raise OSError("hard links unsupported")

    monkeypatch.setattr(sink_module.os, "link", no_hardlinks)
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(destination))
    result = pipeline.process(
            DownloadedArtifact(_candidate(_foundation_connection(), source_id="fallback"), source)
    )

    assert result.receipt.outcome is DocumentOutcome.NEW
    assert result.receipt.target_path.read_bytes() == source.read_bytes()
    assert not list(destination.rglob("*.tmp"))


def test_onedrive_sink_removes_partial_fallback_target_after_write_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _pdf(tmp_path / "source.pdf", "Invoice date: 2026-11-07")
    destination = tmp_path / "onedrive"
    destination.mkdir()

    def no_hardlinks(*_args: object) -> None:
        raise OSError("hard links unsupported")

    def partial_copy(source_file, destination_file, *_args, **_kwargs) -> None:
        destination_file.write(source_file.read(16))
        raise OSError("simulated disk full")

    monkeypatch.setattr(sink_module.os, "link", no_hardlinks)
    monkeypatch.setattr(sink_module.shutil, "copyfileobj", partial_copy)
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(destination))

    with pytest.raises(InvoiceCollectionError) as error:
        pipeline.process(
            DownloadedArtifact(_candidate(_foundation_connection(), source_id="partial"), source)
        )

    assert error.value.code is InvoiceErrorCode.DESTINATION_UNAVAILABLE
    assert not list(destination.rglob("*.pdf"))
    assert not list(destination.rglob("*.tmp"))


def test_onedrive_sink_concurrent_identical_publish_uses_unique_temporary_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _pdf(tmp_path / "source.pdf", "Invoice date: 2026-11-07")
    destination = tmp_path / "onedrive"
    destination.mkdir()
    barrier = Barrier(2)
    target_check_barrier = Barrier(2)
    temporary_paths: list[str] = []
    original_copyfile = sink_module.shutil.copyfile
    original_exists = Path.exists

    def synchronized_target_check(path: Path) -> bool:
        exists = original_exists(path)
        if path.suffix.casefold() == ".pdf" and path.is_relative_to(destination):
            target_check_barrier.wait(timeout=5)
        return exists

    def concurrent_copy(source_path, destination_path, *args, **kwargs):
        temporary_paths.append(str(destination_path))
        barrier.wait(timeout=5)
        return original_copyfile(source_path, destination_path, *args, **kwargs)

    monkeypatch.setattr(sink_module.shutil, "copyfile", concurrent_copy)
    monkeypatch.setattr(Path, "exists", synchronized_target_check)
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(destination))
    artifact = DownloadedArtifact(_candidate(_foundation_connection(), source_id="same"), source)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(pipeline.process, artifact) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]

    assert len(set(temporary_paths)) == 2
    assert {result.receipt.outcome for result in results} == {
        DocumentOutcome.NEW,
        DocumentOutcome.ALREADY_PRESENT,
    }
    assert len(list(destination.rglob("*.pdf"))) == 1
    assert next(destination.rglob("*.pdf")).read_bytes() == source.read_bytes()


def test_onedrive_sink_concurrent_different_content_never_overwrites_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_source = _pdf(tmp_path / "first.pdf", "Invoice date: 2026-11-07")
    second_source = _pdf(tmp_path / "second.pdf", "Invoice date: 2026-11-08")
    destination = tmp_path / "onedrive"
    destination.mkdir()
    barrier = Barrier(2)
    original_link = sink_module.os.link

    def synchronized_link(source_path, target_path, *args, **kwargs):
        barrier.wait(timeout=5)
        return original_link(source_path, target_path, *args, **kwargs)

    monkeypatch.setattr(sink_module.os, "link", synchronized_link)
    connection = _foundation_connection()
    relative_path = Path("xw") / "2026" / "11" / "fixture" / "shared.pdf"
    documents = [
        _validated_document(
            _candidate(connection, source_id="first"), first_source, relative_path
        ),
        _validated_document(
            _candidate(connection, source_id="second"), second_source, relative_path
        ),
    ]
    sink = OneDriveLocalSink(destination)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(sink.publish, document, source)
            for document, source in zip(documents, (first_source, second_source))
        ]
        receipts = []
        errors = []
        for future in futures:
            try:
                receipts.append(future.result(timeout=10))
            except InvoiceCollectionError as exc:
                errors.append(exc)

    assert len(receipts) == 1
    assert receipts[0].outcome is DocumentOutcome.NEW
    assert len(errors) == 1
    assert errors[0].code is InvoiceErrorCode.DESTINATION_UNAVAILABLE
    target = destination / relative_path
    assert target.read_bytes() in {first_source.read_bytes(), second_source.read_bytes()}
    assert len(list(destination.rglob("*.pdf"))) == 1


def test_pipeline_quarantines_invalid_artifact(tmp_path: Path) -> None:
    source = tmp_path / "broken.pdf"
    source.write_text("not a PDF", encoding="utf-8")
    pipeline = DocumentPipeline(
        sink=OneDriveLocalSink(tmp_path / "onedrive"),
        quarantine_root=tmp_path / "quarantine",
    )
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
    )
    with pytest.raises(DocumentValidationError):
        pipeline.process(
            DownloadedArtifact(_candidate(connection, source_id="broken"), source)
        )
    assert not source.exists()
    assert list((tmp_path / "quarantine").glob("broken.pdf"))


def test_invoice_date_extraction_requires_one_explicitly_labeled_date() -> None:
    assert extract_invoice_date_from_text("Rechnungsdatum: 31.10.2026") == date(2026, 10, 31)
    assert extract_invoice_date_from_text("Invoice date: 2026-11-02") == date(2026, 11, 2)
    assert (
        extract_invoice_date_from_text(
            "Invoice date: 2026-11-02\nRechnungsdatum: 2026-11-03"
        )
        is None
    )
    assert extract_invoice_date_from_text("Payment due: 2026-11-02") is None


def test_pipeline_sends_unknown_or_out_of_period_dates_to_review_folder(tmp_path: Path) -> None:
    destination = tmp_path / "onedrive"
    destination.mkdir()
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="billing"
    )
    candidate_without_date = DocumentCandidate(
        connection=connection,
        route_key="mail_pdf",
        source_id="message:attachment",
        external_id="message:attachment",
        document_type=DocumentType.EXPENSE_INVOICE,
        original_filename="invoice.pdf",
    )
    unknown_source = _pdf(tmp_path / "unknown.pdf", "Invoice amount 25 EUR")
    pipeline = DocumentPipeline(
        sink=OneDriveLocalSink(destination),
        quarantine_root=tmp_path / "quarantine",
        period=DateRange(date(2026, 11, 1), date(2026, 11, 30)),
    )

    unknown_result = pipeline.process(
        DownloadedArtifact(candidate_without_date, unknown_source)
    )
    assert unknown_result.receipt.review_reason == "Rechnungsdatum ungeklärt"
    assert "_needs_review" in unknown_result.receipt.target_path.parts
    assert "11" not in unknown_result.receipt.target_path.parts

    october_candidate = _candidate(connection, source_id="late-october")
    october_candidate = DocumentCandidate(
        connection=october_candidate.connection,
        route_key=october_candidate.route_key,
        source_id=october_candidate.source_id,
        external_id=october_candidate.external_id,
        document_type=october_candidate.document_type,
        original_filename=october_candidate.original_filename,
        document_date=date(2026, 10, 31),
    )
    october_source = _pdf(tmp_path / "october.pdf", "Rechnungsdatum: 31.10.2026")
    with pytest.raises(InvoiceCollectionError) as error:
        pipeline.process(DownloadedArtifact(october_candidate, october_source))
    assert error.value.code is InvoiceErrorCode.OUT_OF_PERIOD
    assert not list(destination.rglob("*october*"))

    october_target = tmp_path / "october-onedrive"
    october_target.mkdir()
    october_pipeline = DocumentPipeline(
        sink=OneDriveLocalSink(october_target),
        quarantine_root=tmp_path / "quarantine",
        period=DateRange(date(2026, 10, 1), date(2026, 10, 31)),
    )
    october_archive_result = october_pipeline.process(
        DownloadedArtifact(
            DocumentCandidate(
                connection=connection,
                route_key="mail_pdf",
                source_id="late-october-extracted",
                external_id="late-october-extracted",
                document_type=DocumentType.EXPENSE_INVOICE,
                original_filename="october.pdf",
            ),
            october_source,
        )
    )
    assert october_archive_result.receipt.review_reason is None
    assert october_archive_result.document.candidate.document_date == date(2026, 10, 31)
    relative_target = october_archive_result.receipt.target_path.relative_to(october_target)
    assert relative_target.parts[1:3] == ("2026", "10")


def test_invoice_journal_migrates_v1_and_rejects_newer_schema(tmp_path: Path) -> None:
    old_path = tmp_path / "old-journal.sqlite3"
    with sqlite3.connect(old_path) as connection:
        connection.execute(
            "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('schema_version', '1')"
        )
    migrated = InvoiceJournal(old_path)
    with sqlite3.connect(old_path) as connection:
        version = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert version == "5"
    assert "collection_runs" in tables
    assert "collection_checkpoints" in tables
    assert "document_provenance" in tables
    assert migrated.path == old_path

    newer_path = tmp_path / "newer-journal.sqlite3"
    with sqlite3.connect(newer_path) as connection:
        connection.execute(
            "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('schema_version', '6')"
        )
    with pytest.raises(RuntimeError, match="newer than supported"):
        InvoiceJournal(newer_path)


def test_invoice_journal_migrates_v4_review_metadata_columns(tmp_path: Path) -> None:
    path = tmp_path / "schema-four.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('schema_version', '4')"
        )
        connection.execute(
            "CREATE TABLE documents (document_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, "
            "connection_id TEXT NOT NULL, provider_id TEXT NOT NULL, route_key TEXT NOT NULL, "
            "external_id TEXT, sha256 TEXT NOT NULL, sink_id TEXT NOT NULL, "
            "relative_path TEXT NOT NULL, outcome TEXT NOT NULL, sync_status TEXT NOT NULL, "
            "created_at TEXT NOT NULL, UNIQUE (tenant_id, sink_id, sha256))"
        )
        connection.execute(
            "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "review-doc", "xw", str(_foundation_connection().connection_id), "fixture",
                "mail_pdf", None, "a" * 64, "onedrive_local_sync",
                "xw/_needs_review/fixture/unknown.pdf", "NEW", "SYNC_PENDING",
                "2026-11-14T00:00:00+00:00",
            ),
        )

    journal = InvoiceJournal(path)
    review = journal.list_review_documents(tenant_id="xw", sink_id="onedrive_local_sync")

    assert len(review) == 1
    assert review[0].document_id == "review-doc"
    assert review[0].document_type is DocumentType.UNKNOWN
    assert review[0].document_date is None
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "5"


def test_invoice_journal_lists_recent_run_and_route_status_without_context_secrets(
    tmp_path: Path,
) -> None:
    journal = InvoiceJournal(tmp_path / "run-history.sqlite3")
    period = DateRange(date(2026, 11, 1), date(2026, 11, 30))
    run_id, resumed = journal.begin_or_resume_run(
        period=period,
        target_fingerprint="target-fingerprint",
        connection_fingerprints={"connection-id": "connection-fingerprint"},
    )
    assert resumed is False
    journal.record_route_status(
        run_id=run_id,
        connection_id="connection-id",
        route_key="mail_pdf",
        status="WAITING_FOR_USER",
        error_code="AUTH_REQUIRED",
    )
    journal.record_checkpoint(
        run_id=run_id,
        connection_id="connection-id",
        route_key="mail_pdf",
        source_id="opaque-source-id",
    )
    journal.finish_run(run_id=run_id, status=RunStatus.PARTIAL)

    runs = journal.list_recent_runs(limit=1)
    routes = journal.list_route_statuses(run_id=run_id)

    assert len(runs) == 1
    assert runs[0].run_id == run_id
    assert runs[0].status == RunStatus.PARTIAL.value
    assert runs[0].period_start == period.start
    assert runs[0].period_end == period.end
    assert runs[0].started_at.tzinfo is not None
    assert [(route.route_key, route.status, route.error_code) for route in routes] == [
        ("mail_pdf", "WAITING_FOR_USER", "AUTH_REQUIRED")
    ]
    assert routes[0].completed_candidates == 1
    assert "target-fingerprint" not in repr(runs)
    assert "connection-fingerprint" not in repr(runs)


def test_invoice_review_resolution_moves_pdf_and_updates_journal_truthfully(
    tmp_path: Path,
) -> None:
    source = _pdf(tmp_path / "unknown-date.pdf")
    archive = tmp_path / "onedrive"
    archive.mkdir()
    sink = OneDriveLocalSink(archive)
    journal = InvoiceJournal(tmp_path / "journal.sqlite3")
    connection = _foundation_connection()
    candidate = DocumentCandidate(
        connection=connection,
        route_key="mail_pdf",
        source_id="message-1:attachment-1",
        external_id="message-1:attachment-1",
        document_type=DocumentType.UNKNOWN,
        original_filename=source.name,
    )
    DocumentPipeline(sink=sink, journal=journal).process(
        DownloadedArtifact(candidate, source)
    )
    review = journal.list_review_documents(
        tenant_id=TenantId.XW.value, sink_id=sink.sink_id
    )[0]
    review_path = sink.target_path_for(review.relative_path)

    result = InvoiceReviewService(journal=journal, sink=sink).resolve(
        document=review,
        document_date=date(2026, 11, 7),
        document_type=DocumentType.EXPENSE_INVOICE,
    )

    assert result.resolved_path.is_file()
    assert result.resolved_path.relative_to(archive).parts[:3] == ("xw", "2026", "11")
    assert not review_path.exists()
    assert result.sync_status.value == "SYNC_PENDING"
    assert result.review_copy_removed
    assert journal.list_review_documents(tenant_id="xw", sink_id=sink.sink_id) == ()
    with sqlite3.connect(journal.path) as db:
        row = db.execute(
            "SELECT relative_path, document_type, document_date, outcome, sync_status "
            "FROM documents WHERE document_id=?",
            (review.document_id,),
        ).fetchone()
    assert row == (
        result.resolved_path.relative_to(archive).as_posix(),
        DocumentType.EXPENSE_INVOICE.value,
        "2026-11-07",
        "REVIEW_RESOLVED",
        "SYNC_PENDING",
    )


def test_invoice_review_resolution_never_overwrites_archive_collision(
    tmp_path: Path,
) -> None:
    source = _pdf(tmp_path / "unknown-date-collision.pdf")
    archive = tmp_path / "onedrive"
    archive.mkdir()
    sink = OneDriveLocalSink(archive)
    journal = InvoiceJournal(tmp_path / "collision-journal.sqlite3")
    connection = _foundation_connection()
    candidate = DocumentCandidate(
        connection=connection,
        route_key="mail_pdf",
        source_id="message-2:attachment-1",
        external_id=None,
        document_type=DocumentType.UNKNOWN,
        original_filename=source.name,
    )
    DocumentPipeline(sink=sink, journal=journal).process(
        DownloadedArtifact(candidate, source)
    )
    review = journal.list_review_documents(tenant_id="xw", sink_id=sink.sink_id)[0]
    review_path = sink.target_path_for(review.relative_path)
    resolution_candidate = DocumentCandidate(
        connection=connection,
        route_key=review.route_key,
        source_id=f"review-resolution:{review.document_id}",
        external_id=None,
        document_type=DocumentType.EXPENSE_INVOICE,
        original_filename=review_path.name,
        document_date=date(2026, 11, 8),
    )
    destination_relative = build_relative_path(
        resolution_candidate, sha256=review.sha256
    )
    collision_path = archive / destination_relative
    collision_path.parent.mkdir(parents=True)
    _pdf(collision_path, "different existing invoice")
    original_collision = collision_path.read_bytes()

    with pytest.raises(InvoiceCollectionError) as raised:
        InvoiceReviewService(journal=journal, sink=sink).resolve(
            document=review,
            document_date=date(2026, 11, 8),
            document_type=DocumentType.EXPENSE_INVOICE,
        )

    assert raised.value.code is InvoiceErrorCode.DESTINATION_UNAVAILABLE
    assert collision_path.read_bytes() == original_collision
    assert review_path.is_file()
    assert journal.review_document_by_path(
        tenant_id="xw", sink_id=sink.sink_id, relative_path=review.relative_path
    ) == review


def test_manual_import_uses_pipeline_and_is_idempotent(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "source.pdf")
    destination = tmp_path / "onedrive"
    destination.mkdir()
    connection = ProviderConnection.create(
        provider_id="fixture_provider",
        tenant_id=TenantId.XW,
        account_alias="fixture",
    )
    connector = ManualImportConnector(connection=connection, files=[source])
    sink = OneDriveLocalSink(destination)
    pipeline = DocumentPipeline(sink=sink, journal=InvoiceJournal(tmp_path / "journal.sqlite3"))

    first = pipeline.process(connector.download(connector.discover()[0], tmp_path / "workspace"))
    second = pipeline.process(connector.download(connector.discover()[0], tmp_path / "workspace-2"))

    assert first.receipt.outcome.value == "NEW"
    assert first.receipt.sync_status.value == "SYNC_PENDING"
    assert second.receipt.outcome.value == "ALREADY_PRESENT"
    assert first.receipt.target_path == second.receipt.target_path
    assert first.receipt.target_path.read_bytes() == source.read_bytes()


def test_same_tenant_cross_route_duplicate_publishes_once_and_merges_safe_provenance(
    tmp_path: Path,
) -> None:
    source = _pdf(tmp_path / "invoice.pdf", "Invoice date: 2026-11-05")
    conflicting_source = _pdf(tmp_path / "changed.pdf", "Invoice date: 2026-11-06")
    destination = tmp_path / "onedrive"
    destination.mkdir()
    journal_path = tmp_path / "journal.sqlite3"
    journal = InvoiceJournal(journal_path)
    pipeline = DocumentPipeline(
        sink=OneDriveLocalSink(destination),
        journal=journal,
    )
    mail_connection = ProviderConnection.create(
        provider_id="browserstack",
        tenant_id=TenantId.XW,
        account_alias="billing",
    )
    api_connection = ProviderConnection.create(
        provider_id="mollie_fees",
        tenant_id=TenantId.XW,
        account_alias="fees",
    )
    mail_candidate = DocumentCandidate(
        connection=mail_connection,
        route_key="mail_pdf",
        source_id="opaque-mail-source",
        external_id=None,
        document_type=DocumentType.EXPENSE_INVOICE,
        original_filename="invoice.pdf",
        document_date=date(2026, 11, 5),
    )
    api_candidate = DocumentCandidate(
        connection=api_connection,
        route_key="invoices_api",
        source_id="opaque-api-source",
        external_id="private-api-resource-id",
        document_type=DocumentType.FEE_INVOICE,
        original_filename="invoice.pdf",
        document_date=date(2026, 11, 5),
    )

    first = pipeline.process(DownloadedArtifact(mail_candidate, source))
    duplicate = pipeline.process(DownloadedArtifact(api_candidate, source))

    assert first.receipt.outcome is DocumentOutcome.NEW
    assert duplicate.receipt.outcome is DocumentOutcome.ALREADY_PRESENT
    assert first.receipt.target_path == duplicate.receipt.target_path
    assert len(list(destination.rglob("*.pdf"))) == 1
    provenance = journal.list_provenance(
        tenant_id=TenantId.XW.value,
        sink_id=OneDriveLocalSink.sink_id,
        sha256=first.document.sha256,
    )
    assert {item.route_key for item in provenance} == {"mail_pdf", "invoices_api"}
    assert all("private-api-resource-id" not in item.source_id_hash for item in provenance)
    assert b"private-api-resource-id" not in journal_path.read_bytes()

    changed_api_candidate = DocumentCandidate(
        connection=api_connection,
        route_key="invoices_api",
        source_id="changed-api-source",
        external_id="private-api-resource-id",
        document_type=DocumentType.FEE_INVOICE,
        original_filename="invoice.pdf",
        document_date=date(2026, 11, 6),
    )
    with pytest.raises(InvoiceCollectionError) as error:
        pipeline.process(DownloadedArtifact(changed_api_candidate, conflicting_source))
    assert error.value.code is InvoiceErrorCode.CONTENT_CONFLICT


def test_orchestrator_returns_safe_provenance_route_labels_for_duplicate(
    tmp_path: Path,
) -> None:
    source = _pdf(tmp_path / "invoice.pdf", "Invoice date: 2026-11-05")
    destination = tmp_path / "onedrive"
    destination.mkdir()
    journal = InvoiceJournal(tmp_path / "journal.sqlite3")
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(destination), journal=journal)
    mail_connection = ProviderConnection.create(
        provider_id="browserstack", tenant_id=TenantId.XW, account_alias="billing"
    )
    api_connection = ProviderConnection.create(
        provider_id="mollie_fees", tenant_id=TenantId.XW, account_alias="fees"
    )

    class FixtureConnector:
        route_key = "fixture"

        def __init__(self, candidate: DocumentCandidate) -> None:
            self.connection = candidate.connection
            self.candidate = candidate

        def discover(self) -> list[DocumentCandidate]:
            return [self.candidate]

        def download(self, candidate, workspace, cancel=None):
            return DownloadedArtifact(candidate=candidate, path=source)

    mail_candidate = DocumentCandidate(
        connection=mail_connection,
        route_key="mail_pdf",
        source_id="opaque-mail-id",
        external_id=None,
        document_type=DocumentType.EXPENSE_INVOICE,
        original_filename="invoice.pdf",
        document_date=date(2026, 11, 5),
    )
    api_candidate = DocumentCandidate(
        connection=api_connection,
        route_key="invoices_api",
        source_id="opaque-api-id",
        external_id="private-api-resource-id",
        document_type=DocumentType.FEE_INVOICE,
        original_filename="invoice.pdf",
        document_date=date(2026, 11, 5),
    )
    orchestrator = CollectionOrchestrator(pipeline, journal=journal)

    orchestrator.collect([FixtureConnector(mail_candidate)])
    result = orchestrator.collect([FixtureConnector(api_candidate)])

    assert result.items[0].provenance == (
        "browserstack/mail_pdf",
        "mollie_fees/invoices_api",
    )
    assert "private-api-resource-id" not in result.items[0].provenance


def test_same_content_is_not_deduplicated_across_tenants(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "source.pdf")
    destination = tmp_path / "onedrive"
    destination.mkdir()
    sink = OneDriveLocalSink(destination)
    pipeline = DocumentPipeline(sink=sink)
    xw = ProviderConnection.create(provider_id="fixture", tenant_id=TenantId.XW, account_alias="a")
    wuedara = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.WUEDARA, account_alias="a"
    )
    first = pipeline.process(
        DownloadedArtifact(_candidate(xw, source_id="one"), source)
    )
    second = pipeline.process(
        DownloadedArtifact(_candidate(wuedara, source_id="two"), source)
    )
    assert first.receipt.target_path != second.receipt.target_path
    assert first.receipt.target_path.exists()
    assert second.receipt.target_path.exists()


def test_external_id_with_different_hash_is_a_conflict(tmp_path: Path) -> None:
    first_source = _pdf(tmp_path / "first.pdf", "one")
    second_source = _pdf(tmp_path / "second.pdf", "two")
    destination = tmp_path / "onedrive"
    destination.mkdir()
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
    )
    journal = InvoiceJournal(tmp_path / "journal.sqlite3")
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(destination), journal=journal)
    pipeline.process(
        DownloadedArtifact(
            _candidate(connection, source_id="one", external_id="invoice-1"), first_source
        )
    )
    assert b"invoice-1" not in (tmp_path / "journal.sqlite3").read_bytes()
    with sqlite3.connect(tmp_path / "journal.sqlite3") as db:
        assert db.execute(
            "SELECT external_id FROM documents"
        ).fetchone()[0] is None
    assert journal.has_external_id(
        connection_id=str(connection.connection_id),
        route_key="manual_import",
        external_id="invoice-1",
    ) is not None
    with pytest.raises(InvoiceCollectionError) as error:
        pipeline.process(
            DownloadedArtifact(
                _candidate(connection, source_id="two", external_id="invoice-1"), second_source
            )
        )
    assert error.value.code == InvoiceErrorCode.CONTENT_CONFLICT


def test_invoice_journal_migrates_legacy_external_ids_to_hashes(tmp_path: Path) -> None:
    path = tmp_path / "legacy-journal.sqlite3"
    InvoiceJournal(path)
    connection = _foundation_connection()
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO documents(document_id, tenant_id, connection_id, provider_id, "
            "route_key, external_id, sha256, sink_id, relative_path, outcome, sync_status, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-doc", "xw", str(connection.connection_id), "fixture", "invoices_api",
                "legacy-private-id", "a" * 64, "local", "invoice.pdf", "NEW",
                "SYNC_PENDING", "2026-11-14T00:00:00+00:00",
            ),
        )
        db.execute(
            "UPDATE schema_meta SET value='3' WHERE key='schema_version'"
        )

    migrated = InvoiceJournal(path)

    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT external_id FROM documents WHERE document_id='legacy-doc'"
        ).fetchone()[0] is None
        assert db.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "5"
    assert migrated.has_external_id(
        connection_id=str(connection.connection_id),
        route_key="invoices_api",
        external_id="legacy-private-id",
    ) == ("a" * 64, "NEW")


def test_orchestrator_continues_after_one_connector_failure(tmp_path: Path) -> None:
    valid = _pdf(tmp_path / "valid.pdf")
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
    )
    good = ManualImportConnector(connection=connection, files=[valid])
    bad = ManualImportConnector(connection=connection, files=[tmp_path / "missing.pdf"])
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(tmp_path / "onedrive"))
    (tmp_path / "onedrive").mkdir()
    summary = CollectionOrchestrator(pipeline, workspace_root=tmp_path).collect([bad, good])
    assert len(summary.items) == 2
    assert any(item.error for item in summary.items)
    assert any(item.outcome is not None and item.outcome.value == "NEW" for item in summary.items)


def test_orchestrator_isolates_discovery_failure_and_uses_connection_lock(
    tmp_path: Path,
) -> None:
    source = _pdf(tmp_path / "after-discovery-error.pdf")
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
    )

    class BrokenDiscovery:
        route_key = "broken"

        def __init__(self) -> None:
            self.connection = connection

        def discover(self) -> list[DocumentCandidate]:
            raise RuntimeError("authorization token must not be shown")

        def download(self, candidate: DocumentCandidate, workspace: Path, cancel: object = None):
            raise AssertionError("download should not be called")

    good = ManualImportConnector(connection=connection, files=[source])
    sink_root = tmp_path / "onedrive"
    sink_root.mkdir()
    summary = CollectionOrchestrator(
        DocumentPipeline(sink=OneDriveLocalSink(sink_root)), workspace_root=tmp_path
    ).collect([BrokenDiscovery(), good])  # type: ignore[list-item]
    assert summary.new_count == 1
    failed = next(item for item in summary.items if item.route_key == "broken")
    assert failed.error == "INTERNAL_ERROR: RuntimeError"
    assert "token" not in failed.error.casefold()


def test_orchestrator_limits_parallel_connector_workers(tmp_path: Path) -> None:
    source_one = _pdf(tmp_path / "one.pdf", "one")
    source_two = _pdf(tmp_path / "two.pdf", "two")
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
    )
    sink_root = tmp_path / "onedrive"
    sink_root.mkdir()
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(sink_root))
    connectors = [
        ManualImportConnector(connection=connection, files=[source_one]),
        ManualImportConnector(connection=connection, files=[source_two]),
    ]
    summary = CollectionOrchestrator(
        pipeline, workspace_root=tmp_path, max_workers=2
    ).collect(connectors)
    assert summary.new_count == 2


def test_orchestrator_honors_cooperative_cancellation_before_start(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "cancelled.pdf")
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
    )
    connector = ManualImportConnector(connection=connection, files=[source])
    sink_root = tmp_path / "onedrive"
    sink_root.mkdir()
    pipeline = DocumentPipeline(sink=OneDriveLocalSink(sink_root))

    class Cancelled:
        cancelled = True

    summary = CollectionOrchestrator(pipeline).collect([connector], cancel=Cancelled())
    assert summary.cancelled is True
    assert summary.items == ()


def test_connection_repository_round_trips_metadata_without_secret_values(tmp_path: Path) -> None:
    repository = ConnectionRepository(tmp_path / "connections.sqlite3")
    value = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.WUEDARA,
        account_alias="billing",
    )
    repository.save(value)
    loaded = repository.list_enabled()
    assert loaded == [value]


def test_connection_repository_lists_and_toggles_disabled_connections(tmp_path: Path) -> None:
    repository = ConnectionRepository(tmp_path / "connections.sqlite3")
    value = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.XW,
        account_alias="billing",
        enabled=False,
    )
    repository.save(value)

    connections, issues = repository.list_all_with_issues()
    assert connections == [value]
    assert issues == []
    assert repository.list_enabled() == []

    assert repository.set_enabled(value.connection_id, True)
    assert repository.list_enabled()[0].enabled is True
    assert repository.set_enabled(value.connection_id, False)
    assert repository.list_enabled() == []


def test_collection_isolates_invalid_saved_connection_and_keeps_valid_accounts_running(
    tmp_path: Path,
) -> None:
    source = _pdf(tmp_path / "valid-account.pdf")
    repository_path = tmp_path / "connections.sqlite3"
    repository = ConnectionRepository(repository_path)
    valid = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.XW,
        account_alias="billing",
        route_settings=(
            RouteSettings(route_key="manual_import", options={"connector": "fixture"}),
        ),
    )
    invalid = ProviderConnection.create(
        provider_id="legacy",
        tenant_id=TenantId.XW,
        account_alias="invalid",
    )
    repository.save(valid)
    with sqlite3.connect(repository_path) as connection:
        connection.execute(
            "INSERT INTO provider_connections VALUES (?, ?, ?, ?, ?, ?)",
            (
                str(invalid.connection_id),
                "legacy",
                "invalid-tenant",
                "invalid",
                1,
                "[]",
            ),
        )
    factories = ConnectorFactoryRegistry()
    factories.register(
        "fixture",
        lambda saved, _settings, _period: ManualImportConnector(
            connection=saved, files=[source]
        ),
    )
    target = tmp_path / "onedrive"
    target.mkdir()

    run = InvoiceCollectionService(
        connections=repository,
        factories=factories,
        target_root=target,
        journal=InvoiceJournal(tmp_path / "journal.sqlite3"),
    ).collect_active()

    assert run.status is RunStatus.PARTIAL
    assert run.summary.new_count == 1
    assert len(run.issues) == 1
    assert run.issues[0].route_key == "connection_configuration"
    assert run.issues[0].message.startswith("CONFIGURATION_ERROR:")
    assert run.issues[0].provider_id is None
    assert run.issues[0].tenant_id is None
    assert run.issues[0].account_alias is None


def test_connector_factory_registry_never_loads_yaml_import_paths() -> None:
    registry = ConnectorFactoryRegistry()
    registry.register("fixture", lambda connection, settings: object())  # type: ignore[arg-type]
    assert registry.keys() == ("fixture",)
    with pytest.raises(ValueError):
        registry.register(
            "package.module", lambda connection, settings: object()
        )  # type: ignore[arg-type]
    with pytest.raises(InvoiceCollectionError) as error:
        registry.create("unknown", ProviderConnection.create(
            provider_id="fixture", tenant_id=TenantId.XW, account_alias="a"
        ), object())  # type: ignore[arg-type]
    assert error.value.code == InvoiceErrorCode.CONFIGURATION_ERROR


def test_collection_service_wires_saved_routes_to_factory_and_orchestrator(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "saved-route.pdf")
    repository = ConnectionRepository(tmp_path / "connections.sqlite3")
    connection = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.XW,
        account_alias="billing",
        route_settings=(
            RouteSettings(route_key="manual_import", options={"connector": "fixture"}),
        ),
    )
    repository.save(connection)
    factories = ConnectorFactoryRegistry()
    selected_period = DateRange(date(2026, 11, 1), date(2026, 11, 30))
    received_periods: list[DateRange | None] = []

    def make_connector(saved: ProviderConnection, settings: RouteSettings, period: DateRange | None):
        received_periods.append(period)
        return ManualImportConnector(connection=saved, files=[source])

    factories.register(
        "fixture",
        make_connector,
    )
    target = tmp_path / "onedrive"
    target.mkdir()
    journal = InvoiceJournal(tmp_path / "journal.sqlite3")
    service = InvoiceCollectionService(
        connections=repository,
        factories=factories,
        target_root=target,
        journal=journal,
    )
    run = service.collect_active(period=selected_period)
    assert run.issues == ()
    assert run.summary.new_count == 1
    assert run.status is RunStatus.SUCCEEDED
    assert run.run_id is not None
    assert journal.run_status(run.run_id) == RunStatus.SUCCEEDED.value
    assert journal.checkpoint_count(run_id=run.run_id, route_key="manual_import") == 1
    assert received_periods == [selected_period]
    item = run.summary.items[0]
    assert item.provider_id == "fixture"
    assert item.tenant_id == "xw"
    assert item.account_alias == "billing"
    assert item.display_name == "saved-route.pdf"

    repeated = service.collect_active(period=selected_period)
    assert repeated.status is RunStatus.SUCCEEDED
    assert repeated.resumed is False
    assert repeated.run_id != run.run_id
    assert repeated.summary.new_count == 0
    assert repeated.summary.existing_count == 1


def test_collection_checkpoint_is_not_written_when_pipeline_fails(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "pipeline-failure.pdf")
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="billing"
    )
    candidate = _candidate(connection, source_id="candidate-1")
    artifact = DownloadedArtifact(candidate=candidate, path=source)
    journal = InvoiceJournal(tmp_path / "pipeline-failure-journal.sqlite3")
    run_id, resumed = journal.begin_or_resume_run(
        period=DateRange(date(2026, 11, 1), date(2026, 11, 30)),
        target_fingerprint="target-fingerprint",
        connection_fingerprints={str(connection.connection_id): "connection-fingerprint"},
    )
    assert resumed is False

    class FailingPipeline:
        sink = OneDriveLocalSink(tmp_path / "unused-target")

        def process(self, _artifact: DownloadedArtifact):
            raise RuntimeError("pipeline failed")

    class Connector:
        route_key = "manual_import"

        def discover(self) -> list[DocumentCandidate]:
            return [candidate]

        def download(self, _candidate, _workspace, _cancel=None) -> DownloadedArtifact:
            return artifact

    summary = CollectionOrchestrator(
        FailingPipeline(), journal=journal, run_id=run_id  # type: ignore[arg-type]
    ).collect([Connector()])

    assert summary.error_count == 1
    assert journal.checkpoint_count(run_id=run_id, route_key="manual_import") == 0


def test_collection_service_marks_run_waiting_when_every_route_needs_auth(
    tmp_path: Path,
) -> None:
    repository = ConnectionRepository(tmp_path / "auth-connections.sqlite3")
    connection = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.XW,
        account_alias="billing",
        route_settings=(
            RouteSettings(route_key="mail_pdf", options={"connector": "fixture"}),
        ),
    )
    repository.save(connection)

    class NeedsLoginConnector:
        route_key = "mail_pdf"

        def __init__(self, saved: ProviderConnection) -> None:
            self.connection = saved

        def discover(self) -> list[object]:
            raise InvoiceCollectionError(
                InvoiceErrorCode.AUTH_REQUIRED, "Microsoft-Anmeldung erforderlich"
            )

        def download(self, *_args: object) -> object:
            raise AssertionError("download must not run before authentication")

    factories = ConnectorFactoryRegistry()
    factories.register(
        "fixture",
        lambda saved, _settings, _period: NeedsLoginConnector(saved),  # type: ignore[arg-type]
    )
    target = tmp_path / "auth-onedrive"
    target.mkdir()
    journal = InvoiceJournal(tmp_path / "auth-journal.sqlite3")

    run = InvoiceCollectionService(
        connections=repository,
        factories=factories,
        target_root=target,
        journal=journal,
    ).collect_active()

    assert run.status is RunStatus.WAITING_FOR_USER
    assert run.run_id is not None
    assert journal.run_status(run.run_id) == RunStatus.WAITING_FOR_USER.value
    routes = journal.list_route_statuses(run_id=run.run_id)
    assert len(routes) == 1
    assert routes[0].status == "WAITING_FOR_USER"
    assert routes[0].error_code == "AUTH_REQUIRED"


def test_collection_service_retries_only_requested_active_route(tmp_path: Path) -> None:
    first_source = _pdf(tmp_path / "first-route.pdf")
    second_source = _pdf(tmp_path / "second-route.pdf")
    repository = ConnectionRepository(tmp_path / "retry-connections.sqlite3")
    first = ProviderConnection.create(
        provider_id="fixture_one",
        tenant_id=TenantId.XW,
        account_alias="first",
        route_settings=(
            RouteSettings(route_key="manual_import", options={"connector": "fixture"}),
        ),
    )
    second = ProviderConnection.create(
        provider_id="fixture_two",
        tenant_id=TenantId.XW,
        account_alias="second",
        route_settings=(
            RouteSettings(route_key="manual_import", options={"connector": "fixture"}),
        ),
    )
    repository.save(first)
    repository.save(second)
    created: list[str] = []
    factories = ConnectorFactoryRegistry()

    def make_connector(
        saved: ProviderConnection, _settings: RouteSettings, _period: DateRange | None
    ):
        created.append(saved.provider_id)
        source = first_source if saved.connection_id == first.connection_id else second_source
        return ManualImportConnector(connection=saved, files=[source])

    factories.register("fixture", make_connector)
    target = tmp_path / "retry-onedrive"
    target.mkdir()
    service = InvoiceCollectionService(
        connections=repository,
        factories=factories,
        target_root=target,
        journal=InvoiceJournal(tmp_path / "retry-journal.sqlite3"),
    )

    run = service.collect_active(
        route_targets={(str(first.connection_id), "manual_import")}
    )

    assert created == ["fixture_one"]
    assert run.connection_ids == (str(first.connection_id),)
    assert len(run.summary.items) == 1
    assert run.summary.items[0].provider_id == "fixture_one"
    assert run.summary.new_count == 1


def test_service_resumes_cancelled_run_with_same_context_without_persisting_target_or_mailbox(
    tmp_path: Path,
) -> None:
    source = _pdf(tmp_path / "resume-route.pdf")
    repository = ConnectionRepository(tmp_path / "connections.sqlite3")
    connection = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.XW,
        account_alias="billing",
        route_settings=(
            RouteSettings(
                route_key="manual_import",
                options={
                    "connector": "fixture",
                    "mailbox": "billing@example.test",
                    "sender_domains": "vendor.example.test",
                },
            ),
        ),
    )
    repository.save(connection)
    factories = ConnectorFactoryRegistry()
    factories.register(
        "fixture",
        lambda saved, _settings, _period: ManualImportConnector(
            connection=saved, files=[source]
        ),
    )
    target = tmp_path / "resume-onedrive"
    target.mkdir()
    journal_path = tmp_path / "resume-journal.sqlite3"
    journal = InvoiceJournal(journal_path)
    service = InvoiceCollectionService(
        connections=repository,
        factories=factories,
        target_root=target,
        journal=journal,
    )

    class Cancelled:
        cancelled = True

    period = DateRange(date(2026, 11, 1), date(2026, 11, 30))
    interrupted = service.collect_active(period=period, cancel=Cancelled())
    assert interrupted.status is RunStatus.CANCELLED
    assert interrupted.run_id is not None
    assert journal.run_status(interrupted.run_id) == RunStatus.CANCELLED.value

    resumed = service.collect_active(period=period)

    assert resumed.run_id == interrupted.run_id
    assert resumed.resumed is True
    assert resumed.status is RunStatus.SUCCEEDED
    assert journal.run_status(resumed.run_id or "") == RunStatus.SUCCEEDED.value
    assert journal.checkpoint_count(
        run_id=resumed.run_id or "", route_key="manual_import"
    ) == 1
    journal_bytes = journal_path.read_bytes()
    assert b"billing@example.test" not in journal_bytes
    assert str(target).encode("utf-8") not in journal_bytes


def test_orchestrator_reports_empty_route_without_source_identifiers(tmp_path: Path) -> None:
    connection = ProviderConnection.create(
        provider_id="fixture", tenant_id=TenantId.XW, account_alias="billing"
    )

    class EmptyConnector:
        route_key = "fixture_mail"

        def __init__(self) -> None:
            self.connection = connection

        def discover(self) -> list[object]:
            return []

        def download(self, *_args: object) -> object:
            raise AssertionError("empty route must not download")

    sink_root = tmp_path / "onedrive"
    sink_root.mkdir()
    summary = CollectionOrchestrator(
        DocumentPipeline(sink=OneDriveLocalSink(sink_root))
    ).collect([EmptyConnector()])

    assert len(summary.items) == 1
    item = summary.items[0]
    assert item.route_key == "fixture_mail"
    assert item.provider_id == "fixture"
    assert item.tenant_id == "xw"
    assert item.account_alias == "billing"
    assert item.outcome is None
    assert item.error is None


def test_collection_service_blocks_saved_route_that_catalog_marks_planned(tmp_path: Path) -> None:
    repository = ConnectionRepository(tmp_path / "connections.sqlite3")
    connection = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.XW,
        account_alias="billing",
        route_settings=(
            RouteSettings(route_key="mail_pdf", options={"connector": "fixture"}),
        ),
    )
    repository.save(connection)
    factories = ConnectorFactoryRegistry()
    factories.register("fixture", lambda *_args: pytest.fail("planned route factory invoked"))
    catalog = ProviderCatalog(
        schema_version=2,
        providers=(
            ProviderManifest(
                provider_id="fixture",
                label="Fixture",
                category="expense",
                supported_tenants=frozenset({"xw"}),
                document_types=frozenset({"expense_invoice"}),
                routes=(
                    RouteManifest(
                        route_key="mail_pdf",
                        method="mail",
                        connector="graph_mail_attachment",
                        priority=10,
                        maturity="planned",
                    ),
                ),
            ),
        ),
    )
    target = tmp_path / "onedrive"
    target.mkdir()
    run = InvoiceCollectionService(
        connections=repository,
        factories=factories,
        target_root=target,
        journal=InvoiceJournal(tmp_path / "journal.sqlite3"),
        catalog=catalog,
    ).collect_active()
    assert run.summary.items == ()
    assert len(run.issues) == 1
    assert run.issues[0].message.startswith("UNSUPPORTED_ACCOUNT:")


def test_collection_service_uses_catalog_connector_for_verified_route(tmp_path: Path) -> None:
    repository = ConnectionRepository(tmp_path / "connections.sqlite3")
    connection = ProviderConnection.create(
        provider_id="fixture",
        tenant_id=TenantId.XW,
        account_alias="billing",
        route_settings=(
            RouteSettings(route_key="mail_pdf", options={"connector": "untrusted_override"}),
        ),
    )
    repository.save(connection)
    target = tmp_path / "onedrive"
    target.mkdir()
    factory_calls: list[str] = []

    class EmptyMailConnector:
        route_key = "mail_pdf"

        def __init__(self, saved: ProviderConnection) -> None:
            self.connection = saved

        def discover(self) -> list[DocumentCandidate]:
            return []

        def download(self, *_args: object, **_kwargs: object) -> DownloadedArtifact:
            pytest.fail("empty connector should not download")

    def canonical_factory(
        saved: ProviderConnection, _settings: RouteSettings, _period: DateRange | None
    ) -> EmptyMailConnector:
        factory_calls.append("canonical_mail_connector")
        return EmptyMailConnector(saved)

    factories = ConnectorFactoryRegistry()
    factories.register("canonical_mail_connector", canonical_factory)
    factories.register(
        "untrusted_override",
        lambda *_args: pytest.fail("saved connector override must not be used"),
    )
    catalog = ProviderCatalog(
        schema_version=2,
        providers=(
            ProviderManifest(
                provider_id="fixture",
                label="Fixture",
                category="expense",
                supported_tenants=frozenset({"xw"}),
                document_types=frozenset({"expense_invoice"}),
                routes=(
                    RouteManifest(
                        route_key="mail_pdf",
                        method="mail",
                        connector="canonical_mail_connector",
                        priority=10,
                        maturity="verified",
                    ),
                ),
            ),
        ),
    )

    run = InvoiceCollectionService(
        connections=repository,
        factories=factories,
        target_root=target,
        journal=InvoiceJournal(tmp_path / "journal.sqlite3"),
        catalog=catalog,
    ).collect_active()

    assert factory_calls == ["canonical_mail_connector"]
    assert run.issues == ()
