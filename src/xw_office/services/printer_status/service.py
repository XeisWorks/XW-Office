"""Central printer status snapshot service."""
from __future__ import annotations

from dataclasses import dataclass

from xw_office.core.config import AppConfig
from xw_office.core.printer_detect import discover_printers_cached, evaluate_printer_status, printer_is_ready
from xw_office.core.types import PrinterStatus
from xw_office.services.printing.invoice_printer import InvoicePrinter
from xw_office.services.printing.label_printer import LabelPrinter


@dataclass(frozen=True)
class PrinterStatusSnapshot:
    status: PrinterStatus
    printing_allowed: bool
    color: str
    tooltip: str


class PrinterStatusService:
    """Provide one shared printer-status snapshot for the app."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._snapshot = PrinterStatusSnapshot(
            status=PrinterStatus.YELLOW,
            printing_allowed=False,
            color="yellow",
            tooltip="Druckerstatus wird geprüft...",
        )

    def snapshot(self) -> PrinterStatusSnapshot:
        return self._snapshot

    def start_printer_targets(self) -> dict[str, str]:
        """Resolve precisely the same targets used by START's two print lanes."""
        printing = self._config.printing
        return {
            "invoice": InvoicePrinter(printing)._printer_name(),
            "label": LabelPrinter(printing)._printer_name(),
        }

    def unavailable_start_printers(self) -> dict[str, str]:
        targets = self.start_printer_targets()
        # No named printer configuration (e.g. demo/test installation).
        if not any(targets.values()):
            return {}
        readiness = {name: printer_is_ready(name) for name in set(targets.values()) if name}
        return {role: name or "Nicht konfiguriert" for role, name in targets.items()
                if not readiness.get(name, False)}

    def refresh(self, *, force: bool = False) -> PrinterStatusSnapshot:
        names = list(self._config.printing.configured_printer_names)
        discovered = discover_printers_cached(ttl_seconds=0.0 if force else 60.0)
        status = evaluate_printer_status(discovered, names)
        self._snapshot = self._snapshot_for_status(status)
        return self._snapshot

    @staticmethod
    def _snapshot_for_status(status: PrinterStatus) -> PrinterStatusSnapshot:
        if status == PrinterStatus.GREEN:
            return PrinterStatusSnapshot(
                status=status,
                printing_allowed=True,
                color="green",
                tooltip="Drucker: bereit (Ampel gruen)",
            )
        if status == PrinterStatus.YELLOW:
            return PrinterStatusSnapshot(
                status=status,
                printing_allowed=True,
                color="yellow",
                tooltip="Drucker: teilweise (Ampel gelb)",
            )
        return PrinterStatusSnapshot(
            status=status,
            printing_allowed=False,
            color="red",
            tooltip="Drucker: nicht verfuegbar - Druck deaktiviert (Ampel rot)",
        )
