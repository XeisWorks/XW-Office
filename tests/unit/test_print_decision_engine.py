from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import cast

import pytest

from xw_office.services.products.catalog import Product, ProductCatalogService
from xw_office.services.products.print_decision import (
    PieceBlock,
    PrintDecisionEngine,
    resolve_piece_print_config,
)
from xw_office.services.sevdesk.part_client import PartClient, SevdeskPart
from xw_office.services.wix.client import WixOrderItem


class _RepoStub:
    def __init__(self, data: dict[str, str]) -> None:
        self._data = data

    def get_value_json(self, key: str) -> str | None:
        return self._data.get(key)


def test_catalog_reloads_shared_product_settings_when_revision_changes() -> None:
    class VersionedRepo(_RepoStub):
        def __init__(self, data: dict[str, str]) -> None:
            super().__init__(data)
            self.revision = datetime(2026, 11, 1, tzinfo=timezone.utc)

        def get_value_json_with_updated_at(self, key: str) -> tuple[str | None, datetime]:
            return self.get_value_json(key), self.revision

    def product(path: str) -> str:
        return json.dumps(
            [{"sku": "SKU-REV", "name": "Revision test", "print_file_path": path,
              "print_profile_id": "noten_duplex"}]
        )

    repo = VersionedRepo({"inventory.products": product("C:/old.pdf")})
    catalog = ProductCatalogService(repo)  # type: ignore[arg-type]
    assert catalog.resolve_print_config("SKU-REV")["path"] == "C:/old.pdf"
    assert not catalog.reload_from_settings_if_changed()

    repo._data["inventory.products"] = product("C:/new.pdf")
    repo.revision = datetime(2026, 11, 2, tzinfo=timezone.utc)

    assert catalog.reload_from_settings_if_changed()
    assert catalog.resolve_print_config("SKU-REV")["path"] == "C:/new.pdf"
    assert not catalog.reload_from_settings_if_changed()


class _PartClientStub:
    def find_part_by_sku(self, _sku: str):
        return None

    def get_part_stock(self, _part_id: str) -> int:
        return 0


class _SnapshotPartClientStub:
    def get_cached_part_stock(self, part_id: str) -> int | None:
        return 9 if part_id == "part-1" else None

    def get_cached_part_by_sku(self, _sku: str):
        return None

    def get_part_stock(self, _part_id: str) -> int:
        raise AssertionError("piece rendering must not make an individual stock request")


class _RecordingPartClientStub(_PartClientStub):
    def __init__(self) -> None:
        self.reads: list[str] = []
        self.writes: list[tuple[str, int]] = []

    def get_part_stock(self, part_id: str) -> int:
        self.reads.append(part_id)
        return 7

    def set_part_stock(self, part_id: str, new_stock: int) -> None:
        self.writes.append((part_id, new_stock))


class _InventoryRecorderStub:
    def __init__(self, *, master_enabled: bool) -> None:
        self.master_enabled = master_enabled
        self.calls: list[dict[str, object]] = []

    def record_print_run(
        self,
        *,
        sku: str,
        qty_printed: int,
        new_stock: int | None = None,
        external_reference: str,
        idempotency_key: str = "",
    ) -> int:
        self.calls.append(
            {
                "sku": sku,
                "qty_printed": qty_printed,
                "new_stock": new_stock,
                "external_reference": external_reference,
                "idempotency_key": idempotency_key,
            }
        )
        return new_stock if new_stock is not None else 9


def _piece_with_part() -> PieceBlock:
    return PieceBlock(
        sku="XW-6-003",
        name="Test piece",
        qty_needed=2,
        product=Product(id="product-1", sku="XW-6-003", name="Test piece", sevdesk_part_id="part-1"),
    )


@pytest.mark.parametrize("master_enabled", [False, True])
def test_untracked_physical_print_skips_all_inventory_writes(master_enabled: bool) -> None:
    parts = _RecordingPartClientStub()
    catalog = ProductCatalogService()
    engine = PrintDecisionEngine(catalog, cast(PartClient, parts))
    inventory = _InventoryRecorderStub(master_enabled=master_enabled)
    piece = _piece_with_part()
    part = SevdeskPart(id="part-1", sku=piece.sku, stock_enabled=False)
    engine.link_print_article(piece, part)
    assert piece.product is not None and not piece.product.is_digital
    assert piece.stock_label == "Bestandsführung deaktiviert"
    assert engine.record_confirmed_print(piece, 2, inventory, operation_id="run-1") is None
    assert not parts.reads and not parts.writes and not inventory.calls
    stored = catalog.resolve_sku(piece.sku)
    assert stored is not None and not stored.is_digital


