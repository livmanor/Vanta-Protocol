"""Officer-chosen point and replay date for the Hyderabad-trained models.

The rainfall, heavy-rain, and heat models were fit at one ERA5 cell
(17.385°N, 78.4867°E). A point within 15 km is treated as that cell.
A point out to 40 km, which covers the Greater Hyderabad box, is scored
with local weather and labelled extrapolated. Beyond 40 km the score is
withheld.

A replay date is the target day. Features are built only from rows before
that day. The archive row on the target day is the actual, when it exists.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from backend.ml.data import HYDERABAD_LAT, HYDERABAD_LON

IN_CELL_KM = 15.0
SUPPORTED_KM = 40.0
EARLIEST_REPLAY = date(2015, 3, 1)
IST = timezone(timedelta(hours=5, minutes=30))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(min(1.0, max(0.0, a))))


def ist_today(now: Optional[datetime] = None) -> date:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(IST).date()


def resolve_location(lat: Optional[float], lng: Optional[float]) -> dict[str, Any]:
    if lat is None and lng is None:
        return {
            "accepted": True,
            "lat": HYDERABAD_LAT,
            "lng": HYDERABAD_LON,
            "distance_km": 0.0,
            "scope": "training_cell",
            "confidence": "reported",
            "note": "Scored at the training cell 17.385°N, 78.4867°E.",
        }
    if lat is None or lng is None:
        raise ValueError("Pass both lat and lng, or neither, to use the Hyderabad training cell.")
    lat_f, lng_f = float(lat), float(lng)
    if not (-90 <= lat_f <= 90 and -180 <= lng_f <= 180):
        raise ValueError("lat must be between -90 and 90 and lng between -180 and 180.")
    distance = round(haversine_km(HYDERABAD_LAT, HYDERABAD_LON, lat_f, lng_f), 1)
    if distance <= IN_CELL_KM:
        return {
            "accepted": True,
            "lat": lat_f,
            "lng": lng_f,
            "distance_km": distance,
            "scope": "training_cell",
            "confidence": "reported",
            "note": f"{distance} km from the training cell. Treated as that cell.",
        }
    if distance <= SUPPORTED_KM:
        return {
            "accepted": True,
            "lat": lat_f,
            "lng": lng_f,
            "distance_km": distance,
            "scope": "extrapolated",
            "confidence": "low",
            "note": (
                f"{distance} km from the training cell 17.385°N, 78.4867°E. "
                "Local weather is scored with weights fit only at that cell, so confidence is low."
            ),
        }
    return {
        "accepted": False,
        "lat": lat_f,
        "lng": lng_f,
        "distance_km": distance,
        "scope": "out_of_range",
        "confidence": None,
        "note": (
            f"{distance} km from the Hyderabad training cell, outside the {SUPPORTED_KM:.0f} km supported radius. "
            "No rainfall, heavy-rain, or heat score was produced."
        ),
    }


def resolve_replay_date(value: Optional[str], today: Optional[date] = None) -> Optional[date]:
    if value is None or not str(value).strip():
        return None
    try:
        parsed = date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ValueError("date must be YYYY-MM-DD.") from exc
    current = today or ist_today()
    if parsed >= current:
        raise ValueError(
            "Replay date must be a past day in Asia/Kolkata. Today's forecast is the live run without a date."
        )
    if parsed < EARLIEST_REPLAY:
        raise ValueError(
            "Replay starts on 2015-03-01, after the rainfall forecaster has 60 days of history. Earlier dates are not scored."
        )
    return parsed


def split_history_and_actual(frame, target: date):
    """Rows before the target day, and the target-day row when the archive has it.

    Rows on or after the target day are not part of the feature frame.
    """
    import pandas as pd

    if frame is None or frame.empty:
        return frame, None
    index = pd.DatetimeIndex(pd.to_datetime(frame.index)).tz_localize(None)
    work = frame.copy()
    work.index = index
    target_ts = pd.Timestamp(target)
    history = work.loc[work.index.normalize() < target_ts].sort_index()
    actual_rows = work.loc[work.index.normalize() == target_ts]
    actual = None if actual_rows.empty else actual_rows.iloc[-1]
    return history, actual
