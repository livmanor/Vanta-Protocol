"""Live hazard scoring: 1-D bundle probabilities and the correct rain target day.

These tests call ``_infer`` and the hazard endpoints with a mocked Open-Meteo
forecast. They fail if scoring indexes ``predict_proba`` as a 2-class matrix,
or if heavy rain drops the latest observed day and labels a different date.
"""
from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.cache import global_cache
from backend.main import app
from backend.ml.data import DAILY
from backend.ml.hazards import build_rain_dataset
from backend.services import ml_hazards as mh

LAST = "2026-11-29"    # forecast_days=1 target day (excluded from features)
ISSUE = "2026-11-28"   # latest complete day the forecast is issued from
PREV = "2026-11-27"    # day a label-dropping builder would score instead
ISSUE_MM = 40.0
PREV_MM = 1.0
TARGET_MM = 77.0       # sits on LAST; must not leak into rain_0d


class _Response:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _Client:
    calls: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None):
        _Client.calls.append(params or {})
        return _Response(forecast_payload())


def forecast_payload() -> dict:
    dates = pd.date_range("2026-09-20", LAST, freq="D")
    daily = {"time": [d.date().isoformat() for d in dates]}
    for key in DAILY:
        if key == "precipitation_sum":
            values = []
            for day in dates:
                stamp = day.date().isoformat()
                if stamp == ISSUE:
                    values.append(ISSUE_MM)
                elif stamp == PREV:
                    values.append(PREV_MM)
                elif stamp == LAST:
                    values.append(TARGET_MM)
                else:
                    values.append(0.2)
            daily[key] = values
        elif "temperature" in key or key.startswith("apparent"):
            daily[key] = [32.0] * len(dates)
        else:
            daily[key] = [10.0] * len(dates)
    hours = [f"{day.date().isoformat()}T{hour:02d}:00" for day in dates for hour in (0, 12)]
    n = len(hours)
    hourly = {
        "time": hours,
        "temperature_2m": [28.0] * n,
        "relative_humidity_2m": [70.0] * n,
        "dew_point_2m": [22.0] * n,
        "pressure_msl": [1008.0] * n,
        "cloud_cover": [40.0] * n,
    }
    return {"daily": daily, "hourly": hourly}


def _history_ending_on_issue_day() -> pd.DataFrame:
    """The frame ``predict_heavy_rain`` passes to the feature builder."""
    payload = forecast_payload()
    df = pd.DataFrame(payload["daily"]).rename(columns={"time": "date", **DAILY})
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date").sort_index().iloc[:-1]


def test_infer_reads_1d_event_probability():
    """HazardBundle.predict_proba is shape (n,), not (n, 2)."""

    class Bundle:
        features = ["rain_0d"]
        threshold = 0.3

        def predict_proba(self, X):
            assert X.shape == (1, 1)
            return np.array([0.42])

    p, alert = mh._infer(Bundle(), pd.DataFrame({"rain_0d": [4.0]}))
    assert p == pytest.approx(0.42)
    assert alert is True


def test_infer_reads_positive_class_from_a_2d_matrix():
    class Bundle:
        features = ["rain_0d"]
        threshold = 0.5

        def predict_proba(self, X):
            return np.array([[0.8, 0.2]])

    p, alert = mh._infer(Bundle(), pd.DataFrame({"rain_0d": [4.0]}))
    assert p == pytest.approx(0.2)
    assert alert is False


def test_live_rain_features_keep_the_latest_observed_day():
    hist = _history_ending_on_issue_day()
    supervised = build_rain_dataset(hist, for_inference=False)
    live = build_rain_dataset(hist, for_inference=True)
    assert pd.Timestamp(supervised.issue_dates[-1]) == pd.Timestamp(PREV)
    assert pd.Timestamp(live.issue_dates[-1]) == pd.Timestamp(ISSUE)
    assert live.X.iloc[-1]["rain_0d"] == ISSUE_MM
    # The target day's rainfall is not in this frame, so it cannot be a feature.
    assert TARGET_MM not in set(live.X["rain_0d"].dropna())


