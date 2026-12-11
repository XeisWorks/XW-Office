"""Isolated Outlook desktop mail composer.

Run this module in a subprocess. Outlook COM can block while Outlook starts,
loads profiles, or opens an inspector; isolating it keeps the PySide UI thread
responsive and lets callers enforce a timeout.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


_OL_MAIL_ITEM = 0
_OL_FOLDER_DRAFTS = 16
_DISPID_SEND_USING_ACCOUNT = 64209
_OUTLOOK_STARTUP_TIMEOUT = 90
_OUTLOOK_ATTACH_GRACE = 3
_OUTLOOK_HELPER_TIMEOUT = _OUTLOOK_STARTUP_TIMEOUT + 30


class OutlookComposeError(RuntimeError):
    """Raised when Outlook cannot prepare the requested draft."""


class OutlookDraftNotCreatedError(OutlookComposeError):
    """A pre-compose failure, where it is safe to retry."""


class _OutlookNotRunningError(OutlookComposeError):
    """Raised by the attach-only probe when Classic is not registered in the ROT."""


def open_classic_outlook_draft(
    *,
    to_email: str,
    subject: str,
    sender_smtp: str,
    body: str = "",
    body_after_signature: str = "",
    attachments: list[str] | None = None,
    outlook_executable: str | Path | None = None,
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

    executable = (
        Path(outlook_executable).expanduser()
        if outlook_executable is not None
        else _find_classic_outlook_executable()
    )
    if not executable.is_file():
        raise OutlookComposeError(f"Outlook Classic nicht gefunden: {executable}")

    clean_subject = str(subject or "").strip()

    existing_result = _compose_in_running_outlook_helper(
        to_email=recipient,
        subject=clean_subject,
        sender_smtp=sender,
        body=body,
        body_after_signature=body_after_signature,
        attachments=attachments,
        active_only=True,
    )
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
        raise OutlookComposeError(f"Outlook Classic konnte nicht gestartet werden: {exc}") from exc

    result = {"pid": str(process.pid), "executable": str(executable)}
    compose_result = _compose_in_running_outlook_helper(
        to_email=recipient,
        subject=clean_subject,
        sender_smtp=sender,
        body=body,
        body_after_signature=body_after_signature,
        attachments=attachments,
    )
    if compose_result is None:
        raise OutlookComposeError("Outlook-Entwurf konnte nicht erstellt werden.")
    return {**result, **compose_result}


def _compose_in_running_outlook_helper(
    *,
    to_email: str,
    subject: str,
    sender_smtp: str,
    body: str = "",
    body_after_signature: str = "",
    attachments: list[str] | None = None,
    active_only: bool = False,
) -> dict[str, str] | None:
    payload = json.dumps(
        {
            "operation": "compose",
            "to": to_email,
            "subject": subject,
            "sender": sender_smtp,
            "body": body,
            "body_after_signature": body_after_signature,
            "attachments": attachments or [],
            "wait_for_startup": True,
            "wait_seconds": _OUTLOOK_STARTUP_TIMEOUT,
            "active_only": active_only,
        },
        ensure_ascii=False,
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
        raise OutlookComposeError(
            "Outlook Classic reagiert nicht innerhalb des Zeitlimits. Bitte offene Anmelde- oder "
            "Profildialoge in Outlook prüfen und vor einem erneuten Versuch kontrollieren, "
            "ob der Entwurf bereits geöffnet wurde."
        ) from exc

    try:
        decoded = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        decoded = {}
    if completed.returncode != 0 or not decoded.get("ok"):
        if decoded.get("type") == "_OutlookNotRunningError" and active_only:
            return None
        error = str(decoded.get("error") or completed.stderr or completed.stdout or "").strip()
        raise OutlookComposeError(error or f"Outlook-Entwurf konnte nicht erstellt werden: {sender_smtp}")
    return {
        "sender": str(decoded.get("sender") or sender_smtp).strip(),
        "entry_id": str(decoded.get("entry_id") or "").strip(),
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
        if active_only:
            try:
                outlook = win32.GetActiveObject("Outlook.Application")
            except Exception as exc:
                raise _OutlookNotRunningError("Keine laufende Outlook-Classic-Instanz erreichbar.") from exc
        elif wait_for_startup:
            try:
                outlook = _wait_for_running_outlook(win32, wait_seconds=wait_seconds)
            except OutlookComposeError as exc:
                raise OutlookDraftNotCreatedError(str(exc)) from exc
        else:
            outlook = win32.Dispatch("Outlook.Application")
        account = _find_account(outlook.Session.Accounts, sender)
        if account is None:
            raise OutlookDraftNotCreatedError(f"Outlook-Konto nicht gefunden: {sender}")

        mail = _create_mail_item(outlook, account)
        mail.To = recipient
        mail.Subject = str(subject or "").strip()
        _apply_sender(mail, account)
        if not display_after_save:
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
        if display_after_save:
            # Explicit HTML body includes the complete XeisWorks signature.
            # The operator must never see a sendable window until ALL
            # attachments and the body have been saved.
            mail.Display(False)
            _apply_sender(mail, account)
            if callable(save):
                save()
        inspector = mail.GetInspector
        try:
            inspector.WindowState = 2  # olNormalWindow
        except Exception:
            pass
        activate = getattr(inspector, "Activate", None)
        if callable(activate):
            activate()
        return {
            "entry_id": str(getattr(mail, "EntryID", "") or "").strip(),
            "store_id": str(getattr(getattr(mail, "Parent", None), "StoreID", "") or "").strip(),
        }
    finally:
        pythoncom.CoUninitialize()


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


def reopen_outlook_mail(*, entry_id: str, store_id: str = "") -> None:
    """Open a previously saved draft by its stable Outlook identifiers."""
    wanted_entry = str(entry_id or "").strip()
    if not wanted_entry:
        raise OutlookComposeError("Outlook-Entwurf-ID fehlt")
    import pythoncom
    import win32com.client as win32

    pythoncom.CoInitialize()
    try:
        outlook = win32.Dispatch("Outlook.Application")
        item = outlook.Session.GetItemFromID(wanted_entry, str(store_id or "").strip() or None)
        item.Display(False)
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
        if operation == "reopen":
            reopen_outlook_mail(
                entry_id=str(payload.get("entry_id") or ""),
                store_id=str(payload.get("store_id") or ""),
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
            active_only=bool(payload.get("active_only")),
            wait_seconds=float(payload.get("wait_seconds") or 30),
            display_after_save=bool(payload.get("display_after_save")),
        )
        print(json.dumps({"ok": True, **result}))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc), "type": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
