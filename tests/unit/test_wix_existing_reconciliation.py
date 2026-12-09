from collections import Counter
from decimal import Decimal
import pytest
from tests.unit.test_wix_catalog_import import raw_product
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from xw_office.models.base import Base
from xw_office.models.product_hub import PriceList
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.wix_existing_reconciliation import link_reviewed_playalong, playalong_title_matches, link_reviewed_sevdesk_part


@pytest.fixture
def factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with db.begin() as session:
        session.add(PriceList(code="RETAIL_EUR", name="Retail"))
    return db


def test_title_convention_preserves_instrument_number_and_word_order():
    assert playalong_title_matches("Playalongs Umpa-Umpa #1 [in C]", "Umpa Umpa #1 - Playalongs in C")
    assert not playalong_title_matches("Playalongs Umpa #1 in C", "Umpa #1 - Playalongs in B")
    assert not playalong_title_matches("Playalongs Umpa #1 in C", "Umpa #2 - Playalongs in C")
    assert not playalong_title_matches("Playalongs Umpa #1 Horn", "Umpa #1 - Playalongs Posaune")


def setup(factory):
    repo=ProductHubRepository(factory)
    product,variant=repo.create_product(sku="XW-001",name="Umpa #1 - Playalongs Horn",product_type="digital")
    raw=raw_product()
    raw["name"]="Playalongs Umpa #1 HORN"
    raw["productType"]="DIGITAL"
    rows=raw["variantsInfo"]["variants"][:1]
    return repo,product,variant,raw,rows


def test_link_preserves_existing_product_variant_and_price(factory):
    repo,p,v,raw,rows=setup(factory)
    price_list=repo.get_price_list_by_code("RETAIL_EUR")
    repo.set_price(v.id,price_list_id=price_list.id,currency="EUR",gross_amount=Decimal("14"))
    link_reviewed_playalong(factory,local_product_id=p.id,parent_id="p1",variant_id="v1",sku="XW-001",
        raw=raw,variants=rows,index_sku_counts=Counter({"XW-001":1}))
    assert repo.get_product(p.id).name==p.name
    assert repo.get_default_variant(p.id).id==v.id
    assert repo.list_prices(v.id)[0].gross_amount==Decimal("14")
    assert repo.get_channel_mapping(channel="wix",entity_type="product",external_id="p1").internal_entity_id==p.id
    assert repo.get_channel_mapping(channel="wix",entity_type="variant",external_id="v1",external_parent_id="p1").internal_entity_id==v.id


@pytest.mark.parametrize("error",["duplicate","wrong_type","wrong_title","other_mapping","wrong_variant"])
def test_ambiguity_never_creates_mapping(factory,error):
    repo,p,v,raw,rows=setup(factory)
    counts=Counter({"XW-001":1})
    if error=="duplicate":
        counts["XW-001"]=2
    if error=="wrong_type":
        raw["productType"]="PHYSICAL"
    if error=="wrong_title":
        raw["name"]="Playalongs Umpa #2 HORN"
    if error=="wrong_variant":
        rows[0]["id"]="other"
    if error=="other_mapping":
        repo.create_channel_mapping(channel="wix",entity_type="product",internal_entity_id=p.id,external_id="other")
    with pytest.raises(ValueError):
        link_reviewed_playalong(factory,local_product_id=p.id,parent_id="p1",variant_id="v1",sku="XW-001",
            raw=raw,variants=rows,index_sku_counts=counts)
    assert repo.get_channel_mapping(channel="wix",entity_type="product",external_id="p1") is None
    assert repo.get_channel_mapping(channel="wix",entity_type="variant",external_id="v1",external_parent_id="p1") is None

@pytest.mark.parametrize("error",["none","tenant","duplicate","title","wrong_parent","already_mapped"])
def test_sevdesk_triple_mapping_is_local_and_fail_closed(factory,error):
    repo,p,v,raw,rows=setup(factory)
    repo.create_channel_mapping(channel="wix",entity_type="product",internal_entity_id=p.id,external_id="p1")
    part={"id":"123","partNumber":"XW-001","name":"Playalongs Umpa #1 Horn","status":"100","sevClient":{"id":"42"}}
    entry={"sku":"XW-001","name":"Playalongs Umpa #1 Horn","variant_name":"","external_id":"p1","variant_external_id":"v1"}
    counts=Counter({"XW-001":1})
    if error=="tenant":
        part["sevClient"]={"id":"77"}
    if error=="duplicate":
        counts["XW-001"]=2
    if error=="title":
        part["name"]="Wrong title"
    if error=="wrong_parent":
        entry["external_id"]="other"
    if error=="already_mapped":
        repo.create_channel_mapping(channel="sevdesk",entity_type="variant",internal_entity_id=v.id,external_id="456")
    def apply():
        link_reviewed_sevdesk_part(factory,local_product_id=p.id,variant_id=v.id,sku="XW-001",part=part,
            expected_tenant="42",wix_entry=entry,wix_variant_count=1,wix_sku_counts=counts,part_sku_counts=Counter({"XW-001":1}))
    if error=="none":
        apply()
        mapping=repo.get_channel_mapping(channel="sevdesk",entity_type="variant",external_id="123")
        assert mapping.internal_entity_id==v.id and mapping.sync_status=="never"
    else:
        with pytest.raises(ValueError):
            apply()
        assert repo.get_channel_mapping(channel="sevdesk",entity_type="variant",external_id="123") is None