def test_confirmed_print_uses_hub_ledger_as_master_and_skips_sevdesk_write() -> None:
    part_client = _RecordingPartClientStub()
    engine = PrintDecisionEngine(ProductCatalogService(), cast(PartClient, part_client))
    inventory = _InventoryRecorderStub(master_enabled=True)

    new_stock = engine.record_confirmed_print(
        _piece_with_part(), 2, inventory, operation_id="operation-42", invoice_ref="INV-42"
    )

    assert new_stock == 9
    assert part_client.reads == []
    assert part_client.writes == []
    assert inventory.calls == [{
        "sku": "XW-6-003",
        "qty_printed": 2,
        "new_stock": None,
        "external_reference": "product-print:operation-42:invoice:INV-42",
        "idempotency_key": "product-print:operation-42",
    }]


def test_confirmed_print_keeps_sevdesk_writer_in_shadow_and_mirrors_claim_id() -> None:
    part_client = _RecordingPartClientStub()
    engine = PrintDecisionEngine(ProductCatalogService(), cast(PartClient, part_client))
    inventory = _InventoryRecorderStub(master_enabled=False)

    new_stock = engine.record_confirmed_print(
        _piece_with_part(), 2, inventory, operation_id="operation-43"
    )

    assert new_stock == 9
    assert part_client.reads == ["part-1"]
    assert part_client.writes == [("part-1", 9)]
    assert inventory.calls == [{
        "sku": "XW-6-003",
        "qty_printed": 2,
        "new_stock": 9,
        "external_reference": "product-print:operation-43",
        "idempotency_key": "product-print:operation-43",
    }]


def test_bundled_legacy_unreleased_alias_resolves_canonical_title_and_owner() -> None:
    catalog = ProductCatalogService()

    resolution = catalog.resolve_unreleased_title("Aber dich")

    assert resolution.is_resolved
    assert resolution.canonical_name == "Aber dich - Vorstellung"
    assert resolution.owner == "XeisWorks"
    assert resolution.method == "alias"


def test_cached_piece_is_refreshed_from_same_title_specific_print_config(tmp_path) -> None:
    pdf_path = tmp_path / "Vielen Dank fuer die Blumen.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 test")
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-010",
                        "name": "Diverse Noten",
                        "print_file_path": "",
                        "print_profile_id": "",
                        "print_plan": [],
                        "title_print_configs": {
                            "Vielen Dank für die Blumen": {
                                "path": str(pdf_path),
                                "profile_id": "",
                                "print_plan": [{"range": "Alle Seiten", "profile_id": "noten_a5"}],
                            }
                        },
                    }
                ],
                ensure_ascii=False,
            )
        }
    )
    cached_piece = PieceBlock(
        sku="xw-010",
        name="Vielen Dank fur die Blumen",
        qty_needed=1,
    )

    resolved = resolve_piece_print_config(ProductCatalogService(repo), cached_piece)

    assert resolved is cached_piece
    assert resolved.name == "Vielen Dank für die Blumen"
    assert resolved.print_file_path == pdf_path
    assert resolved.print_plan == [{"range": "Alle Seiten", "profile_id": "noten_a5"}]
    assert resolved.has_direct_print_config is True


def test_piece_block_uses_new_repo_print_config_for_title_specific_entry(tmp_path) -> None:
    pdf_path = tmp_path / "song-a.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 test")
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-010",
                        "name": "Basisprodukt",
                        "print_file_path": "",
                        "print_profile_id": "",
                        "print_plan": [],
                        "title_print_configs": {
                            "Song A": {
                                "path": str(pdf_path),
                                "profile_id": "noten_a4_duplex",
                                "print_plan": [
                                    {"range": "1-2", "profile_id": "canon_brochure_mono"}
                                ],
                            }
                        },
                    }
                ],
                ensure_ascii=False,
            )
        }
    )

    engine = PrintDecisionEngine(ProductCatalogService(repo), _PartClientStub())
    blocks = engine.get_piece_blocks(
        [WixOrderItem(sku="XW-010", name="Song A", qty=1, is_unreleased=True)]
    )

    assert len(blocks) == 1
    block = blocks[0]
    assert block.print_file_path is not None
    assert str(block.print_file_path) == str(pdf_path)
    assert block.print_profile_id == "noten_a4_duplex"
    assert block.print_plan == [{"range": "1-2", "profile_id": "canon_brochure_mono"}]
    assert block.has_direct_print_config is True


