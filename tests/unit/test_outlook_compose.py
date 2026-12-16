from __future__ import annotations

import types
import sys
from pathlib import Path

import pytest

from xw_office.services.mailing import outlook_compose


def test_open_classic_outlook_draft_uses_interactive_classic_cli(
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    executable = tmp_path / "OUTLOOK.EXE"
    executable.write_bytes(b"test executable")
    calls: list[dict[str, object]] = []
    helper_calls: list[dict[str, object]] = []

    def fake_popen(command: list[str], **kwargs: object) -> object:
        calls.append({"command": command, **kwargs})
        return types.SimpleNamespace(pid=4711)

    def fake_run(command: list[str], **kwargs: object) -> object:
        call = {"command": command, **kwargs}
        helper_calls.append(call)
        if '"active_only": true' in str(kwargs.get("input")):
            return types.SimpleNamespace(
                returncode=1,
                stdout='{"ok": false, "type": "_OutlookNotRunningError", "error": "not running"}',
                stderr="",
            )
        return types.SimpleNamespace(
            returncode=0,
            stdout='{"ok": true, "sender": "office@xeisworks.at", "entry_id": "draft-1"}',
            stderr="",
        )

    monkeypatch.setattr(outlook_compose.subprocess, "Popen", fake_popen)  # type: ignore[attr-defined]
    monkeypatch.setattr(outlook_compose.subprocess, "run", fake_run)  # type: ignore[attr-defined]

    result = outlook_compose.open_classic_outlook_draft(
        to_email="kunde@example.test",
        subject="Wix-Order-Nr. 20844 | sevDesk-Rechnungsnr. RE-DRAFT",
        sender_smtp="office@xeisworks.at",
        outlook_executable=executable,
    )

    assert result["pid"] == "4711"
    assert result["sender"] == "office@xeisworks.at"
    command = calls[0]["command"]
    assert command == [str(executable), "/recycle"]
    assert calls[0]["stdin"] is outlook_compose.subprocess.DEVNULL
    assert "creationflags" not in calls[0]
    assert len(helper_calls) == 2
    assert '"active_only": true' in str(helper_calls[0]["input"])
    assert '"operation": "compose"' in str(helper_calls[1]["input"])
    assert '"wait_for_startup": true' in str(helper_calls[1]["input"])
    assert helper_calls[1]["timeout"] > outlook_compose._OUTLOOK_STARTUP_TIMEOUT
    assert '"sender": "office@xeisworks.at"' in str(helper_calls[1]["input"])


def test_open_classic_outlook_draft_uses_an_already_running_instance_without_relaunch(
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    executable = tmp_path / "OUTLOOK.EXE"
    executable.write_bytes(b"test executable")
    helper_calls: list[dict[str, object]] = []

    def unexpected_popen(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("An existing Outlook instance must be reused")

    def fake_run(command: list[str], **kwargs: object) -> object:
        helper_calls.append({"command": command, **kwargs})
        return types.SimpleNamespace(
            returncode=0,
            stdout='{"ok": true, "sender": "office@xeisworks.at", "entry_id": "draft-1"}',
            stderr="",
        )

    monkeypatch.setattr(outlook_compose.subprocess, "Popen", unexpected_popen)  # type: ignore[attr-defined]
    monkeypatch.setattr(outlook_compose.subprocess, "run", fake_run)  # type: ignore[attr-defined]

    result = outlook_compose.open_classic_outlook_draft(
        to_email="kunde@example.test",
        subject="Antwort",
        sender_smtp="office@xeisworks.at",
        outlook_executable=executable,
    )

    assert result["pid"] == "existing"
    assert result["entry_id"] == "draft-1"
    assert '"active_only": true' in str(helper_calls[0]["input"])


@pytest.mark.parametrize("stage", [b"Outlook: connecting\n", b"Outlook: connecting\nOutlook: composing\n"])
def test_outlook_probe_only_retries_if_no_draft_could_have_been_created(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stage: bytes,
) -> None:
    executable = tmp_path / "OUTLOOK.EXE"
    executable.touch()
    launches = []

    def run(command: list[str], **kwargs: object) -> object:
        if '"active_only": true' in str(kwargs["input"]):
            raise outlook_compose.subprocess.TimeoutExpired(command, 120, stderr=stage)
        return types.SimpleNamespace(returncode=0, stdout='{"ok":true,"entry_id":"draft-1"}', stderr="")

    monkeypatch.setattr(outlook_compose.subprocess, "run", run)
    monkeypatch.setattr(outlook_compose.subprocess, "Popen", lambda args, **_: launches.append(args) or types.SimpleNamespace(pid=1))

    def open_draft() -> dict[str, str]:
        return outlook_compose.open_classic_outlook_draft(
            to_email="kunde@example.test", subject="Test", sender_smtp="office@example.test",
            outlook_executable=executable, save_only=True,
        )

    if b"composing" in stage:
        with pytest.raises(outlook_compose.OutlookDraftUncertainError):
            open_draft()
        assert launches == []
    else:
        assert open_draft()["entry_id"] == "draft-1"
        assert launches == [[str(executable), "/recycle"]]


def test_open_classic_outlook_draft_passes_reply_and_attachment(monkeypatch: object, tmp_path: Path) -> None:
    executable = tmp_path / "OUTLOOK.EXE"
    executable.write_bytes(b"test")
    payloads: list[str] = []
    monkeypatch.setattr(outlook_compose.subprocess, "Popen", lambda *_a, **_k: types.SimpleNamespace(pid=1))  # type: ignore[attr-defined]

    def fake_run(_command: object, **kwargs: object) -> object:
        payloads.append(str(kwargs["input"]))
        return types.SimpleNamespace(returncode=0, stdout='{"ok": true}', stderr="")

    monkeypatch.setattr(outlook_compose.subprocess, "run", fake_run)  # type: ignore[attr-defined]
    outlook_compose.open_classic_outlook_draft(
        to_email="kunde@example.test", subject="Antwort", sender_smtp="office@example.test",
        body="Antwort", body_after_signature="Ursprüngliche Käufernotiz",
        attachments=["C:/test/lieferschein.pdf"],
        outlook_executable=executable,
    )
    import json
    data = json.loads(payloads[0])
    assert data["body"] == "Antwort"
    assert data["body_after_signature"] == "Ursprüngliche Käufernotiz"
    assert data["attachments"] == ["C:/test/lieferschein.pdf"]


def _ready_outlook() -> types.SimpleNamespace:
    return types.SimpleNamespace(Session=types.SimpleNamespace(Accounts=types.SimpleNamespace(Count=1)))


def _fake_startup_clock(monkeypatch: object) -> None:
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(outlook_compose.time, "monotonic", lambda: now[0])  # type: ignore[attr-defined]
    monkeypatch.setattr(outlook_compose.time, "sleep", sleep)  # type: ignore[attr-defined]


def test_wait_for_running_outlook_uses_existing_ready_instance() -> None:
    outlook = _ready_outlook()

    def unexpected_dispatch(_name: str) -> object:
        raise AssertionError("Ready Outlook must not need COM activation")

    win32 = types.SimpleNamespace(GetActiveObject=lambda _name: outlook, Dispatch=unexpected_dispatch)

    assert outlook_compose._wait_for_running_outlook(win32, wait_seconds=1) is outlook  # noqa: SLF001


def test_compose_uses_only_the_existing_outlook_instance_when_requested(monkeypatch: object) -> None:
    account = types.SimpleNamespace(SmtpAddress="office@example.test")
    outlook = types.SimpleNamespace(Session=types.SimpleNamespace(Accounts=[account]))
    calls: list[str] = []
    inspector = types.SimpleNamespace(WindowState=1, Activate=lambda: None)
    mail = types.SimpleNamespace(
        Display=lambda _modal: None,
        Save=lambda: None,
        GetInspector=inspector,
        EntryID="draft-1",
        Parent=types.SimpleNamespace(StoreID="store-1"),
    )

    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda: None  # type: ignore[attr-defined]
    pythoncom.CoUninitialize = lambda: None  # type: ignore[attr-defined]
    win32_client = types.ModuleType("win32com.client")
    win32_client.GetActiveObject = lambda _name: (calls.append("active") or outlook)  # type: ignore[attr-defined]
    win32_client.Dispatch = lambda _name: (calls.append("dispatch") or outlook)  # type: ignore[attr-defined]
    win32 = types.ModuleType("win32com")
    win32.client = win32_client  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pythoncom", pythoncom)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "win32com", win32)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "win32com.client", win32_client)  # type: ignore[attr-defined]

    monkeypatch.setattr(outlook_compose, "_create_mail_item", lambda *_args: mail)  # type: ignore[attr-defined]
    monkeypatch.setattr(outlook_compose, "_apply_sender", lambda *_args: None)  # type: ignore[attr-defined]
    monkeypatch.setattr(outlook_compose, "_apply_body", lambda *_args, **_kwargs: None)  # type: ignore[attr-defined]

    result = outlook_compose.compose_outlook_mail(
        to_email="kunde@example.test",
        subject="Antwort",
        sender_smtp="office@example.test",
        active_only=True,
    )

    assert calls == ["active"]
    assert result == {"entry_id": "draft-1", "store_id": "store-1"}


def test_wait_for_running_outlook_falls_back_when_active_object_is_unregistered(monkeypatch: object) -> None:
    _fake_startup_clock(monkeypatch)
    outlook = _ready_outlook()
    dispatch_times: list[float] = []

    def unavailable(_name: str) -> object:
        raise OSError("Outlook is not registered in the ROT")

    def dispatch(_name: str) -> object:
        dispatch_times.append(outlook_compose.time.monotonic())
        return outlook

    win32 = types.SimpleNamespace(GetActiveObject=unavailable, Dispatch=dispatch)
    assert outlook_compose._wait_for_running_outlook(win32, wait_seconds=10) is outlook  # noqa: SLF001
    assert len(dispatch_times) == 1
    assert dispatch_times[0] >= outlook_compose._OUTLOOK_ATTACH_GRACE


def test_wait_for_running_outlook_retries_until_profile_is_ready(monkeypatch: object) -> None:
    _fake_startup_clock(monkeypatch)
    outlook = _ready_outlook()
    not_ready = types.SimpleNamespace(Session=types.SimpleNamespace(Accounts=types.SimpleNamespace(Count=0)))
    attempts = iter([not_ready, not_ready, outlook])
    win32 = types.SimpleNamespace(GetActiveObject=lambda _name: next(attempts))

    assert outlook_compose._wait_for_running_outlook(win32, wait_seconds=10) is outlook  # noqa: SLF001


def test_wait_for_running_outlook_retries_dispatch_during_cold_start(monkeypatch: object) -> None:
    _fake_startup_clock(monkeypatch)
    outlook = _ready_outlook()
    attempts = 0

    def unavailable(_name: str) -> object:
        raise OSError("Not registered yet")

    def dispatch(_name: str) -> object:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("Outlook is still starting")
        return outlook

    win32 = types.SimpleNamespace(GetActiveObject=unavailable, Dispatch=dispatch)
    assert outlook_compose._wait_for_running_outlook(win32, wait_seconds=10) is outlook  # noqa: SLF001
    assert attempts == 2


def test_wait_for_running_outlook_has_a_bounded_timeout(monkeypatch: object) -> None:
    _fake_startup_clock(monkeypatch)

    def unavailable(_name: str) -> object:
        raise OSError("Not ready")

    win32 = types.SimpleNamespace(GetActiveObject=unavailable, Dispatch=unavailable)
    with pytest.raises(outlook_compose.OutlookComposeError, match="Mailprofil ist noch nicht bereit"):
        outlook_compose._wait_for_running_outlook(win32, wait_seconds=1)  # noqa: SLF001


@pytest.mark.parametrize("active_object_available", [True, False])
@pytest.mark.parametrize("mode", ["display_first", "save_first", "save_only"])
def test_connected_com_draft_sets_requested_sender_before_and_after_display(
    monkeypatch: object,
    active_object_available: bool,
    mode: str,
    tmp_path: Path,
) -> None:
    events: list[str] = []
    account = types.SimpleNamespace(
        SmtpAddress="office@xeisworks.at",
        DisplayName="XeisWorks Office",
        UserName="office@xeisworks.at",
    )
    inspector = types.SimpleNamespace(WindowState=1, Activate=lambda: events.append("activate"))

    class _Mail:
        EntryID = "draft-1"
        Parent = types.SimpleNamespace(StoreID="store-1")
        GetInspector = inspector
        Attachments = types.SimpleNamespace(Add=lambda _path: events.append("attachment"))

        def __setattr__(self, name: str, value: object) -> None:
            if name == "SendUsingAccount":
                events.append("sender")
            object.__setattr__(self, name, value)

        def Display(self, _modal: bool) -> None:  # noqa: N802
            events.append("display")

        def Save(self) -> None:  # noqa: N802
            events.append("save")

    mail = _Mail()
    items = types.SimpleNamespace(Add=lambda _message_class: mail)
    account.DeliveryStore = types.SimpleNamespace(
        GetDefaultFolder=lambda _folder_id: types.SimpleNamespace(Items=items)
    )
    accounts = types.SimpleNamespace(Count=1, Item=lambda _index: account)
    outlook = types.SimpleNamespace(Session=types.SimpleNamespace(Accounts=accounts))

    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda: None  # type: ignore[attr-defined]
    pythoncom.CoUninitialize = lambda: None  # type: ignore[attr-defined]
    win32_client = types.ModuleType("win32com.client")

    def get_active_object(_name: str) -> object:
        if not active_object_available:
            raise OSError("Not registered in the ROT")
        return outlook

    _fake_startup_clock(monkeypatch)
    win32_client.GetActiveObject = get_active_object  # type: ignore[attr-defined]
    win32_client.Dispatch = lambda _name: outlook  # type: ignore[attr-defined]
    win32 = types.ModuleType("win32com")
    win32.client = win32_client  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pythoncom", pythoncom)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "win32com", win32)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "win32com.client", win32_client)  # type: ignore[attr-defined]

    pdf = tmp_path / "synthetic.pdf"
    pdf.write_bytes(b"%PDF-test")
    result = outlook_compose.compose_outlook_mail(
        to_email="kunde@example.test",
        subject="Kundenmail",
        sender_smtp="office@xeisworks.at",
        wait_for_startup=True,
        wait_seconds=1,
        html_body="<p>Test</p>" if mode != "display_first" else "",
        attachments=[str(pdf)] if mode != "display_first" else [],
        display_after_save=mode == "save_first",
        save_only=mode == "save_only",
    )

    assert result == {"entry_id": "draft-1", "store_id": "store-1"}
    assert mail.SendUsingAccount is account
    if mode == "save_only":
        assert events == ["sender", "attachment", "save"]
        assert inspector.WindowState == 1
    elif mode == "save_first":
        assert events == ["sender", "attachment", "save", "display", "sender", "save", "activate"]
    else:
        assert events == ["sender", "display", "sender", "save", "activate"]
    if mode != "save_only":
        assert inspector.WindowState == 2


def test_create_mail_item_prefers_target_account_drafts_folder() -> None:
    created = object()

    class _Items:
        def Add(self, message_class: str) -> object:  # noqa: N802
            assert message_class == "IPM.Note"
            return created

    class _Store:
        def GetDefaultFolder(self, folder_id: int) -> object:  # noqa: N802
            assert folder_id == 16
            return types.SimpleNamespace(Items=_Items())

    account = types.SimpleNamespace(DeliveryStore=_Store())
    outlook = types.SimpleNamespace(CreateItem=lambda _kind: object())

    assert outlook_compose._create_mail_item(outlook, account) is created  # noqa: SLF001


def test_create_mail_item_falls_back_to_default_create_item() -> None:
    fallback = object()
    account = types.SimpleNamespace(DeliveryStore=None)
    outlook = types.SimpleNamespace(CreateItem=lambda kind: fallback if kind == 0 else object())

    assert outlook_compose._create_mail_item(outlook, account) is fallback  # noqa: SLF001


def test_apply_html_body_replaces_outlook_signature() -> None:
    mail = types.SimpleNamespace(
        Body="Old plain signature",
        HTMLBody='<a href="mailto:office@xeisworks.at">old signature</a>',
    )

    outlook_compose._apply_body(mail, "Plain fallback", html_body="<p>Complete custom mail</p>")

    assert mail.HTMLBody == "<p>Complete custom mail</p>"
    assert "mailto:" not in mail.HTMLBody


def test_reply_uses_word_editor_and_keeps_formatted_signature() -> None:
    class _Document:
        def __init__(self) -> None:
            self.text = "XeisWorks Signatur"
            self.Content = types.SimpleNamespace(InsertAfter=self._append)

        def _append(self, value: str) -> None:
            self.text += value

        def Range(self, start: int, end: int) -> object:  # noqa: N802
            assert (start, end) == (0, 0)
            return types.SimpleNamespace(InsertBefore=self._prepend)

        def _prepend(self, value: str) -> None:
            self.text = value + self.text

    document = _Document()
    signature_html = '<p><b>XeisWorks</b><img src="cid:logo"></p>'
    mail = types.SimpleNamespace(
        Body="XeisWorks Signatur", HTMLBody=signature_html,
        GetInspector=types.SimpleNamespace(WordEditor=document),
    )

    outlook_compose._apply_body_around_signature(  # noqa: SLF001
        mail, "Guten Tag,\n\n[Antwort hier eingeben]", "--- Ursprüngliche Käufernotiz ---\n> Bitte prüfen"
    )

    assert document.text == (
        "Guten Tag,\r\r[Antwort hier eingeben]\r\r"
        "XeisWorks Signatur\r\r"
        "--- Ursprüngliche Käufernotiz ---\r> Bitte prüfen"
    )
    assert mail.HTMLBody == signature_html
    assert mail.Body == "XeisWorks Signatur"


def test_plain_draft_preserves_outlook_signature_with_word_editor() -> None:
    inserted: list[str] = []
    document = types.SimpleNamespace(
        Range=lambda _start, _end: types.SimpleNamespace(InsertBefore=inserted.append)
    )
    mail = types.SimpleNamespace(
        Body="Signatur", HTMLBody="<b>Signatur</b>",
        GetInspector=types.SimpleNamespace(WordEditor=document),
    )

    outlook_compose._apply_body(mail, "Guten Tag")  # noqa: SLF001

    assert inserted == ["Guten Tag\r\r"]
    assert mail.HTMLBody == "<b>Signatur</b>"
    assert mail.Body == "Signatur"
