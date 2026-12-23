"""Portable SQLAlchemy tables. Times are UTC in both storage engines."""

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


class UtcTime(TypeDecorator):
    impl = DateTime(timezone=True)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(DateTime(timezone=True))
        return dialect.type_descriptor(DateTime())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Timezone required")
        if dialect.name == "postgresql":
            return value.astimezone(UTC)
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint("status in ('pending','confirmed','dismissed')", name="ck_alerts_status"),
        CheckConstraint(
            "detected_object in ('suitcase','knife','cigarette','vape','torn_pants',"
            "'smartphone','smartwatch')",
            name="ck_alerts_detected_object",
        ),
        CheckConstraint("review_level in ('low','medium','high')", name="ck_alerts_review_level"),
        Index("ix_alerts_state_time", "status", "received_at"),
    )
    alert_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(64), index=True)
    detected_object: Mapped[str] = mapped_column(String(40), index=True)
    event_type: Mapped[str] = mapped_column(String(64))
    review_level: Mapped[str] = mapped_column(String(16))
    timestamp: Mapped[datetime] = mapped_column(UtcTime())
    temporary_person_id: Mapped[str | None] = mapped_column(String(24))
    session_id: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(UtcTime(), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    review: Mapped["Review | None"] = relationship(lazy="joined", passive_deletes=True)


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint("decision in ('confirmed','dismissed')", name="ck_reviews_decision"),
    )
    alert_id: Mapped[str] = mapped_column(
        ForeignKey("alerts.alert_id", ondelete="CASCADE"), primary_key=True
    )
    reviewer: Mapped[str] = mapped_column(String(32))
    decision: Mapped[str] = mapped_column(String(16))
    reviewed_at: Mapped[datetime] = mapped_column(UtcTime())
    note: Mapped[str | None] = mapped_column(String(300))


class Camera(Base):
    __tablename__ = "camera_heartbeats"
    __table_args__ = (
        CheckConstraint("state in ('online','offline')", name="ck_camera_heartbeats_state"),
    )
    camera_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_seen: Mapped[datetime] = mapped_column(UtcTime(), index=True)
    state: Mapped[str] = mapped_column(String(16))


def init_sqlite_wal(engine):
    """Enable WAL once at startup rather than on every pooled connection."""
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA journal_mode=WAL")


def engine_for(url: str):
    options = {"check_same_thread": False, "timeout": 10} if url.startswith("sqlite:") else {}
    engine = create_engine(url, connect_args=options, pool_pre_ping=True, hide_parameters=True)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _sqlite(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

    return engine
