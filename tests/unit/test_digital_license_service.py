import json
import types
from collections.abc import Callable
from pathlib import Path
from threading import Event, Lock, Thread
from unittest.mock import Mock

import pytest

from xw_office.services.digital_licenses import DigitalLicenseService
from xw_office.services.digital_licenses.service import DigitalLicenseCase, DigitalLicenseLine
from xw_office.services.layout.service import LayoutToolsService
from xw_office.services.products.catalog import ProductCatalogService
from xw_office.core import onedrive_paths
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.services.wix.client import WixOrderItem


class _Invoices:
    def load_invoice_summaries(self, *, status: int | None, limit: int, offset: int) -> list[InvoiceSummary]:
        if status not in {100, 1000}:
            return []
        if status == 1000:
            return []
        return [
            InvoiceSummary(
                id="inv-1",
                invoiceNumber="RE-1",
                status=100,
                contact_name="Anna Example",
                order_reference="12345",
            )
        ]


class _FinalizedInvoices:
    def load_invoice_summaries(
        self,
        *,
        status: int | None,
        limit: int,
        offset: int,
    ) -> list[InvoiceSummary]:
        if status != 200:
            return []
        return [
            InvoiceSummary(
                id="inv-finalized",
                invoiceNumber="RE-262256",
                status=200,
                contact_name="Anna Example",
                order_reference="12345",
            )
        ]


class _Wix:
    def sheet_music_print_countries(self) -> frozenset[str]:
        return frozenset({"DE", "AT"})

    def is_reference_manual_digital_license(self, reference: str, *, use_cache: bool = True) -> bool:
        assert use_cache is False
        return reference == "12345"

    def resolve_order_summary(self, reference: str, *, use_cache: bool = True) -> dict[str, str]:
        return {"wix_customer_name": "Anna Example", "wix_customer_email": "anna@example.test", "wix_billing_country_code": "PT"}

    def fetch_order_line_items(self, reference: str) -> list[WixOrderItem]:
        return [
            WixOrderItem(sku="XW-1", name="Playable Piece", qty=1),
            WixOrderItem(sku="HANDLING", name="Digital Delivery Handling", qty=1),
        ]


class _WixCustom(_Wix):
    def fetch_order_line_items(self, reference: str) -> list[WixOrderItem]:
        return [WixOrderItem(sku="", name="Spezialarrangement", qty=1)]


class _WixCompanyAndContact(_Wix):
    def resolve_order_summary(self, reference: str, *, use_cache: bool = True) -> dict[str, str]:
        return {
            **super().resolve_order_summary(reference, use_cache=use_cache),
            "wix_customer_name": "",
            "wix_customer_company": "University of Florida",
            "wix_customer_person_name": "Sienamarie Fox",
            "wix_customer_email": "sienamarie.fox@example.test",
        }


class _WixFulfillment(_Wix):
    def __init__(self, *, block_create: bool = False, fail_after_accept: bool = False) -> None:
        self.status = ""
        self.create_calls = 0
        self.entered = Event()
        self.release = Event()
        if not block_create:
            self.release.set()
        self.fail_after_accept = fail_after_accept

    def fulfillment_status(self, _reference: str) -> str:
        return self.status

    def get_fulfillable_items(self, _reference: str) -> list[dict[str, object]]:
        return [{"id": "line-1", "quantity": 1}]

    def create_fulfillment(
        self,
        _reference: str,
        items: list[dict[str, object]],
        *,
        notify_customer: bool,
    ) -> bool:
        assert items == [{"id": "line-1", "quantity": 1}]
        assert notify_customer is False
        self.create_calls += 1
        self.entered.set()
        assert self.release.wait(3)
        self.status = "FULFILLED"
        if self.fail_after_accept:
            raise TimeoutError("Wix accepted fulfillment; response timed out")
        return True


class _WixRegularDigital(_Wix):
    def is_reference_manual_digital_license(self, reference: str, *, use_cache: bool = True) -> bool:
        assert use_cache is False
        return False


