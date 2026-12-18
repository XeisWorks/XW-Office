"""Add opt-in CoPilot remote print station and job state."""
from alembic import op
import sqlalchemy as sa

revision = "041_copilot_print"
down_revision = "040_draft_submission"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "copilot_print_stations",
        sa.Column("station_id", sa.String(128), primary_key=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("catalog", sa.JSON(), nullable=False),
        sa.Column("profiles", sa.JSON(), nullable=False),
    )
    op.create_table(
        "copilot_print_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("request_key", sa.String(64), unique=True, nullable=False),
        sa.Column("owner", sa.String(254), nullable=False),
        sa.Column("station_id", sa.String(128), nullable=False),
        sa.Column("article_id", sa.String(128), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("copies", sa.Integer(), nullable=False),
        sa.Column("profiles", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_id", sa.String(36)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("receipt_ids", sa.JSON(), nullable=False),
    )
    op.create_index("ix_copilot_print_jobs_station_id", "copilot_print_jobs", ["station_id"])


def downgrade() -> None:
    op.drop_table("copilot_print_jobs")
    op.drop_table("copilot_print_stations")
