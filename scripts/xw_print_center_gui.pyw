"""Standalone print-center launcher sharing the desktop update guard."""
from __future__ import annotations

import os
import sys

from xw_desktop_lifecycle import (
    LAUNCH_BUSY, LAUNCH_NOT_READY, ROOT, BusyError, ensure_start_ready, log, log_exception, message, session_lock,
)


def main() -> int:
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT / "src"))
    try:
        with session_lock(ROOT, "print-center"):
            if ensure_start_ready(ROOT, "print-center", lambda: False, update_check=False):
                message("XeisWorks Druckcenter", "Installation nicht bereit. "
                        "Bitte Office-Update ausfuehren; Details in logs.", 0x10)
                return LAUNCH_NOT_READY
            sys.argv = [arg for arg in sys.argv if arg != "--managed"]
            from xw_office.print_center.__main__ import main as start
            start()
    except BusyError:
        message("XeisWorks Druckcenter", "Druckcenter laeuft bereits oder wird noch beendet.")
        return LAUNCH_BUSY
    except Exception as exc:
        log_exception(ROOT, "Druckcenter-Startfehler", exc)
        message("XeisWorks Druckcenter", "Start fehlgeschlagen. Details in logs.", 0x10)
        return LAUNCH_NOT_READY
    finally:
        log(ROOT, "Druckcenter-Startprozess beendet")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