class _Catalog:
    def __init__(self, pdf: Path) -> None:
        self.pdf = pdf

    def resolve_sku(self, sku: str) -> object:
        return type("Product", (), {"sku": sku, "print_file_path": str(self.pdf)})()

    def resolve_print_config(self, sku: str, *, title: str) -> dict[str, str]:
        return {}

    def set_print_file_path(self, sku: str, path: str) -> None:
        self.pdf = Path(path)


class _Layout:
    pass


class _Secrets:
    def get_secret(self, key: str) -> str:
        return ""


class _Settings:
    def __init__(self, raw: str | None = None) -> None:
        self._values = {"digital_licenses.completed": raw} if raw is not None else {}
        self._lock = Lock()

    def get_value_json(self, key: str) -> str | None:
        with self._lock:
            return self._values.get(key)

    def set_value_json(self, key: str, value_json: str) -> None:
        with self._lock:
            self._values[key] = value_json

    def mutate_value_json(self, key: str, mutator: Callable[[str | None], str]) -> None:
        with self._lock:
            current = self._values.get(key)
            self._values[key] = mutator(current)


def _service(
    settings: _Settings, pdf: Path, wix: object | None = None, *, approved_legacy_wix_order_ids: tuple[str, ...] = (),
) -> DigitalLicenseService:
    return DigitalLicenseService(
        invoices=_Invoices(),  # type: ignore[arg-type]
        wix_orders=wix or _Wix(),  # type: ignore[arg-type]
        catalog=_Catalog(pdf),  # type: ignore[arg-type]
        layout=_Layout(),  # type: ignore[arg-type]
        secret_service=_Secrets(),  # type: ignore[arg-type]
        settings_repo=settings,  # type: ignore[arg-type]
        approved_legacy_wix_order_ids=approved_legacy_wix_order_ids,
    )


def test_invoice_attachment_uses_local_onedrive_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "business"
    root.mkdir()
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [("OneDrive - XeisWorks", root)])
    service = _service(_Settings(), tmp_path / "source.pdf")
    directories: list[Path] = []
    monkeypatch.setattr(
        service._invoices, "export_final_invoice_pdf",  # noqa: SLF001
        lambda invoice_id, directory: directories.append(directory) or directory / "invoice.pdf",
        raising=False,
    )
    case = DigitalLicenseCase("inv-1", "RE-1", "123", "Test", "test@example.test", [])

    service._prepare_invoice_attachment(case)  # noqa: SLF001

    assert directories == [root / "02 XeisWorks" / "24 Digitale Lizensierung" / ".xw-office-invoices" / "inv-1"]


def test_manual_license_wix_fulfillment_claim_prevents_duplicate_across_services(
    tmp_path: Path,
) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    settings = _Settings()
    wix = _WixFulfillment()
    first_service = _service(settings, pdf, wix=wix)
    second_service = _service(settings, pdf, wix=wix)
    case = first_service.list_open_cases()[0]
    case.state = "DRAFT_READY"
    case.blocked_reason = ""

    first_service.mark_done(case)
    second_service.mark_done(case)

    assert wix.create_calls == 1
    assert first_service._operation_claims.get(  # noqa: SLF001
        case.invoice_id, "digital_license_fulfillment"
    ).state == "succeeded"


