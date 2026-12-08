from datetime import datetime

from xw_office.services.invoice_processing.run_history import merge_start_history, recover_run_membership_from_logs


def test_repair_only_exact_matching_finalized_run(tmp_path):
    log = tmp_path / "xw_office.log"
    prefix = "2026-12-08 09:39:00 [INFO] xw_office.services.invoice_processing.service: "
    log.write_text("\n".join(prefix + line for line in [
        "START execution plan: synthetic",
        "START phase invoice=101 phase=finalize elapsed_ms=1 outcome=ok",
        "START phase invoice=101 phase=label_print elapsed_ms=1 outcome=failed",
        "START phase invoice=102 phase=finalize elapsed_ms=1 outcome=ok",
        "START phase invoice=102 phase=mail elapsed_ms=1 outcome=ok",
        "START metric total_ms=2000 processed=2 failures=1 full_mode=True print_products=False",
    ]), encoding="utf-8")
    old = {"run_id": "a", "saved_at": datetime(2026, 12, 8, 9, 39, 10).astimezone().isoformat(),
           "processed": 1, "failures": 1, "customers": [{"invoice_id": "102"}]}
    other = {**old, "run_id": "b", "customers": [{"invoice_id": "999"}]}
    payload = {"schema_version": 4, "runs": [old, other]}
    repaired = recover_run_membership_from_logs(payload, [log])
    current, previous = repaired["runs"]
    assert current["membership_verified"]
    assert current["processed"] == 2
    assert {row["invoice_id"] for row in current["customers"]} == {"101", "102"}
    assert current["invoice_print_ids"] == current["label_print_ids"] == ["101"]
    assert not current["products_complete"]
    assert previous["customers"] == other["customers"]
    assert merge_start_history(repaired, payload)["runs"][0]["membership_verified"]
