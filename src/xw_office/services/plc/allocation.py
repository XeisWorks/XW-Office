"""Validate base and bonus quantities independently of the packing widgets."""
from collections import Counter
from dataclasses import dataclass
import re
from typing import Any


@dataclass(frozen=True)
class Allocation:
    base: int
    bonus: int

    @property
    def physical(self) -> int:
        return self.base + self.bonus

    def __str__(self) -> str:
        return f"{self.base}+{self.bonus}" if self.bonus else str(self.base)


class AllocationError(ValueError):
    def __init__(self, message: str, row: int = 0, package: int = 0) -> None:
        super().__init__(message)
        self.row = row
        self.package = package


def parse(value: str) -> Allocation:
    match = re.fullmatch(r"([0-9]+)(?:\s*\+\s*([0-9]+))?", value.strip())
    if not match:
        raise ValueError("Ganze Stückzahl oder B2B-Format 10+1 eingeben")
    return Allocation(int(match[1]), int(match[2] or 0))


def validate(rows: list[list[Allocation]], available: list[int], b2b: bool, bonus_limit: int | None = None) -> list[int]:
    if not rows or len(rows) != len(available):
        raise ValueError("Paketaufteilung fehlt")
    if not 1 <= len(rows[0]) <= 20:
        raise ValueError("Paketanzahl ungültig")
    rest = [_remaining(index, row, limit, len(rows[0]))
            for index, (row, limit) in enumerate(zip(rows, available), 1)]
    maximum = sum(available) // 10
    _validate_packages(rows, b2b, min(maximum, bonus_limit) if bonus_limit is not None else maximum)
    return rest


def propose_bonus(rows: list[list[Allocation]], available: list[int],
                  bonus_limit: int | None) -> list[tuple[int, int, Allocation]]:
    """Suggest at most one bonus per ten assigned base pieces within the remaining entitlement."""
    rest = validate(rows, available, True, bonus_limit)
    maximum = (sum(available) - sum(rest)) // 10
    if bonus_limit is not None:
        maximum = min(maximum, bonus_limit)
    remaining = maximum - sum(cell.bonus for row in rows for cell in row)
    changes = []
    for row, cells in enumerate(rows):
        for column, cell in enumerate(cells):
            extra = min(remaining, cell.base // 10 - cell.bonus)
            if extra > 0:
                changes.append((row, column, Allocation(cell.base, cell.bonus + extra)))
                remaining -= extra
    return changes


def _validate_packages(rows: list[list[Allocation]], b2b: bool, maximum: int) -> None:
    for index, column in enumerate(zip(*rows), 1):
        if not sum(cell.physical for cell in column):
            raise AllocationError(f"Paket {index} enthält keine Artikel", package=index - 1)
    bonus = sum(cell.bonus for row in rows for cell in row)
    if bonus:
        _check_bonus(rows, b2b, maximum, bonus)


def _check_bonus(rows: list[list[Allocation]], b2b: bool, maximum: int, bonus: int) -> None:
    if not b2b or bonus > maximum:
        row, package = next((r, c) for r, cells in enumerate(rows) for c, cell in enumerate(cells) if cell.bonus)
        message = f"Maximal {maximum} Gratisstücke erlaubt" if b2b else "Gratisstücke nur für B2B"
        raise AllocationError(message, row, package)



def _remaining(index: int, row: list[Allocation], limit: int, count: int) -> int:
    if len(row) != count or any(min(cell.base, cell.bonus) < 0 for cell in row):
        raise ValueError(f"Position {index}: ungültige Aufteilung")
    remaining = limit - sum(cell.base for cell in row)
    if remaining < 0:
        raise AllocationError(f"Position {index}: Übermenge", row=index - 1)
    return remaining


def progress(previous: list[tuple[str, list[dict[str, Any]]]],
             expected: dict[str, tuple[str, str, int]] | None = None) -> tuple[Counter[str], int]:
    sent: Counter[str] = Counter()
    bonus = 0
    for status, items in previous:
        if status in {"sending", "unknown", "pending"} or not items:
            raise ValueError("Historie lückenhaft · Versandstand prüfen")
        _check_history(items, expected)
        for item in items:
            sent[item["line_id"]] += item["base"]
            bonus += item["bonus"]
    return sent, bonus


def _check_history(items: list[dict[str, Any]], expected: dict[str, tuple[str, str, int]] | None) -> None:
    if not all(_identified(item) for item in items):
        raise ValueError("Historische Position ohne eindeutige Zuordnung")
    if expected is None:
        return
    for item in items:
        identity = (item.get("source"), item["order_id"], item["ordered"])
        if expected.get(item["line_id"]) != identity:
            raise ValueError("Auftragsherkunft oder Bestellmenge geändert")


def _identified(item: dict[str, Any]) -> bool:
    return bool(item.get("line_id") and item.get("ordered") and item.get("order_id"))


def _requested(item: dict[str, Any], ordered: dict[str, int]) -> Allocation:
    if not _identified(item) or not item.get("source") or item["ordered"] <= 0:
        raise ValueError("Stabile Auftragsposition fehlt")
    if ordered.setdefault(item["line_id"], item["ordered"]) != item["ordered"]:
        raise ValueError("Widersprüchliche Bestellmenge")
    cell = Allocation(item["base"], item["bonus"])
    if min(cell.base, cell.bonus) < 0 or cell.physical != item["quantity"]:
        raise ValueError("Ungültige Menge")
    return cell


def _check_lines(package: list[dict[str, Any]]) -> None:
    if len({item.get("line_id") for item in package}) != len(package):
        raise ValueError("Position im selben Paket doppelt zugeordnet")


def _requested_quantities(packages: list[Any], ordered: dict[str, int]) -> tuple[Counter[str], int]:
    requested: Counter[str] = Counter()
    bonus = 0
    if not all(packages):
        raise ValueError("Leeres Paket")
    for package in packages:
        _check_lines(package)
    for item in (item for package in packages for item in package):
        cell = _requested(item, ordered)
        requested[item["line_id"]] += cell.base
        bonus += cell.bonus
    return requested, bonus


def check_reservation(packages: list[Any], previous: list[tuple[str, list[dict[str, Any]]]]) -> None:
    ordered: dict[str, int] = {}
    requested, bonus = _requested_quantities(packages, ordered)
    sent, used_bonus = progress(previous)
    for _, items in previous:
        for item in items:
            _requested(item, ordered)
    if any(sent[line] + count > ordered[line] for line, count in requested.items()):
        raise ValueError("Menge bereits reserviert oder angerechnet")
    remaining = sum(ordered.values()) - sum(sent.values())
    if bonus and bonus > min(remaining // 10, sum(ordered.values()) // 10 - used_bonus):
        raise ValueError("Gratisstücke bereits vergeben")
