"""Synthetic historical shipment evidence from the acceptance specification."""
from pathlib import Path

import pytest
import yaml

from xw_office.services.plc import documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.services.plc.packing_list import PackingListContext, PackingListItem, PackingListService
from xw_office.services.plc.reconciliation import Match, Review


def check_cache_duplicates(tmp_path, ordered, reference):
    from xw_office.services.wix.order_cache import WixOrderCache

    cache = WixOrderCache(tmp_path / "cache.sqlite")
    order = {"id": "DEMO-15", "number": reference, "fulfillmentStatus": "FULFILLED",
             "lineItems": [{"id": key, "quantity": value, "name": f"Artikel {key}", "sku": f"SKU-{key}"} for key, value in ordered.items()]}
    cache.put_order(site_id="demo", account_id="demo", reference=reference, order=order)
    snapshots = [cache.get_order(site_id="demo", account_id="demo", reference=ref)
                 for ref in (reference, "DEMO-15")]
    assert all(snapshot is not None for snapshot in snapshots)
    unique = {snapshot.order["id"]: snapshot.order for snapshot in snapshots}
    assert len(unique) == 1
    assert sum(line["quantity"] for order in unique.values() for line in order["lineItems"]) == 590


def historical_case(tmp_path, repo, identifiers=("DEMO", "RE"), *, defer_first=False):
    reference, invoice = identifiers
    data = yaml.safe_load(Path("markdowns/rechnungen-packlisten-2026-12-29/Umsetzung.yaml").read_text(encoding="utf-8"))
    case = next(test for test in data["abnahme"] if test["id"] == "T15")
    ordered = {f"line-{n}": qty for n, qty in enumerate(case["basis_je_zeile"])}
    check_cache_duplicates(tmp_path, ordered, reference)
    archive = PlcLabelArchive(tmp_path)
    review = Review(archive.packing_lists_dir, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
    for number in range(6):
        repo.reserve(request_key=f"old-{number}", invoice_id="demo", invoice_number=invoice, reference=reference,
                     mode="LIVE", transport="webservice", country_iso2="AT", product_code="10",
                     parcel_snapshots=({"contents": []},))
        repo.mark_created(f"old-{number}", tracking_codes=(f"TEST-{number}",), label_sha256="hash")
    (tmp_path / f"{reference} - {invoice}.pdf").write_bytes(b"%PDF-1.7 synthetic")
    assert len(archive.find_all_for_invoice(order_reference=reference, invoice_number=invoice)) == 1
    assert len(repo.list_parcel_evidence(invoice_id="demo", mode="LIVE")) == 6
    with pytest.raises(ValueError):
        repo.progress("demo")
    outstanding = list(ordered.items())[:15]
    for listing in case["listen"]:
        contexts = []
        matches = []
        for number, base in enumerate(listing["basis_je_paket"], 1):
            contents = pack_section(outstanding, base, number, matches)
            assert sum(item.quantity for item in contents) == base + listing["bonus_je_paket"][number - 1]
            contexts.append(PackingListContext(reference, invoice, "", number, len(listing["basis_je_paket"]),
                                               None, tuple(contents)))
        path = PackingListService().generate_pdf(tuple(contexts), output_dir=archive.packing_lists_dir)
        check_sections(path, len(contexts))
        if defer_first:
            matches.pop(0)
            defer_first = False
        for number, line, amount in matches:
            review.append(path, Match(documents.digest(path), (number + 1) // 2, (number - 1) % 2 + 1,
                                      number, line, amount, amount // 10), ordered)
    assert not outstanding
    return review, ordered


def check_sections(path, expected):
    import fitz

    with fitz.open(path) as pdf:
        assert sum(page.get_text().count("PACKLISTE") for page in pdf) == expected


def pack_section(outstanding, base, number, matches):
    contents = []
    remaining = base
    while remaining:
        line, quantity = outstanding.pop(0)
        amount = min(quantity, remaining)
        contents.append(PackingListItem(amount + amount // 10, f"Artikel {line}", f"SKU-{line}",
                                        f"{amount}+{amount // 10}"))
        matches.append((number, line, amount))
        remaining -= amount
        if amount < quantity:
            outstanding.insert(0, (line, quantity - amount))
    return contents


def demo_91(tmp_path, repo, reference="DEMO-91", invoice="RE"):
    store = Review(tmp_path, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
    ordered = {"line-0": 40, "line-1": 20, "line-2": 30, "line-3": 10}
    for ref, lines in ((reference, {"line-1": 10, "line-2": 30}), (reference + "-2", {"line-3": 10})):
        contents = tuple(PackingListItem(qty + qty // 10, line, line, f"{qty}+{qty // 10}")
                         for line, qty in lines.items())
        number = invoice if ref == reference else invoice + "-2"
        context = PackingListContext(ref, number, "", 1, 1, None, contents)
        path = PackingListService().generate_pdf((context,), output_dir=tmp_path)
        for line, qty in lines.items():
            match = Match(documents.digest(path), 1, 1, 1, line, qty, qty // 10, delivery=ref)
            store.append(path, match, ordered)
        copy = path.with_name(path.stem + "-Kopie.pdf")
        copy.write_bytes(path.read_bytes())
        with pytest.raises(ValueError):
            store.append(copy, match, ordered)
    return store, ordered
