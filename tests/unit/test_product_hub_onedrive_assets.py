from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from xw_office.models.base import Base
from xw_office.repositories.product_hub import ProductHubRepository
from xw_office.services.product_hub.onedrive import OneDriveItem
from xw_office.services.product_hub.onedrive_assets import OneDriveAssetService


class _Client:
    root_drive_id = "drive"

    def get_item(self, drive_id: str, item_id: str) -> OneDriveItem:
        return OneDriveItem(drive_id, item_id, "score.pdf", "etag", 123)

    def assert_within_root(self, drive_id: str, item_id: str) -> None:
        if drive_id != self.root_drive_id:
            raise ValueError("outside root")

    def list_children(self, item_id: str | None = None) -> list[OneDriveItem]:
        return [OneDriveItem("drive", "child", "score.pdf", "etag", 123)]


def test_attach_stores_private_stable_onedrive_reference(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'hub.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    product, _ = ProductHubRepository(factory).create_product(sku="XW-OD", name="Score")
    asset = OneDriveAssetService(factory, _Client()).attach(product_id=product.id, role="PRINT_PDF", drive_id="drive", item_id="item")
    assert asset.storage_kind == "ONEDRIVE"
    assert asset.uri == "onedrive://drive/item"
    assert asset.source_external_id == "drive:item"
    assert asset.source_version == "etag"
    assert asset.public_share_allowed is False


def test_asset_service_refuses_a_drive_outside_the_configured_root(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'hub.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    product, _ = ProductHubRepository(factory).create_product(sku="XW-OD-2", name="Score")

    import pytest
    with pytest.raises(ValueError, match="outside root"):
        OneDriveAssetService(factory, _Client()).attach(
            product_id=product.id, role="PRINT_PDF", drive_id="other", item_id="item"
        )


def test_list_children_delegates_to_the_private_graph_client(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'hub.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    items = OneDriveAssetService(factory, _Client()).list_children()
    assert [(item.item_id, item.name) for item in items] == [("child", "score.pdf")]


def test_sales_pdf_requires_explicit_variant(tmp_path: Path) -> None:
    import pytest
    from xw_office.services.product_hub.wix_media_upload import sales_pdf_witness
    engine = create_engine(f"sqlite:///{tmp_path / 'hub.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    repo = ProductHubRepository(factory)
    product, _ = repo.create_product(sku="XW-SALES", name="Score")
    service = OneDriveAssetService(factory, _Client())
    with pytest.raises(ValueError, match="explicit variant"):
        service.attach(product_id=product.id, role="SALES_PDF", drive_id="drive", item_id="item")
    variant = repo.get_default_variant(product.id)
    asset = service.attach(product_id=product.id, variant_id=variant.id, role="SALES_PDF", drive_id="drive", item_id="item", expected_etag="etag")
    assert sales_pdf_witness(asset, variant_id=variant.id)["source_version"] == "etag"
    assert not asset.public_share_allowed
    print_asset = service.attach(product_id=product.id, variant_id=variant.id, role="PRINT_PDF", drive_id="drive", item_id="item")
    with pytest.raises(ValueError, match="sales PDF"):
        sales_pdf_witness(print_asset, variant_id=variant.id)


def test_sales_pdf_bytes_are_version_pinned_and_validated(monkeypatch):
    import uuid
    import fitz
    import pytest
    from xw_office.models.product_hub import ProductAsset
    from xw_office.services.product_hub.onedrive import OneDriveAssetClient
    from xw_office.services.product_hub.wix_media_upload import sales_pdf_witness, load_sales_pdf
    with fitz.open() as document:
        document.new_page()
        pdf = document.tobytes()
    class Graph(_Client):
        etag = "etag"
        def get_item(self, drive_id, item_id):
            return OneDriveItem(drive_id, item_id, "score.pdf", self.etag, len(pdf))
        def download(self, drive_id, item_id, *, max_bytes):
            assert max_bytes >= len(pdf)
            return pdf
    graph = Graph()
    monkeypatch.setattr(OneDriveAssetClient, "from_environment", lambda: graph)
    asset = ProductAsset(id=uuid.uuid4(), product_id=uuid.uuid4(), variant_id=uuid.uuid4(),
        role="SALES_PDF", storage_kind="ONEDRIVE", uri="onedrive://drive/item",
        original_filename="score.pdf", source_channel="onedrive", source_external_id="drive:item",
        source_version="etag", size_bytes=len(pdf), public_share_allowed=False, row_version=1)
    witness = sales_pdf_witness(asset, variant_id=asset.variant_id)
    assert load_sales_pdf(asset, witness) == pdf
    graph.etag = "changed"
    with pytest.raises(ValueError, match="source changed"):
        load_sales_pdf(asset, witness)
