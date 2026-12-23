"""API and same-origin dashboard. No seed data or simulated events."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from . import alerts
from .auth import COOKIE, SESSION_TTL, Access, Principal, _client_id
from .config import Settings, load_settings
from .database import engine_for, init_sqlite_wal
from .migrations import ensure_schema
from .schemas import (
    AlertOut,
    CameraOut,
    Category,
    Heartbeat,
    Identifier,
    Level,
    Page,
    PolicyAlert,
    ReviewInput,
    SessionStatus,
    Status,
)

LOG = logging.getLogger("uvicorn.error")
STATIC = Path(__file__).parent / "static"
PREFIX = "/api/v1"


@dataclass
class CleanupMonitor:
    status: str = "starting"
    last_success_at: datetime | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    task: asyncio.Task | None = None

    def record_success(self) -> None:
        self.status = "ok"
        self.last_success_at = datetime.now(UTC)
        self.last_error = None
        self.consecutive_failures = 0

    def record_failure(self, exc: Exception) -> None:
        self.status = "degraded"
        self.last_error = type(exc).__name__
        self.consecutive_failures += 1

    def snapshot(self) -> dict:
        current = self.status
        if self.task is not None and self.task.done():
            current = "stopped"
        return {
            "status": current,
            "last_success_at": (
                self.last_success_at.isoformat().replace("+00:00", "Z")
                if self.last_success_at
                else None
            ),
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error,
        }


def create_app(settings: Settings | None = None, ticket: str | None = None) -> FastAPI:
    cfg = settings or load_settings()
    engine = engine_for(cfg.database_url)
    auth = Access(cfg, ticket)
    reviewer = auth.require("reviewer")
    monitor = CleanupMonitor()

    async def cleanup():
        while True:
            await asyncio.sleep(60)
            auth.prune_expired()
            try:
                await asyncio.to_thread(alerts.purge, engine, cfg.retention_hours)
            except SQLAlchemyError as exc:
                monitor.record_failure(exc)
                LOG.error("Retention cleanup could not reach the database. Retrying in one minute.")
            except Exception as exc:
                monitor.record_failure(exc)
                LOG.error(
                    "Retention cleanup failed unexpectedly (%s). Retrying in one minute.",
                    type(exc).__name__,
                )
            else:
                monitor.record_success()

    @asynccontextmanager
    async def lifespan(_):
        await asyncio.to_thread(ensure_schema, cfg.database_url)
        await asyncio.to_thread(init_sqlite_wal, engine)
        await asyncio.to_thread(alerts.purge, engine, cfg.retention_hours)
        monitor.record_success()
        task = asyncio.create_task(cleanup())
        monitor.task = task
        auth.activate_ticket()
        try:
            yield
        finally:
            monitor.task = None
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            engine.dispose()

    app = FastAPI(
        title="SafeCampus AI",
        version="0.1.0",
        lifespan=lifespan,
        description="Policy alerts, video reader health and human review. Authorize with the key for your role.",
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json" if cfg.docs else None,
    )
    app.state.engine = engine
    app.state.cleanup_monitor = monitor
    app.state.access = auth
    if cfg.docs:
        bundle = Path(__file__).parent / "swagger"

        @app.get("/docs", include_in_schema=False)
        def api_docs():
            return FileResponse(bundle / "index.html")

        app.mount("/docs/assets", StaticFiles(directory=bundle), name="swagger")

    def session():
        with Session(engine) as db:
            yield db

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/docs"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            )
        else:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
        if request.url.path.startswith(PREFIX):
            route = getattr(request.scope.get("route"), "path", "unknown")
            level = (
                logging.INFO
                if request.method != "GET" or response.status_code >= 400
                else logging.DEBUG
            )
            LOG.log(
                level,
                "actor=%s method=%s route=%s status=%s",
                getattr(request.state, "actor", "-"),
                request.method,
                route,
                response.status_code,
            )
        return response

    @app.exception_handler(RequestValidationError)
    async def bad_input(_, exc):
        # Never reflect the raw request, private extra fields or review notes.
        fields = [
            ".".join(map(str, e["loc"])) for e in exc.errors() if e["type"] != "extra_forbidden"
        ]
        return JSONResponse({"detail": "invalid_request", "fields": fields}, status_code=422)

    @app.exception_handler(SQLAlchemyError)
    async def database_issue(_, exc):
        LOG.error("Database request failed (%s)", type(exc).__name__)
        return JSONResponse({"detail": "database_unavailable"}, status_code=503)

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/health", tags=["System"])
    def health(
        response: Response,
        details: bool = False,
        db: Session = Depends(session),
    ):
        db.execute(text("SELECT 1"))
        snap = monitor.snapshot()
        health_headers = {
            "X-Cleanup-Status": snap["status"],
            "X-Cleanup-Last-Success": snap["last_success_at"] or "none",
        }
        if snap["status"] in {"degraded", "stopped"}:
            return JSONResponse(
                {"api": "ok", "database": "ok", "cleanup": snap},
                status_code=503,
                headers=health_headers,
            )
        for header_name, header_val in health_headers.items():
            response.headers[header_name] = header_val
        if details:
            return {"api": "ok", "database": "ok", "cleanup": snap}
        return {"api": "ok", "database": "ok"}

    @app.get(PREFIX + "/session", tags=["Dashboard"])
    def session_status(request: Request) -> SessionStatus:
        return SessionStatus(authenticated=auth.has_reviewer_session(request))

    @app.post(PREFIX + "/session", status_code=204, tags=["Dashboard"])
    def login(
        request: Request,
        response: Response,
        x_api_key: str | None = Header(default=None),
        x_login_ticket: str | None = Header(default=None),
    ):
        token = auth.login(x_api_key, x_login_ticket, client_id=_client_id(request))
        response.set_cookie(
            COOKIE,
            token,
            max_age=SESSION_TTL,
            httponly=True,
            secure=cfg.secure_cookie,
            samesite="strict",
            path=PREFIX,
        )

    @app.delete(PREFIX + "/session", status_code=204, tags=["Dashboard"])
    def logout(request: Request, response: Response, user: Principal = Depends(reviewer)):
        auth.logout(request)
        response.delete_cookie(
            COOKIE, path=PREFIX, secure=cfg.secure_cookie, httponly=True, samesite="strict"
        )

    @app.post(
        PREFIX + "/alerts",
        status_code=201,
        tags=["Policy"],
        responses={200: {"description": "Identical retry"}, 409: {"description": "ID conflict"}},
    )
    def ingest(
        payload: PolicyAlert,
        response: Response,
        db: Session = Depends(session),
        actor: Principal = Depends(auth.require("policy")),
    ):
        created = alerts.capture(db, payload, cfg.retention_hours)
        response.status_code = 201 if created else 200
        return {"alert_id": payload.alert_id, "created": created}

    @app.post(PREFIX + "/cameras/heartbeat", tags=["Video"])
    def camera(
        payload: Heartbeat,
        db: Session = Depends(session),
        actor: Principal = Depends(auth.require("stream")),
    ) -> CameraOut:
        return alerts.heartbeat(db, payload)

    @app.get(PREFIX + "/alerts", tags=["Review"])
    def list_alerts(
        status: Status | None = None,
        category: Category | None = None,
        priority: Level | None = None,
        hours: int | None = Query(None, ge=1, le=720),
        charts: bool = False,
        q: str = Query("", max_length=64),
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
        db: Session = Depends(session),
        actor: Principal = Depends(reviewer),
    ) -> Page:
        return alerts.overview(
            db, cfg, status, category, q, offset, limit, priority, hours, charts
        )

    @app.get(PREFIX + "/alerts/{alert_id}", tags=["Review"])
    def detail(
        alert_id: Identifier, db: Session = Depends(session), actor: Principal = Depends(reviewer)
    ) -> AlertOut:
        return alerts.load_alert(db, alert_id, cfg.retention_hours)

    @app.post(PREFIX + "/alerts/{alert_id}/review", tags=["Review"])
    def review(
        alert_id: Identifier,
        payload: ReviewInput,
        db: Session = Depends(session),
        actor: Principal = Depends(reviewer),
    ) -> AlertOut:
        return alerts.decide(db, alert_id, payload, actor.code, cfg.retention_hours)

    return app
