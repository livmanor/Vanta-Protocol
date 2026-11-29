"""Live IBTrACS ACTIVE parsing and historical replay without future leakage."""
from datetime import date

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.cache import global_cache
from backend.data_sources.ibtracs_active import (
    choose_scorable_system,
    load_active_snapshot,
    parse_active_nio,
    reset_active_cache,
    source_status_fields,
)
from backend.main import app
from backend.services.forecast_request import resolve_location
from backend.services.hazards.tier_a.cyclone import CycloneHazardModule
from backend.services.ml_hazards import _load
from backend.services.ml_model import _load_bundle, predict_live
from backend.services.ml_replay import score_heavy_replay, score_rainfall_replay

ACTIVE_CSV = """SID,SEASON,BASIN,NAME,ISO_TIME,LAT,LON,WMO_WIND,WMO_PRES,USA_WIND,NEWDELHI_WIND,NEWDELHI_PRES,DIST2LAND,STORM_SPEED,STORM_DIR
,Year,,UTC,deg_north,deg_east,kts,mb,kts,kts,mb,km,kts,deg
WP1,2026,WP,GHOST,2026-11-20 00:00:00,10.0,140.0,90,960,100,,,,,
NI1,2026,NI,TEST,2026-11-20 00:00:00,12.0,86.0,20,1004,55,18,1006,400,8,270
NI1,2026,NI,TEST,2026-11-20 06:00:00,12.2,85.6,25,1002,80,22,1004,380,10,280
NI1,2026,NI,TEST,2026-11-21 00:00:00,13.0,84.0,,998,90,30,1000,300,12,300
"""

TARGET = date(2024, 8, 1)


def _daily_index():
    return pd.date_range("2024-06-01", "2024-08-02", freq="D")


def _rain_frame() -> pd.DataFrame:
    index = _daily_index()
    rain = np.full(len(index), 2.0)
    rain[-2] = 500.0
    rain[-1] = 900.0
    return pd.DataFrame(
        {
            "precipitation_sum": rain,
            "temperature_2m_max": 31.0,
            "temperature_2m_min": 23.0,
            "apparent_temperature_max": 33.0,
            "precipitation_hours": 1.0,
            "wind_speed_10m_max": 12.0,
            "wind_gusts_10m_max": 18.0,
        },
        index=index,
    )


def _hazard_frame() -> pd.DataFrame:
    index = _daily_index()
    rain = np.full(len(index), 2.0)
    rain[-2] = 500.0
    rain[-1] = 900.0
    return pd.DataFrame(
        {
            "precip": rain,
            "tmax": 31.0,
            "tmin": 23.0,
            "rh_mean": 70.0,
            "dew_mean": 22.0,
            "wind_max": 12.0,
        },
        index=index,
    )


def test_active_csv_keeps_latest_nio_fix_and_ignores_usa_wind():
    systems = parse_active_nio(ACTIVE_CSV)
    assert [item["sid"] for item in systems] == ["NI1"]
    system = systems[0]
    assert system["lat"] == 13.0
    assert system["lon"] == 84.0
    assert system["wind_kt"] == 30.0
    assert system["wind_source"] == "NEWDELHI_WIND"
    assert system["pres_hpa"] == 998.0
    assert system["d_wind_24h"] == 10.0
    assert system["d_wind_6h"] is None
    assert system["wind_kt"] != 90.0
    assert all(fix["wind_kt"] != 90.0 for fix in system["track"])
    assert choose_scorable_system(systems)["sid"] == "NI1"

    strong = dict(system)
    strong["wind_kt"] = 40.0
    strong["time"] = "2026-11-22T00:00:00+00:00"
    assert choose_scorable_system([strong, system])["wind_kt"] == 30.0
    assert choose_scorable_system([strong]) is None


def test_source_status_says_when_the_live_file_has_no_system():
    fields = source_status_fields({
        "status": "live",
        "systems": [],
        "endpoint": "https://example.test/active.csv",
        "fetched_at": "2026-11-29T00:00:00+00:00",
        "error": None,
    })
    assert fields["status"] == "live"
    assert "No North Indian Ocean system" in fields["error_message"]

    failed = source_status_fields({"status": "failed", "systems": [], "error": "timeout"})
    assert failed["status"] == "failed"
    assert failed["error_message"] == "timeout"


