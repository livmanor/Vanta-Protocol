"""GET /api/predict/hazards — ML predictions for heavy rain, heatwave, cyclone intensification.

Endpoints:
  GET /api/predict/hazards              -> summary of all three hazard predictions
  GET /api/predict/hazards/rain         -> heavy-rain ML (next-day >= 15.6 mm)
  GET /api/predict/hazards/heatwave     -> heatwave ML (next-day IMD plains criteria)
  GET /api/predict/hazards/cyclone      -> cyclone intensification ML (live-fix scoring)

Heavy rain and cyclone return 503 when that model bundle is absent.
Heat wave returns 200: the evaluated ERA5 heat-stress model when it is loaded,
otherwise a rule-based IMD 40 C screen (method=rule_based, not a probability).
Results are cached for ~1 hour in global_cache.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from backend.services.ml_hazards import (
    predict_cyclone,
    predict_heatwave,
    predict_heavy_rain,
)

router = APIRouter(prefix="/api/predict", tags=["Predict"])
logger = logging.getLogger("vanta.predict_hazards")

_503 = lambda name, reason="Model not trained / gate not passed.": JSONResponse(
    status_code=503,
    content={"hazard": name, "trained": False, "detail": reason},
)


@router.get("/hazards/rain")
async def hazard_rain():
    """ML next-day heavy-rain probability (>= 15.6 mm). Cached 1 h."""
    result = await predict_heavy_rain()
    if result is None:
        return _503("heavy_rain",
                    "Heavy-rain model not available. Run: python scripts/train_hazard_models.py --hazard rain")
    return {**result, "trained": True}


@router.get("/hazards/heatwave")
async def hazard_heatwave():
    """Next-day heat stress. Cached 1 h.

    200 with method=ml when the ERA5 heat-stress model is loaded.
    200 with method=rule_based (IMD 40 C forecast screen, probability null) when it is not.
    503 only when the weather fetch fails.
    """
    result = await predict_heatwave()
    if result is None:
        return _503("heatwave", "Heat forecast unavailable because the weather fetch failed.")
    return result


@router.get("/hazards/cyclone")
async def hazard_cyclone(
    wind_kt: Optional[float] = Query(None, description="Current max sustained wind speed in knots (3-min IMD). Omit if no active system."),
    pres_hpa: Optional[float] = Query(None, description="Central pressure in hPa."),
    lat: Optional[float] = Query(None, description="Current latitude."),
    lon: Optional[float] = Query(None, description="Current longitude."),
    dist2land_km: Optional[float] = Query(None, description="Distance to nearest land in km."),
    d_wind_6h: Optional[float] = Query(None, description="Wind speed change in last 6 h (kt)."),
    d_wind_12h: Optional[float] = Query(None, description="Wind speed change in last 12 h (kt)."),
    d_wind_24h: Optional[float] = Query(None, description="Wind speed change in last 24 h (kt)."),
    d_pres_24h: Optional[float] = Query(None, description="Pressure change in last 24 h (hPa, positive = rising)."),
    age_h: Optional[float] = Query(None, description="Age of the system since first track point (hours)."),
    speed_kmh: Optional[float] = Query(None, description="Storm translation speed (km/h)."),
    heading_deg: Optional[float] = Query(None, description="Storm heading (degrees clockwise from north)."),
    month: Optional[int] = Query(None, description="Month (1-12). Defaults to current UTC month."),
):
    """ML cyclone intensification probability for a live North-Indian-Ocean fix.

    Pass wind_kt, lat, and lon to score a system. Distance to land is computed
    from lat/lon unless dist2land_km is passed. Omitted pressure and motion
    fields are not invented; they are imputed and confidence is low.
    Without wind_kt, returns model metadata and no active system.
    """
    result = await predict_cyclone(
        wind_kt=wind_kt, pres_hpa=pres_hpa, lat=lat, lon=lon,
        dist2land_km=dist2land_km, d_wind_6h=d_wind_6h, d_wind_12h=d_wind_12h,
        d_wind_24h=d_wind_24h, d_pres_24h=d_pres_24h,
        age_h=age_h, speed_kmh=speed_kmh, heading_deg=heading_deg, month=month,
    )
    if result is None:
        return _503("cyclone",
                    "Cyclone model not available. Run: python scripts/train_hazard_models.py --hazard cyclone")
    return {**result, "trained": True}


@router.get("/hazards")
async def hazard_summary():
    """Summary of all three ML hazard predictions. Cached 1 h each."""
    rain = await predict_heavy_rain()
    heat = await predict_heatwave()
    cyc = await predict_cyclone()   # no active system — returns model meta
    return {
        "heavy_rain": {**(rain or {}), "trained": rain is not None},
        "heatwave": heat or {
            "hazard": "heatwave",
            "trained": False,
            "method": "rule_based",
            "p_event": None,
            "note": "Heat forecast unavailable because the weather fetch failed.",
        },
        "cyclone": {**(cyc or {}), "trained": cyc is not None},
    }
