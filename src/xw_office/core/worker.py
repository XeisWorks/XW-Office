"""Thread-safe background worker using QThread + signals."""
from __future__ import annotations

import logging
from concurrent.futures import CancelledError
from threading import Event
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Signal

logger = logging.getLogger(__name__)


class WorkerSignals(QObject):
    """Signals emitted by BackgroundWorker."""
    started = Signal()
    progress = Signal(int, str)
    result = Signal(object)
    error = Signal(Exception)
    finished = Signal()


class BackgroundWorker(QThread):
    """Run a callable in a background thread with progress reporting.

    Usage::

        worker = BackgroundWorker(some_function, arg1, arg2)
        worker.signals.result.connect(on_result)
        worker.signals.error.connect(on_error)
        worker.start()
    """

    signals: WorkerSignals
    # A worker may outlive its visual owner (for example while a network
    # request is unwinding during navigation or shutdown).  Keep a process
    # level reference until QThread has actually stopped; otherwise Python can
    # destroy the wrapper early and Qt terminates the process with
    # "QThread: Destroyed while thread is still running".
    _running_workers: set["BackgroundWorker"] = set()

    def __init__(
        self,
        fn: Callable[..., Any],
        *args: Any,
        publish_result_on_cancel: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.signals = WorkerSignals()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._publish_result_on_cancel = publish_result_on_cancel
        self._cancelled = Event()
        self.finished.connect(self.signals.finished.emit)
        self.finished.connect(self._release_running_reference)

    def start(
        self, priority: QThread.Priority = QThread.Priority.InheritPriority
    ) -> None:
        """Start the worker while retaining it until its native thread stops."""
        type(self)._running_workers.add(self)
        super().start(priority)

    def _release_running_reference(self) -> None:
        # QThread.finished is emitted only after ``isRunning()`` becomes false
        # (covered by the worker lifecycle test), so releasing here is safe.
        type(self)._running_workers.discard(self)

    @classmethod
    def cancel_running(cls) -> None:
        """Include workers from pages that do not implement request_shutdown."""
        for worker in tuple(cls._running_workers):
            if worker.isRunning():
                worker.cancel()

    @classmethod
    def has_running_workers(cls) -> bool:
        return any(worker.isRunning() for worker in tuple(cls._running_workers))

    @classmethod
    def running_worker_names(cls) -> list[str]:
        """Log callable names, never arguments or customer/configuration data."""
        return sorted(
            getattr(worker._fn, "__qualname__", type(worker._fn).__name__)
            for worker in tuple(cls._running_workers) if worker.isRunning()
        )

    def cancel(self) -> None:
        """Request cooperative cancellation of the callable.

        Results are suppressed by default. Write workers can opt into publishing
        partial outcomes with ``publish_result_on_cancel``. Long-running services
        can inspect :attr:`cancelled` between operations.
        """
        self._cancelled.set()
        self.requestInterruption()

    @property
    def cancelled(self) -> bool:
        """Return whether cancellation was requested."""
        return self._cancelled.is_set() or self.isInterruptionRequested()

    def raise_if_cancelled(self) -> None:
        """Stop before starting another operation, not midway through a write."""
        if self.cancelled:
            raise CancelledError

    def run(self) -> None:
        self.signals.started.emit()
        try:
            result = self._fn(*self._args, **self._kwargs)
            if not self.cancelled or self._publish_result_on_cancel:
                self.signals.result.emit(result)
        except Exception as exc:
            if not self.cancelled or self._publish_result_on_cancel:
                logger.error("Worker error: %s\n%s", exc, traceback.format_exc())
                self.signals.error.emit(exc)
