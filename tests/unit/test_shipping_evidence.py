from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import importlib
from pathlib import Path

import fitz
import pytest
import yaml
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.services.plc import allocation, documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.services.plc.packing_list import PackingListContext, PackingListItem, PackingListService
from xw_office.services.plc.reconciliation import Match, Review, totals


def item(count=4, bonus=0):
    return PackingListItem(count + bonus, "Bergklang", "A-01", f"{count}+{bonus}" if bonus else str(count),
                           "wix", "demo", "line", 10, count, bonus)


def context(content):
    return PackingListContext("DEMO", "RE", "", 1, 1, None, (content,))


def repository(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/audit.sqlite")
    Base.metadata.create_all(engine)
    return PlcShipmentRepository(sessionmaker(engine, expire_on_commit=False))


def reserve(repo, key, content, mode="LIVE", invoice="demo"):
    return repo.reserve(request_key=key, invoice_id=invoice, invoice_number="RE", reference="DEMO",
                        mode=mode, transport="webservice", country_iso2="AT", product_code="10",
                        parcel_snapshots=({"contents": [asdict(content)]},))


def test_t02_partial(tmp_path):
    repo = repository(tmp_path)
    document = documents.version(tmp_path, "demo", (context(item()),))
    assert not repo.progress("demo")[0]
    reserve(repo, "one", item())
    repo.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    assert repo.progress("demo")[0]["line"] == 4
    reserve(repo, "two", item(6))
    assert document == documents.version(tmp_path, "demo", (context(item()),))
    assert documents.version(tmp_path, "demo", (context(item(6)),)).version == 2


def test_t03_bonus(tmp_path):
    row = [[allocation.parse("10+1")]]
    assert allocation.validate(row, [10], True) == [0]
    assert row[0][0].physical == 11
    with pytest.raises(ValueError):
        allocation.validate(row, [10], False)
    with pytest.raises(ValueError):
        allocation.validate([[allocation.parse("10+2")]], [10], True)
    repo = repository(tmp_path)
    reserve(repo, "one", item(10, 1))
    repo.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    assert repo.progress("demo") == ({"line": 10}, 1)


@pytest.mark.parametrize("count", [1, 2, 3, 20])
@pytest.mark.parametrize("rows", [16, 17, 18, 40])
def test_t04_full_pdf(tmp_path, count, rows):
    contexts = tuple(
        replace(context(item()), package_number=parcel, package_count=count, items=tuple(
            PackingListItem(1, "ÄÖÜ " + "Langer Titel " * 7, f"SKU-{parcel}-{n:03}-" + "0" * 85)
            for n in range(rows)
        )) for parcel in range(1, count + 1)
    )
    path = PackingListService().generate_pdf(contexts, output_dir=tmp_path)
    with fitz.open(path) as pdf:
        extracted = "".join(
            page.get_text(clip=fitz.Rect(x, 123, x + page.rect.width / 2, 402))
            for page in pdf for x in (0, page.rect.width / 2)
        ).replace("\n", "")
        for parcel in contexts:
            for content in parcel.items:
                assert extracted.count(content.sku) == 1
        assert extracted.count("ÄÖÜ") == rows * count
        assert "weitere" not in extracted
        assert all(page.rect.contains(fitz.Rect(word[:4])) for page in pdf for word in page.get_text("words"))


def test_t05_archive(tmp_path):
    archive = PlcLabelArchive(tmp_path)
    root = archive.packing_lists_dir
    root.mkdir()
    for prefix in ("DEMO - RE", "DEMO-2 - RE-2", "DEMO-2 - RE-3"):
        (root / f"{prefix} - Packlisten - 20261229_120000_000001.pdf").touch()
    assert len(archive.find_packing_lists_for_invoice(order_reference="DEMO", invoice_number="RE")) == 2
    assert len(archive.find_packing_lists_for_invoice(order_reference="DEMO-2", invoice_number="RE-2")) == 1
    doc = documents.version(root, "demo", (context(item()),))
    doc.path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        doc.queue(lambda _: "job")
    doc.path.unlink()
    with pytest.raises(FileNotFoundError):
        doc.queue(lambda _: "job")


def test_t06_concurrent(tmp_path):
    repo = repository(tmp_path)
    def submit(key):
        try:
            return reserve(repo, key, item(10)).state
        except ValueError:
            return "blocked"
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, ["a", "b"])) == ["blocked", "reserved"]
    with pytest.raises(ValueError):
        repo.progress("demo")
    doc = documents.version(tmp_path, "demo", (context(item()),))
    with pytest.raises(RuntimeError):
        doc.queue(lambda _: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(ValueError):
        doc.queue(lambda _: "second")


def test_t08_modes(tmp_path):
    repo = repository(tmp_path)
    for key, mode, invoice in [("a", "LIVE", "demo"), ("b", "TEST", "demo"), ("c", "LIVE", "foreign")]:
        if invoice == "foreign":
            with pytest.raises(ValueError, match="kollidiert"):
                reserve(repo, key, item(), mode, invoice)
            repo.reserve(request_key=key, invoice_id=invoice, invoice_number="RE", reference="DEMO",
                         mode="LIVE", transport="webservice", country_iso2="AT", product_code="10",
                         parcel_snapshots=({"contents": []},))
        else:
            reserve(repo, key, item(), mode, invoice)
        repo.mark_created(key, tracking_codes=(key,), label_sha256="hash")
    assert repo.list_parcel_evidence(invoice_id="demo", invoice_number="RE", mode="LIVE")[0].tracking_code == "a"
    assert repo.list_parcel_evidence(invoice_id="demo", mode="TEST")[0].tracking_code == "b"
    assert repo.progress("demo")[0]["line"] == 4


def test_t10_review(tmp_path):
    review = Review(tmp_path, "demo")
    doc = documents.version(tmp_path, "demo", (context(item()),))
    match = Match(doc.sha256, 1, 1, 1, "line", 50, 5)
    review.append(doc.path, match, {"line": 100})
    assert totals(review.read() * 2, {"line": 100}) == {"line": (50, 5, 50)}
    with pytest.raises(ValueError):
        review.append(doc.path, match, {"line": 100})
    review.append(doc.path, replace(match, base=40, reason="Korrektur"), {"line": 100})
    assert totals(review.read(), {"line": 100}) == {"line": (40, 5, 60)}


def test_t15_anonymized():
    data = yaml.safe_load(Path("markdowns/rechnungen-packlisten-2026-12-29/Umsetzung.yaml").read_text(encoding="utf-8"))
    case = next(test for test in data["abnahme"] if test["id"] == "T15")
    ordered = {str(n): qty for n, qty in enumerate(case["basis_je_zeile"])}
    entries = [Match("demo", i + 1, 1, 1, line, count, count // 10)
               for i, (line, count) in enumerate(list(ordered.items())[:15])]
    result = totals(entries * 2, ordered)
    assert sum(ordered.values()) == 590
    assert [sum(group) for group in zip(*result.values())] == [280, 28, 310]
    assert sum(unknown > 0 for _, _, unknown in result.values()) == 7


def test_migration():
    db = create_engine("sqlite:///:memory:")
    with db.begin() as conn:
        conn.execute(text("CREATE TABLE plc_shipment (id CHAR(32) PRIMARY KEY)"))
        for revision in ["037_plc_parcel_evidence", "042_shipping_evidence"]:
            migration = importlib.import_module("xw_office.migrations.versions." + revision)
            migration.op = Operations(MigrationContext.configure(conn))
            migration.upgrade()
        assert "mode" in {col["name"] for col in inspect(conn).get_columns("plc_tracking_event")}
        migration.downgrade()
        assert "mode" not in {col["name"] for col in inspect(conn).get_columns("plc_tracking_event")}


def test_t07_assignment(tmp_path):
    repo = repository(tmp_path)
    repo.reserve(request_key="one", invoice_id="demo", invoice_number="RE", reference="DEMO",
                 mode="TEST", transport="webservice", country_iso2="AT", product_code="10",
                 parcel_snapshots=({"contents": []}, {"contents": []}))
    repo.mark_created("one", tracking_codes=("B", "A"), label_sha256="hash")
    shipment = repo.list_parcel_evidence(invoice_id="demo", mode="TEST")[0].shipment_id
    def confirm(n, code):
        return repo.confirm_parcel_code(shipment_id=shipment, package_number=n, tracking_code=code)
    assert confirm(1, "A") and confirm(1, "A")
    assert not confirm(2, "A") and not confirm(2, "C") and not confirm(1, "B")
    repo.correct_code(invoice_id="demo", mode="TEST", shipment_id=shipment, package_number=1,
                      code="B", reason="Scan geprüft")
    assert repo.ledger.changes(repo.scope("demo", "TEST"), "code_correction")[0]["before"] == "A"
    assert confirm(2, "A")


def test_t09_times(tmp_path):
    repo = repository(tmp_path)
    reserve(repo, "one", item())
    repo.mark_created("one", tracking_codes=("A",), label_sha256="hash")
    events = []
    for index, code in enumerate(("ZUS", "ANI", "AVI", "XYZ")):
        events.append(f"<Event><ParcelEventId>{index}</ParcelEventId><IdentCode>A</IdentCode>"
                      f"<EventTimestamp>2026-11-0{5-index}T12:00:00</EventTimestamp>"
                      f"<ParcelEventTypeCode>{code}</ParcelEventTypeCode></Event>")
    raw = ("<TrackingData><TrackingEvents><Header><TrackingVersion>2</TrackingVersion></Header>"
           + "".join(events) + "</TrackingEvents></TrackingData>").encode()
    assert repo.import_post_tracking_xml(raw, invoice_id="demo", mode="LIVE") == 4
    assert repo.import_post_tracking_xml(raw, invoice_id="demo", mode="LIVE") == 0
    entry = repo.list_parcel_evidence(invoice_id="demo", mode="LIVE")[0]
    assert [event.event_type for event in entry.events] == ["XYZ", "AVI", "ANI", "ZUS"]
    assert entry.events[0].source_time == "2026-11-02T12:00:00"
    assert entry.responded_at is not None


def test_t06_shared_claim_and_restart(tmp_path):
    from xw_office.services.plc import shipment_documents
    from xw_office.services.plc.recovery import Recovery, resume
    import json

    first = repository(tmp_path)
    second = repository(tmp_path)
    scope = first.scope("demo")
    archive = PlcLabelArchive(tmp_path / "archive")
    contexts = (context(item()),)
    document = shipment_documents.packing(first.ledger, scope, archive.packing_lists_dir, contexts)
    jobs = []
    def queue(path):
        jobs.append(path)
        return "packing-job"

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda repo: repo.ledger.queue(document, queue), [first, second])) == ["packing-job"] * 2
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
    from xw_office.services.plc import shipment_documents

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


