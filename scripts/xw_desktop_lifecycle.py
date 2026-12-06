"""Shared desktop lifecycle, usable before importing any installed app dependencies."""
from __future__ import annotations

import argparse
import ctypes
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import traceback
from contextlib import ExitStack, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUSY = 2
NOT_READY = 3
LAUNCH_BUSY = 20
LAUNCH_NOT_READY = 21
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(root: Path, message: str, *, update: bool = False) -> None:
    name = "xw_office_update.log" if update else "xw_office_bootstrap.log"
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] PID {os.getpid()} {message}"
    try:
        path = root / "logs" / name
        path.parent.mkdir(exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    if sys.stdout is not None:
        print(line, flush=True)


def message(title: str, body: str, icon: int = 0x40) -> None:
    if sys.platform == "win32" and Path(sys.executable).stem.casefold() == "pythonw":
        ctypes.windll.user32.MessageBoxW(0, body, title, icon)
    elif sys.stderr is not None:
        print(f"{title}: {body}", file=sys.stderr)


def log_exception(root: Path, stage: str, exc: Exception) -> None:
    frames = traceback.extract_tb(exc.__traceback__)
    locations = " > ".join(f"{Path(f.filename).name}:{f.lineno}:{f.name}" for f in frames)
    log(root, f"{stage}: {type(exc).__name__}; {locations}")


class BusyError(Exception):
    pass


@contextmanager
def session_lock(root: Path, mode: str):
    """Kernel-owned byte lock: released even after a crash; never delete lock files."""
    path = root / "state" / f"desktop-{mode}.lock"
    path.parent.mkdir(exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BusyError(mode) from exc
        # Closing the handle releases the lock on both platforms.
        yield


def run(root: Path, command: list[str], *, timeout: int | None = None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    return subprocess.run(
        command, cwd=root, env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, errors="replace",
        creationflags=CREATE_NO_WINDOW, timeout=timeout,
    )


def git(root: Path, *args: str, timeout: int = 5):
    return run(root, ["git", *args], timeout=timeout)


def legacy_processes(root: Path, modes: set[str], excluded: set[int]) -> list[int]:
    """Detect pre-lock launchers during rollout and direct module invocations.

    Scope to the checkout, do not mistake another Python project for Office.
    Never log process command lines (they may contain private arguments).
    """
    if sys.platform != "win32":
        return []
    result = run(root, [
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
        "$ErrorActionPreference='Stop'; "
        "@(Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" "
        "| Select-Object ProcessId,CommandLine,ExecutablePath) | ConvertTo-Json -Compress",
    ], timeout=8)
    if result.returncode:
        raise RuntimeError("Laufende Prozesse konnten nicht geprueft werden")
    rows = json.loads(result.stdout or "[]")
    if isinstance(rows, dict):
        rows = [rows]
    prefix = str(root).casefold().replace("/", "\\") + "\\"
    found = []
    for row in rows or []:
        pid = row["ProcessId"]
        cmd = (row.get("CommandLine") or "").casefold().replace("/", "\\")
        exe = (row.get("ExecutablePath") or "").casefold().replace("/", "\\")
        # New managed launchers are serialized by kernel locks. Only inspect
        # old launchers/direct module starts, otherwise two simultaneous starts
        # could mistake each other for pre-existing instances.
        if re.search(r"(?:^|\s)--managed(?:\s|$)", cmd):
            continue
        if pid in excluded or not (prefix in cmd or exe.startswith(prefix)):
            continue
        if (
            "office" in modes and (
                re.search(r"\bxw_office_gui\.pyw(?:[\"'\s]|$)", cmd)
                or re.search(r"(?:^|\s)-m\s+xw_office(?:\s|$)", cmd)
            )
            or "print-center" in modes and (
                re.search(r"\bxw_print_center_gui\.pyw(?:[\"'\s]|$)", cmd)
                or re.search(r"(?:^|\s)-m\s+xw_office\.print_center(?:\s|$)", cmd)
            )
        ):
            found.append(pid)
    return found


def check_legacy(root: Path, modes: set[str], excluded: set[int]) -> None:
    pids = legacy_processes(root, modes, excluded)
    if pids:
        log(root, f"Start/Update verschoben: laufende Instanzen PID {pids}", update=True)
        raise BusyError("laufende Instanzen")


def update_target(root: Path) -> str | None:
    """Only offer a strict fast-forward on a clean tracked main branch."""
    for args, expected in [
        (("rev-parse", "--abbrev-ref", "HEAD"), "main"),
        (("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"), "origin/main"),
        (("status", "--porcelain"), ""),
    ]:
        result = git(root, *args)
        if result.returncode or result.stdout.strip() != expected:
            raise RuntimeError(f"Update nicht moeglich: Git-Pruefung {args[0]}")
    if git(root, "fetch", "origin", "main", timeout=12).returncode:
        raise RuntimeError("git fetch fehlgeschlagen (offline oder GitHub nicht erreichbar)")
    head = git(root, "rev-parse", "HEAD")
    remote = git(root, "rev-parse", "origin/main")
    if head.returncode or remote.returncode:
        raise RuntimeError("Git-Commits nicht ermittelbar")
    if head.stdout.strip() == remote.stdout.strip():
        return None
    if git(root, "merge-base", "--is-ancestor", "HEAD", "origin/main").returncode:
        raise RuntimeError("Lokaler main ist voraus oder abgezweigt; kein Fast-Forward")
    return remote.stdout.strip()


def dependency_fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    digest.update(f"{sys.version}|{sys.prefix}".encode())
    venv_config = root / ".venv" / "pyvenv.cfg"
    if venv_config.exists():
        # Recreating a venv in the same directory also invalidates readiness.
        digest.update(venv_config.read_bytes())
        digest.update(str(venv_config.stat().st_mtime_ns).encode())
    for name in ("pyproject.toml", "requirements.txt"):
        digest.update(name.encode())
        path = root / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def dependencies_ready(root: Path) -> bool:
    stamp = root / "state" / "desktop-dependencies.sha256"
    try:
        return stamp.read_text(encoding="ascii").strip() == dependency_fingerprint(root)
    except OSError:
        return False


def current_commit(root: Path) -> str:
    result = git(root, "rev-parse", "HEAD")
    if result.returncode:
        raise RuntimeError("HEAD nicht ermittelbar")
    return result.stdout.strip()


def ready(root: Path) -> bool:
    try:
        return dependencies_ready(root) and (
            (root / "state" / "desktop-ready.commit").read_text(encoding="ascii").strip()
            == current_commit(root)
        )
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return False


def write_stamp(path: Path, value: str) -> None:
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(value, encoding="ascii")
    temp.replace(path)


def prepare(root: Path, *, force_smoke: bool = False) -> bool:
    """Persist readiness only after successful installation + import.

    On failure the next launch retries, even when Git is already current.
    Never declare an updated checkout healthy merely because pull succeeded.
    """
    stamp = root / "state" / "desktop-dependencies.sha256"
    commit = current_commit(root)
    fingerprint = dependency_fingerprint(root)
    needs_install = not dependencies_ready(root)
    if not force_smoke and ready(root):
        return True
    commit_stamp = root / "state" / "desktop-ready.commit"
    commit_stamp.unlink(missing_ok=True)
    python = root / ".venv" / "Scripts" / "python.exe"
    if sys.platform != "win32":
        python = Path(sys.executable)
    if not python.is_file():
        log(root, "FEHLER: Lokale Python-Umgebung fehlt", update=True)
        return False
    if needs_install:
        log(root, "Abhaengigkeiten installieren/reparieren ...", update=True)
        result = run(root, [str(python), "-m", "pip", "--disable-pip-version-check",
                            "install", "--no-input", "--timeout", "15", "--retries", "1",
                            "-e", ".[dev]"])
        if result.returncode:
            log(root, f"FEHLER: pip install Exit-Code {result.returncode}; Debug: manuell pip ausfuehren",
                update=True)
            return False
        check = run(root, [str(python), "-m", "pip", "check"], timeout=60)
        if check.returncode:
            log(root, f"FEHLER: pip check Exit-Code {check.returncode}", update=True)
            return False
        write_stamp(stamp, fingerprint)
    log(root, "Smoke-Preflight (Office und Druckcenter) ...", update=True)
    try:
        result = run(root, [str(python), "-c",
                            "import xw_office.app; import xw_office.print_center.__main__"], timeout=90)
    except (OSError, subprocess.SubprocessError):
        stamp.unlink(missing_ok=True)
        raise
    if result.returncode:
        stamp.unlink(missing_ok=True)
        log(root, f"FEHLER: Smoke-Preflight Exit-Code {result.returncode}; Import manuell pruefen", update=True)
        return False
    if current_commit(root) != commit or dependency_fingerprint(root) != fingerprint:
        raise RuntimeError("Git-Stand hat sich waehrend des Preflights geaendert")
    write_stamp(commit_stamp, commit)
    log(root, f"Smoke-Preflight erfolgreich; Umgebung bereit (Commit {commit})", update=True)
    return True


def apply_update(root: Path, target: str) -> bool:
    old = current_commit(root)
    log(root, f"Fast-Forward {old} -> {target}", update=True)
    # Use the already fetched commit: no second fetch or moving target.
    status = git(root, "status", "--porcelain")
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    upstream = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if (status.returncode or status.stdout.strip() or branch.returncode
            or branch.stdout.strip() != "main" or upstream.returncode
            or upstream.stdout.strip() != "origin/main"):
        raise RuntimeError("Git-Stand hat sich seit der Update-Pruefung geaendert")
    if git(root, "merge-base", "--is-ancestor", "HEAD", target).returncode:
        raise RuntimeError("Kein Fast-Forward mehr moeglich")
    if git(root, "merge", "--ff-only", target, timeout=60).returncode:
        raise RuntimeError("Fast-Forward fehlgeschlagen; kein Reset oder automatischer Stash")
    new = current_commit(root)
    if new != target:
        raise RuntimeError("Unerwarteter Git-Stand nach Update")
    # The previous readiness commit no longer matches HEAD, even after interruption.
    migrations = git(root, "diff", "--name-only", old, new, "--", "src/xw_office/migrations/versions")
    if migrations.stdout.strip():
        log(root, "Neue Migrationen: " + migrations.stdout.strip().replace("\n", ", ")
            + "; nur zentral/administrativ ausfuehren.", update=True)
    return prepare(root, force_smoke=True)


def ensure_start_ready(root: Path, mode: str, ask, *, update_check: bool = True) -> int:
    """Caller owns its session lock. Take the other mode's lock before changes."""
    excluded = {os.getpid(), os.getppid()}
    other = "print-center" if mode == "office" else "office"
    check_legacy(root, {mode}, excluded)
    target = None
    if update_check and not os.getenv("XW_OFFICE_SKIP_UPDATE_CHECK"):
        try:
            target = update_target(root)
            log(root, f"Update {target or 'nicht erforderlich'}", update=True)
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            log(root, f"Update uebersprungen: {exc}", update=True)
    if target is None and ready(root):
        return 0
    try:
        with session_lock(root, other):
            check_legacy(root, {other}, excluded)
            if target and ask():
                try:
                    return 0 if apply_update(root, target) else NOT_READY
                except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
                    log(root, f"Update fehlgeschlagen: {exc}", update=True)
                    if ready(root):
                        message("XeisWorks Office: Update nicht ausgefuehrt",
                                "Der bisherige gepruefte Stand bleibt aktiv. Details im Update-Log.")
                        return 0
                    return NOT_READY
            return 0 if prepare(root) else NOT_READY
    except BusyError:
        log(root, "Update/Reparatur verschoben: andere Desktop-Anwendung aktiv", update=True)
        return 0 if ready(root) else NOT_READY


def manual_update(root: Path, *, excluded: set[int], check_only: bool = False) -> int:
    try:
        with ExitStack() as stack:
            for mode in ("office", "print-center"):
                stack.enter_context(session_lock(root, mode))
            check_legacy(root, {"office", "print-center"}, excluded)
            if check_only:
                return 0
            target = update_target(root)
            ok = apply_update(root, target) if target else prepare(root, force_smoke=True)
            return 0 if ok else NOT_READY
    except BusyError:
        log(root, "Update verschoben: Office oder Druckcenter laeuft noch", update=True)
        return BUSY
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        log(root, f"Update fehlgeschlagen: {exc}", update=True)
        return 1 if ready(root) else NOT_READY


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--exclude", default="0")
    args = parser.parse_args()
    raise SystemExit(manual_update(
        ROOT, excluded={int(pid) for pid in args.exclude.split(",") if pid},
        check_only=args.check_only,
    ))
