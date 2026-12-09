"""Persistent Product Hub conflict wizard API."""

from __future__ import annotations

import datetime
import uuid
from dataclasses import replace

import httpx
from collections.abc import Callable, Mapping, Sequence
from collections import Counter
from html import escape
from html.parser import HTMLParser

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError

from xw_office.models.product_hub import ChannelMapping
from xw_office.repositories.product_hub_conflicts import ConflictOptimisticLockError
from xw_office.services.product_hub.conflicts.advisor import (
    ConflictAdvice,
    ConflictAdviceError,
    ConflictAdviceService,
    find_wix_mapping_candidates,
)
from xw_office.services.product_hub.conflicts.service import (
    ConflictWizardService,
    StaleConflictError,
    UnsupportedConflictAction,
)
from xw_office.services.product_hub.wix_snapshot import WixSnapshotService, _catalog_sku_entries
from xw_office.services.wix.client import WixProductsClient
from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.product_details_client import WixProductDetailsClient
from xw_office.web.schemas.conflicts import (
    ConflictActionOut,
    ConflictAdviceOut,
    ConflictMappingCandidateOut,
    ConflictMappingComparisonOut,
    ConflictCaseDetailOut,
    ConflictCaseOut,
    ConflictCreateWixProductOut,
    ConflictDecisionRequest,
    ConflictFieldOut,
    ConflictMappingRequest,
    ConflictMappingOwnerOut,
    ConflictMappingOwnerRequest,
    ConflictMappingTransferRequest,
    ConflictWixVariantSkuRequest,
    ConflictWixVariantSkuUpdateOut,
    ConflictObservationOut,
    ConflictPageOut,
    ConflictPreviewRequest,
    ConflictScanOut,
    ConflictSnoozeRequest,
    ConflictSummaryOut,
    VersionedRequest,
    WixOnlyDispositionOut,
    WixOnlyDispositionRequest,
    WixOnlyBatchImportRequest,
    WixOnlyBatchImportItem,
    WixOnlyImportOut,
    WixOnlyImportRequest,
    WixOnlyLinkRequest,
    WixOnlyProductOut,
    WixOnlyReconciliationOut,
    WixOnlyVariantOut,
    WixSnapshotScanOut,
)


def _compact_description(value: object, limit: int = 260) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _fallback_advice(snapshot: dict[str, object]) -> ConflictAdvice:
    """Keep deterministic conflict handling available when optional AI advice is down."""
    conflict = _as_mapping(snapshot.get("conflict")) or {}
    lookup = _as_mapping(snapshot.get("mapping_lookup")) or {}
    candidates = lookup.get("candidates")
    has_candidates = isinstance(candidates, list) and bool(candidates)
    is_mapping = conflict.get("type") == "WRONG_PRODUCT_MAPPING"
    if snapshot.get("sevdesk_projection"):
        recommendation = "Aktuellen Wix-Stand und sevDesk-Artikel vergleichen; nur die geprüfte Artikelkorrektur ausführen."
        explanation = "sevDesk ist ausschließlich Ziel der Artikelstammdaten, nicht Katalogquelle."
    elif is_mapping and has_candidates:
        recommendation = "Prüfe den Wix-Vorschlag und bestätige nur die passende SKU bzw. Variante."
        explanation = "Die Wix-Suche hat passende Kandidaten anhand von SKU und Produktdaten gefunden."
    elif is_mapping:
        recommendation = "Wix erneut prüfen oder einen Entwurf anlegen, nachdem die SKU im Hub geprüft wurde."
        explanation = "Für die gespeicherte Wix-Verknüpfung liegt kein sicherer Ersatzkandidat vor."
    else:
        recommendation = "Wähle den fachlich richtigen Wert und prüfe anschließend die Vorschau."
        explanation = "Die Werte unterscheiden sich zwischen Product Hub und dem verbundenen Kanal."
    return ConflictAdvice(
        title="Deterministische Konflikthilfe",
        explanation=explanation,
        likely_causes=["Verknüpfung oder Quelldaten wurden außerhalb des Product Hub geändert."],
        recommendation=recommendation,
        next_steps=["Vorschlag und SKU prüfen", "Änderung erst nach der Vorschau ausführen"],
        confidence="medium" if has_candidates else "low",
        warnings=["KI-Einschätzung ist momentan nicht verfügbar; es wurde keine automatische Entscheidung getroffen."],
        evidence=[f"Konflikttyp: {conflict.get('type') or 'unbekannt'}"],
    )


def _as_mapping(value: object) -> Mapping[str, object] | None:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        return None
    return value


def _wix_variant(raw: Mapping[str, object], variant_id: str) -> Mapping[str, object] | None:
    """Return one raw Wix variant, accepting the V1 nested variant layout."""
    expected_id = canonical_wix_id(variant_id).casefold()
    variants = raw.get("variants")
    if not isinstance(variants, list):
        return None
    for raw_item in variants:
        item = _as_mapping(raw_item)
        if item is None:
            continue
        nested = _as_mapping(item.get("variant")) or {}
        actual_id = canonical_wix_id(item.get("id") or nested.get("id")).casefold()
        if actual_id == expected_id:
            return item
    return None


def _wix_variant_sku(item: Mapping[str, object]) -> str:
    nested = _as_mapping(item.get("variant")) or {}
    return str(item.get("sku") or nested.get("sku") or "").strip()


def _wix_variant_choices(item: Mapping[str, object]) -> dict[str, str]:
    nested = _as_mapping(item.get("variant")) or {}
    raw_choices = _as_mapping(item.get("choices"))
    if raw_choices is None:
        raw_choices = _as_mapping(nested.get("choices"))
    if raw_choices is None:
        return {}
    return {
        str(key).strip(): str(value).strip()
        for key, value in raw_choices.items()
        if str(key).strip() and str(value).strip()
    }


