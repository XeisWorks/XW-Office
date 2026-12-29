"""Separate PLC response and source event timestamps."""
from alembic import op
import sqlalchemy as sa

revision = "042_shipping_evidence"
down_revision = "041_copilot_print"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plc_shipment", sa.Column("responded_at", sa.DateTime(timezone=True)))
    with op.batch_alter_table("plc_tracking_event") as batch:
        batch.add_column(sa.Column("mode", sa.String(8), server_default="LEGACY", nullable=False))
        batch.add_column(sa.Column("source_time", sa.String(64), server_default="", nullable=False))
        batch.drop_constraint("uq_plc_tracking_code_event", type_="unique")
        batch.create_unique_constraint("uq_plc_tracking_code_event", ["mode", "tracking_code", "event_id"])


def downgrade() -> None:
    with op.batch_alter_table("plc_tracking_event") as batch:
        batch.drop_constraint("uq_plc_tracking_code_event", type_="unique")
        batch.create_unique_constraint("uq_plc_tracking_code_event", ["tracking_code", "event_id"])
        batch.drop_column("mode")
        batch.drop_column("source_time")
    op.drop_column("plc_shipment", "responded_at")
