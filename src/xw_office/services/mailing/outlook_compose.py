"""Isolated Outlook desktop mail composer.

Run this module in a subprocess. Outlook COM can block while Outlook starts,
loads profiles, or opens an inspector; isolating it keeps the PySide UI thread
responsive and lets callers enforce a timeout.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any


logger = logging.getLogger(__name__)

_OL_MAIL_ITEM = 0
_OL_FOLDER_OUTBOX = 4
_OL_FOLDER_SENT_MAIL = 5
_OL_FOLDER_DRAFTS = 16
_DISPID_SEND_USING_ACCOUNT = 64209
_OUTLOOK_STARTUP_TIMEOUT = 90
_OUTLOOK_ATTACH_GRACE = 3
_OUTLOOK_HELPER_TIMEOUT = _OUTLOOK_STARTUP_TIMEOUT + 30


class OutlookComposeError(RuntimeError):
    """Raised when Outlook cannot prepare the requested draft."""


class OutlookDraftNotCreatedError(OutlookComposeError):
    """A pre-compose failure, where it is safe to retry."""


class OutlookDraftUncertainError(OutlookComposeError):
    """The helper may already have saved a draft."""


class _OutlookNotRunningError(OutlookComposeError):
    """Raised by the attach-only probe when Classic is not registered in the ROT."""


def open_classic_outlook_draft(
    *,
    to_email: str,
    subject: str,
    sender_smtp: str,
    body: str = "",
    body_after_signature: str = "",
    html_body: str = "",
    attachments: list[str] | None = None,
    outlook_executable: str | Path | None = None,
    save_only: bool = False,
) -> dict[str, str]:
    """Start Outlook Classic normally, then create a draft for one account.

    Outlook is started interactively (or its existing window is reused) before
    the bounded COM helper connects. This avoids starting Outlook solely as a
    hidden ``-Embedding`` server or creating a draft on the default account.
    """
    recipient = str(to_email or "").strip()
    if not recipient:
        raise OutlookComposeError("Empfaenger fehlt")
    sender = str(sender_smtp or "").strip()
    if not sender:
        raise OutlookComposeError("OUTLOOK_SENDER_EMAIL fehlt")

    return _run_in_classic_outlook(
        {
            "operation": "compose",
            "to": recipient,
            "subject": str(subject or "").strip(),
            "sender": sender,
            "body": body,
            "body_after_signature": body_after_signature,
            "html_body": html_body,
            "attachments": attachments or [],
            "save_only": save_only,
        },
        outlook_executable=outlook_executable,
    )


def reopen_classic_outlook_draft(*, entry_id: str, store_id: str = "") -> None:
    """Use the same interactive Outlook startup to display a saved draft."""
    _run_in_classic_outlook({"operation": "reopen", "entry_id": entry_id, "store_id": store_id})


def find_classic_outlook_delivery(
    *, subject: str, sender_smtp: str, licensed_files: Sequence[str] = (),
) -> dict[str, str]:
    """Check the configured account for the exact order subject without changing any mail."""
    return _run_in_classic_outlook({
        "operation": "find", "subject": subject, "sender": sender_smtp, "licensed_files": list(licensed_files),
    })


def _run_in_classic_outlook(
    request: dict[str, object], *, outlook_executable: str | Path | None = None,
) -> dict[str, str]:
    try:
        executable = (
            Path(outlook_executable).expanduser()
            if outlook_executable is not None
            else _find_classic_outlook_executable()
        )
    except OutlookComposeError as exc:
        raise OutlookDraftNotCreatedError(str(exc)) from exc
    if not executable.is_file():
        raise OutlookDraftNotCreatedError(f"Outlook Classic nicht gefunden: {executable}")

    existing_result = _run_outlook_helper(request, active_only=True)
    if existing_result is not None:
        return {"pid": "existing", "executable": str(executable), **existing_result}

    try:
        process = subprocess.Popen(  # noqa: S603 - resolved executable is validated above
            [str(executable), "/recycle"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        raise OutlookDraftNotCreatedError(f"Outlook Classic konnte nicht gestartet werden: {exc}") from exc

    compose_result = _run_outlook_helper(request)
    if compose_result is None:
        raise OutlookComposeError("Outlook-Entwurf konnte nicht erstellt werden.")
    return {"pid": str(process.pid), "executable": str(executable), **compose_result}


def _run_outlook_helper(
    request: dict[str, object], *, active_only: bool = False,
) -> dict[str, str] | None:
    payload = json.dumps(
        {
            **request,
            "wait_for_startup": True,
            "wait_seconds": _OUTLOOK_STARTUP_TIMEOUT,
            "active_only": active_only,
        },
    )
    env = dict(os.environ)
    src_path = str(Path(__file__).resolve().parents[3])
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{src_path}{os.pathsep}{existing_pythonpath}" if existing_pythonpath else src_path
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "xw_office.services.mailing.outlook_compose"],
            input=payload,
            text=True,
            capture_output=True,
            timeout=_OUTLOOK_HELPER_TIMEOUT,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        # The child flushes this marker before it can create a mail item.
        # A terminated probe with only the connection marker can safely fall back.
        output = exc.stderr or ""
        stages = (output.decode(errors="replace") if isinstance(output, bytes) else output).splitlines()
        stage = next((line for line in reversed(stages) if line.startswith("Outlook: ")), "unbekannt")
        logger.warning("Outlook-Helfer nach %s Sekunden abgebrochen (%s, %s)", exc.timeout, request.get("operation"), stage)
        if stages == ["Outlook: connecting"] and active_only:
            return None
        error_type = OutlookDraftNotCreatedError if stages == ["Outlook: connecting"] else OutlookDraftUncertainError
        raise error_type(
            "Outlook Classic reagiert nicht innerhalb des Zeitlimits. Bitte offene Anmelde- oder "
            "Profildialoge in Outlook prüfen und vor einem erneuten Versuch kontrollieren, "
            "ob der Entwurf bereits geöffnet wurde."
        ) from exc
    except OSError as exc:
        raise OutlookDraftNotCreatedError(f"Outlook-Helfer konnte nicht gestartet werden: {exc}") from exc

    try:
        decoded = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        decoded = {}
    if completed.returncode != 0 or not decoded.get("ok"):
        if decoded.get("type") == "_OutlookNotRunningError" and active_only:
            return None
        error = str(decoded.get("error") or completed.stderr or completed.stdout or "").strip()
        error_type = (
            OutlookDraftNotCreatedError if decoded.get("type") == "OutlookDraftNotCreatedError"
            else OutlookDraftUncertainError
        )
        raise error_type(error or "Outlook-Entwurf konnte nicht erstellt werden.")
    return {
        "sender": str(decoded.get("sender") or request.get("sender") or "").strip(),
        "entry_id": str(decoded.get("entry_id") or "").strip(),
        "store_id": str(decoded.get("store_id") or "").strip(),
        **({"delivery_status": str(decoded.get("delivery_status") or "")} if request.get("operation") == "find" else {}),
    }


def _find_classic_outlook_executable() -> Path:
    """Resolve the registered Outlook Classic executable without launching it."""
    candidates = _registered_outlook_executables()

    on_path = shutil.which("OUTLOOK.EXE") or shutil.which("outlook.exe")
    if on_path:
        candidates.append(Path(on_path))

    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        root = str(os.environ.get(env_name) or "").strip()
        if not root:
            continue
        for office_version in ("Office16", "Office15", "Office14"):
            candidates.append(
                Path(root) / "Microsoft Office" / "root" / office_version / "OUTLOOK.EXE"
            )
            candidates.append(Path(root) / "Microsoft Office" / office_version / "OUTLOOK.EXE")

    for candidate in candidates:
        try:
            resolved = candidate.expanduser()
            if resolved.is_file() and resolved.name.casefold() == "outlook.exe":
                return resolved
        except OSError:
            continue
    raise OutlookComposeError(
        "Outlook Classic wurde nicht gefunden. Bitte Outlook Classic installieren oder reparieren."
    )


def _registered_outlook_executables() -> list[Path]:
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:
        return []

    key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\OUTLOOK.EXE"
    candidates: list[Path] = []
    views = (
        getattr(winreg, "KEY_WOW64_64KEY", 0),
        getattr(winreg, "KEY_WOW64_32KEY", 0),
    )
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in dict.fromkeys(views):
            try:
                with winreg.OpenKey(hive, key_path, 0, winreg.KEY_READ | view) as key:
                    value = str(winreg.QueryValue(key, None) or "").strip().strip('"')
            except OSError:
                continue
            if value:
                candidates.append(Path(value))
    return candidates


def compose_outlook_mail(
    *,
    to_email: str,
    subject: str,
    sender_smtp: str,
    body: str = "",
    body_after_signature: str = "",
    html_body: str = "",
    attachments: list[str] | None = None,
    wait_for_startup: bool = False,
    active_only: bool = False,
    wait_seconds: float = 30,
    display_after_save: bool = False,
    save_only: bool = False,
) -> dict[str, str]:
    """Open an editable Outlook mail draft from *sender_smtp*."""
    sender = str(sender_smtp or "").strip()
    recipient = str(to_email or "").strip()
    if not sender:
        raise OutlookComposeError("OUTLOOK_SENDER_EMAIL fehlt")
    if not recipient:
        raise OutlookComposeError("Empfaenger fehlt")

    import pythoncom  # type: ignore[import-untyped]
    import win32com.client as win32  # type: ignore[import-untyped]

    pythoncom.CoInitialize()
    try:
        outlook = _connect_outlook(
            win32, active_only=active_only, wait_for_startup=wait_for_startup, wait_seconds=wait_seconds,
        )
        account = _find_account(outlook.Session.Accounts, sender)
        if account is None:
            raise OutlookDraftNotCreatedError(f"Outlook-Konto nicht gefunden: {sender}")

        print("Outlook: composing", file=sys.stderr, flush=True)
        mail = _create_mail_item(outlook, account)
        mail.To = recipient
        mail.Subject = str(subject or "").strip()
        _apply_sender(mail, account)
        if not display_after_save and not save_only:
            mail.Display(False)
            # Outlook can reset the sender when initializing the inspector.
            _apply_sender(mail, account)
        if body_after_signature:
            _apply_body_around_signature(mail, body, body_after_signature)
        else:
            _apply_body(mail, body, html_body=html_body)
        _apply_attachments(mail, attachments or [])
        save = getattr(mail, "Save", None)
        if callable(save):
            save()
        if display_after_save and not save_only:
            # Explicit HTML body includes the complete XeisWorks signature.
            # The operator must never see a sendable window until ALL
            # attachments and the body have been saved.
            mail.Display(False)
            _apply_sender(mail, account)
            if callable(save):
                save()
        if not save_only:
            _activate_inspector(mail)
        return {
            "entry_id": str(getattr(mail, "EntryID", "") or "").strip(),
            "store_id": str(getattr(getattr(mail, "Parent", None), "StoreID", "") or "").strip(),
        }
    finally:
        pythoncom.CoUninitialize()


def _activate_inspector(mail: Any) -> None:
    inspector = mail.GetInspector
    try:
        inspector.WindowState = 2  # olNormalWindow
    except Exception:
        pass
    activate = getattr(inspector, "Activate", None)
    if callable(activate):
        activate()


def _connect_outlook(win32: Any, *, active_only: bool, wait_for_startup: bool, wait_seconds: float) -> Any:
    print("Outlook: connecting", file=sys.stderr, flush=True)
    if active_only:
        try:
            return win32.GetActiveObject("Outlook.Application")
        except Exception as exc:
            raise _OutlookNotRunningError("Keine laufende Outlook-Classic-Instanz erreichbar.") from exc
    if wait_for_startup:
        try:
            return _wait_for_running_outlook(win32, wait_seconds=wait_seconds)
        except OutlookComposeError as exc:
            raise OutlookDraftNotCreatedError(str(exc)) from exc
    return win32.Dispatch("Outlook.Application")


def _wait_for_running_outlook(win32: Any, *, wait_seconds: float) -> Any:
    """Connect after interactive launch, even if Outlook has not registered in the ROT.

    Office can defer Running Object Table registration until it loses focus.
    Outlook is single-instance, so Dispatch can also connect to the existing
    application. Give the interactive launch a head start before using it.
    Retry only connection/profile readiness, never draft creation itself.
    """
    started = time.monotonic()
    deadline = started + max(1.0, float(wait_seconds))
    fallback_at = started + min(_OUTLOOK_ATTACH_GRACE, max(0.0, float(wait_seconds) / 2))
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        methods = [win32.GetActiveObject]
        if time.monotonic() >= fallback_at:
            methods.append(win32.Dispatch)
        for connect in methods:
            try:
                outlook = connect("Outlook.Application")
                # Outlook can expose Application before the profile is ready.
                # Do not report a missing sender until accounts can be read.
                if outlook.Session.Accounts.Count > 0:
                    return outlook
            except Exception as exc:
                last_error = exc
        time.sleep(0.2)
    raise OutlookComposeError(
        "Outlook Classic oder das Mailprofil ist noch nicht bereit. Bitte offene "
        "Anmelde- oder Profildialoge in Outlook prüfen und erneut versuchen."
    ) from last_error


def reopen_outlook_mail(
    *, entry_id: str, store_id: str = "", active_only: bool = False, wait_seconds: float = 30,
) -> None:
    """Open a previously saved draft by its stable Outlook identifiers."""
    wanted_entry = str(entry_id or "").strip()
    if not wanted_entry:
        raise OutlookComposeError("Outlook-Entwurf-ID fehlt")
    import pythoncom
    import win32com.client as win32

    pythoncom.CoInitialize()
    try:
        outlook = _connect_outlook(win32, active_only=active_only, wait_for_startup=True, wait_seconds=wait_seconds)
        print("Outlook: displaying", file=sys.stderr, flush=True)
        wanted_store = str(store_id or "").strip()
        item = (
            outlook.Session.GetItemFromID(wanted_entry, wanted_store)
            if wanted_store else outlook.Session.GetItemFromID(wanted_entry)
        )
        item.Display(False)
        _activate_inspector(item)
    finally:
        pythoncom.CoUninitialize()


def _find_outlook_delivery(
    *, subject: str, sender: str, active_only: bool, wait_seconds: float, licensed_files: Sequence[str],
) -> dict[str, str]:
    import pythoncom
    import win32com.client as win32

    pythoncom.CoInitialize()
    try:
        outlook = _connect_outlook(win32, active_only=active_only, wait_for_startup=True, wait_seconds=wait_seconds)
        account = _find_account(outlook.Session.Accounts, sender)
        if account is None or account.DeliveryStore is None:
            raise OutlookComposeError("Die Outlook-Ordner des Absenderkontos konnten nicht geprüft werden.")
        store = account.DeliveryStore
        query = "[Subject] = '" + subject.replace("'", "''") + "'"
        print("Outlook: checking folders", file=sys.stderr, flush=True)
        for folder_id in (_OL_FOLDER_SENT_MAIL, _OL_FOLDER_OUTBOX):
            if store.GetDefaultFolder(folder_id).Items.Restrict(query).Count:
                return {"delivery_status": "sent_or_outbox"}
        matches = store.GetDefaultFolder(_OL_FOLDER_DRAFTS).Items.Restrict(query)
        if not matches.Count:
            return {"delivery_status": "missing"}
        if matches.Count != 1:
            return {"delivery_status": "multiple"}
        draft = matches.Item(1)
        if licensed_files:
            attachments = [
                str(draft.Attachments.Item(index).FileName).casefold()
                for index in range(1, draft.Attachments.Count + 1)
            ]
            expected = {name.casefold() for name in licensed_files}
            if len(attachments) != len(expected) + 1 or not expected.issubset(attachments) or not all(
                name.endswith(".pdf") for name in attachments
            ):
                return {"delivery_status": "different_attachments"}
        return {"delivery_status": "draft", "entry_id": str(draft.EntryID), "store_id": str(store.StoreID)}
    finally:
        pythoncom.CoUninitialize()


def _find_account(accounts: Any, sender_smtp: str) -> Any | None:
    wanted = str(sender_smtp or "").strip().lower()
    if not wanted:
        return None

    try:
        for account in accounts:
            if _account_matches(account, wanted):
                return account
    except Exception:
        pass

    try:
        count = int(getattr(accounts, "Count", 0) or 0)
    except Exception:
        count = 0
    for idx in range(1, count + 1):
        try:
            account = accounts.Item(idx)
        except Exception:
            continue
        if _account_matches(account, wanted):
            return account
    return None


def _create_mail_item(outlook: Any, account: Any) -> Any:
    """Create a mail item in the target account's Drafts folder when possible."""
    try:
        store = getattr(account, "DeliveryStore", None)
        if store is not None:
            drafts = store.GetDefaultFolder(_OL_FOLDER_DRAFTS)
            items = getattr(drafts, "Items", None)
            if items is not None:
                return items.Add("IPM.Note")
    except Exception:
        pass
    return outlook.CreateItem(_OL_MAIL_ITEM)


