"""GET /api/predict/rain and /api/predict/rain/scorecard."""
from __future__ import annotations

import logging

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from backend.db import get_rain_forecast_scorecard
from backend.services.ml_model import predict_live

router = APIRouter(prefix="/api", tags=["Predict"])
logger = logging.getLogger("vanta.predict_rain")


@router.get("/predict/rain")
async def rain_prediction(
    lat: Optional[float] = Query(None, description="Latitude. Omit both lat and lng to use the Hyderabad training cell."),
    lng: Optional[float] = Query(None, description="Longitude."),
    date: Optional[str] = Query(None, description="Past IST day YYYY-MM-DD. Replay is read-only and uses the archive through the day before."),
):
    """Return next-day rainfall prediction from the trained ML model.

    Cached for ~1 hour on the default live call. Returns 503 when the model bundle does not exist.
    An out-of-range point returns 200 with available false and no amount.
    """
    try:
        result = await predict_live(lat=lat, lng=lng, on_date=date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "ML model not trained yet. Run scripts/train_rainfall_forecaster.py first.",
                "trained": False,
            },
        )
    return {**result, "trained": True}


@router.get("/predict/rain/scorecard")
async def rain_prediction_scorecard():
    """Return logged prediction counts and MAE comparison (no winner before 30 days)."""
    return await get_rain_forecast_scorecard()
