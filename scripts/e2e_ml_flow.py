"""Clear end-to-end ML flow smoke: rainfall + hazard endpoints via TestClient.

Run:
  python scripts/e2e_ml_flow.py
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.cache import global_cache
from backend.main import app

ROOT = Path(__file__).resolve().parents[1]


def _print(title: str, payload: dict) -> None:
    print(f"\n=== {title} ===")
    print(json.dumps(payload, indent=2, default=str)[:2500])


def main() -> int:
    global_cache.clear()
    print("Vanta ML e2e flow")
    print("Bundles:")
    for p in (
        ROOT / "models/rainfall/model.joblib",
        ROOT / "models/heavy_rain/model.joblib",
        ROOT / "models/cyclone/model.joblib",
    ):
        print(f"  {'OK' if p.exists() else 'MISSING'}  {p.relative_to(ROOT)}")

    with TestClient(app) as client:
        # 1) Next-day rainfall forecaster
        r = client.get("/api/predict/rain")
        print(f"\n[1] GET /api/predict/rain -> {r.status_code}")
        body = r.json()
        _print("rainfall prediction", body)
        if r.status_code not in (200, 503):
            return 1

        # 2) Scorecard (may be insufficient until enough logs)
        s = client.get("/api/predict/rain/scorecard")
        print(f"\n[2] GET /api/predict/rain/scorecard -> {s.status_code}")
        _print("rainfall scorecard", s.json())

        # 3) Heavy-rain hazard ML
        hr = client.get("/api/predict/hazards/rain")
        print(f"\n[3] GET /api/predict/hazards/rain -> {hr.status_code}")
        _print("heavy rain hazard", hr.json())
        if hr.status_code not in (200, 503):
            return 1

        # 4) Cyclone hazard ML (metadata / no active system without wind_kt)
        cy = client.get("/api/predict/hazards/cyclone")
        print(f"\n[4] GET /api/predict/hazards/cyclone -> {cy.status_code}")
        _print("cyclone hazard", cy.json())
        if cy.status_code not in (200, 503):
            return 1

        # 5) Optional live cyclone score with a sub-cyclone wind fix
        cy_live = client.get("/api/predict/hazards/cyclone", params={"wind_kt": 28.0, "lat": 16.0, "lon": 82.0})
        print(f"\n[5] GET /api/predict/hazards/cyclone?wind_kt=28 -> {cy_live.status_code}")
        _print("cyclone live score", cy_live.json())

        # 6) Hazards summary if present
        summary = client.get("/api/predict/hazards")
        print(f"\n[6] GET /api/predict/hazards -> {summary.status_code}")
        if summary.status_code != 404:
            _print("hazards summary", summary.json())

    print("\nFlow complete.")
    print("Offline eval artifacts: models/*/metrics.json, report.md, evaluation.png")
    print("Interactive docs: http://127.0.0.1:8000/docs  (when uvicorn is running)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
