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
If models/heatwave/model.joblib is absent (gate failed for the strict IMD criteria),
predict_heatwave() returns None and the endpoint responds 503 with an explanation.
The rule-based score_heat() in risk_engine.py remains the primary heatwave signal.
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
    return f"ml_hazards_{hazard}_v1"


async def _fetch_recent_weather(days: int = 65) -> Optional[pd.DataFrame]:
    """Return a daily DataFrame from Open-Meteo forecast+past_days for Hyderabad."""
    from backend.config import settings
    from backend.ml.data import DAILY

    lat, lon = float(settings.DEFAULT_LAT), float(settings.DEFAULT_LNG)
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            r = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat, "longitude": lon,
                    "daily": ",".join(DAILY.keys()),
                    "hourly": "temperature_2m,relative_humidity_2m,dew_point_2m,pressure_msl,cloud_cover",
                    "past_days": days,
                    "forecast_days": 1,
                    "timezone": "Asia/Kolkata",
                },
            )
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

    # Hourly → daily aggregates (rh_mean, dew_mean, pmsl_mean, cloud_mean)
    hourly = payload.get("hourly", {})
    if hourly.get("time"):
        h = pd.DataFrame(hourly)
        h["time"] = pd.to_datetime(h["time"])
        h = h.set_index("time")
        g = h.resample("D")
        df["rh_mean"] = g["relative_humidity_2m"].mean()
        df["dew_mean"] = g["dew_point_2m"].mean()
        df["pmsl_mean"] = g["pressure_msl"].mean()
        df["cloud_mean"] = g["cloud_cover"].mean()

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
    """Return (p_event, alert) from a single-row feature DataFrame."""
    feats = bundle.features
    for col in feats:
        if col not in X_row.columns:
            X_row = X_row.copy()
            X_row[col] = np.nan
    X = X_row[feats].fillna(0.0).infer_objects(copy=False)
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

async def predict_heavy_rain() -> Optional[dict]:
    """Next-day heavy-rain probability (>= 15.6 mm IMD moderate-or-heavier)."""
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

async def predict_heatwave() -> Optional[dict]:
    """Next-day heatwave probability. Returns None if model not available."""
    from backend.cache import global_cache
    cache_key = _cache_key("heatwave")
    cached = global_cache.get(cache_key)
    if cached and not cached[2]:
        return cached[0]

    bundle = _load("heatwave")
    if bundle is None:
        return None

    df = await _fetch_recent_weather(days=65)
    if df is None or len(df) < 62:
        return None

    aux = bundle.aux or {}
    tmax_thr = aux.get("tmax_thr", 40.0)
    depart = aux.get("depart", 4.5)
    lead = aux.get("lead", 1)

    try:
        from backend.ml.hazards import build_heat_dataset, doy_normals
        # Recompute normals using all available history (best effort for inference)
        normals = doy_normals(df["tmax"].dropna(), years=range(df.index.year.min(), df.index.year.max()))
        hist = _forecast_issue_frame(df)
        ds = build_heat_dataset(hist, normals, lead=lead,
                                tmax_thr=tmax_thr, depart=depart,
                                source="Open-Meteo Forecast API (live)",
                                for_inference=True)
    except Exception as exc:
        logger.warning("Heat feature engineering failed: %s", exc)
        return None

    if ds.X.empty:
        return None

    last = ds.X.iloc[[-1]]
    p, alert = _infer(bundle, last)
    for_date = pd.Timestamp(ds.issue_dates[-1]) + pd.Timedelta(days=int(lead))

    result = {
        "hazard": "heatwave",
        "for_date": str(for_date.date()),
        "p_event": round(p, 4),
        "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "tmax_threshold_c": tmax_thr,
        "departure_threshold_c": depart,
        "label_definition": bundle.meta.get("label_definition"),
        "model": bundle.meta.get("selected_model"),
        "trained_at": bundle.meta.get("trained_at"),
        "gate_passed": bundle.meta.get("gate_passed"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "note": f"Predicts tomorrow's heat-wave day (Tmax >= {tmax_thr} C AND >= {depart} C above normal, or >= 45 C). IMD plains criteria.",
    }
    global_cache.set(cache_key, result, ttl_seconds=3600,
                     fetched_at_iso=datetime.now(timezone.utc).isoformat())
    return result


# ── cyclone intensification ───────────────────────────────────────────────────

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

    If called with no arguments, returns a 'no active system' response.
    When a live system is provided (wind_kt required), returns probability that
    the system reaches >= 34 kt (cyclonic storm) within 24 h.
    """
    bundle = _load("cyclone")
    if bundle is None:
        return None

    aux = bundle.aux or {}
    wind_thr = aux.get("wind_thr_kt", 34.0)
    horizon_h = aux.get("horizon_h", 24)

    if wind_kt is None:
        return {
            "hazard": "cyclone",
            "active_system": False,
            "p_event": None,
            "alert": False,
            "threshold": round(bundle.threshold, 4),
            "wind_thr_kt": wind_thr,
            "horizon_h": horizon_h,
            "model": bundle.meta.get("selected_model"),
            "gate_passed": bundle.meta.get("gate_passed"),
            "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
            "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
            "note": "No active system provided. Pass wind_kt to score a live fix. Model covers North Indian Ocean systems below 34 kt.",
        }

    now = datetime.now(timezone.utc)
    m = month if month is not None else now.month
    heading_rad = np.deg2rad(heading_deg) if heading_deg is not None else 0.0

    row = pd.DataFrame([{
        "lat": lat if lat is not None else 15.0,
        "lon": lon if lon is not None else 80.0,
        "wind": wind_kt,
        "pres": pres_hpa if pres_hpa is not None else (1010 - 0.5 * (wind_kt - 20)),
        "pres_deficit": 1010 - (pres_hpa if pres_hpa is not None else (1010 - 0.5 * (wind_kt - 20))),
        "d_wind_6h": d_wind_6h if d_wind_6h is not None else 0.0,
        "d_wind_12h": d_wind_12h if d_wind_12h is not None else 0.0,
        "d_wind_24h": d_wind_24h if d_wind_24h is not None else 0.0,
        "d_pres_24h": d_pres_24h if d_pres_24h is not None else 0.0,
        "dist2land_km": dist2land_km if dist2land_km is not None else 300.0,
        "age_h": age_h if age_h is not None else 24.0,
        "speed_kmh": speed_kmh if speed_kmh is not None else 15.0,
        "heading_sin": np.sin(heading_rad),
        "heading_cos": np.cos(heading_rad),
        "month_sin": np.sin(2 * np.pi * m / 12),
        "month_cos": np.cos(2 * np.pi * m / 12),
    }])

    p, alert = _infer(bundle, row)

    return {
        "hazard": "cyclone",
        "active_system": True,
        "wind_kt": wind_kt,
        "p_event": round(p, 4),
        "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "wind_thr_kt": wind_thr,
        "horizon_h": horizon_h,
        "label_definition": bundle.meta.get("label_definition"),
        "model": bundle.meta.get("selected_model"),
        "trained_at": bundle.meta.get("trained_at"),
        "gate_passed": bundle.meta.get("gate_passed"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "note": (f"Probability that this NIO system (currently {wind_kt:.0f} kt) intensifies to >= {wind_thr:.0f} kt "
                 f"within {horizon_h} h. Track-only features; does NOT forecast landfall or Hyderabad impact."),
    }
