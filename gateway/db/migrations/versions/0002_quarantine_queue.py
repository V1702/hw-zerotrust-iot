"""quarantine_queue — uncertainty triage queue (FUTURE_WORK §4 T3)

Revision ID: 0002_quarantine_queue
Revises: 0001_initial_schema
Create Date: 2026-08-01

Mirrors the quarantine_queue block in gateway/db/schema.sql. Additive: no
existing table is touched, and the table stays empty unless ZT_TRIAGE_BAND is
set. `downgrade()` drops it cleanly, so the migration is reversible in both
directions — nothing else references it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_quarantine_queue"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quarantine_queue",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("board_serial", sa.String(64)),
        sa.Column("window_id", sa.String(64)),
        sa.Column("model_version", sa.String(16), nullable=False, server_default=""),
        sa.Column("triage_band", sa.String(32), nullable=False, server_default=""),
        sa.Column("predicted_class", sa.String(32), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float, nullable=False, server_default="0"),
        sa.Column("margin", sa.Float, nullable=False, server_default="0"),
        # JSON as TEXT: portable across the PostgreSQL production path and the
        # SQLite dev mirror without a dialect-specific type.
        sa.Column("probs", sa.Text),
        sa.Column("features", sa.Text),
        sa.Column("quarantined_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        # NULL until a human rules. Adjudication is always asynchronous.
        sa.Column("verdict", sa.String(16)),
        sa.Column("adjudicator", sa.String(64)),
        sa.Column("verdict_note", sa.String(256)),
        sa.Column("verdict_at", sa.DateTime(timezone=True)),
    )
    op.create_index("idx_quarantine_queue_device", "quarantine_queue",
                    ["device_id", "quarantined_at"])
    op.create_index("idx_quarantine_queue_pending", "quarantine_queue",
                    ["verdict", "quarantined_at"])


def downgrade() -> None:
    op.drop_index("idx_quarantine_queue_pending", table_name="quarantine_queue")
    op.drop_index("idx_quarantine_queue_device", table_name="quarantine_queue")
    op.drop_table("quarantine_queue")
