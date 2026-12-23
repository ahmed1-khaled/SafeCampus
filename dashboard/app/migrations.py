"""Safe Alembic migration runner with legacy create_all schema verification."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import inspect

from alembic import command

from .database import engine_for, init_sqlite_wal

ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = ROOT / "alembic.ini"
ALEMBIC_DIR = ROOT / "alembic"

EXPECTED_COLUMNS = {
    "alerts": {
        "alert_id": False,
        "camera_id": False,
        "detected_object": False,
        "event_type": False,
        "review_level": False,
        "timestamp": False,
        "temporary_person_id": True,
        "session_id": True,
        "received_at": False,
        "status": False,
    },
    "reviews": {
        "alert_id": False,
        "reviewer": False,
        "decision": False,
        "reviewed_at": False,
        "note": True,
    },
    "camera_heartbeats": {
        "camera_id": False,
        "last_seen": False,
        "state": False,
    },
}

EXPECTED_PKS = {
    "alerts": ["alert_id"],
    "reviews": ["alert_id"],
    "camera_heartbeats": ["camera_id"],
}


def _alembic_config() -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("path_separator", "os")
    return cfg


def _is_legacy_schema_compatible(inspector) -> bool:
    for table, expected_cols in EXPECTED_COLUMNS.items():
        cols = {c["name"]: bool(c.get("nullable", True)) for c in inspector.get_columns(table)}
        if cols != expected_cols:
            return False
        pk = inspector.get_pk_constraint(table).get("constrained_columns") or []
        if pk != EXPECTED_PKS[table]:
            return False

    fks = inspector.get_foreign_keys("reviews")
    if len(fks) != 1:
        return False
    fk = fks[0]
    if (
        fk.get("referred_table") != "alerts"
        or fk.get("constrained_columns") != ["alert_id"]
        or fk.get("referred_columns") != ["alert_id"]
        or fk.get("options", {}).get("ondelete") != "CASCADE"
    ):
        return False

    # Do not adopt 0001 baseline if partial 0002 constraints or foreign constraints exist unexpectedly.
    existing_checks = {
        c.get("name")
        for tbl in ("alerts", "camera_heartbeats")
        for c in inspector.get_check_constraints(tbl)
    }
    if existing_checks & {
        "ck_alerts_detected_object",
        "ck_alerts_review_level",
        "ck_camera_heartbeats_state",
    }:
        return False

    return True


def ensure_schema(database_url: str) -> None:
    """Apply pending migrations on fresh or verified legacy create_all databases."""
    engine = engine_for(database_url)
    try:
        init_sqlite_wal(engine)
        cfg = _alembic_config()
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        business_tables = set(EXPECTED_COLUMNS)

        if "alembic_version" in tables:
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
            return

        if tables.isdisjoint(business_tables):
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
            return

        if business_tables.issubset(tables):
            if not _is_legacy_schema_compatible(inspector):
                raise RuntimeError(
                    "Existing database schema is incompatible with SafeCampus AI; refusing to stamp or overwrite."
                )
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.stamp(cfg, "0001_initial")
                command.upgrade(cfg, "head")
            return

        raise RuntimeError(
            "Partial or unrecognized database schema detected; refusing to initialize or overwrite."
        )
    finally:
        engine.dispose()
