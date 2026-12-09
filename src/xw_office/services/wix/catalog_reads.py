"""Cursor-based Wix Catalog V3 reads with explicit completeness checks.

Contract: Products V3 Get Product and Read-Only Variants V3 Query Variants,
Inventory Items V3 Query Inventory Items. No provider writes.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

V3_DETAIL_FIELDS = (
    "VARIANT_OPTION_CHOICE_NAMES", "MERCHANT_DATA", "INFO_SECTION", "URL",
    "CURRENCY", "WEIGHT_MEASUREMENT_UNIT_INFO", "BREADCRUMBS_INFO",
    "MEDIA_ITEMS_INFO", "DESCRIPTION", "PLAIN_DESCRIPTION", "INFO_SECTION_DESCRIPTION", "INFO_SECTION_PLAIN_DESCRIPTION",
    "PRODUCT_CHOICES_MEDIA_REFERENCES", "PRODUCT_CHOICES_DISPLAY_IMAGE", "DIRECT_CATEGORIES_INFO", "ALL_CATEGORIES_INFO",
)


def query_cursor_rows(
    request: Callable[[dict[str, Any]], httpx.Response],
    *,
    response_key: str,
    identity: Callable[[dict[str, Any]], str],
    query_filter: dict[str, Any] | None = None,
    fields: list[str] | None = None,
    limit: int = 1000,
    strict: bool = True,
) -> list[dict[str, Any]]:
    """Consume every cursor page or raise; never return an incomplete prefix."""
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_cursors: set[str] = set()
    cursor = ""
    for _ in range(100):
        paging: dict[str, Any] = {"limit": limit}
        query: dict[str, Any] = {"cursorPaging": paging}
        if cursor:
            paging["cursor"] = cursor
        elif query_filter:
            query["filter"] = query_filter
        body: dict[str, Any] = {"query": query}
        if fields is not None:
            body["fields"] = fields
        response = request(body)
        response.raise_for_status()
        payload = response.json()
        page = payload.get(response_key) if isinstance(payload, dict) else None
        if not isinstance(page, list):
            raise RuntimeError(f"Wix {response_key}: invalid response")
        for row in page:
            if not isinstance(row, dict):
                raise RuntimeError(f"Wix {response_key}: invalid row")
            key = identity(row)
            if not key or key in seen_ids:
                raise RuntimeError(f"Wix {response_key}: missing or duplicate identity")
            seen_ids.add(key)
            rows.append(row)
        metadata = payload.get("pagingMetadata")
        if not isinstance(metadata, dict):
            if strict or len(page) >= limit:
                raise RuntimeError(f"Wix {response_key}: missing paging metadata")
            return rows
        count = metadata.get("count")
        if count is not None and count != len(page):
            raise RuntimeError(f"Wix {response_key}: inconsistent page count")
        cursors = metadata.get("cursors")
        next_cursor = cursors.get("next") if isinstance(cursors, dict) else None
        if not next_cursor:
            if metadata.get("hasNext") is True:
                raise RuntimeError(f"Wix {response_key}: missing continuation cursor")
            return rows
        if not isinstance(next_cursor, str) or next_cursor in seen_cursors or not page:
            raise RuntimeError(f"Wix {response_key}: invalid continuation cursor")
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    raise RuntimeError(f"Wix {response_key}: page budget exhausted")


def variant_identity(row: dict[str, Any], *, require_parent: bool = True) -> str:
    parent = row.get("productData")
    parent_id = str(parent.get("productId") or "") if isinstance(parent, dict) else ""
    variant_id = str(row.get("variantId") or (row.get("id") if not require_parent else "") or "")
    if not variant_id or (require_parent and not parent_id):
        return ""
    return f"{parent_id.casefold()}:{variant_id.casefold()}"
