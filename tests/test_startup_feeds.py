"""Startup feed ingest: immediate first pass, stale snapshot on restart, honest status."""
from __future__ import annotations

import asyncio
import logging
import time

import aiosqlite
import httpx
import pytest

from backend import db as db_module
from backend.cache import global_cache
from backend.config import settings
from backend.data_sources import open_meteo
from backend.data_sources.ibtracs_active import load_active_snapshot, reset_active_cache
from backend.models import RiskZone
from backend.services import feed_ingest


FETCHED = "2026-11-29T10:15:00+00:00"


def _zone_payload(status: str = "live") -> dict:
    return {
        "id": "htp-1",
        "name": "Chapel Road · Major · Khairatabad",
        "risk_level": 2,
        "polygon": {"type": "Point", "coordinates": [78.47, 17.39]},
        "population": None,
        "derived_from": ["Open-Meteo Weather API"],
        "computed_at": FETCHED,
        "cell_type": "hotspot",
        "explanation": {
            "rainfall_24h_mm": 12.0,
            "rainfall_48h_mm": 20.0,
            "weather_status": status,
            "weather_last_updated": FETCHED,
            "historical_flood_prone": True,
            "why_this": (
                "HTP Khairatabad · major severity. "
                "Weather fetched at this point's Open-Meteo cell (17.39,78.47), status: live."
            ),
        },
    }


def _clear_firms_key(monkeypatch) -> None:
    monkeypatch.delenv("MAP_KEY", raising=False)
    monkeypatch.delenv("NASA_FIRMS_MAP_KEY", raising=False)
    monkeypatch.delenv("FIRMS_MAP_KEY", raising=False)
    monkeypatch.setattr(settings, "MAP_KEY", "")
    monkeypatch.setattr(settings, "NASA_FIRMS_MAP_KEY", "")


@pytest.fixture
def isolated_feed(monkeypatch, tmp_path):
    db_path = tmp_path / "feed.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(db_module, "DB_PATH", str(db_path))
    asyncio.run(db_module.init_db())
    feed_ingest.reset_feed_state_for_tests()
    monkeypatch.setattr(feed_ingest, "_ensure_ibtracs_prefetch", lambda: None)
    yield
    feed_ingest.reset_feed_state_for_tests()


@pytest.mark.asyncio
async def test_ingest_starts_before_the_scheduler_interval(monkeypatch):
    """The first pass must not wait out FEED_INGEST_SECONDS."""
    feed_ingest.reset_feed_state_for_tests()
    started = asyncio.Event()

    async def fake_ingest():
        started.set()

    monkeypatch.setattr(feed_ingest, "_ingest_once", fake_ingest)
    monkeypatch.setattr(settings, "FEED_INGEST_SECONDS", 900)
    feed_ingest.start_feed_ingestion()
    try:
        await asyncio.wait_for(started.wait(), timeout=1.0)
    finally:
        feed_ingest.stop_feed_ingestion()
        feed_ingest.reset_feed_state_for_tests()


@pytest.mark.asyncio
async def test_restart_serves_snapshot_as_stale_without_upstream(isolated_feed, monkeypatch):
    calls = {"n": 0}

    async def live_zones():
        calls["n"] += 1
        return [RiskZone(**_zone_payload("live"))]

    monkeypatch.setattr("backend.services.risk_engine.compute_real_risk_zones", live_zones)
    await feed_ingest._ingest_once()
    fresh = await feed_ingest.get_risk_zones_for_request()
    assert fresh[0].explanation.weather_status == "live"
    assert "Stale snapshot" not in fresh[0].explanation.why_this
    stored = await db_module.load_feed_snapshot()
    assert stored is not None
    assert stored["fetched_at"]

    feed_ingest.reset_feed_state_for_tests()
    await feed_ingest.hydrate_feed_snapshot()

    blocked = asyncio.Event()

    async def should_not_be_awaited():
        calls["n"] += 1
        blocked.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("backend.services.risk_engine.compute_real_risk_zones", should_not_be_awaited)
    started = time.perf_counter()
    stale = await feed_ingest.get_risk_zones_for_request()
    elapsed = time.perf_counter() - started
    try:
        assert elapsed < 0.5
        assert len(stale) == 1
        assert stale[0].explanation.weather_status == "stale"
        assert stale[0].explanation.weather_last_updated == stored["fetched_at"]
        assert stored["fetched_at"] in stale[0].explanation.why_this
        assert "not a live reading" in stale[0].explanation.why_this
        assert "status: live" not in stale[0].explanation.why_this
        assert stale[0].risk_level == 2
    finally:
        feed_ingest.reset_feed_state_for_tests()


