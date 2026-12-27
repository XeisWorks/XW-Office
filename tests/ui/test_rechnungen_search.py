"""Search behavior and performance tests for RechnungenView."""
from __future__ import annotations

import time

from PySide6.QtWidgets import QToolButton

from tests.ui.rechnungen_fixture import register_invoice_test_services
from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.core.signals import AppSignals
from xw_office.services.sevdesk.invoice_client import InvoiceSummary
from xw_office.ui.modules.rechnungen.view import RechnungenView


def _build_container() -> Container:
    cfg = AppConfig()
    container = Container(cfg)
    container.register(AppSignals, lambda _: AppSignals())
    register_invoice_test_services(container)
    return container


def test_search_suggestions_cover_invoice_name_order(qtbot: object) -> None:
    container = _build_container()
    view = RechnungenView(container)
    qtbot.addWidget(view)

    view._summaries = [  # noqa: SLF001
        InvoiceSummary.model_validate(
            {
                "id": "1",
                "invoiceNumber": "RE-2026-1001",
                "contact_name": "Alpha Verlag GmbH",
                "order_reference": "12345",
            }
        ),
        InvoiceSummary.model_validate(
            {
                "id": "2",
                "invoiceNumber": "RE-2026-1002",
                "contact_name": "Beta Music",
                "order_reference": "67890",
            }
        ),
    ]
    view._rebuild_search_index()  # noqa: SLF001

    by_invoice = view._invoice_search_suggestions("re-2026-1001")  # noqa: SLF001
    by_name = view._invoice_search_suggestions("alpha")  # noqa: SLF001
    by_order = view._invoice_search_suggestions("12345")  # noqa: SLF001

    assert by_invoice
    assert by_name
    assert by_order
    assert "RE-2026-1001 - Alpha Verlag GmbH" in by_invoice
    assert "RE-2026-1001 - Alpha Verlag GmbH" in by_name
    assert "RE-2026-1001 - Alpha Verlag GmbH" in by_order


def test_search_suggestions_performance_large_dataset(qtbot: object) -> None:
    container = _build_container()
    view = RechnungenView(container)
    qtbot.addWidget(view)

    view._summaries = [  # noqa: SLF001
        InvoiceSummary.model_validate(
            {
                "id": str(i),
                "invoiceNumber": f"RE-2026-{10000 + i}",
                "contact_name": f"Firma {i}",
                "order_reference": str(900000 + i),
            }
        )
        for i in range(5000)
    ]
    view._rebuild_search_index()  # noqa: SLF001

    start = time.perf_counter()
    out = view._invoice_search_suggestions("firma 499")  # noqa: SLF001
    duration = time.perf_counter() - start

    assert out
    # Guard against UI-hang regressions: suggestion query should stay fast.
    assert duration < 0.12


def test_clear_button_restores_base_list_after_page_arrives_during_search(qtbot, monkeypatch) -> None:
    view = RechnungenView(_build_container())
    qtbot.addWidget(view)
    monkeypatch.setattr(view, "_hydrate_detail_for_selection", lambda *_args: None)
    draft = InvoiceSummary(id="1", status=100)
    recent = InvoiceSummary(id="2", invoiceNumber="RE-2", status=1000)
    search_hit = InvoiceSummary(id="3", invoiceNumber="RE-3", status=1000, order_reference="21568")

    view._apply_load_result_data(  # noqa: SLF001
        [draft.as_table_row()], [draft], False, 100, False, allow_background_prefetch=False
    )
    view._search.setText("#21568")  # noqa: SLF001
    view._search_active = True  # noqa: SLF001
    result = ([search_hit.as_table_row()], [search_hit], 100, "#21568", view._search_seq)  # noqa: SLF001
    view._on_search_result(result)  # noqa: SLF001
    view._active_load_status = None  # noqa: SLF001
    view._apply_load_result_data(  # noqa: SLF001
        [recent.as_table_row()], [recent], True, None, True, allow_background_prefetch=False
    )
    assert [invoice.id for invoice in view._summaries] == ["3"]  # noqa: SLF001
    assert view._open_offset == 1  # noqa: SLF001

    clear_button = view._search.findChild(QToolButton)  # noqa: SLF001
    assert clear_button is not None
    clear_button.click()
    view._on_search_result(result)  # noqa: SLF001
    assert view._search.text() == ""  # noqa: SLF001
    assert [invoice.id for invoice in view._summaries] == ["2", "1"]  # noqa: SLF001
    assert view._table.model().rowCount() == 2  # noqa: SLF001
    assert view._btn_more.isEnabled()  # noqa: SLF001


def test_failed_first_recent_page_can_be_retried(qtbot, monkeypatch) -> None:
    view = RechnungenView(_build_container())
    qtbot.addWidget(view)
    monkeypatch.setattr(view, "isVisible", lambda: True)
    starts = []
    monkeypatch.setattr(view, "_start_load", lambda **kwargs: starts.append(kwargs))
    view._search_active = True  # noqa: SLF001
    view._apply_load_result_data([], [], False, 100, False, allow_background_prefetch=False)  # noqa: SLF001
    view._on_load_finished()  # noqa: SLF001
    assert starts == [{"limit": 50}]

    view._on_load_error(RuntimeError("timeout"))  # noqa: SLF001
    view._on_load_finished()  # noqa: SLF001
    view._on_search("")  # noqa: SLF001
    assert view._btn_more.isEnabled()  # noqa: SLF001
    view._btn_more.click()  # noqa: SLF001
    assert starts == [{"limit": 50}, {}]
