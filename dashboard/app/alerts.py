"""Durable alerts. The dashboard reads this queue with a short polling interval."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import Integer, cast, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .config import Settings
from .database import Alert, Camera, Review
from .schemas import (
    AlertOut,
    CameraOut,
    Category,
    Charts,
    Level,
    Heartbeat,
    Page,
    PolicyAlert,
    ReviewInput,
    Status,
    Summary,
)


def now_utc() -> datetime:
    return datetime.now(UTC)


def insert_for(db: Session):
    return pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert


def capture(db: Session, payload: PolicyAlert, hours: int = 24) -> bool:
    """An identical retry within retention is safe; expired or changed IDs conflict."""
    now = now_utc()
    cutoff = now - timedelta(hours=hours)
    fields = payload.model_dump()
    stmt = insert_for(db)(Alert).values(**fields, received_at=now, status="pending")
    created = db.execute(stmt.on_conflict_do_nothing(index_elements=["alert_id"])).rowcount
    if not created:
        old = db.get(Alert, payload.alert_id)
        if old is None:
            raise HTTPException(409, "alert_id_conflict")
        if old.received_at < cutoff:
            # Do not acknowledge an expired alert awaiting cleanup or extend its retention.
            raise HTTPException(409, "alert_id_expired")
        if any(getattr(old, k) != v for k, v in fields.items()):
            raise HTTPException(409, "alert_id_conflict")
    db.commit()
    return bool(created)


def load_alert(db: Session, alert_id: str, hours: int) -> AlertOut:
    alert = db.get(Alert, alert_id, populate_existing=True)
    if alert is None or alert.received_at < now_utc() - timedelta(hours=hours):
        raise HTTPException(404, "alert_not_found")
    return AlertOut.model_validate(alert, from_attributes=True)


def decide(db: Session, alert_id: str, data: ReviewInput, operator: str, hours: int) -> AlertOut:
    # A single conditional UPDATE prevents two reviewers from racing to decide.
    changed = db.execute(
        update(Alert)
        .where(
            Alert.alert_id == alert_id,
            Alert.status == "pending",
            Alert.received_at >= now_utc() - timedelta(hours=hours),
        )
        .values(status=data.decision)
    ).rowcount
    if not changed:
        load_alert(db, alert_id, hours)
        raise HTTPException(409, "already_reviewed")
    db.add(
        Review(
            alert_id=alert_id,
            reviewer=operator,
            reviewed_at=now_utc(),
            note=data.note or None,
            decision=data.decision,
        )
    )
    db.flush()
    result = load_alert(db, alert_id, hours)
    db.commit()
    return result


def heartbeat(db: Session, data: Heartbeat) -> CameraOut:
    at = now_utc()
    stmt = insert_for(db)(Camera).values(camera_id=data.camera_id, state=data.state, last_seen=at)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["camera_id"],
            set_={"state": data.state, "last_seen": at},
            where=Camera.last_seen <= at,
        )
    )
    db.commit()
    return CameraOut(**data.model_dump(), last_seen=at)


def chart_counts(db: Session, start: datetime, hours: int) -> Charts:
    """Twenty-four equal intervals across the requested window, before page filters."""
    bucket_width = hours * 3600 / 24
    if db.get_bind().dialect.name == "sqlite":
        seconds = (func.julianday(Alert.received_at) - func.julianday(start.isoformat())) * 86400
        bucket = cast(seconds / bucket_width, Integer)
    else:
        seconds = func.extract("epoch", Alert.received_at) - start.timestamp()
        bucket = cast(func.floor(seconds / bucket_width), Integer)
    series = {k: [0] * 24 for k in ("total", "pending", "confirmed", "dismissed", "high")}
    categories = {}
    query = (
        select(
            bucket.label("bucket"),
            Alert.status,
            Alert.detected_object,
            Alert.review_level,
            func.count(),
        )
        .where(Alert.received_at >= start)
        .group_by("bucket", Alert.status, Alert.detected_object, Alert.review_level)
    )
    for pos, status, obj, level, count in db.execute(query):
        index = min(max(pos, 0), 23)
        series["total"][index] += count
        series[status][index] += count
        if level == "high":
            series["high"][index] += count
        categories[obj] = categories.get(obj, 0) + count
    return Charts(hours=hours, categories=categories, series=series)


def overview(
    db: Session,
    cfg: Settings,
    status: Status | None,
    category: Category | None,
    q: str,
    offset: int,
    limit: int,
    priority: Level | None = None,
    hours: int | None = None,
    charts: bool = False,
) -> Page:
    now = now_utc()
    window = min(hours or cfg.retention_hours, cfg.retention_hours)
    cutoff = now - timedelta(hours=window)
    fresh = Alert.received_at >= cutoff
    graph = chart_counts(db, cutoff, window) if charts else None
    counts = {"pending": 0, "confirmed": 0, "dismissed": 0}
    if graph:
        counts.update({key: sum(graph.series[key]) for key in counts})
    else:
        totals = select(Alert.status, func.count()).where(fresh).group_by(Alert.status)
        counts.update(dict(db.execute(totals).all()))
    filters = [fresh]
    has_filter = False
    if status:
        filters.append(Alert.status == status)
        has_filter = True
    if priority:
        filters.append(Alert.review_level == priority)
        has_filter = True
    if category:
        filters.append(Alert.detected_object == category)
        has_filter = True
    search = q.strip()
    if search:
        # Literal substring search, even if a camera name contains underscores.
        filters.append(
            or_(
                *(
                    col.icontains(search, autoescape=True)
                    for col in (Alert.camera_id, Alert.alert_id, Alert.event_type)
                )
            )
        )
        has_filter = True
    order = (Alert.received_at.desc(), Alert.alert_id.desc())
    total_all = sum(counts.values())
    total = (
        db.scalar(select(func.count()).select_from(Alert).where(*filters))
        if has_filter
        else total_all
    )
    items = (
        [
            AlertOut.model_validate(row, from_attributes=True)
            for row in db.scalars(
                select(Alert).where(*filters).order_by(*order).limit(limit).offset(offset)
            )
        ]
        if total
        else []
    )
    if not counts["pending"]:
        latest = None
    elif status == "pending" and not priority and not category and not search and not offset and items:
        latest = items[0].alert_id
    else:
        latest = db.scalar(
            select(Alert.alert_id)
            .where(fresh, Alert.status == "pending")
            .order_by(*order)
            .limit(1)
        )
    cameras = []
    camera_cutoff = now - timedelta(hours=cfg.retention_hours)
    for cam in db.scalars(
        select(Camera).where(Camera.last_seen >= camera_cutoff).order_by(Camera.camera_id)
    ):
        state = cam.state
        if state == "online" and (now - cam.last_seen).total_seconds() > cfg.heartbeat_seconds:
            state = "stale"
        cameras.append(CameraOut(camera_id=cam.camera_id, last_seen=cam.last_seen, state=state))
    return Page(
        charts=graph,
        items=items,
        total=total,
        counts=Summary(**counts, total=total_all),
        cameras=cameras,
        server_time=now,
        latest_pending=latest,
        retention_hours=cfg.retention_hours,
    )


def purge(engine, hours: int):
    cutoff = now_utc() - timedelta(hours=hours)
    with Session(engine) as db, db.begin():
        # The review row is removed by the foreign key in the same transaction.
        db.execute(delete(Alert).where(Alert.received_at < cutoff))
        db.execute(delete(Camera).where(Camera.last_seen < cutoff))
