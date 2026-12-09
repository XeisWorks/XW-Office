"""Turn a persisted, reviewed music-publisher draft into one product and jobs.

No remote catalogue writes occur here. Local reservation, asset metadata,
ordered variant jobs and immutable draft handoff share a single transaction.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import ProductDraft, ProductAsset
from xw_office.repositories.product_hub import OptimisticLockError, ProductHubRepository, normalize_sku
from xw_office.repositories.product_hub_drafts import ProductDraftRepository
from xw_office.services.product_hub.onboarding_queue import OnboardingQueue
from xw_office.services.product_hub.onedrive import OneDriveItem


class DraftSubmissionService:
    def __init__(self, factory: sessionmaker[Session], *, queue: OnboardingQueue,
                 verify_source: Callable[[str, str, str], OneDriveItem]) -> None:
        self._factory = factory
        self._queue = queue
        self._verify_source = verify_source

    def submit(self, draft_id: uuid.UUID, *, expected_row_version: int,
               default_variant_id: uuid.UUID) -> dict[str, object]:
        # Provider metadata verification is outside the locking transaction.
        reader = ProductDraftRepository(self._factory)
        draft = reader.get(draft_id)
        if draft is None:
            raise KeyError("Draft not found")
        if draft.submission:
            if (draft.submission.get("reviewed_row_version") != expected_row_version
                or draft.submission.get("default_variant_id") != str(default_variant_id)):
                raise OptimisticLockError("Draft already submitted; open the saved operation")
            return dict(draft.submission)
        if draft.row_version != expected_row_version:
            raise OptimisticLockError("Draft changed; review the saved version")
        if not self._queue.enabled:
            raise RuntimeError("Product onboarding disabled")
        source = draft.data.get("source_asset")
        confirmed_source = None
        if source is not None:
            if not isinstance(source, dict) or source.get("provider") != "onedrive":
                raise ValueError("Invalid private source reference")
            confirmed_source = self._verify_source(str(source.get("drive_id") or ""),
                str(source.get("item_id") or ""), str(source.get("etag") or ""))
        with session_scope(self._factory) as session:
            draft = session.scalar(select(ProductDraft).where(ProductDraft.id == draft_id).with_for_update())
            if draft is None:
                raise KeyError("Draft not found")
            if draft.submission:
                if (draft.submission.get("reviewed_row_version") != expected_row_version
                    or draft.submission.get("default_variant_id") != str(default_variant_id)):
                    raise OptimisticLockError("Draft already submitted; open the saved operation")
                return dict(draft.submission)
            if draft.row_version != expected_row_version:
                raise OptimisticLockError("Draft changed; review the saved version")
            drafts = ProductDraftRepository(session)
            repo = ProductHubRepository(session)
            title = str(draft.data.get("title_full") or "").strip()
            kind = str(draft.data.get("product_type") or "").casefold()
            category_id = str(draft.data.get("sevdesk_category_id") or "").strip()
            category_name = str(draft.data.get("sevdesk_category_name") or "").strip()
            if not title or len(title) > 300 or kind not in {"physical", "digital"} or not category_id:
                raise ValueError("Title, product type and sevDesk category required")
            selected = [v for v in drafts.list_variants(draft_id) if v.selected]
            default = next((v for v in selected if v.id == default_variant_id), None)
            if default is None or not selected or len(selected) > 30:
                raise ValueError("Select a default and up to 30 variants")
            ordered = [default, *(v for v in selected if v.id != default.id)]
            options = drafts.list_options(draft_id)
            # The current Wix provider adapter supports one option dimension.
            # Never silently flatten or drop a second dimension.
            if len(options) > 1 or (len(ordered) > 1 and len(options) != 1):
                raise ValueError("The current Wix adapter requires exactly one option dimension for multiple variants")
            if len(ordered) == 1 and options:
                raise ValueError("A single sellable item must use the implicit standard variant")
            choices: dict[uuid.UUID, str] = {}
            seen_choices: set[str] = set()
            for variant in ordered:
                sku = normalize_sku(variant.sku)
                price, tax = variant.price_gross, variant.tax_rate
                if not sku or len(sku) > 64 or repo.resolve_sku(sku) is not None:
                    raise ValueError(f"SKU {sku} is unavailable")
                if variant.currency != "EUR" or price is None or tax is None or not price.is_finite() or price < 0 or not tax.is_finite() or not 0 <= tax <= 100:
                    raise ValueError(f"EUR price and tax required for {sku}")
                if options:
                    option = options[0]
                    if len(variant.option_values) != 1:
                        raise ValueError(f"Select exactly one option value for {sku}")
                    choice = str(variant.option_values.get(option.name) or variant.option_values.get(str(option.id)) or "")
                    if not choice or choice not in option.values or choice.casefold() in seen_choices:
                        raise ValueError(f"Invalid or repeated option choice for {sku}")
                    choices[variant.id] = choice
                    seen_choices.add(choice.casefold())
                elif variant.option_values:
                    raise ValueError(f"Undeclared option for {sku}")
            # No guessed price, tax, or stock. Draft's editorial content stays unconfirmed.
            weight_value = draft.data.get("weight_grams")
            try:
                weight = Decimal(str(weight_value)) if weight_value not in (None, "") else None
            except InvalidOperation as exc:
                raise ValueError("Invalid draft weight") from exc
            if weight is not None and (not weight.is_finite() or weight < 0):
                raise ValueError("Invalid draft weight")
            if kind == "digital" and weight is not None:
                raise ValueError("Digital items cannot have a shipping weight")
            job = self._queue.submit(_session=session, sku=default.sku, name=title, product_type=kind,
                price_gross=default.price_gross, tax_rate=default.tax_rate,
                sevdesk_category_id=category_id, sevdesk_category_name=category_name,
                brand_name=str(draft.data.get("brand_name") or ""), category=str(draft.data.get("category") or ""),
                weight_grams=weight)
            product_id = uuid.UUID(str(job["product_id"]))
            first_id = uuid.UUID(str(job["event_id"]))
            job_ids = [str(first_id)]
            product = repo.get_product(product_id)
            if product is None:
                raise RuntimeError("Draft reservation not found")
            product.attributes = {**product.attributes, "onboarding_draft_id": str(draft_id),
                "onboarding_content_draft": {key: draft.data[key] for key in (
                    "title_short", "description", "short_description", "music_attributes",
                    "cover_background", "cover_composer", "cover_arranger", "cover_edition", "cover_status",
                ) if key in draft.data}}
            if confirmed_source:
                item = confirmed_source
                repo.add_asset(product_id=product_id, role="PRINT_PDF", storage_kind="ONEDRIVE",
                    uri=f"onedrive://{item.drive_id}/{item.item_id}", source_channel="onedrive",
                    source_external_id=f"{item.drive_id}:{item.item_id}", source_version=item.etag,
                    original_filename=item.name, size_bytes=item.size, public_share_allowed=False)
            references = draft.data.get("asset_references") or []
            if not isinstance(references, list):
                raise ValueError("Invalid copied asset references")
            for ref in references:
                if not isinstance(ref, dict) or ref.get("explicitly_selected") is not True:
                    raise ValueError("Copied asset must be explicitly selected")
                asset = session.get(ProductAsset, uuid.UUID(str(ref.get("source_asset_id"))))
                if asset is None or asset.product_id != draft.source_product_id or asset.variant_id is not None:
                    raise ValueError("Copied asset unavailable or requires an explicit variant assignment")
                if asset.storage_kind == "ONEDRIVE" and (not asset.source_external_id or ":" not in asset.source_external_id or not asset.source_version):
                    raise ValueError("Copied OneDrive source lacks versioned identity; select again")
                repo.add_asset(product_id=product_id, role=asset.role, storage_kind=asset.storage_kind,
                    uri=asset.uri, sort_order=asset.sort_order, source_channel="draft_copy",
                    source_external_id=asset.source_external_id if asset.storage_kind == "ONEDRIVE" else str(asset.id), source_version=asset.source_version,
                    original_filename=asset.original_filename, size_bytes=asset.size_bytes,
                    public_share_allowed=False)
            for variant in ordered[1:]:
                child = self._queue.submit(_session=session, _depends_on=first_id, product_id=product_id,
                    sku=variant.sku, name=choices[variant.id], option_name=options[0].name,
                    option_value=choices[variant.id], existing_default_option_value=choices[default.id],
                    price_gross=variant.price_gross, tax_rate=variant.tax_rate,
                    sevdesk_category_id=category_id, sevdesk_category_name=category_name, weight_grams=weight)
                job_ids.append(str(child["event_id"]))
            draft.submission = {"draft_id": str(draft_id), "product_id": str(product_id), "event_ids": job_ids,
                "reviewed_row_version": expected_row_version, "default_variant_id": str(default_variant_id)}
            draft.row_version += 1
            draft.current_step = 7
            session.flush()
            repo.record_audit(actor_type="user", actor_id="product-draft-wizard", entity_type="product",
                entity_id=product_id, action="submit_draft", changed_fields=["draft", "onboarding"],
                after_data=dict(draft.submission))
            return dict(draft.submission)
