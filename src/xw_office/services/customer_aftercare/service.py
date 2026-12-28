"""Facade for Lieferkorrekturen: badges, manager-dialog listing, review-popup confirmation."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import json
import uuid

from xw_office.core.config import AppConfig
from xw_office.models.customer_aftercare import WRONG_ITEM_KEPT, CustomerAftercareCase, CustomerAftercareItem
from xw_office.repositories.customer_aftercare import (
    CustomerAftercareItemInput,
    CustomerAftercareRepository,
)
from xw_office.services.customer_aftercare.inbox_service import (
    CustomerAftercareInboxService,
    InboxPollResult,
)
from xw_office.services.customer_aftercare.trigger_service import (
    CustomerAftercareTriggerService,
    TriggerRunResult,
)
from xw_office.services.sendungen.service import OffeneSendungenService, SendungProductLine

#: Manager-dialog filters (spec §7): Zu prüfen / Fällig / Wartet / Erledigt / Alle.
MANAGER_FILTERS = ("zu_pruefen", "faellig", "wartet", "erledigt", "alle")

_FILTER_STATUSES: dict[str, tuple[str, ...]] = {
    "zu_pruefen": ("PENDING_REVIEW",),
    "faellig": ("TRIGGERED",),
    "wartet": ("WAITING",),
    "erledigt": ("RESOLVED",),
    "alle": (
        "PENDING_REVIEW",
        "WAITING",
        "TRIGGERED",
        "SNOOZED",
        "RESOLVED",
        "IGNORED",
        "CANCELLED",
    ),
}


@dataclass(frozen=True)
class CaseTypePolicy:
    """How a confirmed case_type drives the case lifecycle (spec §2)."""

    customer_type: str  # "B2B" | "B2C" | ""
    wait_for_next_order: bool
    invoice_required: bool


#: One entry per confirmable Falltyp from the review popup (spec §4's dropdown).
#: UNKNOWN ("Sonstiges / manuell prüfen") never waits and never auto-triggers —
#: see CustomerAftercareService.confirm_case for how it's kept out of both the
#: due-date trigger and the immediate-trigger path.
_POLICIES: dict[str, CaseTypePolicy] = {
    "B2B_WRONG_DELIVERY": CaseTypePolicy("B2B", wait_for_next_order=True, invoice_required=False),
    "B2B_MISSING_ITEMS": CaseTypePolicy("B2B", wait_for_next_order=True, invoice_required=False),
    "B2C_WRONG_DELIVERY": CaseTypePolicy("B2C", wait_for_next_order=False, invoice_required=False),
    "B2B_CUSTOMER_ORDER_ERROR": CaseTypePolicy(
        "B2B", wait_for_next_order=False, invoice_required=True
    ),
    "MANUAL_REDELIVERY": CaseTypePolicy("", wait_for_next_order=True, invoice_required=False),
    "UNKNOWN": CaseTypePolicy("", wait_for_next_order=False, invoice_required=False),
}


def resolve_case_policy(case_type: str) -> CaseTypePolicy:
    return _POLICIES.get(case_type, _POLICIES["UNKNOWN"])


class CustomerAftercareService:
    """Facade used by the Tagesgeschäft badges, the manager dialog and the review popup."""

    def __init__(
        self,
        repo: CustomerAftercareRepository | None,
        inbox: CustomerAftercareInboxService,
        trigger: CustomerAftercareTriggerService,
        config: AppConfig,
        sendungen: OffeneSendungenService | None = None,
    ) -> None:
        self._repo = repo
        self._inbox = inbox
        self._trigger = trigger
        self._config = config
        self._sendungen = sendungen

    # -- badges ---------------------------------------------------------------

    def count_pending_review(self) -> int:
        return self._repo.count_pending_review() if self._repo is not None else 0

    def count_due(self) -> int:
        return self._repo.count_due() if self._repo is not None else 0

    # -- listing ----------------------------------------------------------------

    def list_cases_for_filter(self, filter_key: str) -> list[CustomerAftercareCase]:
        if self._repo is None:
            return []
        statuses = _FILTER_STATUSES.get(filter_key, _FILTER_STATUSES["alle"])
        return self._repo.list_by_statuses(statuses)

    def get_case(self, case_id: uuid.UUID) -> CustomerAftercareCase | None:
        return self._repo.get_case(case_id) if self._repo is not None else None

    def get_items(self, case_id: uuid.UUID) -> list[CustomerAftercareItem]:
        return self._repo.get_items(case_id) if self._repo is not None else []

    def bound_redeliveries(self, order_number: str) -> list[CustomerAftercareCase]:
        return self._repo.bound_redeliveries(order_number) if self._repo else []

    def wrong_delivery_for_invoice(self, invoice_id: str) -> CustomerAftercareCase | None:
        return self._repo.wrong_delivery_for_invoice(invoice_id) if self._repo else None

    def complete_wrong_delivery(self, case: CustomerAftercareCase) -> None:
        if self._repo is None or self._sendungen is None:
            raise RuntimeError("Versandabschluss nicht konfiguriert.")
        if case.status != "RESOLVED":
            self._sendungen.mark_done(case.dispatch_id, done=True, resolve_aftercare=False)
            self._repo.mark_delivery_note_printed([case.id])

    def claim_for_invoice(self, **kwargs: object) -> list[CustomerAftercareCase]:
        if self._repo is None:
            return []
        cases = self._repo.claim_for_invoice(**kwargs)  # type: ignore[arg-type]
        # A previously visible ASAP dispatch is now attached to the target
        # invoice. Remove it from the open queue immediately; the relational
        # case remains retryable until the delivery note is physically printed.
        if self._sendungen is not None:
            for case in cases:
                if case.dispatch_id:
                    try:
                        self._sendungen.mark_done(
                            case.dispatch_id, done=True, resolve_aftercare=False
                        )
                    except Exception:
                        pass
        return cases

    def mark_delivery_note_printed(self, case_ids: list[uuid.UUID], *, path: str = "") -> None:
        if self._repo is not None:
            self._repo.mark_delivery_note_printed(case_ids, path=path)
            self._sync_flow_aftercare()

    def mark_claim_printing(self, case_ids: list[uuid.UUID]) -> None:
        if self._repo is not None:
            self._repo.mark_claim_printing(case_ids)

    def release_invoice_claim(self, case_ids: list[uuid.UUID]) -> None:
        if self._repo is not None:
            self._repo.release_invoice_claim(case_ids)

    def release_invoice_claim_for_invoice(self, invoice_id: str) -> None:
        if self._repo is None:
            return
        cases = self._repo.release_invoice_claim_for_invoice(invoice_id)
        if self._sendungen is not None:
            for case in cases:
                if case.dispatch_id:
                    try:
                        self._sendungen.mark_done(
                            case.dispatch_id, done=False, resolve_aftercare=False
                        )
                    except Exception:
                        pass

    def snooze_case(
        self,
        case_id: uuid.UUID,
        *,
        mode: str,
        until: datetime.datetime | None = None,
        reason: str = "",
    ) -> CustomerAftercareCase | None:
        if self._repo is None:
            return None
        case = self._repo.snooze_case(case_id, mode=mode, until=until, reason=reason)
        if case is not None and case.dispatch_id and self._sendungen is not None:
            self._sendungen.mark_done(case.dispatch_id, done=True, resolve_aftercare=False)
        self._sync_flow_aftercare()
        return case

    def make_immediate(self, case_id: uuid.UUID) -> CustomerAftercareCase | None:
        if self._repo is None:
            return None
        case = self._repo.trigger_immediate(case_id)
        if case is not None:
            if case.dispatch_id and self._sendungen is not None:
                self._sendungen.mark_done(case.dispatch_id, done=False, resolve_aftercare=False)
            else:
                self._ensure_dispatch_for_case(case)
        self._sync_flow_aftercare()
        return case

    def release_next_start_snoozes(self) -> int:
        released = self._release_snoozes(mode="NEXT_START")
        self.ensure_asap_dispatches()
        self._sync_flow_aftercare()
        return released

    def _release_snoozes(self, *, mode: str | None = None) -> int:
        if self._repo is None:
            return 0
        cases = self._repo.release_snoozes(mode=mode)
        if self._sendungen is not None:
            for case in cases:
                if case.dispatch_id:
                    self._sendungen.mark_done(case.dispatch_id, done=False, resolve_aftercare=False)
        return len(cases)

    # -- inbox polling ------------------------------------------------------

    def poll_inbox(self, *, allow_interactive_auth: bool = True) -> InboxPollResult:
        result = self._inbox.poll_inbox(
            lookback_days=14, max_items=60, allow_interactive_auth=allow_interactive_auth
        )
        self._sync_flow_aftercare()
        return result

    # -- trigger polling (Phase 10 wires the actual QTimer cadence) -----------

    def check_due_cases(self) -> TriggerRunResult:
        self._release_snoozes()
        result = self._trigger.check_due_cases()
        self.ensure_asap_dispatches()
        self._sync_flow_aftercare()
        return result

    def check_new_orders_for_waiting_cases(self) -> TriggerRunResult:
        result = self._trigger.check_new_orders_for_waiting_cases()
        self._sync_flow_aftercare()
        return result

    # -- review popup (spec §4) ------------------------------------------------

    def confirm_case(
        self,
        case_id: uuid.UUID,
        *,
        case_type: str,
        courtesy: bool,
        note: str = "",
        selected_items: tuple[CustomerAftercareItemInput, ...] | None = None,
    ) -> CustomerAftercareCase | None:
        """Apply the user's confirmed/edited type + Kulanz choice from the review popup."""
        if self._repo is None:
            return None
        policy = resolve_case_policy(case_type)
        if selected_items is not None:
            selected_keys = {
                (
                    item.source_kind,
                    item.source_item_id,
                    item.component_id,
                    item.sku,
                    item.name,
                )
                for item in selected_items
            }
            retained = [
                CustomerAftercareItemInput(
                    role=(
                        "WRONG_DELIVERED"
                        if item.role == "WRONG_DELIVERED"
                        else "ORIGINAL_CANDIDATE"
                    ),
                    sku=item.sku,
                    name=item.name,
                    quantity=item.quantity,
                    sevdesk_part_id=item.sevdesk_part_id,
                    source_unit_price=item.source_unit_price,
                    source_tax_rate=item.source_tax_rate,
                    source_discount_percent=item.source_discount_percent,
                    source_kind=item.source_kind,
                    source_item_id=item.source_item_id,
                    parent_sku=item.parent_sku,
                    component_id=item.component_id,
                    origin_invoice_number=item.origin_invoice_number,
                    origin_order_number=item.origin_order_number,
                    note=item.note,
                )
                for item in self._repo.get_items(case_id)
                if item.role == "WRONG_DELIVERED"
                or (
                    item.role != "WRONG_DELIVERED"
                    and (
                        item.source_kind,
                        item.source_item_id,
                        item.component_id,
                        item.sku,
                        item.name,
                    )
                    not in selected_keys
                )
            ]
            self._repo.replace_items(case_id, [*retained, *selected_items])
        if case_type == "UNKNOWN":
            wait_for_next_order = False
            due_at: datetime.datetime | None = None
            trigger_now = False
        else:
            wait_for_next_order = policy.wait_for_next_order
            trigger_now = not wait_for_next_order
            existing = self._repo.get_case(case_id)
            created_at = existing.created_at if existing is not None else None
            if created_at is not None and created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=datetime.timezone.utc)
            due_at = (
                (created_at or datetime.datetime.now(datetime.timezone.utc))
                + datetime.timedelta(days=self._config.customer_aftercare.b2b.max_wait_days)
                if wait_for_next_order
                else None
            )
        result = self._repo.confirm_classification(
            case_id,
            case_type=case_type,
            courtesy=courtesy,
            customer_type=policy.customer_type,
            wait_for_next_order=wait_for_next_order,
            due_at=due_at,
            trigger_now=trigger_now,
            trigger_reason="IMMEDIATE" if trigger_now else "",
            invoice_required=policy.invoice_required,
            note=note,
        )
        if result is not None and trigger_now:
            self._ensure_dispatch_for_case(result)
        self._sync_flow_aftercare()
        return result

    def confirm_manual_redelivery(
        self,
        case_id: uuid.UUID,
        *,
        shipping_mode: str,
        note: str = "",
    ) -> CustomerAftercareCase | None:
        """Activate a case created from the invoice action."""
        if self._repo is None:
            return None
        immediate = str(shipping_mode or "").strip().upper() == "IMMEDIATE"
        existing = self._repo.get_case(case_id)
        if existing is None:
            return None
        try:
            address = json.loads(existing.address_lines_json or "[]")
        except (TypeError, ValueError):
            address = []
        has_address = isinstance(address, list) and any(str(line).strip() for line in address)
        if not has_address:
            if immediate:
                raise ValueError("Sofortversand ist ohne zustellfähige Lieferadresse nicht möglich")
            # Keep an editable draft in review until the address is supplied.
            return existing
        has_selected_items = any(
            item.role in {"MISSING_TO_SEND", "CORRECTED_ORDER_ITEM"}
            for item in self._repo.get_items(case_id)
        )
        if not has_selected_items:
            if immediate:
                raise ValueError(
                    "Für die Nachlieferung muss mindestens eine Position ausgewählt werden"
                )
            return existing
        if (
            not immediate and shipping_mode == "WAIT_NEXT_ORDER"
            and not existing.wix_contact_id and not existing.sevdesk_contact_id
        ):
            raise ValueError("Für die nächste Bestellung fehlt eine eindeutige Kunden-ID.")
        if (
            not immediate
            and existing.classification_confirmed_at is not None
            and existing.status in {"WAITING", "TRIGGERED", "SNOOZED"}
        ):
            # Editing products/notes must not cancel an explicit snooze or
            # restart an already-running 20-day deadline.
            return existing
        created_at = existing.created_at
        if created_at is not None and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=datetime.timezone.utc)
        due_at = (
            None
            if immediate or shipping_mode == "WAIT_NEXT_ORDER"
            else (
                (created_at or datetime.datetime.now(datetime.timezone.utc))
                + datetime.timedelta(days=self._config.customer_aftercare.b2b.max_wait_days)
            )
        )
        result = self._repo.confirm_classification(
            case_id,
            case_type="MANUAL_REDELIVERY",
            courtesy=True,
            customer_type="",
            wait_for_next_order=not immediate,
            due_at=due_at,
            trigger_now=immediate,
            trigger_reason="IMMEDIATE" if immediate else "",
            invoice_required=False,
            note=note,
            shipping_mode="IMMEDIATE" if immediate else shipping_mode,
        )
        if result is not None and immediate:
            if result.dispatch_id and self._sendungen is not None:
                self._repo.set_dispatch(
                    result.id, dispatch_id=result.dispatch_id, dispatch_status="ASAP"
                )
                self._sendungen.mark_done(result.dispatch_id, done=False, resolve_aftercare=False)
            else:
                self._ensure_dispatch_for_case(result)
        self._sync_flow_aftercare()
        return result

    def _sync_flow_aftercare(self) -> None:
        if self._sendungen is None:
            return
        sync = getattr(self._sendungen, "sync_aftercare_cases", None)
        if callable(sync):
            try:
                sync()
            except Exception:  # noqa: BLE001 - Flow mirroring must not block Office
                return

    def prepare_redelivery_dispatch(self, case_id: uuid.UUID) -> None:
        """Prepare just the selected due case, without waiting for the polling interval."""
        case = self.get_case(case_id)
        if (
            case is None or case.status != "TRIGGERED" or case.shipping_mode == WRONG_ITEM_KEPT
            or case.trigger_wix_order_number or case.trigger_reason not in {"MAX_WAIT_EXPIRED", "IMMEDIATE", "SNOOZE_EXPIRED"}
        ):
            raise ValueError("Der Fall ist nicht für einen separaten Versand freigegeben.")
        if case.dispatch_id:
            return
        if not self._ensure_dispatch_for_case(case):
            raise ValueError("Versandauftrag fehlt. Bitte die Positionen und die Versandkonfiguration prüfen.")
        self._sync_flow_aftercare()

    def ensure_asap_dispatches(self) -> int:
        """Expose due/immediate cases in OFFENE SENDUNGEN exactly once."""
        if self._repo is None or self._sendungen is None:
            return 0
        cases = [
            case
            for case in self._repo.list_by_statuses(("TRIGGERED",))
            if case.trigger_reason in {"MAX_WAIT_EXPIRED", "IMMEDIATE", "SNOOZE_EXPIRED"}
        ]
        created = 0
        for case in cases:
            if self._ensure_dispatch_for_case(case):
                created += 1
        return created

    def _ensure_dispatch_for_case(self, case: CustomerAftercareCase) -> bool:
        if self._repo is None or self._sendungen is None or case.shipping_mode == WRONG_ITEM_KEPT:
            return False
        dispatch_id = f"nachlieferung-{case.id}"
        if case.dispatch_id and case.dispatch_status not in {"CANCELLED", "FAILED"}:
            return False
        items = self._repo.get_items(case.id)
        products = [
            SendungProductLine(
                quantity=str(max(1, int(item.quantity or 1))),
                name=item.name or item.sku,
                sku=item.sku,
                note=item.note or "Nachlieferung – nicht verrechnen",
                free_delivery=True,
                no_return_required=True,
            )
            for item in items
            if item.role in {"MISSING_TO_SEND", "CORRECTED_ORDER_ITEM"}
        ]
        if not products:
            return False
        try:
            address = json.loads(case.address_lines_json or "[]")
        except (TypeError, ValueError):
            address = []
        address_lines = (
            [str(line).strip() for line in address if str(line).strip()]
            if isinstance(address, list)
            else []
        )
        subject = "Nachlieferung"
        if case.source_invoice_number:
            subject += f" {case.source_invoice_number}"
        if case.source_wix_order_number:
            subject += f" / Wix {case.source_wix_order_number}"
        note = case.note or "Kostenlose Nachlieferung – nicht verrechnen."
        self._sendungen.create_manual_case(
            case_id=dispatch_id,
            subject=subject,
            note=note,
            address_lines=address_lines,
            products=products,
        )
        self._repo.set_dispatch(case.id, dispatch_id=dispatch_id, dispatch_status="ASAP")
        return True

    def ignore_case(self, case_id: uuid.UUID) -> CustomerAftercareCase | None:
        result = self._repo.mark_ignored(case_id) if self._repo is not None else None
        self._sync_flow_aftercare()
        return result

    # -- manual manager-dialog actions -----------------------------------------

    def mark_resolved(self, case_id: uuid.UUID) -> CustomerAftercareCase | None:
        if self._repo is None:
            return None
        existing = self._repo.get_case(case_id)
        if existing is not None and existing.dispatch_id and self._sendungen is not None:
            self._sendungen.mark_done(existing.dispatch_id, done=True, resolve_aftercare=False)
        result = self._repo.mark_resolved(case_id)
        self._sync_flow_aftercare()
        return result

    def mark_cancelled(self, case_id: uuid.UUID) -> CustomerAftercareCase | None:
        if self._repo is None:
            return None
        existing = self._repo.get_case(case_id)
        if existing is not None and existing.dispatch_id and self._sendungen is not None:
            self._sendungen.mark_done(existing.dispatch_id, done=True, resolve_aftercare=False)
        result = self._repo.mark_cancelled(case_id)
        self._sync_flow_aftercare()
        return result

    def mark_invoice_skipped(self, case_id: uuid.UUID) -> CustomerAftercareCase | None:
        result = self._repo.mark_invoice_skipped(case_id) if self._repo is not None else None
        self._sync_flow_aftercare()
        return result
