"""Isolated verified Wix edit operation tests."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import uuid
import html

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.product_hub import PriceList
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.repositories.product_hub_sync import SyncRepository
from xw_office.services.product_hub.outbox_worker import OutboxWorker
from xw_office.services.product_hub.wix_catalog_edit import EVENT_TYPE, WixCatalogEditService, WixEditConflict
from xw_office.services.wix.product_details_client import CatalogVersion


class Wix:
    def __init__(self):
        self.raw = {"id": "wix-1", "revision": "1", "name": "Original",
                    "plainDescription": "Text", "description": {"nodes": []}, "visible": False}
        self.calls = []
        self.fail_before = False
        self.fail_after = False
        self.corrupt_variant = False
        self.version = CatalogVersion.V3
        self.brands = [{"id": "brand-a", "name": "Old Brand"}, {"id": "brand-b", "name": "New Brand"}]
        self.categories = [{"id": "cat-a", "name": "Scores", "visible": True}, {"id": "cat-b", "name": "Ensemble", "visible": True}]
        self.corrupt_metadata = False

    def detect_catalog_version(self):
        return self.version

    def get_product_raw(self, product_id):
        assert product_id == "wix-1"
        return deepcopy(self.raw)

    def query_brands_strict(self):
        return deepcopy(self.brands)

    def query_store_categories_strict(self):
        return deepcopy(self.categories)

    def patch_reviewed_metadata(self, product_id, *, version, revision, fields):
        assert version == self.version and revision == self.raw.get("revision", "")
        self.calls.append(deepcopy(fields))
        if self.fail_before:
            raise TimeoutError("unknown")
        for key, value in fields.items():
            if version == CatalogVersion.V3 and key == "brand":
                self.raw[key] = next(row for row in self.brands if row["id"] == value["id"])
            elif version == CatalogVersion.V3 and key == "infoSections":
                old = {row["id"]: row for row in self.raw.get(key, [])}
                self.raw[key] = [deepcopy(old[row["id"]]) if "id" in row else {**row, "id": f"new-{i}", "plainDescription": "".join("<p>" + html.escape(p["nodes"][0]["textData"]["text"]) + "</p>" for p in row["description"]["nodes"])} for i, row in enumerate(value)]
            else:
                self.raw[key] = deepcopy(value)
        if revision:
            self.raw["revision"] = str(int(revision) + 1)
        if self.corrupt_metadata:
            self.raw["infoSections"][0]["title"] = "Unexpected title"
        if self.fail_after:
            raise TimeoutError("response lost")

    def patch_reviewed_variant_matrix(self, product_id, *, revision, options, variants):
        assert revision == self.raw["revision"]
        self.calls.append(deepcopy(variants))
        if self.fail_before:
            raise TimeoutError("unknown")
        self.raw.update(options=deepcopy(options), variantsInfo={"variants": deepcopy(variants)}, revision=str(int(revision) + 1))
        if self.corrupt_variant:
            self.raw["variantsInfo"]["variants"][1]["sku"] = "WRONG"
        if self.fail_after:
            raise TimeoutError("response lost")

    def patch_reviewed_catalog_fields(self, product_id, *, version, revision, fields):
        assert revision == self.raw["revision"]
        self.calls.append(fields)
        if self.fail_before:
            raise TimeoutError("unknown")
        self.raw.update(fields)
        if "visible" in fields and not self.raw.get("options") and self.raw.get("variantsInfo"):
            self.raw["variantsInfo"]["variants"][0]["visible"] = fields["visible"]
        self.raw["revision"] = str(int(revision) + 1)
        if "description" in fields:
            self.raw["plainDescription"] = "\n".join(
                p["nodes"][0]["textData"]["text"] for p in fields["description"]["nodes"]
            )
        if self.fail_after:
            raise TimeoutError("response lost")


@pytest.fixture
def setup():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    repo = ProductHubRepository(factory)
    product, _ = repo.create_product(sku="XW-TEST", name="Original", description="Text")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id, external_id="wix-1")
    wix = Wix()
    service = WixCatalogEditService(factory, wix=wix, write_enabled=lambda: True)
    worker = OutboxWorker(factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    return product.id, repo, factory, wix, service, worker


def queue(setup, changes, bullets=None):
    product_id, _repo, _factory, _wix, service, _worker = setup
    preview = service.preview(product_id)
    return service.submit(product_id, expected_row_version=preview.row_version,
                          base_token=preview.base_token, changes=changes, bullet_points=bullets)


def test_reviewed_edit_persists_request_then_confirms_only_after_readback(setup):
    product_id, repo, factory, wix, service, worker = setup
    event = queue(setup, {"name": "Reviewed name"})
    assert repo.get_product(product_id).name == "Original"
    assert service.operation(product_id)["state"] == "queued"
    assert SyncRepository(factory).get_outbox_event(event).payload["changes"] == {"name": "Reviewed name"}
    assert worker.process_once(event_id=event).processed == 1
    assert wix.calls == [{"name": "Reviewed name"}]
    assert repo.get_product(product_id).name == "Reviewed name"
    assert service.operation(product_id)["state"] == "confirmed"
    assert worker.process_once(event_id=event).processed == 0


def test_external_revision_drift_after_queue_never_writes(setup):
    product_id, repo, factory, wix, service, worker = setup
    event = queue(setup, {"name": "Reviewed name"})
    wix.raw.update(name="New Wix name", revision="2")
    worker.process_once(event_id=event)
    assert wix.calls == []
    assert repo.get_product(product_id).name == "Original"
    assert service.operation(product_id)["state"] == "conflict"
    assert service.operation(product_id)["changes"] == {"name": "Reviewed name"}
    conflict = SyncRepository(factory).list_open_sync_conflicts(channel="wix")[0]
    assert conflict.external_value == "New Wix name"


def test_stale_preview_cannot_queue(setup):
    product_id, _repo, _factory, wix, service, _worker = setup
    preview = service.preview(product_id)
    wix.raw["revision"] = "2"
    with pytest.raises(WixEditConflict):
        service.submit(product_id, expected_row_version=preview.row_version,
                       base_token=preview.base_token, changes={"visible": True})
    assert wix.calls == []


def test_timeout_after_success_uses_readback_without_duplicate(setup):
    product_id, repo, _factory, wix, service, worker = setup
    event = queue(setup, {"description": "First\nSecond"}, ["Bullet"])
    wix.fail_after = True
    worker.process_once(event_id=event)
    assert len(wix.calls) == 1
    assert service.operation(product_id)["state"] == "confirmed"
    assert repo.get_product(product_id).description == "First\nSecond"
    assert repo.get_product(product_id).attributes["bullet_points"] == ["Bullet"]
    assert wix.calls[0]["description"]["nodes"][0]["type"] == "PARAGRAPH"


def test_unknown_patch_outcome_is_read_only_on_recheck(setup):
    product_id, repo, factory, wix, service, worker = setup
    event = queue(setup, {"name": "Reviewed name"})
    wix.fail_before = True
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "needs_review"
    assert repo.get_product(product_id).name == "Original"
    assert SyncRepository(factory).get_outbox_event(event).payload["dispatch_started"] is True
    service.recheck(product_id)
    assert len(wix.calls) == 1
    wix.raw.update(name="Reviewed name", revision="2")
    service.recheck(product_id)
    assert service.operation(product_id)["state"] == "confirmed"
    assert len(wix.calls) == 1


def test_exhausted_before_dispatch_can_be_reviewed_again(setup):
    from xw_office.models.product_hub_sync import OutboxEvent

    product_id, _repo, factory, wix, service, _worker = setup
    event_id = queue(setup, {"name": "Reviewed"})
    with factory() as session:
        event = session.get(OutboxEvent, event_id)
        event.attempts = 8
        session.commit()
    assert service.preview(product_id).pending["state"] == "needs_review"
    assert service.recheck(product_id)["state"] == "conflict"
    assert not wix.calls
    assert queue(setup, {"name": "Reviewed"}) != event_id

@pytest.fixture
def variant_setup(setup):
    product_id, repo, factory, wix, service, worker = setup
    variant = repo.get_default_variant(product_id)
    sibling = repo.create_variant(product_id=product_id, sku="XW-SIBLING", name="Sibling", option_values={"Format": "B"})
    for local, remote in ((variant, "v1"), (sibling, "v2")):
        repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=local.id,
                                    external_id=remote, external_parent_id="wix-1")
    with factory() as session:
        price_list = PriceList(id=uuid.uuid4(), code="RETAIL_EUR", name="Retail EUR")
        session.add(price_list)
        session.commit()
        repo.set_price(variant.id, price_list_id=price_list.id, gross_amount=Decimal("10"), tax_rate=Decimal(10))
    wix.raw.update(currency="EUR", productType="PHYSICAL",
        physicalProperties={"weightMeasurementUnitInfo": {"weightMeasurementUnit": "KG"}},
        options=[{"id": "o", "name": "Format", "optionRenderType": "TEXT_CHOICES",
                  "choicesSettings": {"choices": [{"choiceId": "c1", "name": "A", "choiceType": "CHOICE_TEXT"},
                                                  {"choiceId": "c2", "name": "B", "choiceType": "CHOICE_TEXT"}]}}],
        variantsInfo={"variants": [
            {"id": "v1", "sku": variant.sku, "visible": True, "choices": [{"optionChoiceIds": {"optionId": "o", "choiceId": "c1"}}],
             "price": {"actualPrice": {"amount": "10"}}, "physicalProperties": {"weight": .1}},
            {"id": "v2", "sku": sibling.sku, "visible": False, "choices": [{"optionChoiceIds": {"optionId": "o", "choiceId": "c2"}}],
             "price": {"actualPrice": {"amount": "15"}}, "barcode": "A123"}]})
    return setup, variant.id


def queue_variant(variant_setup, changes):
    (product_id, _repo, _factory, _wix, service, _worker), variant_id = variant_setup
    preview = service.variant_preview(product_id, variant_id)
    return service.submit_variant(product_id, variant_id, expected_row_version=preview["row_version"],
        expected_variant_row_version=preview["variant_row_version"], base_token=preview["base_token"], changes=changes)


def test_variant_reviewed_exact_readback_and_price_history(variant_setup):
    (product_id, repo, _factory, wix, service, worker), variant_id = variant_setup
    sibling = deepcopy(wix.raw["variantsInfo"]["variants"][1])
    event = queue_variant(variant_setup, {"price_gross": "12.50", "weight_grams": "200", "variant_visible": False})
    assert repo.list_prices(variant_id)[0].gross_amount == Decimal(10)
    wix.fail_after = True
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed"
    assert len(wix.calls) == 1 and wix.calls[0][1] == sibling
    updated = repo.get_variant(variant_id)
    assert not updated.active and updated.weight_grams == Decimal(200)
    prices = repo.list_prices(variant_id)
    assert len(prices) == 2 and next(p for p in prices if p.valid_until is None).gross_amount == Decimal("12.5")


def test_variant_unknown_outcome_no_repeat_and_no_local_confirmation(variant_setup):
    (product_id, repo, _factory, wix, service, worker), variant_id = variant_setup
    event = queue_variant(variant_setup, {"price_gross": "12.50"})
    wix.corrupt_variant = True
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "needs_review"
    service.recheck(product_id)
    assert len(wix.calls) == 1 and repo.list_prices(variant_id)[0].gross_amount == Decimal(10)
    with pytest.raises(WixEditConflict):
        queue_variant(variant_setup, {"price_gross": "15"})


def test_variant_revision_drift_blocks_dispatch(variant_setup):
    (product_id, _repo, _factory, wix, service, worker), _variant_id = variant_setup
    event = queue_variant(variant_setup, {"price_gross": "12.50"})
    wix.raw["revision"] = "2"
    worker.process_once(event_id=event)
    assert not wix.calls and service.operation(product_id)["state"] == "conflict"

def test_single_variant_visibility_moves_only_with_reviewed_product_edit(setup):
    product_id, repo, _factory, wix, service, worker = setup
    variant = repo.get_default_variant(product_id)
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
                                external_id="v", external_parent_id="wix-1")
    wix.raw.update(currency="EUR", productType="PHYSICAL", options=[], variantsInfo={"variants": [
        {"id": "v", "sku": variant.sku, "visible": False, "price": {"actualPrice": {"amount": "12"}}}]})
    preview = service.variant_preview(product_id, variant.id)
    assert preview["can_edit_visibility"] is False
    with pytest.raises(ValueError, match="coupled"):
        service.submit_variant(product_id, variant.id, expected_row_version=preview["row_version"],
            expected_variant_row_version=preview["variant_row_version"], base_token=preview["base_token"], changes={"variant_visible": True})
    assert not wix.calls
    event = queue(setup, {"visible": True})
    worker.process_once(event_id=event)
    assert repo.get_product(product_id).active and repo.get_variant(variant.id).active
    assert service.operation(product_id)["state"] == "confirmed"


def test_digital_publication_requires_file_and_stock_at_review_and_dispatch(setup):
    product_id, repo, _factory, wix, service, worker = setup
    variant = repo.get_default_variant(product_id)
    wix.raw.update(productType="DIGITAL", options=[], variantsInfo={"variants": [
        {"id": "v", "sku": variant.sku, "visible": False, "price": {"actualPrice": {"amount": "12"}}}]})
    with pytest.raises(ValueError, match="sales file and stock"):
        queue(setup, {"visible": True})
    row = wix.raw["variantsInfo"]["variants"][0]
    row["digitalProperties"] = {"digitalFile": {"id": "protected-file"}}
    row["inventoryStatus"] = {"inStock": True}
    event = queue(setup, {"visible": True})
    row["inventoryStatus"]["inStock"] = False
    worker.process_once(event_id=event)
    assert not wix.calls and service.operation(product_id)["state"] == "conflict"
    row["inventoryStatus"]["inStock"] = True
    event = queue(setup, {"visible": True})
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed" and len(wix.calls) == 1

@pytest.fixture
def metadata_setup(setup):
    _product_id, _repo, _factory, wix, _service, _worker = setup
    wix.raw.update(brand={"id": "brand-a", "name": "Old Brand"},
        mainCategoryId="cat-a", directCategoriesInfo={"categories": [{"id": "cat-a"}, {"id": "cat-b"}]},
        infoSections=[{"id": "shared", "uniqueName": "Shared", "title": "Shipping", "plainDescription": "<p>Shared policy.</p>",
                       "description": {"nodes": []}}])
    return setup


def queue_metadata(setup, changes):
    product_id, _repo, _factory, _wix, service, _worker = setup
    preview = service.metadata_preview(product_id)
    return service.submit_metadata(product_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], changes=changes)


def test_metadata_review_preserves_shared_sections_and_uses_exact_ids(metadata_setup):
    product_id, repo, factory, wix, service, worker = metadata_setup
    original = deepcopy(wix.raw["infoSections"][0])
    changes = {"brand_id": "brand-b", "main_category_id": "cat-b", "info_sections": [
        {"id": "shared"}, {"title": "Besetzung", "text": "A & B\n< C"}]}
    event = queue_metadata(metadata_setup, changes)
    assert repo.get_product(product_id).brand_name != "New Brand"
    payload = SyncRepository(factory).get_outbox_event(event).payload
    assert payload["plan"]["fields"]["brand"] == {"id": "brand-b"}
    assert payload["plan"]["fields"]["infoSections"][0] == {"id": "shared"}
    wix.fail_after = True
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed"
    assert len(wix.calls) == 1 and wix.raw["infoSections"][0] == original
    cached = repo.get_product(product_id)
    assert cached.brand_name == "New Brand"
    assert cached.attributes["wix_metadata"]["main_category_name"] == "Ensemble"
    assert cached.attributes["wix_metadata"]["info_sections"][1]["text"] == "A & B\n< C"


def test_metadata_drift_and_unknown_outcome_do_not_repeat(metadata_setup):
    product_id, repo, _factory, wix, service, worker = metadata_setup
    event = queue_metadata(metadata_setup, {"brand_id": "brand-b"})
    wix.brands[1]["name"] = "Renamed"
    worker.process_once(event_id=event)
    assert not wix.calls and service.operation(product_id)["state"] == "conflict"
    event = queue_metadata(metadata_setup, {"info_sections": [{"id": "shared"}, {"title": "New", "text": "Text"}]})
    wix.corrupt_metadata = True
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "needs_review"
    assert "wix_metadata" not in repo.get_product(product_id).attributes
    service.recheck(product_id)
    assert len(wix.calls) == 1


def test_legacy_metadata_replaces_only_reviewed_sections(setup):
    product_id, repo, _factory, wix, service, worker = setup
    wix.version = CatalogVersion.V1
    wix.raw.pop("revision")
    wix.raw.update(brand="Old", additionalInfoSections=[{"title": "Existing", "description": "<p><b>Keep</b></p>"}])
    preview = service.metadata_preview(product_id)
    retained = preview["values"]["info_sections"][0]["id"]
    event = queue_metadata(setup, {"brand_name": "New", "info_sections": [
        {"id": retained}, {"title": "New", "text": "Plain < text"}]})
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed"
    assert wix.calls[0]["additionalInfoSections"][0] == {"title": "Existing", "description": "<p><b>Keep</b></p>"}
    assert repo.get_product(product_id).brand_name == "New"


def test_metadata_rejects_outside_category_or_unknown_section(metadata_setup):
    _product_id, _repo, _factory, wix, _service, _worker = metadata_setup
    wix.categories.append({"id": "outside", "name": "Other", "visible": True})
    with pytest.raises(ValueError, match="direct"):
        queue_metadata(metadata_setup, {"main_category_id": "outside"})
    with pytest.raises(ValueError, match="Unknown"):
        queue_metadata(metadata_setup, {"info_sections": [{"id": "unknown"}]})
    assert not wix.calls

def test_category_membership_exact_durable_readback_and_protection(metadata_setup):
    product_id, repo, _factory, wix, service, worker = metadata_setup
    members = {"all", "cat-a"}
    calls = []
    wix.get_all_products_category_id = lambda: "all"
    wix.get_direct_category_ids = lambda _: sorted(members)
    def patch(pid, category, *, add, system_category_id):
        calls.append((category, add))
        assert system_category_id == "all"
        if add:
            members.add(category)
        else:
            members.remove(category)
        raise TimeoutError("response lost")
    wix.patch_reviewed_category_membership = patch
    def submit(category, add):
        preview = service.category_preview(product_id)
        return service.submit_category(product_id, expected_row_version=preview["row_version"],
            base_token=preview["base_token"], category_id=category, add=add)
    with pytest.raises(ValueError, match="Protected"):
        submit("all", False)
    with pytest.raises(ValueError, match="primary"):
        submit("cat-a", False)
    event = submit("cat-b", True)
    assert not calls
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed"
    assert calls == [("cat-b", True)]
    assert repo.get_product(product_id).attributes["wix_metadata"]["direct_category_ids"] == ["all", "cat-a", "cat-b"]
    event = submit("cat-b", False)
    worker.process_once(event_id=event)
    assert calls[-1] == ("cat-b", False) and service.operation(product_id)["state"] == "confirmed"


def test_category_unknown_outcome_read_only_reconciliation(metadata_setup):
    product_id, _repo, _factory, wix, service, worker = metadata_setup
    members = {"all", "cat-a"}
    calls = []
    wix.get_all_products_category_id = lambda: "all"
    wix.get_direct_category_ids = lambda _: sorted(members)
    def patch(*args, **kwargs):
        calls.append(1)
        raise TimeoutError("unknown")
    wix.patch_reviewed_category_membership = patch
    preview = service.category_preview(product_id)
    event = service.submit_category(product_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], category_id="cat-b", add=True)
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "needs_review"
    service.recheck(product_id)
    assert len(calls) == 1
    members.add("cat-b")
    service.recheck(product_id)
    assert service.operation(product_id)["state"] == "confirmed"
    assert len(calls) == 1


def test_gallery_job_reorders_media_once_and_updates_confirmed_copy(setup):
    product_id, repo, _factory, wix, service, worker = setup
    images = [{"id": "cover.jpg", "image": {"url": "https://static.wixstatic.com/media/cover.jpg"}},
              {"id": "back.jpg", "image": {"url": "https://static.wixstatic.com/media/back.jpg"}}]
    wix.raw.update(media={"itemsInfo": {"items": images}}, options=[], variantsInfo={"variants": [
        {"id": "v", "sku": repo.get_default_variant(product_id).sku, "visible": False,
         "choices": [], "price": {"actualPrice": {"amount": "12"}}}]})
    calls = []

    def patch(pid, *, revision, items):
        calls.append(items)
        assert revision == "1"
        images.reverse()
        wix.raw["revision"] = "2"
        raise TimeoutError("response lost")

    wix.patch_reviewed_gallery = patch
    preview = service.gallery_preview(product_id)
    event = service.submit_gallery(product_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], media_ids=["back.jpg", "cover.jpg"])
    assert not calls
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed"
    assert len(calls) == 1
    assert len(repo.list_assets(product_id)) == 2


def test_uploaded_asset_is_confirmed_then_assigned_without_duplicate_upload(setup, monkeypatch):
    from xw_office.models.product_hub import ProductAsset

    product_id, repo, factory, wix, service, worker = setup
    wix.raw.update(media={"itemsInfo": {"items": []}}, options=[], variantsInfo={"variants": [
        {"id": "v", "sku": repo.get_default_variant(product_id).sku, "visible": False,
         "choices": [], "price": {"actualPrice": {"amount": "12"}}}]})
    aid = uuid.uuid4()
    with factory.begin() as session:
        session.add(ProductAsset(id=aid, product_id=product_id, role="COVER", storage_kind="OBJECT_STORAGE",
            uri="private://synthetic", original_filename="Cover.jpg", source_channel="cover-render",
            public_share_allowed=True, health_status="ok", checksum_sha256="a"*64, mime_type="image/jpeg", size_bytes=8))
    monkeypatch.setattr("xw_office.services.product_hub.wix_catalog_edit.load_approved_image", lambda asset, witness: b"fakejpeg")
    uploads = []
    def upload(**kwargs):
        uploads.append(kwargs)
        return "new.jpg"
    wix.upload_reviewed_media = upload
    descriptor = {"id": "new.jpg", "operationStatus": "PENDING", "private": False, "mediaType": "IMAGE", "sizeInBytes": "8"}
    wix.get_media_descriptor = lambda identity: descriptor
    preview = service.upload_preview(product_id)
    event = service.submit_upload(product_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], asset_id=aid)
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "needs_review"
    assert len(uploads) == 1
    descriptor["operationStatus"] = "READY"
    assert service.recheck(product_id)["state"] == "confirmed"
    assert len(uploads) == 1
    preview = service.gallery_preview(product_id)
    assert preview["uploaded"] == [{"id": "new.jpg", "name": "Cover.jpg"}]
    assert service.upload_preview(product_id)["candidates"] == []
    def patch(pid, *, revision, items):
        wix.raw["media"]["itemsInfo"]["items"] = [{"id": item["id"], "image": {"url": "https://static.wixstatic.com/media/new.jpg"}} for item in items]
        wix.raw["revision"] = "2"
    wix.patch_reviewed_gallery = patch
    event = service.submit_gallery(product_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], media_ids=["new.jpg"])
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed"
    assert len(uploads) == 1


def test_upload_uncertain_result_never_repeats(setup, monkeypatch):
    from xw_office.models.product_hub import ProductAsset

    product_id, repo, factory, wix, service, worker = setup
    wix.raw.update(media={"itemsInfo": {"items": []}}, options=[], variantsInfo={"variants": [
        {"id": "v", "sku": repo.get_default_variant(product_id).sku, "visible": False,
         "choices": [], "price": {"actualPrice": {"amount": "12"}}}]})
    aid = uuid.uuid4()
    with factory.begin() as session:
        session.add(ProductAsset(id=aid, product_id=product_id, role="COVER", storage_kind="OBJECT_STORAGE",
            uri="private://synthetic", original_filename="Cover.jpg", source_channel="cover-render",
            public_share_allowed=True, health_status="ok", checksum_sha256="a"*64, mime_type="image/jpeg", size_bytes=8))
    monkeypatch.setattr("xw_office.services.product_hub.wix_catalog_edit.load_approved_image", lambda asset, witness: b"fakejpeg")
    attempts = []
    def upload(**kwargs):
        attempts.append(kwargs)
        raise TimeoutError("Outcome unknown")
    wix.upload_reviewed_media = upload
    preview = service.upload_preview(product_id)
    event = service.submit_upload(product_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], asset_id=aid)
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "needs_review"
    assert service.recheck(product_id)["state"] == "needs_review"
    assert len(attempts) == 1
    assert not service.gallery_preview(product_id)["uploaded"]


def test_private_sales_pdf_upload_and_exact_assignment(variant_setup, monkeypatch):
    from xw_office.models.product_hub import ProductAsset

    (product_id, repo, factory, wix, service, worker), variant_id = variant_setup
    wix.raw.update(productType="DIGITAL", media={"itemsInfo": {"items": []}})
    rows = wix.raw["variantsInfo"]["variants"]
    rows[0].pop("physicalProperties")
    rows[0]["visible"] = False
    rows[1]["digitalProperties"] = {"digitalFile": {"id": "sibling-file"}}
    sibling = deepcopy(rows[1])
    aid = uuid.uuid4()
    with factory.begin() as session:
        for role in ("SALES_PDF", "PRINT_PDF"):
            session.add(ProductAsset(id=aid if role == "SALES_PDF" else uuid.uuid4(), product_id=product_id,
                variant_id=variant_id, role=role, storage_kind="ONEDRIVE", uri="onedrive://drive/item",
                source_channel="onedrive", source_external_id="drive:item", source_version="etag",
                original_filename="score.pdf", size_bytes=8, public_share_allowed=False))
    monkeypatch.setattr("xw_office.services.product_hub.wix_catalog_edit.load_sales_pdf", lambda asset, witness: b"fake-pdf")
    uploads = []
    def upload(**kwargs):
        uploads.append(kwargs)
        return "private-file"
    wix.upload_reviewed_media = upload
    descriptor = {"id": "private-file", "operationStatus": "READY", "private": False, "mediaType": "DOCUMENT", "sizeInBytes": "8"}
    wix.get_media_descriptor = lambda identity: descriptor
    preview = service.digital_preview(product_id, variant_id)
    assert [row["asset_id"] for row in preview["candidates"]] == [str(aid)]
    event = service.submit_digital_upload(product_id, variant_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], asset_id=aid)
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "needs_review"
    descriptor["private"] = True
    assert service.recheck(product_id)["state"] == "confirmed"
    assert uploads[0]["private"] is True and uploads[0]["mime_type"] == "application/pdf"
    assert not wix.calls
    assert service.gallery_preview(product_id)["uploaded"] == []
    preview = service.digital_preview(product_id, variant_id)
    assert preview["candidates"] == [] and not preview["has_file"]
    assert preview["uploaded"] == [{"id": "private-file", "name": "score.pdf"}]
    wix.raw["visible"] = True
    with pytest.raises(ValueError, match="Hide product"):
        service.submit_digital_assignment(product_id, variant_id, expected_row_version=preview["row_version"],
            base_token=preview["base_token"], file_id="private-file")
    wix.raw["visible"] = False
    event = service.submit_digital_assignment(product_id, variant_id, expected_row_version=preview["row_version"],
        base_token=preview["base_token"], file_id="private-file")
    worker.process_once(event_id=event)
    assert service.operation(product_id)["state"] == "confirmed"
    assert wix.raw["variantsInfo"]["variants"][0]["digitalProperties"] == {"digitalFile": {"id": "private-file"}}
    assert wix.raw["variantsInfo"]["variants"][1] == sibling
    assert repo.get_variant(variant_id).attributes["wix_digital_file_confirmed"] is True
    assert len(uploads) == 1 and len(wix.calls) == 1
