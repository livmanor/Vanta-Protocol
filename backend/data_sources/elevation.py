import asyncio
import hashlib
import httpx
import json as _json
import logging
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Tuple
from backend.config import settings
from backend.cache import global_cache

logger = logging.getLogger("elevation")

# Open-Elevation free tier rate-limits hard. Keep batches small, fail fast on 429,
# and coalesce concurrent callers so risk-zones / hazards / triage do not stampede.
_ELEVATION_BATCH = 10
_FAIL_CACHE_TTL = 120
_elevation_lock = asyncio.Lock()
_inflight: dict[str, asyncio.Future] = {}


def _empty_results(points: List[Tuple[float, float]]) -> List[Dict[str, Any]]:
    return [{"latitude": lat, "longitude": lng, "elevation": None} for lat, lng in points]


async def get_real_elevations(points: List[Tuple[float, float]]) -> Dict[str, Any]:
    """Fetches real elevation in meters for a list of (lat, lng) points from Open-Elevation API.
    Returns terrain elevation as context; absolute elevation alone does not
    establish flood vulnerability for inland Hyderabad locations.
    """
    if not points:
        return {
            "source": "Open-Elevation API",
            "status": "live",
            "data": [],
            "last_updated": datetime.now(timezone.utc).isoformat(),
        }

    key_hash = hashlib.md5(_json.dumps([(round(lat, 5), round(lng, 5)) for lat, lng in points]).encode()).hexdigest()[:10]
    cache_key = f"elevation_points_{key_hash}"
    fail_key = f"{cache_key}_fail"

    cached = global_cache.get(cache_key)
    if cached and not cached[2]:
        data, fetched_at, is_stale = cached
        return {
            "source": "Open-Elevation API",
            "status": "stale" if is_stale else "live",
            "last_updated": fetched_at,
            "data": data,
            "error": None,
        }

    failed = global_cache.get(fail_key)
    if failed and not failed[2]:
        # Recent 429 / outage — do not block risk-zones again.
        return {
            "source": "Open-Elevation API",
            "status": "failed",
            "last_updated": failed[1],
            "data": _empty_results(points),
            "error": str(failed[0]),
        }

    if cached:
        # Stale success is better than waiting on a rate-limited API.
        data, fetched_at, _ = cached
        return {
            "source": "Open-Elevation API",
            "status": "stale",
            "last_updated": fetched_at,
            "data": data,
            "error": None,
        }

    async with _elevation_lock:
        existing = _inflight.get(cache_key)
        if existing is not None:
            waiter = existing
        else:
            loop = asyncio.get_running_loop()
            waiter = loop.create_future()
            _inflight[cache_key] = waiter

            async def _run() -> Dict[str, Any]:
                try:
                    return await _fetch_elevations(points, cache_key, fail_key)
                finally:
                    _inflight.pop(cache_key, None)

            asyncio.create_task(_complete(waiter, _run()))

    return await asyncio.shield(waiter)


async def _complete(fut: asyncio.Future, coro) -> None:
    try:
        fut.set_result(await coro)
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)


async def _fetch_elevations(
    points: List[Tuple[float, float]],
    cache_key: str,
    fail_key: str,
) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    last_error: Optional[str] = None
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            for start in range(0, len(points), _ELEVATION_BATCH):
                batch = points[start:start + _ELEVATION_BATCH]
                loc_str = "|".join(f"{lat},{lng}" for lat, lng in batch)
                url = f"{settings.OPEN_ELEVATION_URL}?locations={loc_str}"
                resp = await client.get(url)
                if resp.status_code == 429:
                    last_error = "Open-Elevation rate limited (HTTP 429)"
                    raise httpx.HTTPStatusError(
                        last_error, request=resp.request, response=resp
                    )
                resp.raise_for_status()
                chunk = resp.json().get("results", [])
                if len(chunk) != len(batch):
                    raise ValueError(
                        f"Elevation batch size mismatch: got {len(chunk)} for {len(batch)} points"
                    )
                results.extend(chunk)

        global_cache.set(cache_key, results, settings.ELEVATION_CACHE_TTL, now_iso)
        return {
            "source": "Open-Elevation API",
            "status": "live",
            "last_updated": now_iso,
            "data": results,
            "error": None,
        }
    except Exception as e:
        logger.warning("Open-Elevation API lookup failed: %s. Using weather-cell elevation fallback.", e)
        global_cache.set(fail_key, last_error or str(e), _FAIL_CACHE_TTL, now_iso)
        cached = global_cache.get(cache_key)
        if cached:
            data, fetched_at, _ = cached
            return {
                "source": "Open-Elevation API",
                "status": "stale",
                "last_updated": fetched_at,
                "data": data,
                "error": str(e),
            }
        return {
            "source": "Open-Elevation API",
            "status": "failed",
            "last_updated": None,
            "data": _empty_results(points),
            "error": last_error or str(e),
        }
