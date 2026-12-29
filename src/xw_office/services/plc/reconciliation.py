"""Confirmed document locations, kept separate from shipping progress."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from xw_office.services.plc import release_guard
from xw_office.services.plc.review_section import check_parcel, content_lines, read_section
from xw_office.repositories.shipping_ledger import Scope, ShippingLedger, fingerprint
from xw_office.models.shipping_ledger import ShippingChange
from sqlalchemy import select
from sqlalchemy.orm import Session
from typing import Any
from collections import Counter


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
    delivery: str = ""
    section: str = ""
    filename: str = ""
    recorded_at: str = ""

    @property
    def location(self) -> tuple[str, int, str]:
        # A revision can move the same parcel to another page or half.
        return self.delivery or self.document, self.parcel, self.line_id


def totals(entries: list[Match], ordered: dict[str, int]) -> dict[str, tuple[int, int, int]]:
    latest = {entry.location: entry for entry in entries}
    result = {}
    for line, count in ordered.items():
        matches = [entry for entry in latest.values() if entry.line_id == line]
        base = sum(entry.base for entry in matches)
        bonus = sum(entry.bonus for entry in matches)
        result[line] = base, bonus, count - base
    return result


def section_text(path: Path, match: Match) -> list[str]:
    lines = read_section(path, match.document, match.page, match.half)
    check_parcel(lines, match.parcel)
    return lines


def _document_section(path: Path, match: Match, ordered: dict[str, int]) -> Match:
    if not 1 <= match.parcel <= 20 or match.line_id not in ordered:
        raise ValueError("Dokumentstelle oder Position ungültig")
    if min(match.base, match.bonus) < 0:
        raise ValueError("Ungültige Menge")
    lines = section_text(path, match)
    return replace(match, section=fingerprint(content_lines(lines)), filename=path.name,
                   recorded_at=datetime.now(timezone.utc).isoformat())


class Review:
    def __init__(self, root: Path, invoice_id: str, *, ledger: ShippingLedger | None = None,
                 scope: Scope | None = None) -> None:
        self._seen: list[dict[str, object]] | None = None
        self.ledger = ledger
        self.scope = scope
        self.directory = root / ".review" / sha256(invoice_id.encode()).hexdigest()

    def read(self) -> list[Match]:
        if self.ledger and self.scope:
            self._seen = self.ledger.changes(self.scope, "match")
            return [Match(**data) for data in self._seen]  # type: ignore[arg-type]
        entries = []
        for path in sorted(self.directory.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            entries.append(Match(**data["match"]))
        return entries

    def append(self, path: Path, match: Match, ordered: dict[str, int]) -> None:
        match = _document_section(path, match, ordered)
        if self.ledger and self.scope:
            with self.ledger.transaction(release_guard.invoice_lock(self.scope)) as session:
                records = session.scalars(select(ShippingChange.payload).where(
                    ShippingChange.scope == self.scope.key, ShippingChange.kind == "match"
                ).order_by(ShippingChange.id))
                self._validate([Match(**json.loads(data)) for data in records], match, ordered)
                session.add(ShippingChange(scope=self.scope.key, kind="match", payload=json.dumps(asdict(match))))
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        lock = self.directory / "writing"
        lock.touch(exist_ok=False)
        try:
            entries = self.read()
            self._validate(entries, match, ordered)
            data = {"match": asdict(match), "file": path.name, "created": datetime.now(timezone.utc).isoformat()}
            with (self.directory / f"{len(entries):08}-{uuid4()}.json").open("x", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)
        finally:
            lock.unlink()

    @staticmethod
    def _validate(entries: list[Match], match: Match, ordered: dict[str, int]) -> None:
        if any(previous.section == match.section and previous.line_id == match.line_id
               and previous.location != match.location for previous in entries):
            raise ValueError("Gleicher Dokumentabschnitt · vorhandene Zuordnung prüfen")
        if any(previous.document == match.document and previous.parcel == match.parcel
               and previous.line_id == match.line_id
               and previous.delivery != match.delivery for previous in entries):
            raise ValueError("Dokumentstelle bereits einer Lieferung zugeordnet")
        if any(previous.location == match.location for previous in entries) and not match.reason.strip():
            raise ValueError("Korrektur begründen")
        if totals([*entries, match], ordered)[match.line_id][2] < 0:
            raise ValueError("Mehrfachzuordnung prüfen")

    def approve(self, order_id: str, selected: dict[str, int], ordered: dict[str, int], reason: str) -> str:
        if not self.ledger or not self.scope or not reason.strip() or not order_id or not selected:
            raise ValueError("Freigabe benötigt Auftrags-ID, Mengen und Begründung")
        for line, count in selected.items():
            if not 0 < count <= ordered.get(line, 0):
                raise ValueError("Freigabemenge ungültig")
        approval = fingerprint(self.scope.key, order_id, selected, reason, str(uuid4()))
        release_guard.record(self.ledger, self.scope, {
            "id": approval, "order_id": order_id, "selected": selected, "ordered": ordered, "reason": reason.strip(),
            "seen": self._seen,
        })
        return approval


def check_release(session: Session, scope: Scope, packages: list[Any],
                  history: list[tuple[str, list[dict[str, Any]]]]) -> list[tuple[str, list[dict[str, Any]]]]:
    items = [item for package in packages for item in package]
    ids = {item.get("release_id", "") for item in items}
    if ids == {""}:
        release_guard.check_automatic(session, scope)
        return history
    if len(ids) != 1 or "" in ids:
        raise ValueError("Gemischte Freigaben")
    release = ids.pop()
    if any(item.get("release_id") == release for _, rows in history for item in rows):
        raise ValueError("Freigabe bereits verwendet")
    data = session.scalars(select(ShippingChange.payload).where(
        ShippingChange.scope == scope.key, ShippingChange.kind == "release"
    ))
    approval = next((row for row in map(json.loads, data) if row["id"] == release), None)
    if not approval or any(item["order_id"] != approval["order_id"] for item in items):
        raise ValueError("Freigabe fehlt oder gehört zu einem anderen Auftrag")
    release_guard.verify(session, scope, approval, history)
    _validate_approval(items, approval)
    # A confirmed historical label without a manifest stays unknown in progress.
    # Only the explicitly approved replacement may omit it from the reservation check.
    return release_guard.known_history(history)


def _validate_approval(items: list[dict[str, Any]], approval: dict[str, Any]) -> None:
    requested: Counter[str] = Counter()
    for item in items:
        if item.get("bonus") or approval.get("ordered", {}).get(item["line_id"]) != item["ordered"]:
            raise ValueError("Freigabe gilt nur für bestätigte Basisstücke und Bestellmengen")
        requested[item["line_id"]] += item["base"]
    if requested != approval["selected"]:
        raise ValueError("Aufteilung weicht von freigegebenen Mengen ab")
