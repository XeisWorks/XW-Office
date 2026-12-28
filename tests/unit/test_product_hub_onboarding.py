from __future__ import annotations

import uuid
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub import PriceList
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.onboarding import ProductOnboardingService
from xw_office.services.sevdesk.part_client import SevdeskPart
from xw_office.services.wix.product_details_client import CatalogVersion


class FakeParts:
    def __init__(self) -> None:
        self.parts: dict[str, SevdeskPart] = {}
        self.fail_create = False
        self.raw: dict[str, dict] = {}
        self.tenant_ok = True
        self.mismatch_field = ""
        self.fail_after_create = False

    def verify_onboarding_scope(self, *, expected_tenant, unity_id, category_id):
        assert expected_tenant == "42" and unity_id == "9" and category_id == "7"
        if not self.tenant_ok:
            raise ValueError("Wrong tenant")
        return "Noten"

    def get_part_raw_strict(self, part_id):
        raw = dict(self.raw[part_id])
        if self.mismatch_field:
            raw[self.mismatch_field] = None
        return raw

    def list_part_categories(self) -> list[dict[str, str]]:
        return [{"id": "7", "name": "Noten"}]

    def find_part_by_sku(self, sku: str, *, strict: bool = False) -> SevdeskPart | None:
        return self.parts.get(sku)

    def find_unique_part_by_sku(self, sku):
        return self.parts.get(sku)

    def create_part(self, payload: dict[str, object]) -> SevdeskPart:
        if self.fail_create:
            raise RuntimeError("sevDesk test failure")
        sku = str(payload["partNumber"])
        part = SevdeskPart(id=f"sev-{len(self.parts) + 1}", sku=sku, name=str(payload["name"]))
        self.parts[sku] = part
        self.raw[part.id] = {**payload, "id": part.id, "sevClient": {"id": "42"}}
        if self.fail_after_create:
            raise RuntimeError("Timeout after sevDesk creation")
        return part


class FakeWixCatalog:
    def __init__(self) -> None:
        self.products: list[SimpleNamespace] = []

    def list_products(self, *, include_hidden: bool = False, strict: bool = False):
        assert include_hidden is True
        return list(self.products)


class FakeWixDetails:
    def __init__(self, catalog: FakeWixCatalog) -> None:
        self.catalog = catalog
        self.fail_create = False
        self.fail_after_create = False
        self.create_calls = 0
        self.fail_readback = False
        self.variant_patch_calls = 0
        self.fail_variant_patch = False
        self.fail_after_variant_patch = False
        self.currency = "EUR"
        self.weight_unit = "KG"
        self.corrupt_create = ""
        self.uploads = {}
        self.fail_upload = False

    def has_credentials(self) -> bool:
        return True

    def detect_catalog_version(self):
        return CatalogVersion.V3

    def get_product_raw(self, product_id):
        if self.fail_readback:
            return None
        return next((deepcopy(p.raw) for p in self.catalog.products if p.id == product_id), None)

    def get_store_locale(self):
        return self.currency, self.weight_unit

    def create_product(self, *, name: str, sku: str, product_type: str, price: str, brand_name: str = "", weight: float | None = None, digital_file_id: str | None = None):
        self.create_calls += 1
        if self.fail_create:
            raise RuntimeError("Wix test failure")
        product_id = f"wix-{len(self.catalog.products) + 1}"
        raw = {
            "id": product_id, "name": name, "productType": product_type.upper(), "visible": False,
            "revision": "1", "currency": self.currency, "options": [], "brand": {"name": brand_name},
            "physicalProperties": {"weightMeasurementUnitInfo": {"weightMeasurementUnit": self.weight_unit}},
            "variantsInfo": {"variants": [
                {"id": "variant-1", "sku": sku, "visible": False, "choices": [], "price": {"actualPrice": {"amount": price}}, "physicalProperties": {"weight": weight} if weight is not None else {}}
            ]},
        }
        if product_type == "digital":
            assert digital_file_id
            raw["variantsInfo"]["variants"][0]["digitalProperties"] = {"digitalFile": {"id": digital_file_id}}
        if self.corrupt_create == "variant_id":
            raw["variantsInfo"]["variants"][0].pop("id")
        elif self.corrupt_create == "brand":
            raw["brand"]["name"] = "Wrong brand"
        elif self.corrupt_create == "weight":
            raw["variantsInfo"]["variants"][0]["physicalProperties"]["weight"] = 0
        elif self.corrupt_create == "currency":
            raw["currency"] = "USD"
        elif self.corrupt_create == "visibility":
            raw["visible"] = True
            raw["variantsInfo"]["variants"][0]["visible"] = True
        self.catalog.products.append(SimpleNamespace(id=product_id, all_skus=(sku,), raw=raw))
        if self.fail_after_create:
            raise RuntimeError("Timeout after remote success")
        return product_id, CatalogVersion.V3

    def upload_reviewed_media(self, *, content, filename, mime_type, private, correlation_id):
        assert private and mime_type == "application/pdf"
        identity = f"private-{len(self.uploads)+1}.pdf"
        self.uploads[identity] = len(content)
        if self.fail_upload:
            raise RuntimeError("Timeout after upload")
        return identity

    def get_media_descriptor(self, identity):
        return {"id":identity,"private":True,"mediaType":"DOCUMENT","operationStatus":"READY","sizeInBytes":str(self.uploads[identity])}

    def patch_reviewed_variant_matrix(self, product_id, *, revision, options, variants):
        self.variant_patch_calls += 1
        if self.fail_variant_patch:
            raise RuntimeError("Timeout before patch")
        product = next(p for p in self.catalog.products if p.id == product_id)
        assert revision == product.raw["revision"]
        options, variants = deepcopy(options), deepcopy(variants)
        for i, option in enumerate(options):
            option.setdefault("id", f"option-{i+1}")
            for j, choice in enumerate(option["choicesSettings"]["choices"]):
                choice.setdefault("choiceId", f"choice-{j+1}")
        for i, variant in enumerate(variants):
            variant.setdefault("id", f"variant-{i+1}")
        product.raw.update(options=options, variantsInfo={"variants": variants}, revision=str(int(revision)+1))
        product.all_skus = tuple(v["sku"] for v in variants)
        if self.fail_after_variant_patch:
            raise RuntimeError("Timeout after patch")


