"""Migration contract for existing, unmodified channel mappings."""
from __future__ import annotations

import importlib

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError


def test_variant_identity_upgrade_preserves_rows_and_refuses_lossy_downgrade():
    migration = importlib.import_module("xw_office.migrations.versions.039_wix_variant_identity")
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE channel_mapping (
                id TEXT PRIMARY KEY, channel TEXT NOT NULL, entity_type TEXT NOT NULL,
                internal_entity_id TEXT NOT NULL, external_id TEXT NOT NULL, external_parent_id TEXT,
                CONSTRAINT uq_channel_mapping_external UNIQUE (channel, entity_type, external_id),
                CONSTRAINT uq_channel_mapping_internal UNIQUE (channel, entity_type, internal_entity_id)
            )
        """))
        conn.execute(text("CREATE INDEX ix_channel_mapping_internal_entity_id ON channel_mapping (internal_entity_id)"))
        insert = text("INSERT INTO channel_mapping VALUES (:id, :channel, :kind, :id, :external, :parent)")

        def add(id, channel, kind, external, parent=None):
            conn.execute(insert, dict(id=id, channel=channel, kind=kind, external=external, parent=parent))

        add("a", "wix", "variant", "v1", "p1")
        add("legacy", "wix", "variant", "v2")
        add("part", "sevdesk", "variant", "v1")
        add("parent", "wix", "product", "p1")
        original = conn.execute(text("SELECT * FROM channel_mapping ORDER BY id")).all()
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert conn.execute(text("SELECT * FROM channel_mapping ORDER BY id")).all() == original
        assert "ix_channel_mapping_internal_entity_id" in {i["name"] for i in inspect(conn).get_indexes("channel_mapping")}
        add("b", "wix", "variant", "v1", "p2")
        for args in [
            ("c", "wix", "variant", "v1", "p2"),
            ("d", "wix", "variant", "v2", None),
            ("e", "sevdesk", "variant", "v1", "other"),
            ("f", "wix", "product", "p1", "other"),
        ]:
            with pytest.raises(IntegrityError):
                add(*args)
        with pytest.raises(RuntimeError, match="without losing mappings"):
            migration.downgrade()
        assert conn.execute(text("SELECT COUNT(*) FROM channel_mapping")).scalar_one() == 5
        conn.execute(text("DELETE FROM channel_mapping WHERE id='b'"))
        migration.downgrade()
        assert conn.execute(text("SELECT * FROM channel_mapping ORDER BY id")).all() == original
        with pytest.raises(IntegrityError):
            add("b", "wix", "variant", "v1", "p2")
