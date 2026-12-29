"""Content verification for archived originals."""
from hashlib import sha256
from pathlib import Path


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def verify(path: Path, expected: str) -> Path:
    if not expected or digest(path) != expected:
        raise ValueError("Original nicht verfügbar oder Prüfsumme abweichend")
    return path
