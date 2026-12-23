"""Audit regression tests on isolated disposable databases without inserting business records."""

import json
import secrets
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError

from app import auth as auth_mod
from app import config as config_mod
from app.auth import MAX_LIMITER_BUCKETS, Access
from app.config import Settings, load_settings
from app.database import engine_for
from app.main import create_app
from app.migrations import ensure_schema
from integration import safecampus_client


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _make_settings(db_url: str, **overrides) -> Settings:
    policy, stream, review = [secrets.token_urlsafe(32) for _ in range(3)]
    return Settings(db_url, policy, stream, {"operator": review}, **overrides)


@pytest.fixture
async def isolated_app(tmp_path):
    url = "sqlite:///" + (tmp_path / "audit.sqlite3").as_posix()
    ticket = secrets.token_urlsafe(32)
    cfg = _make_settings(url, auth_max_failures=3, auth_window_seconds=60, auth_block_seconds=30)
    app = create_app(cfg, ticket)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            yield client, cfg, ticket, app


pytestmark = pytest.mark.anyio


async def test_session_status_and_protected_routes(isolated_app):
    client, cfg, _, _ = isolated_app
    # Unsigned session check returns 200 authenticated=false without blocking or failing.
    for _ in range(5):
        res = await client.get("/api/v1/session")
        assert res.status_code == 200 and res.json() == {"authenticated": False}
    assert (await client.get("/api/v1/alerts")).status_code == 401

    login = await client.post("/api/v1/session", headers={"X-API-Key": cfg.reviewers["operator"]})
    assert login.status_code == 204
    assert (await client.get("/api/v1/session")).json() == {"authenticated": True}
    assert (await client.get("/api/v1/alerts")).status_code == 200

    logout = await client.delete("/api/v1/session", headers={"X-Review-UI": "1"})
    assert logout.status_code == 204
    assert (await client.get("/api/v1/session")).json() == {"authenticated": False}
    assert (await client.get("/api/v1/alerts")).status_code == 401


async def test_rate_limiter_scopes_recovery_and_expiry(tmp_path):
    url = "sqlite:///" + (tmp_path / "limiter.sqlite3").as_posix()
    cfg = _make_settings(url, auth_max_failures=3, auth_window_seconds=60, auth_block_seconds=20)
    access = Access(cfg, None)

    clock = [1000.0]
    with patch.object(auth_mod.time, "monotonic", side_effect=lambda: clock[0]):
        # Unsigned session checks and missing credentials do not trip limiter.
        for _ in range(2):
            with pytest.raises(Exception) as exc:
                access.login("wrong_key_0123456789abcdef0123456789", None, client_id="10.0.0.1")
            assert exc.value.status_code == 401
        with pytest.raises(Exception) as exc:
            access.login("wrong_key_0123456789abcdef0123456789", None, client_id="10.0.0.1")
        assert exc.value.status_code == 401

        # 4th attempt from same client/scope is blocked with 429 + Retry-After.
        with pytest.raises(Exception) as blocked:
            access.login(cfg.reviewers["operator"], None, client_id="10.0.0.1")
        assert blocked.value.status_code == 429
        assert int(blocked.value.headers["Retry-After"]) >= 1

        # No global lockout: another client IP can still sign in normally.
        token = access.login(cfg.reviewers["operator"], None, client_id="10.0.0.2")
        assert token

        # After block window expires, entries prune cleanly and login works again.
        clock[0] += 61.0
        access.prune_expired(clock[0])
        assert access._failures == {}
        assert access.login(cfg.reviewers["operator"], None, client_id="10.0.0.1")


def test_rate_limiter_bounded_buckets(tmp_path):
    url = "sqlite:///" + (tmp_path / "bounded.sqlite3").as_posix()
    cfg = _make_settings(url, auth_max_failures=2, auth_window_seconds=60, auth_block_seconds=30)
    access = Access(cfg, None)
    for i in range(MAX_LIMITER_BUCKETS + 50):
        with pytest.raises(HTTPException):
            access.login("bad", None, client_id=f"192.0.2.{i}")
    assert len(access._failures) <= MAX_LIMITER_BUCKETS


async def test_ticket_lifetime_starts_on_activation(tmp_path):
    url = "sqlite:///" + (tmp_path / "ticket.sqlite3").as_posix()
    ticket = secrets.token_urlsafe(32)
    cfg = _make_settings(url)
    app = create_app(cfg, ticket)

    clock = [500.0]
    with patch.object(auth_mod.time, "monotonic", side_effect=lambda: clock[0]):
        # Before lifespan ready, 120s passing has not expired the ticket yet.
        clock[0] += 120.0
        async with app.router.lifespan_context(app):
            # Activation occurred at t=620.0; advancing 91s expires it.
            clock[0] += 91.0
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                res = await client.post("/api/v1/session", headers={"X-Login-Ticket": ticket})
                assert res.status_code == 401
                assert res.json()["detail"] == "invalid_ticket"
                assert (await client.get("/api/v1/session")).json() == {"authenticated": False}