@pytest.mark.asyncio
async def test_failed_refresh_keeps_stale_snapshot_and_empty_catalog_invents_nothing(isolated_feed, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="vanta.feed_ingest")

    async def live_zones():
        return [RiskZone(**_zone_payload("live"))]

    monkeypatch.setattr("backend.services.risk_engine.compute_real_risk_zones", live_zones)
    await feed_ingest._ingest_once()
    assert "feed ingest ready" in caplog.text

    async def empty():
        return []

    monkeypatch.setattr("backend.services.risk_engine.compute_real_risk_zones", empty)
    await feed_ingest._ingest_once()
    kept = feed_ingest.build_feed_status()
    assert kept.hotspot_count == 1
    assert kept.state == "stale"
    assert "stale" in kept.detail
    assert "Active system" not in kept.detail
    served = feed_ingest._served_payloads()
    assert served[0]["explanation"]["weather_status"] == "stale"

    # No stored snapshot and an empty catalog must not invent hotspots.
    async with aiosqlite.connect(db_module.DB_PATH) as db:
        await db.execute("DELETE FROM feed_snapshot")
        await db.commit()
    feed_ingest.reset_feed_state_for_tests()
    monkeypatch.setattr(feed_ingest, "_ensure_ibtracs_prefetch", lambda: None)
    await feed_ingest._ingest_once()
    report = feed_ingest.build_feed_status()
    assert report.state == "failed"
    assert report.hotspot_count == 0
    assert report.detail == "Data unavailable"
    assert report.hotspots_active is False
    assert await feed_ingest.get_risk_zones_for_request() == []


@pytest.mark.asyncio
async def test_status_transitions_name_missing_sources_and_loading(monkeypatch):
    _clear_firms_key(monkeypatch)
    loading = feed_ingest.summarize_feed_status(
        phase="loading",
        hotspot_count=0,
        weather_statuses=[],
        firms_status="missing",
    )
    assert loading["state"] == "loading"
    assert loading["detail"] == "Loading feeds…"
    assert "NASA FIRMS (no MAP_KEY)" in loading["missing"]

    active = feed_ingest.summarize_feed_status(
        phase="live",
        hotspot_count=4,
        weather_statuses=["live", "live"],
        firms_status="missing",
        fetched_at=FETCHED,
    )
    assert active["state"] == "active"
    assert active["hotspots_active"] is True
    assert active["detail"] == "Active system"
    assert active["missing"] == ["NASA FIRMS (no MAP_KEY)"]
    assert feed_ingest.firms_credential_status() == "missing"

    partial = feed_ingest.summarize_feed_status(
        phase="partial",
        hotspot_count=4,
        weather_statuses=["live", "failed"],
        firms_status="missing",
        htp_status="live",
        ibtracs_status="failed",
    )
    assert partial["state"] == "partial"
    assert partial["hotspots_active"] is False
    assert "Open-Meteo weather" in partial["detail"]
    assert "NASA FIRMS (no MAP_KEY)" in partial["detail"]
    assert "IBTrACS ACTIVE" in partial["detail"]
    assert "missing:" in partial["detail"]

    stale = feed_ingest.summarize_feed_status(
        phase="stale",
        hotspot_count=4,
        weather_statuses=["stale", "stale"],
        firms_status="configured",
        fetched_at=FETCHED,
    )
    assert stale["state"] == "stale"
    assert stale["detail"] == f"Data status: stale — Open-Meteo weather fetched {FETCHED}"
    assert stale["hotspots_active"] is False
    assert "NASA FIRMS" not in stale["missing"]

    failed = feed_ingest.summarize_feed_status(
        phase="failed",
        hotspot_count=0,
        weather_statuses=[],
        firms_status="missing",
    )
    assert failed["state"] == "failed"
    assert failed["detail"] == "Data unavailable"
    assert failed["hotspots_active"] is False


