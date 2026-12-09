"""Scope Wix variant mappings by their product parent; preserve legacy rows."""
from alembic import op
import sqlalchemy as sa

revision = "039_wix_variant_identity"
down_revision = "038_order_mail"
branch_labels = None
depends_on = None

_SCOPED = "channel = 'wix' AND entity_type = 'variant' AND external_parent_id IS NOT NULL AND external_parent_id <> ''"


def upgrade() -> None:
    with op.batch_alter_table("channel_mapping") as batch:
        batch.drop_constraint("uq_channel_mapping_external", type_="unique")
    op.create_index(
        "uq_channel_mapping_external_global", "channel_mapping",
        ["channel", "entity_type", "external_id"], unique=True,
        sqlite_where=sa.text(f"NOT ({_SCOPED})"), postgresql_where=sa.text(f"NOT ({_SCOPED})"),
    )
    op.create_index(
        "uq_channel_mapping_wix_variant", "channel_mapping",
        ["channel", "entity_type", "external_parent_id", "external_id"], unique=True,
        sqlite_where=sa.text(_SCOPED), postgresql_where=sa.text(_SCOPED),
    )


def downgrade() -> None:
    duplicate = op.get_bind().execute(sa.text(
        "SELECT 1 FROM channel_mapping GROUP BY channel, entity_type, external_id HAVING COUNT(*) > 1 LIMIT 1"
    )).first()
    if duplicate is not None:
        raise RuntimeError("Cannot restore global Wix variant uniqueness without losing mappings.")
    op.drop_index("uq_channel_mapping_wix_variant", table_name="channel_mapping")
    op.drop_index("uq_channel_mapping_external_global", table_name="channel_mapping")
    with op.batch_alter_table("channel_mapping") as batch:
        batch.create_unique_constraint("uq_channel_mapping_external", ["channel", "entity_type", "external_id"])