def test_piece_blocks_use_stock_snapshot_without_individual_stock_requests() -> None:
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-4-001",
                        "name": "Etuede A",
                        "sevdesk_id": "part-1",
                        "is_digital": False,
                    }
                ]
            )
        }
    )

    blocks = PrintDecisionEngine(
        ProductCatalogService(repo),
        _SnapshotPartClientStub(),  # type: ignore[arg-type]
    ).get_piece_blocks([WixOrderItem(sku="XW-4-001", name="Etuede A", qty=2)])

    assert blocks[0].stock_status is not None
    assert blocks[0].stock_status.on_hand == 9


def test_cached_part_lookup_keeps_runtime_sevdesk_part_type_available() -> None:
    class CachedPartClient:
        def get_cached_part_by_sku(self, sku: str) -> SevdeskPart | None:
            if sku != "XW-1201":
                return None
            return SevdeskPart(id="part-1201", sku=sku, name="Testnoten", stock_qty=8)

    status = PrintDecisionEngine(
        ProductCatalogService(),
        CachedPartClient(),  # type: ignore[arg-type]
    )._fetch_stock_by_sku_safe("XW-1201")

    assert status is not None
    assert status.sku == "XW-1201"
    assert status.on_hand == 8


def test_title_overrides_for_sku_lists_saved_title_specific_plans() -> None:
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-6612",
                        "name": "Standardtitel",
                        "print_file_path": "C:/pdfs/default.pdf",
                        "print_profile_id": "noten_simplex",
                        "print_plan": [],
                        "title_print_configs": {
                            "Song A": {
                                "path": "C:/pdfs/a.pdf",
                                "profile_id": "noten_duplex",
                                "print_plan": [],
                            },
                            "Song B": {
                                "path": "C:/pdfs/b.pdf",
                                "profile_id": "brochure_mono",
                                "print_plan": [],
                            },
                        },
                    }
                ],
                ensure_ascii=False,
            )
        }
    )

    catalog = ProductCatalogService(repo)

    assert catalog.title_overrides_for_sku("xw-6612") == ["Song A", "Song B"]
    assert catalog.title_overrides_for_sku("XW-UNKNOWN") == []


def test_piece_block_uses_legacy_normalized_title_matching(tmp_path) -> None:
    pdf_path = tmp_path / "die-ungewoehnliche.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 test")
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-4513",
                        "name": "Die Ungewoehnliche",
                        "print_file_path": "",
                        "print_profile_id": "",
                        "print_plan": [],
                        "title_print_configs": {
                            "Die Ungewöhnliche": {
                                "path": str(pdf_path),
                                "profile_id": "noten_a4_duplex",
                                "print_plan": [
                                    {"range": "Alle Seiten", "profile_id": "noten_a4_duplex"}
                                ],
                            }
                        },
                    }
                ],
                ensure_ascii=False,
            )
        }
    )

    engine = PrintDecisionEngine(ProductCatalogService(repo), _PartClientStub())
    blocks = engine.get_piece_blocks([WixOrderItem(sku="XW-4513", name="Die Ungewohnliche", qty=1)])

    assert len(blocks) == 1
    block = blocks[0]
    assert block.print_file_path is not None
    assert str(block.print_file_path) == str(pdf_path)
    assert block.print_profile_id == "noten_a4_duplex"
    assert block.print_plan == [{"range": "Alle Seiten", "profile_id": "noten_a4_duplex"}]


def test_xw_010_fuzzy_title_resolves_matching_unreleased_pdf(tmp_path) -> None:
    folder = tmp_path / "17 Unreleased" / "01 BH"
    folder.mkdir(parents=True)
    default_pdf = folder / "Gabriellas Song BH.pdf"
    matched_pdf = folder / "Jubelkl\u00e4nge BH.pdf"
    default_pdf.write_bytes(b"%PDF-1.4 default")
    matched_pdf.write_bytes(b"%PDF-1.4 matched")
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-010",
                        "name": "Diverse Noten unveroeffentlicht",
                        "print_file_path": str(default_pdf),
                        "print_profile_id": "noten_a4_duplex",
                        "print_plan": [{"range": "Alle Seiten", "profile_id": "noten_a4_duplex"}],
                        "title_print_configs": {},
                    }
                ]
            )
        }
    )

    engine = PrintDecisionEngine(ProductCatalogService(repo), _PartClientStub())
    blocks = engine.get_piece_blocks(
        [WixOrderItem(sku="XW-010", name="Junelkl\u00e4nge Marsch", qty=1, is_unreleased=True)]
    )

    assert len(blocks) == 1
    assert blocks[0].name == "Jubelkl\u00e4nge"
    assert blocks[0].print_file_path == matched_pdf
    assert blocks[0].print_profile_id == "noten_a4_duplex"


