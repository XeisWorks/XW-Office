"""Tests for sevDesk Part client."""
from __future__ import annotations

from typing import Any

import pytest

from xw_office.services.sevdesk.part_client import PartClient


class _ResponseStub:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


class _ConnStub:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = pages
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.put_calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, path: str, **kwargs: Any) -> _ResponseStub:
        params = kwargs.get("params") or {}
        self.calls.append((path, dict(params)))
        offset = int(params.get("offset") or 0)
        index = offset // 100
        payload = self._pages[index] if index < len(self._pages) else {"objects": []}
        return _ResponseStub(payload)

    def put(self, path: str, **kwargs: Any) -> _ResponseStub:
        payload = kwargs.get("json") or {}
        self.put_calls.append((path, dict(payload)))
        return _ResponseStub({})


def test_list_parts_parses_rows() -> None:
    conn = _ConnStub(
        [
            {
                "objects": [
                    {
                        "id": "10",
                        "partNumber": "XW-4-001",
                        "name": "Etuede A",
                        "price": "19.90",
                        "stock": "7",
                    }
                ]
            }
        ]
    )
    client = PartClient(conn)  # type: ignore[arg-type]

    rows = client.list_parts()

    assert len(rows) == 1
    assert rows[0].id == "10"
    assert rows[0].sku == "XW-4-001"
    assert rows[0].price_eur == "19.90"
    assert rows[0].stock_qty == 7


def test_list_parts_paginates() -> None:
    first_page = {"objects": [{"id": str(i), "partNumber": f"SKU-{i}"} for i in range(100)]}
    second_page = {"objects": [{"id": "101", "partNumber": "SKU-101"}]}
    conn = _ConnStub([first_page, second_page])
    client = PartClient(conn)  # type: ignore[arg-type]

    rows = client.list_parts()

    assert len(rows) == 101
    assert len(conn.calls) == 2
    assert conn.calls[0][0] == "/Part"
    assert conn.calls[1][1]["offset"] == 100


def test_fetch_parts_raw_returns_unparsed_dicts() -> None:
    conn = _ConnStub(
        [{"objects": [{"id": "10", "partNumber": "XW-4-001", "someExtraField": "kept"}]}]
    )
    client = PartClient(conn)  # type: ignore[arg-type]

    rows = client.fetch_parts_raw()

    assert rows == [{"id": "10", "partNumber": "XW-4-001", "someExtraField": "kept"}]


def test_fetch_parts_raw_paginates_like_list_parts() -> None:
    first_page = {"objects": [{"id": str(i), "partNumber": f"SKU-{i}"} for i in range(100)]}
    second_page = {"objects": [{"id": "101", "partNumber": "SKU-101"}]}
    conn = _ConnStub([first_page, second_page])
    client = PartClient(conn)  # type: ignore[arg-type]

    rows = client.fetch_parts_raw()

    assert len(rows) == 101


def test_list_parts_uses_cache_without_extra_http_calls() -> None:
    conn = _ConnStub(
        [
            {
                "objects": [
                    {
                        "id": "10",
                        "partNumber": "XW-4-001",
                        "name": "Etuede A",
                    }
                ]
            }
        ]
    )
    client = PartClient(conn)  # type: ignore[arg-type]

    first = client.list_parts(refresh_cache=True)
    second = client.list_parts()

    assert len(first) == 1
    assert len(second) == 1
    assert len(conn.calls) == 1
    assert client.parts_cache_updated_at is not None


def test_list_parts_without_refresh_does_not_update_cache_timestamp() -> None:
    conn = _ConnStub(
        [
            {
                "objects": [
                    {
                        "id": "11",
                        "partNumber": "XW-4-002",
                        "name": "Etuede B",
                    }
                ]
            }
        ]
    )
    client = PartClient(conn)  # type: ignore[arg-type]

    rows = client.list_parts()

    assert len(rows) == 1
    assert client.parts_cache_updated_at is None


def test_bulk_snapshot_supports_cache_only_stock_reads_and_stock_writes() -> None:
    conn = _ConnStub(
        [
            {
                "objects": [
                    {"id": "10", "partNumber": "XW-4-001", "name": "Etuede A", "stock": "7"}
                ]
            }
        ]
    )
    client = PartClient(conn)  # type: ignore[arg-type]

    client.ensure_parts_cache()

    assert client.get_cached_part_by_sku("xw-4-001").id == "10"  # type: ignore[union-attr]
    assert client.get_cached_part_stock("10") == 7
    assert len(conn.calls) == 1

    client.set_part_stock("10", 12)

    assert client.get_cached_part_stock("10") == 12
    assert conn.put_calls == [("/Part/10", {"stock": 12.0})]


