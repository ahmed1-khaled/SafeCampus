"""Add category/level/state constraints and explicit UTC TIMESTAMPTZ on PostgreSQL."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_constraints_and_tz"
down_revision: str | Sequence[str] | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OBJECTS_CHECK = "detected_object in ('suitcase','knife','cigarette','vape','torn_pants')"
LEVELS_CHECK = "review_level in ('low','medium','high')"
STATES_CHECK = "state in ('online','offline')"


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "sqlite":
        existing_alert_checks = {
            c.get("name") for c in sa.inspect(bind).get_check_constraints("alerts")
        }
        with op.batch_alter_table("alerts", schema=None) as batch_op:
            if "ck_alerts_status" not in existing_alert_checks:
                batch_op.create_check_constraint(
                    "ck_alerts_status", "status in ('pending','confirmed','dismissed')"
                )
            batch_op.create_check_constraint("ck_alerts_detected_object", OBJECTS_CHECK)
            batch_op.create_check_constraint("ck_alerts_review_level", LEVELS_CHECK)
        with op.batch_alter_table("camera_heartbeats", schema=None) as batch_op:
            batch_op.create_check_constraint("ck_camera_heartbeats_state", STATES_CHECK)
        return

    op.create_check_constraint("ck_alerts_detected_object", "alerts", OBJECTS_CHECK)
    op.create_check_constraint("ck_alerts_review_level", "alerts", LEVELS_CHECK)
    op.create_check_constraint("ck_camera_heartbeats_state", "camera_heartbeats", STATES_CHECK)

    if dialect == "postgresql":
        # Legacy create_all stored naive UTC timestamps; interpret them explicitly as UTC.
        for table, column in (
            ("alerts", "timestamp"),
            ("alerts", "received_at"),
            ("reviews", "reviewed_at"),
            ("camera_heartbeats", "last_seen"),
        ):
            op.alter_column(
                table,
                column,
                existing_type=sa.DateTime(),
                type_=sa.DateTime(timezone=True),
                existing_nullable=False,
                postgresql_using=f'"{column}" AT TIME ZONE \'UTC\'',
            )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        with op.batch_alter_table("camera_heartbeats", schema=None) as batch_op:
            batch_op.drop_constraint("ck_camera_heartbeats_state", type_="check")
        with op.batch_alter_table("alerts", schema=None) as batch_op:
            batch_op.drop_constraint("ck_alerts_review_level", type_="check")
            batch_op.drop_constraint("ck_alerts_detected_object", type_="check")
        return

    if dialect == "postgresql":
        for table, column in (
            ("camera_heartbeats", "last_seen"),
            ("reviews", "reviewed_at"),
            ("alerts", "received_at"),
            ("alerts", "timestamp"),
        ):
            op.alter_column(
                table,
                column,
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(),
                existing_nullable=False,
                postgresql_using=f'"{column}" AT TIME ZONE \'UTC\'',
            )

    op.drop_constraint("ck_camera_heartbeats_state", "camera_heartbeats", type_="check")
    op.drop_constraint("ck_alerts_review_level", "alerts", type_="check")
    op.drop_constraint("ck_alerts_detected_object", "alerts", type_="check")
