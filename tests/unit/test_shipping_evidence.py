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
    assert confirm(2, "B")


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
