"""Historical order reconciliation through the native shipment workspace."""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from tests.ui.test_shipping_keyboard import capture, display as display
from tests.ui.test_shipping_workspace import workspace
from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.services.wix.client import WixOrdersClient
from xw_office.ui.modules.rechnungen.review_confirmation import ReviewConfirmation
from xw_office.ui.theme import apply_app_theme


def capture_review(qtbot, monkeypatch, history, display):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QInputDialog
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("1,1,1,10,1", True))
    Path(".tmp/shipping").mkdir(parents=True, exist_ok=True)
    original_exec = ReviewConfirmation.exec
    previews = []

    def inspect_confirmation(preview):
        def confirm():
            if not preview.isVisible():
                return
            if not preview.confirm.isEnabled():
                QTimer.singleShot(10, confirm)
                return
            previews.append(preview.content.toPlainText())
            preview.grab().save(".tmp/shipping/document-section.png")
            preview.confirm.click()

        QTimer.singleShot(10, confirm)
        QTimer.singleShot(5000, preview.reject)
        return original_exec(preview)

    monkeypatch.setattr(ReviewConfirmation, "exec", inspect_confirmation)
    results = []

    def inspect_review(review):
        review.setFixedSize(*display[1])
        review.show()
        qtbot.waitUntil(lambda: review.table.rowCount() == 22)
        assert review.table.item(0, 4).text() == "10"
        review.source.setCurrentIndex(review.source.count() - 1)
        review.match.click()
        qtbot.waitUntil(lambda: history._worker is None)
        observed = [[int(review.table.item(row, col).text()) for col in range(1, 5)]
                    for row in range(review.table.rowCount())]
        results.append((observed, review.source.currentText()))
        assert "310 ohne Zuordnung" in review.status.text()
        assert review.status.height() >= review.status.heightForWidth(review.status.width())
        assert review.table.horizontalScrollBar().maximum() == 0
        assert review.match.isVisible() and review.release.isVisible()
        capture(review, display, "altfall")
        review.table.scrollToBottom()
        assert review.table.visualItemRect(review.table.item(21, 4)).bottom() < review.table.viewport().height()
        capture(review, display, "altfall-rest")
        review.reject()

    monkeypatch.setattr(ArticleReview, "exec", inspect_review)
    history._review.click()
    assert len(previews) == 1 and "SKU-line-0" in previews[0]
    return results[0]


def _check_legacy_history(history, display):
    assert len(history._entries) == 6
    assert history._list.count() == 6 and history._package.count() == 0
    assert all("Labelvorgang" in history._list.item(i).text() for i in range(6))
    for i in range(6):
        assert history._entries[i].available_codes[0] in history._list.item(i).text()
    assert "Keine Paketzuordnung" in history._details.toPlainText()
    assert "Paket 0" not in history._details.toPlainText()
    assert not history._confirm.isVisible()
    assert len(history._files) == 4
    history._search.setText("DEMO-5-3")
    assert history._list.count() == 1
    assert history._label.isVisible() and history._label.text() == "Sammellabel"
    assert not history._code.isVisible() and not history._copy.isVisible()
    history._search.clear()
    assert history._list.count() == 6
    assert history._details.horizontalScrollBar().maximum() == 0
    capture(history.window(), display, "legacy-labels")


