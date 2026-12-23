"""Baseline schema matching the original create_all layout."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0001_initial"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("alert_id", sa.String(length=64), nullable=False),
        sa.Column("camera_id", sa.String(length=64), nullable=False),
        sa.Column("detected_object", sa.String(length=40), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("review_level", sa.String(length=16), nullable=False),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
        sa.Column("temporary_person_id", sa.String(length=24), nullable=True),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.CheckConstraint("status in ('pending','confirmed','dismissed')", name="ck_alerts_status"),
        sa.PrimaryKeyConstraint("alert_id"),
    )
    op.create_index("ix_alerts_camera_id", "alerts", ["camera_id"], unique=False)
    op.create_index("ix_alerts_detected_object", "alerts", ["detected_object"], unique=False)
    op.create_index("ix_alerts_received_at", "alerts", ["received_at"], unique=False)
    op.create_index("ix_alerts_state_time", "alerts", ["status", "received_at"], unique=False)

    op.create_table(
        "camera_heartbeats",
        sa.Column("camera_id", sa.String(length=64), nullable=False),
        sa.Column("last_seen", sa.DateTime(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint("camera_id"),
    )
    op.create_index(
        "ix_camera_heartbeats_last_seen", "camera_heartbeats", ["last_seen"], unique=False
    )

    op.create_table(
        "reviews",
        sa.Column("alert_id", sa.String(length=64), nullable=False),
        sa.Column("reviewer", sa.String(length=32), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.CheckConstraint("decision in ('confirmed','dismissed')", name="ck_reviews_decision"),
        sa.ForeignKeyConstraint(["alert_id"], ["alerts.alert_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("alert_id"),
    )


def downgrade() -> None:
    op.drop_table("reviews")
    op.drop_index("ix_camera_heartbeats_last_seen", table_name="camera_heartbeats")
    op.drop_table("camera_heartbeats")
    op.drop_index("ix_alerts_state_time", table_name="alerts")
    op.drop_index("ix_alerts_received_at", table_name="alerts")
    op.drop_index("ix_alerts_detected_object", table_name="alerts")
    op.drop_index("ix_alerts_camera_id", table_name="alerts")
    op.drop_table("alerts")
