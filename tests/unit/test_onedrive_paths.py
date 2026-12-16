"""Cross-PC sample-page path regressions: account identity, not profile names."""
from pathlib import Path

import pytest

from xw_office.core import onedrive_paths


def test_legacy_desktop_maps_to_personal_account(tmp_path, monkeypatch):
    personal = tmp_path / "PersonalSync"
    business = tmp_path / "OneDrive - XeisWorks"
    personal.mkdir()
    business.mkdir()
    (business / "Desktop").mkdir()
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [
        ("OneDrive - XeisWorks", business), ("OneDrive", personal),
    ])
    stored = r"C:/Users/bernh/OneDrive/Desktop"
    assert Path(onedrive_paths.resolve_account_path(stored)) == personal / "Desktop"
    assert onedrive_paths.portable_onedrive_path(stored) == r"OneDrive\Desktop"
    assert not (personal / "Desktop").exists()


def test_shared_path_round_trip_uses_different_sync_roots(tmp_path, monkeypatch):
    pc_a = tmp_path / "PC A" / "OneDrive - XeisWorks"
    pc_b = tmp_path / "PC B" / "Custom Sync"
    pc_a.mkdir(parents=True)
    pc_b.mkdir(parents=True)
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [
        ("OneDrive - XeisWorks", pc_a),
    ])
    stored = onedrive_paths.portable_onedrive_path(str(pc_a / "02 XeisWorks" / "27 Notenbeispiele"))
    assert stored == r"OneDrive - XeisWorks\02 XeisWorks\27 Notenbeispiele"
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [
        ("OneDrive - XeisWorks", pc_b),
    ])
    assert Path(onedrive_paths.resolve_account_path(stored)) == pc_b / "02 XeisWorks" / "27 Notenbeispiele"


def test_missing_account_never_falls_back_to_other_business(tmp_path, monkeypatch):
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [
        ("OneDrive - Other", tmp_path),
    ])
    with pytest.raises(ValueError, match="nicht verfügbar"):
        onedrive_paths.resolve_account_path(r"C:\Users\bernh\OneDrive - XeisWorks\Desktop")


def test_foreign_non_onedrive_path_is_rejected(monkeypatch):
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Current")
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [])
    with pytest.raises(ValueError, match="anderen Windows-Profil"):
        onedrive_paths.resolve_account_path(r"C:\Users\Other\Desktop")


def test_unregistered_folder_named_onedrive_stays_local(tmp_path, monkeypatch):
    personal = tmp_path / "PersonalSync"
    local_folder = tmp_path / "fixture" / "onedrive"
    personal.mkdir()
    local_folder.mkdir(parents=True)
    monkeypatch.setattr(onedrive_paths, "_account_roots", lambda: [("OneDrive", personal)])
    assert onedrive_paths.portable_onedrive_path(str(local_folder)) is None
    assert Path(onedrive_paths.resolve_account_path(str(local_folder))) == local_folder
