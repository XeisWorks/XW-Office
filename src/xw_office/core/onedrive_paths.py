"""Resolve account-relative OneDrive settings without using another PC's profile."""
from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath


def _registered_roots() -> list[tuple[str, Path]]:
    """Windows may have multiple business accounts, not just OneDriveCommercial."""
    if os.name != "nt":
        return []
    import winreg

    roots: list[tuple[str, Path]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\OneDrive\Accounts") as accounts:
            for index in range(winreg.QueryInfoKey(accounts)[0]):
                name = winreg.EnumKey(accounts, index)
                try:
                    with winreg.OpenKey(accounts, name) as key:
                        folder = Path(winreg.QueryValueEx(key, "UserFolder")[0])
                        if name == "Personal":
                            label = "OneDrive"
                        else:
                            label = "OneDrive - " + winreg.QueryValueEx(key, "DisplayName")[0]
                        roots.append((label, folder))
                except OSError:
                    continue
    except OSError:
        pass
    return roots


def _account_roots() -> list[tuple[str, Path]]:
    roots = _registered_roots()
    for variable in ("OneDriveCommercial", "OneDriveConsumer", "OneDrive"):
        if value := os.getenv(variable):
            path = Path(value)
            if path.name.casefold().startswith("onedrive"):
                roots.append((path.name, path))
    profile = Path(os.getenv("USERPROFILE") or Path.home())
    try:
        roots.extend((p.name, p) for p in profile.glob("OneDrive*") if p.is_dir())
    except OSError:
        pass
    return roots


def _relative_to_root(value: str) -> tuple[str, tuple[str, ...]] | None:
    path = PureWindowsPath(value)
    for account, root in _account_roots():
        try:
            relative = path.relative_to(PureWindowsPath(root))
        except ValueError:
            continue
        return account, relative.parts
    # Legacy absolute settings and account-relative settings share this format.
    for index, part in enumerate(path.parts):
        label = part.casefold()
        personal_root = label == "onedrive" and (
            (not path.anchor and index == 0)
            or (index == 3 and path.parts[1].casefold() == "users")
        )
        if personal_root or label.startswith("onedrive - "):
            return part, path.parts[index + 1:]
    return None


def portable_onedrive_path(value: str) -> str | None:
    """Store the account name and relative path, never the machine-specific root."""
    relative = _relative_to_root(value)
    if relative is None:
        return None
    account, parts = relative
    return str(PureWindowsPath(account, *parts))


def resolve_account_path(value: str) -> str:
    """Map a saved OneDrive path to this PC, even for a not-yet-created folder.

    Never fall back to a different account or create a tree in a foreign profile.
    Ordinary local paths remain local; stale foreign Windows profile paths fail.
    """
    raw = os.path.expandvars(os.path.expanduser(value.strip()))
    if not raw:
        raise ValueError("Bitte einen Pfad auswählen.")
    relative = _relative_to_root(raw)
    if relative is not None:
        account, parts = relative
        if ".." in parts:
            raise ValueError("OneDrive-Pfade dürfen kein '..' enthalten.")
        for label, root in _account_roots():
            if label.casefold() == account.casefold() and root.is_dir():
                return str(root.joinpath(*parts))
        raise ValueError(
            f"Das OneDrive-Konto „{account}“ ist auf diesem PC nicht verfügbar. "
            "Bitte OneDrive synchronisieren oder einen lokalen Pfad auswählen."
        )

    windows = PureWindowsPath(raw)
    if len(windows.parts) >= 3 and windows.parts[1].casefold() == "users":
        profile = PureWindowsPath(os.getenv("USERPROFILE") or Path.home())
        if not windows.is_relative_to(profile):
            raise ValueError(f"Der Pfad gehört zu einem anderen Windows-Profil: {raw}")
    path = Path(raw)
    if not path.is_absolute():
        raise ValueError(f"Bitte einen absoluten lokalen Pfad auswählen: {raw}")
    return str(path)
