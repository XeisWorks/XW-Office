"""Persist the immutable handoff from a wizard draft to onboarding jobs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "040_draft_submission"
down_revision = "039_wix_variant_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("product_draft", sa.Column("submission", sa.JSON().with_variant(JSONB(), "postgresql"),
        nullable=False, server_default=sa.text("'{}'")))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM product_draft WHERE CAST(submission AS TEXT) <> '{}' LIMIT 1")).first():
        raise RuntimeError("Cannot discard submitted draft associations.")
    with op.batch_alter_table("product_draft") as batch:
        batch.drop_column("submission")
