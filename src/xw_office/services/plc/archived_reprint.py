"""Validate a complete archived PLC print set before queueing any document."""
from pathlib import Path

from xw_office.repositories.shipping_ledger import Scope, ShippingLedger, Stored
from xw_office.services.plc.customs_document import customs_a5_print_path
from xw_office.services.plc.shipment_documents import original_for_print


def verified_pair(ledger: ShippingLedger, scope: Scope, label: Path | None,
                  customs: Path | None) -> tuple[Stored | None, Stored | None]:
    """Resolve all originals before submitting the first job."""
    verified = original_for_print(ledger, scope, label, "label") if label else None
    if customs is None:
        return verified, None
    source = original_for_print(ledger, scope, customs, "customs")
    printable = original_for_print(ledger, scope, customs_a5_print_path(customs), "customs_print")
    keys = {row.shipment_key for row in ledger.originals(scope)
            if row.id in (verified.id if verified else "", source.id, printable.id)}
    if len(keys) != 1 or not next(iter(keys)):
        raise ValueError("Zollformular gehört zu einer anderen Sendung")
    return verified, printable
