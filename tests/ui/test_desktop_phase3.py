"""Phase 3 native finance screenshots and semantic contrast checks; no external writes."""
from datetime import date
from decimal import Decimal
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import QTabWidget, QScrollArea

from tests.ui.test_calculation_view import _ContainerStub as CommissionContainer
from tests.ui.test_expense_review_view import _ContainerStub as ExpenseContainer
from tests.ui.test_payment_clearing_view import _candidate
from xw_office.core.config import AppConfig
from xw_office.core.container import Container
from xw_office.services.clearing import MatchStatus, PaymentClearingService
from xw_office.services.expenses.service import BankExpenseRow
from xw_office.services.plc.statistics import PlcStatisticsService
from xw_office.services.statistics import StatisticsService, StatsSummary, MonthlyRevenue
from xw_office.services.commission.service import (CommissionRunResult, CommissionPeriod, CommissionSummary, CategoryBreakdownRow, ProductBreakdownRow)
from xw_office.services.plc.statistics import PlcPeriodStatistics, PlcCountryStatistics
from xw_office.ui.modules.calculation.view import CalculationView
from xw_office.ui.modules.expense_review.view import ExpenseReviewView
from xw_office.ui.modules.mollie.view import MollieView
from xw_office.ui.modules.payment_clearing.view import PaymentClearingView
from xw_office.ui.modules.statistics.view import StatisticsView
from xw_office.ui.modules.statistics.plc_view import PlcStatisticsView
from xw_office.ui.modules.statistics.web_analytics import WebAnalyticsView
from xw_office.ui.modules.taxes.view import TaxesView, UvaService, OssService
from xw_office.ui.theme import apply_app_theme
from xw_office.ui.widgets.actions import ActionButton


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows screenshots")
def test_phase3_finance_workspaces(qtbot, qapp, monkeypatch, tmp_path):
    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase3")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    container = Container(AppConfig())
    container.register(PaymentClearingService, lambda _: PaymentClearingService())
    container.register(StatisticsService, lambda _: StatisticsService())
    plc = MagicMock(spec=PlcStatisticsService)
    plc.load.return_value = ()
    container.register(PlcStatisticsService, lambda _: plc)
    for service in (UvaService, OssService):
        fake = MagicMock(spec=service)
        fake.describe_capabilities.return_value = "Synthetische Pruefung - keine externe Abgabe."
        container.register(service, lambda _, fake=fake: fake)
    monkeypatch.setattr(MollieView, "reload", lambda *args, **kwargs: None)
    monkeypatch.setattr(ExpenseReviewView, "_load_cached_then_sync", lambda *args, **kwargs: None)
    monkeypatch.setattr(ExpenseReviewView, "_poll_cache", lambda *args, **kwargs: None)
    monkeypatch.setattr("xw_office.ui.modules.expense_review.view.QSettings", lambda *_: QSettings(
        str(tmp_path / "expense.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(CalculationView, "_load_articles", lambda *_: None)
    monkeypatch.setattr(CalculationView, "_run_musikheroes", lambda *args, **kwargs: None)
    monkeypatch.setattr(WebAnalyticsView, "_load", lambda *_: None)
    monkeypatch.setattr(PlcStatisticsView, "_load", lambda *_: None)
    expense = ExpenseReviewView(ExpenseContainer())
    expense._populate(expense._table, [BankExpenseRow(str(i), date(2026, 11, 1), "Testlieferant",
        "Synthetischer Verwendungszweck", Decimal("-123.45"), "EUR") for i in range(10)])
    clearing = PaymentClearingView(container)
    clearing._candidates = [_candidate(t.value, t) for t in (MatchStatus.READY, MatchStatus.MANUAL, MatchStatus.ERROR, MatchStatus.BOOKED)]
    clearing._refresh_table(update_summary=True)
    clearing._set_running(False)
    mollie = MollieView(container)
    mollie._on_result([{"Ref":"TEST-01", "Kunde":"Testkunde", "Betrag":"19,90 EUR", "Status":"authorized", "Hinweis":"Synthetisch", "Mark.":"-"}])
    taxes = TaxesView(container)
    stats = StatisticsView(container)
    commission = CalculationView(CommissionContainer())
    profile = commission._commission_service.get_profile("musikheroes")
    commission_result = CommissionRunResult(profile, CommissionPeriod(date(2026, 11, 1), date(2026, 11, 30), "month", date(2026, 11, 30)),
        CommissionSummary(total_net_quantity=19, total_net_amount=152.40, total_gross_amount=182.88),
        [ProductBreakdownRow("TEST-01", "Langer Testproduktname", net_quantity=12, net_amount=96.00), ProductBreakdownRow("TEST-02", "Testartikel", net_quantity=7, net_amount=56.40)],
        [CategoryBreakdownRow("MusikHeroes", 19, 152.40, 182.88)], [], [], {})
    commission._populate_category_table(commission_result)
    commission._populate_product_table(commission_result)
    commission._commission_status.setText("Synthetische Monatsabrechnung")
    analytics = stats.findChild(WebAnalyticsView)
    analytics._on_loaded({"period":{"label":"Testmonat"},"generatedAt":"2026-11-30", "analytics":{"orderCount": 27, "deliveryCount": 21, "revenue":1490.25, "averageOrderValue":55.20, "medianPaymentHours":2.5, "averagePublishHours":3.4,"countries":[{"label":"AT", "count":27, "share":100}]}})
    plc_view = stats.findChild(PlcStatisticsView)
    plc_view._on_loaded((PlcPeriodStatistics("week", "Woche", "Testwoche", 4, 4, Decimal("2.4"), Decimal("21.00"), (PlcCountryStatistics("AT", "Austria", 4, 4, Decimal("2.4"), Decimal("21.00")),)),))
    cases = [("ausgaben", expense), ("clearing", clearing), ("mollie", mollie), ("steuern", taxes), ("statistik", stats), ("provisionen", commission)]
    try:
        for label, widget in cases:
            qtbot.addWidget(widget)
            for width, height in ((1380, 960), (1060, 680)):
                widget.resize(width, height)
                widget.show()
                if widget is stats:
                    qtbot.waitUntil(lambda: stats._worker is None)
                    stats._on_loaded(StatsSummary(37, 29, 8, 1490.25, [MonthlyRevenue("2026-10", 690.25, 17), MonthlyRevenue("2026-11", 800.0, 20)], "mock"))
                if widget is mollie:
                    mollie._table.selectRow(0)
                qtbot.wait(55)
                assert widget.width() <= width
                assert widget.height() <= height
                assert widget.grab().save(str(output / f"{label}-{width}{suffix}.png"))
                assert all(not b.icon().isNull() for b in widget.findChildren(ActionButton))
                if widget in (taxes, stats):
                    tabs = widget.findChild(QTabWidget)
                    for i in range(1, tabs.count()):
                        tabs.setCurrentIndex(i)
                        qtbot.wait(30)
                        assert widget.grab().save(str(output / f"{label}-{i}-{width}{suffix}.png"))
                    tabs.setCurrentIndex(0)
            widget.hide()
        # Confirm local-only selection and actual viewport/keyboard behavior.
        clearing.show()
        clearing._select_all_btn.click()
        assert {c.candidate_id for c in clearing._candidates if c.selected} == {MatchStatus.READY.value}
        clearing._clear_selection_btn.click()
        assert not any(c.selected for c in clearing._candidates)
        clearing.activateWindow()
        clearing._search.setFocus()
        focused = clearing.focusWidget()
        assert focused is clearing._search or (focused is not None and clearing._search.isAncestorOf(focused))
        taxes.show()
        tax_scroll = taxes.findChild(QTabWidget).currentWidget()
        assert isinstance(tax_scroll, QScrollArea)
        assert tax_scroll.verticalScrollBar().maximum() > 0
        tax_scroll.verticalScrollBar().setValue(tax_scroll.verticalScrollBar().maximum())
        assert tax_scroll.verticalScrollBar().value() > 0
        taxes.hide()
        # Look up semantic row without depending on the sort order.
        model = clearing._table.model()
        index = next(model.index(i, clearing.COL_STATUS) for i in range(model.rowCount())
                     if model.index(i, clearing.COL_STATUS).data() == MatchStatus.MANUAL.value)
        assert index.data(Qt.ItemDataRole.BackgroundRole) is None
        dark_fg = index.data(Qt.ItemDataRole.ForegroundRole).color().name()
        assert dark_fg == "#efc478"
        apply_app_theme(qapp, "light_gold")
        clearing.show()
        qtbot.wait(50)
        assert index.data(Qt.ItemDataRole.ForegroundRole).color().name() == "#8a5200"
        assert clearing.grab().save(str(output / f"clearing-light{suffix}.png"))
    finally:
        for _, widget in cases:
            widget.hide()
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])

@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows screenshots")
def test_phase3_finance_dialogs(qtbot, qapp, monkeypatch, tmp_path):
    from xw_office.services.invoice_collection.connections import ConnectionRepository
    from xw_office.services.expenses.xw_flow_expense_client import XwFlowExpenseClient
    from xw_office.services.expenses.service import DEFAULT_EXPENSE_POSITIONS
    from xw_office.ui.modules.expense_review.invoice_collector_dialog import InvoiceCollectorDialog
    from xw_office.ui.modules.expense_review.manual_expense_dialog import ManualExpenseDialog

    previous = qapp.styleSheet(), qapp.palette(), qapp.property("xwDesktopTheme")
    apply_app_theme(qapp, "dark_gold")
    output = Path(".tmp/phase3")
    output.mkdir(parents=True, exist_ok=True)
    suffix = os.environ.get("XW_INVOICE_SCREENSHOT_SUFFIX", "")
    monkeypatch.setattr("xw_office.ui.modules.expense_review.invoice_collector_dialog.QSettings", lambda *_: QSettings(
        str(tmp_path / "collector.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr("xw_office.ui.modules.expense_review.invoice_collector_dialog.default_invoice_target_dir", lambda: tmp_path / "dummy-target")
    collector = InvoiceCollectorDialog(tenant_id="xw", connection_repository=ConnectionRepository(tmp_path / "connections.sqlite3"))
    collector._folder.setText(r"C:\Testdaten\Belege")
    client = MagicMock(spec=XwFlowExpenseClient)
    manual = ManualExpenseDialog(client, "xw", list(DEFAULT_EXPENSE_POSITIONS))
    try:
        for label, dialog in (("rechnungsabruf", collector), ("ausgabe-neu", manual)):
            qtbot.addWidget(dialog)
            dialog.resize(600, 430) if dialog is manual else dialog.resize(950, 680)
            dialog.show()
            qtbot.wait(60)
            assert dialog.width() <= 950
            assert dialog.height() <= 680
            assert dialog.grab().save(str(output / f"{label}{suffix}.png"))
            dialog.reject()
        assert not client.mock_calls
    finally:
        collector.hide()
        manual.hide()
        qapp.setStyleSheet(previous[0])
        qapp.setPalette(previous[1])
        qapp.setProperty("xwDesktopTheme", previous[2])