def _account_matches(account: Any, wanted: str) -> bool:
    return any(
        str(getattr(account, attr, "") or "").strip().lower() == wanted
        for attr in ("SmtpAddress", "DisplayName", "UserName")
    )


def _apply_sender(mail: Any, account: Any) -> None:
    mail.SendUsingAccount = account
    ole = getattr(mail, "_oleobj_", None)
    if ole is not None:
        try:
            ole.Invoke(_DISPID_SEND_USING_ACCOUNT, 0, 8, 0, account)
        except Exception:
            pass


def _apply_body(mail: Any, body: str, *, html_body: str = "") -> None:
    clean_html = str(html_body or "").strip()
    if clean_html:
        # Replace the default signature inserted by Outlook during Display().
        mail.HTMLBody = clean_html
        return
    clean_body = str(body or "").strip()
    if not clean_body:
        return
    try:
        document = mail.GetInspector.WordEditor
        if document is not None:
            document.Range(0, 0).InsertBefore(f"{_word_text(clean_body)}\r\r")
            return
    except Exception:
        pass
    try:
        existing = str(getattr(mail, "Body", "") or "")
        mail.Body = f"{clean_body}\n\n{existing}".rstrip()
    except Exception:
        mail.Body = clean_body


def _apply_body_around_signature(mail: Any, body_before: str, body_after: str) -> None:
    """Keep Outlook's formatted account signature between reply and quoted note."""
    try:
        document = mail.GetInspector.WordEditor
        if document is None:
            raise AttributeError("WordEditor fehlt")
        # WordEditor edits the displayed message without replacing its HTMLBody.
        # Outlook has already inserted the selected account's default signature.
        document.Content.InsertAfter(f"\r\r{_word_text(body_after)}")
        document.Range(0, 0).InsertBefore(f"{_word_text(body_before)}\r\r")
    except Exception as exc:
        raise OutlookComposeError(
            "Die Outlook-Signatur konnte nicht formatiert übernommen werden. "
            "Bitte den Entwurf in Outlook prüfen."
        ) from exc