def _service(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'onboarding.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    with factory() as session:
        session.add(PriceList(id=uuid.uuid4(), code="RETAIL_EUR", name="Retail EUR"))
        session.commit()
    parts = FakeParts()
    wix_catalog = FakeWixCatalog()
    wix_details = FakeWixDetails(wix_catalog)
    service = ProductOnboardingService(
        factory,
        sevdesk_parts=parts,  # type: ignore[arg-type]
        wix_catalog=wix_catalog,  # type: ignore[arg-type]
        wix_details=wix_details,  # type: ignore[arg-type]
        sevdesk_configured=True, sevdesk_tenant_id="42", sevdesk_unity_id="9",
        sevdesk_gross_verified=lambda: True,
    )
    return service, factory, parts, wix_catalog, wix_details


def _onboard(service: ProductOnboardingService, **overrides):
    values = {
        "sku": "xw-new-1",
        "name": "Neues Produkt",
        "product_type": "physical",
        "price_gross": Decimal("19.90"),
        "tax_rate": Decimal(10),
        "sevdesk_category_id": "7",
        "sevdesk_category_name": "Noten",
    }
    values.update(overrides)
    return service.onboard(**values)


def test_onboarding_creates_hub_price_and_both_channel_mappings(tmp_path: Path) -> None:
    service, factory, parts, wix_catalog, _details = _service(tmp_path)

    result = _onboard(service)

    assert result.complete is True
    assert [item.state for item in result.channels] == ["created", "created"]
    assert "XW-NEW-1" in parts.parts
    assert wix_catalog.products[0].all_skus == ("XW-NEW-1",)
    repo = ProductHubRepository(factory)
    product = repo.get_product(result.product_id)
    variant = repo.get_default_variant(result.product_id)
    assert product is not None and product.status == "draft"
    assert variant is not None
    prices = repo.list_prices(variant.id)
    assert prices[0].gross_amount == Decimal("19.9000")
    product_channels = repo.list_channel_mappings(
        entity_type="product", internal_entity_id=product.id
    )
    variant_channels = repo.list_channel_mappings(
        entity_type="variant", internal_entity_id=variant.id
    )
    assert {item.channel for item in product_channels} == {"wix"}
    assert {item.channel for item in variant_channels} == {"wix", "sevdesk"}
    mapping = next(m for m in variant_channels if m.channel == "wix")
    assert mapping.external_id == "variant-1" and mapping.external_parent_id == "wix-1"
    assert not variant.active


def test_partial_failure_can_resume_without_duplicate_hub_or_sevdesk(tmp_path: Path) -> None:
    service, factory, parts, wix_catalog, wix_details = _service(tmp_path)
    wix_details.fail_after_create = True

    first = _onboard(service)
    assert first.complete is False
    assert first.channels[0].state == "error"
    assert first.channels[1].state == "blocked"
    assert not parts.parts
    assert len(wix_catalog.products) == 1

    wix_details.fail_after_create = False
    resumed = _onboard(service, resume_product_id=first.product_id)
    assert resumed.complete
    assert resumed.product_id == first.product_id
    assert resumed.channels[0].state == "reused"
    assert wix_details.create_calls == 1
    assert len(parts.parts) == 1
    assert len(wix_catalog.products) == 1
    assert len(ProductHubRepository(factory).list_products()) == 1


def test_unknown_create_outcome_without_remote_match_does_not_retry(tmp_path: Path) -> None:
    service, factory, parts, wix_catalog, wix_details = _service(tmp_path)
    wix_details.fail_create = True
    first = _onboard(service)
    wix_details.fail_create = False
    resumed = _onboard(service, resume_product_id=first.product_id)
    assert resumed.channels[0].state == "blocked"
    assert resumed.channels[1].state == "blocked"
    assert wix_details.create_calls == 1
    assert not parts.parts and not wix_catalog.products
    product = ProductHubRepository(factory).get_product(first.product_id)
    assert product is not None and not product.active
    assert product.attributes["wix_create_pending"] is True


def test_missing_category_only_blocks_sevdesk(tmp_path: Path) -> None:
    service, _factory, parts, wix_catalog, _details = _service(tmp_path)
    first = _onboard(service, sevdesk_category_id="")
    assert [item.state for item in first.channels] == ["created", "blocked"]
    assert len(wix_catalog.products) == 1 and not parts.parts
    resumed = _onboard(service, resume_product_id=first.product_id)
    assert resumed.complete
    assert len(wix_catalog.products) == 1 and len(parts.parts) == 1


def test_failed_wix_readback_prevents_sevdesk(tmp_path: Path) -> None:
    service, factory, parts, _catalog, wix_details = _service(tmp_path)
    wix_details.fail_readback = True
    first = _onboard(service)
    assert not first.complete and not parts.parts
    repo = ProductHubRepository(factory)
    assert not repo.list_channel_mappings(entity_type="product", internal_entity_id=first.product_id)
    wix_details.fail_readback = False
    assert _onboard(service, resume_product_id=first.product_id).complete
    assert wix_details.create_calls == 1


def test_existing_sku_requires_explicit_resume_product_id(tmp_path: Path) -> None:
    service, _factory, _parts, _wix_catalog, _wix_details = _service(tmp_path)
    _onboard(service)

    try:
        _onboard(service)
    except ValueError as exc:
        assert "existiert bereits" in str(exc)
    else:
        raise AssertionError("duplicate onboarding must fail")


def test_variant_onboarding_keeps_parent_and_creates_both_channel_rows(tmp_path: Path) -> None:
    service, factory, parts, wix_catalog, _details = _service(tmp_path)
    parent = _onboard(service)

    result = service.onboard_variant(
        product_id=parent.product_id,
        sku="XW-NEW-1-KB",
        name="Kleine Besetzung",
        option_name="Besetzung",
        option_value="Kleine Besetzung",
        existing_default_option_value="7-stimmig",
        price_gross=Decimal("24.90"),
        tax_rate=Decimal(10),
        sevdesk_category_id="7",
        sevdesk_category_name="Noten",
    )

    assert result.complete is True
    assert len(ProductHubRepository(factory).list_products()) == 1
    variants = ProductHubRepository(factory).list_variants(parent.product_id)
    assert len(variants) == 2
    assert variants[0].option_values == {"Besetzung": "7-stimmig"}
    assert variants[1].option_values == {"Besetzung": "Kleine Besetzung"}
    assert "XW-NEW-1-KB" in parts.parts
    assert wix_catalog.products[0].all_skus == ("XW-NEW-1", "XW-NEW-1-KB")


def test_resume_cannot_change_approved_price(tmp_path):
    import pytest
    service, _factory, parts, _catalog, _details = _service(tmp_path)
    first = _onboard(service, sevdesk_category_id="")
    with pytest.raises(ValueError, match="Preis"):
        _onboard(service, resume_product_id=first.product_id, price_gross=Decimal("99.99"))
    assert not parts.parts

def test_durable_onboarding_queue_reconciles_after_remote_timeout(tmp_path):
    import datetime
    from xw_office.services.product_hub.onboarding_queue import OnboardingQueue, EVENT_TYPE
    from xw_office.services.product_hub.outbox_worker import OutboxWorker
    from xw_office.models.product_hub_sync import OutboxEvent
    service, factory, parts, catalog, details = _service(tmp_path)
    queue = OnboardingQueue(factory, service=service, write_enabled=lambda: True)
    values = dict(sku="XW-QUEUE", name="Queued", product_type="physical", price_gross=Decimal("19.90"),
                  tax_rate=Decimal(10), sevdesk_category_id="7", sevdesk_category_name="Noten")
    submitted = queue.submit(**values)
    event_id = uuid.UUID(submitted["event_id"])
    assert submitted["hub_state"] == "queued"
    assert queue.submit(**values)["event_id"] == str(event_id)
    assert not catalog.products and not parts.parts
    assert not ProductHubRepository(factory).get_product(uuid.UUID(submitted["product_id"])).active
    with factory() as session:
        assert session.query(OutboxEvent).filter_by(event_type=EVENT_TYPE).count() == 1
    details.fail_after_create = True
    worker = OutboxWorker(factory, base_delay=datetime.timedelta(0))
    worker.register_handler(EVENT_TYPE, queue.dispatch)
    assert worker.process_once(registered_only=True).failed == 1
    assert queue.status(event_id)["hub_state"] == "retrying"
    assert len(catalog.products) == 1 and not parts.parts
    details.fail_after_create = False
    restarted = OnboardingQueue(factory, service=service, write_enabled=lambda: True)
    worker = OutboxWorker(factory, base_delay=datetime.timedelta(0))
    worker.register_handler(EVENT_TYPE, restarted.dispatch)
    assert worker.process_once(registered_only=True).processed == 1
    assert restarted.status(event_id)["complete"]
    assert details.create_calls == 1 and len(parts.parts) == 1

@pytest.mark.parametrize("product_type", ["physical", "digital"])
def test_durable_variant_queue_does_not_dispatch_before_worker(tmp_path, product_type, monkeypatch):
    from xw_office.services.product_hub.onboarding_queue import OnboardingQueue, EVENT_TYPE
    from xw_office.services.product_hub.outbox_worker import OutboxWorker
    import pytest
    service, factory, parts, catalog, details = _service(tmp_path)
    parent = _onboard(service, product_type=product_type)
    if product_type == "digital":
        _attach_sales(factory, parent, monkeypatch)
        parent = _onboard(service, product_type=product_type, resume_product_id=parent.product_id)
    queue = OnboardingQueue(factory, service=service, write_enabled=lambda: True)
    values = dict(product_id=parent.product_id, sku="XW-QUEUE-V", name="Small arrangement",
                  option_name="Besetzung", option_value="Klein", existing_default_option_value="Gross",
                  price_gross=Decimal("12.90"), tax_rate=Decimal(10), sevdesk_category_id="7",
                  sevdesk_category_name="Noten")
    job = queue.submit(**values)
    assert len(catalog.products[0].all_skus) == 1 and len(parts.parts) == 1
    assert queue.submit(**values)["event_id"] == job["event_id"]
    with pytest.raises(ValueError, match="different onboarding"):
        queue.submit(**{**values, "price_gross": Decimal("14.90")})
    assert job["digital_file_pending"] == (product_type == "digital")
    if product_type == "digital":
        _attach_sales(factory, SimpleNamespace(product_id=uuid.UUID(job["product_id"]), variant_id=uuid.UUID(job["variant_id"])), monkeypatch)
    worker = OutboxWorker(factory)
    worker.register_handler(EVENT_TYPE, queue.dispatch)
    assert worker.process_once(registered_only=True).processed == 1
    status = queue.status(uuid.UUID(job["event_id"]))
    assert status["complete"]
    assert status["digital_file_pending"] is False
    assert len(catalog.products[0].all_skus) == 2 and len(parts.parts) == 2

def test_retry_exhausted_onboarding_keeps_provider_claim_and_exact_payload(tmp_path):
    import datetime
    import pytest
    from xw_office.models.product_hub_sync import OutboxEvent
    from xw_office.services.product_hub.onboarding_queue import OnboardingQueue, EVENT_TYPE
    from xw_office.services.product_hub.outbox_worker import OutboxWorker, DEFAULT_MAX_ATTEMPTS
    service, factory, parts, catalog, details = _service(tmp_path)
    queue = OnboardingQueue(factory, service=service, write_enabled=lambda: True)
    job = queue.submit(sku="XW-REVIEW", name="Review", product_type="physical",
        price_gross=Decimal("19.90"), tax_rate=Decimal(10), sevdesk_category_id="7")
    event_id = uuid.UUID(job["event_id"])
    with pytest.raises(ValueError, match="not awaiting review"):
        queue.retry_reviewed(event_id)
    details.fail_after_create = True
    worker = OutboxWorker(factory, base_delay=datetime.timedelta(0))
    worker.register_handler(EVENT_TYPE, queue.dispatch)
    assert worker.process_once(registered_only=True).failed == 1
    with factory.begin() as session:
        event = session.get(OutboxEvent, event_id)
        original_payload = dict(event.payload)
        event.attempts = DEFAULT_MAX_ATTEMPTS
    assert queue.recent()[0]["hub_state"] == "needs_review"
    product_id = uuid.UUID(job["product_id"])
    assert ProductHubRepository(factory).get_product(product_id).attributes["wix_create_pending"]
    assert queue.retry_reviewed(event_id)["event_id"] == str(event_id)
    assert ProductHubRepository(factory).get_product(product_id).attributes["wix_create_pending"]
    with factory() as session:
        assert session.get(OutboxEvent, event_id).payload == original_payload
    details.fail_after_create = False
    assert worker.process_once(registered_only=True).processed == 1
    assert queue.status(event_id)["complete"]
    assert details.create_calls == 1 and len(catalog.products) == 1 and len(parts.parts) == 1

def test_draft_submission_atomically_reserves_all_variants_source_and_jobs(tmp_path):
    import pytest
    from xw_office.repositories.product_hub_drafts import ProductDraftRepository
    from xw_office.repositories.product_hub import OptimisticLockError
    from xw_office.services.product_hub.draft_submission import DraftSubmissionService
    from xw_office.services.product_hub.onboarding_queue import OnboardingQueue, EVENT_TYPE
    from xw_office.services.product_hub.onedrive import OneDriveItem
    from xw_office.services.product_hub.outbox_worker import OutboxWorker
    from xw_office.models.product_hub_sync import OutboxEvent
    service, factory, parts, catalog, details = _service(tmp_path)
    drafts = ProductDraftRepository(factory)
    draft = drafts.create(data={"title_full": "Cabernet", "description": "Editorial draft",
        "source_asset": {"provider": "onedrive", "drive_id": "drive", "item_id": "score", "etag": "v1"}})
    saved = drafts.replace_sales(draft.id, expected_row_version=1, product_type="physical",
        brand_name="XeisWorks", category="Noten", sevdesk_category_id="7", sevdesk_category_name="Noten",
        weight_grams=Decimal("100"), option_name="Besetzung", variants=[
            {"sku": "XW-DRAFT-G", "choice": "Gross", "price_gross": Decimal("19.90"), "tax_rate": Decimal(10)},
            {"sku": "XW-DRAFT-K", "choice": "Klein", "price_gross": Decimal("12.90"), "tax_rate": Decimal(10)},
        ])
    default = drafts.list_variants(draft.id)[0]
    def verify(drive, item, etag):
        assert (drive, item, etag) == ("drive", "score", "v1")
        return OneDriveItem(drive, item, "Cabernet.pdf", etag, 100)
    queue = OnboardingQueue(factory, service=service, write_enabled=lambda: True)
    submitter = DraftSubmissionService(factory, queue=queue, verify_source=verify)
    with pytest.raises(OptimisticLockError):
        submitter.submit(draft.id, expected_row_version=1, default_variant_id=default.id)
    result = submitter.submit(draft.id, expected_row_version=saved.row_version, default_variant_id=default.id)
    assert len(result["event_ids"]) == 2
    assert submitter.submit(draft.id, expected_row_version=saved.row_version, default_variant_id=default.id) == result
    assert not catalog.products and not parts.parts
    product_id = uuid.UUID(result["product_id"])
    repo = ProductHubRepository(factory)
    product = repo.get_product(product_id)
    assert not product.active and product.description in ("", None)
    assert product.attributes["onboarding_content_draft"]["description"] == "Editorial draft"
    variants = repo.list_variants(product_id)
    assert len(variants) == 2 and not any(v.active for v in variants)
    assets = repo.list_assets(product_id)
    assert len(assets) == 1 and assets[0].source_version == "v1" and not assets[0].public_share_allowed
    with pytest.raises(OptimisticLockError, match="immutable"):
        drafts.update(draft.id, expected_row_version=saved.row_version + 1, data={})
    with factory() as session:
        parent = session.get(OutboxEvent, uuid.UUID(result["event_ids"][0]))
        child = session.get(OutboxEvent, uuid.UUID(result["event_ids"][1]))
        assert child.payload["depends_on"] == str(parent.id)
        with pytest.raises(RuntimeError, match="Waiting for confirmed Wix parent"):
            queue.dispatch(child)
    worker = OutboxWorker(factory)
    worker.register_handler(EVENT_TYPE, queue.dispatch)
    assert worker.process_once(event_id=uuid.UUID(result["event_ids"][0])).processed == 1
    assert worker.process_once(event_id=uuid.UUID(result["event_ids"][1])).processed == 1
    assert details.create_calls == 1 and len(parts.parts) == 2


def test_draft_submission_conflicting_sku_rolls_back_everything(tmp_path):
    import pytest
    from xw_office.repositories.product_hub_drafts import ProductDraftRepository
    from xw_office.services.product_hub.draft_submission import DraftSubmissionService
    from xw_office.services.product_hub.onboarding_queue import OnboardingQueue
    from xw_office.models.product_hub_sync import OutboxEvent
    service, factory, parts, catalog, _details = _service(tmp_path)
    repo = ProductHubRepository(factory)
    old, _ = repo.create_product(sku="XW-TAKEN", name="Existing")
    drafts = ProductDraftRepository(factory)
    draft = drafts.create(data={"title_full": "Test"})
    saved = drafts.replace_sales(draft.id, expected_row_version=1, product_type="physical",
        brand_name="", category="", sevdesk_category_id="7", sevdesk_category_name="Noten",
        weight_grams=None, option_name="Besetzung", variants=[
            {"sku": "XW-FREE", "choice": "Gross", "price_gross": Decimal("19.90"), "tax_rate": Decimal(10)},
            {"sku": "XW-TAKEN", "choice": "Klein", "price_gross": Decimal("12.90"), "tax_rate": Decimal(10)}])
    submitter = DraftSubmissionService(factory, queue=OnboardingQueue(factory, service=service, write_enabled=lambda: True),
        verify_source=lambda *_: None)
    with pytest.raises(ValueError, match="unavailable"):
        submitter.submit(draft.id, expected_row_version=saved.row_version, default_variant_id=drafts.list_variants(draft.id)[0].id)
    assert [p.id for p in repo.list_products()] == [old.id]
    assert drafts.get(draft.id).submission == {}
    with factory() as session:
        assert session.query(OutboxEvent).count() == 0
    assert not catalog.products and not parts.parts

def test_draft_submission_rolls_back_parent_if_late_asset_validation_fails(tmp_path):
    import pytest
    from xw_office.repositories.product_hub_drafts import ProductDraftRepository
    from xw_office.services.product_hub.draft_submission import DraftSubmissionService
    from xw_office.services.product_hub.onboarding_queue import OnboardingQueue
    from xw_office.models.product_hub_sync import OutboxEvent
    service, factory, parts, catalog, _details = _service(tmp_path)
    drafts = ProductDraftRepository(factory)
    draft = drafts.create(data={"title_full":"Invalid asset","asset_references":[
        {"source_asset_id":str(uuid.uuid4()),"explicitly_selected":True}]})
    saved = drafts.replace_sales(draft.id, expected_row_version=1, product_type="physical",
        brand_name="",category="",sevdesk_category_id="7",sevdesk_category_name="Noten",
        weight_grams=None,option_name="",variants=[
            {"sku":"XW-LATE","choice":"","price_gross":Decimal("19.90"),"tax_rate":Decimal(10)}])
    submitter = DraftSubmissionService(factory, queue=OnboardingQueue(factory,service=service,write_enabled=lambda:True),
        verify_source=lambda *_: None)
    with pytest.raises(ValueError,match="Copied asset unavailable"):
        submitter.submit(draft.id,expected_row_version=saved.row_version,default_variant_id=drafts.list_variants(draft.id)[0].id)
    assert not ProductHubRepository(factory).list_products()
    assert not drafts.get(draft.id).submission
    with factory() as session:
        assert session.query(OutboxEvent).count()==0
    assert not catalog.products and not parts.parts

def test_sevdesk_field_readback_mismatch_is_not_success_and_retry_does_not_create(tmp_path):
    service, factory, parts, catalog, details = _service(tmp_path)
    parts.mismatch_field = "priceGross"
    first = _onboard(service)
    assert not first.complete and first.channels[1].state == "blocked"
    assert first.channels[1].review_fields == ("priceGross",)
    repo = ProductHubRepository(factory)
    mapping = [m for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=first.variant_id) if m.channel == "sevdesk"]
    assert len(mapping)==1 and mapping[0].sync_status=="conflict"
    contract = repo.get_variant(first.variant_id).attributes["sevdesk_onboarding_contract"]
    assert contract["desired_fields"]["priceGross"]=="19.9"
    assert "priceGross" not in contract["confirmed_fields"]
    parts.mismatch_field = ""
    resumed = _onboard(service,resume_product_id=first.product_id)
    assert resumed.complete and details.create_calls==1 and len(parts.parts)==1
    assert repo.list_channel_mappings(entity_type="variant",internal_entity_id=first.variant_id)[0].sync_status=="synced"


