"""Services for paid digital sheet-music license fulfillment."""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

import httpx

from xw_office.core.config import DigitalLicensesSection
from xw_office.core.onedrive_paths import portable_onedrive_path, resolve_account_path
from xw_office.services.layout.service import LayoutToolsService
from xw_office.services.invoice_processing.operation_claims import InvoiceOperationClaimStore
from xw_office.services.mailing.outlook_compose import (
    OutlookComposeError,
    OutlookDraftUncertainError,
    find_classic_outlook_delivery,
    open_classic_outlook_draft,
    reopen_classic_outlook_draft,
)
from xw_office.services.sevdesk.invoice_client import InvoiceSummary

if TYPE_CHECKING:
    from xw_office.repositories.settings_kv import SettingKvRepository
    from xw_office.services.inventory.service import InventoryService
    from xw_office.services.invoice_processing.operation_claims import OperationClaim
    from xw_office.services.invoice_processing.service import InvoiceProcessingService
    from xw_office.services.products.catalog import ProductCatalogService
    from xw_office.services.secrets.service import SecretService
    from xw_office.services.wix.client import WixOrdersClient
    from xw_office.repositories.digital_license_fulfillment import DigitalLicenseFulfillmentRepository

logger = logging.getLogger(__name__)


_COMPLETED_KEY = "digital_licenses.completed"
_HANDLING_TOKENS = ("digital delivery handling",)
_WATERMARK_REVISION = "license-id-side-v2"
_FULFILLMENT_OPERATION = "digital_license_fulfillment"
_OUTLOOK_DRAFT_OPERATION = "digital_license_outlook_draft"
# 100 = draft, 200 = finalized/sent, 1000 = paid.  Finalized invoices must
# remain discoverable because a license case can be deferred or recovered
# after the ordinary invoice flow has already advanced the sevDesk status.
_INVOICE_STATUSES = (100, 200, 300, 750, 1000)


@dataclass(slots=True)
class DigitalLicenseLine:
    sku: str
    name: str
    quantity: int
    print_file_path: str = ""
    missing_print_file: bool = False
    output_path: str = ""
    source_sha256: str = ""
    output_sha256: str = ""
    licensed_to: str = ""
    case_specific_source: bool = False
    source_override: str = ""
    watermark_revision: str = ""
    license_id: str = ""


@dataclass(slots=True)
class DigitalLicenseCase:
    invoice_id: str
    invoice_number: str
    order_reference: str
    customer_name: str
    customer_email: str
    lines: list[DigitalLicenseLine]
    state: str = "PENDING_DECISION"
    invoice_attachment_path: str = ""
    outlook_entry_id: str = ""
    outlook_store_id: str = ""
    blocked_reason: str = ""
    wix_already_fulfilled: bool = False
    legacy_delivery_approved: bool = False
    outlook_draft_uncertain: bool = False
    outlook_display_failed: bool = False


