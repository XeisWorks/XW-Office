"""Persistence access for PLC submission idempotency and audit states."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import datetime
from decimal import Decimal
import json
import uuid
from collections.abc import Generator, Iterable
from typing import Any
from collections import Counter
from sqlalchemy import Select

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.repositories.shipping_ledger import ShippingLedger, Scope, lock
from xw_office.repositories import shipping_adjustments, shipping_print
from xw_office.models.shipping_ledger import ShippingChange
from xw_office.models.plc_shipment import PlcParcelManifest, PlcShipment, PlcTrackingEvent
from xw_office.services.post_tracking import PostTrackingEvent, parse_post_tracking_xml


def _response_codes(responses: Iterable[str]) -> Generator[str, None, None]:
    for response in responses:
        yield from json.loads(response or "[]")


@dataclass(frozen=True)
class PlcShipmentReservation:
    state: str
    shipment: PlcShipment


@dataclass(frozen=True)
class PlcPrintedShipment:
    country_iso2: str
    product_code: str
    weight_kg: Decimal | None
    price_eur: Decimal | None
    printed_at: datetime.datetime
    shipment_count: int = 1


@dataclass(frozen=True)
class PlcParcelEvidence:
    shipment_id: str
    reference: str
    status: str
    created_at: datetime.datetime
    package_number: int
    package_count: int
    weight_kg: Decimal | None
    contents: tuple[dict[str, object], ...]
    tracking_code: str
    available_codes: tuple[str, ...]
    code_assignment: str
    confirmed_at: datetime.datetime | None
    packing_pdf_sha256: str
    events: tuple[PostTrackingEvent, ...] = ()
    responded_at: datetime.datetime | None = None
    label_sha256: str = ""
    printed_at: datetime.datetime | None = None
    mode: str = "LIVE"
    code_conflict: bool = False

    @classmethod
    def without_manifest(cls, shipment: PlcShipment, codes: tuple[str, ...], conflict: bool) -> PlcParcelEvidence:
        """Expose a historical response without manufacturing a parcel or a code assignment."""
        return cls(
            shipment_id=str(shipment.id), reference=shipment.reference, status=shipment.status,
            created_at=shipment.created_at, package_number=0, package_count=0, weight_kg=None,
            contents=(), tracking_code="", available_codes=codes, code_assignment="", confirmed_at=None,
            packing_pdf_sha256="", responded_at=shipment.responded_at, label_sha256=shipment.label_sha256,
            printed_at=shipment.printed_at, mode=shipment.mode, code_conflict=conflict,
        )


class PlcShipmentRepository:
    """Reserve PLC requests before a remote call and retain its safe outcome."""

    def __init__(self, session_or_factory: Session | sessionmaker[Session], *, tenant: str = "") -> None:
        self._session_or_factory = session_or_factory
        self.ledger = ShippingLedger(session_or_factory)
        self.tenant = tenant

    def scope(self, invoice_id: str, mode: str = "LIVE") -> Scope:
        return Scope(invoice_id, mode, self.tenant)

    @contextmanager
    def _scope(self) -> Generator[Session, None, None]:
        if isinstance(self._session_or_factory, Session):
            yield self._session_or_factory
        else:
            with session_scope(self._session_or_factory) as session:
                yield session

    def reserve(
        self,
        *,
        request_key: str,
        invoice_id: str,
        reference: str,
        invoice_number: str,
        mode: str,
        transport: str,
        product_code: str,
        country_iso2: str,
        weight_kg: Decimal | None = None,
        price_eur: Decimal | None = None,
        parcel_snapshots: tuple[dict[str, object], ...] | None = None,
        archived: bool = False,
    ) -> PlcShipmentReservation:
        with self._scope() as session:
            # Legacy audit callers omit snapshots entirely. Do not invent a package.
            self._lock_request(session, request_key, None if parcel_snapshots is None else len(parcel_snapshots))
            parcel_snapshots = parcel_snapshots or ()
            self._guard_archive(session, request_key, self.scope(invoice_id, mode), invoice_number, reference, archived)
            if mode == "LIVE" and any(snapshot.get("contents") for snapshot in parcel_snapshots):
                self._check_identity(session, self.scope(invoice_id), invoice_number, reference)
                self._reserve_lines(session, invoice_id, request_key, parcel_snapshots)
            row = self._request(session, request_key)
            if row is not None:
                if (row.invoice_id, row.mode, row.tenant) != (invoice_id, mode, self.tenant):
                    raise ValueError("Anfrage gehört zu einem anderen Rechnungskontext")
                if row.status in {"created", "print_queued", "printed"}:
                    return PlcShipmentReservation("already_created", row)
                if row.status in {"sending", "unknown"}:
                    return PlcShipmentReservation("blocked", row)
                row.status = "sending"
                row.error_code = ""
                row.error_message = ""
                row.weight_kg = weight_kg
                row.price_eur = price_eur
                self._replace_parcel_snapshots(session, row, parcel_snapshots)
                return PlcShipmentReservation("reserved", row)

            row = PlcShipment(
                request_key=request_key, tenant=self.tenant,
                invoice_id=invoice_id,
                reference=reference,
                invoice_number=invoice_number,
                mode=mode,
                transport=transport,
                product_code=product_code,
                country_iso2=country_iso2,
                weight_kg=weight_kg,
                price_eur=price_eur,
                status="sending",
                created_at=datetime.datetime.now(datetime.timezone.utc),
            )
            session.add(row)
            session.flush()
            self._replace_parcel_snapshots(session, row, parcel_snapshots)
            return PlcShipmentReservation("reserved", row)

    @staticmethod
    def _lock_request(session: Session, request_key: str, count: int | None) -> None:
        if count is not None and not 1 <= count <= 20:
            raise ValueError("Eine Sendung benötigt 1 bis 20 Pakete")
        if session.get_bind().dialect.name == "postgresql":
            lock(session, request_key)

    def _guard_archive(self, session: Session, key: str, scope: Scope, number: str,
                       reference: str, archived: bool) -> None:
        if not archived:
            return
        lock(session, f"plc-reference:{scope.tenant}:{reference}")
        query = self._identity_rows(scope, number, reference).where(
            PlcShipment.request_key != key, PlcShipment.reference == reference,
            PlcShipment.invoice_number == number,
        )
        if session.scalar(query.with_only_columns(PlcShipment.id).limit(1)) is not None:
            raise ValueError("Referenz bereits verwendet · neue Lieferung separat anlegen")

    def _identity_rows(self, scope: Scope, number: str, reference: str) -> Select[tuple[PlcShipment]]:
        return select(PlcShipment).where(
            PlcShipment.mode == scope.mode, PlcShipment.status != "failed",
            PlcShipment.tenant.in_((self.tenant, "")),
            (PlcShipment.invoice_number == number) | (PlcShipment.reference == reference)
            | (PlcShipment.invoice_id == scope.invoice_id),
        )

    def _check_identity(self, session: Session, scope: Scope, number: str, reference: str) -> None:
        invoice_id = scope.invoice_id
        if not invoice_id:
            raise ValueError("Rechnungs-ID fehlt")
        lock(session, f"plc-reference:{self.tenant}:{reference}")
        lock(session, f"plc-number:{self.tenant}:{number}")
        query = self._identity_rows(scope, number, reference).where(
            (PlcShipment.invoice_id != invoice_id) | (PlcShipment.tenant != self.tenant),
        )
        if session.scalar(query.with_only_columns(PlcShipment.id).limit(1)) is not None:
            raise ValueError("Rechnung oder Referenz kollidiert · Belege prüfen")

    def check_identity(self, invoice_id: str, number: str, reference: str, *, mode: str = "LIVE") -> None:
        with self._scope() as session:
            self._check_identity(session, self.scope(invoice_id, mode), number, reference)

    def legacy_archive_candidate(self, scope: Scope, number: str, reference: str) -> bool:
        """Permit an exact filename hint only for one unambiguous legacy record."""
        if not all((scope.invoice_id, number, reference)):
            return False
        query = self._identity_rows(scope, number, reference).limit(2)
        with self._scope() as session:
            rows = session.scalars(query).all()
            return len(rows) == 1 and (
                rows[0].tenant, rows[0].invoice_id, rows[0].invoice_number, rows[0].reference
            ) == (scope.tenant, "", number, reference)

    def shipment_count(self, invoice_id: str) -> int:
        with self._scope() as session:
            query = self._selection(invoice_id, "LIVE").where(PlcShipment.status != "failed")
            return int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)

    def progress(self, invoice_id: str, expected: dict[str, tuple[str, str, int]] | None = None) -> tuple[Counter[str], int]:
        from xw_office.services.plc.allocation import progress

        with self._scope() as session:
            return progress(shipping_adjustments.history(session, self.scope(invoice_id)), expected)

    def packing_progress(self, invoice_id: str, expected: dict[str, tuple[str, str, int]]
                         ) -> tuple[Counter[str], int]:
        from xw_office.services.plc.allocation import progress
        from xw_office.services.plc.release_guard import check_automatic

        scope = self.scope(invoice_id)
        with self._scope() as session:
            shipping_print.check_print_state(session, scope.key)
            check_automatic(session, scope)
            rows = shipping_adjustments.history(session, scope, include_pending=True)
            return progress(rows, expected)

    def reverse_allocation(self, invoice_id: str, change: shipping_adjustments.Reversal) -> None:
        with self._scope() as session:
            shipping_adjustments.reverse(session, self.scope(invoice_id), change)

    def _reserve_lines(self, session: Session, invoice_id: str, request_key: str,
                       snapshots: tuple[dict[str, object], ...]) -> None:
        from xw_office.services.plc.allocation import check_reservation

        lock(session, f"plc-invoice:{self.tenant}:{invoice_id}")
        packages: list[Any] = [snapshot["contents"] for snapshot in snapshots]
        scope = self.scope(invoice_id)
        shipping_print.check_print_state(session, scope.key)
        history = shipping_adjustments.history(session, scope, request_key)
        from xw_office.services.plc.reconciliation import check_release
        history = check_release(session, scope, packages, history)
        previous_orders = {(item.get("source"), item.get("order_id")) for _, items in history for item in items}
        request_orders = {(item.get("source"), item.get("order_id")) for items in packages for item in items}
        if len(previous_orders | request_orders) != 1:
            raise ValueError("Auftragsherkunft widersprüchlich")
        check_reservation(packages, history)

    @staticmethod
    def _replace_parcel_snapshots(
        session: Session, shipment: PlcShipment, snapshots: tuple[dict[str, object], ...]
    ) -> None:
        session.execute(delete(PlcParcelManifest).where(PlcParcelManifest.shipment_id == shipment.id))
        session.flush()
        for index, snapshot in enumerate(snapshots, start=1):
            session.add(PlcParcelManifest(
                shipment_id=shipment.id,
                package_number=index,
                parcel_reference=str(snapshot.get("reference") or ""),
                weight_kg=Decimal(str(snapshot["weight_kg"])) if snapshot.get("weight_kg") is not None else None,
                contents_json=json.dumps(snapshot.get("contents") or [], ensure_ascii=False),
            ))

    def _request(self, session: Session, key: str) -> PlcShipment | None:
        return session.scalar(select(PlcShipment).where(
            PlcShipment.request_key == key, PlcShipment.tenant == self.tenant
        ).with_for_update())

    def mark_created(
        self,
        request_key: str,
        *,
        tracking_codes: tuple[str, ...],
        label_sha256: str,
        collo_codes: tuple[tuple[str, ...], ...] = (),
        recovery_json: str = "",
    ) -> PlcShipment | None:
        with self._scope() as session:
            row = self._request(session, request_key)
            if row is None:
                return None
            if row.status != "sending":
                if row.label_sha256 != label_sha256:
                    raise ValueError("Widersprüchliche PLC-Antwort")
                return row
            row.responded_at = datetime.datetime.now(datetime.timezone.utc)
            row.status = "created"
            row.recovery_json = recovery_json
            row.tracking_codes_json = json.dumps(list(tracking_codes))
            row.response_collo_codes_json = json.dumps([list(group) for group in collo_codes])
            row.label_sha256 = label_sha256
            row.error_code = ""
            row.error_message = ""
            parcels = session.scalars(
                select(PlcParcelManifest).where(PlcParcelManifest.shipment_id == row.id)
            ).all()
            # Only one physical parcel and one returned code are unambiguous.
            if len(parcels) == 1 and len(tracking_codes) == 1:
                parcels[0].tracking_code = tracking_codes[0]
                parcels[0].code_assignment = "single_parcel"
            session.flush()
            return row

    def _selection(self, invoice_id: str, mode: str) -> Select[tuple[PlcShipment]]:
        query = select(PlcShipment).where(PlcShipment.tenant == self.tenant, PlcShipment.invoice_id == invoice_id, PlcShipment.invoice_id != "")
        if mode:
            return query.where(PlcShipment.mode == mode)
        # Compatibility for callers without a mode only when the invoice has one mode.
        modes = select(PlcShipment.mode).where(PlcShipment.tenant == self.tenant, PlcShipment.invoice_id == invoice_id).distinct()
        return query.where(select(func.count()).select_from(modes.subquery()).scalar_subquery() == 1)

    def _unique_codes(self, session: Session, shipments: list[PlcShipment]) -> set[str]:
        if not shipments:
            return set()
        codes = set(_response_codes(row.tracking_codes_json for row in shipments)) - {""}
        if not codes:
            return set()
        matches = [PlcShipment.tracking_codes_json.contains(json.dumps(code), autoescape=True) for code in codes]
        responses = session.scalars(select(PlcShipment.tracking_codes_json).where(
            PlcShipment.tenant == self.tenant, PlcShipment.mode == shipments[0].mode,
            PlcShipment.status.in_(("created", "print_queued", "printed")), or_(*matches)
        ))
        counts = Counter(_response_codes(responses))
        return {code for code in codes if counts[code] == 1}

    def list_parcel_evidence(self, *, invoice_id: str, invoice_number: str = "", mode: str = "") -> list[PlcParcelEvidence]:
        with self._scope() as session:
            shipments = session.scalars(
                self._selection(invoice_id, mode)
                .where(PlcShipment.status.in_(("created", "print_queued", "printed")))
                .order_by(PlcShipment.created_at, PlcShipment.id)
            ).all()
            unique_codes = self._unique_codes(session, list(shipments))
            evidence: list[PlcParcelEvidence] = []
            for shipment in shipments:
                evidence.extend(self._shipment_evidence(session, shipment, unique_codes))
            return evidence

    def _shipment_evidence(self, session: Session, shipment: PlcShipment, unique_codes: set[str]
                          ) -> list[PlcParcelEvidence]:
        evidence: list[PlcParcelEvidence] = []
        parcels = session.scalars(
            select(PlcParcelManifest)
            .where(PlcParcelManifest.shipment_id == shipment.id)
            .order_by(PlcParcelManifest.package_number)
        ).all()
        response = json.loads(shipment.tracking_codes_json or "[]")
        codes = tuple(code for code in response if code in unique_codes)
        if not parcels:
            evidence.append(PlcParcelEvidence.without_manifest(shipment, codes, len(codes) != len(response)))
        for parcel in parcels:
            contents = json.loads(parcel.contents_json or "[]")
            tracking_events = session.scalars(
                select(PlcTrackingEvent)
                .where(PlcTrackingEvent.tenant == self.tenant, PlcTrackingEvent.mode == shipment.mode, PlcTrackingEvent.tracking_code == parcel.tracking_code)
            ).all() if parcel.tracking_code in unique_codes else []
            evidence.append(PlcParcelEvidence(
                shipment_id=str(shipment.id), reference=shipment.reference,
                status=shipment.status, created_at=shipment.created_at,
                package_number=parcel.package_number, package_count=len(parcels),
                weight_kg=parcel.weight_kg, contents=tuple(contents),
                tracking_code=parcel.tracking_code if parcel.tracking_code in unique_codes else "",
                available_codes=codes, code_conflict=len(codes) != len(response),
                code_assignment=parcel.code_assignment, confirmed_at=parcel.confirmed_at,
                packing_pdf_sha256=parcel.packing_pdf_sha256,
                responded_at=shipment.responded_at, label_sha256=shipment.label_sha256,
                printed_at=shipment.printed_at, mode=shipment.mode,
                events=tuple(sorted((PostTrackingEvent(
                    tracking_code=event.tracking_code, event_id=event.event_id,
                    occurred_at=event.occurred_at, event_type=event.event_type,
                    event_reason=event.event_reason,
                    event_postal_code=event.event_postal_code,
                    event_city=event.event_city, event_country=event.event_country,
                    source_sha256=event.source_sha256, source_time=event.source_time,
                ) for event in tracking_events), key=PostTrackingEvent.chronological_key)),
            ))
        return evidence

    def import_post_tracking_xml(
        self, raw: bytes, *, invoice_id: str, invoice_number: str = "", mode: str = ""
    ) -> int:
        return self.import_tracking_counts(raw, invoice_id=invoice_id, mode=mode)[0]

    def import_tracking_counts(
        self, raw: bytes, *, invoice_id: str, mode: str = ""
    ) -> tuple[int, int, int]:
        """Store only events whose code belongs to the selected invoice's PLC response."""
        events = parse_post_tracking_xml(raw)
        with self._scope() as session:
            lock(session, f"tracking:{self.tenant}:{invoice_id}")
            shipments = session.scalars(self._selection(invoice_id, mode).where(
                PlcShipment.status.in_(("created", "print_queued", "printed"))
            )).all()
            modes = {shipment.mode for shipment in shipments}
            if len(modes) != 1:
                return 0, 0, len(events)
            active_mode = modes.pop()
            known_codes = self._unique_codes(session, list(shipments))
            count = 0
            foreign = 0
            seen = set()
            for event in events:
                if event.tracking_code not in known_codes:
                    foreign += 1
                    continue
                identity = (event.tracking_code, event.event_id)
                if identity in seen:
                    continue
                seen.add(identity)
                existing = session.scalar(select(PlcTrackingEvent).where(
                    PlcTrackingEvent.tenant == self.tenant, PlcTrackingEvent.mode == active_mode,
                    PlcTrackingEvent.tracking_code == event.tracking_code,
                    PlcTrackingEvent.event_id == event.event_id,
                ))
                if existing is not None:
                    continue
                session.add(PlcTrackingEvent(tenant=self.tenant, mode=active_mode, **event.__dict__))
                count += 1
            session.flush()
            return count, len(events) - count - foreign, foreign

    def correct_code(self, *, invoice_id: str, mode: str, shipment_id: str,
                     package_number: int, code: str, reason: str, swap_package: int | None = None,
                     expected_code: str | None = None) -> None:
        if not reason.strip():
            raise ValueError("Korrektur begründen")
        with self._scope() as session:
            shipment = session.scalar(self._selection(invoice_id, mode).where(
                PlcShipment.id == uuid.UUID(shipment_id)
            ).with_for_update())
            if shipment is None or code not in self._unique_codes(session, [shipment]):
                raise ValueError("Code gehört nicht zur Sendung")
            parcels = session.scalars(select(PlcParcelManifest).where(
                PlcParcelManifest.shipment_id == shipment.id
            )).all()
            target = self._correction_target(list(parcels), package_number, expected_code)
            if target.tracking_code == code:
                return
            other = next((p for p in parcels if p.tracking_code == code), None)
            if (other.package_number if other else None) != swap_package:
                raise ValueError("Code bereits zugeordnet oder Zuordnung geändert")
            scope = self.scope(invoice_id, mode)
            if other:
                self._correct_assignment(session, scope, other, target.tracking_code, reason)
            self._correct_assignment(session, scope, target, code, reason)

    @staticmethod
    def _correction_target(parcels: list[PlcParcelManifest], package_number: int,
                           expected_code: str | None) -> PlcParcelManifest:
        target = next((p for p in parcels if p.package_number == package_number), None)
        if target is None or not target.tracking_code:
            raise ValueError("Bestätigte Zuordnung fehlt")
        if expected_code is not None and target.tracking_code != expected_code:
            raise ValueError("Zuordnung zwischenzeitlich geändert")
        return target

    @staticmethod
    def _correct_assignment(session: Session, scope: Scope, parcel: PlcParcelManifest,
                            code: str, reason: str) -> None:
        now = datetime.datetime.now(datetime.timezone.utc)
        data = {"shipment": str(parcel.shipment_id), "package": parcel.package_number,
                "before": parcel.tracking_code, "after": code, "reason": reason.strip(), "time": now.isoformat()}
        session.add(ShippingChange(scope=scope.key, kind="code_correction", payload=json.dumps(data, ensure_ascii=False)))
        parcel.tracking_code = code
        parcel.code_assignment = "corrected"
        parcel.confirmed_at = now

    def confirm_parcel_code(self, *, shipment_id: str, package_number: int, tracking_code: str) -> bool:
        code = tracking_code.strip()
        with self._scope() as session:
            try:
                shipment_uuid = uuid.UUID(shipment_id)
            except ValueError:
                return False
            shipment = session.get(PlcShipment, shipment_uuid, with_for_update=True)
            if shipment is None or shipment.tenant != self.tenant or shipment.status not in {"created", "print_queued", "printed"}:
                return False
            if code not in self._unique_codes(session, [shipment]):
                return False
            parcel = session.scalar(select(PlcParcelManifest).where(
                PlcParcelManifest.shipment_id == shipment.id,
                PlcParcelManifest.package_number == package_number,
            ))
            if parcel is None:
                return False
            assigned = session.scalar(select(PlcParcelManifest).where(
                PlcParcelManifest.shipment_id == shipment.id,
                PlcParcelManifest.tracking_code == code,
                PlcParcelManifest.id != parcel.id,
            ))
            if assigned is not None:
                return False
            if parcel.tracking_code:
                return parcel.tracking_code == code
            parcel.tracking_code = code
            parcel.code_assignment = "operator_confirmed"
            parcel.confirmed_at = datetime.datetime.now(datetime.timezone.utc)
            session.flush()
            return True

    def pending(self, invoice_id: str, mode: str = "LIVE") -> list[str]:
        with self._scope() as session:
            rows = session.scalars(self._selection(invoice_id, mode).where(PlcShipment.recovery_json != ""))
            return [row.recovery_json for row in rows]

    def finish_recovery(self, key: str) -> None:
        self._mark(key, recovery_json="")

    def set_packing_pdf_sha256(self, request_key: str, sha256: str) -> None:
        with self._scope() as session:
            shipment = self._request(session, request_key)
            if shipment is None:
                return
            for parcel in session.scalars(select(PlcParcelManifest).where(
                PlcParcelManifest.shipment_id == shipment.id
            )):
                parcel.packing_pdf_sha256 = sha256

    def mark_print_queued(self, request_key: str, print_job_id: str) -> PlcShipment | None:
        return self._mark(request_key, status="print_queued", print_job_id=print_job_id)

    def mark_printed_by_job_id(self, print_job_id: str) -> PlcShipment | None:
        if not print_job_id:
            return None
        with self._scope() as session:
            row = session.scalar(
                select(PlcShipment).where(PlcShipment.tenant == self.tenant, PlcShipment.print_job_id == str(print_job_id or ""))
            )
            if row is None:
                return None
            if row.status == "printed":
                return row
            row.status = "printed"
            row.printed_at = func.now()
            session.flush()
            return row

    def list_printed_since(self, since: datetime.datetime) -> list[PlcPrintedShipment]:
        with self._scope() as session:
            rows = session.execute(
                select(
                    PlcShipment.country_iso2,
                    PlcShipment.product_code,
                    PlcShipment.weight_kg,
                    PlcShipment.price_eur,
                    PlcShipment.printed_at,
                )
                .where(PlcShipment.tenant == self.tenant, PlcShipment.status == "printed")
                .where(PlcShipment.mode == "LIVE")
                .where(PlcShipment.printed_at.is_not(None))
                .where(PlcShipment.printed_at >= since)
                .order_by(PlcShipment.printed_at)
            ).all()
            return [
                PlcPrintedShipment(
                    country_iso2=str(row.country_iso2 or ""),
                    product_code=str(row.product_code or ""),
                    weight_kg=Decimal(row.weight_kg) if row.weight_kg is not None else None,
                    price_eur=Decimal(row.price_eur) if row.price_eur is not None else None,
                    printed_at=row.printed_at,
                )
                for row in rows
                if row.printed_at is not None
            ]

    def mark_failed(self, request_key: str, *, error_code: str, error_message: str) -> PlcShipment | None:
        return self._mark(
            request_key,
            status="failed",
            error_code=str(error_code or "")[:64],
            error_message=str(error_message or "")[:2000],
        )

    def mark_unknown(self, request_key: str, *, error_message: str) -> PlcShipment | None:
        return self._mark(
            request_key,
            status="unknown",
            error_code="TRANSPORT_UNKNOWN",
            error_message=str(error_message or "")[:2000],
        )

    def _mark(self, request_key: str, **values: str) -> PlcShipment | None:
        with self._scope() as session:
            row = self._request(session, request_key)
            if row is None:
                return None
            if values.get("status") in {"failed", "unknown"} and row.status not in {"sending", "unknown"}:
                raise ValueError("Bereits erstellte Sendung kann nicht freigegeben werden")
            if values.get("status") == "print_queued":
                shipping_print.record_queue(session, row, values["print_job_id"])
                return row
            for key, value in values.items():
                setattr(row, key, value)
            session.flush()
            return row