def test_receipt_text_rejects_foreign_wix_product_before_creating_part(tmp_path, monkeypatch):
    service, _, parts, _, details = _service(tmp_path)
    monkeypatch.setattr(service, "_sevdesk_receipt_text_verified", lambda: True)
    original = details.get_product_raw
    reads = 0

    def read_product(product_id):
        nonlocal reads
        reads += 1
        if reads == 2:
            return {"id": "foreign", "description": "Foreign product"}
        return original(product_id)

    monkeypatch.setattr(details, "get_product_raw", read_product)
    first = _onboard(service)
    assert first.channels[0].state == "created"
    assert first.channels[1].state == "error"
    assert not parts.parts
    resumed = _onboard(service, resume_product_id=first.product_id)
    assert resumed.complete
    assert details.create_calls == len(parts.parts) == 1


def test_sevdesk_tenant_mismatch_prevents_part_creation(tmp_path):
    service, _factory, parts, catalog, _details = _service(tmp_path)
    parts.tenant_ok=False
    first=_onboard(service)
    assert first.channels[0].state=="created" and first.channels[1].state=="error"
    assert not parts.parts and len(catalog.products)==1


def test_sevdesk_remote_timeout_reconciles_exact_part_without_duplicate(tmp_path):
    service, factory, parts, _catalog, details = _service(tmp_path)
    parts.fail_after_create=True
    first=_onboard(service)
    assert not first.complete and len(parts.parts)==1
    assert ProductHubRepository(factory).get_variant(first.variant_id).attributes["sevdesk_create_pending"]
    parts.fail_after_create=False
    resumed=_onboard(service,resume_product_id=first.product_id)
    assert resumed.complete and len(parts.parts)==1 and details.create_calls==1