def test_t15_review_from_history(qtbot, monkeypatch, tmp_path, display):
    from xw_office.services.wix.order_cache import WixOrderCache
    from tests.shipping_history import historical_case

    first = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED")
    repo = first._container.resolve(PlcShipmentRepository)
    qtbot.waitUntil(lambda: first._history._worker is None)
    first.reject()
    store, ordered = historical_case(tmp_path, repo, ("42", "RE-DEMO-42"), defer_first=True)
    client = WixOrdersClient(order_cache=WixOrderCache(tmp_path / "cache.sqlite"))
    monkeypatch.setattr(client, "has_credentials", lambda: True)
    monkeypatch.setattr(client, "_cache_scope", lambda: ("demo", "demo"))
    monkeypatch.setattr(client, "resolve_order_summary", lambda *_: pytest.fail("Unexpected network lookup"))
    dialog = workspace(qtbot, monkeypatch, tmp_path, client=client)
    assert dialog._context.order_id == "DEMO-15"
    assert [item.qty for item in dialog._packing_items] == list(ordered.values())
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    dialog.resize(*display[1])
    dialog._tabs.setCurrentIndex(1)
    _check_legacy_history(history, display)
    assert not any(dialog._packing_open_quantities)
    assert not dialog._step.isEnabled() and not dialog._packing_print_btn.isEnabled()
    observed, source = capture_review(qtbot, monkeypatch, history, display)
    assert len(observed) == 22
    assert [sum(col) for col in zip(*observed)] == [590, 280, 28, 310]
    assert sum(row[-1] > 0 for row in observed) == 7
    before = store.read()
    path = dialog._label_archive.packing_lists_dir / source
    import fitz
    with fitz.open(path) as pdf:
        assert "SKU-line-0" in pdf[0].get_text()
    assert before[-1].line_id == "line-0"
    copy = path.with_name(path.stem + "-Kopie.pdf")
    copy.write_bytes(path.read_bytes())
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    assert len(history._files) == 5
    assert store.read() == before
    assert not repo.ledger.jobs(repo.scope("demo"))
    assert not dialog._release_id
    dialog.reject()
    reopened = workspace(qtbot, monkeypatch, tmp_path, client=client)
    qtbot.waitUntil(lambda: reopened._history._worker is None)
    assert len(reopened._history._entries) == 6
    assert len(reopened._history._files) == 5
    assert not any(reopened._packing_open_quantities)
    assert not reopened._packing_print_btn.isEnabled()
    assert not reopened._send_btn.isEnabled()
    assert not reopened._step.isEnabled()
    assert not reopened._release_id
    assert store.read() == before
    assert not repo.ledger.jobs(repo.scope("demo"))


@pytest.mark.parametrize("legacy", [None, '{"orders":{"42":{"line-0":90}}}'])
def test_t10_demo_91_conflicting_progress(qtbot, monkeypatch, tmp_path, legacy):
    from tests.shipping_history import demo_91
    from xw_office.services.plc.partial_fulfillment import PartialFulfillmentStore
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    first = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED")
    repo = first._container.resolve(PlcShipmentRepository)
    qtbot.waitUntil(lambda: first._history._worker is None)
    first.reject()
    store, ordered = demo_91(first._label_archive.packing_lists_dir, repo, "42", "RE-DEMO-42")
    (tmp_path / "42 - RE-DEMO-42.pdf").write_bytes(b"synthetic early label")
    monkeypatch.setattr(PartialFulfillmentStore, "_read_local", lambda _: legacy)
    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=4, quantities=list(ordered.values()))
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    assert len(dialog._history._files) == 5
    assert not any(dialog._packing_open_quantities)
    assert not dialog._step.isEnabled() and not dialog._packing_print_btn.isEnabled()
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: review.table.rowCount() == 4)
    assert "100 bestellt · 50 Basis und 5 Gratis auf Listen · 50 ohne Zuordnung" in review.status.text()
    assert review.source.count() == 4
    assert len(store.read()) == 3
    assert not repo.progress("demo")[0]
    assert not repo.ledger.jobs(repo.scope("demo"))
    assert not dialog._release_id
    assert dialog._partial_fulfillments._read_local() == legacy


def test_t10_save_correction_keeps_selected_line(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QInputDialog
    from tests.shipping_history import demo_91
    from tests.ui.test_shipping_workspace import pause_first_call
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=4, quantities=[40, 20, 30, 10])
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    store, _ = demo_91(dialog._label_archive.packing_lists_dir, repo, "42", "RE-DEMO-42")
    history._reload()
    qtbot.waitUntil(lambda: history._worker is None)
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: history._worker is None and review.match.isEnabled())
    entry = next(item for item in store.read() if item.line_id == "line-2")
    review.source.setCurrentIndex(next(i for i, (path, _) in enumerate(review.files) if path.name == entry.filename))
    review.table.selectRow(2)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("1,1,1,30,3,Beleg korrigiert,42", True))
    monkeypatch.setattr(review, "_confirm", lambda *_: True)
    started, release = pause_first_call(monkeypatch, review.store, "append")
    review.match.click()
    qtbot.waitUntil(started.is_set)
    try:
        assert not review.match.isEnabled() and not review.release.isEnabled()
        assert not review.source.isEnabled() and not review.table.isEnabled()
        assert not review.close_action.isEnabled()
        assert "Änderung wird gespeichert" in review.status.text()
        qtbot.keyClick(review, Qt.Key.Key_Escape)
        assert review.isVisible()
    finally:
        release.set()
    qtbot.waitUntil(lambda: history._worker is None)
    assert review.table.currentRow() == 2
    assert "Beleg korrigiert" in review.table.item(2, 2).toolTip()
    assert review.match.isEnabled() and review.release.isEnabled()
    assert review.close_action.isEnabled()
    assert "50 Basis und 5 Gratis" in review.status.text()
    assert not repo.progress("demo")[0] and not repo.ledger.jobs(repo.scope("demo"))
    assert not dialog._release_id


