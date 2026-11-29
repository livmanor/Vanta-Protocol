"""Structured evidence from the same model services the predict API uses.

The Predict agent, and Prepare and Respond after it, receive this dict.
Numbers are copied from those services or from the committed metrics files.
A missing model or a failed fetch becomes available=false with empty values.
Nothing here invents a cyclone position or a probability.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("vanta.agents.model_evidence")

ROOT = Path(__file__).resolve().parents[2]
# A fix older than this is a historical track, not a live system.
ACTIVE_FIX_MAX_AGE_HOURS = 48
KNOTS_PER_KMH = 1.0 / 1.852

MODEL_EVIDENCE_RULE = (
    "trained_model_forecasts is evidence from Vanta's evaluated models, produced before this call. "
    "Cite only numbers that appear there. Do not change them, do not round them into a different value, "
    "and do not invent a millimetre amount, probability, threshold, metric, or cyclone position. "
    "If a model's available field is false, say that model output is unavailable and quote unavailable_reason. "
    "If confidence is low or limited, say so and quote the limitation. "
    "A rainfall or heavy-rain probability is not a flood forecast. "
    "The heat model is an ERA5 heat-stress score, not an IMD heat-wave declaration. "
    "The cyclone model is not scored unless an active system with a real latitude and longitude was supplied."
)


def _blank(model_id: str, name: str, reason: str, limitation: str) -> dict[str, Any]:
    return {
        "id": model_id,
        "name": name,
        "available": False,
        "method": None,
        "for_date": None,
        "headline": None,
        "alert": None,
        "threshold": None,
        "confidence": None,
        "version": None,
        "values": {},
        "test_metrics": {},
        "limitation": limitation,
        "unavailable_reason": reason,
    }


def _metrics_file(folder: str) -> dict[str, Any]:
    path = ROOT / "models" / folder / "metrics.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _round(value: Any, places: int = 4) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), places)
    except (TypeError, ValueError):
        return None


def _rainfall_card(raw: Optional[dict]) -> dict[str, Any]:
    limitation = (
        "Predicts next-day rainfall at the Hyderabad grid cell, not flooding. "
        "Heavy-day amounts are still uncertain (test heavy-day error is about 19 mm). "
        "Training used the ERA5 archive; live inputs come from the forecast API."
    )
    if not raw:
        return _blank("rainfall", "Next-day rainfall forecaster", "Rainfall model output is unavailable.", limitation)
    metrics = _metrics_file("rainfall")
    precision = None
    for row in metrics.get("threshold_table") or []:
        try:
            matches = abs(float(row.get("threshold")) - 0.2) < 1e-9
        except (TypeError, ValueError):
            matches = False
        if matches:
            precision = _round(row.get("precision"))
    values = {
        "rain_next_mm": _round(raw.get("rain_next_mm"), 2),
        "p_heavy": _round(raw.get("p_heavy")),
        "heavy_mm_threshold": _round(raw.get("heavy_mm_threshold"), 1),
    }
    test_metrics = {
        "roc_auc": _round(raw.get("test_roc_auc") or metrics.get("model_roc_auc")),
        "pr_auc": _round(metrics.get("model_pr_auc")),
        "precision_at_0_20": precision,
    }
    for_date = raw.get("for_date")
    headline = (
        f"{for_date}: {values['rain_next_mm']} mm next-day rain, "
        f"probability of ≥ {values['heavy_mm_threshold']} mm is {values['p_heavy']}. "
        "No single alert threshold is shipped for this classifier."
    )
    return {
        "id": "rainfall",
        "name": "Next-day rainfall forecaster",
        "available": True,
        "method": "ml",
        "for_date": for_date,
        "headline": headline,
        "alert": None,
        "threshold": None,
        "confidence": "reported",
        "version": raw.get("version"),
        "values": {key: value for key, value in values.items() if value is not None},
        "test_metrics": {key: value for key, value in test_metrics.items() if value is not None},
        "limitation": limitation,
        "unavailable_reason": None,
    }


def _hazard_test_metrics(folder: str, live: dict) -> dict[str, Any]:
    metrics = _metrics_file(folder)
    test = metrics.get("test") or {}
    probabilistic = test.get("probabilistic") or {}
    at_threshold = test.get("at_threshold") or {}
    out = {
        "roc_auc": _round(live.get("test_roc_auc") or probabilistic.get("roc_auc")),
        "pr_auc": _round(live.get("test_pr_auc") or probabilistic.get("pr_auc")),
        "precision": _round(at_threshold.get("precision")),
        "recall": _round(at_threshold.get("recall_POD")),
    }
    return {key: value for key, value in out.items() if value is not None}


def _heavy_rain_card(raw: Optional[dict]) -> dict[str, Any]:
    limitation = (
        "Probability that tomorrow's rain at the training grid cell is ≥ 15.6 mm. "
        "Not a flood forecast. Test precision is about 0.16, so most alerts are false alarms."
    )
    if not raw:
        return _blank("heavy_rain", "Heavy-rain hazard", "Heavy-rain model output is unavailable.", limitation)
    values = {"p_event": _round(raw.get("p_event"))}
    for_date = raw.get("for_date")
    alert = raw.get("alert")
    threshold = _round(raw.get("threshold"))
    headline = (
        f"{for_date}: heavy-rain probability {values['p_event']} "
        f"against alert threshold {threshold}. Alert is {bool(alert)}."
    )
    return {
        "id": "heavy_rain",
        "name": "Heavy-rain hazard",
        "available": True,
        "method": "ml",
        "for_date": for_date,
        "headline": headline,
        "alert": bool(alert) if alert is not None else None,
        "threshold": threshold,
        "confidence": "reported",
        "version": raw.get("model"),
        "values": {key: value for key, value in values.items() if value is not None},
        "test_metrics": _hazard_test_metrics("heavy_rain", raw),
        "limitation": limitation,
        "unavailable_reason": None,
    }


def _heat_card(raw: Optional[dict]) -> dict[str, Any]:
    limitation = (
        "ERA5 heat-stress day (grid maximum ≥ 35 °C and ≥ 3 °C above the training normal), "
        "not an IMD heat-wave declaration. The test set has 11 events and the PR-AUC interval "
        "overlaps persistence. imd_plains_screen is a separate 40 °C rule, not a probability."
    )
    if not raw:
        return _blank("heatwave", "Heat-stress hazard", "Heat model output is unavailable.", limitation)
    method = raw.get("method") or ("ml" if raw.get("trained") else "rule_based")
    p_event = _round(raw.get("p_event"))
    screen = raw.get("imd_plains_screen") or {}
    values: dict[str, Any] = {}
    if p_event is not None:
        values["p_event"] = p_event
    if screen.get("tmax_c") is not None:
        values["imd_screen_tmax_c"] = _round(screen.get("tmax_c"), 1)
    if screen.get("alert") is not None:
        values["imd_screen_alert"] = bool(screen.get("alert"))
    if method == "ml" and p_event is not None:
        headline = (
            f"{raw.get('for_date')}: ERA5 heat-stress probability {p_event} "
            f"against threshold {_round(raw.get('threshold'))}. "
            f"This is not an IMD heat-wave warning. "
            f"IMD 40 °C screen alert is {screen.get('alert')}."
        )
        confidence = "limited"
        available = True
        reason = None
    elif method == "rule_based":
        headline = (
            f"No fitted heat probability. IMD plains screen on the forecast: "
            f"daily max {screen.get('tmax_c')} °C, alert {screen.get('alert')}."
        )
        confidence = "rule_based"
        available = screen.get("available") is True or screen.get("tmax_c") is not None
        reason = None if available else "Heat screen has no forecast temperature."
    else:
        return _blank("heatwave", "Heat-stress hazard", "Heat model output is unavailable.", limitation)
    return {
        "id": "heatwave",
        "name": "Heat-stress hazard",
        "available": available,
        "method": method,
        "for_date": raw.get("for_date") or screen.get("for_date"),
        "headline": headline if available else None,
        "alert": raw.get("alert") if method == "ml" else screen.get("alert"),
        "threshold": _round(raw.get("threshold")) if method == "ml" else _round(screen.get("threshold_c"), 1),
        "confidence": confidence if available else None,
        "version": raw.get("model"),
        "values": values if available else {},
        "test_metrics": _hazard_test_metrics("heatwave", raw) if method == "ml" else {},
        "limitation": limitation,
        "unavailable_reason": reason,
    }


def _parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def active_cyclone_fix(now: Optional[datetime] = None, path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Latest IBTrACS fix that is recent and has a real latitude and longitude.

    Historical tracks in the bundled file are not treated as a live system.
    Wind is taken only from that fix. It is never filled in from the storm maximum.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    source = path or (ROOT / "data" / "ibtracs_active.json")
    # settings may point elsewhere; callers can pass path. Default file is the committed one.
    try:
        from backend.config import settings
        if path is None and settings.IBTRACS_DATA_PATH:
            candidate = Path(settings.IBTRACS_DATA_PATH)
            source = candidate if candidate.is_absolute() else ROOT / candidate
    except Exception:
        pass
    if not source.is_file():
        return None
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    newest: Optional[dict[str, Any]] = None
    newest_time: Optional[datetime] = None
    cutoff = now - timedelta(hours=ACTIVE_FIX_MAX_AGE_HOURS)
    for storm in payload.get("storms") or []:
        track = storm.get("track") or []
        if not track:
            continue
        fix = track[-1]
        when = _parse_time(fix.get("time"))
        lat, lon = fix.get("lat"), fix.get("lon")
        if when is None or when < cutoff or lat is None or lon is None:
            continue
        try:
            lat_f, lon_f = float(lat), float(lon)
        except (TypeError, ValueError):
            continue
        if newest_time is None or when > newest_time:
            wind_kt = fix.get("wind_kt")
            if wind_kt is None and fix.get("wind_kmh") is not None:
                try:
                    wind_kt = float(fix["wind_kmh"]) * KNOTS_PER_KMH
                except (TypeError, ValueError):
                    wind_kt = None
            elif wind_kt is not None:
                try:
                    wind_kt = float(wind_kt)
                except (TypeError, ValueError):
                    wind_kt = None
            pres = fix.get("pressure_hpa")
            try:
                pres_f = float(pres) if pres is not None else None
            except (TypeError, ValueError):
                pres_f = None
            newest_time = when
            newest = {
                "name": storm.get("name") or "UNNAMED",
                "sid": storm.get("sid"),
                "time": when.isoformat(),
                "lat": lat_f,
                "lon": lon_f,
                "wind_kt": None if wind_kt is None else round(wind_kt, 1),
                "pres_hpa": pres_f,
            }
    return newest


def _cyclone_not_scored(reason: str, observed: Optional[dict] = None) -> dict[str, Any]:
    limitation = (
        "Track-only 24-hour intensification model for North Indian Ocean systems currently below 34 kt. "
        "It does not forecast landfall or a Hyderabad impact. "
        "Distance to land, when computed, uses a Natural Earth 50 m coastline and can differ from IBTrACS by tens of kilometres."
    )
    card = _blank("cyclone", "Cyclone intensification", reason, limitation)
    if observed:
        card["observed_fix"] = {
            "name": observed.get("name"),
            "time": observed.get("time"),
            "lat": observed.get("lat"),
            "lon": observed.get("lon"),
            "wind_kt": observed.get("wind_kt"),
        }
    else:
        card["observed_fix"] = None
    card["scored"] = False
    return card


def _cyclone_card(raw: Optional[dict], observed: Optional[dict]) -> dict[str, Any]:
    limitation = (
        "Track-only 24-hour intensification model for North Indian Ocean systems currently below 34 kt. "
        "It does not forecast landfall or a Hyderabad impact. "
        "Omitted pressure and motion fields are imputed and confidence is then low."
    )
    if not observed:
        return _cyclone_not_scored(
            "No active cyclone fix in the last 48 hours with a real latitude and longitude. A position was not invented.",
        )
    if observed.get("wind_kt") is None:
        return _cyclone_not_scored(
            f"{observed.get('name')} has a recent position, but the fix has no wind speed, so the model was not scored.",
            observed,
        )
    if float(observed["wind_kt"]) >= 34:
        return _cyclone_not_scored(
            f"{observed.get('name')} is already at {observed['wind_kt']} kt. "
            "The intensification model only scores systems still below 34 kt, so it was not applied.",
            observed,
        )
    if not raw or raw.get("p_event") is None:
        reason = (raw or {}).get("note") or "Cyclone model output is unavailable."
        card = _cyclone_not_scored(reason, observed)
        return card
    values = {
        "p_event": _round(raw.get("p_event")),
        "wind_kt": _round(raw.get("wind_kt"), 1),
        "lat": observed["lat"],
        "lon": observed["lon"],
        "dist2land_km": _round(raw.get("dist2land_km"), 1),
    }
    return {
        "id": "cyclone",
        "name": "Cyclone intensification",
        "available": True,
        "scored": True,
        "method": "ml",
        "for_date": observed.get("time"),
        "headline": (
            f"{observed.get('name')} at {observed['lat']}, {observed['lon']}: "
            f"probability of reaching 34 kt within 24 h is {values['p_event']} "
            f"(threshold { _round(raw.get('threshold')) }, confidence {raw.get('confidence')})."
        ),
        "alert": raw.get("alert"),
        "threshold": _round(raw.get("threshold")),
        "confidence": raw.get("confidence"),
        "version": raw.get("model"),
        "values": {key: value for key, value in values.items() if value is not None},
        "test_metrics": _hazard_test_metrics("cyclone", raw),
        "limitation": limitation,
        "unavailable_reason": None,
        "observed_fix": {
            "name": observed.get("name"),
            "time": observed.get("time"),
            "lat": observed["lat"],
            "lon": observed["lon"],
            "wind_kt": observed.get("wind_kt"),
        },
        "imputed_fields": list(raw.get("imputed_fields") or []),
        "dist2land_source": raw.get("dist2land_source"),
    }


def unavailable_forecasts(reason: str) -> dict[str, Any]:
    """All four cards, with no numeric values, when collection itself fails."""
    rain = _rainfall_card(None)
    heavy = _heavy_rain_card(None)
    heat = _heat_card(None)
    cyclone = _cyclone_not_scored(reason)
    for card in (rain, heavy, heat):
        card["unavailable_reason"] = reason
        card["values"] = {}
        card["test_metrics"] = {}
        card["headline"] = None
        card["available"] = False
    return {
        "source": "Same service functions as /api/predict/rain and /api/predict/hazards.",
        "rainfall": rain,
        "heavy_rain": heavy,
        "heatwave": heat,
        "cyclone": cyclone,
    }


async def collect_model_forecasts(now: Optional[datetime] = None) -> dict[str, Any]:
    """Call the predict services. One failure does not invent a number or stop the others."""
    from backend.services.ml_hazards import predict_cyclone, predict_heatwave, predict_heavy_rain
    from backend.services.ml_model import predict_live

    async def _call(fn, *args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except Exception as exc:
            logger.warning("Model evidence call %s failed: %s", getattr(fn, "__name__", fn), exc)
            return None

    rain, heavy, heat = await _gather(_call(predict_live), _call(predict_heavy_rain), _call(predict_heatwave))
    observed = None
    cyclone_raw = None
    try:
        observed = active_cyclone_fix(now)
    except Exception as exc:
        logger.warning("Active cyclone lookup failed: %s", exc)
        observed = None
    if observed and observed.get("wind_kt") is not None and float(observed["wind_kt"]) < 34:
        cyclone_raw = await _call(
            predict_cyclone,
            wind_kt=observed["wind_kt"],
            lat=observed["lat"],
            lon=observed["lon"],
            pres_hpa=observed.get("pres_hpa"),
        )
    return {
        "source": "Same service functions as /api/predict/rain and /api/predict/hazards.",
        "rainfall": _rainfall_card(rain if isinstance(rain, dict) else None),
        "heavy_rain": _heavy_rain_card(heavy if isinstance(heavy, dict) else None),
        "heatwave": _heat_card(heat if isinstance(heat, dict) else None),
        "cyclone": _cyclone_card(cyclone_raw if isinstance(cyclone_raw, dict) else None, observed),
    }


async def _gather(*aws):
    import asyncio
    return await asyncio.gather(*aws)
