"""Shared print claims, packing versions and restart across workstations."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest

from tests.unit.test_shipping_evidence import context, item, repository, reserve
from xw_office.services.plc import documents, shipment_documents
from xw_office.services.plc.label_archive import PlcLabelArchive


def test_t06_shared_claim_and_restart(tmp_path):
    from xw_office.services.plc.recovery import Recovery, resume
    import json

    first = repository(tmp_path)
    second = repository(tmp_path)
    scope = first.scope("demo")
    archive = PlcLabelArchive(tmp_path / "archive")
    contexts = (context(item()),)
    document = shipment_documents.packing(first.ledger, scope, archive.packing_lists_dir, contexts)
    jobs = []
    entered, finish = Event(), Event()

    def queue(path):
        jobs.append(path)
        entered.set()
        assert finish.wait(5)
        return "packing-job"

    with ThreadPoolExecutor(1) as pool:
        first_job = pool.submit(first.ledger.queue, document, queue)
        try:
            assert entered.wait(5)
            with pytest.raises(ValueError, match="Druckausgang"):
                second.ledger.queue(document, queue)
        finally:
            finish.set()
        assert first_job.result(timeout=5) == "packing-job"
    assert second.ledger.queue(document, queue) == "packing-job"
    assert len(jobs) == 1
    assert second.ledger.confirm("packing-job")
    assert first.ledger.jobs(scope)[document.id][0].confirmed
    with pytest.raises(FileNotFoundError):
        shipment_documents.packing(second.ledger, scope, tmp_path / "other", contexts)

    reserve(first, "one", item())
    label = tmp_path / "archive" / "label.pdf"
    label.write_bytes(b"%PDF-1.7 synthetic")
    plan = Recovery("one", "demo", "LIVE", "DEMO", label.name, documents.digest(label),
                    shipment_documents.snapshot(contexts))
    first.mark_created("one", tracking_codes=("A",), label_sha256=plan.checksum, recovery_json=plan.encode())
    restored = Recovery(**json.loads(second.pending("demo")[0]))
    resume(second, archive, restored, lambda *args: jobs.append(args) or "label-job")
    assert len(jobs) == 2 and not first.pending("demo")
    assert first.progress("demo")[0]["line"] == 4
    with pytest.raises(ValueError):
        resume(first, archive, restored, lambda *args: jobs.append(args) or "duplicate")
    assert len(jobs) == 2


def test_t06_unknown_job_blocks_both_workstations(tmp_path):
    first = repository(tmp_path)
    second = repository(tmp_path)
    document = shipment_documents.packing(first.ledger, first.scope("demo"), tmp_path, (context(item()),))
    def unknown(_path):
        raise TimeoutError

    with pytest.raises(TimeoutError):
        first.ledger.queue(document, unknown)
    with pytest.raises(ValueError, match="Druckausgang"):
        second.ledger.queue(document, lambda _: "duplicate")
    with pytest.raises(ValueError, match="Druckausgang"):
        second.ledger.queue(document, lambda _: "duplicate", reprint=True)


def test_t05_shared_hash_and_stale_version(tmp_path):
    repo = repository(tmp_path)
    scope = repo.scope("demo")
    contexts = (context(item()),)
    document = shipment_documents.packing(repo.ledger, scope, tmp_path, contexts)
    repo.ledger.queue(document, lambda path: "job")
    assert "bereits eingereiht" in shipment_documents.check_printed(repo.ledger, scope, contexts)
    with pytest.raises(ValueError, match="veraltet"):
        shipment_documents.check_printed(repo.ledger, scope, (context(item(3)),))
    next_delivery = (replace(context(item(3)), reference="DEMO-2", invoice_number="RE-2"),)
    assert shipment_documents.check_printed(repo.ledger, scope, next_delivery) == ""
    other = tmp_path / "other"
    other.mkdir()
    copy = other / document.path.name
    copy.write_bytes(b"unrelated")
    with pytest.raises(ValueError):
        shipment_documents.original_for_print(repo.ledger, scope, copy)
    assert not repo.ledger.originals(repo.scope("demo", "TEST"))


@pytest.mark.parametrize("reprint", [False, True])
def test_t05_queue_rejects_mixed_document_identity(tmp_path, reprint):
    repo = repository(tmp_path)
    scope = repo.scope("demo")
    original = shipment_documents.packing(repo.ledger, scope, tmp_path, (context(item()),))
    other = shipment_documents.packing(repo.ledger, repo.scope("other"), tmp_path, (context(item(3)),))
    calls = []
    copy = tmp_path / "copy.pdf"
    copy.write_bytes(original.path.read_bytes())
    for invalid in (replace(other, id=original.id), replace(original, version=original.version + 1),
                    replace(original, path=copy)):
        with pytest.raises(ValueError, match="Dokument"):
            repo.ledger.queue(invalid, lambda path: calls.append(path) or "job", reprint=reprint)
    assert not calls and not repo.ledger.jobs(scope)
    assert not repo.ledger.jobs(repo.scope("other"))
    assert repo.ledger.queue(original, lambda _: "valid") == "valid"
    with pytest.raises(ValueError, match="Dokument"):
        repo.ledger.queue(replace(other, id=original.id), lambda _: "wrong", reprint=reprint)


def test_t05_legacy_and_verified_reprint(tmp_path):
    repo = repository(tmp_path)
    archive = PlcLabelArchive(tmp_path)
    root = archive.packing_lists_dir
    root.mkdir()
    legacy = root / "packlisten_DEMO_20261109_120000.pdf"
    legacy.write_bytes(b"%PDF-1.7 old")
    scope = repo.scope("demo")
    with pytest.raises(ValueError, match="Nachweis"):
        shipment_documents.original_for_print(repo.ledger, scope, legacy)
    document = shipment_documents.packing(repo.ledger, scope, root, (context(item()),))
    assert set(archive.find_packing_lists_for_invoice(order_reference="DEMO", invoice_number="RE")) == {
        document.path, legacy
    }
    calls = []
    original = shipment_documents.original_for_print(repo.ledger, scope, document.path)
    repo.ledger.queue(original, lambda path: calls.append(path) or "reprint", reprint=True)
    assert calls == [document.path]
    document.path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        repo.ledger.queue(original, lambda path: calls.append(path) or "unexpected", reprint=True)
    assert calls == [document.path]


def test_t06_older_uncertain_job_blocks_newer_printed_version(tmp_path):
    repo = repository(tmp_path)
    scope = repo.scope("demo")
    older = shipment_documents.packing(repo.ledger, scope, tmp_path, (context(item(3)),))
    current = (context(item(4)),)
    newer = shipment_documents.packing(repo.ledger, scope, tmp_path, current)
    repo.ledger.queue(older, lambda _: "first")
    repo.ledger.queue(newer, lambda _: "second")
    with pytest.raises(TimeoutError):
        repo.ledger.queue(older, lambda _: (_ for _ in ()).throw(TimeoutError()), reprint=True)
    with pytest.raises(ValueError, match="Druckausgang"):
        shipment_documents.check_printed(repo.ledger, scope, current, tmp_path)


def test_t06_reuse_legacy_archive_job(tmp_path):
    from xw_office.models.shipping_ledger import ShippingPrint
    repo = repository(tmp_path)
    scope = repo.scope("demo")
    original = shipment_documents.packing(repo.ledger, scope, tmp_path, (context(item()),))
    with repo.ledger.transaction(original.id) as session:
        session.add(ShippingPrint(document_id=original.id, claim="old-archive-claim", job_id="old-archive-job"))
    assert repo.ledger.queue(original, lambda _: pytest.fail("Doppelauftrag")) == "old-archive-job"
    assert len(repo.ledger.jobs(scope)[original.id]) == 1


def test_t06_ambiguous_print_prevents_recovery_side_effects(tmp_path, monkeypatch):
    from xw_office.services.plc.recovery import Recovery, resume

    repo = repository(tmp_path)
    scope = repo.scope("demo")
    archive = PlcLabelArchive(tmp_path)
    contexts = (context(item()),)
    document = shipment_documents.packing(repo.ledger, scope, archive.packing_lists_dir, contexts)
    reserve(repo, "one", item())
    plan = Recovery("one", "demo", "LIVE", "DEMO", "label.pdf", "hash", shipment_documents.snapshot(contexts))
    repo.mark_created("one", tracking_codes=("A",), label_sha256="hash", recovery_json=plan.encode())
    with pytest.raises(TimeoutError):
        repo.ledger.queue(document, lambda _: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(Recovery, "verify_files", lambda *_: pytest.fail("Archiv verändert"))
    with pytest.raises(ValueError, match="Druckausgang"):
        resume(repo, archive, plan, lambda *_: pytest.fail("Doppelauftrag"))
    assert repo.pending("demo") == [plan.encode()]
    assert repo.progress("demo")[0]["line"] == 4
    assert len(repo.ledger.originals(scope)) == 1