def test_t08_tenant_isolation(tmp_path):
    first = repository(tmp_path)
    second = repository(tmp_path)
    second.tenant = "other"
    reserve(first, "first", item())
    first.mark_created("first", tracking_codes=("A",), label_sha256="hash")
    assert not second.list_parcel_evidence(invoice_id="demo", mode="LIVE")
    assert not second.progress("demo")[0]
    assert not second.ledger.originals(second.scope("demo"))


def test_shared_migration():
    db = create_engine("sqlite:///:memory:")
    with db.begin() as conn:
        conn.execute(text("CREATE TABLE plc_shipment (id CHAR(32) PRIMARY KEY)"))
        for revision in ["037_plc_parcel_evidence", "042_shipping_evidence", "043_shipping_ledger"]:
            migration = importlib.import_module("xw_office.migrations.versions." + revision)
            migration.op = Operations(MigrationContext.configure(conn))
            migration.upgrade()
        assert "shipping_document" in inspect(conn).get_table_names()
        migration.downgrade()
        assert "shipping_document" not in inspect(conn).get_table_names()
        assert "responded_at" in {col["name"] for col in inspect(conn).get_columns("plc_shipment")}


@pytest.mark.parametrize("interrupt", [False, True])
def test_t02_service_live_recovery(tmp_path, monkeypatch, interrupt):
    from types import SimpleNamespace
    from xw_office.services.plc.models import PlcParcel, PlcShipmentDraft
    from xw_office.services.plc.polling import ShipmentAddress
    from xw_office.services.plc.service import PlcShipmentService, PlcDuplicateShipmentError
    from xw_office.services.plc.webservice import PlcWebserviceResult
    from xw_office.services.plc import shipment_documents
    from xw_office.services.plc.recovery import Recovery, resume
    import json

    repo = repository(tmp_path)
    archive = PlcLabelArchive(tmp_path / "archive")
    draft = PlcShipmentDraft("DEMO", "demo", "RE", "LIVE", "10",
                             ShipmentAddress(name1="Demo", country_iso2="AT", street="Test",
                                             house_no="1", zip="1010", city="Wien"),
                             (PlcParcel(weight_kg=0.5, reference="DEMO"),))
    contexts = (replace(context(item()), weight_kg=0.5),)
    saved = shipment_documents.packing(repo.ledger, repo.scope("demo"), archive.packing_lists_dir, contexts)
    calls = []
    def submit(*args):
        calls.append(args)
        return PlcWebserviceResult(b"%PDF-1.7 synthetic", ("CODE-1",))
    service = PlcShipmentService(SimpleNamespace(submit=submit), repo)
    settings = SimpleNamespace(mode="LIVE")
    assert not repo.progress("demo")[0]
    if interrupt:
        with monkeypatch.context() as patch:
            patch.setattr(Recovery, "verify_files", lambda *_: (_ for _ in ()).throw(OSError("Abbruch")))
            with pytest.raises(OSError):
                service.submit_webservice(settings, draft, packing_contexts=contexts, archive=archive)
        assert not archive.path_for(draft).exists()
    else:
        service.submit_webservice(settings, draft, packing_contexts=contexts, archive=archive)
    assert repo.progress("demo")[0]["line"] == 4
    with pytest.raises(PlcDuplicateShipmentError):
        service.submit_webservice(settings, draft, packing_contexts=contexts, archive=archive)
    assert len(calls) == 1
    plan = Recovery(**json.loads(repo.pending("demo")[0]))
    jobs = []
    resume(repository(tmp_path), archive, plan, lambda *args: jobs.append(args) or "label-job")
    assert len(jobs) == 1 and jobs[0][2] == "label"
    assert archive.path_for(draft).read_bytes() == b"%PDF-1.7 synthetic"
    assert repo.list_parcel_evidence(invoice_id="demo")[0].packing_pdf_sha256 == saved.sha256
    assert repo.shipment_count("demo") == 1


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


