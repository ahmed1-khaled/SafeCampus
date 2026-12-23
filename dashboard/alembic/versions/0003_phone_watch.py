"""Allow smartphone and smartwatch alerts."""

from alembic import op

revision = "0003_phone_watch"
down_revision = "0002_constraints_and_tz"
branch_labels = None
depends_on = None

NAME = "ck_alerts_detected_object"
OLD = "detected_object in ('suitcase','knife','cigarette','vape','torn_pants')"
NEW = (
    "detected_object in ('suitcase','knife','cigarette','vape','torn_pants',"
    "'smartphone','smartwatch')"
)


def _replace(check: str) -> None:
    sqlite = op.get_bind().dialect.name == "sqlite"
    if sqlite:
        # SQLite rebuilds the alerts table; dropping the old one would cascade
        # to reviews, so keep a copy and put the rows back.
        op.execute("CREATE TEMPORARY TABLE reviews_backup AS SELECT * FROM reviews")
    with op.batch_alter_table("alerts") as batch_op:
        batch_op.drop_constraint(NAME, type_="check")
        batch_op.create_check_constraint(NAME, check)
    if sqlite:
        op.execute("INSERT OR IGNORE INTO reviews SELECT * FROM reviews_backup")
        op.execute("DROP TABLE reviews_backup")


def upgrade() -> None:
    _replace(NEW)


def downgrade() -> None:
    # Fails on purpose while phone or watch alerts are still stored.
    _replace(OLD)
