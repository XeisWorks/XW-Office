"""Explicit replacement deliveries for incomplete orders."""
from dataclasses import replace

import pytest

from tests.unit.test_shipping_evidence import context, item, repository, reserve
from xw_office.services.plc.reconciliation import Review, Match, totals
from xw_office.services.plc import documents
from xw_office.services.plc.packing_list import PackingListService
import fitz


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
    if state != "created":
        with pytest.raises(ValueError):
            store.approve("demo", {"line": 4}, {"line": 10}, "Belegter Ersatz")
        assert not repo.ledger.changes(repo.scope("demo"), "release")
        return
    key = store.approve("demo", {"line": 4}, {"line": 10}, "Belegter Ersatz")
    authorized = replace(item(), release_id=key)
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


def test_t10_revised_same_delivery_is_not_a_second_assignment(tmp_path):
    review = Review(tmp_path, "demo")
    pdf = PackingListService().generate_pdf((context(item()),), output_dir=tmp_path)
    match = Match(documents.digest(pdf), 1, 1, 1, "line", 4, 0)
    review.append(pdf, match, {"line": 10})
    copy = tmp_path / "revision.pdf"
    with fitz.open(pdf) as original:
        original.set_metadata({"title": "Version 2"})
        original.save(copy)
    revised = replace(match, document=documents.digest(copy))
    assert revised.document != match.document
    with pytest.raises(ValueError):
        review.append(copy, revised, {"line": 10})
    assert totals(review.read(), {"line": 10}) == {"line": (4, 0, 6)}


def test_t10_revised_package_moves_to_another_page(tmp_path):
    review = Review(tmp_path, "demo")
    service = PackingListService()
    ordered = {"line": 10}
    first = replace(context(item(2)), package_count=2)
    second = replace(context(item(4)), package_number=2, package_count=2)
    original = service.generate_pdf((first, second), output_dir=tmp_path)
    match = Match(documents.digest(original), 1, 2, 2, "line", 4, 0, delivery="DEMO")
    review.append(original, match, ordered)
    changed = replace(first, items=(replace(item(2), name="Bergklang\n" * 24),))
    revised = service.generate_pdf((changed, replace(second, items=(item(3),))), output_dir=tmp_path)
    correction = replace(match, document=documents.digest(revised), page=2, half=1, base=3)
    with pytest.raises(ValueError, match="Korrektur"):
        review.append(revised, correction, ordered)
    review.append(revised, replace(correction, reason="Korrigierte Fassung"), ordered)
    assert totals(review.read(), ordered) == {"line": (3, 0, 7)}
    assert [(row.page, row.half) for row in review.read()] == [(1, 2), (2, 1)]
    other = replace(match, half=1, parcel=1, base=2)
    review.append(original, other, ordered)
    assert totals(review.read(), ordered) == {"line": (5, 0, 5)}


def test_duplicate_line_in_single_package_is_ambiguous(tmp_path):
    from dataclasses import asdict

    repo = repository(tmp_path)
    with pytest.raises(ValueError):
        repo.reserve(request_key="one", invoice_id="demo", invoice_number="RE", reference="DEMO",
                     mode="LIVE", transport="webservice", country_iso2="AT", product_code="10",
                     parcel_snapshots=({"contents": [asdict(item()), asdict(item())]},))
    assert not repo.shipment_count("demo")


@pytest.mark.parametrize("count", [0, 21])
def test_invalid_package_count_is_rejected_before_reservation(tmp_path, count):
    from dataclasses import asdict

    repo = repository(tmp_path)
    with pytest.raises(ValueError):
        repo.reserve(request_key="one", invoice_id="demo", invoice_number="RE", reference="DEMO",
                     mode="LIVE", transport="webservice", country_iso2="AT", product_code="10",
                     parcel_snapshots=tuple({"contents": [asdict(replace(item(), line_id=str(i)))]}
                                            for i in range(count)))
    assert not repo.shipment_count("demo")


