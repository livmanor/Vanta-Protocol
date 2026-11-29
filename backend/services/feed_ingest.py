"""Startup feed pass for hotspot weather.

The first pass runs as soon as the process starts. It does not wait for
FEED_INGEST_SECONDS. A later restart serves the last scored snapshot from
SQLite immediately and labels it stale until a new fetch replaces it.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional

from backend.config import settings
from backend.models import FeedStatusReport, RiskZone

logger = logging.getLogger("vanta.feed_ingest")

STALE_NOTE = "Stale snapshot fetched at {fetched_at}; not a live reading."
_REFRESH_COOLDOWN_SECONDS = 15.0

_snapshot: Optional[dict[str, Any]] = None
_inflight: Optional[asyncio.Task] = None
_loop_task: Optional[asyncio.Task] = None
_ibtracs_task: Optional[asyncio.Task] = None
_last_attempt_at = 0.0
_phase = "loading"


def reset_feed_state_for_tests() -> None:
    """Drop in-memory feed state. Does not delete the SQLite snapshot."""
    global _snapshot, _inflight, _loop_task, _ibtracs_task, _last_attempt_at, _phase
    for task in (_loop_task, _inflight, _ibtracs_task):
        if task and not task.done():
            task.cancel()
    _snapshot = None
    _inflight = None
    _loop_task = None
    _ibtracs_task = None
    _last_attempt_at = 0.0
    _phase = "loading"


def firms_credential_status() -> str:
    """missing when no MAP_KEY is configured. configured is not the same as live."""
    from backend.services.hazards.tier_a.wildfire import _get_firms_map_key

    return "missing" if not _get_firms_map_key() else "configured"


def relabel_zone_payload(zone: dict[str, Any], fetched_at: str) -> dict[str, Any]:
    """Copy a stored zone so a cached reading cannot be shown as live."""
    copied = copy.deepcopy(zone)
    explanation = dict(copied.get("explanation") or {})
    previous = explanation.get("weather_status")
    if previous != "failed":
        explanation["weather_status"] = "stale"
        explanation["weather_last_updated"] = fetched_at or explanation.get("weather_last_updated")
    note = STALE_NOTE.format(fetched_at=fetched_at or "unknown")
    why = str(explanation.get("why_this") or "").replace("status: live", "status: stale")
    if note not in why:
        why = f"{why} {note}".strip()
    explanation["why_this"] = why or note
    copied["explanation"] = explanation
    return copied


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_fresh() -> bool:
    snap = _snapshot
    if not snap or snap.get("origin") != "network" or snap.get("serve_stale"):
        return False
    if snap.get("phase") not in {"live", "partial"}:
        return False
    fetched = _parse_time(snap.get("fetched_at"))
    if fetched is None:
        return False
    age = (datetime.now(timezone.utc) - fetched).total_seconds()
    return age < float(settings.WEATHER_CACHE_TTL)


def _served_payloads() -> list[dict[str, Any]]:
    snap = _snapshot
    if not snap:
        return []
    stale = not _is_fresh()
    if stale:
        return [relabel_zone_payload(zone, snap.get("fetched_at") or "") for zone in snap.get("zones") or []]
    return [copy.deepcopy(zone) for zone in snap.get("zones") or []]


def _models() -> list[RiskZone]:
    zones = []
    for payload in _served_payloads():
        try:
            zones.append(RiskZone(**payload))
        except Exception as exc:
            logger.warning("Skipping a stored hotspot that no longer matches the schema: %s", exc)
    return zones


def _phase_for(zones: list[RiskZone]) -> str:
    statuses = [
        zone.explanation.weather_status if zone.explanation and zone.explanation.weather_status else "failed"
        for zone in zones
    ]
    if statuses and all(status == "live" for status in statuses):
        return "live"
    if any(status == "live" for status in statuses):
        return "partial"
    if statuses and all(status == "stale" for status in statuses):
        return "stale"
    if any(status == "stale" for status in statuses):
        return "partial"
    return "failed"


def summarize_feed_status(
    *,
    phase: str,
    hotspot_count: int,
    weather_statuses: list[str],
    firms_status: str,
    htp_status: Optional[str] = None,
    ibtracs_status: Optional[str] = None,
    fetched_at: Optional[str] = None,
) -> dict[str, Any]:
    """Header copy. A missing key is listed. A cached reading is stale, not live."""
    missing: list[str] = []
    stale: list[str] = []
    if weather_statuses and any(status in {"failed", "partial"} for status in weather_statuses):
        missing.append("Open-Meteo weather")
    if weather_statuses and any(status == "stale" for status in weather_statuses):
        stale.append("Open-Meteo weather")
    if firms_status == "missing":
        missing.append("NASA FIRMS (no MAP_KEY)")
    elif firms_status == "failed":
        missing.append("NASA FIRMS")
    if htp_status == "failed":
        missing.append("Hyderabad Traffic Police waterlogging")
    elif htp_status == "stale":
        stale.append("Hyderabad Traffic Police waterlogging")
    if ibtracs_status == "failed":
        missing.append("IBTrACS ACTIVE")
    elif ibtracs_status == "stale":
        stale.append("IBTrACS ACTIVE")

    hotspots_active = bool(weather_statuses) and all(status == "live" for status in weather_statuses)
    all_stale = bool(weather_statuses) and all(status == "stale" for status in weather_statuses)
    if phase == "loading" and hotspot_count == 0:
        state = "loading"
        detail = "Loading feeds…"
    elif hotspot_count == 0 and phase in {"failed", "loading"}:
        state = "failed"
        detail = "Data unavailable"
    elif hotspots_active:
        state = "active"
        detail = "Active system"
    elif all_stale:
        state = "stale"
        when = fetched_at or "unknown"
        detail = f"Data status: stale — Open-Meteo weather fetched {when}"
    else:
        state = "partial"
        listed = ", ".join(missing) if missing else "Open-Meteo weather"
        detail = f"Data status: partial — missing: {listed}"
    return {
        "state": state,
        "hotspots_active": hotspots_active,
        "hotspot_count": hotspot_count,
        "missing": missing,
        "stale": stale,
        "fetched_at": fetched_at,
        "detail": detail,
    }


def _ibtracs_peek_status() -> Optional[str]:
    try:
        from backend.data_sources.ibtracs_active import peek_cached_snapshot
    except Exception:
        return None
    snapshot = peek_cached_snapshot()
    if not snapshot:
        return None
    return snapshot.get("status") or None


def _htp_status() -> Optional[str]:
    try:
        from backend.data_sources.htp_waterlogging import source_status_payload
    except Exception:
        return None
    return source_status_payload().get("status")


def build_feed_status() -> FeedStatusReport:
    payloads = _served_payloads()
    statuses = [
        ((payload.get("explanation") or {}).get("weather_status") or "failed")
        for payload in payloads
    ]
    fetched_at = (_snapshot or {}).get("fetched_at")
    summary = summarize_feed_status(
        phase=_phase if payloads or _phase == "failed" else "loading",
        hotspot_count=len(payloads),
        weather_statuses=statuses,
        firms_status=firms_credential_status(),
        htp_status=_htp_status(),
        ibtracs_status=_ibtracs_peek_status(),
        fetched_at=fetched_at,
    )
    if not payloads and _phase == "loading":
        summary["state"] = "loading"
        summary["detail"] = "Loading feeds…"
        summary["hotspots_active"] = False
    return FeedStatusReport(**summary)


async def hydrate_feed_snapshot() -> None:
    """Load the last scored snapshot into memory and mark it stale."""
    global _snapshot, _phase
    from backend.db import load_feed_snapshot

    try:
        row = await load_feed_snapshot()
    except Exception as exc:
        logger.warning("Could not read the feed snapshot: %s", exc)
        row = None
    if row and row.get("zones"):
        _snapshot = {
            "zones": row["zones"],
            "fetched_at": row.get("fetched_at"),
            "origin": "disk",
            "phase": "stale",
            "serve_stale": True,
        }
        _phase = "stale"
        logger.info(
            "feed snapshot hydrated from disk fetched_at=%s hotspots=%s (stale, not live)",
            row.get("fetched_at"),
            len(row["zones"]),
        )
    try:
        from backend.data_sources.ibtracs_active import hydrate_ibtracs_from_disk
        await hydrate_ibtracs_from_disk()
    except Exception as exc:
        logger.warning("Could not read the IBTrACS snapshot: %s", exc)


def _ensure_ibtracs_prefetch() -> None:
    global _ibtracs_task
    if _ibtracs_task and not _ibtracs_task.done():
        return

    async def _prefetch() -> None:
        started = time.perf_counter()
        try:
            from backend.data_sources.ibtracs_active import load_active_snapshot
            snapshot = await load_active_snapshot()
            logger.info(
                "IBTrACS prefetch status=%s systems=%s in %.3fs",
                snapshot.get("status"),
                len(snapshot.get("systems") or []),
                time.perf_counter() - started,
            )
        except Exception as exc:
            logger.warning("IBTrACS prefetch failed: %s", type(exc).__name__)

    _ibtracs_task = asyncio.create_task(_prefetch(), name="ibtracs-prefetch")


def _kick(force: bool = False) -> Optional[asyncio.Task]:
    global _inflight
    if _inflight and not _inflight.done():
        return _inflight
    if not force and _last_attempt_at and (time.time() - _last_attempt_at) < _REFRESH_COOLDOWN_SECONDS:
        return None
    _inflight = asyncio.create_task(_ingest_once(), name="feed-ingest")
    return _inflight


async def _persist(zones: list[dict[str, Any]], fetched_at: str, phase: str) -> None:
    try:
        from backend.db import save_feed_snapshot
        await save_feed_snapshot(zones, fetched_at, phase)
    except Exception as exc:
        logger.warning("Could not store the feed snapshot: %s", exc)


async def _ingest_once() -> None:
    """Fetch HTP hotspots and weather, then publish the snapshot."""
    global _snapshot, _phase, _last_attempt_at
    _last_attempt_at = time.time()
    _ensure_ibtracs_prefetch()
    started = time.perf_counter()
    logger.info("feed ingest started")
    try:
        from backend.services.risk_engine import compute_real_risk_zones
        zones = await compute_real_risk_zones()
    except Exception as exc:
        logger.warning("feed ingest failed: %s", exc)
        if _snapshot and _snapshot.get("zones"):
            _snapshot["serve_stale"] = True
            _snapshot["origin"] = "disk"
            _phase = "stale"
            logger.info(
                "feed ingest kept stale snapshot fetched_at=%s hotspots=%s",
                _snapshot.get("fetched_at"),
                len(_snapshot.get("zones") or []),
            )
        else:
            _phase = "failed"
            logger.info("feed ingest finished with no snapshot in %.3fs", time.perf_counter() - started)
        return

    elapsed = time.perf_counter() - started
    if not zones:
        if _snapshot and _snapshot.get("zones"):
            _snapshot["serve_stale"] = True
            _snapshot["origin"] = "disk"
            _phase = "stale"
            logger.info(
                "feed ingest kept stale snapshot fetched_at=%s hotspots=%s after an empty catalog (%.3fs)",
                _snapshot.get("fetched_at"),
                len(_snapshot["zones"]),
                elapsed,
            )
        else:
            _phase = "failed"
            logger.info("feed ingest finished with no hotspots in %.3fs", elapsed)
        return

    phase = _phase_for(zones)
    if phase == "failed" and _snapshot and _snapshot.get("zones"):
        _snapshot["serve_stale"] = True
        _snapshot["origin"] = "disk"
        _phase = "stale"
        logger.info(
            "feed ingest upstream weather failed; serving stale snapshot fetched_at=%s (%.3fs)",
            _snapshot.get("fetched_at"),
            elapsed,
        )
        return

    fetched_at = datetime.now(timezone.utc).isoformat()
    payload = [zone.model_dump() for zone in zones]
    _snapshot = {
        "zones": payload,
        "fetched_at": fetched_at,
        "origin": "network",
        "phase": phase,
        "serve_stale": phase == "stale",
    }
    _phase = phase
    live = sum(1 for zone in zones if zone.explanation and zone.explanation.weather_status == "live")
    logger.info(
        "feed ingest ready in %.3fs hotspots=%s phase=%s weather_live=%s",
        elapsed,
        len(zones),
        phase,
        live,
    )
    await _persist(payload, fetched_at, phase)


async def get_risk_zones_for_request() -> list[RiskZone]:
    """Return scored hotspots. A disk or expired snapshot is returned stale, without waiting."""
    if _is_fresh():
        return _models()
    if _snapshot and _snapshot.get("zones"):
        _kick(force=False)
        return _models()
    task = _kick(force=True)
    if task is not None:
        try:
            await task
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("feed ingest wait failed: %s", exc)
    return _models()


async def _poll_loop() -> None:
    while True:
        try:
            task = _kick(force=True)
            if task is not None:
                await task
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("feed ingest loop crashed: %s", type(exc).__name__)
        await asyncio.sleep(max(30, int(settings.FEED_INGEST_SECONDS)))


def start_feed_ingestion() -> None:
    """Schedule the first ingest now. The interval is only the gap after that pass."""
    global _loop_task
    if _loop_task and not _loop_task.done():
        return
    _loop_task = asyncio.create_task(_poll_loop(), name="feed-ingest-loop")
    logger.info("feed ingest scheduled (first pass immediate, then every %ss)", settings.FEED_INGEST_SECONDS)


def stop_feed_ingestion() -> None:
    global _loop_task, _inflight, _ibtracs_task
    for task in (_loop_task, _inflight, _ibtracs_task):
        if task and not task.done():
            task.cancel()
    _loop_task = None
