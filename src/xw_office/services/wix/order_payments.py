"""Normalize Wix order payment details across current and legacy response formats."""
from __future__ import annotations

from typing import Any


def _sources(payload: dict[str, Any]) -> list[dict[str, Any]]:
    transactions = payload.get("orderTransactions")
    if isinstance(transactions, list):
        return [row for row in transactions if isinstance(row, dict)]
    if isinstance(transactions, dict):
        return [transactions]
    return [payload]


def _payments(source: dict[str, Any]) -> list[dict[str, Any]]:
    payments = source.get("payments")
    if not isinstance(payments, list):
        return []
    return [row for row in payments if isinstance(row, dict)]


def _approved_first(payment: dict[str, Any]) -> bool:
    return str(payment.get("status") or "").strip().upper() not in {"APPROVED", "PAID"}


def _first(*values: object) -> str:
    return str(next(filter(None, values), "")).strip()


def _transaction_fields(source: dict[str, Any], payload: dict[str, Any]) -> dict[str, str]:
    return {
        "provider": _first(source.get("paymentProvider"), source.get("provider"),
                           payload.get("paymentProvider"), payload.get("provider")),
        "paymentStatus": _first(source.get("paymentStatus"), payload.get("paymentStatus")),
        "paymentCreatedDate": _first(source.get("paymentCreatedDate"), payload.get("paymentCreatedDate")),
        "paymentUpdatedDate": _first(source.get("paymentUpdatedDate"), payload.get("paymentUpdatedDate")),
        "amount": _first(source.get("amount"), payload.get("amount")),
    }


def _payment_fields(payment: dict[str, Any], regular: dict[str, Any]) -> dict[str, str]:
    amount = payment.get("amount")
    values = amount if isinstance(amount, dict) else {}
    return {
        "provider": _first(regular.get("paymentProvider"), payment.get("paymentProvider"),
                           payment.get("provider"), regular.get("provider"),
                           regular.get("paymentMethodId"), regular.get("paymentMethod")),
        "paymentStatus": _first(payment.get("status"), regular.get("status")),
        "paymentCreatedDate": _first(payment.get("createdDate"), payment.get("createdAt")),
        "paymentUpdatedDate": _first(payment.get("updatedDate"), payment.get("updatedAt")),
        "amount": _first(values.get("amount"), values.get("value")),
    }


def _fill_missing(details: dict[str, str], fields: dict[str, str]) -> None:
    for key, value in fields.items():
        if not details.get(key):
            details[key] = value


def _ids(primary: dict[str, Any], fallback: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    values = (_first(primary.get(key), fallback.get(key)) for key in keys)
    return list(filter(None, values))


def parse_order_payment_details(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    sources = _sources(payload)
    if not sources:
        return {}
    details: dict[str, str] = {}
    ids: list[str] = []
    payments: list[dict[str, Any]] = []
    for source in sources:
        _fill_missing(details, _transaction_fields(source, payload))
        ids.extend(_ids(source, payload, (
            "paymentProviderTransactionId", "paymentGatewayTransactionId", "externalTransactionId",
        )))
        payments.extend(_payments(source))

    for payment in sorted(payments, key=_approved_first):
        raw = payment.get("regularPaymentDetails")
        regular = raw if isinstance(raw, dict) else {}
        _fill_missing(details, _payment_fields(payment, regular))
        ids.extend(_ids(regular, payment, ("providerTransactionId", "gatewayTransactionId", "paymentOrderId")))

    return {
        **details,
        "providerTransactionId": ids[0] if ids else "",
        "providerTransactionIds": list(dict.fromkeys(ids)),
    }