def test_t10_wrong_package_and_empty_half_are_rejected(tmp_path):
    store = Review(tmp_path, "demo")
    first = replace(context(item()), package_count=2)
    second = replace(first, package_number=2)
    pdf = PackingListService().generate_pdf((first, second), output_dir=tmp_path)
    match = Match(documents.digest(pdf), 1, 1, 2, "line", 4, 0)
    with pytest.raises(ValueError, match="Paket"):
        store.append(pdf, match, {"line": 10})
    assert not store.read()
    store.append(pdf, replace(match, half=2), {"line": 10})
    assert totals(store.read(), {"line": 10}) == {"line": (4, 0, 6)}
    single = PackingListService().generate_pdf((context(item()),), output_dir=tmp_path)
    with pytest.raises(ValueError, match="Dokumentabschnitt"):
        store.append(single, replace(match, document=documents.digest(single), half=2), {"line": 10})
    assert len(store.read()) == 1
    assert store.read()[0].filename == pdf.name
    assert store.read()[0].recorded_at.endswith("+00:00")
    pdf.write_bytes(single.read_bytes())
    with pytest.raises(ValueError, match="Datei geändert"):
        store.append(pdf, replace(match, half=2, reason="Korrektur"), {"line": 10})
    assert len(store.read()) == 1


def test_t10_reissue_is_not_another_delivery(tmp_path):
    store = Review(tmp_path, "demo")
    service = PackingListService()
    contexts = (context(item()),)
    pdf = service.generate_pdf(contexts, output_dir=tmp_path)
    match = Match(documents.digest(pdf), 1, 1, 1, "line", 4, 0)
    store.append(pdf, match, {"line": 10})
    reissue = service.generate_pdf(contexts, output_dir=tmp_path, reissue_of=1)
    with pytest.raises(ValueError, match="Dokumentabschnitt"):
        store.append(reissue, replace(match, document=documents.digest(reissue)), {"line": 10})
    assert len(store.read()) == 1



def test_t10_correction_invalidates_other_workstation_approval(tmp_path):
    first, second = repository(tmp_path), repository(tmp_path)
    scope = first.scope("demo")
    review = Review(tmp_path, "demo", ledger=second.ledger, scope=scope)
    approval = Review(tmp_path, "demo", ledger=first.ledger, scope=scope)
    pdf = PackingListService().generate_pdf((context(item()),), output_dir=tmp_path)
    match = Match(documents.digest(pdf), 1, 1, 1, "line", 4, 0)
    ordered = {"line": 10}
    review.append(pdf, match, ordered)
    assert approval.read()[0].base == 4
    with pytest.raises(ValueError, match="Artikelabgleich"):
        reserve(first, "unverified", item())
    assert not first.shipment_count("demo")
    old = approval.approve("demo", {"line": 4}, ordered, "Ersatz")
    review.append(pdf, replace(match, base=3, reason="Korrektur"), ordered)
    assert not first.progress("demo")[0]
    with pytest.raises(ValueError, match="Versandstand geändert"):
        reserve(first, "old", replace(item(), release_id=old))
    assert not first.shipment_count("demo")
    assert not first.ledger.jobs(scope)
    with pytest.raises(ValueError, match="Artikelabgleich geändert"):
        approval.approve("demo", {"line": 4}, ordered, "Alte Ansicht")
    assert totals(approval.read(), ordered) == {"line": (3, 0, 7)}
    new = approval.approve("demo", {"line": 4}, ordered, "Neu geprüft")
    assert reserve(first, "new", replace(item(), release_id=new)).state == "reserved"



def test_t10_confirmed_manifest_allows_only_the_actual_remainder(tmp_path):
    repo = repository(tmp_path)
    scope = repo.scope("demo")
    review = Review(tmp_path, "demo", ledger=repo.ledger, scope=scope)
    pdf = PackingListService().generate_pdf((context(item()),), output_dir=tmp_path)
    match = Match(documents.digest(pdf), 1, 1, 1, "line", 4, 0)
    reserve(repo, "first", item())
    repo.mark_created("first", tracking_codes=("A",), label_sha256="hash")
    repo.set_packing_pdf_sha256("first", match.document)
    review.append(pdf, match, {"line": 10})
    expected = {"line": ("wix", "demo", 10)}
    assert repo.packing_progress("demo", expected)[0] == {"line": 4}
    with pytest.raises(ValueError):
        reserve(repo, "excess", item(7))
    review.append(pdf, replace(match, base=3, reason="Korrektur"), {"line": 10})
    with pytest.raises(ValueError, match="Artikelabgleich"):
        repo.packing_progress("demo", expected)
    with pytest.raises(ValueError, match="Artikelabgleich"):
        reserve(repo, "conflict", item(6))
    review.append(pdf, replace(match, reason="Bestätigt"), {"line": 10})
    assert reserve(repo, "rest", item(6)).state == "reserved"
