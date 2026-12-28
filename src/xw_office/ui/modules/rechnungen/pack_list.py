"""Allocate posted stock and confirmed prints to the compact LAST RUN pack list."""
from __future__ import annotations

from typing import Any, cast

from xw_office.services.inventory import StartPreflight


def allocate_pack(
    rows: list[dict[str, object]], preflight: StartPreflight, printed: dict[str, int],
) -> list[dict[str, object]]:
    """Allocate confirmed copies to posted sales first, keeping open orders visible."""
    by_sku = {str(row["sku"]).upper(): row for row in rows}
    for decision in preflight.decisions:
        sku = decision.sku
        if not decision.article_kind:
            continue
        row = by_sku.setdefault(sku, {"sku": sku, "ordered": 0, "invoices": {}})
        booked = int(str(row["ordered"]))
        if booked > decision.required_qty:
            continue
        confirmed = printed.get(sku, 0)
        shelf = min(booked, decision.on_hand_qty)
        needed = booked - shelf
        if needed > confirmed:
            continue
        row.update(
            from_stock=shelf, from_printer=needed, store=confirmed - needed,
            confirmed=confirmed, planned=decision.final_print_qty,
            open_qty=decision.required_qty - booked, article_kind=decision.article_kind,
            shelf_before=decision.on_hand_qty,
        )
        if sku in preflight.review_skus:
            row["issue"] = preflight.review_skus[sku]
    _attach_open_orders(by_sku, preflight)
    return sorted(by_sku.values(), key=lambda row: (
        not bool(row.get("issue") or row.get("open_qty")), str(row.get("shelf", "")), str(row["sku"]),
    ))


def _attach_open_orders(rows: dict[str, dict[str, object]], preflight: StartPreflight) -> None:
    for invoice, sku, qty in order_lines(preflight.invoice_requirements):
        row = rows.get(sku)
        if row is None:
            continue
        booked = cast(dict[str, int], row.get("invoices", {})).get(invoice, 0)
        if booked < qty:
            _add_pending(row, invoice, qty - booked)
    _attach_deferred(rows, preflight)


def _attach_deferred(rows: dict[str, dict[str, object]], preflight: StartPreflight) -> None:
    for invoice, sku, qty in order_lines(preflight.deferred_requirements):
        row = rows.setdefault(sku, {"sku": sku, "ordered": 0, "invoices": {}})
        _add_pending(row, invoice, qty)
        row["open_qty"] = int(str(row.get("open_qty", 0))) + qty
        row["deferred"] = True
        if sku in preflight.review_skus:
            row["issue"] = preflight.review_skus[sku]


def _add_pending(row: dict[str, object], invoice: str, qty: int) -> None:
    pending = cast(dict[str, int], row.setdefault("open_invoices", {}))
    pending[invoice] = qty


def order_lines(requirements: dict[str, dict[str, int]]) -> list[tuple[str, str, int]]:
    return [(invoice, sku, qty) for invoice, items in requirements.items() for sku, qty in items.items()]


def _pack_label(row: dict[str, Any]) -> str:
    title = " · ".join(str(row[key]) for key in ("sku", "title", "shelf") if row.get(key))
    if "from_stock" not in row:
        if row.get("deferred") and not row.get("ordered"):
            return title
        return f"{title} · {row.get('ordered', 0)} gebucht · Herkunft prüfen"
    if row.get("article_kind") == "pod":
        title += " · ∞ herstellbar"
    label = f"{title} · {row['ordered']} bestellt · {row['from_stock']} aus dem Regal"
    return label + _print_label(row)


def _print_label(row: dict[str, Any]) -> str:
    if not any((row.get("planned"), row.get("from_printer"))):
        return " · kein Produktdruck"
    label = f" · {row['from_printer']} vom Drucker · {row['store']} einlagern"
    if row.get("confirmed"):
        label += f" · Druck bestätigt {row['confirmed']}/{row['planned']}"
        if row["confirmed"] < row["planned"]:
            label += " · Teildruck"
    return label


def pack_text(row: dict[str, Any]) -> tuple[str, str]:
    label = _pack_label(row)
    if row.get("open_qty"):
        label = f"{row['open_qty']} offen · {label}"
    if row.get("issue"):
        label = f"{row['issue']} · {label}"
    if row.get("repaired"):
        label = f"Nachgebucht · {label}"
    return label, _pack_details(row)


def _pack_details(row: dict[str, Any]) -> str:
    details = [
        f"{state} · {invoice} · {qty} Stück"
        for key, state in (("open_invoices", "Offen"), ("invoices", "Gebucht"))
        for invoice, qty in row.get(key, {}).items()
    ]
    if row.get("issue"):
        details.insert(0, str(row["issue"]))
    if row.get("repaired"):
        details.insert(0, f"{row['repaired']} · nachgebucht")
    if row.get("confirmed"):
        details.append("Warteschlange bestätigt")
    if "shelf_before" in row:
        details.append(f"Regal vor START · {row['shelf_before']} Stück")
    return "\n".join(details)