def test_variant_patch_timeout_reconciles_exact_matrix_without_repeat(tmp_path):
    service, factory, parts, catalog, details = _service(tmp_path)
    parent = _onboard(service)
    values = dict(product_id=parent.product_id, sku="XW-KB", name="KB",
                  option_name="Besetzung", option_value="KB", existing_default_option_value="Standard",
                  price_gross=Decimal("24.90"), tax_rate=Decimal(10), weight_grams=Decimal(100),
                  sevdesk_category_id="7", sevdesk_category_name="Noten")
    details.fail_after_variant_patch = True
    first = service.onboard_variant(**values)
    assert not first.complete and "XW-KB" not in parts.parts
    details.fail_after_variant_patch = False
    second = service.onboard_variant(**values, resume_variant_id=first.variant_id)
    assert second.complete and details.variant_patch_calls == 1
    assert catalog.products[0].raw["variantsInfo"]["variants"][1]["physicalProperties"]["weight"] == 0.1
    repo = ProductHubRepository(factory)
    for variant in repo.list_variants(parent.product_id):
        assert any(m.channel == "wix" for m in repo.list_channel_mappings(entity_type="variant", internal_entity_id=variant.id))
    assert "wix_variant_add" not in repo.get_variant(first.variant_id).attributes


def test_variant_patch_unknown_outcome_never_repeats_or_changes_sibling(tmp_path):
    service, _factory, parts, _catalog, details = _service(tmp_path)
    parent = _onboard(service)
    values = dict(product_id=parent.product_id, sku="XW-KB", name="KB",
                  option_name="Besetzung", option_value="KB", existing_default_option_value="Standard",
                  price_gross=Decimal("24.90"), tax_rate=Decimal(10),
                  sevdesk_category_id="7", sevdesk_category_name="Noten")
    details.fail_variant_patch = True
    first = service.onboard_variant(**values)
    details.fail_variant_patch = False
    assert not service.onboard_variant(**values, resume_variant_id=first.variant_id).complete
    assert not service.onboard_variant(**{**values, "sku": "XW-OTHER", "option_value": "Other"}).complete
    assert details.variant_patch_calls == 1 and set(parts.parts) == {"XW-NEW-1"}

