from __future__ import annotations

import fitz
import pytest

from xw_office.services.plc.packing_list import PackingListContext, PackingListItem, PackingListService


def test_two_portrait_a6_packing_lists_share_one_landscape_a5_page(tmp_path) -> None:
    contexts = (
        PackingListContext(
            reference="21104",
            invoice_number="RE-21104",
            customer_name="Ada Example",
            package_number=1,
            package_count=2,
            weight_kg=0.41,
            items=(PackingListItem(quantity=22, display_quantity="20+2", name="Notenheft", sku="NH-1"),),
        ),
        PackingListContext(
            reference="21104",
            invoice_number="RE-21104",
            customer_name="Ada Example",
            package_number=2,
            package_count=2,
            weight_kg=0.32,
            items=(PackingListItem(quantity=1, name="Partitur", sku="PT-2"),),
        ),
    )

    pdf_path = PackingListService().generate_pdf(contexts, output_dir=tmp_path)

    assert pdf_path.name.startswith("21104 - RE-21104 - Packlisten - ")

    document = fitz.open(pdf_path)
    assert len(document) == 1
    assert document[0].rect.width == fitz.paper_size("a5")[1]
    assert document[0].rect.height == fitz.paper_size("a5")[0]
    text = document[0].get_text()
    assert text.count("PACKLISTE") == 2
    assert "PAKET 1 VON 2" in text
    assert "PAKET 2 VON 2" in text
    assert "20+2" in text
    assert "Notenheft" in text
    assert "Partitur" in text

    second_pdf_path = PackingListService().generate_pdf(contexts, output_dir=tmp_path)
    assert second_pdf_path != pdf_path
    assert pdf_path.is_file() and second_pdf_path.is_file()


def test_packing_list_compacts_rows_when_more_than_eight_items_are_assigned(tmp_path) -> None:
    items = tuple(PackingListItem(quantity=1, name=f"Artikel {number}", sku=f"XW-{number}") for number in range(1, 11))
    context = PackingListContext(
        reference="21104",
        invoice_number="RE-21104",
        customer_name="Ada Example",
        package_number=1,
        package_count=1,
        weight_kg=1.2,
        items=items,
    )

    pdf_path = PackingListService().generate_pdf((context,), output_dir=tmp_path)

    document = fitz.open(pdf_path)
    text = document[0].get_text()
    assert "Artikel 1" in text
    assert "Artikel 10" in text


def test_t05_reissue_is_separate_and_idempotent(tmp_path):
    import pytest
    from tests.unit.test_shipping_evidence import item, repository
    from xw_office.services.plc import shipment_documents

    repo = repository(tmp_path)
    scope = repo.scope("demo")
    contexts = (PackingListContext("DEMO", "RE", "", 1, 1, None, tuple(item() for _ in range(40))),)
    original = shipment_documents.packing(repo.ledger, scope, tmp_path, contexts)
    with pytest.raises(ValueError):
        shipment_documents.reissue(repo.ledger, scope, tmp_path, original.path, original.sha256)
    original.path.unlink()
    with pytest.raises(ValueError):
        shipment_documents.reissue(repo.ledger, repo.scope("other"), tmp_path, original.path, original.sha256)
    with pytest.raises(ValueError):
        shipment_documents.reissue(repo.ledger, scope, tmp_path, original.path, "wrong")
    copy = shipment_documents.reissue(repo.ledger, scope, tmp_path, original.path, original.sha256)
    assert copy == shipment_documents.reissue(repo.ledger, scope, tmp_path, original.path, original.sha256)
    assert not original.path.exists()
    assert not repo.ledger.jobs(scope)
    with fitz.open(copy.path) as pdf:
        assert pdf[0].get_text().count("NEUAUSGABE") == 2
        assert pdf[0].get_text().count("Bergklang") == 40
    with pytest.raises(ValueError):
        shipment_documents.original_for_print(repo.ledger, scope, copy.path)


@pytest.mark.parametrize("error", ["wrong_column", "wrong_row", "empty_half"])
def test_t04_reject_misplaced_text(tmp_path, monkeypatch, error):
    original = fitz.Page.insert_text

    def misplaced(page, point, text, *args, **kwargs):
        if text.startswith("Bergklang"):
            x, y = point
            if error == "wrong_column":
                point = (x + 25, y)
            elif error == "wrong_row":
                point = (x, y + 6)
            else:
                original(page, (x + page.rect.width / 2, y), text, *args, **kwargs)
        return original(page, point, text, *args, **kwargs)

    monkeypatch.setattr(fitz.Page, "insert_text", misplaced)
    with pytest.raises(ValueError, match="Druckbereich"):
        context = PackingListContext("DEMO", "RE", "", 1, 1, None, (PackingListItem(3, "Bergklang"),))
        PackingListService().generate_pdf((context,), output_dir=tmp_path)
    assert not list(tmp_path.glob("*.pdf"))