def _word_text(value: str) -> str:
    return str(value or "").strip().replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r")


def _apply_attachments(mail: Any, attachments: list[str]) -> None:
    for raw_path in attachments:
        path = Path(str(raw_path or "").strip()).expanduser()
        if not path.is_file():
            raise OutlookComposeError(f"Anhang nicht gefunden: {path}")
        mail.Attachments.Add(str(path.resolve()))


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        operation = str(payload.get("operation") or "compose").strip().lower()
        active_only = bool(payload.get("active_only"))
        wait_seconds = float(payload.get("wait_seconds") or 30)
        if operation == "find":
            result = _find_outlook_delivery(
                subject=str(payload.get("subject") or ""),
                sender=str(payload.get("sender") or ""),
                active_only=active_only,
                wait_seconds=wait_seconds,
                licensed_files=[str(name) for name in (payload.get("licensed_files") or [])],
            )
            print(json.dumps({"ok": True, **result}))
            return 0
        if operation == "reopen":
            reopen_outlook_mail(
                entry_id=str(payload.get("entry_id") or ""),
                store_id=str(payload.get("store_id") or ""),
                active_only=active_only,
                wait_seconds=wait_seconds,
            )
            print(json.dumps({"ok": True}))
            return 0
        result = compose_outlook_mail(
            to_email=str(payload.get("to") or ""),
            subject=str(payload.get("subject") or ""),
            sender_smtp=str(payload.get("sender") or ""),
            body=str(payload.get("body") or ""),
            body_after_signature=str(payload.get("body_after_signature") or ""),
            html_body=str(payload.get("html_body") or ""),
            attachments=[
                str(item)
                for item in (payload.get("attachments") or [])
                if str(item or "").strip()
            ],
            wait_for_startup=bool(payload.get("wait_for_startup") or payload.get("attach_only")),
            active_only=active_only,
            wait_seconds=wait_seconds,
            display_after_save=bool(payload.get("display_after_save")),
            save_only=bool(payload.get("save_only")),
        )
        print(json.dumps({"ok": True, **result}))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc), "type": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
