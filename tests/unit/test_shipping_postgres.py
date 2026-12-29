"""Opt-in integration tests for an isolated local PostgreSQL test container."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import importlib
import json
import os
from types import SimpleNamespace
from uuid import uuid4

from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from tests.unit.test_shipping_evidence import context, item, reserve
from xw_office.models.base import Base
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.services.plc import shipment_documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.services.plc.models import PlcParcel, PlcShipmentDraft
from xw_office.services.plc.polling import ShipmentAddress
from xw_office.services.plc.recovery import Recovery, resume
from xw_office.services.plc.service import PlcDuplicateShipmentError, PlcShipmentService, PlcSubmissionBlockedError
from xw_office.services.plc.webservice import PlcWebserviceResult


@pytest.fixture
def postgres():
    port = os.environ.get("XW_SHIPPING_TEST_PORT")
    if not port:
        pytest.skip("Set XW_SHIPPING_TEST_PORT to the disposable local PostgreSQL port")
    url = f"postgresql+psycopg://postgres@127.0.0.1:{int(port)}/shipping_test"
    schema = f"shipping_{uuid4().hex}"
    control = create_engine(url)
    with control.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engines = [create_engine(url, connect_args={"options": f"-csearch_path={schema}"}) for _ in range(2)]
    try:
        yield engines
    finally:
        for engine in engines:
            engine.dispose()
        with control.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        control.dispose()


@pytest.fixture
def workstations(postgres):
    tables = [table for table in Base.metadata.sorted_tables if table.name.startswith(("plc_", "shipping_"))]
    Base.metadata.create_all(postgres[0], tables=tables)
    return [PlcShipmentRepository(sessionmaker(engine, expire_on_commit=False)) for engine in postgres]


def test_t06_concurrent_workstations(workstations, tmp_path):
    first, second = workstations

    def request(pair):
        repo, key = pair
        try:
            return reserve(repo, key, item(10)).state
        except ValueError:
            return "blocked"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(request, [(first, "one"), (second, "two")])) == ["blocked", "reserved"]
    with pytest.raises(ValueError):
        second.progress("demo")
    scope = first.scope("demo")
    original = shipment_documents.packing(first.ledger, scope, tmp_path, (context(item()),))
    calls = []

    def queue(path):
        calls.append(path)
        raise TimeoutError("Spooler response lost")

    with pytest.raises(TimeoutError):
        first.ledger.queue(original, queue)
    with pytest.raises(ValueError, match="Druckausgang"):
        second.ledger.queue(original, queue, reprint=True)
    assert len(calls) == 1
    assert second.ledger.jobs(scope)[original.id][0].job_id is None


@pytest.mark.parametrize("committed", [True, False])
def test_t06_lost_commit_confirmation(workstations, tmp_path, monkeypatch, committed):
    first, second = workstations
    archive = PlcLabelArchive(tmp_path)
    draft = PlcShipmentDraft("DEMO", "demo", "RE", "LIVE", "10",
                             ShipmentAddress(name1="Demo", country_iso2="AT", street="Test",
                                             house_no="1", zip="1010", city="Wien"),
                             (PlcParcel(weight_kg=0.5, reference="DEMO"),))
    contexts = (replace(context(item()), weight_kg=0.5),)
    calls = []

    def submit(*args):
        calls.append(args)
        monkeypatch.setattr(session_type, "commit", lost_confirmation)
        return PlcWebserviceResult(b"%PDF-1.7 synthetic", ("CODE-1",))

    session_type = first._session_or_factory.class_
    commit = session_type.commit

    def lost_confirmation(session):
        if committed:
            commit(session)
        monkeypatch.setattr(session_type, "commit", commit)
        raise ConnectionError("Commit confirmation lost")

    client = SimpleNamespace(submit=submit)
    settings = SimpleNamespace(mode="LIVE")
    service = PlcShipmentService(client, first)
    with pytest.raises(ConnectionError):
        service.submit_webservice(settings, draft, packing_contexts=contexts, archive=archive)
    assert len(calls) == 1
    if not committed:
        with pytest.raises(ValueError):
            second.progress("demo")
        with pytest.raises(PlcSubmissionBlockedError):
            PlcShipmentService(client, second).submit_webservice(settings, draft, packing_contexts=contexts, archive=archive)
        assert not second.pending("demo")
        assert len(calls) == 1
        return
    assert second.progress("demo")[0]["line"] == 4
    with pytest.raises(PlcDuplicateShipmentError):
        PlcShipmentService(client, second).submit_webservice(settings, draft, packing_contexts=contexts, archive=archive)
    assert len(calls) == 1
    plan = Recovery(**json.loads(second.pending("demo")[0]))
    jobs = []
    resume(second, archive, plan, lambda *args: jobs.append(args) or "job")
    assert len(jobs) == 1
    assert not first.pending("demo")
    assert first.progress("demo")[0]["line"] == 4


def test_shipping_migration_postgres(postgres, monkeypatch):
    with postgres[0].begin() as conn:
        conn.execute(text("CREATE TABLE plc_shipment (id UUID PRIMARY KEY)"))
        conn.execute(text("INSERT INTO plc_shipment VALUES (:id)"), {"id": uuid4()})
        for revision in ["037_plc_parcel_evidence", "042_shipping_evidence", "043_shipping_ledger"]:
            migration = importlib.import_module("xw_office.migrations.versions." + revision)
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(conn)))
            migration.upgrade()
        assert "shipping_document" in inspect(conn).get_table_names()
        assert conn.scalar(text("SELECT tenant FROM plc_shipment")) == ""
        migration.downgrade()
        assert "shipping_document" not in inspect(conn).get_table_names()
        assert conn.scalar(text("SELECT response_collo_codes_json FROM plc_shipment")) == "[]"


def test_concurrent_reversal(workstations):
    from xw_office.repositories.shipping_adjustments import KIND, Reversal

    first, second = workstations
    shipment = reserve(first, "one", item(10, 1)).shipment
    first.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    change = Reversal(str(shipment.id), 1, ("line",), "Storno", "Korrektur")

    def compensate(repo):
        try:
            repo.reverse_allocation("demo", change)
        except ValueError:
            return False
        return True

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(compensate, workstations)) == 1
    assert len(second.ledger.changes(second.scope("demo"), KIND)) == 1
    assert second.progress("demo") == ({"line": 0}, 0)
    assert reserve(second, "new", item(10, 1)).state == "reserved"


@pytest.mark.parametrize("mode", ["LIVE", "TEST"])
@pytest.mark.parametrize("early", [True, False])
def test_t08_foreign_tenant_print_confirmation(workstations, tmp_path, mode, early):
    from xw_office.repositories.shipping_print import print_job_id

    first, second = workstations
    first.tenant, second.tenant = "demo-one", "demo-two"
    scope = first.scope("demo", mode)
    original = shipment_documents.packing(first.ledger, scope, tmp_path, (context(item()),))
    foreign = PlcShipmentService(SimpleNamespace(), second)
    owner = PlcShipmentService(SimpleNamespace(), first)

    def send(_path):
        job = print_job_id()
        if early:
            assert not foreign.mark_printed_by_job_id(job)
            receipt, = first.ledger.jobs(scope)[original.id]
            assert receipt.job_id is None and receipt.confirmed is None
        return job

    job = first.ledger.queue(original, send)
    assert not foreign.mark_printed_by_job_id(job)
    receipt, = first.ledger.jobs(scope)[original.id]
    assert receipt.confirmed is None
    assert owner.mark_printed_by_job_id(job)
    assert first.ledger.jobs(scope)[original.id][0].confirmed is not None


def test_t06_early_print_confirmation(workstations, tmp_path):
    from xw_office.repositories.shipping_print import print_job_id

    first, second = workstations
    reserve(first, "one", item())
    first.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    scope = first.scope("demo")
    path = tmp_path / "label.pdf"
    path.write_bytes(b"%PDF-1.7 synthetic")
    original = shipment_documents.archive(first.ledger, scope, "label", "one", path)
    service = PlcShipmentService(SimpleNamespace(), second)

    def send(_path):
        job = print_job_id()
        assert service.mark_printed_by_job_id(job)
        return job

    job = first.ledger.queue(original, send)
    first.mark_print_queued("one", job)
    receipt, = second.ledger.jobs(scope)[original.id]
    assert receipt.confirmed and receipt.queued is None and receipt.job_id == job
    evidence, = second.list_parcel_evidence(invoice_id="demo")
    assert evidence.status == "printed"
    assert evidence.printed_at == receipt.confirmed
    assert first.ledger.queue(original, lambda _: pytest.fail("duplicate")) == job
    assert print_job_id() != job


def test_t06_reconcile_ambiguous_job(workstations, tmp_path):
    from xw_office.repositories.shipping_print import PrintEvidence

    first, second = workstations
    scope = first.scope("demo")
    original = shipment_documents.packing(first.ledger, scope, tmp_path, (context(item()),))
    with pytest.raises(TimeoutError):
        first.ledger.queue(original, lambda _: (_ for _ in ()).throw(TimeoutError()))
    pending, = second.ledger.jobs(scope)[original.id]
    proof = PrintEvidence(pending.claim, original.id, original.sha256, "job", "Warteschlange 17")
    with pytest.raises(ValueError):
        second.ledger.reconcile_print(second.scope("demo", "TEST"), proof)
    with pytest.raises(ValueError):
        second.ledger.reconcile_print(scope, replace(proof, checksum="wrong"))
    with pytest.raises(ValueError):
        second.ledger.reconcile_print(scope, replace(proof, source=""))
    second.ledger.reconcile_print(scope, proof)
    with pytest.raises(ValueError):
        first.ledger.reconcile_print(scope, proof)
    assert first.ledger.queue(original, lambda _: pytest.fail("duplicate")) == "job"
    job, = first.ledger.jobs(scope)[original.id]
    assert job.queued is None and job.confirmed is None
    assert first.ledger.changes(scope, "print_review")[0]["source"] == "Warteschlange 17"


@pytest.mark.parametrize("quantity", [10, 4])
def test_t06_competing_plc_requests(workstations, tmp_path, quantity):
    from threading import Barrier

    gate = Barrier(2)
    calls = []

    def submit(settings, draft):
        calls.append(draft)
        return PlcWebserviceResult(b"%PDF-1.7 synthetic", ("CODE-1",))

    def request(pair):
        repo, suffix = pair
        draft = PlcShipmentDraft("DEMO", "demo", "RE", "LIVE", "10",
                                 ShipmentAddress(name1="Demo", country_iso2="AT", street="Test",
                                                 house_no=suffix, zip="1010", city="Wien"),
                                 (PlcParcel(weight_kg=0.5, reference="DEMO"),))
        contexts = (replace(context(item(quantity)), weight_kg=0.5),)
        service = PlcShipmentService(SimpleNamespace(submit=submit), repo)
        gate.wait(timeout=5)
        try:
            service.submit_webservice(SimpleNamespace(mode="LIVE"), draft, packing_contexts=contexts,
                                      archive=PlcLabelArchive(tmp_path))
        except ValueError:
            return "blocked"
        return "accepted"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(request, zip(workstations, ("1", "2"))))
    assert sorted(results) == ["accepted", "blocked"]
    assert len(calls) == 1
    assert workstations[1].progress("demo") == ({"line": quantity}, 0)
    assert workstations[0].shipment_count("demo") == 1
    if quantity == 4:
        first, second = workstations
        plan = Recovery(**json.loads(first.pending("demo")[0]))
        resume(first, PlcLabelArchive(tmp_path), plan, lambda *_: "job")
        changed = replace(calls[0], product_id="11")
        context_rows = (replace(context(item(4)), weight_kg=0.5),)
        service = PlcShipmentService(SimpleNamespace(submit=submit), second)
        with pytest.raises(ValueError):
            service.submit_webservice(SimpleNamespace(mode="LIVE"), changed,
                                      packing_contexts=context_rows, archive=PlcLabelArchive(tmp_path))
        assert len(calls) == 1
        assert second.progress("demo")[0]["line"] == 4


def test_t05_same_filename_on_two_workstations(workstations, tmp_path):
    first, second = workstations
    scope = first.scope("demo")
    original = shipment_documents.packing(first.ledger, scope, tmp_path / "one", (context(item()),))
    local = tmp_path / "two" / original.path.name
    local.parent.mkdir()
    local.write_bytes(b"%PDF-1.7 different")
    with pytest.raises(ValueError):
        shipment_documents.original_for_print(second.ledger, scope, local)
    local.write_bytes(original.path.read_bytes())
    copy = shipment_documents.original_for_print(second.ledger, scope, local)
    assert copy.id == original.id and copy.path == local
    jobs = []
    second.ledger.queue(copy, lambda path: jobs.append(path) or "job", reprint=True)
    assert jobs == [local]
    assert len(first.ledger.originals(scope)) == 1


def test_t06_first_archive_print_before_recovery(workstations, tmp_path):
    first, second = workstations
    scope = first.scope("demo")
    archive = PlcLabelArchive(tmp_path)
    contexts = (context(item()),)
    document = shipment_documents.packing(first.ledger, scope, archive.packing_lists_dir, contexts)
    jobs = []
    first.ledger.queue(document, lambda path: jobs.append(path) or "archive-job", reprint=True)
    restored = shipment_documents.packing(second.ledger, scope, archive.packing_lists_dir, contexts, "one")
    assert second.ledger.queue(restored, lambda path: jobs.append(path) or "duplicate") == "archive-job"
    assert jobs == [document.path]
    assert len(second.ledger.jobs(scope)[document.id]) == 1
    second.ledger.queue(restored, lambda path: jobs.append(path) or "explicit", reprint=True)
    assert jobs == [document.path, document.path]
    assert first.ledger.queue(document, lambda _: "duplicate") == "archive-job"


def test_t10_two_releases_on_same_history(workstations, tmp_path):
    from xw_office.services.plc.reconciliation import Review

    first, second = workstations
    def approval(repo):
        store = Review(tmp_path, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
        return store.approve("demo", {"line": 4}, {"line": 10}, "Belegter Ersatz")

    keys = [approval(repo) for repo in workstations]
    reserve(first, "one", replace(item(), release_id=keys[0]))
    first.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    with pytest.raises(ValueError, match="Versandstand geändert"):
        reserve(second, "two", replace(item(), release_id=keys[1]))
    assert second.shipment_count("demo") == 1
    assert second.progress("demo")[0]["line"] == 4


def test_t06_unknown_print_blocks_other_documents_and_reservations(workstations, tmp_path):
    from xw_office.repositories.shipping_print import PrintEvidence

    first, second = workstations
    scope = first.scope("demo")
    original = shipment_documents.packing(first.ledger, scope, tmp_path, (context(item()),))
    revised = shipment_documents.packing(second.ledger, scope, tmp_path, (context(item(3)),))
    with pytest.raises(TimeoutError):
        first.ledger.queue(original, lambda _: (_ for _ in ()).throw(TimeoutError()))
    calls = []
    with pytest.raises(ValueError, match="Druckausgang"):
        second.ledger.queue(revised, lambda path: calls.append(path) or "unexpected")
    with pytest.raises(ValueError, match="Druckausgang"):
        reserve(second, "one", item())
    assert not calls and not first.shipment_count("demo")
    other_scope = second.scope("demo", "TEST")
    other = shipment_documents.packing(second.ledger, other_scope, tmp_path / "test", (context(item()),))
    assert second.ledger.queue(other, lambda _: "test-job") == "test-job"
    other_invoice = second.reserve(request_key="other", invoice_id="other", invoice_number="RE-OTHER",
                                   reference="OTHER", mode="LIVE", transport="webservice",
                                   product_code="10", country_iso2="AT", parcel_snapshots=({"contents": []},))
    assert other_invoice.state == "reserved"
    pending, = first.ledger.jobs(scope)[original.id]
    proof = PrintEvidence(pending.claim, original.id, original.sha256, "job", "Warteschlange 17")
    second.ledger.reconcile_print(scope, proof)
    assert first.ledger.queue(revised, lambda path: calls.append(path) or "job2") == "job2"
    assert calls == [revised.path]
    assert reserve(first, "one", item()).state == "reserved"