def test_physical_onboarding_reads_eur_and_site_weight_and_brand(tmp_path):
    service, factory, parts, catalog, details = _service(tmp_path)
    details.weight_unit = "LB"
    result = _onboard(service, brand_name="XeisWorks", weight_grams=Decimal(100))
    assert result.complete
    raw = catalog.products[0].raw
    assert raw["brand"]["name"] == "XeisWorks"
    assert raw["variantsInfo"]["variants"][0]["physicalProperties"]["weight"] == 0.2205
    variant = ProductHubRepository(factory).get_variant(result.variant_id)
    assert variant.weight_grams == Decimal(100) and variant.attributes["wix_variant_identity_confirmed"]
    assert len(parts.parts) == 1


def test_non_eur_or_unknown_weight_unit_blocks_before_create(tmp_path):
    service, _factory, parts, _catalog, details = _service(tmp_path)
    details.currency = "USD"
    first = _onboard(service)
    assert not first.complete and details.create_calls == 0 and not parts.parts
    details.currency = "EUR"
    details.weight_unit = ""
    second = _onboard(service, sku="OTHER", weight_grams=Decimal(10))
    assert not second.complete and details.create_calls == 0


@pytest.mark.parametrize("field", ["variant_id", "brand", "weight", "currency", "visibility"])
def test_parent_readback_rejects_mismatch_and_never_recreates(tmp_path, field):
    service, factory, parts, catalog, details = _service(tmp_path)
    details.corrupt_create = field
    first = _onboard(service, brand_name="XeisWorks", weight_grams=Decimal(100))
    assert not first.complete and not parts.parts
    repo = ProductHubRepository(factory)
    assert not repo.list_channel_mappings(entity_type="product", internal_entity_id=first.product_id)
    assert not repo.list_channel_mappings(entity_type="variant", internal_entity_id=first.variant_id)
    details.corrupt_create = ""
    second = _onboard(service, brand_name="XeisWorks", weight_grams=Decimal(100), resume_product_id=first.product_id)
    assert not second.complete and details.create_calls == 1 and len(catalog.products) == 1