def test_hazard_endpoints_with_mocked_forecast(monkeypatch, officer_headers):
    global_cache.clear()
    mh._BUNDLES.clear()
    seen = {}
    real_infer = mh._infer

    def _recording_infer(bundle, X):
        if "rain_0d" in getattr(X, "columns", []):
            seen["rain_0d"] = float(X["rain_0d"].iloc[0])
            if "soil_moist" in X.columns:
                seen["soil_moist"] = float(X["soil_moist"].iloc[0]) if pd.notna(X["soil_moist"].iloc[0]) else None
            if "wetbulb_max" in X.columns:
                seen["wetbulb_max"] = float(X["wetbulb_max"].iloc[0]) if pd.notna(X["wetbulb_max"].iloc[0]) else None
        return real_infer(bundle, X)

    async def _no_active_cyclone():
        return {
            "status": "live", "systems": [], "fetched_at": "2026-11-29T00:00:00+00:00",
            "endpoint": "https://example.test/ibtracs", "name": "IBTrACS ACTIVE", "error": None,
        }

    monkeypatch.setattr(mh, "_infer", _recording_infer)
    monkeypatch.setattr("backend.data_sources.ibtracs_active.load_active_snapshot", _no_active_cyclone)
    _Client.calls = []
    with patch.object(mh.httpx, "AsyncClient", _Client):
        with TestClient(app) as client:
            rain = client.get("/api/predict/hazards/rain", headers=officer_headers)
            cyclone = client.get(
                "/api/predict/hazards/cyclone",
                params={"wind_kt": 28, "lat": 14.5, "lon": 85.0, "month": 11},
                headers=officer_headers,
            )
            summary = client.get("/api/predict/hazards", headers=officer_headers)
            heat = client.get("/api/predict/hazards/heatwave", headers=officer_headers)
            missing = client.get("/api/predict/hazards/cyclone", params={"wind_kt": 28}, headers=officer_headers)

    assert rain.status_code == 200, rain.text
    body = rain.json()
    assert body["trained"] is True
    assert body["for_date"] == LAST
    assert 0.0 <= body["p_event"] <= 1.0
    assert isinstance(body["alert"], bool)
    assert seen["rain_0d"] == ISSUE_MM
    # The mock forecast has no soil moisture. It must stay missing, not 0.
    assert seen["soil_moist"] is None
    assert seen["wetbulb_max"] is not None and seen["wetbulb_max"] > 5
    lats = {call.get("latitude") for call in _Client.calls}
    lons = {call.get("longitude") for call in _Client.calls}
    assert 17.385 in lats
    assert 78.4867 in lons

    assert cyclone.status_code == 200, cyclone.text
    scored = cyclone.json()
    assert scored["trained"] is True
    assert scored["active_system"] is True
    assert scored["wind_kt"] == 28
    assert scored["confidence"] == "low"
    assert scored["dist2land_source"] == "natural_earth_50m"
    assert scored["dist2land_km"] != 300.0
    assert "pres_hpa" in scored["imputed_fields"]
    assert 0.0 <= scored["p_event"] <= 1.0
    assert isinstance(scored["alert"], bool)

    assert missing.status_code == 200
    withheld = missing.json()
    assert withheld["p_event"] is None
    assert withheld["confidence"] == "insufficient_inputs"
    assert "lat" in withheld["missing_fields"] and "lon" in withheld["missing_fields"]

    assert summary.status_code == 200, summary.text
    overview = summary.json()
    assert overview["heavy_rain"]["trained"] is True
    assert overview["heavy_rain"]["for_date"] == LAST
    assert overview["heavy_rain"]["p_event"] == body["p_event"]
    assert overview["cyclone"]["trained"] is True
    assert overview["cyclone"]["active_system"] is False

    assert heat.status_code == 200, heat.text
    heat_body = heat.json()
    assert heat_body["method"] in {"ml", "rule_based"}
    assert heat_body["hazard"] == "heatwave"
    if heat_body["method"] == "ml":
        assert heat_body["trained"] is True
        assert 0.0 <= heat_body["p_event"] <= 1.0
        assert heat_body["definition"] == "era5_heat_stress"
        assert heat_body["imd_plains_screen"]["method"] == "rule_based"
        assert overview["heatwave"]["trained"] is True
    else:
        assert heat_body["trained"] is False
        assert heat_body["p_event"] is None
        assert overview["heatwave"]["trained"] is False


def test_missing_soil_is_not_scored_as_zero():
    """Median imputation and a literal 0 are different inputs."""
    mh._BUNDLES.clear()
    bundle = mh._load("heavy_rain")
    assert bundle is not None
    row = {name: 0.0 for name in bundle.features}
    row["soil_moist"] = np.nan
    row["wetbulb_max"] = np.nan
    missing = pd.DataFrame([row])
    p_missing, _ = mh._infer(bundle, missing)
    filled = missing.copy()
    filled["soil_moist"] = 0.0
    filled["wetbulb_max"] = 0.0
    p_zero = float(bundle.predict_proba(filled)[0])
    assert p_missing == pytest.approx(float(bundle.predict_proba(missing)[0]))
    assert p_missing != pytest.approx(p_zero, abs=1e-6)


def test_cyclone_high_confidence_when_every_field_is_supplied():
    mh._BUNDLES.clear()
    import asyncio
    result = asyncio.run(mh.predict_cyclone(
        wind_kt=28, lat=14.5, lon=85.0, month=11, pres_hpa=996,
        dist2land_km=420, d_wind_6h=2, d_wind_12h=4, d_wind_24h=6,
        d_pres_24h=-2, age_h=36, speed_kmh=12, heading_deg=320,
    ))
    assert result["confidence"] == "high"
    assert result["imputed_fields"] == []
    assert result["dist2land_source"] == "caller"
    assert result["dist2land_km"] == 420.0
    assert 0.0 <= result["p_event"] <= 1.0
