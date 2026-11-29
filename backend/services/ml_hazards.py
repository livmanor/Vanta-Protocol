"""Live ML inference for heavy-rain, cyclone-intensification, and heatwave hazards.

Each predictor:
  - Loads the HazardBundle once at import time (lazy, thread-safe).
  - Fetches the minimum recent data needed from Open-Meteo ERA5/forecast API.
  - Engineers exactly the same features used during training via backend.ml.hazards.
  - Returns a typed dict: { hazard, p_event, alert, threshold, meta, ... }
  - Is cached for 1 h in global_cache so page loads don't hammer Open-Meteo.
  - Returns None gracefully if the model file is absent or the data fetch fails.

Heatwave note
--------------
The shipped heat model, when present, predicts an ERA5 grid heat-stress day.
It is not an IMD station declaration. If the bundle is absent, the endpoint
still returns 200 with method=rule_based (the IMD 40 C forecast screen).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

import httpx
import numpy as np
import pandas as pd

logger = logging.getLogger("vanta.ml_hazards")

ROOT = Path(__file__).resolve().parents[2]

_BUNDLES: dict[str, object] = {}   # lazily populated keyed by hazard name


def _load(hazard: str):
    """Load a HazardBundle from models/<hazard>/model.joblib, cached in memory."""
    if hazard in _BUNDLES:
        return _BUNDLES[hazard]
    path = ROOT / "models" / hazard / "model.joblib"
    if not path.exists():
        _BUNDLES[hazard] = None
        return None
    try:
        import joblib
        b = joblib.load(path)
        if getattr(b, "meta", {}).get("synthetic"):
            logger.warning("Model %s was trained on synthetic data — not serving.", hazard)
            _BUNDLES[hazard] = None
            return None
        _BUNDLES[hazard] = b
        logger.info("Loaded %s bundle (gate=%s, trained=%s)",
                    hazard, b.meta.get("gate_passed"), b.meta.get("trained_at"))
        return b
    except Exception as exc:
        logger.warning("Could not load %s bundle: %s", hazard, exc)
        _BUNDLES[hazard] = None
        return None


# ── helpers ──────────────────────────────────────────────────────────────────

def _cache_key(hazard: str) -> str:
    return f"ml_hazards_{hazard}_v2"


async def _fetch_recent_weather(days: int = 65, lat: float | None = None, lon: float | None = None) -> Optional[pd.DataFrame]:
    """Daily frame for a Hyderabad-area point. Defaults to the training cell.

    Soil moisture and wet-bulb are computed when the forecast API returns the
    hourly inputs. If a field is missing it stays missing (NaN) so the model's
    median imputer can fill it. It is not replaced with 0.
    """
    from backend.ml.data import DAILY, HYDERABAD_LAT, HYDERABAD_LON, _wet_bulb_stull

    lat = float(HYDERABAD_LAT if lat is None else lat)
    lon = float(HYDERABAD_LON if lon is None else lon)
    hourly_fields = [
        "temperature_2m", "relative_humidity_2m", "dew_point_2m",
        "pressure_msl", "cloud_cover", "soil_moisture_0_to_7cm",
    ]
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            params = {
                "latitude": lat, "longitude": lon,
                "daily": ",".join(DAILY.keys()),
                "hourly": ",".join(hourly_fields),
                "past_days": days,
                "forecast_days": 1,
                "timezone": "Asia/Kolkata",
            }
            r = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
            if r.status_code == 400 and "soil_moisture_0_to_7cm" in hourly_fields:
                hourly_fields = [name for name in hourly_fields if name != "soil_moisture_0_to_7cm"]
                params["hourly"] = ",".join(hourly_fields)
                r = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
            r.raise_for_status()
            payload = r.json()
            if isinstance(payload, list):
                payload = payload[0]
    except Exception as exc:
        logger.error("Weather fetch for ML hazards failed: %s", exc)
        return None

    daily = payload.get("daily", {})
    if not daily.get("time"):
        return None
    df = pd.DataFrame(daily).rename(columns={"time": "date", **DAILY})
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()

    hourly = payload.get("hourly", {})
    if hourly.get("time"):
        h = pd.DataFrame(hourly)
        h["time"] = pd.to_datetime(h["time"])
        h = h.set_index("time")
        if "temperature_2m" in h.columns and "relative_humidity_2m" in h.columns:
            h["wb"] = _wet_bulb_stull(h["temperature_2m"], h["relative_humidity_2m"])
        g = h.resample("D")
        if "relative_humidity_2m" in h.columns:
            df["rh_mean"] = g["relative_humidity_2m"].mean()
        if "dew_point_2m" in h.columns:
            df["dew_mean"] = g["dew_point_2m"].mean()
        if "pressure_msl" in h.columns:
            df["pmsl_mean"] = g["pressure_msl"].mean()
        if "cloud_cover" in h.columns:
            df["cloud_mean"] = g["cloud_cover"].mean()
        if "wb" in h.columns:
            df["wetbulb_max"] = g["wb"].max()
        if "soil_moisture_0_to_7cm" in h.columns:
            df["soil_moist"] = g["soil_moisture_0_to_7cm"].mean()

    df.attrs["grid_lat"] = lat
    df.attrs["grid_lon"] = lon
    return df


def _event_probability(scores) -> float:
    """Positive-class probability from a hazard bundle or a raw classifier.

    ``HazardBundle.predict_proba`` already returns calibrated P(event) with
    shape ``(n,)``. A sklearn estimator returns shape ``(n, 2)``.
    """
    arr = np.asarray(scores, dtype=float)
    if arr.ndim == 1:
        return float(arr[0])
    if arr.ndim == 2 and arr.shape[1] >= 2:
        return float(arr[0, 1])
    raise TypeError(f"predict_proba returned shape {arr.shape}; expected (n,) or (n, 2)")


def _infer(bundle, X_row: pd.DataFrame) -> tuple[float, bool]:
    """Return (p_event, alert) from a single-row feature DataFrame.

    Missing values stay missing. Hazard bundles impute with the training-set
    median (random forest) or accept NaN natively (hist gradient boosting).
    Filling soil moisture or wet-bulb with 0 would be a real, wrong value.
    """
    feats = list(bundle.features)
    X = X_row.reindex(columns=feats)
    p = _event_probability(bundle.predict_proba(X))
    alert = p >= bundle.threshold
    return p, alert


def _forecast_issue_frame(df: pd.DataFrame) -> pd.DataFrame:
    """History the forecast is issued from.

    Open-Meteo ``forecast_days=1`` puts the target day in the last row (same
    contract as the rainfall forecaster). Features use every earlier day.
    """
    return df.iloc[:-1]


# ── heavy rain ────────────────────────────────────────────────────────────────

async def predict_heavy_rain(lat: float | None = None, lng: float | None = None, on_date: str | None = None) -> Optional[dict]:
    """Next-day heavy-rain probability (>= 15.6 mm IMD moderate-or-heavier)."""
    if lat is not None or lng is not None or (on_date and str(on_date).strip()):
        return await _predict_heavy_rain_requested(lat, lng, on_date)
    from backend.cache import global_cache
    cache_key = _cache_key("heavy_rain")
    cached = global_cache.get(cache_key)
    if cached and not cached[2]:
        return cached[0]

    bundle = _load("heavy_rain")
    if bundle is None:
        return None

    df = await _fetch_recent_weather(days=65)
    if df is None or len(df) < 62:
        return None

    # Same feature code as training, but keep the latest day even though its
    # next-day rainfall (the label) has not been observed yet.
    from backend.ml.hazards import build_rain_dataset
    aux = bundle.aux or {}
    heavy_mm = aux.get("heavy_mm", 15.6)
    lead = int(aux.get("lead", 1))
    hist = _forecast_issue_frame(df)
    try:
        ds = build_rain_dataset(hist, lead=lead, heavy_mm=heavy_mm,
                                source="Open-Meteo Forecast API (live)",
                                for_inference=True)
    except Exception as exc:
        logger.warning("Rain feature engineering failed: %s", exc)
        return None

    if ds.X.empty:
        return None

    last = ds.X.iloc[[-1]]
    p, alert = _infer(bundle, last)
    # Issued from the last complete day; the target is `lead` days later.
    # With forecast_days=1 and lead=1 that is the final API day, not the day after it.
    for_date = pd.Timestamp(ds.issue_dates[-1]) + pd.Timedelta(days=lead)

    result = {
        "hazard": "heavy_rain",
        "for_date": str(for_date.date()),
        "p_event": round(p, 4),
        "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "heavy_mm_threshold": heavy_mm,
        "grid_lat": df.attrs.get("grid_lat"),
        "grid_lon": df.attrs.get("grid_lon"),
        "label_definition": bundle.meta.get("label_definition"),
        "model": bundle.meta.get("selected_model"),
        "trained_at": bundle.meta.get("trained_at"),
        "gate_passed": bundle.meta.get("gate_passed"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "note": "Predicts tomorrow's rainfall >= 15.6 mm (IMD moderate-or-heavier). Does NOT predict urban flooding.",
    }
    global_cache.set(cache_key, result, ttl_seconds=3600,
                     fetched_at_iso=datetime.now(timezone.utc).isoformat())
    return result


# ── heatwave ──────────────────────────────────────────────────────────────────

def _imd_plains_screen(df: Optional[pd.DataFrame]) -> dict:
    """IMD plains temperature screen on the forecast day. Not a probability."""
    from backend.config import settings
    plain = float(settings.HEAT_PLAIN_THRESHOLD_C)
    severe = float(settings.HEAT_SEVERE_APPARENT_THRESHOLD_C)
    note = (
        "Rule-based IMD plains screen on the Open-Meteo forecast: alert if daily max "
        f">= {plain:g} C, or feels-like >= {severe:g} C. Not a fitted probability. "
        "IMD also requires a departure from the station normal and two consecutive days "
        "before it declares a heat wave; this screen does not check those."
    )
    if df is None or df.empty or "tmax" not in df.columns:
        return {"method": "rule_based", "available": False, "alert": None, "tmax_c": None,
                "threshold_c": plain, "note": "Forecast temperature unavailable. " + note}
    row = df.iloc[-1]
    tmax = row.get("tmax")
    app = row.get("app_tmax") if "app_tmax" in df.columns else None
    tmax_f = None if pd.isna(tmax) else round(float(tmax), 1)
    app_f = None if app is None or pd.isna(app) else round(float(app), 1)
    met = tmax_f is not None and tmax_f >= plain
    severe_met = app_f is not None and app_f >= severe
    return {
        "method": "rule_based",
        "available": tmax_f is not None,
        "for_date": str(pd.Timestamp(row.name).date()),
        "tmax_c": tmax_f,
        "apparent_tmax_c": app_f,
        "threshold_c": plain,
        "severe_apparent_c": severe,
        "alert": bool(met or severe_met),
        "note": note,
    }


def _training_normals(bundle) -> Optional[pd.Series]:
    raw = (bundle.aux or {}).get("normals")
    if not raw:
        return None
    return pd.Series({int(k): float(v) for k, v in raw.items()})


async def predict_heatwave(lat: float | None = None, lng: float | None = None, on_date: str | None = None) -> Optional[dict]:
    """Next-day heat stress. ML when a gated bundle exists, otherwise the IMD screen.

    Returns None only when the weather fetch fails. A missing model is a 200
    with method=rule_based, not a 503.
    """
    if lat is not None or lng is not None or (on_date and str(on_date).strip()):
        return await _predict_heat_requested(lat, lng, on_date)
    from backend.cache import global_cache
    cache_key = _cache_key("heatwave")
    cached = global_cache.get(cache_key)
    if cached and not cached[2]:
        return cached[0]

    df = await _fetch_recent_weather(days=65)
    if df is None or len(df) < 2:
        return None
    screen = _imd_plains_screen(df)
    bundle = _load("heatwave")
    if bundle is None or len(df) < 62:
        result = {
            "hazard": "heatwave",
            "method": "rule_based",
            "trained": False,
            "for_date": screen.get("for_date"),
            "p_event": None,
            "alert": screen.get("alert"),
            "threshold": None,
            "imd_plains_screen": screen,
            "label_definition": screen["note"],
            "model": None,
            "gate_passed": False,
            "note": (
                "No evaluated heat model is loaded. "
                + screen["note"]
                + " An IMD-labelled classifier was not shipped: this ERA5 cell has 18 qualifying days "
                "in 1995-2020 and none in 2021-2026."
            ),
        }
        global_cache.set(cache_key, result, ttl_seconds=3600,
                         fetched_at_iso=datetime.now(timezone.utc).isoformat())
        return result

    aux = bundle.aux or {}
    tmax_thr = aux.get("tmax_thr", 35.0)
    depart = aux.get("depart", 3.0)
    lead = int(aux.get("lead", 1))
    normals = _training_normals(bundle)
    if normals is None:
        result = {
            "hazard": "heatwave",
            "method": "rule_based",
            "trained": False,
            "for_date": screen.get("for_date"),
            "p_event": None,
            "alert": screen.get("alert"),
            "imd_plains_screen": screen,
            "note": "Heat bundle has no training-year normals, so the ML score was withheld. " + screen["note"],
        }
        return result

    try:
        from backend.ml.hazards import build_heat_dataset
        hist = _forecast_issue_frame(df)
        ds = build_heat_dataset(hist, normals, lead=lead,
                                tmax_thr=tmax_thr, depart=depart,
                                abs_thr=aux.get("abs_thr", 45.0),
                                source="Open-Meteo Forecast API (live)",
                                for_inference=True)
    except Exception as exc:
        logger.warning("Heat feature engineering failed: %s", exc)
        return None

    if ds.X.empty:
        return None

    last = ds.X.iloc[[-1]]
    p, alert = _infer(bundle, last)
    for_date = pd.Timestamp(ds.issue_dates[-1]) + pd.Timedelta(days=lead)
    definition = aux.get("definition", "era5_heat_stress")
    result = {
        "hazard": "heatwave",
        "method": "ml",
        "definition": definition,
        "trained": True,
        "for_date": str(for_date.date()),
        "p_event": round(p, 4),
        "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "tmax_threshold_c": tmax_thr,
        "departure_threshold_c": depart,
        "grid_lat": df.attrs.get("grid_lat"),
        "grid_lon": df.attrs.get("grid_lon"),
        "imd_plains_screen": screen,
        "label_definition": bundle.meta.get("label_definition"),
        "model": bundle.meta.get("selected_model"),
        "trained_at": bundle.meta.get("trained_at"),
        "gate_passed": bundle.meta.get("gate_passed"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "note": (
            "ML probability of an ERA5 heat-stress day, using the training-year day-of-year normals "
            "stored with the model. This is not an IMD heat-wave warning. "
            "imd_plains_screen is the separate 40 C forecast rule. "
            "The test set has 11 events: the PR-AUC point estimate beats persistence, but its 95% interval "
            "overlaps persistence, and precision at the alert threshold is low. See models/heatwave/report.md."
        ),
    }
    global_cache.set(cache_key, result, ttl_seconds=3600,
                     fetched_at_iso=datetime.now(timezone.utc).isoformat())
    return result


# ── cyclone intensification ───────────────────────────────────────────────────

_CYCLONE_OPTIONAL = (
    "pres_hpa", "d_wind_6h", "d_wind_12h", "d_wind_24h", "d_pres_24h",
    "age_h", "speed_kmh", "heading_deg",
)


async def predict_cyclone(wind_kt: Optional[float] = None,
                          pres_hpa: Optional[float] = None,
                          lat: Optional[float] = None,
                          lon: Optional[float] = None,
                          dist2land_km: Optional[float] = None,
                          d_wind_6h: Optional[float] = None,
                          d_wind_12h: Optional[float] = None,
                          d_wind_24h: Optional[float] = None,
                          d_pres_24h: Optional[float] = None,
                          age_h: Optional[float] = None,
                          speed_kmh: Optional[float] = None,
                          heading_deg: Optional[float] = None,
                          month: Optional[int] = None) -> Optional[dict]:
    """Cyclone intensification probability for a live system fix.

    No arguments: model metadata and no active system.
    wind_kt without lat/lon: not scored. Coordinates are not invented.
    lat/lon without dist2land_km: distance to land is computed from the
    Natural Earth 50m mask. Other omitted storm fields stay missing and the
    model's median imputer fills them; the response is then confidence=low.
    """
    bundle = _load("cyclone")
    if bundle is None:
        return None

    aux = bundle.aux or {}
    wind_thr = aux.get("wind_thr_kt", 34.0)
    horizon_h = aux.get("horizon_h", 24)
    meta = {
        "hazard": "cyclone",
        "threshold": round(bundle.threshold, 4),
        "wind_thr_kt": wind_thr,
        "horizon_h": horizon_h,
        "model": bundle.meta.get("selected_model"),
        "gate_passed": bundle.meta.get("gate_passed"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "label_definition": bundle.meta.get("label_definition"),
        "trained_at": bundle.meta.get("trained_at"),
    }

    if wind_kt is None:
        return await _cyclone_from_active_feed(meta)

    missing = [name for name, value in (("lat", lat), ("lon", lon)) if value is None]
    if missing:
        return {
            **meta,
            "active_system": True,
            "wind_kt": wind_kt,
            "p_event": None,
            "alert": False,
            "confidence": "insufficient_inputs",
            "missing_fields": missing,
            "imputed_fields": [],
            "note": "Latitude and longitude are required. They are not filled with a default storm position.",
        }

    from backend.ml.coast import distance_to_land_km
    if dist2land_km is None:
        land = distance_to_land_km(float(lat), float(lon))
        dist_value = land["dist2land_km"]
        dist_source = land["source"]
        dist_note = land["note"]
        dist_spacing = land["vertex_spacing_km"]
        dist_covered = land["covered"]
    else:
        land = None
        dist_value = float(dist2land_km)
        dist_source = "caller"
        dist_note = "Distance to land was supplied by the caller and was not recomputed."
        dist_spacing = None
        dist_covered = True

    if dist_value is None:
        return {
            **meta,
            "active_system": True,
            "wind_kt": wind_kt,
            "lat": lat,
            "lon": lon,
            "p_event": None,
            "alert": False,
            "confidence": "insufficient_inputs",
            "missing_fields": ["dist2land_km"],
            "dist2land_source": dist_source,
            "note": dist_note,
        }

    supplied = {
        "pres_hpa": pres_hpa, "d_wind_6h": d_wind_6h, "d_wind_12h": d_wind_12h,
        "d_wind_24h": d_wind_24h, "d_pres_24h": d_pres_24h, "age_h": age_h,
        "speed_kmh": speed_kmh, "heading_deg": heading_deg,
    }
    imputed = [name for name in _CYCLONE_OPTIONAL if supplied[name] is None]
    now = datetime.now(timezone.utc)
    m = month if month is not None else now.month
    heading_rad = np.deg2rad(heading_deg) if heading_deg is not None else np.nan
    pres = np.nan if pres_hpa is None else float(pres_hpa)
    row = pd.DataFrame([{
        "lat": float(lat),
        "lon": float(lon),
        "wind": float(wind_kt),
        "pres": pres,
        "pres_deficit": np.nan if pres_hpa is None else 1010.0 - float(pres_hpa),
        "d_wind_6h": np.nan if d_wind_6h is None else float(d_wind_6h),
        "d_wind_12h": np.nan if d_wind_12h is None else float(d_wind_12h),
        "d_wind_24h": np.nan if d_wind_24h is None else float(d_wind_24h),
        "d_pres_24h": np.nan if d_pres_24h is None else float(d_pres_24h),
        "dist2land_km": float(dist_value),
        "age_h": np.nan if age_h is None else float(age_h),
        "speed_kmh": np.nan if speed_kmh is None else float(speed_kmh),
        "heading_sin": np.sin(heading_rad) if heading_deg is not None else np.nan,
        "heading_cos": np.cos(heading_rad) if heading_deg is not None else np.nan,
        "month_sin": np.sin(2 * np.pi * m / 12),
        "month_cos": np.cos(2 * np.pi * m / 12),
    }])
    p, alert = _infer(bundle, row)
    confidence = "low" if imputed else "high"
    return {
        **meta,
        "active_system": True,
        "wind_kt": wind_kt,
        "lat": lat,
        "lon": lon,
        "p_event": round(p, 4),
        "alert": alert,
        "confidence": confidence,
        "imputed_fields": imputed,
        "missing_fields": [],
        "dist2land_km": round(float(dist_value), 1),
        "dist2land_source": dist_source,
        "dist2land_vertex_spacing_km": dist_spacing,
        "dist2land_covered": dist_covered,
        "month_source": "caller" if month is not None else "utc_now",
        "note": (
            f"Probability that this NIO system (currently {wind_kt:.0f} kt) intensifies to >= {wind_thr:.0f} kt "
            f"within {horizon_h} h. Track-only features; does NOT forecast landfall or Hyderabad impact. "
            + ("Omitted storm fields were left missing and filled by the training-set median imputer; confidence is low. " if imputed else "")
            + dist_note
        ),
    }


def _location_or_refusal(lat, lng, on_date):
    from backend.services.forecast_request import resolve_location, resolve_replay_date
    location = resolve_location(lat, lng)
    target = resolve_replay_date(on_date)
    return location, target


async def _predict_heavy_rain_requested(lat, lng, on_date) -> Optional[dict]:
    from backend.services.ml_archive import fetch_archive_frame, hazard_columns
    from backend.services.ml_replay import score_heavy_replay

    bundle = _load("heavy_rain")
    if bundle is None:
        return None
    location, target = _location_or_refusal(lat, lng, on_date)
    if not location["accepted"]:
        return {
            "hazard": "heavy_rain", "available": False, "trained": True, "p_event": None,
            "alert": None, "location": location, "location_scope": location["scope"],
            "mode": "replay" if target else "live", "read_only": target is not None,
            "note": location["note"], "reason": location["note"],
        }
    if target is None:
        df = await _fetch_recent_weather(days=65, lat=location["lat"], lon=location["lng"])
        if df is None or len(df) < 62:
            return None
        result = await _score_heavy_frame(df, bundle, source="Open-Meteo Forecast API (live, officer point)")
        if result is None:
            return None
        result["location"] = location
        result["location_scope"] = location["scope"]
        result["confidence"] = location["confidence"]
        result["mode"] = "live"
        result["read_only"] = False
        if location["scope"] == "extrapolated":
            result["note"] = location["note"] + " " + result.get("note", "")
        return result
    frame = await fetch_archive_frame(location["lat"], location["lng"], target, history_days=80)
    if frame is None:
        return {
            "hazard": "heavy_rain", "available": False, "trained": True, "p_event": None,
            "mode": "replay", "read_only": True, "for_date": target.isoformat(),
            "location": location, "reason": "Open-Meteo archive did not return a daily table for this replay.",
        }
    return score_heavy_replay(hazard_columns(frame), target, location, bundle)


async def _score_heavy_frame(df: pd.DataFrame, bundle, source: str) -> Optional[dict]:
    from backend.ml.hazards import build_rain_dataset
    aux = bundle.aux or {}
    heavy_mm = aux.get("heavy_mm", 15.6)
    lead = int(aux.get("lead", 1))
    hist = _forecast_issue_frame(df)
    try:
        ds = build_rain_dataset(hist, lead=lead, heavy_mm=heavy_mm, source=source, for_inference=True)
    except Exception as exc:
        logger.warning("Rain feature engineering failed: %s", exc)
        return None
    if ds.X.empty:
        return None
    p, alert = _infer(bundle, ds.X.iloc[[-1]])
    for_date = pd.Timestamp(ds.issue_dates[-1]) + pd.Timedelta(days=lead)
    return {
        "hazard": "heavy_rain",
        "available": True,
        "for_date": str(for_date.date()),
        "p_event": round(p, 4),
        "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "heavy_mm_threshold": heavy_mm,
        "grid_lat": df.attrs.get("grid_lat"),
        "grid_lon": df.attrs.get("grid_lon"),
        "model": bundle.meta.get("selected_model"),
        "trained_at": bundle.meta.get("trained_at"),
        "gate_passed": bundle.meta.get("gate_passed"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "note": "Predicts tomorrow's rainfall >= 15.6 mm (IMD moderate-or-heavier). Does NOT predict urban flooding.",
    }


async def _predict_heat_requested(lat, lng, on_date) -> Optional[dict]:
    from backend.services.ml_archive import fetch_archive_frame, hazard_columns
    from backend.services.ml_replay import score_heat_replay

    location, target = _location_or_refusal(lat, lng, on_date)
    bundle = _load("heatwave")
    if not location["accepted"]:
        return {
            "hazard": "heatwave", "available": False, "trained": bundle is not None, "method": None,
            "p_event": None, "location": location, "location_scope": location["scope"],
            "mode": "replay" if target else "live", "read_only": target is not None,
            "note": location["note"], "reason": location["note"],
        }
    if target is None:
        df = await _fetch_recent_weather(days=65, lat=location["lat"], lon=location["lng"])
        if df is None or len(df) < 2:
            return None
        if bundle is None:
            screen = _imd_plains_screen(df)
            return {
                "hazard": "heatwave", "method": "rule_based", "trained": False,
                "available": screen.get("available"), "p_event": None, "alert": screen.get("alert"),
                "imd_plains_screen": screen, "location": location, "mode": "live",
                "note": screen.get("note"),
            }
        return await _heat_from_frame(df, bundle, location, mode="live")
    if bundle is None:
        return {
            "hazard": "heatwave", "available": False, "trained": False, "method": None,
            "p_event": None, "mode": "replay", "read_only": True,
            "location": location, "reason": "No heat model is loaded, so the replay was not scored.",
        }
    frame = await fetch_archive_frame(location["lat"], location["lng"], target, history_days=80)
    if frame is None:
        return {
            "hazard": "heatwave", "available": False, "trained": True, "method": "ml",
            "p_event": None, "mode": "replay", "read_only": True, "for_date": target.isoformat(),
            "location": location, "reason": "Open-Meteo archive did not return a daily table for this replay.",
        }
    return score_heat_replay(hazard_columns(frame), target, location, bundle)


async def _heat_from_frame(df: pd.DataFrame, bundle, location: dict, mode: str) -> Optional[dict]:
    """Live heat score at an officer-selected point. Replay uses score_heat_replay."""
    from backend.ml.hazards import build_heat_dataset
    screen = _imd_plains_screen(df)
    aux = bundle.aux or {}
    normals = _training_normals(bundle)
    if normals is None or len(df) < 62:
        return {
            "hazard": "heatwave", "method": "rule_based", "trained": False, "available": screen.get("available"),
            "for_date": screen.get("for_date"), "p_event": None, "alert": screen.get("alert"),
            "imd_plains_screen": screen, "location": location, "location_scope": location.get("scope"),
            "mode": mode, "note": "Heat ML score withheld at this point. " + screen.get("note", ""),
        }
    lead = int(aux.get("lead", 1))
    hist = _forecast_issue_frame(df)
    try:
        ds = build_heat_dataset(
            hist, normals, lead=lead, tmax_thr=aux.get("tmax_thr", 35.0), depart=aux.get("depart", 3.0),
            abs_thr=aux.get("abs_thr", 45.0), source="Open-Meteo Forecast API (live, officer point)",
            for_inference=True,
        )
    except Exception as exc:
        logger.warning("Heat feature engineering failed: %s", exc)
        return None
    if ds.X.empty:
        return None
    p, alert = _infer(bundle, ds.X.iloc[[-1]])
    for_date = pd.Timestamp(ds.issue_dates[-1]) + pd.Timedelta(days=lead)
    return {
        "hazard": "heatwave", "method": "ml", "trained": True, "available": True,
        "definition": aux.get("definition", "era5_heat_stress"),
        "for_date": str(for_date.date()), "p_event": round(p, 4), "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "imd_plains_screen": screen, "location": location, "location_scope": location.get("scope"),
        "confidence": "low" if location.get("scope") == "extrapolated" else "limited",
        "mode": mode, "model": bundle.meta.get("selected_model"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "note": location.get("note", "") + " ERA5 heat-stress score, not an IMD heat-wave declaration.",
    }


async def _cyclone_from_active_feed(meta: dict) -> dict:
    from backend.data_sources.ibtracs_active import choose_scorable_system, load_active_snapshot

    snapshot = await load_active_snapshot()
    systems = snapshot.get("systems") or []
    base = {
        **meta,
        "source_name": snapshot.get("name"),
        "source_endpoint": snapshot.get("endpoint"),
        "source_status": snapshot.get("status"),
        "source_fetched_at": snapshot.get("fetched_at"),
        "source_error": snapshot.get("error"),
        "active_systems": [
            {
                "sid": item.get("sid"), "name": item.get("name"), "time": item.get("time"),
                "lat": item.get("lat"), "lon": item.get("lon"), "wind_kt": item.get("wind_kt"),
                "wind_source": item.get("wind_source"), "pres_hpa": item.get("pres_hpa"),
            }
            for item in systems
        ],
    }
    if snapshot.get("status") == "failed":
        return {
            **base,
            "active_system": False,
            "p_event": None,
            "alert": False,
            "confidence": None,
            "note": "IBTrACS ACTIVE feed is unreachable. No cyclone position was invented.",
        }
    chosen = choose_scorable_system(systems)
    if chosen is None:
        if systems:
            newest = max(systems, key=lambda item: item.get("time") or "")
            reason = (
                f"{newest.get('name')} is the latest North Indian Ocean fix in IBTrACS ACTIVE "
                f"({newest.get('time')}). "
            )
            if newest.get("wind_kt") is None:
                reason += "That fix has no WMO or IMD wind, so the model was not scored."
            elif float(newest["wind_kt"]) >= 34:
                reason += (
                    f"It is already at {newest['wind_kt']} kt. The model only scores systems still below 34 kt."
                )
            else:
                reason += "It has no usable latitude and longitude, so it was not scored."
        else:
            reason = (
                "IBTrACS ACTIVE has no North Indian Ocean system. "
                "The file lists storms from the last 7 days and is updated about three times a week. "
                "A position was not invented."
            )
            if snapshot.get("status") == "stale":
                reason = "The latest IBTrACS ACTIVE fetch failed. " + reason
        return {**base, "active_system": bool(systems), "p_event": None, "alert": False, "confidence": None, "note": reason}

    scored = await predict_cyclone(
        wind_kt=chosen["wind_kt"], lat=chosen["lat"], lon=chosen["lon"],
        pres_hpa=chosen.get("pres_hpa"), dist2land_km=chosen.get("dist2land_km"),
        d_wind_6h=chosen.get("d_wind_6h"), d_wind_12h=chosen.get("d_wind_12h"),
        d_wind_24h=chosen.get("d_wind_24h"), d_pres_24h=chosen.get("d_pres_24h"),
        age_h=chosen.get("age_h"), speed_kmh=chosen.get("speed_kmh"),
        heading_deg=chosen.get("heading_deg"), month=chosen.get("month"),
    )
    if scored is None:
        return {**base, "active_system": True, "p_event": None, "note": "Cyclone model output is unavailable."}
    scored.update(base)
    scored["scored_sid"] = chosen["sid"]
    scored["fix_time"] = chosen["time"]
    scored["wind_source"] = chosen.get("wind_source")
    scored["active_system"] = True
    return scored