def _attach_sales(factory, result, monkeypatch):
    content = b"%PDF-1.4 synthetic"
    monkeypatch.setattr("xw_office.services.product_hub.onboarding.load_sales_pdf", lambda *_: content)
    ProductHubRepository(factory).add_asset(product_id=result.product_id, variant_id=result.variant_id,
        role="SALES_PDF", storage_kind="ONEDRIVE", uri="onedrive://drive/item", source_channel="onedrive",
        source_external_id="drive:item", source_version="etag", original_filename="sales.pdf", size_bytes=len(content))


def test_digital_product_requires_private_file_before_create(tmp_path, monkeypatch):
    service, factory, parts, catalog, details = _service(tmp_path)
    pending = _onboard(service, product_type="digital")
    assert not pending.complete and details.create_calls == 0 and not parts.parts
    _attach_sales(factory, pending, monkeypatch)
    result = _onboard(service, product_type="digital", resume_product_id=pending.product_id)
    assert result.complete and len(parts.parts) == 1 and len(details.uploads) == 1
    variant = ProductHubRepository(factory).get_variant(result.variant_id)
    assert not variant.active
    assert variant.attributes["wix_digital_file_confirmed"] is True
    assert variant.attributes["wix_digital_stock_confirmed"] is False
    assert "wix_precreate_upload" not in variant.attributes