def _wix_variant_matches(raw: Mapping[str, object], variant_id: str, sku: str) -> bool:
    """Verify that a selected Wix variant belongs to this parent and owns this SKU."""
    item = _wix_variant(raw, variant_id)
    return item is not None and _wix_variant_sku(item).casefold() == str(sku or "").strip().casefold()


class _WixDescriptionHTMLSanitizer(HTMLParser):
    """Keep a small, safe subset of Wix formatting for the conflict comparison."""

    _ALLOWED_TAGS = {"p", "strong", "b", "em", "i", "ul", "ol", "li", "br"}
    _VOID_TAGS = {"br"}
    _BLOCKED_TAGS = {"script", "style", "iframe", "object"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.open_tags: list[str] = []
        self.blocked_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        tag = tag.casefold()
        if tag in self._BLOCKED_TAGS:
            self.blocked_depth += 1
            return
        if self.blocked_depth:
            return
        if tag not in self._ALLOWED_TAGS:
            return
        self.parts.append(f"<{tag}>")
        if tag not in self._VOID_TAGS:
            self.open_tags.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() in self._BLOCKED_TAGS:
            return
        self.handle_starttag(tag, attrs)
        if tag.casefold() not in self._VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in self._BLOCKED_TAGS and self.blocked_depth:
            self.blocked_depth -= 1
            return
        if self.blocked_depth:
            return
        if tag not in self.open_tags:
            return
        while self.open_tags:
            closing_tag = self.open_tags.pop()
            self.parts.append(f"</{closing_tag}>")
            if closing_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self.blocked_depth:
            self.parts.append(escape(data))

    def rendered(self) -> str:
        while self.open_tags:
            self.parts.append(f"</{self.open_tags.pop()}>")
        return "".join(self.parts).strip()


def _sanitize_wix_description(value: object) -> str:
    parser = _WixDescriptionHTMLSanitizer()
    parser.feed(str(value or "")[:4000])
    parser.close()
    return parser.rendered()


def _wix_description(raw: object) -> str:
    raw_mapping = _as_mapping(raw)
    if raw_mapping is None:
        return ""
    return _sanitize_wix_description(
        raw_mapping.get("description") or raw_mapping.get("plainDescription")
    )


def _wix_product_type(raw: object) -> str:
    raw_mapping = _as_mapping(raw)
    if raw_mapping is None:
        return ""
    product_type = str(raw_mapping.get("productType") or "").strip().casefold()
    physical = _as_mapping(raw_mapping.get("physicalProperties")) or {}
    if (
        product_type == "digital"
        or physical.get("shippable") is False
        or raw_mapping.get("digitalFile")
    ):
        return "digital"
    return "physisch" if product_type or physical else ""


def _catalog_value(row: object, key: str) -> object:
    mapping = _as_mapping(row)
    return mapping.get(key) if mapping is not None else getattr(row, key, None)


def _catalog_reconciliation_row(
    rows: Sequence[object], *, external_id: str, variant_external_id: str | None, sku: str
) -> tuple[str, str] | None:
    """Verify an action target against the current catalog index, not client data."""
    parent_id = canonical_wix_id(external_id)
    variant_id = canonical_wix_id(variant_external_id)
    for row in rows:
        if canonical_wix_id(_catalog_value(row, "id")) != parent_id:
            continue
        if variant_id:
            variants = _catalog_value(row, "variants")
            if not isinstance(variants, (list, tuple)):
                return None
            for variant in variants:
                if canonical_wix_id(_catalog_value(variant, "id")) == variant_id:
                    actual_sku = str(_catalog_value(variant, "sku") or "").strip()
                    if actual_sku.casefold() == sku.strip().casefold():
                        return str(_catalog_value(row, "name") or "").strip(), str(_catalog_value(variant, "name") or "").strip()
            return None
        actual_sku = str(_catalog_value(row, "sku") or "").strip()
        if actual_sku.casefold() == sku.strip().casefold():
            return str(_catalog_value(row, "name") or "").strip(), ""
    return None


def build_conflicts_router(
    get_service: Callable[[], ConflictWizardService],
    get_wix_snapshot_service: Callable[[], WixSnapshotService],
    require_scan_enabled: Callable[[], None],
    require_edit_enabled: Callable[[], None],
    channel_apply_enabled: Callable[[], bool],
    get_advice_service: Callable[[], ConflictAdviceService],
    get_wix_catalog_client: Callable[[], WixProductsClient] | None = None,
    get_wix_details_client: Callable[[], WixProductDetailsClient] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/conflicts", tags=["product-hub-conflicts"])

    @router.get("/summary", response_model=ConflictSummaryOut)
    def summary(service: ConflictWizardService = Depends(get_service)) -> dict[str, int]:
        return service.repository.summary()

    @router.get("", response_model=ConflictPageOut)
    def list_cases(
        status_filter: str | None = Query(None, alias="status"),
        severity: str | None = None,
        channel: str | None = None,
        conflict_type: str | None = None,
        product_id: uuid.UUID | None = None,
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictPageOut:
        rows, total = service.repository.list_cases(
            status=status_filter,
            severity=severity,
            channel=channel,
            conflict_type=conflict_type,
            product_id=product_id,
            limit=limit,
            offset=offset,
        )
        return ConflictPageOut(
            items=[ConflictCaseOut.model_validate(row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    @router.get("/reconciliation/wix-only", response_model=WixOnlyReconciliationOut)
    def wix_only_reconciliation(
        include_deferred: bool = False,
        service: ConflictWizardService = Depends(get_service),
    ) -> WixOnlyReconciliationOut:
        """List Wix products/variants without a Hub mapping and exact Hub candidates."""
        if get_wix_catalog_client is None:
            raise HTTPException(status_code=503, detail="Wix-Katalog ist nicht konfiguriert")
        try:
            rows = get_wix_catalog_client().list_products(include_hidden=True, strict=True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=503, detail="Wix-Katalog konnte nicht vollständig geladen werden.") from exc
        products, mappings = service.wix_reconciliation_context()
        dispositions = {
            (row.external_id.casefold(), row.variant_external_id.casefold()): row
            for row in service.wix_reconciliation_dispositions()
        }
        now = datetime.datetime.now(datetime.UTC)

        def as_utc(value: datetime.datetime) -> datetime.datetime:
            return value if value.tzinfo is not None else value.replace(tzinfo=datetime.UTC)

        deferred_count = sum(
            1
            for row in dispositions.values()
            if row.disposition == "deferred"
            and row.deferred_until is not None
            and as_utc(row.deferred_until) > now
        )
        ignored_count = sum(1 for row in dispositions.values() if row.disposition == "ignored")

        def is_hidden(parent_id: str, variant_id: str = "") -> bool:
            disposition = dispositions.get((parent_id.casefold(), variant_id.casefold()))
            return bool(
                disposition
                and (
                    disposition.disposition == "ignored"
                    or (
                        disposition.disposition == "deferred"
                        and disposition.deferred_until is not None
                        and as_utc(disposition.deferred_until) > now
                    )
                )
            )

        def disposition_for(
            parent_id: str, variant_id: str = ""
        ) -> tuple[str, datetime.datetime | None]:
            disposition = dispositions.get((parent_id.casefold(), variant_id.casefold()))
            if (
                disposition is not None
                and disposition.disposition == "deferred"
                and (
                    disposition.deferred_until is None
                    or as_utc(disposition.deferred_until) <= now
                )
            ):
                return "active", None
            return (
                (disposition.disposition, disposition.deferred_until)
                if disposition is not None
                else ("active", None)
            )
        products_by_sku = {product.sku.casefold(): product for product in products if product.sku}
        parent_maps: dict[str, list[ChannelMapping]] = {}
        for mapping in mappings:
            if mapping.entity_type == "product" and canonical_wix_id(mapping.external_id):
                parent_maps.setdefault(canonical_wix_id(mapping.external_id).casefold(), []).append(mapping)
        mapped_parents = set(parent_maps)
        mapped_variants = {
            (canonical_wix_id(row.external_parent_id).casefold(), canonical_wix_id(row.external_id).casefold())
            for row in mappings
            if row.entity_type == "variant" and canonical_wix_id(row.external_id)
        }
        sku_counts = Counter(entry["sku"].casefold() for row in rows for entry in _catalog_sku_entries(row))
        occupied_skus = service.wix_import_occupied_skus(list(sku_counts))
        mapped_variant_parents = {parent for parent, _ in mapped_variants}
        items: list[WixOnlyProductOut] = []
        total_variants = 0
        for row in rows:
            external_id = canonical_wix_id(_catalog_value(row, "id"))
            if not external_id:
                continue
            raw_variants_value = _catalog_value(row, "variants")
            raw_variants = (
                raw_variants_value if isinstance(raw_variants_value, (list, tuple)) else []
            )
            # Catalog V1's list response may expose the first variant SKU as
            # ``product.sku``.  A parent with options is therefore never offered
            # for automatic parent mapping/import; its concrete variants are.
            sku = "" if len(raw_variants) > 1 else str(_catalog_value(row, "sku") or "").strip()
            suggested = products_by_sku.get(sku.casefold()) if sku else None
            variants: list[WixOnlyVariantOut] = []
            for variant in raw_variants:
                variant_id = canonical_wix_id(_catalog_value(variant, "id"))
                variant_sku = str(_catalog_value(variant, "sku") or "").strip()
                if not variant_id or (external_id.casefold(), variant_id.casefold()) in mapped_variants:
                    continue
                if is_hidden(external_id, variant_id) and not include_deferred:
                    continue
                variant_candidate = products_by_sku.get(variant_sku.casefold()) if variant_sku else None
                variant_disposition, variant_deferred_until = disposition_for(external_id, variant_id)
                variants.append(WixOnlyVariantOut(
                    external_id=variant_id, name=str(_catalog_value(variant, "name") or "").strip(),
                    sku=variant_sku, suggested_hub_product_id=variant_candidate.id if variant_candidate else None,
                    suggested_hub_product_name=variant_candidate.name if variant_candidate else "",
                    disposition=variant_disposition, deferred_until=variant_deferred_until,
                ))
            parent_mapped = external_id.casefold() in mapped_parents
            parent_hidden = is_hidden(external_id)
            if (parent_mapped or (parent_hidden and not include_deferred)) and not variants:
                continue
            parent_disposition, parent_deferred_until = disposition_for(external_id)
            parent_key = external_id.casefold()
            blocker = ""
            entries = _catalog_sku_entries(row)
            if parent_hidden or any(parent == parent_key and is_hidden(parent, variant) for parent, variant in dispositions):
                blocker = "Zurückgestellte oder ausgeblendete Position zuerst wieder aufnehmen."
            elif any(sku_counts[entry["sku"].casefold()] != 1 for entry in entries):
                blocker = "Doppelte Wix-SKU zuerst prüfen."
            elif parent_mapped:
                parent_matches = parent_maps[parent_key]
                if len(parent_matches) != 1:
                    blocker = "Mehrdeutige Wix-Zuordnung zuerst prüfen."
                else:
                    local, local_variants = service.wix_extension_context(parent_matches[0].internal_entity_id)
                    variant_maps = [m for m in mappings if m.entity_type == "variant" and canonical_wix_id(m.external_parent_id).casefold() == parent_key]
                    local_ids = {v.id for v in local_variants}
                    mapped_ids = {m.internal_entity_id for m in variant_maps}
                    legacy_sku = (local_variants[0].sku.casefold() if len(local_variants) == 1 and not variant_maps else None)
                    legacy_match = bool(legacy_sku and any(v.sku.casefold() == legacy_sku for v in variants))
                    pending = local.attributes.get("wix_edit") if local else None
                    if not local or local.status == "archived" or local.archived_at:
                        blocker = "Vorhandenes Hub-Produkt zuerst prüfen."
                    elif len(variant_maps) != len(mapped_ids) or any(m.entity_type == "variant" and m.internal_entity_id in local_ids and m not in variant_maps for m in mappings):
                        blocker = "Mehrdeutige Varianten-Zuordnung zuerst prüfen."
                    elif isinstance(pending, dict) and pending.get("state") in {"queued", "dispatching", "needs_review"}:
                        blocker = "Laufende Wix-Bearbeitung zuerst abschließen."
                    elif any(v.attributes.get("wix_variant_add") for v in local_variants):
                        blocker = "Laufende Variantenanlage zuerst abschließen."
                    elif mapped_ids != local_ids and not legacy_match:
                        blocker = "Nicht verknüpfte Hub-Varianten zuerst prüfen."
                    elif any(v.sku.casefold() in occupied_skus and v.sku.casefold() != (legacy_sku or "") for v in variants):
                        blocker = "Vorhandene Hub-SKU zuerst zuordnen."
                    elif len(raw_variants) == 1 and legacy_match:
                        continue  # unchanged implicit legacy default
            elif parent_key in mapped_variant_parents:
                blocker = "Vorhandene Wix-Zuordnung zuerst prüfen."
            elif any(entry["sku"].casefold() in occupied_skus for entry in entries):
                blocker = "Vorhandene Hub-SKU zuerst zuordnen."
            total_variants += len(variants)
            items.append(WixOnlyProductOut(
                external_id=external_id, name=str(_catalog_value(row, "name") or "").strip(), sku=sku,
                parent_mapped=parent_mapped, suggested_hub_product_id=suggested.id if suggested else None,
                suggested_hub_product_name=suggested.name if suggested else "", variants=variants,
                disposition=parent_disposition, deferred_until=parent_deferred_until,
                import_eligible=not blocker, import_blocker=blocker,
            ))
        return WixOnlyReconciliationOut(
            items=items,
            total_products=len(items),
            total_variants=total_variants,
            deferred_items=deferred_count,
            ignored_items=ignored_count,
        )

    @router.post("/reconciliation/wix-only/link", dependencies=[Depends(require_edit_enabled)])
    def link_wix_only(
        body: WixOnlyLinkRequest, service: ConflictWizardService = Depends(get_service)
    ) -> dict[str, str]:
        if get_wix_catalog_client is None:
            raise HTTPException(status_code=503, detail="Wix-Katalog ist nicht konfiguriert")
        rows = get_wix_catalog_client().list_products(include_hidden=True, strict=True)
        if _catalog_reconciliation_row(rows, external_id=body.external_id, variant_external_id=body.variant_external_id, sku=body.sku) is None:
            raise HTTPException(status_code=409, detail="Die Wix-Position oder ihre SKU hat sich geändert; bitte Liste neu laden")
        products, _mappings = service.wix_reconciliation_context()
        target = next((product for product in products if product.id == body.product_id), None)
        if target is None or target.sku.casefold() != body.sku.strip().casefold():
            raise HTTPException(status_code=400, detail="Das Hub-Produkt stimmt nicht exakt mit der Wix-SKU überein")
        try:
            mapping = service.link_wix_reconciliation_item(
                product_id=body.product_id, external_id=body.external_id, variant_external_id=body.variant_external_id
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"external_id": mapping.external_id, "operation": "linked"}

    @router.post(
        "/reconciliation/wix-only/import", response_model=WixOnlyImportOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def import_wix_only(
        body: WixOnlyImportRequest, service: ConflictWizardService = Depends(get_service)
    ) -> WixOnlyImportOut:
        if body.variant_external_id:
            # Import the whole Wix parent rather than inventing separate physical products.
            raise HTTPException(status_code=409, detail="Bitte das gesamte Wix-Produkt importieren oder die vorhandene Variante verknuepfen.")
        try:
            product = get_wix_snapshot_service().import_catalog_parent(body.external_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Zuordnung oder SKU wurde gleichzeitig geändert; bitte neu laden.") from exc
        except (RuntimeError, httpx.HTTPError) as exc:
            raise HTTPException(status_code=502, detail="Wix-Katalog konnte nicht vollstaendig gelesen werden.") from exc
        return WixOnlyImportOut(
            product_id=product.id, product_name=product.name, sku=product.sku,
            operation="imported_wix_parent",
        )

    @router.post(
        "/reconciliation/wix-only/import-batch", response_model=list[WixOnlyBatchImportItem],
        dependencies=[Depends(require_edit_enabled)],
    )
    def import_wix_only_batch(body: WixOnlyBatchImportRequest) -> list[WixOnlyBatchImportItem]:
        """Import explicitly selected complete parents; no provider writes."""
        try:
            results = get_wix_snapshot_service().import_catalog_parents(body.external_ids)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (RuntimeError, httpx.HTTPError) as exc:
            raise HTTPException(status_code=502, detail="Wix-Katalog konnte nicht vollstaendig gelesen werden.") from exc
        return [WixOnlyBatchImportItem(
            external_id=result.external_id, state=result.state,
            product_id=result.product.id if result.product else None,
            product_name=result.product.name if result.product else "",
            sku=result.product.sku if result.product else "", reason=result.reason,
        ) for result in results]

    @router.post(
        "/reconciliation/wix-only/disposition",
        response_model=WixOnlyDispositionOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def set_wix_only_disposition(
        body: WixOnlyDispositionRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> WixOnlyDispositionOut:
        """Store an explicit defer/ignore/reopen decision; Wix remains untouched."""
        try:
            row = service.set_wix_reconciliation_disposition(
                external_id=body.external_id,
                variant_external_id=body.variant_external_id,
                disposition=body.disposition,
                deferred_until=body.deferred_until,
                note=body.note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return WixOnlyDispositionOut(
            external_id=row.external_id,
            variant_external_id=row.variant_external_id,
            disposition=row.disposition,
            deferred_until=row.deferred_until,
        )

    @router.get("/{case_id}", response_model=ConflictCaseDetailOut)
    def detail(
        case_id: uuid.UUID, service: ConflictWizardService = Depends(get_service)
    ) -> ConflictCaseDetailOut:
        try:
            bundle = service.detail(case_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        case = ConflictCaseOut.model_validate(bundle["case"])
        fields: list[ConflictFieldOut] = []
        for item in bundle["fields"]:
            field = item["field"]
            field_out = ConflictFieldOut.model_validate(field)
            fields.append(
                ConflictFieldOut(
                    **field_out.model_dump(exclude={"observations"}),
                    observations=[
                        ConflictObservationOut.model_validate(observation)
                        for observation in item["observations"]
                    ],
                )
            )
        product = bundle["product"]
        return ConflictCaseDetailOut(
            **case.model_dump(),
            product_sku=product.sku,
            product_name=product.name,
            fields=fields,
            actions=[ConflictActionOut.model_validate(action) for action in bundle["actions"]],
        )

    @router.post("/{case_id}/advice", response_model=ConflictAdviceOut)
    def advice(
        case_id: uuid.UUID, service: ConflictWizardService = Depends(get_service)
    ) -> ConflictAdviceOut:
        """Generate a labelled, read-only draft explanation; never decide or apply."""
        try:
            bundle = service.detail(case_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        case = bundle["case"]
        product = bundle["product"]
        snapshot = {
            "sevdesk_projection": any(row.source == "sevdesk" for item in bundle["fields"] for row in item["observations"]),
            "product": {"sku": product.sku, "name": product.name},
            "conflict": {
                "type": case.conflict_type,
                "severity": case.severity,
                "summary": case.summary,
            },
            "fields": [
                {
                    "field": item["field"].field_path,
                    "observations": [
                        {"source": row.source, "value": row.raw_value}
                        for row in item["observations"]
                    ],
                }
                for item in bundle["fields"]
            ],
        }
        mapping_search_status = "not_mapping"
        mapping_search_terms: list[str] = []
        mapping_candidate_payloads: list[dict[str, object]] = []
        mapping_candidates: list[ConflictMappingCandidateOut] = []
        mapping_comparison: ConflictMappingComparisonOut | None = None
        if case.conflict_type == "WRONG_PRODUCT_MAPPING" and not snapshot["sevdesk_projection"]:
            mapping_search_terms = [
                term for term in (product.sku, product.name) if str(term or "").strip()
            ]
            current_external_id = ""
            old_status = ""
            for field_bundle in bundle["fields"]:
                if field_bundle["field"].field_path != "mapping":
                    continue
                for observation in field_bundle["observations"]:
                    value = _as_mapping(observation.raw_value)
                    if observation.source == "hub" and value is not None:
                        current_external_id = str(value.get("external_id") or "")
                    if observation.source == "wix" and value is not None:
                        old_status = str(value.get("state") or "")
            if get_wix_catalog_client is None:
                mapping_search_status = "unavailable"
            else:
                try:
                    catalog_rows = get_wix_catalog_client().list_products(include_hidden=True)
                    candidates = find_wix_mapping_candidates(
                        catalog_rows,
                        product_name=product.name,
                        product_sku=product.sku,
                        current_external_id=current_external_id,
                    )
                    exact_sku_candidates = [
                        candidate
                        for candidate in candidates
                        if "Exakte SKU" in candidate.match_reasons
                    ]
                    mapping_search_status = (
                        "ambiguous"
                        if len(exact_sku_candidates) > 1
                        else "found" if candidates else "none"
                    )
                    mapping_candidate_payloads = [
                        candidate.as_dict() for candidate in candidates
                    ]
                    if mapping_candidate_payloads and get_wix_details_client is not None:
                        try:
                            raw = get_wix_details_client().get_product_raw(
                                str(mapping_candidate_payloads[0]["external_id"])
                            )
                            mapping_candidate_payloads[0]["description"] = _wix_description(raw)
                            mapping_candidate_payloads[0]["product_type"] = _wix_product_type(raw)
                        except Exception:  # noqa: BLE001 - candidate metadata is optional
                            mapping_candidate_payloads[0]["description"] = ""
                    mapping_candidates = [
                        ConflictMappingCandidateOut.model_validate(candidate)
                        for candidate in mapping_candidate_payloads
                    ]
                except Exception:  # noqa: BLE001 - advice remains useful if search fails
                    mapping_search_status = "unavailable"
                    # Keep provider details out of the beginner-facing search terms;
                    # the structured advice still receives the unavailable status.
            snapshot["mapping_lookup"] = {
                "status": mapping_search_status,
                "search_terms": mapping_search_terms[:2],
                "current_external_id": current_external_id,
                "candidates": [candidate.model_dump() for candidate in mapping_candidates],
            }
            mapping_comparison = ConflictMappingComparisonOut(
                hub_name=product.name,
                hub_sku=product.sku,
                hub_description=_compact_description(product.description),
                hub_product_type=product.product_type,
                hub_category=product.category or "",
                hub_status=product.status,
                hub_active=product.active,
                old_external_id=current_external_id,
                old_status=old_status,
                candidate=(
                    mapping_candidates[0]
                    if mapping_candidates and mapping_search_status != "ambiguous"
                    else None
                ),
            )
        try:
            result = get_advice_service().advise(snapshot)
        except ConflictAdviceError:
            result = _fallback_advice(snapshot)
        if snapshot["sevdesk_projection"]:
            result = replace(result, recommendation=_fallback_advice(snapshot).recommendation)
        return ConflictAdviceOut(
            **result.__dict__,
            mapping_search_status=mapping_search_status,
            mapping_search_terms=mapping_search_terms[:2],
            mapping_candidates=mapping_candidates,
            mapping_comparison=mapping_comparison,
        )

    @router.post(
        "/{case_id}/mapping",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def remap(
        case_id: uuid.UUID,
        body: ConflictMappingRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        """Apply a user-selected, Wix-verified replacement mapping."""
        if get_wix_details_client is None:
            raise HTTPException(status_code=503, detail="Wix-Prüfung ist nicht konfiguriert")
        candidate = canonical_wix_id(body.external_id)
        if not candidate:
            raise HTTPException(status_code=400, detail="Wix-ID fehlt oder enthält mehrere IDs")
        variant_candidate = canonical_wix_id(body.variant_external_id)
        if body.variant_external_id and not variant_candidate:
            raise HTTPException(status_code=400, detail="Wix-Varianten-ID fehlt oder enthält mehrere IDs")
        try:
            raw = get_wix_details_client().get_product_raw(candidate)
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail=f"Wix-Kandidat konnte nicht geprüft werden: {exc}"
            ) from exc
        raw_mapping = _as_mapping(raw)
        raw_id = str(raw_mapping.get("id") or "").strip() if raw_mapping is not None else ""
        if (
            not raw_id
            or canonical_wix_id(raw_id).casefold() != candidate.casefold()
        ):
            raise HTTPException(
                status_code=400,
                detail="Diese Wix-ID wurde nicht als erreichbares Produkt bestätigt.",
            )
        if variant_candidate:
            try:
                hub_product = service.detail(case_id)["product"]
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if raw_mapping is None or not _wix_variant_matches(
                raw_mapping, variant_candidate, hub_product.sku
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Diese Wix-Variante gehört nicht zu diesem Produkt oder trägt nicht die Hub-SKU.",
                )
        try:
            row = service.remap_wix_mapping(
                case_id,
                expected_row_version=body.expected_row_version,
                external_id=candidate,
                variant_external_id=variant_candidate or None,
                note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictOptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return ConflictCaseOut.model_validate(row)

    @router.post("/{case_id}/mapping-owner", response_model=ConflictMappingOwnerOut)
    def mapping_owner(
        case_id: uuid.UUID,
        body: ConflictMappingOwnerRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictMappingOwnerOut:
        """Explain a mapping collision before offering a destructive transfer."""
        try:
            bundle = service.detail(case_id)
            owner = service.wix_mapping_owner(
                external_id=body.external_id, variant_external_id=body.variant_external_id
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if owner is None:
            return ConflictMappingOwnerOut()
        return ConflictMappingOwnerOut.model_validate(
            {
                **owner,
                "found": True,
                "is_current_case_owner": (
                    str(bundle["case"].product_id) == str(owner["product_id"])
                ),
            }
        )

    @router.post(
        "/{case_id}/transfer-wix-mapping",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def transfer_wix_mapping(
        case_id: uuid.UUID,
        body: ConflictMappingTransferRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        """Transfer a verified, already occupied Wix mapping after confirmation."""
        if get_wix_details_client is None:
            raise HTTPException(status_code=503, detail="Wix-Prüfung ist nicht konfiguriert")
        candidate = canonical_wix_id(body.external_id)
        variant_candidate = canonical_wix_id(body.variant_external_id)
        if not candidate or (body.variant_external_id and not variant_candidate):
            raise HTTPException(status_code=400, detail="Wix-Produkt- oder Varianten-ID ist ungültig")
        try:
            raw = get_wix_details_client().get_product_raw(candidate)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=503, detail=f"Wix-Kandidat konnte nicht geprüft werden: {exc}"
            ) from exc
        raw_mapping = _as_mapping(raw)
        raw_id = (
            canonical_wix_id(str(raw_mapping.get("id") or ""))
            if raw_mapping is not None
            else ""
        )
        if not raw_id or raw_id.casefold() != candidate.casefold():
            raise HTTPException(status_code=400, detail="Diese Wix-ID wurde nicht als Produkt bestätigt")
        if variant_candidate:
            try:
                hub_product = service.detail(case_id)["product"]
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if raw_mapping is None or not _wix_variant_matches(
                raw_mapping, variant_candidate, hub_product.sku
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Diese Wix-Variante gehört nicht zu diesem Produkt oder trägt nicht die Hub-SKU.",
                )
        try:
            row = service.transfer_wix_mapping(
                case_id,
                expected_row_version=body.expected_row_version,
                external_id=candidate,
                variant_external_id=variant_candidate or None,
                note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictOptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return ConflictCaseOut.model_validate(row)

    @router.post(
        "/{case_id}/wix-variant-sku",
        response_model=ConflictWixVariantSkuUpdateOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def update_wix_variant_sku(
        case_id: uuid.UUID,
        body: ConflictWixVariantSkuRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictWixVariantSkuUpdateOut:
        """Safely change the SKU of one known Wix Catalog V1 variant.

        The selected product and variant are re-read immediately before the
        write.  The full catalog is also checked so we never turn one duplicate
        SKU conflict into another one accidentally.
        """
        if get_wix_details_client is None or get_wix_catalog_client is None:
            raise HTTPException(status_code=503, detail="Wix-Anbindung ist nicht konfiguriert")
        parent_id = canonical_wix_id(body.external_id)
        variant_id = canonical_wix_id(body.variant_external_id)
        expected_sku = str(body.current_sku or "").strip()
        new_sku = str(body.sku or "").strip()
        if not parent_id or not variant_id:
            raise HTTPException(status_code=400, detail="Wix-Produkt- oder Varianten-ID ist ungültig")
        if not new_sku:
            raise HTTPException(status_code=400, detail="Die neue SKU darf nicht leer sein")
        if expected_sku.casefold() == new_sku.casefold():
            raise HTTPException(status_code=400, detail="Die neue SKU entspricht bereits der Wix-SKU")
        try:
            bundle = service.detail(case_id)
            case = bundle["case"]
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if case.row_version != body.expected_row_version:
            raise HTTPException(status_code=409, detail="Der Konflikt wurde zwischenzeitlich geaendert")
        if case.conflict_type not in {"WRONG_PRODUCT_MAPPING", "DUPLICATE_SKU"}:
            raise HTTPException(
                status_code=400,
                detail="Diese Aktion ist nur für Wix-Mapping- oder SKU-Duplikat-Konflikte verfügbar",
            )

        details_client = get_wix_details_client()
        try:
            raw = details_client.get_product_raw(parent_id)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=503, detail=f"Wix-Variante konnte nicht geprüft werden: {exc}"
            ) from exc
        raw_mapping = _as_mapping(raw)
        raw_id = (
            canonical_wix_id(str(raw_mapping.get("id") or ""))
            if raw_mapping is not None
            else ""
        )
        if not raw_id or raw_id.casefold() != parent_id.casefold():
            raise HTTPException(status_code=400, detail="Das ausgewählte Wix-Produkt wurde nicht bestätigt")
        if raw_mapping is None:
            raise HTTPException(status_code=400, detail="Das Wix-Produkt ist unvollstaendig")
        variant = _wix_variant(raw_mapping, variant_id)
        if variant is None:
            raise HTTPException(status_code=400, detail="Die ausgewählte Wix-Variante wurde nicht gefunden")
        actual_sku = _wix_variant_sku(variant)
        if actual_sku.casefold() != expected_sku.casefold():
            raise HTTPException(
                status_code=409,
                detail=(
                    "Die Wix-SKU wurde zwischenzeitlich geändert "
                    f"(aktuell: {actual_sku or 'leer'}). Bitte Konflikt neu laden."
                ),
            )
        choices = _wix_variant_choices(variant)
        if not choices:
            raise HTTPException(
                status_code=400,
                detail="Diese Wix-Variante hat keine Optionen und kann hier nicht eindeutig aktualisiert werden.",
            )
        try:
            catalog_rows = get_wix_catalog_client().list_products(include_hidden=True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=503, detail=f"Wix-SKU-Prüfung ist fehlgeschlagen: {exc}"
            ) from exc
        if not catalog_rows:
            raise HTTPException(
                status_code=503,
                detail="Wix-SKU-Prüfung lieferte keinen Katalog; die Änderung wurde nicht ausgeführt.",
            )
        duplicate = next(
            (
                row
                for row in catalog_rows
                if any(str(sku).strip().casefold() == new_sku.casefold() for sku in row.all_skus)
            ),
            None,
        )
        if duplicate is not None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Die SKU {new_sku} wird in Wix bereits von „{duplicate.name or duplicate.id}“ verwendet. "
                    "Es wurde nichts geändert."
                ),
            )

        try:
            success, error, catalog_version = details_client.update_variant_sku(
                parent_id, choices=choices, sku=new_sku
            )
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not success:
            raise HTTPException(
                status_code=502,
                detail=(error or "Wix hat die SKU-Änderung abgelehnt")
                + f" (Catalog {catalog_version.value.upper()}).",
            )
        return ConflictWixVariantSkuUpdateOut(
            external_id=parent_id,
            variant_external_id=variant_id,
            previous_sku=actual_sku,
            sku=new_sku,
            catalog_version=catalog_version.value,
        )

    @router.post(
        "/{case_id}/create-wix-product",
        response_model=ConflictCreateWixProductOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def create_wix_product(
        case_id: uuid.UUID,
        body: VersionedRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCreateWixProductOut:
        """Create a hidden Wix draft from the Hub product, then map it here."""
        if get_wix_details_client is None or get_wix_catalog_client is None:
            raise HTTPException(status_code=503, detail="Wix-Anbindung ist nicht konfiguriert")
        created_external_id: str | None = None
        operation = "created_and_mapped"
        try:
            bundle = service.detail(case_id)
            case = bundle["case"]
            if case.conflict_type != "WRONG_PRODUCT_MAPPING":
                raise ValueError("Nur Wix-Mapping-Konflikte koennen ein Wix-Produkt anlegen")
            if case.row_version != body.expected_row_version:
                raise ConflictOptimisticLockError("Der Konflikt wurde zwischenzeitlich geaendert")
            product = bundle["product"]
            normalized_sku = product.sku.strip().casefold()
            existing = [
                row
                for row in get_wix_catalog_client().list_products(include_hidden=True)
                if normalized_sku in {sku.strip().casefold() for sku in row.all_skus} and row.id.strip()
            ]
            if len(existing) > 1:
                raise ValueError(
                    f"Wix enthält mehrere Produkte mit der SKU {product.sku}; bitte zuerst in Wix bereinigen."
                )
            catalog_version = get_wix_details_client().detect_catalog_version()
            if existing:
                external_id = existing[0].id.strip()
                operation = "reused_existing"
            else:
                price = service.wix_creation_price(product.id)
                if price is None:
                    raise ValueError("Dem Hub-Produkt fehlt ein aktueller Verkaufspreis in EUR")
                external_id, catalog_version = get_wix_details_client().create_product(
                    name=product.name,
                    sku=product.sku,
                    product_type=product.product_type,
                    price=price,
                )
                created_external_id = external_id
            row = service.map_new_wix_product(
                case_id, expected_row_version=body.expected_row_version, external_id=external_id
            )
        except KeyError as exc:
            if created_external_id:
                raise HTTPException(
                    status_code=502,
                    detail=f"Wix-Produkt {created_external_id} wurde erstellt, aber die Hub-Verknüpfung ist fehlgeschlagen: {exc}",
                ) from exc
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictOptimisticLockError as exc:
            if created_external_id:
                raise HTTPException(
                    status_code=502,
                    detail=f"Wix-Produkt {created_external_id} wurde erstellt, aber der Konflikt war inzwischen veraltet; die Hub-Verknüpfung wurde nicht gespeichert.",
                ) from exc
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except HTTPException:
            raise
        except ValueError as exc:
            if created_external_id:
                raise HTTPException(
                    status_code=502,
                    detail=f"Wix-Produkt {created_external_id} wurde erstellt, aber die Hub-Verknüpfung ist fehlgeschlagen: {exc}",
                ) from exc
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - translate provider failures into API detail
            detail = str(exc)
            if created_external_id:
                detail = f"Wix-Produkt {created_external_id} wurde erstellt, aber die Hub-Verknüpfung ist fehlgeschlagen: {detail}"
            raise HTTPException(status_code=502, detail=detail) from exc
        return ConflictCreateWixProductOut(
            **ConflictCaseOut.model_validate(row).model_dump(),
            external_id=external_id,
            catalog_version=catalog_version.value,
            operation=operation,
        )

    @router.post(
        "/{case_id}/archive-hub-product",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def archive_hub_product(
        case_id: uuid.UUID,
        body: VersionedRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        try:
            row = service.archive_hub_product(
                case_id, expected_row_version=body.expected_row_version
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictOptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return ConflictCaseOut.model_validate(row)

    @router.post(
        "/scan", response_model=ConflictScanOut, dependencies=[Depends(require_scan_enabled)]
    )
    def scan(
        product_id: uuid.UUID | None = None, service: ConflictWizardService = Depends(get_service)
    ) -> dict[str, object]:
        return service.scan_low_level_conflicts(product_id=product_id)

    @router.post(
        "/scan/wix", response_model=WixSnapshotScanOut, dependencies=[Depends(require_scan_enabled)]
    )
    def scan_wix(
        force: bool = Query(
            False, description="Fetch every mapped product detail, bypassing the catalog index"
        ),
        service: ConflictWizardService = Depends(get_service),
    ) -> dict[str, object]:
        """Incrementally refresh mapped Wix products, then materialise conflict cases."""
        source = get_wix_snapshot_service().run(force=force)
        scan_result = service.scan_low_level_conflicts()
        return {**scan_result, "source": source.as_dict()}

    @router.post(
        "/{case_id}/start",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def start(
        case_id: uuid.UUID,
        body: VersionedRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        return _transition(service, case_id, body.expected_row_version, "IN_PROGRESS")

    @router.post(
        "/{case_id}/decision",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def decision(
        case_id: uuid.UUID,
        body: ConflictDecisionRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        try:
            row = service.decide(
                case_id,
                expected_row_version=body.expected_row_version,
                resolution_type=body.resolution_type,
                selected_source=body.selected_source,
                custom_value=body.custom_value,
                note=body.note,
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ConflictOptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return ConflictCaseOut.model_validate(row)

    @router.post(
        "/{case_id}/preview",
        response_model=list[ConflictActionOut],
        dependencies=[Depends(require_edit_enabled)],
    )
    def preview(
        case_id: uuid.UUID,
        body: ConflictPreviewRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> list[ConflictActionOut]:
        try:
            return [
                ConflictActionOut.model_validate(row)
                for row in service.preview(case_id, channels=body.channels)
            ]
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/{case_id}/apply",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def apply(
        case_id: uuid.UUID,
        body: VersionedRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        try:
            row = service.apply(
                case_id,
                expected_row_version=body.expected_row_version,
                channel_apply_enabled=channel_apply_enabled(),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ConflictOptimisticLockError, StaleConflictError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, UnsupportedConflictAction) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return ConflictCaseOut.model_validate(row)

    @router.post(
        "/{case_id}/snooze",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def snooze(
        case_id: uuid.UUID,
        body: ConflictSnoozeRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        return _transition(
            service,
            case_id,
            body.expected_row_version,
            "WAITING",
            snoozed_until=body.until,
            resolution_note=body.note,
        )

    @router.post(
        "/{case_id}/ignore",
        response_model=ConflictCaseOut,
        dependencies=[Depends(require_edit_enabled)],
    )
    def ignore(
        case_id: uuid.UUID,
        body: VersionedRequest,
        service: ConflictWizardService = Depends(get_service),
    ) -> ConflictCaseOut:
        return _transition(
            service, case_id, body.expected_row_version, "IGNORED", resolution_type="IGNORE"
        )

    return router


def _transition(
    service: ConflictWizardService, case_id: uuid.UUID, version: int, target: str, **values: object
) -> ConflictCaseOut:
    try:
        row = service.repository.transition(
            case_id, expected_row_version=version, status=target, **values
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictOptimisticLockError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ConflictCaseOut.model_validate(row)
