"""Active North Indian Ocean fixes from the NOAA IBTrACS ACTIVE list.

The file lists storms that were active in the last 7 days. NCEI refreshes
IBTrACS v04r01 about three times a week, so a successful download can still
be a few days behind the newest bulletin. Wind is WMO_WIND, then
NEWDELHI_WIND, both in knots. USA_WIND is a 1-minute JTWC wind and is not
used, because the intensification model was trained on the WMO/IMD wind.
"""
from __future__ import annotations

import csv
import io
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

logger = logging.getLogger("vanta.ibtracs_active")

ACTIVE_URL = (
    "https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/"
    "v04r01/access/csv/ibtracs.ACTIVE.list.v04r01.csv"
)
SOURCE_NAME = "NOAA NCEI IBTrACS v04r01 ACTIVE"
CACHE_KEY = "ibtracs_active_nio_v1"
CACHE_TTL_SECONDS = 3600
# A fix this close to 6 h, 12 h, or 24 h earlier can supply an observed wind change.
LAG_TOLERANCE_HOURS = 3.0

_last_good: Optional[dict[str, Any]] = None


def _blank(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _float(value: Any) -> Optional[float]:
    text = _blank(value)
    if text is None:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if math.isnan(number):
        return None
    return number


def _time(value: Any) -> Optional[datetime]:
    text = _blank(value)
    if text is None or not any(ch.isdigit() for ch in text):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _wind_kt(row: dict[str, Any]) -> tuple[Optional[float], Optional[str]]:
    for column in ("WMO_WIND", "NEWDELHI_WIND"):
        speed = _float(row.get(column))
        if speed is not None:
            return speed, column
    return None, None


def _pressure(row: dict[str, Any]) -> Optional[float]:
    for column in ("WMO_PRES", "NEWDELHI_PRES"):
        pressure = _float(row.get(column))
        if pressure is not None:
            return pressure
    return None


def _lag_value(fixes: list[dict[str, Any]], latest: datetime, hours: float, field: str) -> Optional[float]:
    target = latest - timedelta(hours=hours)
    best = None
    best_gap = None
    current = fixes[-1].get(field)
    if current is None:
        return None
    for fix in fixes[:-1]:
        when = fix.get("_time")
        earlier = fix.get(field)
        if when is None or earlier is None or when > latest:
            continue
        gap = abs((when - target).total_seconds()) / 3600.0
        if gap <= LAG_TOLERANCE_HOURS and (best_gap is None or gap < best_gap):
            best = earlier
            best_gap = gap
    if best is None:
        return None
    return round(float(current) - float(best), 1)


def _motion(fixes: list[dict[str, Any]]) -> dict[str, Optional[float]]:
    latest = fixes[-1]
    speed = _float(latest.get("speed_kmh"))
    heading = _float(latest.get("heading_deg"))
    if speed is None or heading is None:
        previous = next((fix for fix in reversed(fixes[:-1]) if fix.get("_time") and fix.get("lat") is not None), None)
        if previous and latest.get("_time") and latest.get("lat") is not None:
            hours = (latest["_time"] - previous["_time"]).total_seconds() / 3600.0
            if hours > 0:
                from backend.ml.hazards import _haversine
                if speed is None:
                    speed = round(_haversine(previous["lat"], previous["lon"], latest["lat"], latest["lon"]) / hours, 1)
                if heading is None:
                    # Degrees clockwise from north, from the previous observed fix.
                    dlat = latest["lat"] - previous["lat"]
                    dlon = latest["lon"] - previous["lon"]
                    heading = round((math.degrees(math.atan2(dlon, dlat)) + 360.0) % 360.0, 1)
    return {"speed_kmh": speed, "heading_deg": heading}


def parse_active_nio(csv_text: str) -> list[dict[str, Any]]:
    """Latest observed fix per North Indian Ocean system. Other basins are dropped."""
    reader = csv.DictReader(io.StringIO(csv_text))
    grouped: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for row in reader:
        when = _time(row.get("ISO_TIME"))
        basin = (_blank(row.get("BASIN")) or "").upper()
        lat, lon = _float(row.get("LAT")), _float(row.get("LON"))
        sid = _blank(row.get("SID"))
        if when is None or sid is None or basin != "NI" or lat is None or lon is None:
            continue
        wind, wind_source = _wind_kt(row)
        names[sid] = _blank(row.get("NAME")) or names.get(sid) or "UNNAMED"
        grouped.setdefault(sid, []).append({
            "_time": when,
            "time": when.isoformat(),
            "lat": lat,
            "lon": lon,
            "wind_kt": wind,
            "wind_source": wind_source,
            "pres_hpa": _pressure(row),
            "dist2land_km": _float(row.get("DIST2LAND")),
            "speed_kmh": _float(row.get("STORM_SPEED")),
            "heading_deg": _float(row.get("STORM_DIR")),
        })

    systems = []
    for sid, fixes in grouped.items():
        fixes.sort(key=lambda item: item["_time"])
        latest = fixes[-1]
        first = fixes[0]["_time"]
        motion = _motion(fixes)
        track = []
        for fix in fixes:
            track.append({
                "time": fix["time"],
                "lat": fix["lat"],
                "lon": fix["lon"],
                "wind_kt": fix["wind_kt"],
                "pres_hpa": fix["pres_hpa"],
            })
        systems.append({
            "sid": sid,
            "name": names.get(sid) or "UNNAMED",
            "basin": "NI",
            "time": latest["time"],
            "lat": latest["lat"],
            "lon": latest["lon"],
            "wind_kt": latest["wind_kt"],
            "wind_source": latest["wind_source"],
            "pres_hpa": latest["pres_hpa"],
            "dist2land_km": latest["dist2land_km"],
            "speed_kmh": motion["speed_kmh"],
            "heading_deg": motion["heading_deg"],
            "d_wind_6h": _lag_value(fixes, latest["_time"], 6, "wind_kt"),
            "d_wind_12h": _lag_value(fixes, latest["_time"], 12, "wind_kt"),
            "d_wind_24h": _lag_value(fixes, latest["_time"], 24, "wind_kt"),
            "d_pres_24h": _lag_value(fixes, latest["_time"], 24, "pres_hpa"),
            "age_h": round((latest["_time"] - first).total_seconds() / 3600.0, 1),
            "month": latest["_time"].month,
            "track": track,
        })
    systems.sort(key=lambda item: item["time"])
    return systems


def choose_scorable_system(systems: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Newest system still below 34 kt with a real position and wind."""
    eligible = [
        item for item in systems
        if item.get("lat") is not None and item.get("lon") is not None
        and item.get("wind_kt") is not None and float(item["wind_kt"]) < 34
    ]
    if not eligible:
        return None
    return max(eligible, key=lambda item: item["time"])


def _public_system(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if not key.startswith("_")}


async def load_active_snapshot() -> dict[str, Any]:
    """Download the ACTIVE list, or serve the last good parse as stale."""
    global _last_good
    from backend.cache import global_cache

    cached = global_cache.get(CACHE_KEY)
    if cached and not cached[2]:
        return cached[0]

    fetched_at = datetime.now(timezone.utc).isoformat()
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            response = await client.get(ACTIVE_URL)
            response.raise_for_status()
            text = response.text
        systems = parse_active_nio(text)
        snapshot = {
            "name": SOURCE_NAME,
            "endpoint": ACTIVE_URL,
            "status": "live",
            "fetched_at": fetched_at,
            "error": None,
            "update_note": "IBTrACS v04r01 is refreshed about three times a week. ACTIVE means storms in the last 7 days.",
            "systems": [_public_system(item) for item in systems],
        }
        _last_good = snapshot
        global_cache.set(CACHE_KEY, snapshot, ttl_seconds=CACHE_TTL_SECONDS, fetched_at_iso=fetched_at)
        return snapshot
    except Exception as exc:
        logger.warning("IBTrACS ACTIVE fetch failed: %s", exc)
        if _last_good is not None:
            stale = dict(_last_good)
            stale["status"] = "stale"
            stale["error"] = str(exc)[:200]
            return stale
        return {
            "name": SOURCE_NAME,
            "endpoint": ACTIVE_URL,
            "status": "failed",
            "fetched_at": None,
            "error": str(exc)[:200],
            "update_note": "IBTrACS v04r01 is refreshed about three times a week. ACTIVE means storms in the last 7 days.",
            "systems": [],
        }


def source_status_fields(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Fields for /api/sources. An empty live file is a status, not a failure."""
    count = len(snapshot.get("systems") or [])
    status = snapshot.get("status") or "failed"
    if status == "live" and count == 0:
        detail = "No North Indian Ocean system in the ACTIVE file (storms from the last 7 days)."
    elif status == "live":
        detail = f"{count} North Indian Ocean system(s)."
    else:
        detail = snapshot.get("error") or snapshot.get("update_note")
    return {
        "name": "NOAA IBTrACS ACTIVE (North Indian Ocean)",
        "endpoint": snapshot.get("endpoint") or ACTIVE_URL,
        "status": status,
        "last_updated": snapshot.get("fetched_at"),
        "error_message": detail,
    }


def reset_active_cache() -> None:
    """Clear the in-process fallback. Tests use this so a failed fetch stays failed."""
    global _last_good
    _last_good = None