class DigitalLicenseService:
    """Find paid digital orders and prepare licensed PDF mail drafts."""

    def __init__(
        self,
        *,
        invoices: "InvoiceProcessingService",
        wix_orders: "WixOrdersClient",
        catalog: "ProductCatalogService",
        layout: LayoutToolsService,
        secret_service: "SecretService",
        settings_repo: "SettingKvRepository | None" = None,
        inventory: "InventoryService | None" = None,
        fulfillment_repo: "DigitalLicenseFulfillmentRepository | None" = None,
        output_dir: str = DigitalLicensesSection.output_dir,
        approved_legacy_wix_order_ids: Sequence[str] = (),
    ) -> None:
        self._invoices = invoices
        self._wix_orders = wix_orders
        self._catalog = catalog
        self._layout = layout
        self._secrets = secret_service
        self._settings_repo = settings_repo
        self._operation_claims = InvoiceOperationClaimStore(settings_repo)
        self._inventory = inventory
        self._fulfillment_repo = fulfillment_repo
        self._output_dir = output_dir
        self._approved_legacy_wix_order_ids = frozenset(
            order_id.strip().lower() for order_id in approved_legacy_wix_order_ids if order_id.strip()
        )

    def open_count(self, *, limit: int = 30, use_cache: bool = True) -> int:
        """Return a lightweight badge count for open external digital orders.

        The full dialog can run uncached lookups.  Header badges are refreshed
        often and must not trigger a long live Wix scan on every refresh.
        """
        if self._fulfillment_repo is not None:
            try:
                return self._fulfillment_repo.count_open()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Digital license count failed; falling back to discovery: %s", exc)
        return len(self.list_open_cases(limit=limit, use_cache=use_cache))

    def list_open_cases(self, *, limit: int = 100, use_cache: bool = False) -> list[DigitalLicenseCase]:
        if self._fulfillment_repo is not None:
            try:
                rows = self._fulfillment_repo.list_open(limit=limit)
                return self._load_persisted_cases(rows)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Digital license queue read failed; falling back to discovery: %s", exc)
        return self._discover_open_cases(limit=limit, use_cache=use_cache)

    def _discover_open_cases(self, *, limit: int, use_cache: bool) -> list[DigitalLicenseCase]:
        completed = self._load_completed()
        repo_completed: set[str] = set()
        if self._fulfillment_repo is not None:
            try:
                repo_completed = {
                    str(row.invoice_id or "").strip()
                    for row in self._fulfillment_repo.list_by_states(("COMPLETED",), limit=1000)
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning("Digital license completed-state read failed: %s", exc)
        summaries: list[InvoiceSummary] = []
        seen_invoice_ids: set[str] = set()
        for status in _INVOICE_STATUSES:
            for summary in self._invoices.load_invoice_summaries(status=status, limit=limit, offset=0):
                invoice_id = str(summary.id or "").strip()
                if invoice_id and invoice_id in seen_invoice_ids:
                    continue
                if invoice_id:
                    seen_invoice_ids.add(invoice_id)
                summaries.append(summary)
        cases: list[DigitalLicenseCase] = []
        for summary in summaries:
            invoice_id = str(summary.id or "").strip()
            if not invoice_id or invoice_id in completed or invoice_id in repo_completed:
                continue
            ref = str(summary.order_reference or "").strip()
            if not ref:
                continue
            try:
                resolver = getattr(self._wix_orders, "is_reference_manual_licensed_delivery", None)
                if not callable(resolver):
                    resolver = self._wix_orders.is_reference_manual_digital_license
                if not resolver(ref, use_cache=use_cache):
                    continue
                case = self._build_case(summary)
                if self._fulfillment_repo is not None:
                    row = self._fulfillment_repo.upsert_candidate(
                        invoice_id=case.invoice_id,
                        invoice_number=case.invoice_number,
                        order_reference=case.order_reference,
                    )
                    self._hydrate_case(case, row)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Digital license case skipped invoice=%s ref=%s: %s", invoice_id, ref, exc)
                continue
            if case.lines:
                cases.append(case)
        return cases

    def _load_persisted_cases(self, rows: Sequence[object]) -> list[DigitalLicenseCase]:
        completed = self._load_completed()
        cases: list[DigitalLicenseCase] = []
        for row in rows:
            invoice_id = str(getattr(row, "invoice_id", "") or "").strip()
            if not invoice_id or invoice_id in completed:
                continue
            try:
                summary = self._invoices.load_invoice_summary_by_id(invoice_id)
                stored_reference = str(getattr(row, "order_reference", "") or "").strip()
                if stored_reference and not str(summary.order_reference or "").strip():
                    summary = summary.model_copy(update={"order_reference": stored_reference})
                reference = str(summary.order_reference or "").strip()
                resolver = getattr(self._wix_orders, "is_reference_manual_licensed_delivery", None)
                if callable(resolver) and reference and not resolver(reference, use_cache=False):
                    raise RuntimeError("Wix-Bestellung nicht als digitale Lizenzlieferung bestätigt.")
                case = self._build_case(summary)
                self._hydrate_case(case, row)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Open digital license could not be loaded invoice=%s: %s", invoice_id, exc)
                case = DigitalLicenseCase(
                    invoice_id, str(getattr(row, "invoice_number", "") or ""),
                    str(getattr(row, "order_reference", "") or ""), "", "", [],
                    blocked_reason="Bestellung konnte nicht geladen werden. Bitte aktualisieren.",
                )
            if not case.lines and not case.blocked_reason:
                case.blocked_reason = "Keine Notenpositionen gefunden. Bitte Wix-Bestellung prüfen."
            cases.append(case)
        return cases

    @staticmethod
    def _hydrate_case(case: DigitalLicenseCase, row: object) -> None:
        case.state = str(getattr(row, "state", "") or case.state)
        case.invoice_attachment_path = str(getattr(row, "invoice_attachment_path", "") or "")
        case.outlook_entry_id = str(getattr(row, "outlook_entry_id", "") or "")
        case.outlook_store_id = str(getattr(row, "outlook_store_id", "") or "")
        try:
            stored_files = json.loads(str(getattr(row, "licensed_files_json", "") or "[]"))
        except json.JSONDecodeError:
            stored_files = []
        if not isinstance(stored_files, list):
            return
        by_key = {
            f"{str(item.get('sku') or '').strip()}:{str(item.get('title') or '').strip()}".casefold(): item
            for item in stored_files
            if isinstance(item, dict)
        }
        for line in case.lines:
            stored = by_key.get(f"{line.sku}:{line.name}".casefold())
            if stored:
                line.output_path = str(stored.get("path") or "")
                line.source_sha256 = str(stored.get("source_sha256") or "")
                line.output_sha256 = str(stored.get("output_sha256") or "")
                line.licensed_to = str(stored.get("licensed_to") or "")
                line.watermark_revision = str(stored.get("watermark_revision") or "")
                line.license_id = str(stored.get("license_id") or "")
                line.source_override = str(stored.get("source_override") or "")
                if line.source_override:
                    line.print_file_path = DigitalLicenseService._local_path(line.source_override)
                    line.missing_print_file = not bool(line.print_file_path)
                line.output_path = DigitalLicenseService._local_path(line.output_path)

    def reconcile_candidates(self, *, invoice_ids: list[str] | None = None) -> list[DigitalLicenseCase]:
        """Discover and persist manual-license candidates.

        When START supplies invoice IDs, only those exact invoices are loaded.
        """
        wanted = list(dict.fromkeys(str(item).strip() for item in (invoice_ids or []) if str(item).strip()))
        if not wanted:
            return self._discover_open_cases(limit=1000, use_cache=False)
        cases: list[DigitalLicenseCase] = []
        completed = self._load_completed()
        for invoice_id in wanted:
            if invoice_id in completed:
                continue
            row = None
            try:
                if self._fulfillment_repo is not None:
                    row = self._fulfillment_repo.upsert_candidate(
                        invoice_id=invoice_id, invoice_number="", order_reference="",
                    )
                    if row.state == "COMPLETED":
                        continue
                summary = self._invoices.load_invoice_summary_by_id(invoice_id)
                ref = str(summary.order_reference or "").strip()
                if self._fulfillment_repo is not None:
                    row = self._fulfillment_repo.upsert_candidate(
                        invoice_id=invoice_id,
                        invoice_number=str(summary.invoice_number or ""),
                        order_reference=ref,
                    )
                    if row.state == "COMPLETED":
                        continue
                resolver = getattr(self._wix_orders, "is_reference_manual_licensed_delivery", None)
                if not callable(resolver):
                    resolver = self._wix_orders.is_reference_manual_digital_license
                if not ref or not resolver(ref, use_cache=False):
                    raise RuntimeError("Wix-Bestellung nicht als digitale Lizenzlieferung bestätigt.")
                case = self._build_case(summary)
                if row is not None:
                    self._hydrate_case(case, row)
                if not case.lines:
                    case.blocked_reason = "Keine Notenpositionen gefunden. Bitte Wix-Bestellung prüfen."
            except Exception as exc:  # noqa: BLE001
                logger.warning("Digital license candidate could not be loaded invoice=%s: %s", invoice_id, exc)
                case = DigitalLicenseCase(
                    invoice_id, str(getattr(row, "invoice_number", "") or ""),
                    str(getattr(row, "order_reference", "") or ""), "", "", [],
                    blocked_reason="Bestellung konnte nicht geladen werden. Bitte aktualisieren.",
                )
            cases.append(case)
        return cases

    def defer(self, case: DigitalLicenseCase) -> None:
        """Leave a case open without creating an Outlook draft."""
        if self._fulfillment_repo is not None and case.state not in {"DRAFT_READY", "COMPLETING", "COMPLETED"}:
            from datetime import datetime, timezone

            self._fulfillment_repo.transition(
                case.invoice_id,
                "DEFERRED",
                deferred_at=datetime.now(timezone.utc),
                error="",
            )

    def apply_print_path(self, sku: str, path: str) -> None:
        clean_sku = str(sku or "").strip().upper()
        clean_path = str(path or "").strip()
        if not clean_sku or not clean_path:
            return
        self._catalog.set_print_file_path(clean_sku, clean_path)
        if self._inventory is None:
            return
        try:
            self._inventory.update_product_fields(
                {clean_sku: {"print_file_path": clean_path}}
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Persisting print path failed for %s: %s", clean_sku, exc)

    @staticmethod
    def _local_path(value: str) -> str:
        if not value:
            return ""
        try:
            path = resolve_account_path(value)
            return path if Path(path).suffix.casefold() == ".pdf" and Path(path).is_file() else ""
        except (OSError, ValueError):
            return ""

    @staticmethod
    def _portable_path(value: str) -> str:
        return portable_onedrive_path(value) or value if value else ""

    def assign_case_pdf(self, case: DigitalLicenseCase, line: DigitalLicenseLine, path: str) -> None:
        """Keep manual overrides attached to this order, not a shared generic SKU."""
        local = self._local_path(path)
        if not local or Path(local).suffix.casefold() != ".pdf":
            raise ValueError("Die ausgewählte PDF wurde nicht gefunden.")
        if case.state in {"DRAFT_READY", "COMPLETING", "COMPLETED"}:
            raise RuntimeError("Für diesen Fall existiert bereits ein Entwurf.")
        line.source_override = self._portable_path(local)
        line.print_file_path = local
        line.missing_print_file = False
        line.output_path = line.source_sha256 = line.output_sha256 = line.licensed_to = ""
        line.watermark_revision = ""
        self._persist_files(case)

    def _persist_files(self, case: DigitalLicenseCase) -> None:
        if self._fulfillment_repo is not None:
            self._fulfillment_repo.set_files(
                case.invoice_id,
                [
                    {
                        "sku": line.sku,
                        "title": line.name,
                        "path": self._portable_path(line.output_path),
                        "source": self._portable_path(line.print_file_path),
                        "source_override": line.source_override,
                        "source_sha256": line.source_sha256,
                        "output_sha256": line.output_sha256,
                        "licensed_to": line.licensed_to,
                        "watermark_revision": line.watermark_revision,
                        "license_id": line.license_id,
                    }
                    for line in case.lines
                ],
            )

    def _validate_case(self, case: DigitalLicenseCase) -> None:
        if case.blocked_reason:
            raise RuntimeError(case.blocked_reason)
        if not case.customer_name.strip() or not case.customer_email.strip():
            raise RuntimeError("Kundenname oder E-Mail-Adresse fehlt.")
        if not case.lines:
            raise RuntimeError("Keine Notenpositionen vorhanden.")
        meta = self._wix_orders.resolve_order_summary(case.order_reference, use_cache=False)
        if case.legacy_delivery_approved and not self._is_approved_legacy_order(meta):
            raise RuntimeError("Der freigegebene Altfall konnte in Wix nicht bestätigt werden. Bitte aktualisieren.")
        destination_block = self._digital_destination_block(meta)
        if destination_block:
            raise RuntimeError(destination_block)

    def prepare_license_mail(self, case: DigitalLicenseCase) -> list[Path]:
        output_files = self.prepare_license_files(case)
        self.create_outlook_draft(case, output_files)
        return output_files

    @staticmethod
    def _license_id(case: DigitalLicenseCase, line: DigitalLicenseLine) -> str:
        reference = case.order_reference.strip() or case.invoice_id.strip()
        identity = json.dumps((reference, line.sku.strip().casefold(), line.name.strip().casefold()))
        fingerprint = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12].upper()
        return f"XW-{reference}-{fingerprint}"

    def prepare_license_files(self, case: DigitalLicenseCase) -> list[Path]:
        self._validate_case(case)
        if case.state in {"DRAFT_READY", "COMPLETING", "COMPLETED"}:
            raise RuntimeError("Für diesen Fall existiert bereits ein Entwurf oder Abschluss.")
        name = self._license_name(case.customer_name)
        if not name:
            raise RuntimeError("Kundenname fehlt")
        output_files: list[Path] = []
        seen: set[str] = set()
        by_key: dict[str, DigitalLicenseLine] = {}
        for line in case.lines:
            license_id = self._license_id(case, line)
            line_key = f"{line.sku}:{line.name}".casefold()
            if line_key in seen:
                previous = by_key[line_key]
                line.output_path = previous.output_path
                line.source_sha256 = previous.source_sha256
                line.output_sha256 = previous.output_sha256
                line.licensed_to = previous.licensed_to
                line.watermark_revision = previous.watermark_revision
                line.license_id = previous.license_id
                continue
            seen.add(line_key)
            by_key[line_key] = line
            source = self._local_path(line.print_file_path)
            if not source:
                raise RuntimeError(f"Druck-PDF fehlt für {line.sku or line.name}")
            source_hash = self._sha256(Path(source))
            path = self._reuse_or_watermark(source, name, line, license_id)
            if not source_hash or self._sha256(Path(source)) != source_hash:
                raise RuntimeError(f"Quelldatei wurde während der Erstellung geändert: {line.name}")
            line.output_path = str(path)
            line.source_sha256 = source_hash
            line.output_sha256 = self._sha256(path)
            line.licensed_to = name
            line.watermark_revision = _WATERMARK_REVISION
            line.license_id = license_id
            output_files.append(path)
        self._persist_files(case)
        return output_files

    def create_outlook_draft(
        self,
        case: DigitalLicenseCase,
        licensed_files: list[Path] | None = None,
    ) -> dict[str, str]:
        """Create and save one editable Outlook draft after PDF review."""
        self._validate_case(case)
        if case.state in {"DRAFT_READY", "COMPLETING", "COMPLETED"}:
            raise RuntimeError("Ein Outlook-Entwurf existiert bereits.")
        files = list(licensed_files or [])
        if not files:
            files = self.prepare_license_files(case)
        # Only the reviewed, unchanged outputs may be attached.
        expected = {Path(line.output_path) for line in case.lines if line.output_path}
        if set(files) != expected or any(
            not line.output_path
            or line.licensed_to != self._license_name(case.customer_name)
            or line.watermark_revision != _WATERMARK_REVISION
            or line.license_id != self._license_id(case, line)
            or not line.output_sha256
            or self._sha256(Path(line.output_path)) != line.output_sha256
            or self._sha256(Path(line.print_file_path)) != line.source_sha256
            for line in case.lines
        ):
            raise RuntimeError("Die Lizenz-PDFs haben sich geändert. Bitte erneut vorbereiten und prüfen.")
        invoice_path = self._prepare_invoice_attachment(case)
        if not invoice_path.is_file():
            raise RuntimeError("Rechnungs-PDF fehlt.")
        if self._fulfillment_repo is not None:
            row = self._fulfillment_repo.get(case.invoice_id)
            if row is None or row.state in {"DRAFT_READY", "COMPLETING", "COMPLETED"}:
                raise RuntimeError("Fall wurde bereits bearbeitet. Bitte aktualisieren.")
        claim = self._operation_claims.acquire(case.invoice_id, _OUTLOOK_DRAFT_OPERATION)
        if not claim.acquired:
            case.outlook_draft_uncertain = claim.state == "unknown"
            raise RuntimeError("Entwurf bereits erstellt oder Ergebnis unklar. Bitte Outlook und Fallstatus prüfen.")
        try:
            result = self._open_outlook_draft(case, [invoice_path, *files])
            case.invoice_attachment_path = str(invoice_path)
            self._record_outlook_draft(case, result)
        except OutlookDraftUncertainError as exc:
            self._operation_claims.finish(claim, "unknown", error=str(exc))
            case.outlook_draft_uncertain = True
            raise RuntimeError("Outlook-Ergebnis unklar. Bitte Outlook-Entwurf prüfen.") from exc
        except Exception as exc:
            # A saved ID proves the external action already happened, even if
            # the DB update failed. Never create a second draft in that case.
            case.outlook_draft_uncertain = bool(case.outlook_entry_id)
            self._operation_claims.finish(claim, "unknown" if case.outlook_draft_uncertain else "failed", error=str(exc))
            raise
        self._operation_claims.finish(claim, "succeeded")
        self._display_saved_outlook_draft(case, result)
        return result

    def _record_outlook_draft(self, case: DigitalLicenseCase, result: Mapping[str, str]) -> None:
        if not result.get("entry_id"):
            raise OutlookDraftUncertainError("Outlook-Entwurf konnte nicht eindeutig gespeichert werden.")
        case.outlook_entry_id = result["entry_id"]
        case.outlook_store_id = result.get("store_id", "")
        if self._fulfillment_repo is not None:
            from datetime import datetime, timezone

            self._fulfillment_repo.transition(
                case.invoice_id,
                "DRAFT_READY",
                outlook_entry_id=case.outlook_entry_id,
                outlook_store_id=case.outlook_store_id,
                draft_created_at=datetime.now(timezone.utc),
                invoice_attachment_path=case.invoice_attachment_path,
                error="",
            )
        case.state = "DRAFT_READY"

    def _display_saved_outlook_draft(self, case: DigitalLicenseCase, result: dict[str, str]) -> None:
        try:
            reopen_classic_outlook_draft(entry_id=case.outlook_entry_id, store_id=case.outlook_store_id)
        except OutlookComposeError as exc:
            logger.warning("Saved Outlook draft could not be displayed for invoice %s: %s", case.invoice_id, exc)
            case.outlook_display_failed = True
            result["display_error"] = str(exc)

    def reconcile_outlook_draft(self, case: DigitalLicenseCase) -> dict[str, str]:
        """After operator confirmation, recover a saved draft or unblock a verified retry."""
        self._validate_case(case)
        claim = self._operation_claims.get(case.invoice_id, _OUTLOOK_DRAFT_OPERATION)
        if claim is None or claim.state not in {"unknown", "succeeded"} or case.state in {"DRAFT_READY", "COMPLETING", "COMPLETED"}:
            raise RuntimeError("Der Status des Outlook-Entwurfs hat sich geändert. Bitte aktualisieren.")
        sender = str(self._secrets.get_secret("OUTLOOK_SENDER_EMAIL") or "").strip()
        if not sender or not case.order_reference:
            raise RuntimeError("Für den Outlook-Abgleich fehlen Absender oder Bestellreferenz.")
        licensed_files = [Path(line.output_path).name for line in case.lines if line.output_path]
        result = find_classic_outlook_delivery(
            subject=self._mail_subject(case), sender_smtp=sender, licensed_files=licensed_files,
        )
        status = result.get("delivery_status")
        if status == "sent_or_outbox":
            raise RuntimeError("Die Bestellmail liegt in Gesendet oder im Postausgang. Bitte in Outlook prüfen.")
        if status == "different_attachments" or (status == "draft" and len(licensed_files) != len(case.lines)):
            raise RuntimeError("Ein Outlook-Entwurf wurde gefunden. Bitte Rechnung und Lizenz-PDFs direkt in Outlook prüfen.")
        if status not in {"draft", "missing"}:
            raise RuntimeError("Der Bestellbetreff konnte in Outlook nicht eindeutig abgeglichen werden.")
        if status == "draft" and not result.get("entry_id"):
            raise RuntimeError("Outlook hat keine eindeutige Entwurf-ID geliefert.")
        if claim.state == "unknown":
            self._operation_claims.reconcile_open(
                case.invoice_id, _OUTLOOK_DRAFT_OPERATION, claim.operation_id,
                "succeeded" if status == "draft" else "failed", reconciled_by="XW-Office",
                evidence="Bestellbetreff in Outlook-Entwürfen, Postausgang und Gesendet des Absenderkontos geprüft.",
            )
        elif status == "missing":
            raise RuntimeError("Ein Entwurf wurde bereits gespeichert. Bitte den Outlook-Ordner manuell prüfen.")
        if status == "draft":
            self._record_outlook_draft(case, result)
            self._display_saved_outlook_draft(case, result)
        case.outlook_draft_uncertain = False
        return result

    def reopen_outlook_draft(self, case: DigitalLicenseCase) -> None:
        """Reopen a previously saved draft without creating a duplicate."""
        self._validate_case(case)
        entry_id = str(case.outlook_entry_id or "").strip()
        if not entry_id:
            raise RuntimeError("Keine Outlook-Entwurf-ID gespeichert")
        reopen_classic_outlook_draft(entry_id=entry_id, store_id=case.outlook_store_id)
        case.outlook_display_failed = False

    def _prepare_invoice_attachment(self, case: DigitalLicenseCase) -> Path:
        directory = Path(resolve_account_path(self._output_dir)) / ".xw-office-invoices" / str(case.invoice_id)
        path = self._invoices.export_final_invoice_pdf(case.invoice_id, directory)
        case.invoice_attachment_path = str(path)
        return path

    def _reuse_or_watermark(
        self,
        source: str,
        license_name: str,
        line: DigitalLicenseLine,
        license_id: str,
    ) -> Path:
        source_path = Path(source).resolve(strict=False)
        fingerprint = self._sha256(source_path)
        existing = Path(str(line.output_path or "").strip())
        if (
            existing.is_file()
            and fingerprint
            and line.source_sha256
            and line.source_sha256 == fingerprint
            and line.licensed_to == license_name
            and line.watermark_revision == _WATERMARK_REVISION
            and line.license_id == license_id
            and line.output_sha256
            and line.output_sha256 == self._sha256(existing)
            and existing.resolve() != source_path
        ):
            return existing
        return self._layout.watermark_side_a4_pdf(
            source_path,
            output_dir=self._output_dir,
            user_name=license_name,
            license_id=license_id,
        )

    @staticmethod
    def _sha256(path: Path) -> str:
        if not path.is_file():
            return ""
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def mark_done(self, case: DigitalLicenseCase) -> None:
        # The operator has already confirmed sending the mail. Persist that
        # fact separately from the Wix call so a failed completion never
        # leads the operator back to the mail-sending step.
        if case.state == "COMPLETED":
            return
        if case.state not in {"DRAFT_READY", "COMPLETING"} or case.blocked_reason:
            raise RuntimeError("Versandabschluss ist erst nach einem geprüften Outlook-Entwurf möglich.")
        ref = str(case.order_reference or "").strip()
        if not ref:
            raise RuntimeError("Wix-Bestellreferenz fehlt.")
        if self._fulfillment_repo is not None:
            self._fulfillment_repo.transition(case.invoice_id, "COMPLETING", error="")
        case.state = "COMPLETING"
        if ref:
            claim = self._operation_claims.acquire(case.invoice_id, _FULFILLMENT_OPERATION)
            if not claim.acquired and claim.state == "unknown":
                claim = self._reconcile_confirmed_fulfillment(case, claim.operation_id)
            if not claim.acquired and claim.state != "succeeded":
                raise RuntimeError(
                    "Wix-Fulfillment ist bereits in Bearbeitung oder sein Ergebnis ist unklar. "
                    "Bitte den Wix-Status pruefen, bevor erneut abgeschlossen wird."
                )
            if claim.acquired:
                dispatched = False
                try:
                    status = str(
                        getattr(self._wix_orders, "fulfillment_status", lambda _ref: "")(ref)
                        or ""
                    ).upper()
                    if status != "FULFILLED":
                        items = self._wix_orders.get_fulfillable_items(ref)
                        normalized = self._normalize_fulfillment_items(items)
                        if not normalized:
                            raise RuntimeError("Wix meldet keine erfüllbaren Positionen und keinen bestätigten Abschluss. Bitte Wix prüfen.")
                        if normalized:
                            dispatched = True
                            created = self._wix_orders.create_fulfillment(
                                ref, normalized, notify_customer=False
                            )
                            if not created:
                                raise RuntimeError(
                                    f"Wix-Fulfillment konnte nicht bestaetigt werden fuer {ref}"
                                )
                except Exception as exc:
                    if dispatched:
                        try:
                            status = str(
                                getattr(self._wix_orders, "fulfillment_status", lambda _ref: "")(
                                    ref
                                )
                                or ""
                            ).upper()
                        except Exception as readback_error:
                            status = ""
                            logger.warning(
                                "Digital license fulfillment readback failed for %s: %s",
                                ref,
                                readback_error,
                            )
                        if status == "FULFILLED":
                            self._operation_claims.finish(claim, "succeeded")
                        else:
                            self._operation_claims.finish(
                                claim,
                                "unknown",
                                error=f"{exc}; readback status={status or 'unavailable'}",
                            )
                            raise RuntimeError(
                                "Wix-Fulfillment wurde angestossen, aber nicht bestaetigt. "
                                "Bitte Wix manuell pruefen; automatische Wiederholung ist gesperrt."
                            ) from exc
                    else:
                        self._operation_claims.finish(claim, "failed", error=str(exc))
                        raise
                else:
                    self._operation_claims.finish(claim, "succeeded")
        if self._fulfillment_repo is not None:
            from datetime import datetime, timezone

            self._fulfillment_repo.mark_completed(case.invoice_id, wix_fulfilled_at=datetime.now(timezone.utc))
        completed = self._load_completed()
        completed[str(case.invoice_id)] = {
            "invoice_number": case.invoice_number,
            "order_reference": case.order_reference,
            "customer_name": case.customer_name,
        }
        self._save_completed(completed)
        case.state = "COMPLETED"

    def _reconcile_confirmed_fulfillment(self, case: DigitalLicenseCase, operation_id: str) -> OperationClaim:
        # A previous response may have been lost. Only a fresh, positive Wix
        # readback clears the claim. This path never repeats the external write.
        status = self._wix_orders.fulfillment_status(case.order_reference).strip().upper()
        if status != "FULFILLED":
            raise RuntimeError(
                "Das Ergebnis ist unklar. Sobald Wix den Abschluss bestätigt, kann der Status erneut geprüft werden."
            )
        try:
            return self._operation_claims.reconcile_unknown(
                case.invoice_id, _FULFILLMENT_OPERATION, operation_id, "succeeded",
                reconciled_by="Wix-Statusabgleich", evidence="Wix-Bestellstatus: FULFILLED",
            )
        except ValueError:
            current = self._operation_claims.get(case.invoice_id, _FULFILLMENT_OPERATION)
            if current is None or current.operation_id != operation_id or current.state != "succeeded":
                raise
            return current

    def _build_case(self, summary: InvoiceSummary) -> DigitalLicenseCase:
        ref = str(summary.order_reference or "").strip()
        meta = self._wix_orders.resolve_order_summary(ref) if ref else {}
        customer_name = (
            str(meta.get("wix_customer_name") or "").strip()
            or self._combined_license_name(
                str(meta.get("wix_customer_company") or ""),
                str(meta.get("wix_customer_person_name") or ""),
            )
            or str(summary.contact_name or "").strip()
        )
        customer_email = str(meta.get("wix_customer_email") or "").strip()
        lines: list[DigitalLicenseLine] = []
        for item in self._wix_orders.fetch_order_line_items(ref):
            name = str(item.name or "").strip()
            sku = str(item.sku or "").strip().upper()
            if self._is_handling_line(sku, name):
                continue
            qty = max(1, int(item.qty or 1))
            generic = sku == "XW-010" or item.is_unreleased or not sku
            titles = item.custom_piece_titles
            # Legacy custom fields can contain several pieces. Do not guess
            # an individual title when the requested count is ambiguous.
            if generic and titles and len(titles) == qty:
                requested = [(title, 1, True) for title in titles]
            else:
                requested = [(name or sku, qty, bool(item.is_paylink_custom and sku == "XW-010"))]
            for title, quantity, exact_title in requested:
                path = ""
                product = None
                title_override = False
                if sku == "XW-010" and exact_title:
                    config = self._catalog.resolve_print_config(sku, title=title)
                    path = str(config.get("path") or "")
                elif not generic:
                    # Hydrate the SKU before reading its print configuration, including Hub assets.
                    product = self._catalog.resolve_sku(sku)
                    config = self._catalog.resolve_print_config(sku, title=title)
                    if not config and product is not None and product.sku != sku:
                        config = self._catalog.resolve_print_config(product.sku, title=title)
                    title_override = bool(config.get("resolved_title"))
                    path = str(config.get("path") or "")
                    if not path and not title_override and product is not None:
                        path = product.print_file_path
                if not generic and product is None:
                    generic = True
                local_path = self._local_path(path)
                lines.append(
                    DigitalLicenseLine(
                        sku=sku,
                        name=title,
                        quantity=quantity,
                        print_file_path=local_path,
                        missing_print_file=not bool(local_path),
                        case_specific_source=generic or title_override,
                    )
                )
        blocked_reason = ""
        payment = str(meta.get("wix_payment_status") or "").upper()
        if summary.status_code not in {200, 300, 750, 1000}:
            blocked_reason = "Rechnung noch nicht finalisiert. Bitte START ausführen."
        elif summary.status_code != 1000 and payment not in {"PAID", "APPROVED"}:
            blocked_reason = "Zahlung nicht eindeutig bestätigt. Bitte Bestellstatus prüfen und aktualisieren."
        else:
            blocked_reason = self._digital_destination_block(meta)
        invoice_id = str(summary.id or "").strip()
        draft_claim = self._operation_claims.get(invoice_id, _OUTLOOK_DRAFT_OPERATION) if invoice_id else None
        return DigitalLicenseCase(
            invoice_id=invoice_id,
            invoice_number=str(summary.invoice_number or "").strip(),
            order_reference=ref,
            customer_name=customer_name,
            customer_email=customer_email,
            lines=lines,
            blocked_reason=blocked_reason,
            wix_already_fulfilled=str(meta.get("wix_fulfillment_status") or "").upper() == "FULFILLED",
            legacy_delivery_approved=not blocked_reason and self._is_approved_legacy_order(meta),
            outlook_draft_uncertain=bool(draft_claim and draft_claim.state in {"unknown", "succeeded"}),
        )

    def _is_approved_legacy_order(self, meta: Mapping[str, str]) -> bool:
        return meta.get("wix_order_id", "").strip().lower() in self._approved_legacy_wix_order_ids

    def _digital_destination_block(self, meta: Mapping[str, str]) -> str:
        approved_legacy_order = self._is_approved_legacy_order(meta)
        if approved_legacy_order and (
            meta.get("wix_order_status", "").strip().upper() != "APPROVED"
            or meta.get("wix_payment_status", "").strip().upper() != "PAID"
        ):
            return "Wix muss den Altfall als genehmigt und bezahlt bestätigen. Bitte Bestellstatus prüfen."
        countries = {meta.get(key, "").strip().upper() for key in (
            "wix_shipping_country_code", "wix_billing_country_code",
        )} - {""}
        if not countries or any(not re.fullmatch(r"[A-Z]{2}", code) for code in countries):
            return "Für die digitale Zustellung fehlt ein gültiges Adressland. Bitte Wix-Bestellung prüfen."
        if approved_legacy_order:
            return ""
        try:
            printed_countries = self._wix_orders.sheet_music_print_countries()
        except (OSError, ValueError, httpx.HTTPError) as exc:
            logger.warning("Wix shipping destinations unavailable: %s", exc)
            return "Wix-Versandländer konnten nicht geprüft werden. Bitte aktualisieren."
        blocked_countries = countries & printed_countries
        if blocked_countries:
            codes = ", ".join(sorted(blocked_countries))
            return f"In Wix ist Druckversand aktiviert ({codes}). Bitte Bestellung manuell klären."
        return ""

    @staticmethod
    def _is_handling_line(sku: str, name: str) -> bool:
        return sku.strip().upper() == "XW-033" or name.strip().casefold() in _HANDLING_TOKENS and sku.strip().upper() != "XW-010"

    @staticmethod
    def _license_name(value: str) -> str:
        parts = [part for part in str(value or "").replace("\n", " ").split() if part]
        return " ".join(parts)

    @staticmethod
    def _combined_license_name(company: str, person_name: str) -> str:
        company = " ".join(str(company or "").split())
        person_name = " ".join(str(person_name or "").split())
        if company and person_name and company.casefold() != person_name.casefold():
            return f"{company} / {person_name}"
        return company or person_name

    @staticmethod
    def _mail_first_name(customer_name: str) -> str:
        # Licences are labelled "Company / Firstname Lastname".  The greeting
        # addresses the named person, not the company prefix.
        person_name = str(customer_name or "").rsplit("/", maxsplit=1)[-1].strip()
        return person_name.split(" ")[0] if person_name else "there"

    @staticmethod
    def _normalize_fulfillment_items(raw_items: list[dict[str, object]]) -> list[dict[str, object]]:
        normalized: list[dict[str, object]] = []
        for raw in raw_items:
            item_id = str(raw.get("id") or raw.get("lineItemId") or "").strip()
            if not item_id:
                line_item_raw = raw.get("lineItem")
                line_item = (
                    cast(dict[str, object], line_item_raw)
                    if isinstance(line_item_raw, dict)
                    else {}
                )
                item_id = str(line_item.get("id") or line_item.get("lineItemId") or "").strip()
            if not item_id:
                continue
            quantity_raw = raw.get("quantity") or raw.get("fulfillableQuantity") or 1
            try:
                quantity = max(1, int(float(str(quantity_raw))))
            except (TypeError, ValueError):
                quantity = 1
            normalized.append({"id": item_id, "quantity": quantity})
        return normalized

    def _open_outlook_draft(self, case: DigitalLicenseCase, attachments: list[Path]) -> dict[str, str]:
        sender = str(self._secrets.get_secret("OUTLOOK_SENDER_EMAIL") or "").strip()
        if not sender:
            raise RuntimeError("OUTLOOK_SENDER_EMAIL fehlt")
        if not case.customer_email:
            raise RuntimeError("Kunden-E-Mail fehlt")
        return open_classic_outlook_draft(
            to_email=case.customer_email,
            subject=self._mail_subject(case),
            sender_smtp=sender,
            body=self._mail_body(case),
            html_body=self._mail_html_body(case),
            save_only=True,
            attachments=[str(path) for path in attachments],
        )

    @staticmethod
    def _mail_subject(case: DigitalLicenseCase) -> str:
        ref = str(case.order_reference or "").strip()
        return f"Your licensed sheet music PDFs for order {ref}" if ref else "Your licensed sheet music PDFs"

    @staticmethod
    def _mail_body(case: DigitalLicenseCase) -> str:
        first_name = DigitalLicenseService._mail_first_name(case.customer_name)
        product_lines = "\n".join(f"- {line.name}" for line in case.lines)
        return (
            f"Dear {first_name},\n\n"
            "Thank you for your order. Please find your personally licensed sheet music PDF file(s) and invoice attached.\n\n"
            "This license is issued for your personal use only. Please do not share, resell, upload, or redistribute "
            "the attached file(s).\n\n"
            f"Included:\n{product_lines}\n\n"
            "Best regards,\n"
            "Bernhard\n"
            "XeisWorks"
        )

    @staticmethod
    def _mail_html_body(case: DigitalLicenseCase) -> str:
        first_name = html.escape(DigitalLicenseService._mail_first_name(case.customer_name))
        product_lines = "".join(f"<li>{html.escape(line.name)}</li>" for line in case.lines)
        return (
            '<html><body style="font-family:Calibri,Arial,sans-serif;font-size:11pt;color:#1f1f1f;">'
            f"<p>Dear {first_name},</p>"
            "<p>Thank you for your order. Please find your personally licensed sheet music PDF file(s) "
            "and invoice attached.</p>"
            "<p>This license is issued for your personal use only. Please do not share, resell, upload, "
            "or redistribute the attached file(s).</p>"
            f"<p>Included:</p><ul>{product_lines}</ul>"
            "<p>Best regards,</p>"
            '<div style="font-family:Calibri,Arial,sans-serif;font-size:8.5pt;color:#555555;line-height:1.25;">'
            "Bernhard<br>"
            "<strong>XeisWorks</strong><br>"
            "Musikverlag Mag. Bernhard Holl<br>"
            "office@xeisworks.at<br>"
            "www.xeisworks.at<br>"
            "+43 3611 93012"
            "</div></body></html>"
        )

    def _load_completed(self) -> dict[str, dict[str, object]]:
        if self._settings_repo is None:
            return {}
        raw = self._settings_repo.get_value_json(_COMPLETED_KEY)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def _save_completed(self, data: dict[str, dict[str, object]]) -> None:
        if self._settings_repo is None:
            return
        self._settings_repo.set_value_json(_COMPLETED_KEY, json.dumps(data, ensure_ascii=False, sort_keys=True))