def test_t14_review_confirmation_escape(qtbot, tmp_path, qapp):

    apply_app_theme(qapp, "light_gold")
    title = "Bergklang " * 120
    dialog = ReviewConfirmation(None, tmp_path / "demo.pdf", "0" * 64, title)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.confirm.isEnabled()
    dialog.show_section("PAKET 1 VON 1\n" + title)
    assert dialog.assignment.toPlainText() == title
    assert dialog.assignment.verticalScrollBar().maximum() > 0
    assert dialog.confirm.isEnabled()
    dialog.confirm.setFocus()
    qtbot.keyClick(dialog.confirm, Qt.Key.Key_Return)
    assert dialog.isVisible()
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    assert not dialog.result()


@pytest.mark.parametrize("conflict", ["local", "shared", "archive", "sending", "unknown", "pending", "review"])
def test_t10_conflicting_state_blocks_release(qtbot, monkeypatch, tmp_path, conflict):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=1, quantity=10)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    repo = dialog._container.resolve(PlcShipmentRepository)
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: review.release.isEnabled())
    _add_conflict(dialog, repo, monkeypatch, conflict)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_: (4, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("Belegter Ersatz", True))
    review.release.click()
    qtbot.waitUntil(lambda: history._worker is None)
    assert not dialog._release_id and not repo.ledger.changes(repo.scope("demo"), "release")
    assert errors and not any(dialog._packing_open_quantities)
    assert not dialog._packing_print_btn.isEnabled() and not dialog._send_btn.isEnabled()


def _add_conflict(dialog, repo, monkeypatch, conflict):
    store = dialog._partial_fulfillments
    raw = '{"orders":{"42":{"line-0":4}}}'
    if conflict in {"local", "shared"}:
        _progress_conflict(store, monkeypatch, conflict, raw)
    elif conflict in {"order", "title"}:
        _change_source(dialog, conflict)
    elif conflict == "review":
        from tests.unit.test_shipping_evidence import context, item
        from xw_office.services.plc import documents
        from xw_office.services.plc.packing_list import PackingListService
        from xw_office.services.plc.reconciliation import Match, Review

        root = dialog._label_archive.packing_lists_dir
        path = PackingListService().generate_pdf((context(item()),), output_dir=root)
        review = Review(root, "demo", ledger=repo.ledger, scope=repo.scope("demo"))
        review.append(path, Match(documents.digest(path), 1, 1, 1, "line-0", 4, 0), {"line-0": 10})
    elif conflict == "archive":
        (dialog._label_archive.packing_lists_dir.parent / "42 - RE-DEMO-42.pdf").write_bytes(b"%PDF-1.7 old")
    else:
        repo.reserve(request_key="old", invoice_id="demo", invoice_number="RE-DEMO-42", reference="42",
                     mode="LIVE", transport="webservice", product_code="10", country_iso2="AT",
                     parcel_snapshots=({"contents": []},))
        if conflict == "unknown":
            repo.mark_unknown("old", error_message="Timeout")
        if conflict == "pending":
            repo.mark_created("old", tracking_codes=("A",), label_sha256="hash", recovery_json="{}")


def _change_source(dialog, conflict):
    client = dialog._container.resolve(WixOrdersClient)
    cached = client.get_cached_plc_order_context("42")
    if conflict == "title":
        cached["items"][0] = cached["items"][0].model_copy(update={"name": "Alpenmarsch"})
    else:
        cached["meta"]["wix_order_id"] = "FOREIGN"


def _progress_conflict(store, monkeypatch, conflict, raw):
    if conflict == "local":
        monkeypatch.setattr(store, "_read_local", lambda: raw)
    else:
        monkeypatch.setattr(store._settings_repo, "get_value_json", lambda _: raw)


@pytest.mark.parametrize("conflict", ["local", "archive", "pending"])
def test_t10_changed_after_release_blocks_print_and_label(qtbot, monkeypatch, tmp_path, conflict):
    from PySide6.QtWidgets import QInputDialog
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    dialog = workspace(qtbot, monkeypatch, tmp_path, status="FULFILLED", size=1, quantity=10)
    history = dialog._history
    qtbot.waitUntil(lambda: history._worker is None)
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: review.release.isEnabled())
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_: (4, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("Belegter Ersatz", True))
    review.release.click()
    qtbot.waitUntil(lambda: bool(dialog._release_id))
    verify_conflict(qtbot, dialog, monkeypatch, conflict)


