"""Keep the shared Qt test application alive after passive window teardown."""
from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def isolate_main_window_shutdown_from_shared_qapplication(request, monkeypatch):
    """Actual event-loop exit is exercised only by the dedicated lifecycle tests.

    Other UI tests close individual MainWindows while pytest-qt retains one
    application. Calling QCoreApplication.exit() outside its main exec loop
    can prematurely exit later nested Qt event loops, including qtbot.wait.
    """
    if request.node.get_closest_marker("qt_application_exit"):
        return
    monkeypatch.setattr(
        "xw_office.ui.main_window.QCoreApplication", SimpleNamespace(exit=lambda _code: None)
    )


def pytest_collection_modifyitems(items):
    """Run actual QApplication termination last.

    Qt sets process-wide event-loop exit state. A real shutdown test is
    intentionally not mocked, but must not precede tests using nested loops.
    Stable ordering preserves collection order within each group.
    """
    items.sort(key=lambda item: item.get_closest_marker("qt_application_exit") is not None)