async def test_health_cleanup_monitoring_and_recovery(isolated_app):
    client, _, _, app = isolated_app
    monitor = app.state.cleanup_monitor

    base = await client.get("/health")
    assert base.status_code == 200
    assert base.json() == {"api": "ok", "database": "ok"}
    assert base.headers["x-cleanup-status"] == "ok"
    assert base.headers["x-cleanup-last-success"] != "none"

    detailed = await client.get("/health", params={"details": "true"})
    assert detailed.status_code == 200
    body = detailed.json()
    assert body["cleanup"]["status"] == "ok"
    assert body["cleanup"]["consecutive_failures"] == 0

    monitor.record_failure(OperationalError("stmt", {}, Exception("db down")))
    degraded = await client.get("/health")
    assert degraded.status_code == 503
    assert degraded.json()["cleanup"]["status"] == "degraded"
    assert degraded.json()["cleanup"]["consecutive_failures"] == 1

    monitor.record_success()
    recovered = await client.get("/health")
    assert recovered.status_code == 200
    assert recovered.json() == {"api": "ok", "database": "ok"}


def test_config_validation_rejects_bad_numbers_without_exposing_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(config_mod, "ROOT", tmp_path)
    secret = "super_secret_key_value_0123456789abcdef0123456789"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'cfg.sqlite3').as_posix()}")
    monkeypatch.setenv("POLICY_KEY", secret + "_p")
    monkeypatch.setenv("STREAM_KEY", secret + "_s")
    monkeypatch.setenv("REVIEWER_KEY", secret + "_r")

    for bad_env, bad_val in (
        ("RETENTION_HOURS", "abc"),
        ("RETENTION_HOURS", "0"),
        ("HEARTBEAT_SECONDS", "9999"),
        ("AUTH_MAX_FAILURES", "0"),
        ("AUTH_BLOCK_SECONDS", "1"),
    ):
        monkeypatch.setenv(bad_env, bad_val)
        with pytest.raises(ValueError) as exc:
            load_settings(local=False)
        assert secret not in str(exc.value)
        monkeypatch.delenv(bad_env, raising=False)


def test_prepare_local_keys_isolated_and_idempotent(tmp_path, monkeypatch):
    local_dir = tmp_path / ".local"
    keys_file = local_dir / "keys.env"
    monkeypatch.setattr(config_mod, "LOCAL", local_dir)
    monkeypatch.setattr(config_mod, "KEYS", keys_file)

    first = config_mod.prepare_local_keys()
    assert first.exists()
    content = first.read_text(encoding="utf-8")
    assert "POLICY_KEY=" in content and "STREAM_KEY=" in content and "REVIEWER_KEY=" in content
    second = config_mod.prepare_local_keys()
    assert second.read_text(encoding="utf-8") == content


def test_alembic_fresh_and_legacy_upgrade_and_incompatible_refusal(tmp_path):
    # 1. Fresh install migration
    fresh_path = tmp_path / "fresh.sqlite3"
    fresh_url = "sqlite:///" + fresh_path.as_posix()
    ensure_schema(fresh_url)
    eng = engine_for(fresh_url)
    try:
        insp = inspect(eng)
        assert set(insp.get_table_names()) == {
            "alerts",
            "reviews",
            "camera_heartbeats",
            "alembic_version",
        }
        alert_checks = {c["name"] for c in insp.get_check_constraints("alerts")}
        assert {"ck_alerts_detected_object", "ck_alerts_review_level"}.issubset(alert_checks)
        cam_checks = {c["name"] for c in insp.get_check_constraints("camera_heartbeats")}
        assert "ck_camera_heartbeats_state" in cam_checks
        with eng.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower() == "wal"
    finally:
        eng.dispose()

    # 2. Legacy create_all schema upgrade path (0001 -> 0002)
    legacy_path = tmp_path / "legacy.sqlite3"
    legacy_url = "sqlite:///" + legacy_path.as_posix()
    with sqlite3.connect(legacy_path) as raw:
        raw.executescript(
            """
            CREATE TABLE alerts (
                alert_id VARCHAR(64) PRIMARY KEY NOT NULL,
                camera_id VARCHAR(64) NOT NULL,
                detected_object VARCHAR(40) NOT NULL,
                event_type VARCHAR(64) NOT NULL,
                review_level VARCHAR(16) NOT NULL,
                timestamp DATETIME NOT NULL,
                temporary_person_id VARCHAR(24),
                session_id VARCHAR(64),
                received_at DATETIME NOT NULL,
                status VARCHAR(16) NOT NULL,
                CHECK (status in ('pending','confirmed','dismissed'))
            );
            CREATE TABLE reviews (
                alert_id VARCHAR(64) NOT NULL,
                reviewer VARCHAR(32) NOT NULL,
                decision VARCHAR(16) NOT NULL,
                reviewed_at DATETIME NOT NULL,
                note VARCHAR(300),
                PRIMARY KEY (alert_id),
                CHECK (decision in ('confirmed','dismissed')),
                FOREIGN KEY(alert_id) REFERENCES alerts (alert_id) ON DELETE CASCADE
            );
            CREATE TABLE camera_heartbeats (
                camera_id VARCHAR(64) PRIMARY KEY NOT NULL,
                last_seen DATETIME NOT NULL,
                state VARCHAR(16) NOT NULL
            );
            """
        )
    ensure_schema(legacy_url)
    leg_eng = engine_for(legacy_url)
    try:
        leg_insp = inspect(leg_eng)
        assert "alembic_version" in leg_insp.get_table_names()
        alert_checks = {c["name"] for c in leg_insp.get_check_constraints("alerts")}
        assert {
            "ck_alerts_status",
            "ck_alerts_detected_object",
            "ck_alerts_review_level",
        }.issubset(alert_checks)
    finally:
        leg_eng.dispose()

    # 3. Incompatible foreign schema is refused without modification
    bad_path = tmp_path / "foreign.sqlite3"
    bad_url = "sqlite:///" + bad_path.as_posix()
    with sqlite3.connect(bad_path) as raw:
        raw.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, msg TEXT)")
    with pytest.raises(RuntimeError):
        ensure_schema(bad_url)
    bad_eng = create_engine(bad_url)
    try:
        assert inspect(bad_eng).get_table_names() == ["alerts"]
    finally:
        bad_eng.dispose()


