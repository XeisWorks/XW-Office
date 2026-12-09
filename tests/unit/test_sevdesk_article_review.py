"""Isolated reference-aware article cleanup review."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.models.settings_kv import SettingKV
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.sevdesk_article_review import SevdeskArticleReview
from xw_office.services.wix.client import WixProduct, WixProductVariant


class Parts:
    def __init__(self):
        self.fail = False
        self.rows = [{"id": str(i), "partNumber": sku, "name": sku, "stock": "0", "sevClient": {"id": "1"}}
                     for i, sku in enumerate(("INVOICE", "CREDIT", "ORDER", "WIX", "LOCAL", "LEGACY", "CANDIDATE", "STOCK", "MAPPED", "UNKNOWN"), 1)]
        self.rows[7]["stock"] = "-1"
        self.rows[9].pop("stock")

    def fetch_parts_complete(self):
        return self.rows

    def fetch_part_usage_positions(self, resource):
        if self.fail and resource == "CreditNotePos":
            raise RuntimeError("Incomplete")
        number = {"InvoicePos": "1", "CreditNotePos": "2", "OrderPos": "3"}[resource]
        return [{"id": number, "part": {"id": number}, "create": "2020-01-02T12:00:00Z"}, {"id": "100", "part": None}]


class Wix:
    def list_products(self, *, include_hidden, strict):
        assert include_hidden and strict
        return [WixProduct(id="parent", name="Hidden product", visible=False, variants=[WixProductVariant(id="variant", sku="WIX")])]


@pytest.fixture
def setup():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    repo = ProductHubRepository(factory)
    product, variant = repo.create_product(sku="LOCAL", name="Local")
    repo.create_channel_mapping(channel="sevdesk", entity_type="variant", internal_entity_id=variant.id, external_id="9")
    with factory() as session:
        session.add(SettingKV(key="inventory.products", value_json='[{"sku":"LEGACY","sevdesk_id":"6"}]'))
        session.commit()
    parts = Parts()
    return SimpleNamespace(parts=parts, service=SevdeskArticleReview(factory, parts=parts, wix=Wix(), expected_tenant="1"))


def test_review_includes_all_document_kinds_and_protects_catalog_and_legacy(setup):
    report = setup.service.run()
    items = {item["sku"]: item for item in report["items"]}
    assert report["mapped_excluded"] == 1
    assert report["deactivation_allowed"] is False
    assert all(report["coverage"].values())
    for sku in ("INVOICE", "CREDIT", "ORDER", "STOCK"):
        assert items[sku]["state"] == "used"
    assert items["ORDER"]["last_position_date"] == "2020-01-02"
    for sku in ("WIX", "LOCAL", "LEGACY"):
        assert items[sku]["state"] == "protected"
    assert items["CANDIDATE"]["state"] == "review_candidate"
    assert items["UNKNOWN"]["state"] == "unknown"


def test_incomplete_history_never_certifies_no_usage(setup):
    setup.parts.fail = True
    report = setup.service.run()
    assert report["coverage"]["CreditNotePos"] is False
    items = {item["sku"]: item for item in report["items"]}
    assert items["CANDIDATE"]["state"] == "unknown"
    assert items["INVOICE"]["state"] == "used"
    assert items["CREDIT"]["state"] == "unknown"


def test_wrong_tenant_and_duplicate_sku_block_candidate(setup):
    setup.parts.rows[6]["sevClient"] = {"id": "2"}
    setup.parts.rows.append({"id": "20", "partNumber": "CANDIDATE", "stock": "0", "sevClient": {"id": "1"}})
    candidates = [item for item in setup.service.run()["items"] if item["sku"] == "CANDIDATE"]
    assert len(candidates) == 2
    assert all(item["state"] == "unknown" and "duplicate_sku" in item["reasons"] for item in candidates)
