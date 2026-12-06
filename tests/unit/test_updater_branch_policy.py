"""Real Git tests for the single desktop updater, using a local temporary remote."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import xw_desktop_lifecycle as lifecycle  # noqa: E402


def git(root, *args):
    result = subprocess.run(["git", "-C", str(root), *args],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture
def repos(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-b", "main")
    git(origin, "config", "user.name", "Test")
    git(origin, "config", "user.email", "test@example.invalid")
    (origin / "app.txt").write_text("old")
    (origin / ".gitignore").write_text("state/\nlogs/\n")
    git(origin, "add", ".")
    git(origin, "commit", "-m", "old")
    local = tmp_path / "local"
    git(tmp_path, "clone", str(origin), str(local))
    git(local, "config", "user.name", "Test")
    git(local, "config", "user.email", "test@example.invalid")
    return origin, local


def remote_commit(origin):
    # An empty commit must still be recognized as a different version.
    git(origin, "commit", "--allow-empty", "-m", "new")
    return git(origin, "rev-parse", "HEAD")


def test_fast_forward_updates_even_if_trees_identical(repos, monkeypatch):
    origin, local = repos
    target = remote_commit(origin)
    assert lifecycle.update_target(local) == target
    monkeypatch.setattr(lifecycle, "prepare", lambda *_a, **_kw: True)
    assert lifecycle.apply_update(local, target)
    assert git(local, "rev-parse", "HEAD") == target
    assert lifecycle.update_target(local) is None


def test_dirty_tree_is_never_updated(repos):
    origin, local = repos
    remote_commit(origin)
    (local / "app.txt").write_text("local change")
    with pytest.raises(RuntimeError, match="Git-Pruefung status"):
        lifecycle.update_target(local)
    assert (local / "app.txt").read_text() == "local change"


def test_non_main_and_ahead_are_refused(repos):
    origin, local = repos
    git(local, "switch", "-c", "agent/test")
    with pytest.raises(RuntimeError, match="Git-Pruefung rev-parse"):
        lifecycle.update_target(local)
    git(local, "switch", "main")
    git(local, "commit", "--allow-empty", "-m", "local ahead")
    with pytest.raises(RuntimeError, match="voraus"):
        lifecycle.update_target(local)
    remote_commit(origin)
    with pytest.raises(RuntimeError, match="abgezweigt"):
        lifecycle.update_target(local)


def test_dirty_after_prompt_is_refused(repos):
    origin, local = repos
    target = remote_commit(origin)
    assert lifecycle.update_target(local) == target
    (local / "app.txt").write_text("changed")
    with pytest.raises(RuntimeError, match="geaendert"):
        lifecycle.apply_update(local, target)
    assert (local / "app.txt").read_text() == "changed"