@pytest.mark.parametrize("source", ["local", "shared", "archive", "order", "title"])
def test_changed_history_cannot_submit_stale_draft(qtbot, monkeypatch, tmp_path, source):
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    repo = verify_conflict(qtbot, dialog, monkeypatch, source)
    assert not repo.progress("demo")[0] and not repo.pending("demo")
    assert not repo.shipment_count("demo")


def verify_conflict(qtbot, dialog, monkeypatch, conflict):
    from PySide6.QtWidgets import QMessageBox
    from tests.ui.test_shipping_dispatch import simulated_dispatch
    from xw_office.ui.modules.rechnungen import shipping_workspace

    calls, jobs, errors = [], [], []
    repo = simulated_dispatch(dialog, monkeypatch, (calls, jobs))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[2]))
    _add_conflict(dialog, repo, monkeypatch, conflict)
    shipping_workspace.output(dialog, False)
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert errors and not repo.ledger.originals(repo.scope("demo"))
    errors.clear()
    dialog._packing_print_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert errors and not jobs
    errors.clear()
    dialog._step.click()
    dialog._send_btn.click()
    qtbot.waitUntil(lambda: not dialog._has_active_write_worker())
    assert errors and not calls and not jobs
    assert not repo.ledger.originals(repo.scope("demo"))
    return repo


@pytest.mark.parametrize("reason", ["pending", "print"])
def test_t06_undecided_first_delivery_blocks_remainder(qtbot, monkeypatch, tmp_path, reason):
    from dataclasses import asdict
    from xw_office.services.plc import shipment_documents
    from xw_office.services.plc.packing_list import PackingListContext, PackingListItem

    owner = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    qtbot.waitUntil(lambda: owner._history._worker is None)
    repo = owner._container.resolve(PlcShipmentRepository)
    item = PackingListItem(4, "Bergklang", "A-01", "4", "wix", "DEMO", "line-0", 10, 4)
    repo.reserve(request_key="first", invoice_id="demo", invoice_number="RE-DEMO-42",
                 reference="42", mode="LIVE", transport="webservice", product_code="10", country_iso2="AT",
                 parcel_snapshots=({"contents": [asdict(item)]},))
    repo.mark_created("first", tracking_codes=("A",), label_sha256="hash",
                      recovery_json="{}" if reason == "pending" else "")
    if reason == "print":
        context = PackingListContext("42", "RE-DEMO-42", "", 1, 1, None, (item,))
        document = shipment_documents.packing(repo.ledger, repo.scope("demo"),
                                              owner._label_archive.packing_lists_dir, (context,), "first")
        with pytest.raises(TimeoutError):
            repo.ledger.queue(document, lambda _: (_ for _ in ()).throw(TimeoutError()))
    owner.reject()
    reopened = workspace(qtbot, monkeypatch, tmp_path, size=1, quantity=10)
    qtbot.waitUntil(lambda: reopened._history._worker is None)
    assert repo.progress("demo")[0]["line-0"] == 4
    assert not any(reopened._packing_open_quantities)
    assert not reopened._rest.isEnabled()
    assert not reopened._packing_print_btn.isEnabled() and not reopened._step.isEnabled()
    assert reopened._history._resume.isVisible() == (reason == "pending")
    if reason == "print":
        _resolve_print(qtbot, monkeypatch, reopened, document.path)


def test_t13_reversal_blocks_rest_entry(qtbot, monkeypatch, tmp_path):
    from tests.ui.test_shipping_timeline import partial_delivery_workspace, prepare_reversal
    from tests.ui.test_shipping_workspace import pause_first_call
    from PySide6.QtWidgets import QLabel, QMessageBox

    dialog, repo = partial_delivery_workspace(qtbot, monkeypatch, tmp_path, (960, 600))
    history = dialog._history
    header = dialog.findChild(QLabel, "shippingHeader")
    title = header.text()
    assert dialog._rest.isEnabled()
    history._list.setCurrentRow(0)
    prepare_reversal(monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    started, release = pause_first_call(monkeypatch, repo, "reverse_allocation")
    history._reverse.click()
    qtbot.waitUntil(started.is_set)
    try:
        assert "Änderung wird gespeichert" in header.text()
        dialog._rest.click()
        tabs = dialog._tabs.tabBar()
        qtbot.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(0).center())
        assert dialog._tabs.currentIndex() == 1
        assert not dialog._rest.isEnabled()
        assert not dialog._packing_print_btn.isEnabled()
    finally:
        release.set()
    qtbot.waitUntil(lambda: history._worker is None)
    assert header.text() == title
    assert not dialog._tabs.isTabEnabled(0)
    assert not dialog._rest.isEnabled()
    assert "Gegenbuchung" in history._details.toPlainText()
    assert len(repo.ledger.jobs(repo.scope("demo"))) == 2


