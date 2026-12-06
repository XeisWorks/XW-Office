"""Windowless/console Office entry point; never import app code before preflight."""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from xw_desktop_lifecycle import (
    LAUNCH_BUSY, LAUNCH_NOT_READY, ROOT, BusyError, ensure_start_ready, log, log_exception, message, session_lock,
)


def _ask_update_now() -> bool:
    if sys.platform != "win32" or os.getenv("XW_OFFICE_START_MODE") != "gui":
        return False
    return ctypes.windll.user32.MessageBoxW(
        0, "Eine neue Version von XeisWorks Office ist verfuegbar.\n\n"
        "Jetzt aktualisieren? Die Abhaengigkeiten werden bei Bedarf installiert.\n"
        "Nein startet den aktuellen Stand.",
        "XeisWorks Office: Update verfuegbar", 0x04 | 0x20,
    ) == 6


def main(root: Path = ROOT) -> int:
    os.chdir(root)
    sys.path.insert(0, str(root / "src"))
    os.environ.setdefault("XW_OFFICE_START_MODE", "gui")
    if sys.platform == "win32" and os.getenv("XW_OFFICE_START_MODE") == "gui":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("at.xeisworks.xwoffice")
    log(root, "Office-Start angefordert")
    try:
        with session_lock(root, "office"):
            result = ensure_start_ready(
                root, "office", _ask_update_now,
                update_check=os.environ["XW_OFFICE_START_MODE"] == "gui",
            )
            if result:
                message("XeisWorks Office: Start nicht bereit",
                        "Die lokale Installation muss repariert werden.\n"
                        f"Details: {root / 'logs' / 'xw_office_update.log'}", 0x10)
                return LAUNCH_NOT_READY
            # Do not pass launcher-specific flags to Qt.
            sys.argv = [arg for arg in sys.argv if arg != "--managed"]
            try:
                from xw_office.app import create_application  # noqa: F401
                from xw_office.__main__ import main as app_main
            except ImportError:
                (root / "state" / "desktop-dependencies.sha256").unlink(missing_ok=True)
                (root / "state" / "desktop-ready.commit").unlink(missing_ok=True)
                raise
            app_main()
    except BusyError:
        log(root, "Office-Start verschoben: Instanz aktiv oder wird noch beendet")
        message("XeisWorks Office", "Office laeuft bereits oder wird noch beendet.\n"
                "Bitte kurz warten und gegebenenfalls erneut starten.")
        return LAUNCH_BUSY
    except Exception as exc:
        # Avoid dumping credential-bearing configuration/command output.
        log_exception(root, "Office-Startfehler", exc)
        message("XeisWorks Office: Startfehler",
                f"Start fehlgeschlagen ({type(exc).__name__}).\n"
                f"Details: {root / 'logs'}", 0x10)
        return LAUNCH_NOT_READY
    finally:
        log(root, "Office-Startprozess beendet")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