def test_find_part_by_sku_reuses_bulk_snapshot_without_extra_http_call() -> None:
    conn = _ConnStub(
        [{"objects": [{"id": "10", "partNumber": "XW-4-001", "name": "Etuede A"}]}]
    )
    client = PartClient(conn)  # type: ignore[arg-type]
    client.list_parts(refresh_cache=True)

    part = client.find_part_by_sku("xw-4-001")

    assert part is not None
    assert part.id == "10"
    assert len(conn.calls) == 1


def test_get_part_stock_strict_rejects_unreadable_stock_instead_of_returning_zero() -> None:
    conn = _ConnStub([{"objects": []}])
    client = PartClient(conn)  # type: ignore[arg-type]

    assert client.get_part_stock("10") == 0
    with pytest.raises(RuntimeError, match="could not be read"):
        client.get_part_stock("10", strict=True)


def test_unique_part_lookup_does_not_use_first_duplicate():
    conn = _ConnStub([{"objects": [
        {"id": "1", "partNumber": "XW-TEST"},
        {"id": "2", "partNumber": "xw-test"},
    ]}])
    client = PartClient(conn)
    with pytest.raises(RuntimeError, match="Mehrere"):
        client.find_unique_part_by_sku("XW-TEST")


def test_unique_part_lookup_requires_valid_complete_response():
    conn = _ConnStub([{}])
    client = PartClient(conn)
    with pytest.raises(RuntimeError, match="unvollstaendig"):
        client.find_unique_part_by_sku("XW-TEST")


def test_complete_inventory_rejects_truncation_and_duplicate_identity() -> None:
    page = {"objects": [{"id": str(i + 1)} for i in range(100)]}
    client = PartClient(_ConnStub([page]))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="page limit"):
        client.fetch_parts_complete(max_pages=1)
    client = PartClient(_ConnStub([page, {"objects": [{"id": "1"}]}]))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="duplicate"):
        client.fetch_parts_complete()
    client = PartClient(_ConnStub([page, {"objects": [{"id": "101"}]}]))  # type: ignore[arg-type]
    assert len(client.fetch_parts_complete()) == 101


def test_reviewed_master_fields_are_exact_and_readback_checks_identity() -> None:
    conn = _ConnStub([{"objects": [{"id": "10", "name": "Reviewed"}]}])
    client = PartClient(conn)  # type: ignore[arg-type]
    client.update_reviewed_master_fields("10", {"name": "Reviewed", "priceGross": 0})
    assert conn.put_calls == [("/Part/10", {"name": "Reviewed", "priceGross": 0})]
    assert client.get_part_raw_strict("10")["name"] == "Reviewed"
    with pytest.raises(RuntimeError, match="identity mismatch"):
        client.get_part_raw_strict("11")
    for field in ("stock", "status", "internalComment", "priceNet", "partNumber"):
        with pytest.raises(ValueError):
            client.update_reviewed_master_fields("10", {field: 1})
    assert len(conn.put_calls) == 1


def test_document_position_inventory_requires_complete_reference_coverage() -> None:
    conn = _ConnStub([{"objects": [{"id": "1", "part": {"id": "10"}}, {"id": "2", "part": None}]}])
    client = PartClient(conn)  # type: ignore[arg-type]
    assert len(client.fetch_part_usage_positions("OrderPos")) == 2
    assert conn.calls[0][0] == "/OrderPos"
    assert conn.calls[0][1] == {"limit": 100, "offset": 0, "embed": "part"}
    client = PartClient(_ConnStub([{"objects": [{"id": "1"}]}]))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="missing part reference"):
        client.fetch_part_usage_positions("InvoicePos")

def test_verified_part_scope_uses_complete_tenant_unit_and_category_evidence():
    rows=[{"id":"10","sevClient":{"id":"42"},"unity":{"id":"9"}}]
    class ScopeConn(_ConnStub):
        def get(self, path, **kwargs):
            if path == "/Category":
                self.calls.append((path, kwargs.get("params", {})))
                return _ResponseStub({"objects":[{"id":"7","name":"Noten"}]})
            return super().get(path, **kwargs)
    conn=ScopeConn([{"objects":rows}])
    client=PartClient(conn)
    assert client.verify_onboarding_scope(expected_tenant="42",unity_id="9",category_id="7")=="Noten"
    assert conn.calls[0][0]=="/Part" and conn.calls[1][0]=="/Category"
    for witness, match in [
        ([], "tenant"),
        ([{"id":"10","sevClient":{"id":"99"},"unity":{"id":"9"}}], "tenant"),
        ([{"id":"10","sevClient":{"id":"42"},"unity":{"id":"1"}}], "unit"),
    ]:
        with pytest.raises(ValueError,match=match):
            PartClient(_ConnStub([{"objects":witness}])).verify_onboarding_scope(expected_tenant="42",unity_id="9",category_id="7")