@pytest.mark.asyncio
async def test_weather_batches_share_a_bounded_pool(monkeypatch):
    global_cache.clear()
    state = {"calls": 0, "open": 0, "max_open": 0}

    class Response:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            state["calls"] += 1
            state["open"] += 1
            state["max_open"] = max(state["max_open"], state["open"])
            try:
                await asyncio.sleep(0.2)
                count = len(str(params["latitude"]).split(","))
                row = {"current": {}, "hourly": {}, "daily": {}}
                payload = [row for _ in range(count)] if count > 1 else row
                return Response(payload)
            finally:
                state["open"] -= 1

    monkeypatch.setattr(open_meteo.httpx, "AsyncClient", Client)
    cells = [(17.30 + (index * 0.03), 78.40) for index in range(6)]
    result = await open_meteo.fetch_weather_cells(cells, batch_size=2, concurrency=2, timeout=2.0)
    assert len(result) == 6
    assert state["calls"] == 3
    assert state["max_open"] == 2
    assert all(item["data"] is None or item["status"] != "live" for item in result.values())


@pytest.mark.asyncio
async def test_weather_batch_timeout_does_not_invent_rainfall(monkeypatch):
    global_cache.clear()

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            await asyncio.sleep(5)
            raise AssertionError("the timeout should have cancelled this request")

    monkeypatch.setattr(open_meteo.httpx, "AsyncClient", Client)
    started = time.perf_counter()
    result = await open_meteo.fetch_weather_cells([(17.40, 78.48), (17.45, 78.50)], batch_size=10, concurrency=2, timeout=0.2)
    assert time.perf_counter() - started < 1.5
    assert set(result) == {(17.40, 78.48), (17.45, 78.50)}
    for item in result.values():
        assert item["status"] == "failed"
        assert item["data"] is None
        assert item.get("rainfall_24h_mm") is None


@pytest.mark.asyncio
async def test_ibtracs_disk_snapshot_is_stale_after_restart(monkeypatch, tmp_path):
    db_path = tmp_path / "ibtracs.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(db_module, "DB_PATH", str(db_path))
    await db_module.init_db()
    reset_active_cache()
    global_cache.clear()

    csv_text = (
        "SID,SEASON,BASIN,NAME,ISO_TIME,LAT,LON,WMO_WIND\n"
        "NI1,2026,NI,TEST,2026-11-20 00:00:00,12.0,86.0,20\n"
    )

    class Live:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            class _Response:
                text = csv_text

                def raise_for_status(self):
                    return None

            return _Response()

    class Down:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            raise httpx.ConnectError("ibtracs down")

    monkeypatch.setattr("backend.data_sources.ibtracs_active.httpx.AsyncClient", Live)
    live = await load_active_snapshot()
    assert live["status"] == "live"
    assert live["systems"]
    fetched_at = live["fetched_at"]

    import backend.data_sources.ibtracs_active as ibtracs

    ibtracs._last_good = None
    global_cache.clear()
    monkeypatch.setattr("backend.data_sources.ibtracs_active.httpx.AsyncClient", Down)
    stale = await load_active_snapshot()
    assert stale["status"] == "stale"
    assert stale["fetched_at"] == fetched_at
    assert stale["systems"][0]["sid"] == "NI1"
    assert stale["error"]
    reset_active_cache()