def _resolve_print(qtbot, monkeypatch, dialog, path):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    history = dialog._history
    history._documents.setCurrentIndex(next(i for i, (file, _) in enumerate(history._files) if file == path))
    assert history._print_review.isVisible()
    answers = iter(("job-17", "Spooler-Beleg 17"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: (next(answers), True))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    history._print_review.click()
    qtbot.waitUntil(lambda: history._worker is None and dialog._rest.isEnabled())
    assert dialog._packing_open_quantities == [6]
    assert dialog._packing_table.item(1, 2).text() == "6"
    assert not history._print_review.isVisible()



def test_t10_remote_review_without_local_pdf(qtbot, monkeypatch, tmp_path):
    from tests.shipping_history import demo_91
    from xw_office.ui.modules.rechnungen.article_review import ArticleReview

    first = workspace(qtbot, monkeypatch, tmp_path)
    qtbot.waitUntil(lambda: first._history._worker is None)
    repo = first._container.resolve(PlcShipmentRepository)
    first.reject()
    store, ordered = demo_91(tmp_path / "remote", repo, "42", "RE-DEMO-42")
    dialog = workspace(qtbot, monkeypatch, tmp_path, size=4, quantities=list(ordered.values()))
    qtbot.waitUntil(lambda: dialog._history._worker is None)
    assert not dialog._history._files
    assert not any(dialog._packing_open_quantities)
    assert not dialog._packing_print_btn.isEnabled() and not dialog._send_btn.isEnabled()
    review = ArticleReview(dialog)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: review.table.rowCount() == 4)
    assert "50 ohne Zuordnung" in review.status.text()
    assert len(store.read()) == 3
    assert not repo.progress("demo")[0] and not repo.ledger.jobs(repo.scope("demo"))
    assert not repo.shipment_count("demo")



@pytest.mark.parametrize("case", [(field, expired) for field in ("status", "quantity", "order")
                                   for expired in (False, True)])
def test_t15_conflicting_wix_aliases(qtbot, monkeypatch, tmp_path, case):
    import sqlite3
    from xw_office.services.wix.order_cache import WixOrderCache

    cache = WixOrderCache(tmp_path / "cache.sqlite")
    order = {"id": "DEMO-15", "number": "42", "fulfillmentStatus": "NOT_FULFILLED",
             "lineItems": [{"id": "line-0", "quantity": 10, "sku": "BK-01", "name": "Bergklang"}]}
    cache.put_order(site_id="demo", account_id="demo", reference="42", order=order)
    changes = {"status": ("fulfillmentStatus", "FULFILLED"), "quantity": ("quantity", 5),
               "order": ("id", "OTHER")}
    conflict, expired = case
    field, value = changes[conflict]
    path = "$.lineItems[0].quantity" if conflict == "quantity" else "$." + field
    with sqlite3.connect(cache.path) as con:
        con.execute("UPDATE wix_order_cache SET order_json=json_set(order_json, ?, ?) WHERE reference=?",
                    (path, value, "DEMO-15"))
        if expired:
            con.execute("UPDATE wix_order_cache SET fetched_at=0")
    client = WixOrdersClient(order_cache=cache)
    monkeypatch.setattr(client, "has_credentials", lambda: True)
    monkeypatch.setattr(client, "_cache_scope", lambda: ("demo", "demo"))
    monkeypatch.setattr(client, "resolve_order_summary", lambda *_: pytest.fail("Unexpected network lookup"))
    dialog = workspace(qtbot, monkeypatch, tmp_path, client=client)
    assert not any(dialog._packing_open_quantities)
    assert not dialog._packing_print_btn.isEnabled() and not dialog._send_btn.isEnabled()
    assert not dialog._context.can_release and not dialog._release_id
    assert not dialog._container.resolve(PlcShipmentRepository).shipment_count("demo")
