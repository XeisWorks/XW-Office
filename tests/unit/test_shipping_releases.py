"""Explicit replacement deliveries for incomplete orders."""
from dataclasses import replace

import pytest

from tests.unit.test_shipping_evidence import item, repository, reserve
from xw_office.services.plc.reconciliation import Review


@pytest.mark.parametrize("state", ["created", "sending", "unknown", "pending"])
def test_t10_approved_historical_order(tmp_path, state):
    repo = repository(tmp_path)
    store = Review(tmp_path, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
    repo.reserve(request_key="old", invoice_id="demo", invoice_number="RE", reference="DEMO",
                 mode="LIVE", transport="webservice", country_iso2="AT", product_code="10",
                 parcel_snapshots=({"contents": []},))
    if state in {"created", "pending"}:
        repo.mark_created("old", tracking_codes=("A",), label_sha256="hash",
                          recovery_json="{}" if state == "pending" else "")
    if state == "unknown":
        repo.mark_unknown("old", error_message="Timeout")
    with pytest.raises(ValueError):
        repo.progress("demo")
    with pytest.raises(ValueError):
        reserve(repo, "unsafe", item())
    key = store.approve("demo", {"line": 4}, {"line": 10}, "Belegter Ersatz")
    authorized = replace(item(), release_id=key)
    if state != "created":
        with pytest.raises(ValueError):
            reserve(repo, "authorized", authorized)
        return
    with pytest.raises(ValueError):
        reserve(repo, "unexpected_bonus", replace(item(4, 1), release_id=key))
    with pytest.raises(ValueError):
        reserve(repo, "changed", replace(authorized, ordered=20))
    assert reserve(repo, "authorized", authorized).state == "reserved"
    repo.mark_created("authorized", tracking_codes=("B",), label_sha256="hash")
    with pytest.raises(ValueError):
        reserve(repo, "again", authorized)
    with pytest.raises(ValueError):
        repo.progress("demo")


def test_t10_approval_is_single_use(tmp_path):
    repo = repository(tmp_path)
    store = Review(tmp_path, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
    key = store.approve("demo", {"line": 4}, {"line": 10}, "Nachlieferung")
    assert not repo.progress("demo")[0]
    with pytest.raises(ValueError):
        reserve(repo, "invalid", replace(item(5), release_id=key))
    reserve(repo, "one", replace(item(), release_id=key))
    repo.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    with pytest.raises(ValueError):
        reserve(repo, "two", replace(item(), release_id=key))
