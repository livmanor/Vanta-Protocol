"""Open-Meteo archive fetch for a replay day.

The returned frame can include the target day. Callers must pass only the
rows before that day into feature code. Missing hourly fields stay missing.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Optional

import httpx
import numpy as np
import pandas as pd

from backend.config import settings
from backend.ml.data import DAILY, _wet_bulb_stull

logger = logging.getLogger("vanta.ml_archive")

HOURLY_FIELDS = [
    "temperature_2m", "relative_humidity_2m", "dew_point_2m",
    "pressure_msl", "cloud_cover", "soil_moisture_0_to_7cm",
]


async def fetch_archive_frame(lat: float, lon: float, target: date, history_days: int = 70) -> Optional[pd.DataFrame]:
    """Daily archive from `history_days` before `target` through `target` inclusive."""
    start = target - timedelta(days=history_days)
    hourly = list(HOURLY_FIELDS)
    try:
        async with httpx.AsyncClient(timeout=40.0, follow_redirects=True) as client:
            params = {
                "latitude": lat,
                "longitude": lon,
                "start_date": start.isoformat(),
                "end_date": target.isoformat(),
                "daily": ",".join(DAILY),
                "hourly": ",".join(hourly),
                "timezone": "Asia/Kolkata",
            }
            response = await client.get(settings.OPEN_METEO_ARCHIVE_URL, params=params)
            if response.status_code == 400 and "soil_moisture_0_to_7cm" in hourly:
                hourly = [name for name in hourly if name != "soil_moisture_0_to_7cm"]
                params["hourly"] = ",".join(hourly)
                response = await client.get(settings.OPEN_METEO_ARCHIVE_URL, params=params)
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, list):
                payload = payload[0]
    except Exception as exc:
        logger.warning("Open-Meteo archive fetch failed: %s", exc)
        return None

    daily = payload.get("daily") or {}
    if not daily.get("time"):
        return None
    frame = pd.DataFrame(daily).rename(columns={"time": "date"})
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.set_index("date").sort_index()

    hourly_block = payload.get("hourly") or {}
    if hourly_block.get("time"):
        hourly_frame = pd.DataFrame(hourly_block)
        hourly_frame["time"] = pd.to_datetime(hourly_frame["time"])
        hourly_frame = hourly_frame.set_index("time")
        if "temperature_2m" in hourly_frame.columns and "relative_humidity_2m" in hourly_frame.columns:
            hourly_frame["wb"] = _wet_bulb_stull(
                hourly_frame["temperature_2m"], hourly_frame["relative_humidity_2m"]
            )
        grouped = hourly_frame.resample("D")
        if "relative_humidity_2m" in hourly_frame.columns:
            frame["rh_mean"] = grouped["relative_humidity_2m"].mean()
        if "dew_point_2m" in hourly_frame.columns:
            frame["dew_mean"] = grouped["dew_point_2m"].mean()
        if "pressure_msl" in hourly_frame.columns:
            frame["pmsl_mean"] = grouped["pressure_msl"].mean()
        if "cloud_cover" in hourly_frame.columns:
            frame["cloud_mean"] = grouped["cloud_cover"].mean()
        if "wb" in hourly_frame.columns:
            frame["wetbulb_max"] = grouped["wb"].max()
        if "soil_moisture_0_to_7cm" in hourly_frame.columns:
            frame["soil_moist"] = grouped["soil_moisture_0_to_7cm"].mean()
    frame.attrs["grid_lat"] = float(lat)
    frame.attrs["grid_lon"] = float(lon)
    return frame


def hazard_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Rename Open-Meteo daily names to the hazard-model columns. Do not fill gaps."""
    renamed = frame.rename(columns=DAILY)
    renamed.attrs = dict(frame.attrs)
    return renamed


def _number(row, column: str):
    if row is None or column not in row.index:
        return None
    value = row[column]
    if value is None or (isinstance(value, float) and np.isnan(value)) or pd.isna(value):
        return None
    return float(value)
