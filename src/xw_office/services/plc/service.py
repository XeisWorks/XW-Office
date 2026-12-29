"""Orchestrate PLC webservice calls with idempotency-safe audit states."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from decimal import Decimal
import threading
from pathlib import Path

from xw_office.repositories.plc_shipment import PlcShipmentRepository
from xw_office.services.plc.models import PlcShipmentDraft
from xw_office.services.plc import shipment_documents
from xw_office.services.plc.label_archive import PlcLabelArchive
from xw_office.services.plc.recovery import Recovery
from xw_office.services.plc.customs_document import PlcCustomsPrintDetails
from xw_office.services.plc.packing_list import PackingListContext
from xw_office.services.plc.pricing import quote_plc_price
from xw_office.services.plc.webservice import (
    PlcWebserviceClient,
    PlcWebserviceError,
    PlcWebserviceRejectedError,
    PlcWebserviceResult,
    PlcWebserviceSettings,
)


def _check_mode(settings: PlcWebserviceSettings, shipment: PlcShipmentDraft) -> None:
    if settings.mode != shipment.mode:
        raise ValueError("Betriebsmodus von Auftrag und PLC-Zugang stimmt nicht überein")


class PlcDuplicateShipmentError(PlcWebserviceError):
    """The same fully specified shipment was already accepted by PLC."""


class PlcSubmissionBlockedError(PlcWebserviceError):
    """A prior transport result is uncertain, so retrying could duplicate a parcel."""


@dataclass(frozen=True)
class ShipmentArchive:
    archive: PlcLabelArchive
    customs: PlcCustomsPrintDetails | None


class PlcShipmentService:
    """Small service boundary between UI, remote SOAP and persistent audit."""

    def __init__(
        self,
        webservice_client: PlcWebserviceClient,
        audit_repository: PlcShipmentRepository | None = None,
    ) -> None:
        self._webservice_client = webservice_client
        self._audit_repository = audit_repository
        self._memory_states: dict[str, str] = {}
        self._memory_lock = threading.Lock()

    def submit_webservice(
        self,
        settings: PlcWebserviceSettings,
        shipment: PlcShipmentDraft,
        *,
        packing_contexts: tuple[PackingListContext, ...] = (),
        archive: PlcLabelArchive | ShipmentArchive | None = None,
    ) -> PlcWebserviceResult:
        request_key = shipment.request_fingerprint()
        _check_mode(settings, shipment)
        target = ShipmentArchive(archive, None) if isinstance(archive, PlcLabelArchive) else archive
        self._check_documents(shipment, packing_contexts, target)
        self._reserve(request_key, shipment, packing_contexts, archived=target is not None)
        try:
            result = self._webservice_client.submit(settings, shipment)
        except PlcWebserviceRejectedError as exc:
            self._mark_failed(request_key, exc.error_code, exc.error_message)
            raise
        except PlcWebserviceError as exc:
            # A timeout can occur after PLC accepted the request. Never resend it blindly.
            self._mark_unknown(request_key, str(exc))
            raise

        if self._audit_repository is None:
            with self._memory_lock:
                self._memory_states[request_key] = "created"
        else:
            self._accept(shipment, result, packing_contexts, target)
        return result

    def _check_documents(self, shipment: PlcShipmentDraft, contexts: tuple[PackingListContext, ...],
                         archive: ShipmentArchive | None) -> None:
        if not contexts:
            return
        if self._audit_repository is None:
            if shipment.mode == "LIVE":
                raise PlcSubmissionBlockedError("Gemeinsamer Versandstand fehlt")
            return
        if archive is None:
            return
        target = archive.archive
        repo = self._audit_repository
        scope = repo.scope(shipment.invoice_id, shipment.mode)
        shipment_documents.check_printed(repo.ledger, scope, contexts, target.for_mode(shipment.mode).packing_lists_dir)
        shipment_documents.preflight(contexts)

    def _accept(self, shipment: PlcShipmentDraft, result: PlcWebserviceResult,
                packing_contexts: tuple[PackingListContext, ...],
                archive: ShipmentArchive | None) -> None:
        request_key = shipment.request_fingerprint()
        if archive is None:
            self._record_response(request_key, result, None)
            return
        plan = Recovery.from_response(archive.archive, shipment, result, packing_contexts)
        try:
            plan = plan.stage(archive.archive, result, archive.customs)
        finally:
            # A local disk or CN23 failure must never release accepted quantities.
            self._record_response(request_key, result, plan)
        plan.verify_files(archive.archive)

    def _record_response(self, key: str, result: PlcWebserviceResult, plan: Recovery | None) -> None:
        assert self._audit_repository is not None
        recorded = self._audit_repository.mark_created(
            key, tracking_codes=result.tracking_codes, label_sha256=hashlib.sha256(result.pdf_bytes).hexdigest(),
            collo_codes=result.collo_codes, recovery_json=plan.encode() if plan else "",
        )
        if recorded is None:
            raise PlcSubmissionBlockedError("PLC-Antwort konnte nicht gesichert werden · Abgleich erforderlich")

    def mark_print_queued(self, shipment: PlcShipmentDraft, print_job_id: str) -> None:
        request_key = shipment.request_fingerprint()
        if self._audit_repository is not None:
            self._audit_repository.mark_print_queued(request_key, print_job_id)
        else:
            with self._memory_lock:
                self._memory_states[request_key] = "print_queued"

    def record_packing_pdf(self, shipment: PlcShipmentDraft, path: Path) -> None:
        if self._audit_repository is not None:
            self._audit_repository.set_packing_pdf_sha256(
                shipment.request_fingerprint(), hashlib.sha256(path.read_bytes()).hexdigest()
            )

    def mark_printed_by_job_id(self, print_job_id: str) -> bool:
        if self._audit_repository is None:
            return False
        confirmed = self._audit_repository.ledger.confirm(print_job_id, tenant=self._audit_repository.tenant)
        recorded = self._audit_repository.mark_printed_by_job_id(print_job_id) is not None
        return confirmed or recorded

    @staticmethod
    def _parcel_snapshots(shipment: PlcShipmentDraft, packing_contexts: tuple[PackingListContext, ...]
                          ) -> tuple[dict[str, object], ...]:
        if packing_contexts and (
            len(packing_contexts) != len(shipment.parcels)
            or sorted(context.package_number for context in packing_contexts)
            != list(range(1, len(shipment.parcels) + 1))
        ):
            raise ValueError("Packlisten und PLC-Pakete stimmen nicht überein")
        by_number = {context.package_number: context for context in packing_contexts}
        for number, context in by_number.items():
            parcel = shipment.parcels[number - 1]
            if (context.reference, context.invoice_number, context.package_count, context.weight_kg) != (
                shipment.reference, shipment.invoice_number, len(shipment.parcels), parcel.weight_kg
            ):
                raise ValueError("Packliste stimmt nicht mit dem bestätigten Auftrag überein")
        return tuple(
            {
                "reference": parcel.reference,
                "weight_kg": str(parcel.weight_kg),
                "contents": [
                    asdict(item) if item.line_id else {
                        "quantity": item.quantity, "display_quantity": item.display_quantity,
                        "name": item.name, "sku": item.sku,
                    }
                    for item in by_number[index].items
                ] if index in by_number else [],
            }
            for index, parcel in enumerate(shipment.parcels, start=1)
        )

    def _reserve(
        self, request_key: str, shipment: PlcShipmentDraft,
        packing_contexts: tuple[PackingListContext, ...] = (),
        *, archived: bool = False,
    ) -> None:
        if self._audit_repository is not None:
            parcel_snapshots = self._parcel_snapshots(shipment, packing_contexts)
            weight_kg = Decimal(str(sum(float(parcel.weight_kg) for parcel in shipment.parcels)))
            quote = quote_plc_price(
                product_id=shipment.product_id,
                country_iso2=shipment.country_iso2,
                weight_kg=weight_kg,
            )
            reservation = self._audit_repository.reserve(
                request_key=request_key,
                invoice_id=shipment.invoice_id,
                reference=shipment.reference,
                invoice_number=shipment.invoice_number,
                mode=shipment.mode,
                transport="webservice",
                product_code=shipment.product_id,
                country_iso2=shipment.country_iso2,
                weight_kg=weight_kg,
                price_eur=quote.price_eur if quote is not None else None,
                parcel_snapshots=parcel_snapshots, archived=archived,
            )
            if reservation.state == "already_created":
                raise PlcDuplicateShipmentError(
                    "Diese PLC-Sendung wurde bereits erstellt. Bitte nicht erneut Ã¼bermitteln."
                )
            if reservation.state == "blocked":
                # Compatibility recovery for the first webservice release:
                # Zeep rejected malformed ArrayOfColloRow locally before any
                # network request. Those rows were conservatively stored as
                # ``unknown`` and can now safely be reopened after the fix.
                if self._is_legacy_local_serialization_error(reservation.shipment.error_message):
                    self._audit_repository.mark_failed(
                        request_key,
                        error_code="CLIENT_SERIALIZATION",
                        error_message=reservation.shipment.error_message,
                    )
                    self._reserve(request_key, shipment, packing_contexts, archived=archived)
                    return
                raise PlcSubmissionBlockedError(
                    "Der vorherige PLC-Aufruf hat einen unklaren Status. "
                    "Vor einem erneuten Versand bitte PLC/Tracking prÃ¼fen."
                )
            return

        with self._memory_lock:
            state = self._memory_states.get(request_key, "")
            if state in {"created", "print_queued", "printed"}:
                raise PlcDuplicateShipmentError(
                    "Diese PLC-Sendung wurde bereits erstellt. Bitte nicht erneut Ã¼bermitteln."
                )
            if state in {"sending", "unknown"}:
                raise PlcSubmissionBlockedError(
                    "Der vorherige PLC-Aufruf hat einen unklaren Status. "
                    "Vor einem erneuten Versand bitte PLC/Tracking prÃ¼fen."
                )
            self._memory_states[request_key] = "sending"

    @staticmethod
    def _is_legacy_local_serialization_error(message: str) -> bool:
        text = str(message or "")
        return "ArrayOfColloRow" in text and "unexpected keyword argument 'Weight'" in text

    def _mark_failed(self, request_key: str, error_code: str, error_message: str) -> None:
        if self._audit_repository is not None:
            self._audit_repository.mark_failed(
                request_key,
                error_code=error_code,
                error_message=error_message,
            )
            return
        with self._memory_lock:
            self._memory_states[request_key] = "failed"

    def _mark_unknown(self, request_key: str, error_message: str) -> None:
        if self._audit_repository is not None:
            self._audit_repository.mark_unknown(request_key, error_message=error_message)
            return
        with self._memory_lock:
            self._memory_states[request_key] = "unknown"
