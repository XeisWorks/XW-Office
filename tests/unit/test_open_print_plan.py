from xw_office.services.products.catalog import StockStatus
from xw_office.services.products.catalog import Product
from xw_office.services.products.print_decision import PieceBlock
from xw_office.ui.modules.rechnungen.open_invoice_overview import (
    PrintProductAggregate, guided_profiles, plan_guided_products, plan_open_print_products,
)


def test_guided_rejects_conflicting_print_plans_for_a_shared_sku() -> None:
    product = Product(id="pod", sku="POD", name="Titel", article_kind="pod")
    stock = StockStatus("POD", "Titel", False, 0, 0, 3)
    blocks = [PieceBlock("POD", "Titel", 1, product=product, stock_status=stock, print_profile_id=profile)
              for profile in ("A", "B")]
    assert guided_profiles(blocks) == {}
    assert guided_profiles(blocks[:1]) == {"POD": ("pod", stock)}


def test_guided_groups_same_output_before_allocating_shelf_and_print_quantity() -> None:
    rows = [PrintProductAggregate("POD", "Titel", str(i), 1) for i in range(4)]
    stock = StockStatus("POD", "Titel", False, 0, 0, 3)
    planned = plan_guided_products(rows, {"POD": ("pod", stock)})
    assert [r.quantity for r in planned] == [4, 0, 0, 0]
    assert [r.from_stock for r in planned] == [0, 0, 0, 0]
    assert plan_guided_products(planned, {"POD": ("pod", stock)}) == planned
    with_shelf = StockStatus("POD", "Titel", False, 1, 0, 3)
    planned = plan_guided_products(rows, {"POD": ("pod", with_shelf)})
    assert [r.from_stock for r in planned] == [1, 0, 0, 0]
    assert [r.quantity for r in planned] == [0, 3, 0, 0]
    assert all(r.on_hand == 1 for r in planned)


def test_guided_blocks_ambiguous_titles_and_keeps_variants_separate() -> None:
    rows = [PrintProductAggregate(sku, sku, "", 1) for sku in ("A", "B", "XW-010", "UNKNOWN")]
    profiles = {sku: ("pod", StockStatus(sku, sku, False, 0, 0, 3)) for sku in ("A", "B", "XW-010")}
    planned = plan_guided_products(rows, profiles)
    assert [r.quantity for r in planned] == [3, 3, 0, 0]
    assert [r.disposition for r in planned[2:]] == ["Prüfen", "Prüfen"]


def test_pod_stock_is_consumed_before_batch_print_and_next_demand_uses_remainder() -> None:
    products = [
        PrintProductAggregate("POD-1", "Titel", "", 3),
        PrintProductAggregate("POD-1", "Titel", "", 1),
    ]
    planned = plan_open_print_products(products, stock_by_sku={"POD-1": 2}, article_kind_by_sku={"POD-1": "pod"})
    assert planned[0].from_stock == 2
    assert planned[0].planned_for_other == 0
    assert planned[0].quantity == 3
    assert planned[1].from_stock == 1
    # The first POD line replenishes the two consumed copies with a three-copy
    # batch, leaving the second line with two genuinely unallocated copies.
    assert planned[1].planned_for_other == 0
    assert planned[1].quantity == 0


def test_guided_minimum_is_not_a_multiple() -> None:
    planned = plan_open_print_products(
        [PrintProductAggregate("POD", "Titel", "", 4)],
        stock_by_sku={"POD": 0}, article_kind_by_sku={"POD": "pod"}, minimum_by_sku={"POD": 3},
    )[0]
    assert planned.quantity == 4
    assert planned.ordered_quantity == 4
    rounded = plan_open_print_products(
        [PrintProductAggregate("POD", "Titel", "", 4)],
        stock_by_sku={"POD": 0}, article_kind_by_sku={"POD": "pod"}, minimum_by_sku={"POD": 3},
        multiples={"POD"},
    )[0]
    assert rounded.quantity == 6


def test_external_print_shortage_is_replenishment_without_local_print() -> None:
    planned = plan_open_print_products(
        [PrintProductAggregate("EXT-1", "Druckerei", "", 2)],
        stock_by_sku={"EXT-1": 1},
        article_kind_by_sku={"EXT-1": "external_print"},
    )[0]
    assert planned.from_stock == 1
    assert planned.quantity == 0
    assert planned.disposition == "nachbestellen"


def test_sequential_external_print_lines_show_stock_reserved_for_previous_lines() -> None:
    planned = plan_open_print_products(
        [
            PrintProductAggregate("EXT-2", "Druckerei", "", 2),
            PrintProductAggregate("EXT-2", "Druckerei", "", 2),
        ],
        stock_by_sku={"EXT-2": 3},
        article_kind_by_sku={"EXT-2": "external_print"},
    )
    assert planned[0].planned_for_other == 0
    assert planned[0].from_stock == 2
    assert planned[1].planned_for_other == 2
    assert planned[1].from_stock == 1