def test_xw_010_expands_multiline_titles_and_uses_canonical_title_configs(tmp_path) -> None:
    gabriellas_pdf = tmp_path / "Gabriellas Song BH.pdf"
    augen_pdf = tmp_path / "In deinen Augen BH.pdf"
    gabriellas_pdf.write_bytes(b"%PDF-1.4 gabriellas")
    augen_pdf.write_bytes(b"%PDF-1.4 augen")
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-010",
                        "name": "Diverse Noten unveroeffentlicht",
                        "print_file_path": "",
                        "print_profile_id": "noten_a4_duplex",
                        "print_plan": [{"range": "Alle Seiten", "profile_id": "noten_a4_duplex"}],
                        "title_print_configs": {
                            "Gabriellas Song": {
                                "path": str(gabriellas_pdf),
                                "profile_id": "noten_simplex",
                            },
                            "In deinen Augen": {
                                "path": str(augen_pdf),
                                "profile_id": "noten_duplex",
                            },
                        },
                    }
                ]
            )
        }
    )

    blocks = PrintDecisionEngine(ProductCatalogService(repo), _PartClientStub()).get_piece_blocks(
        [
            WixOrderItem(
                sku="XW-010",
                name="Gabriellas Song\nIn deinen Augen",
                qty=2,
                is_unreleased=True,
                custom_piece_titles=["da Blechhauf'n - Gabriella's Song", "In deinen Augen"],
            )
        ]
    )

    assert [
        (block.name, block.qty_needed, block.print_file_path, block.print_profile_id)
        for block in blocks
    ] == [
        ("Gabriellas Song", 1, gabriellas_pdf, "noten_simplex"),
        ("In deinen Augen", 1, augen_pdf, "noten_duplex"),
    ]


def test_xw_010_expands_slash_separated_titles_like_legacy(tmp_path) -> None:
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [{"sku": "XW-010", "name": "Diverse Noten", "title_print_configs": {}}]
            )
        }
    )
    engine = PrintDecisionEngine(ProductCatalogService(repo), _PartClientStub())

    blocks = engine.get_piece_blocks(
        [
            WixOrderItem(
                sku="XW-010",
                name="Werk A/Werk B",
                qty=2,
                is_unreleased=True,
                custom_piece_titles=["Werk A/Werk B"],
            )
        ]
    )

    assert [(block.name, block.qty_needed) for block in blocks] == [
        ("Werk A", 1),
        ("Werk B", 1),
    ]


def test_xw_010_ignores_blechhaufn_label_and_keeps_title_specific_profiles(tmp_path) -> None:
    chandelier_pdf = tmp_path / "chandelier.pdf"
    lieb_pdf = tmp_path / "ich-hab-dich-lieb.pdf"
    chandelier_pdf.write_bytes(b"%PDF-1.4 chandelier")
    lieb_pdf.write_bytes(b"%PDF-1.4 lieb")
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-010",
                        "name": "Diverse Noten unveroeffentlicht",
                        "title_print_configs": {
                            "Chandelier": {
                                "path": str(chandelier_pdf),
                                "profile_id": "noten_simplex",
                            },
                            "Ich hab dich lieb": {
                                "path": str(lieb_pdf),
                                "profile_id": "noten_duplex",
                            },
                        },
                    }
                ]
            )
        }
    )

    blocks = PrintDecisionEngine(ProductCatalogService(repo), _PartClientStub()).get_piece_blocks(
        [
            WixOrderItem(
                sku="XW-010",
                name="Chandelier\nBlechhaufn:\nIch hab dich lieb",
                qty=2,
                is_unreleased=True,
                custom_piece_titles=["Chandelier", "Blechhaufn:", "Ich hab dich lieb"],
            )
        ]
    )

    assert [
        (block.name, block.qty_needed, block.print_file_path, block.print_profile_id)
        for block in blocks
    ] == [
        ("Chandelier", 1, chandelier_pdf, "noten_simplex"),
        ("Ich hab dich lieb", 1, lieb_pdf, "noten_duplex"),
    ]


def test_xw_010_unknown_title_does_not_fall_back_to_unrelated_default_pdf(tmp_path) -> None:
    default_pdf = tmp_path / "Gabriellas Song BH.pdf"
    default_pdf.write_bytes(b"%PDF-1.4 default")
    repo = _RepoStub(
        {
            "inventory.products": json.dumps(
                [
                    {
                        "sku": "XW-010",
                        "name": "Diverse Noten unveroeffentlicht",
                        "print_file_path": str(default_pdf),
                        "print_profile_id": "noten_a4_duplex",
                        "print_plan": [{"range": "Alle Seiten", "profile_id": "noten_a4_duplex"}],
                        "title_print_configs": {},
                    }
                ]
            )
        }
    )

    catalog = ProductCatalogService(repo)

    assert catalog.resolve_print_config("XW-010", title="Vollkommen anderer Titel") == {}
