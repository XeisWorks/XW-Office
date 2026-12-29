"""Shared document identities, print claims and correction history."""
from alembic import op
import sqlalchemy as sa

revision = "043_shipping_ledger"
down_revision = "042_shipping_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plc_shipment", sa.Column("tenant", sa.String(128), server_default="", nullable=False))
    op.add_column("plc_shipment", sa.Column("recovery_json", sa.Text(), server_default="", nullable=False))
    with op.batch_alter_table("plc_tracking_event") as batch:
        batch.add_column(sa.Column("tenant", sa.String(128), server_default="", nullable=False))
        batch.drop_constraint("uq_plc_tracking_code_event", type_="unique")
        batch.create_unique_constraint("uq_plc_tracking_code_event", ["tenant", "mode", "tracking_code", "event_id"])
    op.create_table(
        "shipping_document",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("invoice_id", sa.String(128), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("snapshot", sa.String(64), nullable=False),
        sa.Column("archive_key", sa.Text, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("manifest", sa.Text, nullable=False),
        sa.Column("shipment_key", sa.String(64)),
        sa.Column("created", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("scope", "version", name="uq_shipping_document_version"),
        sa.UniqueConstraint("scope", "snapshot", name="uq_shipping_document_snapshot"),
    )
    op.create_index("ix_shipping_document_shipment_key", "shipping_document", ["shipment_key"])
    op.create_table(
        "shipping_print",
        sa.Column("claim", sa.String(64), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("shipping_document.id"), nullable=False),
        sa.Column("job_id", sa.String(64), unique=True),
        sa.Column("claimed", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("queued", sa.DateTime(timezone=True)),
        sa.Column("confirmed", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "shipping_change",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("payload", sa.Text, nullable=False),
        sa.Column("created", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_shipping_change_scope", "shipping_change", ["scope"])


def downgrade() -> None:
    op.drop_table("shipping_change")
    op.drop_table("shipping_print")
    op.drop_table("shipping_document")
    with op.batch_alter_table("plc_tracking_event") as batch:
        batch.drop_constraint("uq_plc_tracking_code_event", type_="unique")
        batch.create_unique_constraint("uq_plc_tracking_code_event", ["mode", "tracking_code", "event_id"])
        batch.drop_column("tenant")
    op.drop_column("plc_shipment", "recovery_json")
    op.drop_column("plc_shipment", "tenant")
