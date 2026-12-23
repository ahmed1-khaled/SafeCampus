"""Read-only dashboard checks. No alerts, cameras or reviews are inserted."""

import secrets
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.alerts import chart_counts
from app.config import Settings
from app.main import create_app


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def dashboard(tmp_path):
    db = "sqlite:///" + (tmp_path / "test.sqlite3").as_posix()
    policy, video, reviewer = [secrets.token_urlsafe(32) for _ in range(3)]
    app = create_app(Settings(db, policy, video, {"operator": reviewer}))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            yield client, {"X-API-Key": reviewer}


@pytest.mark.anyio
async def test_empty_chart_data_requires_reviewer(dashboard):
    client, headers = dashboard
    path = "/api/v1/alerts?charts=true&limit=5&hours=6&priority=high"
    assert (await client.get(path)).status_code == 401
    page = (await client.get(path, headers=headers)).json()
    assert page["charts"]["categories"] == {}
    assert page["charts"]["hours"] == 6
    assert page["charts"]["series"] == {
        k: [0] * 24 for k in ("total", "pending", "confirmed", "dismissed", "high")
    }
    assert page["counts"]["total"] == page["total"] == 0
    assert page["cameras"] == page["items"] == []


@pytest.mark.anyio
async def test_window_and_priority_validation(dashboard):
    client, headers = dashboard
    for query in ("hours=0", "hours=721", "priority=other"):
        assert (await client.get("/api/v1/alerts?" + query, headers=headers)).status_code == 422
    res = await client.get("/api/v1/alerts?charts=true&hours=720", headers=headers)
    assert res.json()["charts"]["hours"] == res.json()["retention_hours"] == 24


@pytest.mark.anyio
async def test_english_dashboard_assets_and_isolated_sample_data(dashboard):
    client, headers = dashboard
    html = (await client.get("/")).text
    assert 'lang="en" dir="ltr"' in html
    for path in ("app.js", "style.css", "demo.js", "mark.svg", "DMSans_400Regular.ttf"):
        assert (await client.get("/static/" + path)).is_success
    assert (await client.get("/api/v1/alerts", headers=headers)).json()["total"] == 0


def test_chart_buckets_across_more_than_one_page():
    # A transient SQL view over constants exercises aggregation without persistent records.
    engine = create_engine("sqlite://")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    try:
        with Session(engine) as db:
            db.connection().exec_driver_sql(
                """CREATE TEMP VIEW alerts AS
                   WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n < 107)
                   SELECT '2026-01-01 00:05:00' received_at, 'pending' status,
                          'knife' detected_object, 'high' review_level FROM seq
                   UNION ALL SELECT '2026-01-01 23:59:00', 'confirmed', 'vape', 'low'
                   UNION ALL SELECT '2025-12-31 23:59:00', 'dismissed', 'vape', 'low'"""
            )
            charts = chart_counts(db, start, 24)
            assert charts.categories == {"knife": 107, "vape": 1}
            assert sum(charts.series["total"]) == 108
            assert charts.series["pending"][0] == charts.series["high"][0] == 107
            assert charts.series["confirmed"][-1] == 1
            assert chart_counts(db, start + timedelta(hours=18), 6).categories == {"vape": 1}
    finally:
        engine.dispose()