@pytest.mark.asyncio
async def test_feed_down_returns_no_position(monkeypatch):
    reset_active_cache()
    global_cache.clear()

    class _Down:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            raise httpx.ConnectError("ibtracs down")

    monkeypatch.setattr("backend.data_sources.ibtracs_active.httpx.AsyncClient", _Down)
    snapshot = await load_active_snapshot()
    assert snapshot["status"] == "failed"
    assert snapshot["systems"] == []
    assert snapshot["error"]

    async def _failed():
        return snapshot

    monkeypatch.setattr("backend.services.hazards.tier_a.cyclone.load_active_snapshot", _failed)
    items = await CycloneHazardModule().assess()
    assert items == []


@pytest.mark.asyncio
async def test_replay_features_stop_the_day_before_the_target(monkeypatch):
    rain_bundle = _load_bundle()
    heavy_bundle = _load("heavy_rain")
    if rain_bundle is None or heavy_bundle is None:
        pytest.skip("trained rainfall and heavy-rain bundles are required")

    seen = {}

    import scripts.train_rainfall_forecaster as rainfall_script
    from backend.ml import hazards as hazard_mod

    real_rain = rainfall_script.build
    real_heavy = hazard_mod.build_rain_dataset

    def spy_rain(frame, **kwargs):
        seen["rain_max"] = pd.Timestamp(frame.index.max()).date()
        seen["rain_has_future"] = bool((frame["precipitation_sum"] >= 500).any())
        return real_rain(frame, **kwargs)

    def spy_heavy(frame, **kwargs):
        seen["heavy_max"] = pd.Timestamp(frame.index.max()).date()
        seen["heavy_has_future"] = bool((frame["precip"] >= 500).any())
        return real_heavy(frame, **kwargs)

    monkeypatch.setattr("scripts.train_rainfall_forecaster.build", spy_rain)
    monkeypatch.setattr("backend.ml.hazards.build_rain_dataset", spy_heavy)

    location = resolve_location(None, None)
    rain = score_rainfall_replay(_rain_frame(), TARGET, location, rain_bundle)
    heavy = score_heavy_replay(_hazard_frame(), TARGET, location, heavy_bundle)

    assert seen["rain_max"] == date(2024, 7, 31)
    assert seen["heavy_max"] == date(2024, 7, 31)
    assert seen["rain_has_future"] is False
    assert seen["heavy_has_future"] is False
    assert rain["available"] is True
    assert rain["read_only"] is True
    assert rain["feature_through"] == "2024-07-31"
    assert rain["for_date"] == "2024-08-01"
    assert rain["actual_rain_mm"] == 500.0
    assert rain["actual_heavy"] is True
    assert heavy["available"] is True
    assert heavy["feature_through"] == "2024-07-31"
    assert heavy["actual_rain_mm"] == 500.0
    assert heavy["p_event"] is not None


@pytest.mark.asyncio
async def test_replay_does_not_write_the_live_forecast_log(monkeypatch):
    if _load_bundle() is None:
        pytest.skip("trained rainfall bundle is required")
    logged = []

    async def _record(data):
        logged.append(data)

    async def _frame(lat, lon, target, history_days=70):
        return _rain_frame()

    monkeypatch.setattr("backend.services.ml_model._log_prediction", _record)
    monkeypatch.setattr("backend.services.ml_archive.fetch_archive_frame", _frame)
    result = await predict_live(on_date="2024-08-01")
    assert logged == []
    assert result["read_only"] is True
    assert result["actual_rain_mm"] == 500.0
    assert result["mode"] == "replay"


def test_out_of_range_location_is_refused_without_a_score(officer_headers):
    delhi = resolve_location(28.6139, 77.2090)
    assert delhi["accepted"] is False
    assert delhi["scope"] == "out_of_range"
    refused = score_rainfall_replay(pd.DataFrame(), TARGET, delhi, {})
    assert refused["available"] is False
    assert refused["rain_next_mm"] is None
    assert refused["p_event"] is None

    near = resolve_location(17.60, 78.4867)
    assert near["accepted"] is True
    assert near["scope"] == "extrapolated"
    assert near["confidence"] == "low"

    with TestClient(app) as client:
        response = client.get("/api/predict/rain", params={"lat": 28.6139, "lng": 77.2090}, headers=officer_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["rain_next_mm"] is None
    assert body["location_scope"] == "out_of_range"

    with TestClient(app) as client:
        future = client.get("/api/predict/rain", params={"date": "2099-01-01"}, headers=officer_headers)
        early = client.get("/api/predict/hazards/rain", params={"date": "2010-01-01"}, headers=officer_headers)
    assert future.status_code == 422
    assert early.status_code == 422