def test_ambiguous_precreate_pdf_upload_never_repeats(tmp_path, monkeypatch):
    service, factory, parts, catalog, details = _service(tmp_path)
    pending = _onboard(service, product_type="digital")
    _attach_sales(factory, pending, monkeypatch)
    details.fail_upload = True
    first = _onboard(service, product_type="digital", resume_product_id=pending.product_id)
    assert not first.complete and len(details.uploads)==1 and details.create_calls==0
    details.fail_upload = False
    second = _onboard(service, product_type="digital", resume_product_id=pending.product_id)
    assert not second.complete and len(details.uploads)==1 and details.create_calls==0 and not parts.parts


def test_legacy_single_product_readback_uses_parent_price_and_explicit_id(tmp_path):
    service, factory, parts, catalog, details = _service(tmp_path)
    details.detect_catalog_version = lambda: CatalogVersion.V1
    raw = {"id": "legacy-parent", "name": "Neues Produkt", "sku": "XW-NEW-1", "productType": "physical",
           "visible": False, "manageVariants": False, "priceData": {"currency": "EUR", "price": 19.9},
           "variants": [{"id": "legacy-variant", "choices": {}, "variant": {"sku": "XW-NEW-1"}}]}
    catalog.products.append(SimpleNamespace(id="legacy-parent", all_skus=("XW-NEW-1",), raw=raw))
    result = _onboard(service)
    assert result.complete and details.create_calls == 0
    mapping = next(m for m in ProductHubRepository(factory).list_channel_mappings(entity_type="variant",
        internal_entity_id=result.variant_id) if m.channel == "wix")
    assert (mapping.external_parent_id, mapping.external_id) == ("legacy-parent", "legacy-variant")


