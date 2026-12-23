"""Exercise the real application without creating any alerts, reviews or heartbeats."""

import os
import secrets
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.engine import make_url

from app.auth import COOKIE
from app.config import Settings
from app.database import Base
from app.main import create_app

ALERTS = "/api/v1/alerts"
LOGIN = "/api/v1/session"
CAMERAS = "/api/v1/cameras/heartbeat"
KEY = "X-API-Key"
TOKEN = "X-Login-Ticket"
UI = {"X-Review-UI": "1"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@contextmanager
def isolated_db(tmp_path):
    """Use an isolated, private schema if a PostgreSQL test server is supplied."""
    pg = os.getenv("SC_TEST_POSTGRES")
    if not pg:
        yield "sqlite:///" + (tmp_path / "empty.sqlite3").as_posix()
        return
    url = make_url(pg)
    assert url.drivername == "postgresql+psycopg"
    schema = "sc_test_" + secrets.token_hex(12)
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        yield url.update_query_dict({"options": f"-csearch_path={schema}"}).render_as_string(
            hide_password=False
        )
    finally:
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
async def system(tmp_path):
    with isolated_db(tmp_path) as url:
        policy, stream, review, ticket = [secrets.token_urlsafe(32) for _ in range(4)]
        cfg = Settings(url, policy, stream, {"operator": review})
        app = create_app(cfg, ticket)
        engine = app.state.engine

        @event.listens_for(engine, "before_cursor_execute")
        def guard(conn, cursor, statement, parameters, context, executemany):
            assert not statement.lstrip().upper().startswith(("INSERT ", "UPDATE ", "COPY "))

        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client:
                yield client, cfg, ticket, engine
            with engine.connect() as conn:
                for table in Base.metadata.sorted_tables:
                    assert conn.scalar(select(func.count()).select_from(table)) == 0


pytestmark = pytest.mark.anyio


async def test_health_and_tables(system):
    client, _, _, engine = system
    assert (await client.get("/health")).json() == {"api": "ok", "database": "ok"}
    assert set(inspect(engine).get_table_names()) - {"alembic_version"} == set(
        Base.metadata.tables
    )
    fk = inspect(engine).get_foreign_keys("reviews")[0]
    assert fk["options"]["ondelete"] == "CASCADE"


async def test_no_public_access(system):
    client, *_ = system
    assert (await client.get(ALERTS)).status_code == 401
    for route in (ALERTS, CAMERAS, LOGIN):
        assert (await client.post(route)).status_code == 401


async def test_role_separation(system):
    client, cfg, *_ = system
    for key in (cfg.stream_key, cfg.policy_key):
        assert (await client.get(ALERTS, headers={KEY: key})).status_code == 403
        assert (await client.post(LOGIN, headers={KEY: key})).status_code == 403
    for route, wrong_key in ((ALERTS, cfg.stream_key), (CAMERAS, cfg.policy_key)):
        assert (await client.post(route, headers={KEY: wrong_key})).status_code == 403
        assert (
            await client.post(route, headers={KEY: cfg.reviewers["operator"]})
        ).status_code == 403


async def test_empty_queue(system):
    client, cfg, *_ = system
    res = await client.get(ALERTS, headers={KEY: cfg.reviewers["operator"]})
    assert res.status_code == 200
    page = res.json()
    assert page["items"] == page["cameras"] == []
    assert page["total"] == 0 and page["latest_pending"] is None
    assert page["counts"] == dict.fromkeys(["pending", "confirmed", "dismissed", "total"], 0)
    assert page["retention_hours"] == cfg.retention_hours


async def test_review_filters_and_pagination(system):
    client, cfg, *_ = system
    headers = {KEY: cfg.reviewers["operator"]}
    for status in ("pending", "confirmed", "dismissed"):
        result = await client.get(ALERTS, params={"status": status, "limit": 1}, headers=headers)
        assert result.status_code == 200 and result.json()["items"] == []
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert (await client.get(ALERTS, params=params, headers=headers)).status_code == 422


async def test_no_empty_event_is_accepted(system):
    client, cfg, *_ = system
    for route, key in ((ALERTS, cfg.policy_key), (CAMERAS, cfg.stream_key)):
        res = await client.post(route, headers={KEY: key})
        assert res.status_code == 422 and res.json()["detail"] == "invalid_request"


async def test_sign_in_and_out(system):
    client, cfg, *_ = system
    res = await client.post(LOGIN, headers={KEY: cfg.reviewers["operator"]})
    cookie = res.headers["set-cookie"].lower()
    assert res.status_code == 204 and "httponly" in cookie and "samesite=strict" in cookie
    assert COOKIE in client.cookies
    assert (await client.get(ALERTS)).status_code == 200
    assert (await client.delete(LOGIN)).status_code == 403
    assert (await client.delete(LOGIN, headers=UI)).status_code == 204
    assert (await client.get(ALERTS)).status_code == 401


async def test_one_time_local_login(system):
    client, _, ticket, _ = system
    assert (await client.post(LOGIN, headers={TOKEN: ticket})).status_code == 204
    assert (await client.post(LOGIN, headers={TOKEN: ticket})).status_code == 401
    assert (await client.get(ALERTS)).status_code == 200


async def test_contract_and_privacy(system):
    client, cfg, *_ = system
    spec = (await client.get("/openapi.json")).json()
    assert ALERTS + "/{alert_id}/review" in spec["paths"]
    models = spec["components"]["schemas"]
    payload = models["PolicyAlert"]
    assert set(payload["required"]) == {
        "alert_id",
        "camera_id",
        "detected_object",
        "event_type",
        "review_level",
        "timestamp",
    }
    assert set(payload["properties"]) == set(payload["required"]) | {
        "temporary_person_id",
        "session_id",
    }
    assert set(models["ReviewInput"]["properties"]) == {"decision", "note"}
    for model in ("PolicyAlert", "ReviewInput", "Heartbeat"):
        assert models[model]["additionalProperties"] is False
    assert "status" not in payload["properties"]
    assert cfg.policy_key not in str(spec)


async def test_dashboard_assets_do_not_embed_secrets(system):
    client, cfg, ticket, _ = system
    for path in ("/", "/static/app.js", "/static/style.css", "/static/mark.svg"):
        r = await client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        for key in (cfg.policy_key, cfg.stream_key, cfg.reviewers["operator"], ticket):
            assert key not in r.text
    for path in ("/.env", "/.local/keys.env", "/static/.env"):
        assert (await client.get(path)).status_code == 404
