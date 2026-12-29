"""Success and error feedback behavior for the PLC label dialog."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from threading import Event, get_ident

import fitz
import pytest
from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtWidgets import QDialog, QHeaderView, QLabel, QMessageBox, QPushButton

from xw_office.bootstrap import register_default_services
from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.core.signals import AppSignals
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.services.plc.models import PlcCustomsArticle, PlcParcel, PlcShipmentDraft
from xw_office.services.plc.packing_list import (
    PackingListContext,
    PackingListItem,
    PackingListService,
)
from xw_office.services.plc.partial_fulfillment import PartialFulfillmentStore
from xw_office.services.plc.polling import ShipmentAddress
from xw_office.services.plc.service import PlcShipmentService
from xw_office.services.plc.webservice import PlcWebserviceResult
from xw_office.services.printing.print_jobs import PdfPrintJob
from xw_office.services.printing.print_queue import PrintQueueService
from xw_office.repositories.settings_kv import SettingKvRepository
from xw_office.services.wix.client import WixOrderItem, WixOrdersClient
from xw_office.ui.modules.rechnungen import plc_label_dialog as plc_dialog_module
from xw_office.ui.modules.rechnungen.plc_label_dialog import (
    PlcLabelPrintDialog,
    _PlcSendResult,
)


def _container() -> Container:
    container = Container(AppConfig())
    container.register(AppSignals, lambda _: AppSignals())
    register_default_services(container)
    return container


def test_partial_fulfillment_store_resolution_runs_off_ui_thread(qtbot: object) -> None:
    entered, release = Event(), Event()
    ui_thread = get_ident()

    class SettingsRepository:
        def get_value_json(self, _key: str) -> None:
            assert get_ident() != ui_thread
            return None

    def resolve_settings(_container: Container) -> SettingsRepository:
        entered.set()
        release.wait(2)
        return SettingsRepository()

    container = _container()
    container.register(SettingKvRepository, resolve_settings)  # type: ignore[arg-type]
    summary = plc_dialog_module.InvoiceSummary(id="worker-test", order_reference="20868")
    dialog = PlcLabelPrintDialog(container, summary)
    qtbot.addWidget(dialog)
    beats: list[bool] = []
    QTimer.singleShot(20, lambda: beats.append(True))
    qtbot.waitUntil(entered.is_set, timeout=1000)
    qtbot.waitUntil(lambda: bool(beats), timeout=1000)
    assert "Wix-Cache wird" in dialog._status.text()  # noqa: SLF001
    release.set()
    qtbot.waitUntil(
        lambda: dialog._partial_fulfillments is not None,
        timeout=2000,
    )  # noqa: SLF001
    assert dialog._partial_fulfillments is not None  # noqa: SLF001


def test_plc_cached_recipient_email_is_read_in_background_worker(qtbot: object) -> None:
    container = _container()
    ui_thread = get_ident()
    entered, release = Event(), Event()

    class CachedWixClient:
        def has_credentials(self) -> bool:
            return True

        def get_cached_plc_order_context(self, _reference: str) -> dict[str, object]:
            assert get_ident() != ui_thread
            entered.set()
            if not release.wait(timeout=3):
                raise TimeoutError("PLC cache lookup was not released")
            return {
                "meta": {"wix_order_number": "20868"},
                "shipping": {"email": "kunde@example.test", "order_number": "20868"},
                "items": [],
            }

    container.register(WixOrdersClient, lambda _: CachedWixClient())  # type: ignore[arg-type]
    summary = plc_dialog_module.InvoiceSummary(id="cache-email", order_reference="20868")
    dialog = PlcLabelPrintDialog(container, summary)
    qtbot.addWidget(dialog)
    heartbeat: list[bool] = []
    QTimer.singleShot(20, lambda: heartbeat.append(True))
    qtbot.waitUntil(entered.is_set, timeout=1000)
    qtbot.waitUntil(lambda: bool(heartbeat), timeout=1000)
    assert dialog._recipient_email.text() == ""  # noqa: SLF001
    release.set()
    qtbot.waitUntil(
        lambda: dialog._recipient_email.text() == "kunde@example.test",
        timeout=2000,
    )
    assert get_ident() == ui_thread


def _shipment() -> PlcShipmentDraft:
    return PlcShipmentDraft(
        reference="20868",
        invoice_id="127129418",
        invoice_number="RE-261952",
        mode="TEST",
        product_id="10",
        recipient=ShipmentAddress(
            name1="Max Mustermann",
            street="Teststrasse",
            house_no="1",
            zip="1030",
            city="Wien",
            country_iso2="AT",
        ),
        parcels=(PlcParcel(weight_kg=0.5, reference="20868"),),
    )


def _customs_shipment() -> PlcShipmentDraft:
    shipment = _shipment()
    return replace(
        shipment,
        recipient=replace(shipment.recipient, country_iso2="CH"),
        customs_description="Printed sheet music books",
        articles=(
            PlcCustomsArticle(
                sku="XW-400",
                name="Printed sheet music book – Alpenmarsch",
                quantity=1,
                net_weight_kg=0.4,
                customs_value_eur=19.9,
            ),
        ),
    )


def test_success_overlay_shows_green_check_and_auto_closes(qtbot, monkeypatch, qapp) -> None:
    import os
    from PySide6.QtGui import QColor, QPalette
    from xw_office.ui.theme import apply_app_theme
    from xw_office.ui.design_tokens import SUCCESS

    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    try:
        apply_app_theme(qapp, "dark_gold")
        dialog = PlcLabelPrintDialog(_container(), None)
        qtbot.addWidget(dialog)
        dialog.show()
        monkeypatch.setattr(plc_dialog_module, "_SUCCESS_OVERLAY_MS", 200)
        dialog._show_success_overlay("PLC-Label erstellt")
        overlay = dialog._success_overlay
        assert overlay is not None and overlay.isVisible()
        check = overlay.findChild(QLabel, "plcSuccessCheck")
        assert check is not None and check.text() == "\u2713"
        assert check.palette().color(QPalette.ColorRole.Window) == QColor(SUCCESS)
        output = Path(".tmp/phase5")
        output.mkdir(parents=True, exist_ok=True)
        suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
        assert overlay.grab().save(str(output / f"plc-success{suffix}.png"))
        qtbot.waitUntil(lambda: dialog.result() == int(QDialog.DialogCode.Accepted), timeout=1000)
    finally:
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])


def test_successful_webservice_result_uses_overlay_without_information_popup(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    class PlcServiceStub:
        def __init__(self) -> None:
            self.marked_jobs: list[str] = []

        def mark_print_queued(self, _shipment: PlcShipmentDraft, job_id: str) -> None:
            self.marked_jobs.append(job_id)

    plc_service = PlcServiceStub()
    container = _container()
    container.register(PlcShipmentService, lambda _: plc_service)  # type: ignore[arg-type,return-value]
    dialog = PlcLabelPrintDialog(container, None)
    qtbot.addWidget(dialog)
    dialog._label_archive = PlcLabelArchive(tmp_path)  # noqa: SLF001
    dialog._queue_webservice_label = lambda _path, _reference: "print-job-1"  # type: ignore[method-assign]  # noqa: SLF001
    shown: list[str] = []
    dialog._show_success_overlay = shown.append  # type: ignore[method-assign]  # noqa: SLF001

    def fail_information(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Erfolg darf kein modales Informationsfenster öffnen")

    monkeypatch.setattr(QMessageBox, "information", fail_information)
    dialog._on_send_result(  # noqa: SLF001
        _shipment(),
        _PlcSendResult(
            transport="webservice",
            reference="20868",
            webservice_result=PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nPLC label",
                tracking_codes=("TRACK-1",),
            ),
        ),
    )

    qtbot.waitUntil(lambda: shown == ["PLC-Label erstellt"])  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: dialog._finalize_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert shown == ["PLC-Label erstellt"]
    assert plc_service.marked_jobs == ["print-job-1"]


def test_single_parcel_label_does_not_create_or_queue_packing_list(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    class PlcServiceStub:
        def __init__(self) -> None:
            self.marked_jobs: list[str] = []

        def mark_print_queued(self, _shipment: PlcShipmentDraft, job_id: str) -> None:
            self.marked_jobs.append(job_id)

        def record_packing_pdf(self, _shipment: PlcShipmentDraft, _path: Path) -> None:
            raise AssertionError("Ein Paket darf keine Packlisten-PDF erzeugen")

    shipment = _shipment()
    service = PlcServiceStub()
    container = _container()
    container.register(PlcShipmentService, lambda _: service)  # type: ignore[arg-type,return-value]
    dialog = PlcLabelPrintDialog(container, None)
    qtbot.addWidget(dialog)
    dialog._label_archive = PlcLabelArchive(tmp_path)  # noqa: SLF001
    dialog._pending_packing_contexts = (PackingListContext(  # noqa: SLF001
        reference=shipment.reference,
        invoice_number=shipment.invoice_number,
        customer_name="Max Mustermann",
        package_number=1,
        package_count=1,
        weight_kg=0.5,
        items=(PackingListItem(quantity=1, name="Alpenmarsch", sku="XW-400"),),
    ),)
    dialog._queue_webservice_label = lambda _path, _reference: "label-job"  # type: ignore[method-assign]  # noqa: SLF001
    shown: list[str] = []
    warnings: list[str] = []
    dialog._show_success_overlay = shown.append  # type: ignore[method-assign]  # noqa: SLF001

    def unexpected_packing_list(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("Ein Paket darf keine Packlisten-PDF erzeugen")

    monkeypatch.setattr(PackingListService, "generate_pdf", unexpected_packing_list)
    monkeypatch.setattr(plc_dialog_module, "queue_packing_lists", unexpected_packing_list)
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, message: warnings.append(str(message)))
    dialog._on_send_result(  # noqa: SLF001
        shipment,
        _PlcSendResult(
            transport="webservice",
            reference=shipment.reference,
            webservice_result=PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nPLC label",
                tracking_codes=("TRACK-1", "TRACK-ALT"),
                collo_codes=(("TRACK-1", "TRACK-ALT"),),
            ),
        ),
    )

    qtbot.waitUntil(lambda: dialog._finalize_worker is None, timeout=2000)  # type: ignore[attr-defined]  # noqa: SLF001
    assert shown == ["PLC-Label erstellt"]
    assert warnings == []
    assert service.marked_jobs == ["label-job"]
    assert dialog._label_archive.find_packing_lists_for_invoice(  # noqa: SLF001
        order_reference=shipment.reference,
        invoice_number=shipment.invoice_number,
    ) == []


def test_two_parcel_label_keeps_automatic_packing_list(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    class PlcServiceStub:
        def __init__(self) -> None:
            self.marked_jobs: list[str] = []
            self.packing_paths: list[Path] = []

        def mark_print_queued(self, _shipment: PlcShipmentDraft, job_id: str) -> None:
            self.marked_jobs.append(job_id)

        def record_packing_pdf(self, _shipment: PlcShipmentDraft, path: Path) -> None:
            self.packing_paths.append(path)

    shipment = replace(_shipment(), parcels=(
        PlcParcel(weight_kg=0.4, reference="20868-P1"),
        PlcParcel(weight_kg=0.6, reference="20868-P2"),
    ))
    contexts = tuple(PackingListContext(
        reference=shipment.reference,
        invoice_number=shipment.invoice_number,
        customer_name="Max Mustermann",
        package_number=index,
        package_count=2,
        weight_kg=parcel.weight_kg,
        items=(PackingListItem(quantity=1, name=f"Produkt {index}"),),
    ) for index, parcel in enumerate(shipment.parcels, start=1))
    service = PlcServiceStub()
    container = _container()
    container.register(PlcShipmentService, lambda _: service)  # type: ignore[arg-type,return-value]
    dialog = PlcLabelPrintDialog(container, None)
    qtbot.addWidget(dialog)
    dialog._label_archive = PlcLabelArchive(tmp_path)  # noqa: SLF001
    dialog._pending_packing_contexts = contexts  # noqa: SLF001
    dialog._queue_webservice_label = lambda _path, _reference: "label-job"  # type: ignore[method-assign]  # noqa: SLF001
    shown: list[str] = []
    warnings: list[str] = []
    queued_paths: list[Path] = []
    generated_contexts: list[PackingListContext] = []
    dialog._show_success_overlay = shown.append  # type: ignore[method-assign]  # noqa: SLF001

    def generate_pdf(_self: object, values: tuple[PackingListContext, ...], *, output_dir: Path) -> Path:
        generated_contexts.extend(values)
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / "packlists.pdf"
        path.write_bytes(b"%PDF-1.7\npacking list")
        return path

    def queue_packing(_container: object, path: Path, _reference: str) -> str:
        queued_paths.append(path)
        return "packing-job"

    monkeypatch.setattr(PackingListService, "generate_pdf", generate_pdf)
    monkeypatch.setattr(plc_dialog_module, "queue_packing_lists", queue_packing)
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, message: warnings.append(str(message)))
    dialog._on_send_result(  # noqa: SLF001
        shipment,
        _PlcSendResult(
            transport="webservice",
            reference=shipment.reference,
            webservice_result=PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nPLC label",
                tracking_codes=("TRACK-1", "TRACK-2"),
                collo_codes=(("TRACK-1",), ("TRACK-2",)),
            ),
        ),
    )

    qtbot.waitUntil(lambda: dialog._finalize_worker is None, timeout=2000)  # type: ignore[attr-defined]  # noqa: SLF001
    assert warnings == []
    assert service.marked_jobs == ["label-job"]
    assert generated_contexts == list(contexts)
    assert service.packing_paths == queued_paths
    assert len(queued_paths) == 1
    assert shown == ["PLC-Label + 2 Packlisten erstellt"]


def test_post_plc_archiving_and_queue_do_not_block_ui_or_allow_close(
    qtbot: object,
    tmp_path: Path,
) -> None:
    class PlcServiceStub:
        def __init__(self) -> None:
            self.marked_jobs: list[str] = []

        def mark_print_queued(self, _shipment: PlcShipmentDraft, job_id: str) -> None:
            self.marked_jobs.append(job_id)

    plc_service = PlcServiceStub()
    container = _container()
    container.register(PlcShipmentService, lambda _: plc_service)  # type: ignore[arg-type,return-value]
    dialog = PlcLabelPrintDialog(container, None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._label_archive = PlcLabelArchive(tmp_path)  # noqa: SLF001
    live = dialog._label_archive.save(replace(_shipment(), mode="LIVE"), b"%PDF-1.7 live")
    started = Event()
    release = Event()
    heartbeat: list[bool] = []
    shown: list[str] = []

    def queue_label(path: object, _reference: str) -> str:
        assert dialog._label_archive.for_mode("TEST").find(_shipment()) is not None  # noqa: SLF001
        started.set()
        assert release.wait(3)
        assert path
        return "print-job-async"

    dialog._queue_webservice_label = queue_label  # type: ignore[method-assign]  # noqa: SLF001
    dialog._show_success_overlay = shown.append  # type: ignore[method-assign]  # noqa: SLF001
    dialog._on_send_result(  # noqa: SLF001
        _shipment(),
        _PlcSendResult(
            transport="webservice",
            reference="20868",
            webservice_result=PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nPLC label",
                tracking_codes=("TRACK-ASYNC",),
            ),
        ),
    )

    qtbot.waitUntil(started.is_set)  # type: ignore[attr-defined]
    QTimer.singleShot(0, lambda: heartbeat.append(True))
    qtbot.waitUntil(lambda: bool(heartbeat))  # type: ignore[attr-defined]
    dialog.reject()
    assert dialog.isVisible()
    assert not dialog._send_btn.isEnabled()  # noqa: SLF001

    release.set()
    qtbot.waitUntil(lambda: shown == ["PLC-Label erstellt"])  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: dialog._finalize_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert plc_service.marked_jobs == ["print-job-async"]
    assert live.read_bytes() == b"%PDF-1.7 live"
    assert dialog._label_archive.for_mode("TEST").path_for(_shipment()).read_bytes() == b"%PDF-1.7\nPLC label"
    assert dialog._send_btn.isEnabled()  # noqa: SLF001


def test_archived_plc_reprint_queue_is_async_and_cannot_be_submitted_twice(
    qtbot: object,
    tmp_path: Path,
) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog.show()
    shipment = _shipment()
    from tests.unit.test_shipping_evidence import repository
    from xw_office.repositories.plc_shipment import PlcShipmentRepository
    from xw_office.services.plc import shipment_documents

    repo = repository(tmp_path)
    dialog._container.register(PlcShipmentRepository, lambda _: repo)
    archive_path = tmp_path / "archived-label.pdf"
    archive_path.write_bytes(b"%PDF-1.7 synthetic")
    scope = repo.scope(shipment.invoice_id, shipment.mode)
    shipment_documents.archive(repo.ledger, scope, "label", "demo", archive_path)
    started = Event()
    release = Event()
    heartbeat: list[bool] = []
    queued: list[str] = []
    shown: list[str] = []

    def queue_label(_path: object, reference: str) -> str:
        queued.append(reference)
        started.set()
        assert release.wait(3)
        return "archived-print-job"

    dialog._queue_webservice_label = queue_label  # type: ignore[method-assign]  # noqa: SLF001
    dialog._show_success_overlay = shown.append  # type: ignore[method-assign]  # noqa: SLF001
    dialog._start_archived_reprint(  # noqa: SLF001
        shipment,
        archive_path=archive_path,
        customs_path=None,
        customs_print_path=None,
    )

    qtbot.waitUntil(started.is_set)  # type: ignore[attr-defined]
    QTimer.singleShot(0, lambda: heartbeat.append(True))
    qtbot.waitUntil(lambda: bool(heartbeat))  # type: ignore[attr-defined]
    dialog.reject()
    assert dialog.isVisible()
    assert not dialog._send_btn.isEnabled()  # noqa: SLF001

    dialog._start_archived_reprint(  # noqa: SLF001
        shipment,
        archive_path=archive_path,
        customs_path=None,
        customs_print_path=None,
    )
    assert queued == [shipment.reference]
    release.set()
    qtbot.waitUntil(lambda: shown == ["PLC-Dokumente erneut eingereiht"])  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: dialog._archived_reprint_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert dialog._send_btn.isEnabled()  # noqa: SLF001


def test_customs_result_archives_both_pdfs_before_first_print_job(
    qtbot: object,
    tmp_path: Path,
    synthetic_plc_customs_pdf_bytes: bytes,
) -> None:
    class PlcServiceStub:
        def mark_print_queued(self, _shipment: PlcShipmentDraft, _job_id: str) -> None:
            return

    container = _container()
    container.register(PlcShipmentService, lambda _: PlcServiceStub())  # type: ignore[arg-type,return-value]
    dialog = PlcLabelPrintDialog(container, None)
    qtbot.addWidget(dialog)
    dialog._label_archive = PlcLabelArchive(tmp_path)  # noqa: SLF001
    shipment = _customs_shipment()
    queue_order: list[str] = []

    def queue_label(_path: object, _reference: str) -> str:
        assert dialog._label_archive.for_mode("TEST").find(shipment) is not None  # noqa: SLF001
        assert dialog._label_archive.for_mode("TEST").find_customs_document(shipment) is not None  # noqa: SLF001
        assert dialog._label_archive.for_mode("TEST").find_customs_print_document(shipment) is not None  # noqa: SLF001
        queue_order.append("label")
        return "label-job"

    def queue_customs(print_path: object, _reference: str) -> str:
        assert dialog._label_archive.for_mode("TEST").find(shipment) is not None  # noqa: SLF001
        assert dialog._label_archive.for_mode("TEST").find_customs_document(shipment) is not None  # noqa: SLF001
        assert Path(str(print_path)).parent.name == "print_ready"
        queue_order.append("customs")
        return "customs-job"

    dialog._queue_webservice_label = queue_label  # type: ignore[method-assign]  # noqa: SLF001
    dialog._queue_customs_document = queue_customs  # type: ignore[method-assign]  # noqa: SLF001
    dialog._show_success_overlay = lambda _message: None  # type: ignore[method-assign]  # noqa: SLF001

    dialog._on_send_result(  # noqa: SLF001
        shipment,
        _PlcSendResult(
            transport="webservice",
            reference=shipment.reference,
            webservice_result=PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nPLC label",
                tracking_codes=(),
                shipment_documents=synthetic_plc_customs_pdf_bytes,
            ),
        ),
    )

    qtbot.waitUntil(lambda: queue_order == ["label", "customs"])  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: dialog._finalize_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert queue_order == ["label", "customs"]


def test_customs_only_result_creates_and_prints_cn23_without_queuing_label(
    qtbot: object,
    tmp_path: Path,
    synthetic_plc_customs_pdf_bytes: bytes,
) -> None:
    dialog = PlcLabelPrintDialog(_container(), None, customs_only=True)
    qtbot.addWidget(dialog)
    dialog._label_archive = PlcLabelArchive(tmp_path)  # noqa: SLF001
    shipment = _customs_shipment()
    queued: list[str] = []
    shown: list[str] = []

    def unexpected_label_queue(_path: object, _reference: str) -> str:
        raise AssertionError("Eine Zollerklärung darf keine PLC-Marke einreihen")

    dialog._queue_webservice_label = unexpected_label_queue  # type: ignore[method-assign]  # noqa: SLF001
    dialog._queue_customs_document = lambda _path, _reference: queued.append("customs") or "customs-job"  # type: ignore[method-assign]  # noqa: SLF001
    dialog._show_success_overlay = shown.append  # type: ignore[method-assign]  # noqa: SLF001

    dialog._on_send_result(  # noqa: SLF001
        shipment,
        _PlcSendResult(
            transport="webservice",
            reference=shipment.reference,
            webservice_result=PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nPLC label that must not print",
                tracking_codes=(),
                shipment_documents=synthetic_plc_customs_pdf_bytes,
            ),
        ),
    )

    qtbot.waitUntil(lambda: shown == ["Zollerklärung erstellt"])  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: dialog._finalize_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert dialog.windowTitle() == "Zollerklärung erstellen"
    assert dialog._label_archive.for_mode("TEST").find(shipment) is None  # noqa: SLF001
    assert dialog._label_archive.for_mode("TEST").find_customs_document(shipment) is not None  # noqa: SLF001
    assert queued == ["customs"]
    assert shown == ["Zollerklärung erstellt"]


@pytest.mark.parametrize("abandon", [True, False])
def test_order_customs_print_uses_checkbox_and_local_signature(
    qtbot, monkeypatch, tmp_path: Path, synthetic_plc_customs_pdf_bytes: bytes, abandon: bool,
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    signature_path = plc_dialog_module.customs_signature_path()
    signature_path.parent.mkdir(parents=True)
    with fitz.open() as signature:
        mark = signature.new_page(width=40, height=20)
        mark.draw_line((3, 10), (35, 5), width=2)
        mark.get_pixmap(alpha=True).save(signature_path)

    class PlcServiceStub:
        def submit_webservice(self, _settings, shipment, *, packing_contexts):
            assert shipment.country_group == "NON_EU"
            assert packing_contexts == ()
            return PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nSynthetic unused label", tracking_codes=(),
                shipment_documents=synthetic_plc_customs_pdf_bytes,
            )

    queued: list[PdfPrintJob] = []

    class QueueStub:
        def enqueue(self, job: PdfPrintJob) -> str:
            queued.append(job)
            return "customs-job"

    container = _container()
    container.register(PlcShipmentService, lambda _: PlcServiceStub())  # type: ignore[arg-type,return-value]
    container.register(PrintQueueService, lambda _: QueueStub())  # type: ignore[arg-type,return-value]
    monkeypatch.setattr(plc_dialog_module, "webservice_settings_from_secrets", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(PlcLabelPrintDialog, "_load_context", lambda _dialog: None)
    monkeypatch.setattr(PlcLabelPrintDialog, "_show_success_overlay", lambda _dialog, _message: None)
    messages: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, message: messages.append(message))
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, _title, message: messages.append(message))
    dialog = PlcLabelPrintDialog(
        container, plc_dialog_module.InvoiceSummary(id="synthetic", order_reference="20868", invoice_number="RE-TEST"),
        address_override_lines=["Erika Muster", "Teststrasse 12", "8000 Zürich", "Schweiz"],
        recipient_email="test@example.invalid", customs_only=True,
    )
    qtbot.addWidget(dialog)
    dialog._label_archive = PlcLabelArchive(tmp_path / "archive")  # noqa: SLF001
    dialog._weight_edit.setText("0,65")  # noqa: SLF001
    dialog._populate_customs_table([  # noqa: SLF001
        WixOrderItem(sku="TEST-400", name="Notenheft", qty=1, unit_weight_kg=0.25, unit_price_gross=19.9, currency="EUR"),
    ])
    dialog._sync_product_options()  # noqa: SLF001
    dialog._update_customs_visibility()  # noqa: SLF001
    dialog.show()
    checkbox = dialog._customs_abandon_check  # noqa: SLF001
    assert checkbox.isVisible() and checkbox.isChecked()
    if not abandon:
        qtbot.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=QPoint(8, checkbox.height() // 2))
        assert not checkbox.isChecked()
    qtbot.mouseClick(dialog._send_btn, Qt.MouseButton.LeftButton)  # noqa: SLF001
    qtbot.waitUntil(lambda: bool(messages) or len(queued) == 1)
    assert not messages
    qtbot.waitUntil(lambda: dialog._finalize_worker is None)  # noqa: SLF001

    with fitz.open(queued[0].pdf_path) as printed:
        page = printed[0]
        assert page.search_for(date.today().strftime("%d.%m.%Y"))
        assert any(info["width"] == 40 and info["height"] == 20 for info in page.get_image_info())
        checkmarks = [drawing for drawing in page.get_drawings() if [item[0] for item in drawing["items"]] == ["l", "l"]]
        assert len(checkmarks) == int(abandon)
    originals = list((tmp_path / "archive" / "customs").glob("*.pdf"))
    assert len(originals) == 1 and originals[0].read_bytes() == synthetic_plc_customs_pdf_bytes


def test_customs_result_keeps_both_archives_when_first_print_queue_fails(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
    synthetic_plc_customs_pdf_bytes: bytes,
) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._label_archive = PlcLabelArchive(tmp_path)  # noqa: SLF001
    shipment = _customs_shipment()
    warnings: list[str] = []

    def fail_queue(_path: object, _reference: str) -> str:
        raise RuntimeError("Drucker offline")

    dialog._queue_webservice_label = fail_queue  # type: ignore[method-assign]  # noqa: SLF001
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, _title, message: warnings.append(str(message)),
    )

    dialog._on_send_result(  # noqa: SLF001
        shipment,
        _PlcSendResult(
            transport="webservice",
            reference=shipment.reference,
            webservice_result=PlcWebserviceResult(
                pdf_bytes=b"%PDF-1.7\nPLC label",
                tracking_codes=(),
                shipment_documents=synthetic_plc_customs_pdf_bytes,
            ),
        ),
    )

    qtbot.waitUntil(lambda: bool(warnings))  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: dialog._finalize_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert dialog._label_archive.for_mode("TEST").find(shipment) is not None  # noqa: SLF001
    assert dialog._label_archive.for_mode("TEST").find_customs_document(shipment) is not None  # noqa: SLF001
    assert dialog._label_archive.for_mode("TEST").find_customs_print_document(shipment) is not None  # noqa: SLF001
    assert warnings and "Lokal archiviert" in warnings[0]


def test_send_error_remains_modal_and_keeps_plc_dialog_open(
    qtbot: object,
    monkeypatch: object,
) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog.show()
    critical_calls: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        lambda _parent, _title, message: critical_calls.append(str(message)),
    )

    dialog._on_send_error(_shipment(), RuntimeError("PLC nicht erreichbar"))  # noqa: SLF001

    assert critical_calls == ["PLC nicht erreichbar"]
    assert dialog.isVisible()
    assert dialog.result() != int(QDialog.DialogCode.Accepted)


def test_customs_table_uses_only_physical_wix_items_and_builds_cn23_values(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._weight_edit.setText("0,65")  # noqa: SLF001

    dialog._populate_customs_table(  # noqa: SLF001
        [
            WixOrderItem(
                sku="XW-400",
                name="Alpenmarsch",
                qty=2,
                unit_weight_kg=0.25,
                unit_price_gross=19.9,
                currency="EUR",
            ),
            WixOrderItem(name="PDF Download", qty=1, unit_price_gross=9.9, is_digital=True),
        ]
    )

    articles = dialog._build_customs_articles()  # noqa: SLF001
    assert len(articles) == 1
    assert articles[0].name == "Printed sheet music book - Alpenmarsch"
    assert articles[0].quantity == 2
    assert articles[0].net_weight_kg == 0.25
    assert articles[0].customs_value_eur == 19.9
    assert articles[0].origin_iso2 == "AT"
    assert articles[0].hs_tariff_number == "49040000"
    assert "2 Stk." in dialog._customs_summary.text()  # noqa: SLF001
    assert "39.80 EUR" in dialog._customs_summary.text()  # noqa: SLF001
    assert "Paket-Brutto 0.650 kg" in dialog._customs_summary.text()  # noqa: SLF001
    assert "Verpackung/Differenz 0.150 kg" in dialog._customs_summary.text()  # noqa: SLF001
    assert dialog._customs_details.isHidden()  # noqa: SLF001

    dialog._customs_details_btn.click()  # noqa: SLF001
    assert not dialog._customs_details.isHidden()  # noqa: SLF001

    dialog._customs_table.item(0, 3).setText("0,200")  # noqa: SLF001
    edited = dialog._build_customs_articles()  # noqa: SLF001
    assert edited[0].net_weight_kg == 0.2
    assert "Verpackung/Differenz 0.250 kg" in dialog._customs_summary.text()  # noqa: SLF001


def test_multiple_parcels_split_physical_items_and_prepare_two_packing_lists(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [  # noqa: SLF001
        WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=2),
        WixOrderItem(sku="XW-PDF", name="Download", qty=1, is_digital=True),
    ]
    dialog._package_count.setValue(2)  # noqa: SLF001

    assert dialog._packing_table.rowCount() == 2  # noqa: SLF001
    assert dialog._packing_table.item(1, 2).text() == "2"  # noqa: SLF001
    assert dialog._packing_table.item(1, 3).text() == "0"  # noqa: SLF001
    dialog._packing_table.item(1, 2).setText("1")  # noqa: SLF001
    dialog._packing_table.item(1, 3).setText("1")  # noqa: SLF001
    dialog._parcel_weight_edits[0].setText("0,31")  # noqa: SLF001
    dialog._parcel_weight_edits[1].setText("0,29")  # noqa: SLF001

    parcels, packing_lists = dialog._build_parcels_and_packing_lists(  # noqa: SLF001
        reference="21104",
        package_type="PC",
    )

    assert [parcel.weight_kg for parcel in parcels] == [0.31, 0.29]
    assert [item.quantity for item in packing_lists[0].items] == [1]
    assert [item.quantity for item in packing_lists[1].items] == [1]
    assert all("Download" not in item.name for packing_list in packing_lists for item in packing_list.items)


def test_packing_list_pdf_and_queue_run_off_ui_thread_and_ignore_repeat_click(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._package_count.setValue(2)  # noqa: SLF001
    dialog._find_product = lambda: {"pakettyp": "PC"}  # type: ignore[method-assign]  # noqa: SLF001
    dialog._build_reference = lambda: "21104"  # type: ignore[method-assign]  # noqa: SLF001
    dialog._build_parcels_and_packing_lists = (  # type: ignore[method-assign]  # noqa: SLF001
        lambda **_kwargs: ((), tuple(
            PackingListContext("21104", "RE", "", number, 2, 1, (PackingListItem(1, "Beispiel"),))
            for number in (1, 2)
        ))
    )
    dialog._confirm_allocation_warnings = lambda **_kwargs: True  # type: ignore[method-assign]  # noqa: SLF001
    started = Event()
    release = Event()
    queued: list[str] = []
    heartbeat: list[bool] = []
    dialog._label_archive = PlcLabelArchive(tmp_path)
    pdf_path = tmp_path / "packlists" / "packing.pdf"

    def generate_pdf(_self: object, _contexts: object, *, output_dir: object) -> Path:
        assert output_dir == dialog._label_archive.packing_lists_dir  # noqa: SLF001
        started.set()
        assert release.wait(2)
        pdf_path.write_bytes(b"%PDF-1.7")
        return pdf_path

    monkeypatch.setattr(PackingListService, "generate_pdf", generate_pdf)
    monkeypatch.setattr(
        plc_dialog_module,
        "queue_packing_lists",
        lambda _container, path, reference: queued.append(f"{path}:{reference}") or "job-12345678",
    )

    dialog._print_packing_lists()  # noqa: SLF001
    qtbot.waitUntil(started.is_set)  # type: ignore[attr-defined]
    QTimer.singleShot(0, lambda: heartbeat.append(True))
    qtbot.waitUntil(lambda: bool(heartbeat))  # type: ignore[attr-defined]
    assert not dialog._packing_print_btn.isEnabled()  # noqa: SLF001
    dialog.reject()
    assert dialog.isVisible()

    dialog._print_packing_lists()  # noqa: SLF001
    assert not queued

    release.set()
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert queued == [f"{pdf_path}:21104"]
    assert dialog._packing_print_btn.isEnabled()  # noqa: SLF001


def test_single_parcel_retains_physical_items_for_shipment_evidence(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [  # noqa: SLF001
        WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=2),
        WixOrderItem(sku="XW-PDF", name="Download", qty=1, is_digital=True),
    ]
    dialog._packing_open_quantities = [2]  # noqa: SLF001
    dialog._weight_edit.setText("0,5")  # noqa: SLF001
    parcels, contexts = dialog._build_parcels_and_packing_lists(  # noqa: SLF001
        reference="21104", package_type="PC"
    )
    assert len(parcels) == len(contexts) == 1
    assert [(item.sku, item.quantity) for item in contexts[0].items] == [("XW-400", 2)]


def test_multi_parcel_controls_only_appear_from_two_packages(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)

    assert dialog._auto_distribute_btn.isHidden()  # noqa: SLF001
    assert dialog._packing_print_btn.isHidden()  # noqa: SLF001
    assert dialog._parcel_group.isHidden()  # noqa: SLF001

    dialog._package_count.setValue(2)  # noqa: SLF001

    assert not dialog._auto_distribute_btn.isHidden()  # noqa: SLF001
    assert not dialog._packing_print_btn.isHidden()  # noqa: SLF001
    assert not dialog._parcel_group.isHidden()  # noqa: SLF001

    dialog._package_count.setValue(1)  # noqa: SLF001

    assert dialog._auto_distribute_btn.isHidden()  # noqa: SLF001
    assert dialog._packing_print_btn.isHidden()  # noqa: SLF001


def test_multiple_parcel_weights_are_used_instead_of_total_weight(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=2)]  # noqa: SLF001
    dialog._package_count.setValue(2)  # noqa: SLF001
    dialog._packing_table.item(1, 2).setText("1")  # noqa: SLF001
    dialog._packing_table.item(1, 3).setText("1")  # noqa: SLF001
    dialog._parcel_weight_edits[0].setText("11,69")  # noqa: SLF001
    dialog._parcel_weight_edits[1].setText("10,21")  # noqa: SLF001

    parcels, packing_lists = dialog._build_parcels_and_packing_lists(  # noqa: SLF001
        reference="21104",
        package_type="PC",
    )

    assert [parcel.weight_kg for parcel in parcels] == [11.69, 10.21]
    assert [packing_list.weight_kg for packing_list in packing_lists] == [11.69, 10.21]
    assert dialog._weight_edit.text() == "21,90"  # noqa: SLF001


def test_partial_allocation_can_produce_packlists_and_next_label_shows_open_quantity(
    qtbot: object,
    tmp_path: Path,
) -> None:
    store = PartialFulfillmentStore(tmp_path / "partial.json")
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._partial_fulfillments = store  # noqa: SLF001
    dialog._primary_order_number.setText("21104")  # noqa: SLF001
    dialog._packing_items = [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=10)]  # noqa: SLF001
    dialog._package_count.setValue(2)
    dialog._packing_table.item(1, 2).setText("4")
    with pytest.raises(ValueError, match="Paket 2"):
        dialog._build_parcels_and_packing_lists(reference="21104", package_type="PC", allow_partial=True)
    dialog._package_count.setValue(1)
    dialog._weight_edit.setText("1,0")
    _parcels, packing_lists = dialog._build_parcels_and_packing_lists(  # noqa: SLF001
        reference="21104",
        package_type="PC",
        allow_partial=True,
    )
    order_key, sent_quantities = dialog._capture_pending_fulfillment()  # noqa: SLF001
    store.add_dispatched_quantities(order_key, sent_quantities)

    assert [item.quantity for item in packing_lists[0].items] == [4]
    assert len(packing_lists) == 1
    assert "offen 10" in dialog._last_allocation_warnings[0]  # noqa: SLF001

    next_dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(next_dialog)
    next_dialog._partial_fulfillments = store  # noqa: SLF001
    next_dialog._primary_order_number.setText("21104")  # noqa: SLF001
    next_dialog._packing_items = [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=10)]  # noqa: SLF001
    next_dialog._packing_open_quantities = next_dialog._open_quantities_for_items(  # noqa: SLF001
        next_dialog._packing_items,
        order_number="21104",
        store=store,
    )
    next_dialog._package_count.setValue(2)  # noqa: SLF001

    assert next_dialog._packing_table.item(1, 1).text() == "10/6"  # noqa: SLF001
    quantities = next_dialog._packing_table.cellWidget(1, 1)  # noqa: SLF001
    assert quantities is not None
    assert quantities.findChild(QLabel, "ordered_quantity").text() == "10"
    assert quantities.findChild(QLabel, "open_quantity").text() == "6"
    assert next_dialog._packing_table.item(1, 2).text() == "6"  # noqa: SLF001


def test_multiple_parcel_price_sums_individual_tariffs_and_shows_contents(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._country_combo.setEditText("Austria")  # noqa: SLF001
    dialog._packing_items = [  # noqa: SLF001
        WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=10),
        WixOrderItem(sku="XW-401", name="Partitur", qty=2),
    ]
    dialog._package_count.setValue(2)  # noqa: SLF001
    dialog._packing_table.item(1, 2).setText("10+1")  # noqa: SLF001
    dialog._packing_table.item(1, 3).setText("0")  # noqa: SLF001
    dialog._packing_table.item(2, 2).setText("0")  # noqa: SLF001
    dialog._packing_table.item(2, 3).setText("2")  # noqa: SLF001
    dialog._parcel_weight_edits[0].setText("2,01")  # noqa: SLF001
    dialog._parcel_weight_edits[1].setText("8")  # noqa: SLF001

    assert dialog._weight_edit.isReadOnly()  # noqa: SLF001
    assert dialog._weight_edit.text() == "10,01"  # noqa: SLF001
    assert dialog._price_label.text() == "Preis: 13,60 € (2 Pakete)"  # noqa: SLF001
    assert "Paket 1: 2,01 kg · 6.39 €" in dialog._price_label.toolTip()  # noqa: SLF001
    assert dialog._parcel_weight_edits[0].maximumWidth() == 105  # noqa: SLF001
    assert dialog._parcel_contents_labels[0].text() == "10+1 × Alpenmarsch"  # noqa: SLF001
    assert dialog._parcel_contents_labels[1].text() == "2 × Partitur"  # noqa: SLF001


def test_packlist_print_button_uses_current_parcel_contexts(
    qtbot: object,
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=2)]  # noqa: SLF001
    dialog._package_count.setValue(2)  # noqa: SLF001
    dialog._packing_table.item(1, 2).setText("1")  # noqa: SLF001
    dialog._packing_table.item(1, 3).setText("1")  # noqa: SLF001
    dialog._parcel_weight_edits[0].setText("11,69")  # noqa: SLF001
    dialog._parcel_weight_edits[1].setText("10,21")  # noqa: SLF001
    dialog._label_archive = PlcLabelArchive(tmp_path)
    printed_contexts: list[object] = []

    def generate_pdf(_self: object, contexts: object, *, output_dir: Path) -> Path:
        printed_contexts.extend(contexts)
        assert output_dir.name == "packlists"
        path = output_dir / "packlists.pdf"
        path.write_bytes(b"%PDF-1.7")
        return path

    monkeypatch.setattr(PackingListService, "generate_pdf", generate_pdf)
    monkeypatch.setattr(plc_dialog_module, "queue_packing_lists", lambda *_args: "print-job-123")

    dialog._print_packing_lists()  # noqa: SLF001
    qtbot.waitUntil(lambda: len(printed_contexts) == 2, timeout=2000)

    assert dialog._packing_print_btn.text() == "Packliste drucken"  # noqa: SLF001
    qtbot.waitUntil(lambda: bool(printed_contexts))  # type: ignore[attr-defined]
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: "Druckauftrag print-jo" in dialog._status.text()  # noqa: SLF001
    )
    qtbot.waitUntil(lambda: dialog._packing_print_worker is None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert [context.weight_kg for context in printed_contexts] == [11.69, 10.21]


def test_weight_distribution_keeps_duplicate_skus_together_and_adds_parcels(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [  # noqa: SLF001
        WixOrderItem(sku="XW-SAME", name="Gleicher Artikel", qty=8, unit_weight_kg=0.5),
        WixOrderItem(sku="XW-SAME", name="Gleicher Artikel", qty=8, unit_weight_kg=0.5),
        WixOrderItem(sku="XW-OTHER", name="Anderer Artikel", qty=8, unit_weight_kg=0.7),
    ]
    dialog._package_count.setValue(2)  # noqa: SLF001

    dialog._auto_distribute_by_weight()  # noqa: SLF001

    assert dialog._package_count.value() == 2  # noqa: SLF001
    assert dialog._packing_table.item(1, 2).text() == "8"  # noqa: SLF001
    assert dialog._packing_table.item(2, 2).text() == "8"  # noqa: SLF001
    assert dialog._packing_table.item(3, 3).text() == "8"  # noqa: SLF001
    assert [edit.text() for edit in dialog._parcel_weight_edits] == ["8,80", "6,40"]  # noqa: SLF001
    assert "800 g Reserve" in dialog._status.text()  # noqa: SLF001


def test_weight_distribution_expands_to_additional_safe_parcel(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [  # noqa: SLF001
        WixOrderItem(sku="XW-1", name="Produkt 1", qty=10, unit_weight_kg=0.6),
        WixOrderItem(sku="XW-2", name="Produkt 2", qty=10, unit_weight_kg=0.6),
        WixOrderItem(sku="XW-3", name="Produkt 3", qty=10, unit_weight_kg=0.6),
    ]
    dialog._package_count.setValue(2)  # noqa: SLF001

    dialog._auto_distribute_by_weight()  # noqa: SLF001

    assert dialog._package_count.value() == 3  # noqa: SLF001
    assert [edit.text() for edit in dialog._parcel_weight_edits] == ["6,80", "6,80", "6,80"]  # noqa: SLF001
    assert all(
        sum(int(dialog._packing_table.item(row, 2 + parcel).text()) for row in range(1, 4)) == 10  # noqa: SLF001
        for parcel in range(3)
    )


def test_parcel_controls_add_clear_delete_and_keep_columns_resizable(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=4)]  # noqa: SLF001
    dialog._package_count.setValue(2)  # noqa: SLF001

    assert dialog._main_columns.itemAt(0).widget() is dialog._plc_panel  # noqa: SLF001
    assert dialog._main_columns.itemAt(1).widget() is dialog._parcel_group  # noqa: SLF001
    assert dialog._plc_panel.maximumWidth() == 530  # noqa: SLF001
    assert dialog._parcel_group.title() == "Paketaufteilung / Packliste"  # noqa: SLF001
    header = dialog._packing_table.horizontalHeader()  # noqa: SLF001
    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.Interactive
    assert header.sectionResizeMode(2) == QHeaderView.ResizeMode.Interactive
    assert dialog._packing_table.cellWidget(0, 2) is not None  # noqa: SLF001
    assert dialog._packing_table.cellWidget(0, 4) is not None  # noqa: SLF001
    assert dialog._packing_table.horizontalHeaderItem(2).text() == "Paket 1"  # noqa: SLF001
    assert not dialog._parcel_delete_buttons[0][1].icon().isNull()  # noqa: SLF001
    clear_button = dialog._packing_table.cellWidget(0, 2).findChild(QPushButton)  # noqa: SLF001
    assert clear_button is not None and clear_button.text() == "Liste leeren"
    assert dialog._print_actions.itemAt(0).spacerItem() is not None  # noqa: SLF001

    dialog._add_parcel()  # noqa: SLF001
    assert dialog._package_count.value() == 3  # noqa: SLF001
    dialog._packing_table.item(1, 2).setText("1")  # noqa: SLF001
    dialog._packing_table.item(1, 3).setText("2")  # noqa: SLF001
    dialog._packing_table.item(1, 4).setText("1")  # noqa: SLF001
    dialog._clear_package(1)  # noqa: SLF001
    assert dialog._packing_table.item(1, 3).text() == "0"  # noqa: SLF001

    dialog._packing_table.item(1, 3).setText("2")  # noqa: SLF001
    dialog._delete_parcel(1)  # noqa: SLF001
    assert dialog._package_count.value() == 2  # noqa: SLF001
    assert dialog._packing_table.item(1, 2).text() == "3"  # noqa: SLF001
    assert dialog._packing_table.item(1, 3).text() == "1"  # noqa: SLF001


def test_b2b_bonus_quantity_is_printed_but_not_counted_as_ordered(qtbot: object) -> None:
    summary = plc_dialog_module.InvoiceSummary(id="b2b", order_reference="21402")
    dialog = PlcLabelPrintDialog(_container(), summary)
    qtbot.addWidget(dialog)
    assert dialog._customer_type_b2b.isChecked()  # noqa: SLF001
    assert dialog._is_b2b_packing_order()  # noqa: SLF001
    dialog._customer_type_b2c.setChecked(True)  # noqa: SLF001
    assert not dialog._is_b2b_packing_order()  # noqa: SLF001
    dialog._customer_type_b2b.setChecked(True)  # noqa: SLF001
    dialog._packing_items = [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=20)]  # noqa: SLF001
    dialog._package_count.setValue(2)  # noqa: SLF001
    dialog._packing_table.item(1, 2).setText("10+1")  # noqa: SLF001
    dialog._packing_table.item(1, 3).setText("10+1")  # noqa: SLF001
    dialog._parcel_weight_edits[0].setText("1,0")  # noqa: SLF001
    dialog._parcel_weight_edits[1].setText("1,0")  # noqa: SLF001

    _parcels, packing_lists = dialog._build_parcels_and_packing_lists(  # noqa: SLF001
        reference="21402",
        package_type="PC",
    )

    assert [item.quantity for item in packing_lists[0].items] == [11]
    assert [item.quantity for item in packing_lists[1].items] == [11]
    assert [item.display_quantity for item in packing_lists[0].items] == ["10+1"]
    assert [item.display_quantity for item in packing_lists[1].items] == ["10+1"]


def test_allocation_warning_rows_are_compact_and_operator_readable(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._packing_items = [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=10)]
    dialog._rebuild_parcel_controls()
    dialog._packing_table.item(1, 2).setText("4")
    dialog._weight_edit.setText("1")
    dialog._build_parcels_and_packing_lists(reference="DEMO", package_type="PC", allow_partial=True)

    assert dialog._allocation_warning_rows() == [  # noqa: SLF001
        ("Alpenmarsch", "4", "10"),
    ]


def test_incomplete_wix_customs_weight_expands_details_automatically(qtbot: object) -> None:
    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    dialog._weight_edit.setText("0,50")  # noqa: SLF001

    dialog._populate_customs_table(  # noqa: SLF001
        [WixOrderItem(sku="XW-400", name="Alpenmarsch", qty=1, unit_price_gross=19.9)]
    )

    assert not dialog._customs_details.isHidden()  # noqa: SLF001
    assert "unvollständig" in dialog._customs_summary.text()  # noqa: SLF001


def test_duplicate_uses_only_mode_archive(qtbot, monkeypatch, tmp_path):
    from xw_office.services.plc.service import PlcDuplicateShipmentError

    dialog = PlcLabelPrintDialog(_container(), None)
    qtbot.addWidget(dialog)
    archive = PlcLabelArchive(tmp_path)
    dialog._label_archive = archive
    shipment = _shipment()
    archive.save(replace(shipment, mode="LIVE"), b"%PDF-1.7 live")
    results = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: results.append(None))
    monkeypatch.setattr(dialog, "_handle_duplicate_archived_label", lambda _, path: results.append(path))
    dialog._on_send_error(shipment, PlcDuplicateShipmentError("duplicate"))
    test = archive.for_mode("TEST").save(shipment, b"%PDF-1.7 test")
    dialog._on_send_error(shipment, PlcDuplicateShipmentError("duplicate"))
    assert results == [None, test]
