"""Confirmed document locations, kept separate from shipping progress."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from xw_office.services.plc.documents import verify


@dataclass(frozen=True)
class Match:
    document: str
    page: int
    half: int
    parcel: int
    line_id: str
    base: int
    bonus: int
    reason: str = ""

    @property
    def location(self) -> tuple[str, int, int, str]:
        return self.document, self.page, self.half, self.line_id


def totals(entries: list[Match], ordered: dict[str, int]) -> dict[str, tuple[int, int, int]]:
    latest = {entry.location: entry for entry in entries}
    result = {}
    for line, count in ordered.items():
        matches = [entry for entry in latest.values() if entry.line_id == line]
        base = sum(entry.base for entry in matches)
        bonus = sum(entry.bonus for entry in matches)
        result[line] = base, bonus, count - base
    return result


class Review:
    def __init__(self, root: Path, invoice_id: str) -> None:
        self.directory = root / ".review" / sha256(invoice_id.encode()).hexdigest()

    def read(self) -> list[Match]:
        entries = []
        for path in sorted(self.directory.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            entries.append(Match(**data["match"]))
        return entries

    def append(self, path: Path, match: Match, ordered: dict[str, int]) -> None:
        import fitz  # type: ignore[import-untyped]

        verify(path, match.document)
        with fitz.open(path) as pdf:
            if not 1 <= match.page <= len(pdf):
                raise ValueError("Seite fehlt")
        if match.half not in (1, 2) or not 1 <= match.parcel <= 20 or match.line_id not in ordered:
            raise ValueError("Dokumentstelle oder Position ungültig")
        if min(match.base, match.bonus) < 0:
            raise ValueError("Ungültige Menge")
        self.directory.mkdir(parents=True, exist_ok=True)
        lock = self.directory / "writing"
        lock.touch(exist_ok=False)
        try:
            entries = self.read()
            if any(previous.location == match.location for previous in entries) and not match.reason.strip():
                raise ValueError("Korrektur begründen")
            if totals([*entries, match], ordered)[match.line_id][2] < 0:
                raise ValueError("Mehrfachzuordnung prüfen")
            data = {"match": asdict(match), "file": path.name, "created": datetime.now(timezone.utc).isoformat()}
            with (self.directory / f"{len(entries):08}-{uuid4()}.json").open("x", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)
        finally:
            lock.unlink()
