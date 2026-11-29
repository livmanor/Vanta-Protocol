"""Score a past day from an archive frame without using that day as a feature."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Optional

import numpy as np
import pandas as pd

from backend.services.forecast_request import split_history_and_actual
from backend.services.ml_archive import _number


def _refusal(kind: str, location: dict, reason: str, mode: str = "replay") -> dict[str, Any]:
    return {
        "available": False,
        "mode": mode,
        "read_only": mode == "replay",
        "hazard": kind,
        "for_date": None,
        "p_event": None,
        "rain_next_mm": None,
        "alert": None,
        "location": location,
        "location_scope": location.get("scope"),
        "confidence": None,
        "reason": reason,
        "note": reason,
    }


def _history_reaches(history: pd.DataFrame, target: date) -> Optional[date]:
    if history is None or history.empty:
        return None
    last = pd.Timestamp(history.index.max()).date()
    if last != target - timedelta(days=1):
        return None
    return last


def score_rainfall_replay(frame: pd.DataFrame, target: date, location: dict, bundle: dict) -> dict[str, Any]:
    from scripts.train_rainfall_forecaster import HEAVY_MM, build

    if not location.get("accepted"):
        return _refusal("rainfall", location, location.get("note") or "Location is outside the supported radius.")
    history, actual = split_history_and_actual(frame, target)
    issue = _history_reaches(history, target)
    if issue is None:
        return _refusal(
            "rainfall",
            location,
            f"Archive history does not include {target - timedelta(days=1)}, so {target} was not scored.",
        )
    try:
        featured = build(history, for_inference=True)
    except Exception as exc:
        return _refusal("rainfall", location, f"Rainfall features could not be built: {exc}")
    if featured.empty:
        return _refusal("rainfall", location, "Not enough archive days before the chosen date to build rainfall features.")

    row = featured.iloc[[-1]]
    # The feature row must be the day before the target. build() keeps that row
    # when rain_30d is present; a later row would mean the split failed.
    if pd.Timestamp(row.index[-1]).date() != issue:
        return _refusal("rainfall", location, "Rainfall features were not aligned to the day before the chosen date.")
    features = bundle.get("features") or []
    for column in features:
        if column not in row.columns:
            row = row.copy()
            row[column] = 0.0
    matrix = row[features].fillna(0.0)
    rain_mm = float(np.expm1(bundle["regressor"].predict(matrix))[0])
    probability = float(bundle["classifier"].predict_proba(matrix)[0, 1])
    actual_mm = _number(actual, "precipitation_sum")
    heavy_mm = float(bundle.get("heavy_mm", HEAVY_MM))
    metrics = bundle.get("metrics") or {}
    return {
        "available": True,
        "mode": "replay",
        "read_only": True,
        "hazard": "rainfall",
        "for_date": target.isoformat(),
        "feature_through": issue.isoformat(),
        "rain_next_mm": round(max(rain_mm, 0.0), 2),
        "p_heavy": round(probability, 4),
        "heavy_mm_threshold": heavy_mm,
        "actual_rain_mm": None if actual_mm is None else round(actual_mm, 2),
        "actual_heavy": None if actual_mm is None else actual_mm >= heavy_mm,
        "actual_source": "Open-Meteo ERA5 archive" if actual_mm is not None else None,
        "location": location,
        "location_scope": location.get("scope"),
        "confidence": location.get("confidence"),
        "version": bundle.get("version"),
        "trained_at": bundle.get("trained_at"),
        "test_roc_auc": metrics.get("model_roc_auc"),
        "data_source": "Open-Meteo archive, features through the day before for_date",
        "note": "Historical replay. Nothing was written to the live forecast log.",
    }


def score_heavy_replay(frame: pd.DataFrame, target: date, location: dict, bundle) -> dict[str, Any]:
    from backend.ml.hazards import build_rain_dataset
    from backend.services.ml_hazards import _infer

    if not location.get("accepted"):
        return _refusal("heavy_rain", location, location.get("note") or "Location is outside the supported radius.")
    history, actual = split_history_and_actual(frame, target)
    issue = _history_reaches(history, target)
    if issue is None:
        return _refusal(
            "heavy_rain",
            location,
            f"Archive history does not include {target - timedelta(days=1)}, so {target} was not scored.",
        )
    aux = bundle.aux or {}
    heavy_mm = aux.get("heavy_mm", 15.6)
    lead = int(aux.get("lead", 1))
    try:
        dataset = build_rain_dataset(
            history, lead=lead, heavy_mm=heavy_mm,
            source="Open-Meteo ERA5 archive (replay)", for_inference=True,
        )
    except Exception as exc:
        return _refusal("heavy_rain", location, f"Heavy-rain features could not be built: {exc}")
    if dataset.X.empty:
        return _refusal("heavy_rain", location, "Not enough archive days before the chosen date to build heavy-rain features.")
    issued = pd.Timestamp(dataset.issue_dates[-1]).date()
    predicted_for = issued + timedelta(days=lead)
    if predicted_for != target:
        return _refusal(
            "heavy_rain",
            location,
            f"Heavy-rain features end on {issued}, which does not forecast {target}.",
        )
    probability, alert = _infer(bundle, dataset.X.iloc[[-1]])
    actual_mm = _number(actual, "precip")
    return {
        "available": True,
        "trained": True,
        "mode": "replay",
        "read_only": True,
        "hazard": "heavy_rain",
        "for_date": target.isoformat(),
        "feature_through": issued.isoformat(),
        "p_event": round(probability, 4),
        "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "heavy_mm_threshold": heavy_mm,
        "actual_rain_mm": None if actual_mm is None else round(actual_mm, 2),
        "actual_heavy": None if actual_mm is None else actual_mm >= float(heavy_mm),
        "actual_source": "Open-Meteo ERA5 archive" if actual_mm is not None else None,
        "location": location,
        "location_scope": location.get("scope"),
        "confidence": location.get("confidence"),
        "grid_lat": location.get("lat"),
        "grid_lon": location.get("lng"),
        "model": bundle.meta.get("selected_model"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "note": "Historical replay of the next-day heavy-rain model. Not a flood forecast. Nothing was written to live operations.",
    }


def score_heat_replay(frame: pd.DataFrame, target: date, location: dict, bundle) -> dict[str, Any]:
    from backend.ml.hazards import build_heat_dataset
    from backend.services.ml_hazards import _infer, _training_normals

    if not location.get("accepted"):
        return _refusal("heatwave", location, location.get("note") or "Location is outside the supported radius.")
    normals = _training_normals(bundle)
    if normals is None:
        return _refusal("heatwave", location, "Heat bundle has no training-year normals, so the replay score was withheld.")
    history, actual = split_history_and_actual(frame, target)
    issue = _history_reaches(history, target)
    if issue is None:
        return _refusal(
            "heatwave",
            location,
            f"Archive history does not include {target - timedelta(days=1)}, so {target} was not scored.",
        )
    aux = bundle.aux or {}
    lead = int(aux.get("lead", 1))
    tmax_thr = aux.get("tmax_thr", 35.0)
    depart = aux.get("depart", 3.0)
    try:
        dataset = build_heat_dataset(
            history, normals, lead=lead, tmax_thr=tmax_thr, depart=depart,
            abs_thr=aux.get("abs_thr", 45.0),
            source="Open-Meteo ERA5 archive (replay)", for_inference=True,
        )
    except Exception as exc:
        return _refusal("heatwave", location, f"Heat features could not be built: {exc}")
    if dataset.X.empty:
        return _refusal("heatwave", location, "Not enough archive days before the chosen date to build heat features.")
    issued = pd.Timestamp(dataset.issue_dates[-1]).date()
    if issued + timedelta(days=lead) != target:
        return _refusal("heatwave", location, f"Heat features end on {issued}, which does not forecast {target}.")
    probability, alert = _infer(bundle, dataset.X.iloc[[-1]])
    actual_tmax = _number(actual, "tmax")
    doy = min(target.timetuple().tm_yday, 366)
    normal = None if doy not in normals.index else float(normals.loc[doy])
    actual_stress = None
    if actual_tmax is not None and normal is not None:
        actual_stress = (actual_tmax >= float(tmax_thr) and actual_tmax >= normal + float(depart)) or actual_tmax >= float(aux.get("abs_thr", 45.0))
    return {
        "available": True,
        "trained": True,
        "method": "ml",
        "mode": "replay",
        "read_only": True,
        "hazard": "heatwave",
        "definition": aux.get("definition", "era5_heat_stress"),
        "for_date": target.isoformat(),
        "feature_through": issued.isoformat(),
        "p_event": round(probability, 4),
        "alert": alert,
        "threshold": round(bundle.threshold, 4),
        "actual_tmax_c": None if actual_tmax is None else round(actual_tmax, 1),
        "actual_heat_stress": actual_stress,
        "actual_source": "Open-Meteo ERA5 archive" if actual_tmax is not None else None,
        "location": location,
        "location_scope": location.get("scope"),
        "confidence": "low" if location.get("scope") == "extrapolated" else "limited",
        "model": bundle.meta.get("selected_model"),
        "test_roc_auc": bundle.meta.get("test_metrics", {}).get("roc_auc"),
        "test_pr_auc": bundle.meta.get("test_metrics", {}).get("pr_auc"),
        "imd_plains_screen": {
            "method": "rule_based",
            "for_date": target.isoformat(),
            "tmax_c": None if actual_tmax is None else round(actual_tmax, 1),
            "alert": None if actual_tmax is None else actual_tmax >= 40,
            "note": "Archive daily max compared with 40 °C. Not an IMD heat-wave declaration.",
        },
        "note": (
            "Historical replay of the ERA5 heat-stress model. Not an IMD heat-wave declaration. "
            "Nothing was written to live operations."
        ),
    }
