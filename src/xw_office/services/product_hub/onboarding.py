"""Safe, resumable product onboarding from the Product Hub into sales channels.

The Hub reserves a local inactive draft. Wix identity and matching readback
are required before a sevDesk Part may be created. A persistent claim prevents
blind retries of ambiguous Wix creates; read-only reconciliation can resume them.
"""
from __future__ import annotations

import uuid
import datetime
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol
from collections.abc import Callable

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.product_hub import ChannelMapping, Product, ProductVariant
from xw_office.repositories.product_hub import ProductHubRepository, normalize_sku
from xw_office.services.sevdesk.part_client import PartClient
from xw_office.services.product_hub.wix_media_upload import load_sales_pdf, sales_pdf_witness, verify_uploaded_file
from xw_office.services.wix.client import WixProductsClient
from xw_office.services.wix.metadata_edit import digital_variant_evidence
from xw_office.services.wix.identifiers import canonical_wix_id
from xw_office.services.wix.variant_matrix import plan_add_variant, verify_add_plan, choices_by_name, weight_for_site
from xw_office.services.wix.product_details_client import (
    CatalogVersion, WixProductCreateError, WixProductDetailsClient,
)


class _WixProduct(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def all_skus(self) -> tuple[str, ...]: ...


@dataclass(frozen=True)
class ChannelOnboardingResult:
    channel: str
    state: str
    external_id: str = ""
    message: str = ""
    review_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProductOnboardingResult:
    product_id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    hub_state: str
    channels: tuple[ChannelOnboardingResult, ...]

    @property
    def complete(self) -> bool:
        return all(item.state in {"created", "reused", "synced"} for item in self.channels)


@dataclass(frozen=True)
class VariantOnboardingResult:
    product_id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    hub_state: str
    channels: tuple[ChannelOnboardingResult, ...]

    @property
    def complete(self) -> bool:
        return all(item.state in {"created", "reused", "synced"} for item in self.channels)


class ProductOnboardingService:
    """Create the minimum viable product record in Hub, sevDesk and Wix."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        sevdesk_parts: PartClient,
        wix_catalog: WixProductsClient,
        wix_details: WixProductDetailsClient,
        sevdesk_configured: bool,
        sevdesk_tenant_id: str = '',
        sevdesk_unity_id: str = '',
        sevdesk_gross_verified: Callable[[], bool] = lambda: False,
        sevdesk_receipt_text_verified: Callable[[], bool] = lambda: False,
    ) -> None:
        self._session_factory = session_factory
        self._sevdesk = sevdesk_parts
        self._wix_catalog = wix_catalog
        self._wix_details = wix_details
        self._sevdesk_configured = sevdesk_configured
        self._sevdesk_tenant_id = sevdesk_tenant_id.strip()
        self._sevdesk_unity_id = sevdesk_unity_id.strip()
        self._sevdesk_gross_verified = sevdesk_gross_verified
        self._sevdesk_receipt_text_verified = sevdesk_receipt_text_verified

    def list_sevdesk_categories(self) -> list[dict[str, str]]:
        if not self._sevdesk_configured:
            raise RuntimeError("sevDesk-Zugangsdaten fehlen.")
        categories = self._sevdesk.list_part_categories()
        if not categories:
            raise RuntimeError(
                "Keine sevDesk-Produktkategorien gefunden oder sevDesk ist nicht erreichbar."
            )
        return categories

    def onboard(
        self,
        *,
        sku: str,
        name: str,
        product_type: str,
        price_gross: Decimal,
        tax_rate: Decimal,
        sevdesk_category_id: str,
        sevdesk_category_name: str = "",
        brand_name: str = "",
        category: str = "",
        weight_grams: Decimal | None = None,
        resume_product_id: uuid.UUID | None = None,
    ) -> ProductOnboardingResult:
        clean_sku = normalize_sku(sku)
        clean_name = str(name or "").strip()
        clean_type = str(product_type or "").strip().casefold()
        brand_name = str(brand_name or "").strip()
        if not clean_sku or not clean_name or len(clean_sku) > 40 or len(clean_name) > 80 or len(brand_name) > 50:
            raise ValueError("SKU und Produktname sind erforderlich.")
        if clean_type not in {"physical", "digital"}:
            raise ValueError("Produkttyp muss 'physical' oder 'digital' sein.")
        if not price_gross.is_finite() or price_gross < 0 or price_gross != price_gross.quantize(Decimal("0.01")):
            raise ValueError("Der Verkaufspreis darf nicht negativ sein.")
        if not tax_rate.is_finite() or tax_rate < 0 or tax_rate > 100:
            raise ValueError("Der Steuersatz muss zwischen 0 und 100 liegen.")

        if weight_grams is not None and (clean_type != "physical" or not weight_grams.is_finite() or weight_grams < 0):
            raise ValueError("Invalid shipping weight for product type")
        product, variant, hub_state = self._ensure_hub_product(
            sku=clean_sku,
            name=clean_name,
            product_type=clean_type,
            price_gross=price_gross,
            tax_rate=tax_rate,
            brand_name=brand_name,
            category=category,
            weight_grams=weight_grams,
            resume_product_id=resume_product_id,
        )

        wix = self._ensure_wix(
            product_id=product.id, sku=clean_sku, name=clean_name,
            product_type=clean_type, price_gross=price_gross, brand_name=brand_name.strip(), weight_grams=weight_grams,
        )
        if wix.state in {"created", "reused", "synced"}:
            sevdesk = self._ensure_sevdesk(
                product_id=product.id, variant_id=variant.id, sku=clean_sku,
                name=clean_name, product_type=clean_type, price_gross=price_gross,
                tax_rate=tax_rate, category_id=sevdesk_category_id,
                category_name=sevdesk_category_name,
            )
        else:
            sevdesk = ChannelOnboardingResult("sevdesk", "blocked", message="Zuerst Wix-Stand bestätigen.")
        channel_results = (wix, sevdesk)
        return ProductOnboardingResult(
            product_id=product.id,
            variant_id=variant.id,
            sku=clean_sku,
            hub_state=hub_state,
            channels=channel_results,
        )

    def onboard_variant(
        self,
        *,
        product_id: uuid.UUID,
        sku: str,
        name: str,
        option_name: str,
        option_value: str,
        existing_default_option_value: str,
        price_gross: Decimal,
        tax_rate: Decimal,
        sevdesk_category_id: str,
        sevdesk_category_name: str = "",
        weight_grams: Decimal | None = None,
        resume_variant_id: uuid.UUID | None = None,
    ) -> VariantOnboardingResult:
        clean_sku = normalize_sku(sku)
        required_values = (
            clean_sku,
            str(name).strip(),
            str(option_name).strip(),
            str(option_value).strip(),
        )
        if not all(required_values):
            raise ValueError("SKU, Variantenname, Option und Auswahl sind erforderlich.")
        if not str(existing_default_option_value).strip():
            raise ValueError("Die Bezeichnung der bestehenden Variante ist erforderlich.")
        if price_gross < 0 or tax_rate < 0 or tax_rate > 100:
            raise ValueError("Preis oder Steuersatz ist ungültig.")
        product, variant, hub_state = self._ensure_hub_variant(
            product_id=product_id, sku=clean_sku, name=name,
            option_name=option_name, option_value=option_value,
            existing_default_option_value=existing_default_option_value,
            price_gross=price_gross, tax_rate=tax_rate,
            weight_grams=weight_grams, resume_variant_id=resume_variant_id,
        )
        wix = self._ensure_wix_variant(
            product_id=product.id, variant_id=variant.id, sku=clean_sku,
            option_name=option_name, option_value=option_value,
            existing_default_option_value=existing_default_option_value,
            price_gross=price_gross, weight_grams=weight_grams,
        )
        if wix.state in {"created", "reused", "synced"}:
            sevdesk = self._ensure_sevdesk(
                product_id=product.id, variant_id=variant.id, sku=clean_sku,
                name=f"{product.name} - {option_value}", product_type=product.product_type,
                price_gross=price_gross, tax_rate=tax_rate,
                category_id=sevdesk_category_id, category_name=sevdesk_category_name,
            )
        else:
            sevdesk = ChannelOnboardingResult("sevdesk", "blocked", message="Zuerst Wix-Stand bestätigen.")
        return VariantOnboardingResult(
            product_id=product.id, variant_id=variant.id, sku=clean_sku,
            hub_state=hub_state, channels=(wix, sevdesk),
        )

    def _ensure_hub_variant(
        self,
        *,
        product_id: uuid.UUID,
        sku: str,
        name: str,
        option_name: str,
        option_value: str,
        existing_default_option_value: str,
        price_gross: Decimal,
        tax_rate: Decimal,
        weight_grams: Decimal | None,
        resume_variant_id: uuid.UUID | None,
        session: Session | None = None,
    ) -> tuple[Product, ProductVariant, str]:
        with (nullcontext(session) if session is not None else session_scope(self._session_factory)) as session:
            repo = ProductHubRepository(session)
            product = repo.get_product(product_id)
            if product is None:
                raise ValueError("Das Hauptprodukt wurde nicht gefunden.")
            if product.product_type == "digital" and weight_grams is not None:
                raise ValueError("Digital products do not carry shipping weight")
            if resume_variant_id:
                variant = repo.get_variant(resume_variant_id)
                resume_matches = (
                    variant is not None
                    and variant.product_id == product.id
                    and variant.sku == sku
                )
                if not resume_matches:
                    raise ValueError("Variante und Wiederaufnahme-ID passen nicht zusammen.")
                assert variant is not None
                if variant.name != name or variant.option_values != {option_name: option_value} or variant.weight_grams != weight_grams:
                    raise ValueError("Variantenentwurf wurde geaendert.")
                self._verify_resume_price(repo, variant, price_gross, tax_rate)
                return product, variant, "reused"
            variant = repo.create_variant(
                product_id=product.id, sku=sku, name=name,
                option_values={option_name: option_value},
                stock_enabled=product.product_type != "digital",
                weight_grams=weight_grams,
            )
            variant.active = False
            price_list = repo.get_price_list_by_code("RETAIL_EUR")
            if price_list is None:
                raise RuntimeError("Preisliste RETAIL_EUR fehlt im Product Hub.")
            net = (price_gross / (Decimal(1) + tax_rate / Decimal(100))).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
            repo.set_price(variant.id, price_list_id=price_list.id, currency="EUR",
                           net_amount=net, gross_amount=price_gross, tax_rate=tax_rate,
                           source="variant_onboarding_wizard")
            repo.record_audit(actor_type="user", actor_id="variant-onboarding-wizard",
                              source="product_hub_web", entity_type="product_variant",
                              entity_id=variant.id, action="create",
                              changed_fields=["sku", "name", "option_values", "price"])
            return product, variant, "created"

    def _ensure_wix_variant(self, *, product_id: uuid.UUID, variant_id: uuid.UUID, sku: str,
                            option_name: str, option_value: str,
                            existing_default_option_value: str, price_gross: Decimal,
                            weight_grams: Decimal | None) -> ChannelOnboardingResult:
        mapping = self._existing_mapping(
            channel="wix", entity_type="variant", internal_id=variant_id
        )
        parent_mapping = self._existing_mapping(
            channel="wix", entity_type="product", internal_id=product_id
        )
        if parent_mapping is None:
            return ChannelOnboardingResult("wix", "error", message="Das Hauptprodukt ist nicht mit Wix verknüpft.")
        try:
            parent_id = canonical_wix_id(parent_mapping.external_id)
            raw = self._wix_details.get_product_raw(parent_id)
            if not raw or canonical_wix_id(raw.get("id")) != parent_id:
                raise RuntimeError("Wix parent readback unavailable")
            version = self._wix_details.detect_catalog_version()
            repo = ProductHubRepository(self._session_factory)
            default = repo.get_default_variant(product_id)
            variant = repo.get_variant(variant_id)
            if default is None or variant is None or default.id == variant_id:
                raise ValueError("Hub variant identity unavailable")
            if mapping is not None and canonical_wix_id(mapping.external_parent_id) != parent_id:
                raise ValueError("Wix variant parent mapping differs")
            parent_product = repo.get_product(product_id)
            if parent_product is None or str(raw.get("productType") or "").casefold() != parent_product.product_type:
                raise ValueError("Wix and Hub product type differ")
            digital = parent_product.product_type == "digital"
            if digital and version != CatalogVersion.V3:
                raise ValueError("Digital variant addition requires Wix Catalog V3")
            edit = parent_product.attributes.get("wix_edit") if parent_product else None
            if not variant.attributes.get("wix_variant_add") and isinstance(edit, dict) and edit.get("state") in {"queued", "dispatching", "needs_review"}:
                raise RuntimeError("Wix edit requires reconciliation before variant addition")
            pending = variant.attributes.get("wix_variant_add")
            if isinstance(pending, dict):
                # Remote success/local crash: use the exact immutable expected
                # matrix, not a new read-modify-write against changed catalog.
                if pending.get("parent_id") != parent_id or version != CatalogVersion.V3:
                    raise ValueError("Wix variant operation identity changed")
                identities = verify_add_plan(raw, pending)
                external_id = identities.get(sku.casefold(), "")
                operation = "reused"
            elif mapping is not None:
                external_id = canonical_wix_id(mapping.external_id)
                operation = "synced"
            elif any(_raw_variant_sku(row).casefold() == sku.casefold() for row in _raw_variants(raw)):
                existing_row = _verify_variant_price(raw, _raw_variants(raw), sku=sku, price=price_gross)
                external_id = canonical_wix_id(existing_row.get("variantId") or existing_row.get("id"))
                operation = "reused"
            elif version == CatalogVersion.V3:
                if any(other.id != variant_id and other.attributes.get("wix_variant_add")
                       for other in repo.list_variants(product_id)):
                    raise RuntimeError("Another Wix variant operation requires reconciliation")
                # New structural operation: no write unless all preceding
                # variant fields and option identities are available.
                file_id = self._prepare_precreate_sales_pdf(product_id, variant_id) if digital else None
                plan = plan_add_variant(raw, option_name=option_name, option_value=option_value,
                    default_choice=existing_default_option_value, default_sku=default.sku,
                    sku=sku, price=price_gross, weight_grams=weight_grams, digital_file_id=file_id)
                if not self._claim_wix_variant_matrix(variant_id, plan):
                    raise RuntimeError("Wix variant operation already claimed; read again")
                self._wix_details.patch_reviewed_variant_matrix(parent_id, revision=plan["revision"],
                    options=plan["options"], variants=plan["variants"])
                raw = self._wix_details.get_product_raw(parent_id)
                if not raw or canonical_wix_id(raw.get("id")) != parent_id:
                    raise RuntimeError("Wix variant readback unavailable")
                identities = verify_add_plan(raw, plan)
                external_id = identities.get(sku.casefold(), "")
                operation = "created"
            elif version == CatalogVersion.V1:
                # V1 expansion requires two non-revision-bound writes; do not
                # automatically replace option matrices with an uncertain outcome.
                raise ValueError("Wix V1 structural changes require manual review; no revision-bound update available")
            else:
                raise ValueError("Unknown Wix catalog version")
            if not external_id:
                raise RuntimeError("Wix variant ID unavailable")
            rows = _raw_variants(raw)
            if not rows:
                raise RuntimeError("Wix variant coverage unavailable")
            confirmed = _verify_variant_price(raw, rows, sku=sku, price=price_gross)
            if digital and mapping is None:
                latest = repo.get_variant(variant_id)
                if confirmed.get("visible") is not False or latest is None or not self._confirmed_precreate_file(confirmed, latest):
                    raise ValueError("New digital variant must be hidden and match the reviewed private sales file")
            default_rows = [row for row in rows if _raw_variant_sku(row).casefold() == default.sku.casefold()]
            if len(default_rows) != 1:
                raise ValueError("Wix default SKU not confirmed")
            default_row = default_rows[0]
            option_rows = raw.get("options") if version == CatalogVersion.V3 else []
            if not isinstance(option_rows, list):
                raise ValueError("Wix option list unavailable")
            if choices_by_name(confirmed, option_rows) != {option_name: option_value} or choices_by_name(default_row, option_rows) != {option_name: existing_default_option_value}:
                raise ValueError("Wix variant choices differ from reviewed request")
            default_external = canonical_wix_id(default_row.get("variantId") or default_row.get("id"))
            if not default_external or canonical_wix_id(confirmed.get("variantId") or confirmed.get("id")) != external_id:
                raise ValueError("Wix variant identity differs from readback")
            price_data = raw.get("priceData")
            currency = raw.get("currency") if version == CatalogVersion.V3 else price_data.get("currency") if isinstance(price_data, dict) else None
            if currency != "EUR":
                raise ValueError("Wix EUR currency not confirmed")
            if weight_grams is not None and version == CatalogVersion.V3:
                props = confirmed.get("physicalProperties")
                if not isinstance(props, dict) or props.get("weight") != weight_for_site(raw, weight_grams):
                    raise ValueError("Wix variant weight not confirmed")
            elif weight_grams is not None:
                currency, unit = self._wix_details.get_store_locale()
                nested = confirmed.get("variant")
                actual_weight = nested.get("weight") if isinstance(nested, dict) else confirmed.get("weight")
                if currency != "EUR" or actual_weight != weight_for_site({"physicalProperties": {"weightMeasurementUnitInfo": {"weightMeasurementUnit": unit}}}, weight_grams):
                    raise ValueError("Wix V1 variant weight not confirmed")
            with session_scope(self._session_factory) as session:
                repo = ProductHubRepository(session)
                for internal_id, remote_id in ((variant_id, external_id), (default.id, default_external)):
                    existing = next((m for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=internal_id) if m.channel == "wix"), None)
                    if existing is None:
                        repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=internal_id,
                            external_id=remote_id, external_parent_id=parent_id, sync_status="synced")
                    elif canonical_wix_id(existing.external_id) != remote_id or canonical_wix_id(existing.external_parent_id) != parent_id:
                        raise ValueError("Existing Wix variant mapping changed; no reassignment")
                stored = repo.get_variant(variant_id)
                if stored is not None:
                    attributes = dict(stored.attributes)
                    attributes.pop("wix_variant_add", None)
                    if digital and mapping is None:
                        attributes.update(digital_variant_evidence(confirmed))
                        attributes.pop("wix_precreate_upload", None)
                    stored.attributes = attributes
                    stored.active = bool(confirmed.get("visible", _dict_variant_visible(confirmed)))
                    stored.row_version += 1
                original = repo.get_default_variant(product_id)
                if original is not None and not original.option_values:
                    original.option_values = {option_name: existing_default_option_value}
                    original.row_version += 1
            return ChannelOnboardingResult("wix", operation, external_id)
        except Exception as exc:  # noqa: BLE001 - provider boundary
            return ChannelOnboardingResult("wix", "error", message=str(exc))

    def _claim_wix_variant_matrix(self, variant_id: uuid.UUID, plan: dict[str, Any]) -> bool:
        with session_scope(self._session_factory) as session:
            variant = session.get(ProductVariant, variant_id)
            if variant is None or variant.attributes.get("wix_variant_add"):
                return False
            claimed = session.scalar(update(ProductVariant).where(
                ProductVariant.id == variant_id, ProductVariant.row_version == variant.row_version,
            ).values(attributes={**variant.attributes, "wix_variant_add": plan},
                row_version=variant.row_version + 1).returning(ProductVariant.id))
            return claimed is not None

    def _ensure_hub_product(
        self,
        *,
        sku: str,
        name: str,
        product_type: str,
        price_gross: Decimal,
        tax_rate: Decimal,
        brand_name: str,
        category: str,
        weight_grams: Decimal | None,
        resume_product_id: uuid.UUID | None,
        session: Session | None = None,
    ) -> tuple[Product, ProductVariant, str]:
        with (nullcontext(session) if session is not None else session_scope(self._session_factory)) as session:
            repo = ProductHubRepository(session)
            existing = repo.get_product_by_sku(sku)
            if resume_product_id is not None:
                product = repo.get_product(resume_product_id)
                if product is None:
                    raise ValueError("Das fortzusetzende Hub-Produkt wurde nicht gefunden.")
                if existing is None or existing.id != product.id or product.sku != sku:
                    raise ValueError("SKU und fortzusetzendes Hub-Produkt passen nicht zusammen.")
                variant = repo.get_default_variant(product.id)
                if variant is None:
                    raise ValueError("Das Hub-Produkt hat keine Standardvariante.")
                if product.name != name or product.product_type != product_type or (product.brand_name or "") != brand_name or variant.weight_grams != weight_grams:
                    raise ValueError("Produktentwurf wurde geaendert.")
                self._verify_resume_price(repo, variant, price_gross, tax_rate)
                return product, variant, "reused"
            if existing is not None:
                raise ValueError(
                    f"SKU {sku} existiert bereits im Product Hub. "
                    "Bitte das bestehende Produkt öffnen."
                )

            product, variant = repo.create_product(
                sku=sku,
                name=name,
                status="draft",
                product_type=product_type,
                brand_name=brand_name,
                category=category,
                stock_enabled=product_type != "digital",
            )
            product.active = False
            variant.active = False
            if weight_grams is not None:
                variant.weight_grams = weight_grams
            price_list = repo.get_price_list_by_code("RETAIL_EUR")
            if price_list is None:
                raise RuntimeError("Preisliste RETAIL_EUR fehlt im Product Hub.")
            divisor = Decimal(1) + tax_rate / Decimal(100)
            net = (price_gross / divisor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            repo.set_price(
                variant.id,
                price_list_id=price_list.id,
                currency="EUR",
                net_amount=net,
                gross_amount=price_gross,
                tax_rate=tax_rate,
                source="onboarding_wizard",
            )
            repo.record_audit(
                actor_type="user",
                actor_id="product-onboarding-wizard",
                source="product_hub_web",
                entity_type="product",
                entity_id=product.id,
                action="create",
                changed_fields=["sku", "name", "product_type", "price"],
                after_data={"sku": sku, "name": name, "product_type": product_type},
            )
            return product, variant, "created"

    @staticmethod
    def _verify_resume_price(
        repo: ProductHubRepository, variant: ProductVariant,
        price_gross: Decimal, tax_rate: Decimal,
    ) -> None:
        price_list = repo.get_price_list_by_code("RETAIL_EUR")
        current = next(
            (p for p in repo.list_prices(variant.id) if price_list and p.price_list_id == price_list.id),
            None,
        )
        if current is None or current.gross_amount != price_gross or current.tax_rate != tax_rate:
            raise ValueError("Preis oder Steuersatz weicht vom gespeicherten Entwurf ab.")

    def _existing_mapping(
        self, *, channel: str, entity_type: str, internal_id: uuid.UUID
    ) -> ChannelMapping | None:
        repo = ProductHubRepository(self._session_factory)
        return next(
            (
                row
                for row in repo.list_channel_mappings(
                    entity_type=entity_type, internal_entity_id=internal_id
                )
                if row.channel == channel
            ),
            None,
        )

    def _ensure_sevdesk(
        self,
        *,
        product_id: uuid.UUID,
        variant_id: uuid.UUID,
        sku: str,
        name: str,
        product_type: str,
        price_gross: Decimal,
        tax_rate: Decimal,
        category_id: str,
        category_name: str,
    ) -> ChannelOnboardingResult:
        mapping = self._existing_mapping(
            channel="sevdesk", entity_type="variant", internal_id=variant_id
        )
        if not self._sevdesk_configured:
            return ChannelOnboardingResult(
                "sevdesk", "error", message="sevDesk-Zugangsdaten fehlen."
            )
        if not category_id.strip():
            return ChannelOnboardingResult(
                "sevdesk", "blocked", message="sevDesk-Kategorie für Artikelprojektion erforderlich."
            )
        if not self._sevdesk_tenant_id or not self._sevdesk_unity_id or not self._sevdesk_gross_verified():
            return ChannelOnboardingResult("sevdesk", "blocked", message="Mandant, Einheit und Bruttopreisvertrag müssen bestätigt sein.")
        try:
            # Check fresh tenant evidence before any create. A configured ID is
            # not proof that the current credential belongs to that tenant.
            confirmed_category_name = self._sevdesk.verify_onboarding_scope(
                expected_tenant=self._sevdesk_tenant_id, unity_id=self._sevdesk_unity_id,
                category_id=category_id)
            if category_name and confirmed_category_name != category_name:
                raise ValueError("sevDesk category changed; review the approved category")
            if not price_gross.is_finite() or price_gross < 0 or price_gross != price_gross.quantize(Decimal("0.01")):
                raise ValueError("Unsupported gross price precision")
            if not tax_rate.is_finite() or not 0 <= tax_rate <= 100:
                raise ValueError("Invalid tax rate")
            # Receipt text is an explicit short category marker for new parts;
            # the separate reviewed master projection can replace it with Wix
            # receipt text after that tenant's text contract has been enabled.
            text = f"[{confirmed_category_name}]"
            if self._sevdesk_receipt_text_verified():
                parent_mapping = self._existing_mapping(channel="wix", entity_type="product", internal_id=product_id)
                raw_source = self._wix_details.get_product_raw(parent_mapping.external_id) if parent_mapping else None
                if raw_source is None:
                    raise RuntimeError("Wix receipt text source unavailable")
                text = part_receipt_text(raw_source, fallback=text)
            desired = {"name": name, "partNumber": sku, "text": text,
                       "priceGross": format(price_gross.normalize(), "f"),
                       "taxRate": format(tax_rate.normalize(), "f"),
                       "category": category_id, "unity": self._sevdesk_unity_id}
            part = self._sevdesk.find_unique_part_by_sku(sku)
            state = "reused"
            if mapping is not None:
                if part is None or part.id != mapping.external_id:
                    raise RuntimeError("sevDesk-Zuordnung stimmt nicht mit eindeutiger SKU ueberein.")
                state = "synced"
            if part is None:
                if not self._claim_sevdesk_create(variant_id):
                    return ChannelOnboardingResult(
                        "sevdesk", "blocked",
                        message="Ausgang der letzten Anlage ungeklärt. Artikel in sevDesk prüfen.",
                    )
                payload: dict[str, object] = {
                    "name": name, "partNumber": sku, "text": text,
                    "internalComment": "Angelegt im XW Product Hub",
                    "priceGross": float(price_gross), "taxRate": float(tax_rate),
                    "unity": {"id": self._sevdesk_unity_id, "objectName": "Unity"},
                    "category": {"id": category_id, "objectName": "Category"},
                    "stockEnabled": product_type != "digital", "stock": 0, "status": 100,
                }
                part = self._sevdesk.create_part(payload)
                state = "created"
            confirmed = self._sevdesk.find_unique_part_by_sku(sku)
            if confirmed is None or confirmed.id != part.id:
                raise RuntimeError("sevDesk-Artikelidentitaet nicht bestaetigt.")
            actual = self._sevdesk.get_part_raw_strict(confirmed.id)
            if str(actual.get("id")) != confirmed.id or _reference_id(actual.get("sevClient")) != self._sevdesk_tenant_id:
                raise RuntimeError("sevDesk article or tenant identity mismatch")
            if not isinstance(actual.get("partNumber"), str) or actual["partNumber"].casefold() != sku.casefold():
                raise RuntimeError("sevDesk article SKU mismatch")
            mismatches = _part_field_mismatches(desired, actual)
            with session_scope(self._session_factory) as session:
                repo = ProductHubRepository(session)
                part_mapping = repo.assign_sevdesk_part_to_variant(
                    product_id=product_id, variant_id=variant_id, part_id=confirmed.id
                )
                part_mapping.sync_status = "conflict" if mismatches else "synced"
                part_mapping.last_pulled_at = datetime.datetime.now(datetime.UTC)
                if not mismatches:
                    part_mapping.last_success_at = part_mapping.last_pulled_at
                variant = repo.get_variant(variant_id)
                if variant is not None:
                    attributes = dict(variant.attributes)
                    attributes.pop("sevdesk_create_pending", None)
                    attributes["sevdesk_onboarding_contract"] = {
                        "tenant": self._sevdesk_tenant_id, "part_id": confirmed.id,
                        "category": category_id, "unity": self._sevdesk_unity_id,
                        "taxRate": desired["taxRate"], "desired_fields": desired,
                        "confirmed_fields": {k: v for k, v in desired.items() if k not in mismatches},
                        "review_fields": mismatches,
                    }
                    variant.attributes = attributes
                    variant.row_version += 1
            if mismatches:
                return ChannelOnboardingResult("sevdesk", "blocked", confirmed.id,
                    "Feldabweichungen", tuple(mismatches))
            return ChannelOnboardingResult("sevdesk", state, part.id)
        except Exception as exc:  # noqa: BLE001 - provider boundary; Hub draft remains resumable
            return ChannelOnboardingResult("sevdesk", "error", message=str(exc))

    def _claim_sevdesk_create(self, variant_id: uuid.UUID) -> bool:
        with session_scope(self._session_factory) as session:
            variant = session.get(ProductVariant, variant_id)
            if variant is None or variant.attributes.get("sevdesk_create_pending"):
                return False
            statement = update(ProductVariant).where(
                ProductVariant.id == variant_id, ProductVariant.row_version == variant.row_version,
            ).values(
                attributes={**variant.attributes, "sevdesk_create_pending": True},
                row_version=variant.row_version + 1,
            ).returning(ProductVariant.id)
            return session.scalar(statement) is not None

    def _claim_wix_create(self, product_id: uuid.UUID) -> bool:
        """Atomic database claim before the irreversible external request."""
        with session_scope(self._session_factory) as session:
            product = session.get(Product, product_id)
            if product is None or product.attributes.get("wix_create_pending"):
                return False
            statement = update(Product).where(
                Product.id == product_id, Product.row_version == product.row_version,
            ).values(
                attributes={**product.attributes, "wix_create_pending": True},
                row_version=product.row_version + 1,
            ).returning(Product.id)
            return session.scalar(statement) is not None

    def _clear_wix_claim(self, product_id: uuid.UUID) -> None:
        with session_scope(self._session_factory) as session:
            repo = ProductHubRepository(session)
            product = repo.get_product(product_id)
            if product is not None and product.attributes.get("wix_create_pending"):
                attributes = dict(product.attributes)
                attributes.pop("wix_create_pending")
                repo.update_product(product_id, expected_row_version=product.row_version,
                                    attributes=attributes)

    def _readback_wix_product(
        self, external_id: str, *, sku: str, name: str, product_type: str,
        price_gross: Decimal, brand_name: str, weight_grams: Decimal | None,
        version: CatalogVersion, new_parent: bool,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        raw = self._wix_details.get_product_raw(external_id)
        if raw is None or canonical_wix_id(raw.get("id")) != canonical_wix_id(external_id):
            raise RuntimeError("Wix product identity unavailable")
        if str(raw.get("name") or "").strip() != name:
            raise RuntimeError("Wix name differs from approved draft")
        if str(raw.get("productType") or "").casefold() != product_type.casefold():
            raise RuntimeError("Wix product type differs from approved draft")
        if not isinstance(raw.get("visible"), bool):
            raise RuntimeError("Wix visibility not confirmed")
        if new_parent and raw["visible"] is not False:
            raise RuntimeError("New or recovered Wix product must be hidden")
        brand = raw.get("brand")
        actual_brand = brand.get("name") if isinstance(brand, dict) else brand
        if brand_name and actual_brand != brand_name:
            raise RuntimeError("Wix brand differs from approved draft")
        variants = _raw_variants(raw)
        if version == CatalogVersion.V3:
            if raw.get("currency") != "EUR":
                raise RuntimeError("Wix EUR currency not confirmed")
            if not variants:
                raise RuntimeError("Wix complete variant matrix unavailable")
            if new_parent and (len(variants) != 1 or raw.get("options")):
                raise RuntimeError("Existing Wix product has more variants; import full parent first")
            row = _verify_variant_price(raw, variants, sku=sku, price=price_gross)
            remote_id = canonical_wix_id(row.get("id") or row.get("variantId"))
            if new_parent and row.get("choices", []) != []:
                raise RuntimeError("Wix implicit default choice not confirmed")
            if not remote_id or not isinstance(row.get("visible"), bool):
                raise RuntimeError("Wix explicit variant identity or visibility unavailable")
            if not raw.get("options") and row["visible"] != raw["visible"]:
                raise RuntimeError("Wix default visibility inconsistent with parent")
            if weight_grams is not None:
                physical = row.get("physicalProperties")
                if not isinstance(physical, dict) or physical.get("weight") != weight_for_site(raw, weight_grams):
                    raise RuntimeError("Wix shipping weight differs from approved draft")
            return raw, row, remote_id
        if version != CatalogVersion.V1:
            raise RuntimeError("Wix catalog version unavailable")
        price_data = raw.get("priceData")
        if not isinstance(price_data, dict) or price_data.get("currency") != "EUR":
            raise RuntimeError("Wix EUR currency not confirmed")
        if not isinstance(raw.get("variants"), list):
            variants = self._wix_details.query_variants_v1_strict(external_id)
        if raw.get("manageVariants") is not False or raw.get("productOptions") or len(variants) > 1:
            raise RuntimeError("Wix V1 managed variant requires full catalogue import")
        _verify_variant_price(raw, [], sku=sku, price=price_gross)
        if weight_grams is not None:
            currency, unit = self._wix_details.get_store_locale()
            expected = weight_for_site({"physicalProperties": {"weightMeasurementUnitInfo": {"weightMeasurementUnit": unit}}}, weight_grams)
            if currency != "EUR" or raw.get("weight") != expected:
                raise RuntimeError("Wix V1 shipping weight differs from approved draft")
        row = variants[0] if variants else raw
        remote_id = canonical_wix_id(row.get("id")) if variants else ""
        if variants and _raw_variant_sku(row) and _raw_variant_sku(row) != sku:
            raise RuntimeError("Wix V1 default SKU differs")
        return raw, row, remote_id

    def _prepare_precreate_sales_pdf(self, product_id: uuid.UUID, variant_id: uuid.UUID) -> str:
        """Upload an explicitly assigned, pinned sales PDF before any digital create.

        Persist the upload claim before transport and the identity immediately after
        response. An ambiguous upload is never automatically repeated.
        """
        repo = ProductHubRepository(self._session_factory)
        variant = repo.get_variant(variant_id)
        if variant is None or variant.product_id != product_id:
            raise ValueError("Digital draft variant unavailable")
        assets = [asset for asset in repo.list_assets(product_id)
                  if asset.role == "SALES_PDF" and asset.variant_id == variant_id]
        if len(assets) != 1:
            raise ValueError("Select exactly one private sales PDF for this variant before Wix creation")
        asset = assets[0]
        witness = sales_pdf_witness(asset, variant_id=variant_id)
        pending = variant.attributes.get("wix_precreate_upload")
        if isinstance(pending, dict):
            if pending.get("witness") != witness:
                raise ValueError("Reviewed sales PDF changed after upload claim")
            identity = pending.get("file_id")
            if not isinstance(identity, str) or not identity:
                raise ValueError("Private upload outcome unknown; review before retry")
        else:
            data = load_sales_pdf(asset, witness)
            marker = {"witness": witness, "file_id": None}
            repo.update_variant(variant.id, expected_row_version=variant.row_version,
                attributes={**variant.attributes, "wix_precreate_upload": marker})
            identity = self._wix_details.upload_reviewed_media(content=data,
                filename=asset.original_filename or "sales.pdf", mime_type="application/pdf",
                private=True, correlation_id=str(variant.id))
            current = repo.get_variant(variant.id)
            if current is None or current.attributes.get("wix_precreate_upload") != marker:
                raise ValueError("Private upload claim changed")
            repo.update_variant(current.id, expected_row_version=current.row_version,
                attributes={**current.attributes, "wix_precreate_upload": {**marker, "file_id": identity}})
        descriptor = self._wix_details.get_media_descriptor(identity)
        if not verify_uploaded_file(descriptor, identity=identity, size=witness["size"],
                                    private=True, media_type="DOCUMENT"):
            raise ValueError("Private sales PDF descriptor not yet confirmed")
        return identity

    @staticmethod
    def _confirmed_precreate_file(row: dict[str, Any], variant: ProductVariant) -> bool:
        marker = variant.attributes.get("wix_precreate_upload")
        props = row.get("digitalProperties")
        current = props.get("digitalFile") if isinstance(props, dict) else None
        return bool(isinstance(marker, dict) and marker.get("file_id") and
                    isinstance(current, dict) and current.get("id") == marker["file_id"])

    def _ensure_wix(
        self,
        *,
        product_id: uuid.UUID,
        sku: str,
        name: str,
        product_type: str,
        price_gross: Decimal,
        brand_name: str,
        weight_grams: Decimal | None,
    ) -> ChannelOnboardingResult:
        mapping = self._existing_mapping(
            channel="wix", entity_type="product", internal_id=product_id
        )
        if not self._wix_details.has_credentials():
            return ChannelOnboardingResult("wix", "error", message="Wix-Zugangsdaten fehlen.")
        try:
            version = self._wix_details.detect_catalog_version()
            if version == CatalogVersion.UNKNOWN:
                raise RuntimeError("Wix catalog version unavailable")
            state = "synced" if mapping is not None else "reused"
            if mapping is not None:
                external_id = mapping.external_id
            else:
                matches: list[_WixProduct] = [
                    row for row in self._wix_catalog.list_products(include_hidden=True, strict=True)
                    if sku.casefold() in {value.strip().casefold() for value in row.all_skus}
                    and row.id.strip()
                ]
                if len(matches) > 1:
                    raise ValueError(f"Mehrere Wix-Produkte haben die SKU {sku}.")
                if matches:
                    external_id = matches[0].id.strip()
                else:
                    if version == CatalogVersion.V1 and product_type == "digital":
                        raise RuntimeError("Wix V1: Digitalprodukt in Wix anlegen und hier fortsetzen.")
                    currency, weight_unit = self._wix_details.get_store_locale()
                    if currency != "EUR":
                        raise RuntimeError("Wix store currency must be EUR")
                    weight = None
                    if weight_grams is not None:
                        if product_type != "physical":
                            raise ValueError("Digital product cannot have shipping weight")
                        weight = weight_for_site({"physicalProperties": {"weightMeasurementUnitInfo": {"weightMeasurementUnit": weight_unit}}}, weight_grams)
                    file_id = None
                    if product_type == "digital":
                        default = ProductHubRepository(self._session_factory).get_default_variant(product_id)
                        if default is None:
                            raise ValueError("Digital default variant missing")
                        file_id = self._prepare_precreate_sales_pdf(product_id, default.id)
                    if not self._claim_wix_create(product_id):
                        return ChannelOnboardingResult(
                            "wix", "blocked",
                            message="Ausgang der letzten Anlage ungeklärt. In Wix prüfen und danach fortsetzen.",
                        )
                    try:
                        external_id, _version = self._wix_details.create_product(
                            name=name, sku=sku, product_type=product_type, price=str(price_gross),
                            brand_name=brand_name, weight=weight,
                            **({"digital_file_id": file_id} if file_id else {}),
                        )
                    except WixProductCreateError as exc:
                        if exc.status_code in {400, 401, 403, 404, 422}:
                            self._clear_wix_claim(product_id)
                        raise
                    state = "created"
            raw, row, remote_variant_id = self._readback_wix_product(
                external_id, sku=sku, name=name, product_type=product_type, price_gross=price_gross,
                brand_name=brand_name, weight_grams=weight_grams, version=version, new_parent=mapping is None,
            )
            with session_scope(self._session_factory) as session:
                repo = ProductHubRepository(session)
                product = repo.get_product(product_id)
                if product is None:
                    raise RuntimeError("Lokaler Entwurf fehlt.")
                if mapping is None and product_type == "digital":
                    default = repo.get_default_variant(product_id)
                    if default is None or not self._confirmed_precreate_file(row, default):
                        raise ValueError("Wix digital file does not match the reviewed upload")
                if mapping is None:
                    repo.create_channel_mapping(
                        channel="wix", entity_type="product", internal_entity_id=product_id,
                        external_id=external_id, sync_status="synced",
                    )
                attributes = dict(product.attributes)
                attributes.pop("wix_create_pending", None)
                repo.update_product(
                    product_id, expected_row_version=product.row_version,
                    active=raw["visible"], attributes=attributes,
                )
                default_variant = repo.get_default_variant(product_id)
                if default_variant is None:
                    raise RuntimeError("Local default variant missing")
                existing = [m for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=default_variant.id) if m.channel == "wix"]
                if existing:
                    if len(existing) != 1 or canonical_wix_id(existing[0].external_id) != remote_variant_id or canonical_wix_id(existing[0].external_parent_id) != canonical_wix_id(external_id):
                        raise ValueError("Existing default Wix variant mapping changed; no reassignment")
                elif remote_variant_id:
                    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=default_variant.id,
                        external_id=remote_variant_id, external_parent_id=canonical_wix_id(external_id), sync_status="synced")
                variant_attrs = {**default_variant.attributes, "wix_variant_identity_confirmed": bool(remote_variant_id)}
                if product_type == "digital":
                    variant_attrs.update(digital_variant_evidence(row))
                    variant_attrs.pop("wix_precreate_upload", None)
                repo.update_variant(default_variant.id, expected_row_version=default_variant.row_version,
                    active=row.get("visible", raw["visible"]) if version == CatalogVersion.V3 else raw["visible"], attributes=variant_attrs)
            return ChannelOnboardingResult("wix", state, external_id)
        except Exception as exc:  # noqa: BLE001 - provider boundary
            return ChannelOnboardingResult("wix", "error", message=str(exc))




def part_receipt_text(raw: dict[str, Any], *, fallback: str) -> str:
    from xw_office.services.product_hub.wix_catalog_edit import plain_description
    description = plain_description(raw)
    text = next((line.strip() for line in (description or "").splitlines() if line.strip()), "")
    return text if text and len(text) <= 200 else fallback

def _reference_id(value: object) -> str:
    return str(value.get("id") or "") if isinstance(value, dict) else ""


def _part_field_mismatches(desired: dict[str, str], actual: dict[str, Any]) -> list[str]:
    result = []
    for field, expected in desired.items():
        value = actual.get(field)
        if field in {"category", "unity"}:
            equal = _reference_id(value) == expected
        elif field in {"priceGross", "taxRate"}:
            try:
                number = Decimal(str(value))
                equal = number.is_finite() and number == Decimal(expected)
            except ArithmeticError:
                equal = False
        elif field == "partNumber":
            equal = isinstance(value, str) and value.casefold() == expected.casefold()
        else:
            equal = isinstance(value, str) and value == expected
        if not equal:
            result.append(field)
    return result

def _raw_variants(raw: dict[str, Any]) -> list[dict[str, Any]]:
    rows = raw.get("variants")
    if not isinstance(rows, list):
        info = raw.get("variantsInfo")
        rows = info.get("variants") if isinstance(info, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _variant_price(row: dict[str, Any]) -> Decimal | None:
    nested = row.get("variant")
    if isinstance(nested, dict):
        row = nested
    value = row.get("price")
    if isinstance(value, dict):
        actual = value.get("actualPrice")
        value = actual.get("amount") if isinstance(actual, dict) else None
    if value is None:
        price_data = row.get("priceData")
        value = price_data.get("price") if isinstance(price_data, dict) else None
    try:
        return Decimal(str(value)) if value is not None else None
    except ArithmeticError:
        return None


def _dict_variant_visible(row: dict[str, Any]) -> bool:
    nested = row.get("variant")
    return isinstance(nested, dict) and nested.get("visible") is True


def _raw_variant_sku(row: dict[str, Any]) -> str:
    nested = row.get("variant")
    return normalize_sku(str(row.get("sku") or (nested.get("sku") if isinstance(nested, dict) else "") or ""))


def _verify_variant_price(
    raw: dict[str, Any], variants: list[dict[str, Any]], *, sku: str, price: Decimal,
) -> dict[str, Any]:
    rows = variants or [raw]
    matches = [row for row in rows if _raw_variant_sku(row) == normalize_sku(sku)]
    if len(matches) != 1:
        raise RuntimeError("Wix hat keine eindeutige SKU bestätigt.")
    actual = _variant_price(matches[0])
    if actual is None or not actual.is_finite() or actual != price:
        raise RuntimeError("Wix-Verkaufspreis weicht vom freigegebenen Entwurf ab.")
    return matches[0]


__all__ = [
    "ChannelOnboardingResult",
    "ProductOnboardingResult",
    "VariantOnboardingResult",
    "ProductOnboardingService",
]
