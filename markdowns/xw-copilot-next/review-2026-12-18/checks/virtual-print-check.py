import uuid
from pathlib import Path
from time import monotonic, sleep

import fitz
import win32print
import win32ui

from xw_office.services.printing.pdf_backends import confirm_windows_spooler_dispatch

PRINTER = "Microsoft Print to PDF"
root = Path(__file__).resolve().parents[4] / ".tmp" / "copilot-next"
root.mkdir(exist_ok=True)
output = root / f"virtual-{uuid.uuid4().hex}.pdf"
cancelled = root / f"virtual-abort-{uuid.uuid4().hex}.pdf"
handle = win32print.OpenPrinter(PRINTER)
try:
    info = win32print.GetPrinter(handle, 2)
    assert info["pPrinterName"] == PRINTER
    assert "Microsoft Print To PDF" in info["pDriverName"]
    assert not win32print.EnumJobs(handle, 0, 100, 1), "Virtual queue is busy"
    dc = win32ui.CreateDC()
    dc.CreatePrinterDC(PRINTER)
    try:
        hdc = dc.GetHandleOutput()
        with confirm_windows_spooler_dispatch(PRINTER):
            job = win32print.StartDoc(
                hdc, ("XW-CoPilot synthetic virtual test", str(output), None, 0)
            )
            assert job > 0
            win32print.StartPage(hdc)
            dc.TextOut(300, 300, "XW-CoPilot synthetic virtual print")
            win32print.EndPage(hdc)
            win32print.EndDoc(hdc)
        deadline = monotonic() + 20
        while monotonic() < deadline:
            if output.exists() and output.stat().st_size > 100:
                try:
                    with fitz.open(output) as doc:
                        assert len(doc) == 1 and "XW-CoPilot" in doc[0].get_text()
                    break
                except (RuntimeError, ValueError):
                    pass
            sleep(0.25)
        else:
            raise RuntimeError("Virtual PDF not verified")
        print("PASS virtual spooler accepted job", job, "PDF 1 page")
        abort_job = win32print.StartDoc(
            hdc, ("XW-CoPilot synthetic virtual abort", str(cancelled), None, 0)
        )
        assert abort_job > 0
        win32print.AbortDoc(hdc)
        deadline = monotonic() + 10
        while monotonic() < deadline:
            if all(row["JobId"] != abort_job for row in win32print.EnumJobs(handle, 0, 100, 1)):
                break
            sleep(0.25)
        else:
            raise RuntimeError("Virtual abort job still queued")
        assert not cancelled.exists() or cancelled.stat().st_size == 0
        print("PASS aborted virtual job", abort_job, "no completed PDF")
    finally:
        dc.DeleteDC()
finally:
    win32print.ClosePrinter(handle)
