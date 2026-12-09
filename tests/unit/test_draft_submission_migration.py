import importlib
import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, text


def test_draft_submission_migration_preserves_historical_data():
    migration = importlib.import_module("xw_office.migrations.versions.040_draft_submission")
    with create_engine("sqlite:///:memory:").begin() as conn:
        conn.execute(text("CREATE TABLE product_draft (id TEXT PRIMARY KEY, data JSON NOT NULL)"))
        conn.execute(text("INSERT INTO product_draft VALUES ('existing', '{}')"))
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert conn.execute(text("SELECT data, submission FROM product_draft")).one() == ("{}", "{}")
        conn.execute(text("UPDATE product_draft SET submission = '{\"product_id\": \"p1\"}'"))
        with pytest.raises(RuntimeError, match="Cannot discard"):
            migration.downgrade()
        conn.execute(text("UPDATE product_draft SET submission = '{}'"))
        migration.downgrade()
        assert conn.execute(text("SELECT id, data FROM product_draft")).one() == ("existing", "{}")
