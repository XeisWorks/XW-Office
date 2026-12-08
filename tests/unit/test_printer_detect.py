"""Tests for printer traffic-light evaluation."""

from xw_office.core.printer_detect import PrinterInfo, evaluate_printer_status, windows_printer_is_ready
from xw_office.core.config import AppConfig, PrintingSection
from xw_office.core.types import PrinterStatus
from xw_office.services.printer_status.service import PrinterStatusService


def test_no_config_and_no_available_is_red() -> None:
    assert evaluate_printer_status([], []) == PrinterStatus.RED


def test_no_config_but_available_is_green() -> None:
    available = [PrinterInfo(name="HP Laser", is_default=True)]
    assert evaluate_printer_status(available, []) == PrinterStatus.GREEN


def test_configured_but_none_matched_is_red() -> None:
    available = [PrinterInfo(name="HP Laser")]
    assert evaluate_printer_status(available, ["Canon Office"]) == PrinterStatus.RED


def test_partial_match_is_yellow() -> None:
    available = [PrinterInfo(name="HP Laser")]
    assert evaluate_printer_status(available, ["HP Laser", "Canon Office"]) == PrinterStatus.YELLOW


def test_all_configured_matched_is_green() -> None:
    available = [PrinterInfo(name="HP Laser"), PrinterInfo(name="Canon Office")]
    assert evaluate_printer_status(available, ["Canon Office", "HP Laser"]) == PrinterStatus.GREEN


def test_start_checks_real_queue_flags_instead_of_installed_name(monkeypatch) -> None:
    assert windows_printer_is_ready({"Status": 0, "Attributes": 0})
    assert not windows_printer_is_ready({"Status": 0, "Attributes": 0xe40})
    for status in (1, 2, 0x80):
        assert not windows_printer_is_ready({"Status": status, "Attributes": 0})
    service = PrinterStatusService(AppConfig(printing=PrintingSection(invoice_printer="Paper", label_printer="Label")))
    ready = {"Paper": True, "Label": False}
    monkeypatch.setattr("xw_office.services.printer_status.service.printer_is_ready", ready.__getitem__)
    assert service.unavailable_start_printers() == {"label": "Label"}
    ready["Label"] = True
    assert service.unavailable_start_printers() == {}
