"""Strict read-only validation of the legacy local and shared progress formats."""
import json
from typing import Any


def _orders(raw: str) -> dict[str, object]:
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError("Historischer Fortschritt nicht lesbar") from exc
    if not isinstance(payload, dict):
        raise ValueError("Historischer Fortschritt nicht lesbar")
    orders = payload.get("orders", payload)
    if not isinstance(orders, dict):
        raise ValueError("Historischer Fortschritt nicht lesbar")
    return orders


def check_snapshot(raw: str | None, reference: str, order_id: str) -> None:
    if raw is None:
        return
    orders = _orders(raw)
    for key in (reference, order_id):
        if orders.get(key, {}) != {}:
            raise ValueError("Historischer Fortschritt muss abgeglichen werden")


def decode(raw: str | None) -> dict[str, dict[str, int]]:
    """Compatibility reader for existing progress displays."""
    try:
        orders = _orders(raw or "{}")
    except ValueError:
        return {}
    return {str(order): _quantities(items) for order, items in orders.items() if isinstance(items, dict)}


def _quantities(items: dict[str, Any]) -> dict[str, int]:
    quantities: dict[str, int] = {}
    for key, quantity in items.items():
        try:
            quantities[str(key)] = max(0, int(quantity))
        except (TypeError, ValueError):
            continue
    return quantities