def test_manual_license_fulfillment_readback_resolves_accepted_timeout(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    settings = _Settings()
    wix = _WixFulfillment(fail_after_accept=True)
    service = _service(settings, pdf, wix=wix)
    case = service.list_open_cases()[0]
    case.state = "DRAFT_READY"
    case.blocked_reason = ""

    service.mark_done(case)
    service.mark_done(case)

    assert wix.create_calls == 1
    assert service._operation_claims.get(  # noqa: SLF001
        case.invoice_id, "digital_license_fulfillment"
    ).state == "succeeded"


def test_manual_license_unclear_fulfillment_blocks_retry(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    settings = _Settings()
    wix = _WixFulfillment(fail_after_accept=True)
    wix.fulfillment_status = lambda _ref: ""  # type: ignore[method-assign]
    service = _service(settings, pdf, wix=wix)
    case = service.list_open_cases()[0]
    case.state = "DRAFT_READY"
    case.blocked_reason = ""

    with pytest.raises(RuntimeError, match="automatische Wiederholung ist gesperrt"):
        service.mark_done(case)
    with pytest.raises(RuntimeError, match="Ergebnis ist unklar"):
        _service(settings, pdf, wix=wix).mark_done(case)

    assert wix.create_calls == 1
    assert service._operation_claims.get(  # noqa: SLF001
        case.invoice_id, "digital_license_fulfillment"
    ).state == "unknown"


def test_manual_license_late_wix_confirmation_closes_case_without_second_write(tmp_path: Path) -> None:
    settings = _Settings()
    wix = _WixFulfillment(fail_after_accept=True)
    wix_status = wix.fulfillment_status
    wix.fulfillment_status = lambda _ref: ""  # type: ignore[method-assign]
    service = _service(settings, tmp_path / "piece.pdf", wix=wix)
    case = service.list_open_cases()[0]
    case.state = "DRAFT_READY"
    case.blocked_reason = ""
    with pytest.raises(RuntimeError, match="automatische Wiederholung ist gesperrt"):
        service.mark_done(case)

    wix.fulfillment_status = wix_status  # type: ignore[method-assign]
    restarted = _service(settings, tmp_path / "piece.pdf", wix=wix)
    restarted.mark_done(case)

    assert case.state == "COMPLETED"
    assert wix.create_calls == 1
    assert restarted._operation_claims.get(case.invoice_id, "digital_license_fulfillment").state == "succeeded"


def test_outlook_helper_json_keeps_unicode_on_windows_code_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xw_office.services.mailing import outlook_compose

    service = _service(_Settings(), tmp_path / "piece.pdf")
    monkeypatch.setattr(service._secrets, "get_secret", lambda _name: "sender@example.test")
    attachment = tmp_path / "Łukasz 田中.pdf"
    case = DigitalLicenseCase("inv-1", "RE-1", "12345", "Łukasz 田中", "test@example.test", [])
    captured = {}
    executable = tmp_path / "OUTLOOK.EXE"
    executable.touch()
    monkeypatch.setattr(outlook_compose, "_find_classic_outlook_executable", lambda: executable)

    def run(*_args, **kwargs):
        transmitted = kwargs["input"].encode("cp1252").decode("cp1252")
        captured.update(json.loads(transmitted))
        return types.SimpleNamespace(returncode=0, stdout='{"ok":true,"entry_id":"draft-1","store_id":"store-1"}')

    monkeypatch.setattr(outlook_compose.subprocess, "run", run)
    assert service._open_outlook_draft(case, [attachment])["entry_id"] == "draft-1"
    assert captured["attachments"] == [str(attachment)]
    assert "Łukasz" in captured["html_body"]
    assert captured["save_only"] is True


@pytest.mark.parametrize("status", ["draft", "missing", "sent_or_outbox"])
def test_unknown_draft_claim_is_reconciled_without_creating_a_second_draft(
    status: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xw_office.services.digital_licenses import service as module

    service = _service(_Settings(), tmp_path / "source.pdf")
    service._invoices = _FinalizedInvoices()  # type: ignore[assignment]
    service._wix_orders = _WixCompanyAndContact()  # type: ignore[assignment]
    case = service._build_case(service._invoices.load_invoice_summaries(status=200, limit=1, offset=0)[0])
    case.blocked_reason = ""
    case.lines[0].output_path = str(tmp_path / "licensed.pdf")
    claim = service._operation_claims.acquire(case.invoice_id, module._OUTLOOK_DRAFT_OPERATION)
    service._operation_claims.finish(claim, "unknown", error="timeout")
    monkeypatch.setattr(service._secrets, "get_secret", lambda _name: "sender@example.test")
    opened = []
    monkeypatch.setattr(module, "reopen_classic_outlook_draft", lambda **ids: opened.append(ids))
    monkeypatch.setattr(module, "find_classic_outlook_delivery", lambda **_kwargs: {
        "delivery_status": status, "entry_id": "existing-draft", "store_id": "store",
    })

    if status == "sent_or_outbox":
        with pytest.raises(RuntimeError, match="Gesendet oder im Postausgang"):
            service.reconcile_outlook_draft(case)
    else:
        assert service.reconcile_outlook_draft(case)["delivery_status"] == status

    current = service._operation_claims.get(case.invoice_id, module._OUTLOOK_DRAFT_OPERATION)
    assert current is not None
    assert current.state == {"draft": "succeeded", "missing": "failed", "sent_or_outbox": "unknown"}[status]
    assert opened == ([{"entry_id": "existing-draft", "store_id": "store"}] if status == "draft" else [])


def test_manual_license_in_flight_claim_blocks_second_service(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    settings = _Settings()
    wix = _WixFulfillment(block_create=True)
    first_service = _service(settings, pdf, wix=wix)
    second_service = _service(settings, pdf, wix=wix)
    case = first_service.list_open_cases()[0]
    case.state = "DRAFT_READY"
    case.blocked_reason = ""
    errors: list[Exception] = []

    def run_first() -> None:
        try:
            first_service.mark_done(case)
        except Exception as exc:
            errors.append(exc)

    worker = Thread(target=run_first)
    worker.start()
    try:
        assert wix.entered.wait(1)
        with pytest.raises(RuntimeError, match="bereits in Bearbeitung"):
            second_service.mark_done(case)
        assert wix.create_calls == 1
    finally:
        wix.release.set()
        worker.join(2)

    assert not worker.is_alive()
    assert not errors
    assert wix.create_calls == 1


def test_list_open_cases_ignores_handling_line(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    cases = _service(_Settings(), pdf).list_open_cases()

    assert len(cases) == 1
    assert cases[0].customer_email == "anna@example.test"
    assert [line.name for line in cases[0].lines] == ["Playable Piece"]
    assert cases[0].lines[0].missing_print_file is False


def test_license_case_combines_company_and_person_name(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    case = _service(_Settings(), pdf, wix=_WixCompanyAndContact()).list_open_cases()[0]

    assert case.customer_name == "University of Florida / Sienamarie Fox"
    body = DigitalLicenseService._mail_body(case)
    assert "Dear Sienamarie," in body
    assert "Best regards,\nBernhard\nXeisWorks" in body


def test_list_open_cases_skips_completed_invoice(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    settings = _Settings(json.dumps({"inv-1": {"order_reference": "12345"}}))

    cases = _service(settings, pdf).list_open_cases()

    assert cases == []


def test_list_open_cases_keeps_custom_digital_line_without_sku(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    cases = _service(_Settings(), pdf, wix=_WixCustom()).list_open_cases()

    assert len(cases) == 1
    assert cases[0].lines[0].sku == ""
    assert cases[0].lines[0].name == "Spezialarrangement"
    assert cases[0].lines[0].missing_print_file is True


def test_list_open_cases_ignores_regular_wix_digital_products(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    cases = _service(_Settings(), pdf, wix=_WixRegularDigital()).list_open_cases()

    assert cases == []


def test_list_open_cases_recovers_finalized_invoice(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    service = _service(_Settings(), pdf)
    service._invoices = _FinalizedInvoices()  # type: ignore[assignment]  # noqa: SLF001

    cases = service.list_open_cases()

    assert len(cases) == 1
    assert cases[0].invoice_id == "inv-finalized"
    assert cases[0].invoice_number == "RE-262256"


def test_mail_html_uses_small_unlinked_dark_gray_signature(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    case = _service(_Settings(), pdf).list_open_cases()[0]

    body = DigitalLicenseService._mail_html_body(case)

    assert "Best regards,</p>" in body
    assert "Bernhard<br>" in body
    assert "font-size:8.5pt" in body
    assert "color:#555555" in body
    assert "office@xeisworks.at" in body
    assert "www.xeisworks.at" in body
    assert "mailto:" not in body
    assert "<a " not in body


def test_persisted_queue_uses_count_and_exact_invoice_lookup(tmp_path: Path) -> None:
    pdf = tmp_path / "piece.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    class _ExactInvoices:
        def load_invoice_summary_by_id(self, invoice_id: str) -> InvoiceSummary:
            assert invoice_id == "inv-1"
            return InvoiceSummary(
                id="inv-1",
                invoiceNumber="RE-1",
                status=200,
                contact_name="Anna Example",
                order_reference="12345",
            )

        def load_invoice_summaries(self, **kwargs: object) -> list[InvoiceSummary]:
            raise AssertionError("Status lists must not be scanned for a persisted queue")

    row = types.SimpleNamespace(
        invoice_id="inv-1",
        invoice_number="RE-1",
        order_reference="12345",
        state="DEFERRED",
        invoice_attachment_path="",
        outlook_entry_id="",
        outlook_store_id="",
        licensed_files_json="[]",
    )

    class _Repo:
        def count_open(self) -> int:
            return 1

        def list_open(self, *, limit: int) -> list[object]:
            assert limit == 100
            return [row]

    service = _service(_Settings(), pdf)
    service._invoices = _ExactInvoices()  # type: ignore[assignment]
    service._fulfillment_repo = _Repo()  # type: ignore[assignment]

    assert service.open_count() == 1
    cases = service.list_open_cases()
    assert len(cases) == 1
    assert cases[0].state == "DEFERRED"


def test_unpublished_uses_title_specific_resolution_and_never_generic_sku_pdf(tmp_path: Path) -> None:
    first = tmp_path / "one.pdf"
    first.write_bytes(b"%PDF-1.4")
    generic = tmp_path / "wrong.pdf"
    generic.write_bytes(b"%PDF-1.4")

    class Wix(_Wix):
        def fetch_order_line_items(self, reference: str) -> list[WixOrderItem]:
            return [
                WixOrderItem(sku="XW-010", name="One\nTwo", qty=2, is_unreleased=True,
                             custom_piece_titles=["One", "Two"]),
                WixOrderItem(sku="XW-033", name="Handling", qty=1),
            ]

    class Catalog(_Catalog):
        def resolve_print_config(self, sku: str, *, title: str) -> dict[str, str]:
            assert sku == "XW-010"
            return {"path": str(first)} if title == "One" else {}

    service = _service(_Settings(), generic, wix=Wix())
    service._catalog = Catalog(generic)  # type: ignore[assignment]
    case = service.list_open_cases()[0]
    assert [(line.name, line.print_file_path, line.missing_print_file) for line in case.lines] == [
        ("One", str(first), False), ("Two", "", True),
    ]
    service.assign_case_pdf(case, case.lines[1], str(first))
    assert case.lines[1].source_override == str(first)
    assert service._catalog.pdf == generic


@pytest.mark.parametrize("override_exists", [True, False])
def test_published_paylink_uses_title_specific_print_source(tmp_path: Path, override_exists: bool) -> None:
    default_pdf = tmp_path / "sku-default.pdf"
    title_pdf = tmp_path / "title-override.pdf"
    default_pdf.write_bytes(b"%PDF-1.4")
    if override_exists:
        title_pdf.write_bytes(b"%PDF-1.4")

    class PublishedPaylink(_Wix):
        def fetch_order_line_items(self, reference: str) -> list[WixOrderItem]:
            return [
                WixOrderItem(sku="XW-4516", name="Mnoschil", qty=1, is_paylink_custom=True),
                WixOrderItem(sku="XW-033", name="Digital Delivery Handling", qty=1),
            ]

    settings = _Settings()
    settings.set_value_json("inventory.products", json.dumps([{
        "sku": "XW-4516",
        "name": "Mnoschil",
        "print_file_path": str(default_pdf),
        "title_print_configs": {"Mnoschil": {"path": str(title_pdf)}},
    }]))
    service = _service(settings, default_pdf, wix=PublishedPaylink())
    service._catalog = ProductCatalogService(settings_repo=settings)  # type: ignore[arg-type]

    [line] = service.list_open_cases()[0].lines
    assert line.print_file_path == (str(title_pdf) if override_exists else "")
    assert line.missing_print_file is not override_exists
    assert line.case_specific_source


def test_paid_final_invoice_is_required_for_preparation(tmp_path: Path) -> None:
    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    service = _service(_Settings(), pdf)
    case = service.list_open_cases()[0]
    with pytest.raises(RuntimeError, match="noch nicht finalisiert"):
        service.prepare_license_files(case)
    service._invoices = _FinalizedInvoices()  # type: ignore[assignment]
    case = service.list_open_cases()[0]
    with pytest.raises(RuntimeError, match="Zahlung nicht eindeutig"):
        service.prepare_license_files(case)


@pytest.mark.parametrize("address", ["shipping", "billing"])
def test_paid_order_to_an_active_wix_shipping_country_cannot_prepare_a_license(tmp_path: Path, address: str) -> None:
    class PrintedCountryOrder(_Wix):
        def resolve_order_summary(self, reference: str, *, use_cache: bool = True) -> dict[str, str]:
            return {
                **super().resolve_order_summary(reference, use_cache=use_cache),
                "wix_payment_status": "PAID",
                f"wix_{address}_country_code": "DE",
            }

    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    service = _service(_Settings(), pdf, wix=PrintedCountryOrder())
    service._invoices = _FinalizedInvoices()  # type: ignore[assignment]
    case = service.list_open_cases()[0]
    with pytest.raises(RuntimeError, match="Druckversand aktiviert"):
        service.prepare_license_files(case)


def test_rechecks_wix_shipping_rules_after_opening_a_paid_case(tmp_path: Path) -> None:
    class PaidOrder(_Wix):
        print_countries = frozenset({"DE"})

        def sheet_music_print_countries(self) -> frozenset[str]:
            return self.print_countries

        def resolve_order_summary(self, reference: str, *, use_cache: bool = True) -> dict[str, str]:
            return {**super().resolve_order_summary(reference, use_cache=use_cache), "wix_payment_status": "PAID"}

    wix = PaidOrder()
    service = _service(_Settings(), tmp_path / "score.pdf", wix=wix)
    service._invoices = _FinalizedInvoices()  # type: ignore[assignment]
    case = service.list_open_cases()[0]
    assert case.blocked_reason == ""
    wix.print_countries = frozenset({"DE", "PT"})
    with pytest.raises(RuntimeError, match="Druckversand aktiviert"):
        service.prepare_license_files(case)


def test_approved_legacy_order_uses_existing_draft_and_mail_confirmation_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pymupdf
    from xw_office.services.digital_licenses import service as module

    class LegacyOrder(_WixFulfillment):
        order_id = "synthetic-approved-wix-id"
        payment_status = "PAID"
        order_status = "APPROVED"

        def resolve_order_summary(self, reference: str, *, use_cache: bool = True) -> dict[str, str]:
            return {
                **super().resolve_order_summary(reference, use_cache=use_cache),
                "wix_order_id": self.order_id,
                "wix_order_status": self.order_status,
                "wix_payment_status": self.payment_status,
                "wix_billing_country_code": "DE",
                "wix_fulfillment_status": "FULFILLED",
            }

    source = tmp_path / "source.pdf"
    invoice = tmp_path / "invoice.pdf"
    for path in (source, invoice):
        with pymupdf.open() as document:
            document.new_page().insert_text((55, 55), "Synthetic PDF")
            document.save(path)

    wix = LegacyOrder()
    wix.status = "FULFILLED"
    service = _service(_Settings(), source, wix, approved_legacy_wix_order_ids=(wix.order_id,))
    service._invoices = _FinalizedInvoices()  # type: ignore[assignment]
    service._layout = LayoutToolsService()
    service._output_dir = str(tmp_path / "licensed")
    drafts = []
    monkeypatch.setattr(service, "_prepare_invoice_attachment", lambda _case: invoice)
    monkeypatch.setattr(service, "_open_outlook_draft", lambda _case, paths: drafts.append(paths) or {"entry_id": "draft"})
    monkeypatch.setattr(module, "reopen_classic_outlook_draft", lambda **_kwargs: None)

    [case] = service.list_open_cases()
    assert case.legacy_delivery_approved and case.wix_already_fulfilled
    assert not case.blocked_reason
    [licensed] = service.prepare_license_files(case)

    wix.order_id = "other-order-with-same-number"
    assert "Druckversand aktiviert" in service.list_open_cases()[0].blocked_reason
    with pytest.raises(RuntimeError, match="freigegebene Altfall"):
        service.create_outlook_draft(case, [licensed])
    wix.order_id = "synthetic-approved-wix-id"
    wix.payment_status = "FULLY_REFUNDED"
    with pytest.raises(RuntimeError, match="genehmigt und bezahlt"):
        service.create_outlook_draft(case, [licensed])
    wix.payment_status = "PAID"
    wix.order_status = "CANCELED"
    with pytest.raises(RuntimeError, match="genehmigt und bezahlt"):
        service.create_outlook_draft(case, [licensed])
    assert drafts == []

    wix.order_status = "APPROVED"
    service.create_outlook_draft(case, [licensed])
    assert drafts == [[invoice, licensed]]
    service.mark_done(case)
    assert wix.create_calls == 0
    assert service.list_open_cases() == []


def test_reviewed_output_is_bound_to_name_source_and_content_and_draft_is_unique(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pymupdf
    from xw_office.services.digital_licenses import service as module

    source = tmp_path / "source.pdf"
    with pymupdf.open() as document:
        for _ in range(2):
            document.new_page().insert_text((55, 55), "Synthetic score")
        document.save(source)
    invoice = tmp_path / "invoice.pdf"
    invoice.write_bytes(b"%PDF-test")
    settings = _Settings()
    service = _service(settings, source)
    service._layout = LayoutToolsService()
    service._output_dir = str(tmp_path / "licenses")
    fulfillment_repo = Mock()
    fulfillment_repo.get.return_value.state = "AWAITING_PDF_REVIEW"
    service._fulfillment_repo = fulfillment_repo
    case = DigitalLicenseCase("inv-1", "RE-1", "123", "Anna Example", "anna@example.test",
                              [DigitalLicenseLine("XW-1", "First piece", 1, str(source)),
                               DigitalLicenseLine("XW-1", "Second piece", 1, str(source))])
    files = service.prepare_license_files(case)
    license_ids = [line.license_id for line in case.lines]
    assert len(set(license_ids)) == 2
    assert all(license_id.startswith("XW-123-") for license_id in license_ids)
    stored_invoice_id, stored_files = fulfillment_repo.set_files.call_args.args
    assert stored_invoice_id == case.invoice_id
    assert [entry["license_id"] for entry in stored_files] == license_ids
    for line in case.lines:
        line.output_path = line.license_id = ""
    service._hydrate_case(case, types.SimpleNamespace(licensed_files_json=json.dumps(stored_files)))
    assert [line.license_id for line in case.lines] == license_ids
    assert service.prepare_license_files(case) == files
    for path, license_id in zip(files, license_ids, strict=True):
        with pymupdf.open(path) as document:
            for page in document:
                assert page.get_text().count(f"License ID: {license_id}") == 2
                assert page.get_text().count("Anna Example") == 2
    case.order_reference = "124"
    with pytest.raises(RuntimeError, match="geändert"):
        service.create_outlook_draft(case, files)
    other_order_files = service.prepare_license_files(case)
    assert not set(other_order_files).intersection(files)
    assert {line.license_id for line in case.lines}.isdisjoint(license_ids)
    case.order_reference = "123"
    case.customer_name = "Other Customer"
    with pytest.raises(RuntimeError, match="geändert"):
        service.create_outlook_draft(case, files)
    replacement = service.prepare_license_files(case)
    assert replacement != files
    assert [line.license_id for line in case.lines] == license_ids
    # Previously prepared PDFs lack the ID, even when both file hashes are still valid.
    case.lines[0].watermark_revision = "unicode-side-v1"
    regenerated = service.prepare_license_files(case)
    assert regenerated[0] != replacement[0]
    assert regenerated[1] == replacement[1]
    replacement = regenerated
    replacement[0].write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="geändert"):
        service.create_outlook_draft(case, replacement)
    reviewed = service.prepare_license_files(case)
    assert reviewed != replacement
    drafts = []
    monkeypatch.setattr(service, "_prepare_invoice_attachment", lambda _case: invoice)
    monkeypatch.setattr(service, "_open_outlook_draft",
                        lambda _case, attachments: drafts.append(attachments) or
                        {"entry_id": "entry", "store_id": "store"})
    def fail_display(**_kwargs: str) -> None:
        assert case.state == "DRAFT_READY"
        assert fulfillment_repo.transition.call_args.kwargs["outlook_entry_id"] == "entry"
        raise module.OutlookComposeError("Outlook-Fenster reagiert nicht")

    monkeypatch.setattr(module, "reopen_classic_outlook_draft", fail_display)
    result = service.create_outlook_draft(case, reviewed)
    assert result["entry_id"] == case.outlook_entry_id == "entry"
    assert result["display_error"] == "Outlook-Fenster reagiert nicht"
    assert case.state == "DRAFT_READY"
    assert drafts == [[invoice, *reviewed]]
    case.state = "PENDING_DECISION"  # simulate a stale second workstation
    with pytest.raises(RuntimeError, match="Entwurf bereits erstellt"):
        service.create_outlook_draft(case, reviewed)
    assert len(drafts) == 1


def test_unconfirmed_empty_fulfillment_is_not_marked_complete(tmp_path: Path) -> None:
    settings = _Settings()
    wix = _WixFulfillment()
    wix.get_fulfillable_items = lambda _ref: []  # type: ignore[method-assign]
    service = _service(settings, tmp_path / "piece.pdf", wix=wix)
    case = service.list_open_cases()[0]
    case.state = "DRAFT_READY"
    case.blocked_reason = ""
    with pytest.raises(RuntimeError, match="keine erfüllbaren Positionen"):
        service.mark_done(case)
    assert "inv-1" not in service._load_completed()
    assert case.state == "COMPLETING"


def test_persistent_queue_never_overwrites_saved_draft_or_completed_case() -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from xw_office.models.digital_license_fulfillment import DigitalLicenseFulfillment
    from xw_office.repositories.digital_license_fulfillment import DigitalLicenseFulfillmentRepository

    engine = create_engine("sqlite://")
    DigitalLicenseFulfillment.__table__.create(engine)
    with Session(engine) as session:
        repo = DigitalLicenseFulfillmentRepository(session)
        repo.upsert_candidate(invoice_id="inv", invoice_number="RE", order_reference="order")
        repo.set_files("inv", [{"sku": "XW-010", "title": "One", "source_override": "test.pdf"}])
        repo.transition("inv", "DRAFT_READY", outlook_entry_id="draft")
        with pytest.raises(RuntimeError, match="bereits weiterbearbeitet"):
            repo.set_files("inv", [])
        assert repo.get("inv").outlook_entry_id == "draft"
        repo.transition("inv", "COMPLETING")
        assert repo.count_open() == 1
        repo.mark_completed("inv")
        with pytest.raises(RuntimeError, match="bereits abgeschlossen"):
            repo.transition("inv", "COMPLETING")
        assert repo.count_open() == 0
    engine.dispose()
