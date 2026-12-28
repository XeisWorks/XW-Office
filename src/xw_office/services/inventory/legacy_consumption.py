"""Atomic legacy invoice consumption for installations without a Hub opening."""
from __future__ import annotations

from dataclasses import dataclass, field
import json

from xw_office.repositories.settings_kv import SettingKvRepository

STOCK_KEY = "inventory.stock_levels"
PRODUCTS_KEY = "inventory.products"
JOURNAL_KEY = "inventory.invoice_consumption.v1"


def _parse(raw: str | None, key: str) -> dict[str, object]:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Ungueltiges JSON in {key}; START-Buchung gesperrt") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"Ungueltiges Format in {key}; START-Buchung gesperrt")
    return value


def _quantity(raw: object, error: str) -> int:
    if not isinstance(raw, (int, float, str)):
        raise RuntimeError(error)
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError(error) from exc


def _invoice_lines(invoice: str, values: dict[str, int]) -> list[tuple[str, str, int]]:
    quantities: dict[str, int] = {}
    for raw, qty in values.items():
        sku = str(raw or "").strip().upper()
        if sku and int(qty) > 0:
            quantities[sku] = int(qty)
    return [(invoice, sku, quantity) for sku, quantity in quantities.items()]


def _product_rows(raw: str | None) -> list[object]:
    try:
        rows = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Ungueltiges JSON in {PRODUCTS_KEY}") from exc
    if not isinstance(rows, list):
        raise RuntimeError(f"Ungueltiges Format in {PRODUCTS_KEY}")
    return rows


@dataclass
class LegacyConsumption:
    invoices: list[str]
    lines: list[tuple[str, str, int]]
    new: list[tuple[str, str, int]] = field(default_factory=list)

    @classmethod
    def from_requirements(cls, requirements: dict[str, dict[str, int]], finalized: list[str]) -> LegacyConsumption:
        invoices = sorted({str(value or "").strip() for value in finalized if str(value or "").strip()})
        lines: list[tuple[str, str, int]] = []
        for invoice in invoices:
            lines.extend(_invoice_lines(invoice, requirements.get(invoice, {})))
        return cls(invoices, lines)

    def commit(self, settings: SettingKvRepository) -> None:
        mutate = getattr(settings, "mutate_values_json", None)
        if not callable(mutate):
            raise RuntimeError("Transaktionaler Settings-Speicher fuer START-Buchungen fehlt")
        mutate({JOURNAL_KEY: self._journal, STOCK_KEY: self._stock, PRODUCTS_KEY: self._products})

    def _journal(self, raw: str | None) -> str:
        journal = _parse(raw, JOURNAL_KEY)
        self.new.clear()
        for invoice, sku, quantity in self.lines:
            identity = f"{invoice}:{sku}"
            previous = journal.get(identity)
            if isinstance(previous, dict):
                old = _quantity(previous.get("quantity") or 0, f"Ungueltige START-Buchungsmenge fuer {identity}")
                if old != quantity:
                    raise RuntimeError(f"START-Buchungsmenge fuer {identity} hat sich nach Freigabe geaendert")
                continue
            journal[identity] = {"invoice_id": invoice, "sku": sku, "quantity": quantity}
            self.new.append((invoice, sku, quantity))
        return json.dumps(journal, ensure_ascii=False)

    def _stock(self, raw: str | None) -> str:
        stock = _parse(raw, STOCK_KEY)
        for _, sku, quantity in self.new:
            current = max(0, _quantity(stock.get(sku) or 0, f"Ungueltiger Lagerbestand fuer {sku}"))
            if current < quantity:
                raise RuntimeError(f"START-Bestand fuer {sku} reicht nicht: {current} vorhanden, {quantity} benoetigt")
            stock[sku] = current - quantity
        return json.dumps(stock, ensure_ascii=False)

    def _products(self, raw: str | None) -> str:
        rows = _product_rows(raw)
        deltas: dict[str, int] = {}
        for _, sku, quantity in self.new:
            deltas[sku] = deltas.get(sku, 0) + quantity
        for row in rows:
            if not isinstance(row, dict):
                continue
            sku = str(row.get("sku") or "").strip().upper()
            if sku in deltas:
                current = _quantity(row.get("on_hand") or 0, f"Ungueltiger Produktbestand fuer {sku}")
                row["on_hand"] = max(0, current - deltas[sku])
        return json.dumps(rows, ensure_ascii=False)
