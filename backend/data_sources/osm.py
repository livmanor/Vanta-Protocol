import httpx
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from backend.config import settings
from backend.cache import global_cache

logger = logging.getLogger("osm")

# Public Overpass mirrors in fallback order.
# overpass-api.de returns 406 without a proper User-Agent from some networks;
# we try each mirror in order and use the first that responds.
OVERPASS_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

# Shared headers required by all Overpass instances
OVERPASS_HEADERS = {
    "User-Agent": "VantaProtocol/1.0 (disaster-response-research; contact@vantaprotocol.local)",
    "Accept": "application/json, text/json, */*",
}


async def _query_overpass(query: str, timeout: float = 15.0) -> Optional[Dict]:
    """Try each Overpass mirror in order; return parsed JSON on first success."""
    for url in OVERPASS_MIRRORS:
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    url,
                    data={"data": query},
                    headers=OVERPASS_HEADERS
                )
                if resp.status_code == 200:
                    return resp.json()
                logger.warning(f"Overpass mirror {url} returned HTTP {resp.status_code}")
        except Exception as e:
            logger.warning(f"Overpass mirror {url} failed: {e}")
    return None


async def get_real_shelters_and_stations(bbox: tuple = None) -> Dict[str, Any]:
    """Fetches real police stations, hospitals, and emergency shelters/community halls
    from OpenStreetMap Overpass API for the target bounding box.
    Tries multiple mirrors and sets an honest source status.
    """
    if bbox is None:
        bbox = (settings.BBOX_MIN_LAT, settings.BBOX_MIN_LNG, settings.BBOX_MAX_LAT, settings.BBOX_MAX_LNG)
    min_lat, min_lng, max_lat, max_lng = bbox

    cache_key = f"osm_facilities_{min_lat}_{min_lng}_{max_lat}_{max_lng}"
    cached = global_cache.get(cache_key)
    if cached:
        data, fetched_at, is_stale = cached
        return {
            "source": "OpenStreetMap Overpass API",
            "status": "stale" if is_stale else "live",
            "last_updated": fetched_at,
            "data": data,
            "error": None
        }

    overpass_query = f"""
[out:json][timeout:15];
(
  nwr["amenity"="police"]({min_lat},{min_lng},{max_lat},{max_lng});
  nwr["amenity"="shelter"]({min_lat},{min_lng},{max_lat},{max_lng});
  nwr["amenity"="community_centre"]({min_lat},{min_lng},{max_lat},{max_lng});
  nwr["amenity"="hospital"]({min_lat},{min_lng},{max_lat},{max_lng});
);
out center tags 25;
"""

    raw_data = await _query_overpass(overpass_query)
    now_iso = datetime.now(timezone.utc).isoformat()

    if raw_data is not None:
        raw_elements = raw_data.get("elements", [])
        facilities = []
        for el in raw_elements:
            tags = el.get("tags", {})
            name = tags.get("name", tags.get("amenity", "Facility").title())
            facilities.append({
                "id": f"osm-{el.get('id')}",
                "name": name,
                "type": tags.get("amenity"),
                "lat": el.get("lat", (el.get("center") or {}).get("lat")),
                "lng": el.get("lon", (el.get("center") or {}).get("lon")),
                "tags": tags
            })
        global_cache.set(cache_key, facilities, settings.OSM_CACHE_TTL, now_iso)
        return {
            "source": "OpenStreetMap Overpass API",
            "status": "live",
            "last_updated": now_iso,
            "data": facilities,
            "error": None
        }
    else:
        # All mirrors failed — return honest error state
        # (Do NOT fabricate facilities: agent_rules.md §1.3)
        logger.error("All Overpass mirrors failed. No shelter list will be invented.")
        if cached:
            data, fetched_at, _ = cached
            return {
                "source": "OpenStreetMap Overpass API",
                "status": "stale",
                "last_updated": fetched_at,
                "data": data,
                "error": "All Overpass mirrors unreachable"
            }
        return {
            "source": "OpenStreetMap Overpass API",
            "status": "failed",
            "last_updated": None,
            "data": [],
            "error": "All Overpass API mirrors unreachable from this network"
        }


def _facility_from_element(el: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tags = el.get("tags") or {}
    amenity = tags.get("amenity")
    if tags.get("emergency") == "assembly_point":
        kind = "assembly_point"
    else:
        kind = amenity
    if kind not in ("shelter", "community_centre", "school", "assembly_point", "hospital"):
        return None
    lat = el.get("lat", (el.get("center") or {}).get("lat"))
    lng = el.get("lon", (el.get("center") or {}).get("lon"))
    if lat is None or lng is None:
        return None
    capacity = tags.get("capacity")
    return {
        "id": f"osm-{el.get('id')}",
        "name": tags.get("name") or kind.replace("_", " ").title(),
        "type": kind,
        "lat": lat,
        "lng": lng,
        "capacity": capacity if capacity not in ("", None) else None,
        "tags": tags,
    }


async def get_evacuation_destinations(lat: float, lng: float) -> Dict[str, Any]:
    """Shelters, community halls, schools, and assembly points near one hotspot.

    Schools and halls are OpenStreetMap places, not a confirmed GHMC relief-camp list.
    The public Overpass `out` cap can truncate a dense area. A failure returns no places.
    """
    lat_r, lng_r = round(float(lat), 2), round(float(lng), 2)
    cache_key = f"osm_evac_{lat_r}_{lng_r}"
    cached = global_cache.get(cache_key)
    if cached and not cached[2]:
        data, fetched_at, _stale = cached
        return {
            "source": "OpenStreetMap Overpass API",
            "status": "live",
            "last_updated": fetched_at,
            "data": data,
            "error": None,
        }

    query = f"""
[out:json][timeout:12];
(
  nwr["amenity"="shelter"](around:12000,{lat_r},{lng_r});
  nwr["amenity"="community_centre"](around:12000,{lat_r},{lng_r});
  nwr["amenity"="school"](around:8000,{lat_r},{lng_r});
  nwr["emergency"="assembly_point"](around:12000,{lat_r},{lng_r});
);
out center tags 80;
"""
    raw = await _query_overpass(query, timeout=12.0)
    now_iso = datetime.now(timezone.utc).isoformat()
    if raw is not None:
        facilities = []
        for el in raw.get("elements") or []:
            item = _facility_from_element(el)
            if item:
                facilities.append(item)
        global_cache.set(cache_key, facilities, settings.OSM_CACHE_TTL, now_iso)
        return {
            "source": "OpenStreetMap Overpass API",
            "status": "live",
            "last_updated": now_iso,
            "data": facilities,
            "error": None,
        }
    if cached:
        data, fetched_at, _stale = cached
        return {
            "source": "OpenStreetMap Overpass API",
            "status": "stale",
            "last_updated": fetched_at,
            "data": data,
            "error": "All Overpass mirrors unreachable; using the last destination list",
        }
    logger.error("Evacuation destination query failed. No shelter list will be invented.")
    return {
        "source": "OpenStreetMap Overpass API",
        "status": "failed",
        "last_updated": None,
        "data": [],
        "error": "All Overpass API mirrors unreachable from this network",
    }