@pytest.mark.parametrize("lost_response", [False, True])
def test_digital_variant_addition_is_hidden_and_preserves_existing_sale(tmp_path, lost_response, monkeypatch):
    service, factory, parts, catalog, details = _service(tmp_path)
    pending = _onboard(service, product_type="digital")
    _attach_sales(factory, pending, monkeypatch)
    parent = _onboard(service, product_type="digital", resume_product_id=pending.product_id)
    assert parent.complete
    raw = catalog.products[0].raw
    raw["visible"] = True
    existing = raw["variantsInfo"]["variants"][0]
    existing.update(visible=True, digitalProperties={"digitalFile": {"id": "private-existing"}})
    existing.pop("physicalProperties", None)
    values = dict(product_id=parent.product_id, sku="XW-PDF2", name="PDF 2",
                  option_name="Ausgabe", option_value="PDF 2", existing_default_option_value="Standard",
                  price_gross=Decimal("24.90"), tax_rate=Decimal(10), sevdesk_category_id="7", sevdesk_category_name="Noten")
    with pytest.raises(ValueError, match="shipping weight"):
        service.onboard_variant(**values, weight_grams=Decimal(10))
    draft = service.onboard_variant(**values)
    assert not draft.complete and details.variant_patch_calls == 0
    _attach_sales(factory, draft, monkeypatch)
    details.fail_after_variant_patch = lost_response
    first = service.onboard_variant(**values, resume_variant_id=draft.variant_id)
    if lost_response:
        assert not first.complete and "XW-PDF2" not in parts.parts
        details.fail_after_variant_patch = False
        first = service.onboard_variant(**values, resume_variant_id=first.variant_id)
    assert first.complete and details.variant_patch_calls == 1
    old, new = raw["variantsInfo"]["variants"]
    assert raw["visible"] is True and old["visible"] is True
    assert old["digitalProperties"] == {"digitalFile": {"id": "private-existing"}}
    assert new["visible"] is False and new["digitalProperties"] == {"digitalFile": {"id": "private-2.pdf"}} and "physicalProperties" not in new
    variant = ProductHubRepository(factory).get_variant(first.variant_id)
    assert not variant.active and not variant.stock_enabled
    assert variant.attributes["wix_digital_file_confirmed"] is True
    assert variant.attributes["wix_digital_stock_confirmed"] is False
    assert set(parts.parts) == {"XW-NEW-1", "XW-PDF2"}
