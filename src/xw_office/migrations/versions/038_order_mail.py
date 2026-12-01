"""Store order mail references and per-message review state."""
from alembic import op
import sqlalchemy as sa

revision = "038_order_mail"
down_revision = "037_plc_parcel_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "order_mail" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "order_mail",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("mailbox", sa.String(254), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sender", sa.String(254), nullable=False),
        sa.Column("subject", sa.String(512), nullable=False),
        sa.Column("preview", sa.Text(), nullable=False),
        sa.Column("outlook_url", sa.Text(), nullable=False),
        sa.Column("wix_number", sa.String(32), nullable=False),
        sa.Column("invoice_number", sa.String(32), nullable=False),
        sa.Column("wix_id", sa.String(64), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_order_mail_wix", "order_mail", ["mailbox", "wix_number", "reviewed_at"])
    op.create_index("ix_order_mail_invoice", "order_mail", ["mailbox", "invoice_number", "reviewed_at"])


def downgrade() -> None:
    op.drop_table("order_mail")
