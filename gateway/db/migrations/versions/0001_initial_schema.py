"""initial gateway schema — devices, certificates, auth_events,
attack_incidents, policy_violations

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-06-20

Production Alembic migration (Task 10.6). Mirrors gateway/db/schema.sql.
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "devices",
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column("device_class", sa.String(64), nullable=False, server_default="esp32_v1"),
        sa.Column("firmware_hash", sa.String(128), nullable=False, server_default=""),
        sa.Column("trust_level", sa.String(16), nullable=False, server_default="unverified"),
        sa.Column("status", sa.String(16), nullable=False, server_default="enrolled"),
        sa.Column("segment_id", sa.String(64)),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("last_seen", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table(
        "certificates",
        sa.Column("serial", sa.BigInteger, primary_key=True),
        sa.Column("device_id", sa.String(64),
                  sa.ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False),
        sa.Column("thumbprint", sa.String(128), nullable=False, unique=True),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("not_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("revoked_reason", sa.String(128)),
        sa.Column("issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("idx_certificates_device", "certificates", ["device_id"])

    op.create_table(
        "auth_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("event", sa.String(48), nullable=False),
        sa.Column("success", sa.Boolean, nullable=False),
        sa.Column("trust_level", sa.String(16)),
        sa.Column("request_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("idx_auth_events_device", "auth_events", ["device_id", "created_at"])

    op.create_table(
        "attack_incidents",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("device_id", sa.String(64),
                  sa.ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False),
        sa.Column("attack_type", sa.String(32), nullable=False),
        sa.Column("confidence", sa.Float, nullable=False, server_default="0"),
        sa.Column("risk_level", sa.String(16), nullable=False, server_default="LOW"),
        sa.Column("response_action", sa.String(48)),
        sa.Column("response_time_ms", sa.Float),
        sa.Column("detected_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("idx_attack_incidents_device", "attack_incidents",
                    ["device_id", "detected_at"])

    op.create_table(
        "policy_violations",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("policy_id", sa.String(64)),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("risk_score", sa.Float),
        sa.Column("reason", sa.String(256)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("idx_policy_violations_device", "policy_violations",
                    ["device_id", "created_at"])


def downgrade() -> None:
    op.drop_table("policy_violations")
    op.drop_table("attack_incidents")
    op.drop_table("auth_events")
    op.drop_table("certificates")
    op.drop_table("devices")
