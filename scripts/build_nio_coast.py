"""Build the North Indian Ocean land mask used at cyclone inference time.

Downloads Natural Earth 1:50m land (public domain) and writes
``data/coast/nio_land_50m.json``: polygon rings for point-in-land, plus a
coastline densified to about 25 km for distance-to-land.

    python scripts/build_nio_coast.py
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "coast" / "nio_land_50m.json"
URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_land.geojson"
LAT_MIN, LAT_MAX = -10.0, 32.0
LON_MIN, LON_MAX = 42.0, 102.0
MARGIN = 2.0
STEP_KM = 25.0


def _haversine(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _in_region(lon: float, lat: float, margin: float = 0.0) -> bool:
    return (LAT_MIN - margin) <= lat <= (LAT_MAX + margin) and (LON_MIN - margin) <= lon <= (LON_MAX + margin)


def _densify(ring: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for (lon1, lat1), (lon2, lat2) in zip(ring, ring[1:]):
        dist = _haversine(lat1, lon1, lat2, lon2)
        steps = max(1, int(math.ceil(dist / STEP_KM)))
        for i in range(steps):
            t = i / steps
            out.append([round(lat1 + (lat2 - lat1) * t, 4), round(lon1 + (lon2 - lon1) * t, 4)])
    return out


def main() -> None:
    print(f"Downloading {URL}")
    with httpx.Client(timeout=120.0, follow_redirects=True) as client:
        payload = client.get(URL)
        payload.raise_for_status()
        data = payload.json()

    rings: list[list[list[float]]] = []
    coast: list[list[float]] = []
    for feature in data["features"]:
        geom = feature["geometry"]
        polygons = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        for polygon in polygons:
            if not polygon:
                continue
            flat = [pt for ring in polygon for pt in ring]
            if not any(_in_region(lon, lat, MARGIN) for lon, lat in flat):
                continue
            for ring_i, ring in enumerate(polygon):
                full = [[round(lon, 4), round(lat, 4)] for lon, lat in ring]
                if len(full) < 4:
                    continue
                rings.append(full)
                if ring_i == 0:
                    coast.extend(pt for pt in _densify(full) if _in_region(pt[1], pt[0], 0.0))

    # Unique coast vertices.
    uniq = {(lat, lon) for lat, lon in coast}
    coast_u = [[lat, lon] for lat, lon in sorted(uniq)]
    doc = {
        "source": "Natural Earth 1:50m land (public domain), https://www.naturalearthdata.com/",
        "region": {"lat_min": LAT_MIN, "lat_max": LAT_MAX, "lon_min": LON_MIN, "lon_max": LON_MAX},
        "vertex_spacing_km": STEP_KM,
        "note": (
            "Distance to land is 0 when the point falls inside a land ring, otherwise the minimum "
            "great-circle distance to a coastline vertex. Vertices are the Natural Earth 50m shoreline "
            f"clipped to the North Indian Ocean and densified to about {STEP_KM:.0f} km. "
            "This is not the IBTrACS DIST2LAND field; expect differences of tens of kilometres."
        ),
        "rings": rings,
        "coast_lat_lon": coast_u,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc), encoding="utf-8")
    print(f"Wrote {OUT}  rings={len(rings)} coast_points={len(coast_u)} bytes={OUT.stat().st_size}")


if __name__ == "__main__":
    main()
