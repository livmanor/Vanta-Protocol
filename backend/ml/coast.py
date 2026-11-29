"""Distance to land for North Indian Ocean cyclone fixes.

The mask is Natural Earth 1:50m land, clipped and densified by
``scripts/build_nio_coast.py``. A point inside a land ring is 0 km. A point
over water is the great-circle distance to the nearest densified shoreline
vertex (about 25 km spacing). That is an approximation of IBTrACS DIST2LAND,
not a copy of it.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

_PATH = Path(__file__).resolve().parents[2] / "data" / "coast" / "nio_land_50m.json"


@lru_cache(maxsize=1)
def _mask() -> tuple[list, np.ndarray, np.ndarray, dict]:
    doc = json.loads(_PATH.read_text(encoding="utf-8"))
    coast = np.asarray(doc["coast_lat_lon"], dtype=float)
    return doc["rings"], coast[:, 0], coast[:, 1], doc


def _inside_ring(lat: float, lon: float, ring: list) -> bool:
    """Ray cast. ``ring`` vertices are [lon, lat]."""
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-15) + xi):
            inside = not inside
        j = i
    return inside


def _on_land(lat: float, lon: float, rings: list) -> bool:
    return any(_inside_ring(lat, lon, ring) for ring in rings)


def _km(lat: float, lon: float, lats: np.ndarray, lons: np.ndarray) -> float:
    r = 6371.0
    p1 = np.radians(lat)
    p2 = np.radians(lats)
    dlat = np.radians(lats - lat)
    dlon = np.radians(lons - lon)
    a = np.sin(dlat / 2.0) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlon / 2.0) ** 2
    return float(np.min(2 * r * np.arcsin(np.sqrt(np.clip(a, 0, 1)))))


def distance_to_land_km(lat: float, lon: float) -> dict:
    """Return kilometres to land and how the number was obtained.

    Outside the bundled North Indian Ocean window the mask is incomplete, so
    the result is flagged and should not be treated as a measurement.
    """
    rings, lats, lons, doc = _mask()
    region = doc["region"]
    covered = (
        region["lat_min"] <= lat <= region["lat_max"]
        and region["lon_min"] <= lon <= region["lon_max"]
    )
    if not covered:
        return {
            "dist2land_km": None,
            "on_land": None,
            "source": "natural_earth_50m",
            "covered": False,
            "vertex_spacing_km": doc["vertex_spacing_km"],
            "note": "Latitude/longitude is outside the bundled North Indian Ocean land mask.",
        }
    if _on_land(lat, lon, rings):
        km = 0.0
    else:
        km = round(_km(lat, lon, lats, lons), 1)
    return {
        "dist2land_km": km,
        "on_land": km == 0.0,
        "source": "natural_earth_50m",
        "covered": True,
        "vertex_spacing_km": doc["vertex_spacing_km"],
        "note": doc["note"],
    }
