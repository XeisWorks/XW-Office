"""Durable confirmation and recovery of a physical print without redispatch."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Protocol, cast

from xw_office.services.invoice_processing.operation_claims import InvoiceOperationClaimStore, OperationClaim

if TYPE_CHECKING:
    from xw_office.services.product_hub.inventory import InventoryV2Service

PRODUCT_PRINT_OPERATION = "physical_product_print"


class PrintInventoryRecorder(Protocol):
    @property
    def master_enabled(self) -> bool: ...

    def record_print_run(
        self,
        *,
        sku: str,
        qty_printed: int,
        new_stock: int | None = None,
        external_reference: str,
        idempotency_key: str = "",
    ) -> int: ...


def print_reference(idempotency_key: str, invoice_ref: str) -> str:
    if invoice_ref:
        return f"{idempotency_key}:invoice:{invoice_ref.strip()}"
    return idempotency_key


class HubPrintEvidence:
    def __init__(
        self, hub: InventoryV2Service, settings: object | None, claims: InvoiceOperationClaimStore,
    ) -> None:
        self._hub = hub
        self._settings_repo = settings
        self._print_claims = claims

    def save(self, sku: str, operation: str, quantity: int, reference: str) -> None:
        save = getattr(self._settings_repo, "set_value_json", None)
        if not callable(save):
            raise RuntimeError("Drucknachweis kann nicht gespeichert werden")
        save(f"product_hub.print_confirmed.{operation}", json.dumps({
            "sku": sku, "quantity": quantity, "reference": reference,
        }))

    def repair_run_booking(self, sku: str, run_id: str, inventory: PrintInventoryRecorder) -> int:
        """Only reconcile the pending claim of this exact historical run."""
        if not run_id.strip():
            raise ValueError("Drucklauf fehlt")
        claim = self._print_claims.get(self._identity(sku), PRODUCT_PRINT_OPERATION)
        if claim is None:
            raise ValueError("Drucksperre fehlt")
        return self.repair_print_booking(claim, inventory, run_id=run_id)

    def repair_print_booking(
        self, claim: OperationClaim, inventory: PrintInventoryRecorder, *, run_id: str = ""
    ) -> int:
        """Recover an acknowledged print without submitting another job."""
        if not inventory.master_enabled:
            raise ValueError("Keine interne Druckbuchung")
        self._check_claim(claim)
        data = self._read(claim.operation_id)
        if run_id and data["reference"] != print_reference(f"product-print:{claim.operation_id}", run_id):
            raise ValueError("Drucknachweis gehört zu einem anderen RUN")
        if self._identity(data["sku"]) != claim.invoice_id:
            raise ValueError("Druckausgabe geändert")
        balance = inventory.record_print_run(
            sku=data["sku"], qty_printed=data["quantity"], external_reference=data["reference"],
            idempotency_key=f"product-print:{claim.operation_id}",
        )
        self._print_claims.reconcile_unknown(
            claim.invoice_id, claim.operation, claim.operation_id, "succeeded",
            reconciled_by="Office-Bediener", evidence="Bestätigten Druck im Hub-Journal nachgebucht.",
        )
        return balance

    def _identity(self, sku: str) -> str:
        resolved = self._hub.resolve_variant_by_sku(sku)
        if resolved is None or resolved.matched_via != "sku":
            raise ValueError("Druckausgabe prüfen")
        return f"hub:{resolved.variant.id}"

    def _check_claim(self, claim: OperationClaim) -> None:
        if claim.operation != PRODUCT_PRINT_OPERATION:
            raise ValueError("Keine interne Druckbuchung")
        current = self._print_claims.get(claim.invoice_id, claim.operation)
        if current is None or (current.state, current.operation_id) != ("unknown", claim.operation_id):
            raise ValueError("Drucksperre geändert")

    def _read(self, operation_id: str) -> dict[str, Any]:
        read = getattr(self._settings_repo, "get_value_json", None)
        raw = read(f"product_hub.print_confirmed.{operation_id}") if callable(read) else None
        if not raw:
            raise ValueError("Drucknachweis fehlt. Ablage prüfen.")
        return cast(dict[str, Any], json.loads(raw))