def check_cache_duplicates(tmp_path, ordered):
    from xw_office.services.wix.order_cache import WixOrderCache

    cache = WixOrderCache(tmp_path / "cache.sqlite")
    order = {"id": "DEMO-15", "number": "15000", "fulfillmentStatus": "FULFILLED",
             "lineItems": [{"id": key, "quantity": value} for key, value in ordered.items()]}
    cache.put_order(site_id="demo", account_id="demo", reference="15000", order=order)
    snapshots = [cache.get_order(site_id="demo", account_id="demo", reference=ref)
                 for ref in ("15000", "DEMO-15")]
    assert all(snapshot is not None for snapshot in snapshots)
    unique = {snapshot.order["id"]: snapshot.order for snapshot in snapshots}
    assert len(unique) == 1
    assert sum(line["quantity"] for order in unique.values() for line in order["lineItems"]) == 590

def test_t15_three_lists_and_six_labels(tmp_path):
    data = yaml.safe_load(Path("markdowns/rechnungen-packlisten-2026-12-29/Umsetzung.yaml").read_text(encoding="utf-8"))
    case = next(test for test in data["abnahme"] if test["id"] == "T15")
    ordered = {str(n): qty for n, qty in enumerate(case["basis_je_zeile"])}
    check_cache_duplicates(tmp_path, ordered)
    repo = repository(tmp_path)
    archive = PlcLabelArchive(tmp_path)
    review = Review(archive.packing_lists_dir, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
    for number in range(6):
        repo.reserve(request_key=f"old-{number}", invoice_id="demo", invoice_number="RE", reference="DEMO",
                     mode="LIVE", transport="webservice", country_iso2="AT", product_code="10",
                     parcel_snapshots=({"contents": []},))
        repo.mark_created(f"old-{number}", tracking_codes=(f"TEST-{number}",), label_sha256="hash")
    (tmp_path / "DEMO - RE.pdf").write_bytes(b"%PDF-1.7 synthetic")
    assert len(archive.find_all_for_invoice(order_reference="DEMO", invoice_number="RE")) == 1
    assert len(repo.list_parcel_evidence(invoice_id="demo", mode="LIVE")) == 6
    with pytest.raises(ValueError):
        repo.progress("demo")
    outstanding = list(ordered.items())[:15]
    for listing in case["listen"]:
        contexts = []
        matches = []
        for number, base in enumerate(listing["basis_je_paket"], 1):
            contents = []
            remaining = base
            while remaining:
                line, quantity = outstanding.pop(0)
                amount = min(quantity, remaining)
                contents.append(PackingListItem(amount + amount // 10, f"Artikel {line}", f"SKU-{line}"))
                matches.append((number, line, amount))
                remaining -= amount
                if amount < quantity:
                    outstanding.insert(0, (line, quantity - amount))
            contexts.append(replace(context(item()), items=tuple(contents), package_number=number,
                                    package_count=len(listing["basis_je_paket"])))
        path = PackingListService().generate_pdf(tuple(contexts), output_dir=archive.packing_lists_dir)
        for number, line, amount in matches:
            review.append(path, Match(documents.digest(path), (number + 1) // 2, (number - 1) % 2 + 1,
                                      number, line, amount, amount // 10), ordered)
    assert not outstanding
    assert len(archive.find_packing_lists_for_invoice(order_reference="DEMO", invoice_number="RE")) == 3
    result = totals(review.read() * 2, ordered)
    assert [sum(group) for group in zip(*result.values())] == [280, 28, 310]
    assert sum(unknown > 0 for _, _, unknown in result.values()) == 7
    with pytest.raises(ValueError):
        repo.progress("demo")


def test_t05_shared_hash_and_stale_version(tmp_path):
    from xw_office.services.plc import shipment_documents

    repo = repository(tmp_path)
    scope = repo.scope("demo")
    contexts = (context(item()),)
    document = shipment_documents.packing(repo.ledger, scope, tmp_path, contexts)
    repo.ledger.queue(document, lambda path: "job")
    assert "bereits eingereiht" in shipment_documents.check_printed(repo.ledger, scope, contexts)
    with pytest.raises(ValueError, match="veraltet"):
        shipment_documents.check_printed(repo.ledger, scope, (context(item(3)),))
    other = tmp_path / "other"
    other.mkdir()
    copy = other / document.path.name
    copy.write_bytes(b"unrelated")
    with pytest.raises(ValueError):
        shipment_documents.original_for_print(repo.ledger, scope, copy)
    assert not repo.ledger.originals(repo.scope("demo", "TEST"))


def test_t06_accepted_timeout_and_rejection(tmp_path):
    from types import SimpleNamespace
    from xw_office.services.plc.models import PlcParcel, PlcShipmentDraft
    from xw_office.services.plc.polling import ShipmentAddress
    from xw_office.services.plc.service import PlcShipmentService, PlcSubmissionBlockedError
    from xw_office.services.plc.webservice import PlcWebserviceTransportError, PlcWebserviceRejectedError

    repo = repository(tmp_path)
    draft = PlcShipmentDraft("DEMO", "demo", "RE", "LIVE", "10",
                             ShipmentAddress(name1="Demo", country_iso2="AT", street="Test",
                                             house_no="1", zip="1010", city="Wien"),
                             (PlcParcel(weight_kg=0.5, reference="DEMO"),))
    contexts = (replace(context(item()), weight_kg=0.5),)
    calls = []
    def submit(*args):
        calls.append(args)
        if len(calls) == 1:
            raise PlcWebserviceRejectedError("1", "abgelehnt")
        raise PlcWebserviceTransportError("Timeout")

    service = PlcShipmentService(SimpleNamespace(submit=submit), repo)
    settings = SimpleNamespace(mode="LIVE")
    with pytest.raises(PlcWebserviceRejectedError):
        service.submit_webservice(settings, draft, packing_contexts=contexts)
    assert not repo.progress("demo")[0]
    with pytest.raises(PlcWebserviceTransportError):
        service.submit_webservice(settings, draft, packing_contexts=contexts)
    with pytest.raises(PlcSubmissionBlockedError):
        service.submit_webservice(settings, draft, packing_contexts=contexts)
    with pytest.raises(ValueError):
        service.submit_webservice(settings, replace(draft, product_id="11"), packing_contexts=contexts)
    assert len(calls) == 2


def test_t06_cn23_restart(tmp_path, monkeypatch, synthetic_plc_customs_pdf_bytes):
    from types import SimpleNamespace
    from xw_office.services.plc.models import PlcParcel, PlcShipmentDraft
    from xw_office.services.plc.polling import ShipmentAddress
    from xw_office.services.plc.service import PlcShipmentService
    from xw_office.services.plc.webservice import PlcWebserviceResult
    from xw_office.services.plc.recovery import Recovery, resume
    import json

    repo = repository(tmp_path)
    archive = PlcLabelArchive(tmp_path / "archive")
    draft = PlcShipmentDraft("DEMO", "demo", "RE", "LIVE", "10",
                             ShipmentAddress(name1="Demo", country_iso2="CH", street="Test",
                                             house_no="1", zip="8000", city="Zürich"),
                             (PlcParcel(weight_kg=0.5, reference="DEMO"),))
    contexts = (replace(context(item()), weight_kg=0.5),)
    response = PlcWebserviceResult(b"%PDF-1.7 synthetic", ("CODE-1",), synthetic_plc_customs_pdf_bytes)
    service = PlcShipmentService(SimpleNamespace(submit=lambda *_: response), repo)
    with monkeypatch.context() as patch:
        patch.setattr(Recovery, "verify_files", lambda *_: (_ for _ in ()).throw(OSError("Abbruch")))
        with pytest.raises(OSError):
            service.submit_webservice(SimpleNamespace(mode="LIVE"), draft, packing_contexts=contexts, archive=archive)
    plan = Recovery(**json.loads(repo.pending("demo")[0]))
    jobs = []
    resume(repository(tmp_path), archive, plan, lambda path, ref, kind: jobs.append(kind) or kind)
    assert jobs == ["label", "customs"]
    assert archive.customs_path_for(draft).read_bytes() == synthetic_plc_customs_pdf_bytes
    assert archive.customs_print_path_for(draft).is_file()
    assert not repo.pending("demo")


def test_t04_reject_failed_text_placement(tmp_path, monkeypatch):
    monkeypatch.setattr(fitz.Page, "insert_text", lambda *args, **kwargs: 0)
    with pytest.raises(ValueError, match="Druckbereich"):
        PackingListService().generate_pdf((context(item()),), output_dir=tmp_path)
    assert not list(tmp_path.glob("*.pdf"))


def test_t08_identical_tracking_in_two_modes(tmp_path):
    repo = repository(tmp_path)
    for mode in ("TEST", "LIVE"):
        reserve(repo, mode, item(), mode)
        repo.mark_created(mode, tracking_codes=("A",), label_sha256="hash")
    raw = b"""<TrackingData><TrackingEvents><Header><TrackingVersion>2</TrackingVersion></Header>
    <Event><ParcelEventId>1</ParcelEventId><IdentCode>A</IdentCode>
    <EventTimestamp>2026-11-09T12:00:00</EventTimestamp><ParcelEventTypeCode>ANA</ParcelEventTypeCode></Event>
    </TrackingEvents></TrackingData>"""
    assert repo.import_tracking_counts(raw, invoice_id="demo", mode="TEST") == (1, 0, 0)
    assert not repo.list_parcel_evidence(invoice_id="demo", mode="LIVE")[0].events
    assert repo.import_tracking_counts(raw, invoice_id="demo", mode="LIVE") == (1, 0, 0)
    assert repo.import_tracking_counts(raw, invoice_id="demo", mode="LIVE") == (0, 1, 0)


def test_t10_demo_91_shared_review(tmp_path):
    repo = repository(tmp_path)
    store = Review(tmp_path, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
    ordered = {"A": 40, "B": 20, "C": 30, "D": 10}
    for ref, lines in (("DEMO-91", {"B": 10, "C": 30}), ("DEMO-91-2", {"D": 10})):
        contents = tuple(PackingListItem(qty + qty // 10, line, line, f"{qty}+{qty // 10}")
                         for line, qty in lines.items())
        path = PackingListService().generate_pdf((replace(context(item()), reference=ref, items=contents),),
                                                output_dir=tmp_path)
        for line, qty in lines.items():
            match = Match(documents.digest(path), 1, 1, 1, line, qty, qty // 10, delivery=ref)
            store.append(path, match, ordered)
        copy = tmp_path / f"{ref}-copy.pdf"
        copy.write_bytes(path.read_bytes())
        with pytest.raises(ValueError):
            store.append(copy, match, ordered)
    assert [sum(col) for col in zip(*totals(store.read(), ordered).values())] == [50, 5, 50]
    assert not repo.progress("demo")[0]
    assert not repo.ledger.jobs(repo.scope("demo"))


def test_t05_legacy_and_verified_reprint(tmp_path):
    from xw_office.services.plc import shipment_documents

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
