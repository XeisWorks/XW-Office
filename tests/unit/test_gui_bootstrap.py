"""Desktop lifecycle regression tests; no production DB, network or repo mutation."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import xw_desktop_lifecycle as lifecycle  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(lifecycle, "legacy_processes", lambda *_: [])
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (tmp_path / ".venv" / "Scripts").mkdir(parents=True)
    (tmp_path / ".venv" / "Scripts" / "python.exe").touch()
    monkeypatch.setattr(lifecycle, "current_commit", lambda _: "abc")
    return tmp_path


def test_lock_prevents_second_start_and_manual_update(repo):
    with lifecycle.session_lock(repo, "office"):
        with pytest.raises(lifecycle.BusyError):
            with lifecycle.session_lock(repo, "office"):
                pytest.fail("second instance entered")
        assert lifecycle.manual_update(repo, excluded=set(), check_only=True) == lifecycle.BUSY
    assert lifecycle.manual_update(repo, excluded=set(), check_only=True) == 0


def test_print_center_can_coexist_but_blocks_updates(repo, monkeypatch):
    monkeypatch.setattr(lifecycle, "ready", lambda _: True)
    monkeypatch.setattr(lifecycle, "update_target", lambda _: "new")
    with lifecycle.session_lock(repo, "print-center"), lifecycle.session_lock(repo, "office"):
        assert lifecycle.ensure_start_ready(
            repo, "office", lambda: pytest.fail("must not offer update")
        ) == 0
        assert lifecycle.manual_update(repo, excluded=set(), check_only=True) == lifecycle.BUSY


def test_legacy_process_detection_scopes_to_repo_and_excludes_venv_pair(repo, monkeypatch):
    monkeypatch.undo()
    if sys.platform != "win32":
        pytest.skip("Windows process matching")
    script = repo / "scripts" / "xw_office_gui.pyw"
    print_script = repo / "scripts" / "xw_print_center_gui.pyw"
    rows = [
        {"ProcessId": 1, "CommandLine": f'pythonw "{script}"'},
        {"ProcessId": 2, "CommandLine": f'pythonw "{script}"'},
        {"ProcessId": 3, "CommandLine": f'pythonw "{script}"'},
        {"ProcessId": 4, "CommandLine": f'pythonw "{print_script}"'},
        {"ProcessId": 7, "CommandLine": f'pythonw "{script}" --managed'},
        {"ProcessId": 5, "CommandLine": r'pythonw C:\other\scripts\xw_office_gui.pyw'},
        {"ProcessId": 6, "CommandLine": f'python "{repo}\\.venv\\Scripts\\python.exe" -m xw_office'},
    ]
    monkeypatch.setattr(lifecycle, "run", lambda *_a, **_kw: SimpleNamespace(
        returncode=0, stdout=json.dumps(rows),
    ))
    assert lifecycle.legacy_processes(repo, {"office"}, {1, 2}) == [3, 6]
    assert lifecycle.legacy_processes(repo, {"print-center"}, set()) == [4]


def test_offline_current_verified_version_starts(repo, monkeypatch):
    def offline(_):
        raise subprocess.TimeoutExpired("git", 12)
    monkeypatch.setattr(lifecycle, "update_target", offline)
    monkeypatch.setattr(lifecycle, "ready", lambda _: True)
    assert lifecycle.ensure_start_ready(
        repo, "office", lambda: pytest.fail("offline prompt")
    ) == 0


def test_pip_failure_retried_even_if_git_current(repo, monkeypatch):
    calls = []
    def run(_root, command, **_kw):
        calls.append(command)
        return SimpleNamespace(returncode=1 if len(calls) == 1 else 0)
    monkeypatch.setattr(lifecycle, "run", run)
    assert not lifecycle.prepare(repo)
    assert not lifecycle.ready(repo)
    assert lifecycle.prepare(repo)
    assert lifecycle.ready(repo)
    assert len(calls) == 4
    assert "pip" in calls[0] and "pip" in calls[1]


def test_smoke_failure_does_not_mark_ready(repo, monkeypatch):
    monkeypatch.setattr(lifecycle, "run", lambda _root, cmd, **_kw: SimpleNamespace(
        returncode=0 if "pip" in cmd else 1
    ))
    assert not lifecycle.prepare(repo)
    assert not lifecycle.ready(repo)
    assert not lifecycle.dependencies_ready(repo)


def test_commit_change_forces_smoke_even_without_dependency_change(repo, monkeypatch):
    calls = []
    monkeypatch.setattr(lifecycle, "run", lambda _root, cmd, **_kw: (
        calls.append(cmd) or SimpleNamespace(returncode=0)
    ))
    assert lifecycle.prepare(repo)
    monkeypatch.setattr(lifecycle, "current_commit", lambda _: "def")
    assert not lifecycle.ready(repo)
    assert lifecycle.prepare(repo)
    assert len(calls) == 4
    assert "pip" not in calls[-1]


def test_dependency_change_reinstalls(repo, monkeypatch):
    monkeypatch.setattr(lifecycle, "run", lambda *_a, **_kw: SimpleNamespace(returncode=0))
    assert lifecycle.prepare(repo)
    (repo / "pyproject.toml").write_text("[project]\nname='changed'", encoding="utf-8")
    assert not lifecycle.ready(repo)
