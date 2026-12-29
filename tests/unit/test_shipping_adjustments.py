"""Corrections preserve the original parcel and compensate only identified lines."""
from dataclasses import asdict, replace

import pytest

from tests.unit.test_shipping_evidence import item, repository, reserve
from xw_office.repositories.shipping_adjustments import KIND, Reversal


def test_reversal_survives_restart_and_keeps_original(tmp_path):
    repo = repository(tmp_path)
    rows = [item(10, 1), replace(item(4), line_id="other")]
    repo.reserve(request_key="one", invoice_id="demo", invoice_number="RE", reference="DEMO",
                 mode="LIVE", transport="webservice", country_iso2="AT", product_code="10",
                 parcel_snapshots=({"contents": [asdict(row) for row in rows]},))
    repo.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    original = repo.list_parcel_evidence(invoice_id="demo")[0]
    change = Reversal(original.shipment_id, 1, ("line",), "Storno 17", "Falsche Position")
    repo.reverse_allocation("demo", change)
    second = repository(tmp_path)
    assert second.progress("demo") == ({"line": 0, "other": 4}, 0)
    assert second.list_parcel_evidence(invoice_id="demo")[0] == original
    record, = second.ledger.changes(second.scope("demo"), KIND)
    assert (record["base"], record["bonus"], record["quantity"]) == (-10, -1, -11)
    assert (record["proof"], record["reason"], record["source"], record["order_id"]) == (
        "Storno 17", "Falsche Position", "wix", "demo"
    )
    with pytest.raises(ValueError):
        second.reverse_allocation("demo", replace(change, lines=("other", "line")))
    assert second.progress("demo")[0]["other"] == 4
    with pytest.raises(ValueError):
        reserve(second, "too_many", replace(item(7), line_id="other"))
    assert reserve(second, "new", item(10, 1)).state == "reserved"


@pytest.mark.parametrize("state", ["sending", "unknown", "pending", "test", "foreign", "missing"])
def test_reversal_refuses_ambiguous_evidence(tmp_path, state):
    repo = repository(tmp_path)
    result = reserve(repo, "one", item(), mode="TEST" if state == "test" else "LIVE")
    if state == "unknown":
        repo.mark_unknown("one", error_message="Timeout")
    elif state != "sending":
        repo.mark_created("one", tracking_codes=("A",), label_sha256="hash",
                          recovery_json="{}" if state == "pending" else "")
    change = Reversal(str(result.shipment.id), 1, ("line",), "Beleg", "Korrektur")
    if state == "missing":
        change = replace(change, proof="")
    with pytest.raises(ValueError):
        repo.reverse_allocation("other" if state == "foreign" else "demo", change)
    assert not repo.ledger.changes(repo.scope("demo"), KIND)
