"""Wix-led sevDesk article projection preview with isolated providers."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from xw_office.models.base import Base
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.outbox_worker import OutboxWorker
from xw_office.services.product_hub.sevdesk_master_projection import EVENT_TYPE, SevdeskMasterProjection
from xw_office.services.wix.product_details_client import CatalogVersion


class Wix:
    def detect_catalog_version(self):
        return CatalogVersion.V3

    def get_product_raw(self, product_id):
        return {"id": product_id, "revision": "1", "name": "Wix title"}

    def query_variants(self, parent_id, *, strict):
        assert strict
        return [{"variantId": "var-1", "sku": "XW-TEST", "choices": {"Edition": "Print"}}]


class Parts:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.rows = [{"id": "10", "partNumber": "XW-TEST", "name": "Old", "stock": 42},
                     {"id": "11", "partNumber": "OTHER", "name": "Historical"}]

    def find_unique_part_by_sku(self, sku):
        return SimpleNamespace(id="10")

    def get_part_raw_strict(self, part_id):
        return self.rows[0]

    def update_reviewed_master_fields(self, part_id, fields):
        self.calls.append((part_id, fields))
        if self.fail:
            raise TimeoutError("lost")
        self.rows[0].update(fields)

    def fetch_parts_complete(self):
        return self.rows


@pytest.fixture
def setup():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="XW-TEST", name="Local stale title")
    repo.create_channel_mapping(channel="wix", entity_type="product", internal_entity_id=product.id, external_id="parent")
    repo.create_channel_mapping(channel="wix", entity_type="variant", internal_entity_id=variant.id,
                                external_id="var-1", external_parent_id="parent")
    repo.create_channel_mapping(channel="sevdesk", entity_type="variant", internal_entity_id=variant.id, external_id="10")
    parts = Parts()
    return variant, parts, SevdeskMasterProjection(factory, wix=Wix(), parts=parts, write_enabled=lambda: True)


def test_preview_uses_wix_not_stale_hub_and_never_stock(setup):
    variant, parts, service = setup
    preview = service.preview(variant.id)
    assert preview.changes == {"name": "Wix title - Print"}
    assert preview.actual == {"name": "Old"}
    assert parts.rows[0]["stock"] == 42
    parts.rows[0]["name"] = "Wix title - Print"
    updated = service.preview(variant.id)
    assert updated.changes == {}
    assert updated.source_token != preview.source_token


def test_mismatched_sku_blocks_mapping(setup):
    variant, parts, service = setup
    parts.rows[0]["partNumber"] = "OTHER"
    with pytest.raises(ValueError, match="changed during lookup"):
        service.preview(variant.id)


def test_unmapped_is_not_certified_unused(setup):
    _, _, service = setup
    assert service.review_unmapped_articles() == [
        {"part_id": "11", "sku": "OTHER", "name": "Historical", "status": None,
         "reason": "unmapped_usage_unknown"}
    ]


def test_reviewed_correction_no_reverse_sync_and_no_repeat(setup):
    variant, parts, service = setup
    preview = service.preview(variant.id)
    event = service.submit(variant.id, source_token=preview.source_token, changes=preview.changes)
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    assert worker.process_once(event_id=event).processed == 1
    assert service.operation(variant.id)["state"] == "confirmed"
    assert parts.calls == [("10", {"name": "Wix title - Print"})]
    assert parts.rows[0]["stock"] == 42
    assert service._repo.get_variant(variant.id).name == variant.name
    assert not service.preview(variant.id).changes
    assert worker.process_once(event_id=event).processed == 0


def test_changed_target_requires_new_review(setup):
    variant, parts, service = setup
    preview = service.preview(variant.id)
    event = service.submit(variant.id, source_token=preview.source_token, changes=preview.changes)
    parts.rows[0]["name"] = "Changed since review"
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    assert worker.process_once(event_id=event).processed == 1
    assert service.operation(variant.id)["state"] == "conflict"
    assert not parts.calls


def test_ambiguous_put_not_repeated(setup):
    variant, parts, service = setup
    preview = service.preview(variant.id)
    event = service.submit(variant.id, source_token=preview.source_token, changes=preview.changes)
    parts.fail = True
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    assert worker.process_once(event_id=event).processed == 1
    assert service.operation(variant.id)["state"] == "needs_review"
    assert service.recheck(variant.id)["state"] == "needs_review"
    assert len(parts.calls) == 1
    parts.rows[0]["name"] = "Wix title - Print"
    assert service.recheck(variant.id)["state"] == "confirmed"
    assert len(parts.calls) == 1


def test_gross_price_requires_explicit_contract_and_preserves_zero(setup):
    variant, parts, service = setup
    service._wix.query_variants = lambda *args, **kwargs: [
        {"variantId": "var-1", "sku": "XW-TEST", "choices": {"Edition": "Print"},
         "price": {"actualPrice": {"amount": "0.00", "currency": "EUR"}}}
    ]
    parts.rows[0].update(priceGross="19.90", taxRate="10")
    assert "priceGross" not in service.preview(variant.id).changes
    service._gross_price_enabled = lambda: True
    preview = service.preview(variant.id)
    assert preview.changes["priceGross"] == "0"
    event = service.submit(variant.id, source_token=preview.source_token, changes=preview.changes)
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    assert worker.process_once(event_id=event).processed == 1
    assert service.operation(variant.id)["state"] == "confirmed"
    assert parts.rows[0]["priceGross"] == 0
    assert parts.rows[0]["taxRate"] == "10"


def test_disabled_write_and_wrong_tenant_fail_closed(setup):
    variant, parts, service = setup
    preview = service.preview(variant.id)
    service._write_enabled = lambda: False
    with pytest.raises(RuntimeError, match="disabled"):
        service.submit(variant.id, source_token=preview.source_token, changes=preview.changes)
    service._expected_tenant = "1"
    parts.rows[0]["sevClient"] = {"id": "2"}
    with pytest.raises(ValueError, match="tenant"):
        service.preview(variant.id)


def test_receipt_text_is_opt_in_and_never_overwrites_internal_comment(setup):
    variant, parts, service = setup
    service._wix.get_product_raw = lambda pid: {"id": pid, "revision": "2", "name": "Wix title",
                                                 "plainDescription": "A short line\nLonger marketing description."}
    parts.rows[0].update(text="Old receipt", internalComment="private")
    assert "text" not in service.preview(variant.id).changes
    service._receipt_text_enabled = lambda: True
    preview = service.preview(variant.id)
    assert preview.changes["text"] == "A short line"
    event = service.submit(variant.id, source_token=preview.source_token, changes=preview.changes)
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    assert worker.process_once(event_id=event).processed == 1
    assert service.operation(variant.id)["state"] == "confirmed"
    assert parts.rows[0]["internalComment"] == "private"


def test_projection_api_round_trip(setup):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xw_office.web.routers.sevdesk_projection import build_sevdesk_projection_router

    variant, parts, service = setup
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    app = FastAPI()
    app.include_router(build_sevdesk_projection_router(lambda: service, lambda: worker))
    client = TestClient(app)
    path = f"/api/v1/sevdesk-projection/{variant.id}"
    response = client.get(path)
    assert response.status_code == 200
    preview = response.json()
    assert preview["can_write"] is True
    assert client.post(path, json={"source_token": preview["source_token"], "changes": {"name": "Unreviewed"}}).status_code == 409
    assert not parts.calls
    corrected = client.post(path, json={"source_token": preview["source_token"], "changes": preview["changes"]})
    assert corrected.status_code == 200
    assert corrected.json()["state"] == "confirmed"
    assert client.get(path).json()["changes"] == {}
    assert client.get("/api/v1/sevdesk-projection/unmapped").json()[0]["reason"] == "unmapped_usage_unknown"


def test_scan_creates_conflict_from_wix_and_closes_after_readback(setup):
    from xw_office.repositories.product_hub_sync import SyncRepository
    from xw_office.services.product_hub.conflicts.service import ConflictWizardService

    variant, parts, service = setup
    assert service.scan_differences() == {"variants_checked": 1, "differences_found": 1, "errors": []}
    wizard = ConflictWizardService(service._factory)
    assert wizard.scan_low_level_conflicts()["cases_created"] == 1
    case = wizard.repository.list_cases()[0][0]
    field = wizard.repository.fields(case.id)[0]
    assert {o.source for o in wizard.repository.observations(field.id)} == {"wix", "sevdesk"}
    preview = service.preview(variant.id)
    event = service.submit(variant.id, source_token=preview.source_token, changes=preview.changes)
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    assert worker.process_once(event_id=event).processed == 1
    assert not SyncRepository(service._factory).list_open_sync_conflicts(channel="sevdesk")
    wizard.scan_low_level_conflicts()
    assert wizard.repository.get_case(case.id).status == "OBSOLETE"
    assert service.scan_differences()["differences_found"] == 0
    assert len(parts.calls) == 1


def test_auto_contract_does_not_retry_ambiguous_and_second_cycle_zero_writes(setup):
    from xw_office.services.product_hub.catalog_worker_cli import run_cycle
    from xw_office.services.product_hub.conflicts.service import ConflictWizardService

    variant, parts, service = setup
    service._automatic_enabled = lambda: True
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    conflicts = ConflictWizardService(service._factory)
    def cycle():
        return run_cycle(wix_scan=lambda: {"products_fetched": 1}, sevdesk=service, worker=worker,
                         conflicts=conflicts, apply=True, auto_correct=True)
    assert cycle()["sevdesk"]["queued"] == 1
    assert service.operation(variant.id)["state"] == "confirmed"
    assert cycle()["sevdesk"]["equal"] == 1
    assert len(parts.calls) == 1
    parts.rows[0]["name"] = "External drift"
    parts.fail = True
    assert cycle()["sevdesk"]["queued"] == 1
    assert service.operation(variant.id)["state"] == "needs_review"
    assert cycle()["sevdesk"]["review_required"] == 1
    assert len(parts.calls) == 2


def test_automatic_contract_disabled_after_queue_prevents_write(setup):
    variant, parts, service = setup
    service._automatic_enabled = lambda: True
    assert service.enqueue_approved_differences()["queued"] == 1
    service._automatic_enabled = lambda: False
    worker = OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE, service.dispatch)
    assert worker.process_once(registered_only=True).processed == 1
    assert service.operation(variant.id)["state"] == "conflict"
    assert parts.calls == []


def test_auto_contract_honors_intentional_exception(setup):
    from xw_office.services.product_hub.conflicts.service import ConflictWizardService

    variant, parts, service = setup
    service._automatic_enabled = lambda: True
    service.scan_differences()
    wizard = ConflictWizardService(service._factory)
    wizard.scan_low_level_conflicts()
    case = wizard.repository.list_cases()[0][0]
    wizard.decide(case.id, expected_row_version=case.row_version, resolution_type="INTENTIONAL_DIFFERENCE")
    assert service.enqueue_approved_differences()["review_required"] == 1
    assert not parts.calls

def test_reviewed_onboarding_accounting_contract_is_explicit_and_preserves_gross(setup):
    from decimal import Decimal
    variant, parts, service = setup
    service._expected_tenant = "42"
    service._gross_price_enabled=lambda:True
    service._automatic_enabled=lambda:True
    service._wix.query_variants=lambda *args,**kw:[{"variantId":"var-1","sku":"XW-TEST","choices":{"Edition":"Print"},
        "price":{"actualPrice":{"amount":"19.90","currency":"EUR"}}}]
    parts.rows[0].update(name="Wix title - Print",priceGross="19.90",taxRate="20",category={"id":"8"},
        unity={"id":"1"},text="[Noten]",sevClient={"id":"42"})
    parts.verify_onboarding_scope=lambda **kwargs:"Noten"
    service._repo.update_variant(variant.id,expected_row_version=variant.row_version,attributes={
        **variant.attributes,"sevdesk_onboarding_contract":{"tenant":"42","part_id":"10","category":"7","unity":"9",
            "taxRate":"10","desired_fields":{"text":"[Noten]"}}})
    preview=service.preview(variant.id)
    assert preview.changes=={"taxRate":"10","priceGross":"19.9","category":"7","unity":"9"}
    with pytest.raises(ValueError,match="explicit review"):
        service.submit(variant.id,source_token=preview.source_token,changes=preview.changes,automatic=True)
    event=service.submit(variant.id,source_token=preview.source_token,changes=preview.changes)
    worker=OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE,service.dispatch)
    assert worker.process_once(event_id=event).processed==1
    assert service.operation(variant.id)["state"]=="confirmed"
    assert parts.calls==[("10",{"taxRate":10.0,"priceGross":19.9,"category":{"id":"7","objectName":"Category"},
        "unity":{"id":"9","objectName":"Unity"}})]
    assert Decimal(str(parts.rows[0]["priceGross"]))==Decimal("19.90")
    assert parts.rows[0]["stock"]==42 and not service.preview(variant.id).changes

def test_full_reviewed_readback_detects_side_effect_on_unchanged_field(setup):
    variant,parts,service=setup
    service._gross_price_enabled=lambda:True
    service._wix.query_variants=lambda *args,**kw:[{"variantId":"var-1","sku":"XW-TEST","choices":{"Edition":"Print"},
        "price":{"actualPrice":{"amount":"19.90","currency":"EUR"}}}]
    parts.rows[0].update(priceGross="19.90",taxRate="10")
    def update(part_id,fields):
        parts.calls.append((part_id,fields))
        parts.rows[0].update(fields)
        parts.rows[0]["priceGross"]="99.00"
    parts.update_reviewed_master_fields=update
    preview=service.preview(variant.id)
    assert preview.changes=={"name":"Wix title - Print"}
    event=service.submit(variant.id,source_token=preview.source_token,changes=preview.changes)
    worker=OutboxWorker(service._factory)
    worker.register_handler(EVENT_TYPE,service.dispatch)
    assert worker.process_once(event_id=event).processed==1
    assert service.operation(variant.id)["state"]=="needs_review"
    assert len(parts.calls)==1


@pytest.mark.parametrize("stale", [False, True])
def test_existing_accounting_approval_binds_only_exact_reviewed_article(setup, stale):
    variant, parts, service = setup
    service._expected_tenant = "42"
    service._gross_price_enabled = lambda: True
    service._wix.query_variants = lambda *args, **kw: [{"variantId": "var-1", "sku": "XW-TEST",
        "choices": {"Edition": "Print"}, "price": {"actualPrice": {"amount": "19.90", "currency": "EUR"}}}]
    parts.rows[0].update(priceGross="19.90", taxRate="20", category={"id": "8"},
                         unity={"id": "1"}, text="[Noten]", sevClient={"id": "42"})
    parts.verify_onboarding_scope = lambda **kwargs: "Noten"
    preview = service.preview(variant.id)
    fields = {"category": "8", "unity": "1", "taxRate": "20", "text": "[Noten]"}
    assert preview.accounting_candidate == fields
    if stale:
        parts.rows[0]["taxRate"] = "10"
        with pytest.raises(ValueError, match="preview changed"):
            service.approve_existing_accounting(variant.id, source_token=preview.source_token, fields=fields)
        assert "sevdesk_onboarding_contract" not in service._repo.get_variant(variant.id).attributes
    else:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from xw_office.web.routers.sevdesk_projection import build_sevdesk_projection_router
        app = FastAPI()
        app.include_router(build_sevdesk_projection_router(lambda: service, lambda: OutboxWorker(service._factory)))
        client = TestClient(app)
        path = f"/api/v1/sevdesk-projection/{variant.id}/accounting-approval"
        assert client.post(path, json={"source_token": preview.source_token, "fields": {**fields, "taxRate": "10"}}).status_code == 409
        response = client.post(path, json={"source_token": preview.source_token, "fields": fields})
        assert response.status_code == 200
        assert response.json()["accounting_candidate"] is None
        assert client.post(path, json={"source_token": preview.source_token, "fields": fields}).status_code == 409
        approved = service.preview(variant.id)
        assert approved.accounting_candidate is None
        assert approved.desired["taxRate"] == "20"
        assert approved.changes == {"name": "Wix title - Print"}
        parts.rows[0]["taxRate"] = "10"
        assert service.preview(variant.id).changes["taxRate"] == "20"
    assert not parts.calls