def test_client_retries_transient_only_and_guards_stale_heartbeat():
    calls = []
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            bodies.append(json.loads(self.rfile.read(length)))
            calls.append(self.path)
            if self.path == "/api/v1/alerts" and len(calls) == 1:
                self.send_response(503)
                self.end_headers()
                return
            if self.path == "/api/v1/alerts" and bodies[-1].get("alert_id") == "conflict_case":
                self.send_response(409)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        payload = {
            "alert_id": "a_1",
            "camera_id": "cam_1",
            "detected_object": "knife",
            "event_type": "object_detected",
            "review_level": "high",
            "timestamp": "2026-12-18T00:00:00Z",
        }
        res = safecampus_client.send_alert(base, "dummy_key", payload)
        assert res == {"ok": True}
        assert len(calls) == 2 and bodies[0] == bodies[1] == payload

        # 409 conflict must not retry.
        before = len(calls)
        with pytest.raises(safecampus_client.HTTPError) as exc:
            safecampus_client.send_alert(base, "dummy_key", {**payload, "alert_id": "conflict_case"})
        assert exc.value.code == 409
        assert len(calls) == before + 1

        # Non-local HTTP is rejected.
        with pytest.raises(ValueError):
            safecampus_client.send_heartbeat("http://192.168.1.50:8000", "k", "cam_1", True)

        # Stale heartbeat retry aborts if a newer state supersedes it.
        entered_retry = threading.Event()
        allow_second = threading.Event()
        orig_sleep = safecampus_client.time.sleep

        def fake_sleep(_):
            entered_retry.set()
            allow_second.wait(timeout=2)

        # Force 503 on next alert-like heartbeat path via a fresh server.
        with patch.object(safecampus_client.time, "sleep", side_effect=fake_sleep):
            hb_calls = []

            class HBHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    hb_calls.append(json.loads(self.rfile.read(length)))
                    if len(hb_calls) == 1:
                        self.send_response(503)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"camera_id":"cam_x","state":"offline","last_seen":"2026-12-18T00:00:00Z"}')

                def log_message(self, format, *args):
                    return

            hb_srv = ThreadingHTTPServer(("127.0.0.1", 0), HBHandler)
            hb_thr = threading.Thread(target=hb_srv.serve_forever, daemon=True)
            hb_thr.start()
            hb_base = f"http://127.0.0.1:{hb_srv.server_port}"
            first_exc = []

            def run_first():
                try:
                    safecampus_client.send_heartbeat(hb_base, "k", "cam_x", True)
                except Exception as exc:
                    first_exc.append(exc)

            try:
                t1 = threading.Thread(target=run_first)
                t1.start()
                assert entered_retry.wait(timeout=2)
                res2 = safecampus_client.send_heartbeat(hb_base, "k", "cam_x", False)
                assert res2["state"] == "offline"
                allow_second.set()
                t1.join(timeout=2)
                assert first_exc and isinstance(first_exc[0], RuntimeError)
                assert [c["state"] for c in hb_calls] == ["online", "offline"]
            finally:
                orig_sleep(0)
                hb_srv.shutdown()
                hb_srv.server_close()
    finally:
        server.shutdown()
        server.server_close()


def test_frontend_static_uses_abort_controller_and_safe_dom():
    js = Path("app/static/app.js").read_text(encoding="utf-8")
    assert "AbortController" in js
    assert 'api("/session")' in js
    assert "rateLimitMessage" in js
    assert "innerHTML" not in js
