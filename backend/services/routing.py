import asyncio
import copy
import httpx
import math
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple
from backend.config import settings
from backend.cache import global_cache
from backend.models import EvacuationRoute, BlockedRoad
from backend.data_sources.osm import get_evacuation_destinations, get_real_shelters_and_stations
from backend.db import fetch_blocked_roads

logger = logging.getLogger("routing")

# A shelter farther than this is not a usable Hyderabad evacuation destination.
MAX_SHELTER_DISTANCE_KM = 30
MAX_SHELTERS_TO_TRY = 3
EARTH_RADIUS_M = 6_371_000
NO_VERIFIED_DESTINATION = (
    "No verified destination found. OpenStreetMap did not return a shelter, "
    "community centre, or hospital inside Hyderabad."
)
CLOSURE_STATUS_NOTE = (
    "Officer-entered blocks have no resolved status, so confirm they are still active."
)
ROUTING_UNAVAILABLE = (
    "Road-network routing is unavailable. The request to the OSRM demo server failed or timed out. "
    "No route was invented."
)
NO_ROUTE_FROM_ROUTER = (
    "OSRM responded but did not return a driving route to a verified destination. "
    "No route was invented."
)
# Shelter-like OSM places first. A hospital is only used when none of these are in range.
SUITABLE_DESTINATION_TYPES = ("shelter", "community_centre", "assembly_point", "school")
HOSPITAL_DESTINATION_TYPES = ("hospital",)
ROAD_ETA_LIMIT = 6
_osrm_semaphore = None
_osrm_semaphore_loop = None


def source_name() -> str:
    return f"OSRM ({settings.OSRM_ROUTE_URL})"


def _osrm_limit():
    """Cap concurrent demo-router calls. A new event loop gets a new semaphore."""
    global _osrm_semaphore, _osrm_semaphore_loop
    loop = asyncio.get_running_loop()
    if _osrm_semaphore is None or _osrm_semaphore_loop is not loop:
        _osrm_semaphore = asyncio.Semaphore(3)
        _osrm_semaphore_loop = loop
    return _osrm_semaphore


def haversine_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def _geometry_lines(geometry: Optional[Dict[str, Any]]) -> List[List[Tuple[float, float]]]:
    """Return polylines as (longitude, latitude) pairs. A Point is a one-vertex line."""
    if not isinstance(geometry, dict):
        return []
    kind = geometry.get("type")
    coords = geometry.get("coordinates")
    if kind == "Point" and isinstance(coords, (list, tuple)) and len(coords) >= 2:
        return [[(float(coords[0]), float(coords[1]))]]
    if kind == "LineString" and isinstance(coords, list):
        line = [(float(point[0]), float(point[1])) for point in coords if isinstance(point, (list, tuple)) and len(point) >= 2]
        return [line] if line else []
    if kind == "MultiLineString" and isinstance(coords, list):
        lines = []
        for part in coords:
            if not isinstance(part, list):
                continue
            line = [(float(point[0]), float(point[1])) for point in part if isinstance(point, (list, tuple)) and len(point) >= 2]
            if line:
                lines.append(line)
        return lines
    return []


def _xy_m(lat: float, lng: float, lat0: float) -> Tuple[float, float]:
    return (
        math.radians(lng) * math.cos(math.radians(lat0)) * EARTH_RADIUS_M,
        math.radians(lat) * EARTH_RADIUS_M,
    )


def _point_segment_m(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    abx, aby = bx - ax, by - ay
    denom = abx * abx + aby * aby
    if denom == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * abx + (py - ay) * aby) / denom))
    return math.hypot(px - (ax + t * abx), py - (ay + t * aby))


def _segments_cross(a, b, c, d) -> bool:
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return orient(a, b, c) * orient(a, b, d) < 0 and orient(c, d, a) * orient(c, d, b) < 0


def _segment_distance_m(a, b, c, d) -> float:
    if _segments_cross(a, b, c, d):
        return 0.0
    return min(
        _point_segment_m(*a, *c, *d),
        _point_segment_m(*b, *c, *d),
        _point_segment_m(*c, *a, *b),
        _point_segment_m(*d, *a, *b),
    )


def conflicting_road_names(route_geometry: Dict[str, Any], blocked_roads: List[BlockedRoad], buffer_m: float) -> List[str]:
    """Names of officer-reported closures whose geometry comes within buffer_m of the route."""
    route_lines = [line for line in _geometry_lines(route_geometry) if len(line) >= 2]
    if not route_lines:
        return []
    lat0 = route_lines[0][0][1]
    route_xy = [[_xy_m(lat, lng, lat0) for lng, lat in line] for line in route_lines]
    names = []
    for road in blocked_roads:
        name = road.name or "Unnamed closure"
        hit = False
        for road_line in _geometry_lines(road.geometry):
            road_xy = [_xy_m(lat, lng, lat0) for lng, lat in road_line]
            if len(road_xy) == 1:
                px, py = road_xy[0]
                for route in route_xy:
                    for index in range(len(route) - 1):
                        if _point_segment_m(px, py, *route[index], *route[index + 1]) <= buffer_m:
                            hit = True
                            break
                    if hit:
                        break
            else:
                for route in route_xy:
                    for index in range(len(route) - 1):
                        for road_index in range(len(road_xy) - 1):
                            if _segment_distance_m(route[index], route[index + 1], road_xy[road_index], road_xy[road_index + 1]) <= buffer_m:
                                hit = True
                                break
                        if hit:
                            break
                    if hit:
                        break
            if hit:
                break
        if hit:
            names.append(name)
    return names


def _osrm_cache_key(start_lng: float, start_lat: float, dest_lng: float, dest_lat: float) -> str:
    return f"osrm:{start_lng:.4f},{start_lat:.4f};{dest_lng:.4f},{dest_lat:.4f}"


def _stamp_routes(routes: List[Dict[str, Any]], fetched_at: str, freshness: str) -> List[Dict[str, Any]]:
    stamped = copy.deepcopy(routes)
    for route in stamped:
        route["fetched_at"] = fetched_at
        route["freshness"] = freshness
    return stamped


async def _fetch_osrm_routes(start_lng: float, start_lat: float, dest_lng: float, dest_lat: float) -> Optional[List[Dict[str, Any]]]:
    """One HTTP call. None means the router could not be used. [] means it returned no line."""
    url = (
        f"{settings.OSRM_ROUTE_URL}/{start_lng},{start_lat};{dest_lng},{dest_lat}"
        "?overview=full&geometries=geojson&alternatives=true"
    )
    async with _osrm_limit():
        async with httpx.AsyncClient(timeout=settings.OSRM_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
    if resp.status_code != 200:
        logger.warning("OSRM returned %s for %s", resp.status_code, url)
        return None
    parsed = []
    for route in resp.json().get("routes") or []:
        geometry = route.get("geometry")
        if not isinstance(geometry, dict) or not geometry.get("coordinates"):
            continue
        parsed.append({
            "distance": float(route.get("distance") or 0),
            "duration": float(route.get("duration") or 0),
            "geometry": geometry,
        })
    return parsed


async def _request_osrm_routes(start_lng: float, start_lat: float, dest_lng: float, dest_lat: float) -> Optional[List[Dict[str, Any]]]:
    """Cached OSRM alternatives. None when the router cannot be used. Never a straight line."""
    key = _osrm_cache_key(start_lng, start_lat, dest_lng, dest_lat)
    cached = global_cache.get(key)
    fresh = None
    if cached and not cached[2]:
        data, fetched_at, _stale = cached
        if not data.get("ok"):
            return None
        return _stamp_routes(data.get("routes") or [], fetched_at, "cached")
    if cached:
        fresh = cached
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        parsed = await _fetch_osrm_routes(start_lng, start_lat, dest_lng, dest_lat)
    except Exception as exc:
        logger.warning("OSRM routing request failed: %s", exc)
        parsed = None
    if parsed is None:
        global_cache.set(key, {"ok": False, "routes": []}, 45, now_iso)
        if fresh and fresh[0].get("ok"):
            logger.warning("OSRM refresh failed. Using the cached driving line from %s.", fresh[1])
            return _stamp_routes(fresh[0].get("routes") or [], fresh[1], "stale")
        return None
    global_cache.set(key, {"ok": True, "routes": parsed}, settings.OSRM_CACHE_TTL, now_iso)
    return _stamp_routes(parsed, now_iso, "live")


def _route_model(
    zone_id, zone_name, shelter, route, why_this, conflicts, computed_at,
    hazards_avoided=None, hazards_unavoidable=None, shelter_source=None, shelter_fetched_at=None,
) -> EvacuationRoute:
    freshness = route.get("freshness") or "live"
    if freshness not in ("live", "cached", "stale"):
        freshness = "live"
    return EvacuationRoute(
        id=f"route-{zone_id}-{int(datetime.now().timestamp())}",
        zone_id=zone_id,
        zone_name=zone_name,
        shelter_name=shelter.get("name") or "Designated Emergency Shelter",
        shelter_lat=shelter["lat"],
        shelter_lng=shelter["lng"],
        distance_meters=round(route["distance"], 1),
        duration_seconds=round(route["duration"], 1),
        geometry=route["geometry"],
        why_this=why_this,
        computed_at=computed_at,
        blocked_road_conflicts=conflicts,
        source=source_name(),
        fetched_at=route.get("fetched_at") or computed_at,
        freshness=freshness,
        routing_status="road_network",
        hazards_avoided=list(hazards_avoided or []),
        hazards_unavoidable=list(hazards_unavoidable or []),
        shelter_source=shelter_source,
        shelter_fetched_at=shelter_fetched_at,
        destination_type=shelter.get("type"),
    )


def _rank_destinations(facilities: List[Dict[str, Any]], start_lat: float, start_lng: float):
    suitable = []
    hospitals = []
    for facility in facilities:
        if facility.get("lat") is None or facility.get("lng") is None:
            continue
        kind = facility.get("type")
        distance_km = haversine_distance_km(start_lat, start_lng, facility["lat"], facility["lng"])
        if distance_km > MAX_SHELTER_DISTANCE_KM:
            continue
        if kind in SUITABLE_DESTINATION_TYPES:
            suitable.append((distance_km, facility))
        elif kind in HOSPITAL_DESTINATION_TYPES:
            hospitals.append((distance_km, facility))
    pool = suitable or hospitals
    pool.sort(key=lambda item: item[0])
    return pool[:MAX_SHELTERS_TO_TRY]


def _hazard_roads(points: Optional[List[Dict[str, Any]]]) -> List[BlockedRoad]:
    roads = []
    for point in points or []:
        lat, lng = point.get("lat"), point.get("lng")
        if lat is None or lng is None:
            continue
        roads.append(BlockedRoad(
            id=f"hotspot-{point.get('zone_id') or point.get('name')}",
            name=point.get("name") or "Waterlogging hotspot",
            geometry={"type": "Point", "coordinates": [float(lng), float(lat)]},
            reason="active waterlogging hotspot",
            reported_by="risk zone",
            timestamp=datetime.now(timezone.utc).isoformat(),
        ))
    return roads


def _unique(names: List[str]) -> List[str]:
    seen = []
    for name in names:
        if name and name not in seen:
            seen.append(name)
    return seen


def _empty_record(zone_id, zone_name, status, message, catalog, fetched_at=None) -> Dict[str, Any]:
    return {
        "status": status,
        "routing_status": status if status != "road_network" else "road_network",
        "zone_id": zone_id,
        "zone_name": zone_name,
        "shelter_name": None,
        "shelter_lat": None,
        "shelter_lng": None,
        "destination_type": None,
        "distance_meters": None,
        "duration_seconds": None,
        "geometry": None,
        "why_this": message,
        "message": message,
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "source": source_name(),
        "fetched_at": fetched_at,
        "freshness": None,
        "blocked_road_conflicts": [],
        "hazards_avoided": [],
        "hazards_unavoidable": [],
        "shelter_source": (catalog or {}).get("source"),
        "shelter_fetched_at": (catalog or {}).get("last_updated"),
        "shelter_status": (catalog or {}).get("status"),
        "officer_note": "Suggested corridor only. Nothing is dispatched until an officer approves it.",
    }


async def _destination_catalog(start_lat: float, start_lng: float, catalog: Optional[Dict[str, Any]]):
    if catalog is not None:
        return catalog, False
    local = await get_evacuation_destinations(start_lat, start_lng)
    if local.get("data"):
        return local, False
    fallback = await get_real_shelters_and_stations()
    if fallback.get("data"):
        note = local.get("error") or "the local destination query returned no places"
        merged = dict(fallback)
        merged["fallback_note"] = note
        return merged, True
    return local, False


async def lookup_evacuation(
    start_lat: float,
    start_lng: float,
    zone_id: str,
    zone_name: str,
    hazard_points: Optional[List[Dict[str, Any]]] = None,
    catalog: Optional[Dict[str, Any]] = None,
    blocked_roads: Optional[List[BlockedRoad]] = None,
) -> Dict[str, Any]:
    """Road-network corridor, or an explicit unavailable result. Never a drawn straight line."""
    now_iso = datetime.now(timezone.utc).isoformat()
    facilities_res, used_fallback = await _destination_catalog(start_lat, start_lng, catalog)
    ranked = _rank_destinations(facilities_res.get("data") or [], start_lat, start_lng)
    if not ranked:
        logger.warning(NO_VERIFIED_DESTINATION)
        return {"route": None, "record": _empty_record(zone_id, zone_name, "no_destination", NO_VERIFIED_DESTINATION, facilities_res), "status": "no_destination", "message": NO_VERIFIED_DESTINATION}

    cache_note = ""
    if facilities_res.get("status") == "stale" and facilities_res.get("last_updated"):
        cache_note = f" Using the last successful OpenStreetMap shelter list from {facilities_res.get('last_updated')}."
    if used_fallback:
        cache_note += " The nearby shelter/school query did not return places, so the city facility list was used."

    if blocked_roads is None:
        blocked_roads = await fetch_blocked_roads()
    hazard_roads = _hazard_roads(hazard_points)
    buffer_m = settings.BLOCKED_ROAD_BUFFER_M
    hotspot_buffer = settings.HOTSPOT_ROUTE_BUFFER_M
    blocked_count = len(blocked_roads)
    # Each entry: distance, duration, shelter, route, road_hits, hot_hits, alternative_count
    crossing_options = []
    osrm_reached = False
    shelter_source = facilities_res.get("source")
    shelter_fetched_at = facilities_res.get("last_updated")

    def _decorate(why: str, route: Dict[str, Any], avoided: List[str], unavoidable: List[str], shelter: Dict[str, Any]) -> str:
        text = why
        kind = shelter.get("type")
        if kind:
            text += f" Destination type: {kind} (OpenStreetMap; officer must verify it is a suitable relief camp)."
        if avoided:
            text += " Hazards avoided: " + ", ".join(avoided) + "."
        hot_unavoidable = [name for name in unavoidable if name not in (route.get("_road_hits") or [])]
        if hot_unavoidable:
            text += " Unavoidable waterlogging hotspots on this line: " + ", ".join(hot_unavoidable) + "."
        if route.get("freshness") == "stale":
            text += f" OSRM geometry is a stale cache from {route.get('fetched_at')}."
        return text

    for _distance_km, shelter in ranked:
        routes = await _request_osrm_routes(start_lng, start_lat, shelter["lng"], shelter["lat"])
        if routes is None:
            continue
        osrm_reached = True
        if not routes:
            continue
        clean = []
        rejected = []
        for route in routes:
            road_hits = conflicting_road_names(route["geometry"], blocked_roads, buffer_m)
            hot_hits = conflicting_road_names(route["geometry"], hazard_roads, hotspot_buffer) if hazard_roads else []
            packed = (route["duration"], route["distance"], shelter, route, road_hits, hot_hits, len(routes))
            if road_hits or hot_hits:
                rejected.append(packed)
                crossing_options.append(packed)
            else:
                clean.append(packed)
        if clean:
            _duration, distance, chosen_shelter, chosen, _roads, _hots, alternative_count = min(clean, key=lambda item: (item[0], item[1]))
            avoided = _unique([name for item in rejected for name in item[4] + item[5]])
            name = chosen_shelter.get("name") or "Designated Emergency Shelter"
            why_this = (
                f"{alternative_count} alternatives checked, route avoids {blocked_count} officer-reported closures. "
                f"Route calculated via OSRM to '{name}' ({distance / 1000:.1f} km).{cache_note}"
            )
            if blocked_count:
                why_this += f" {CLOSURE_STATUS_NOTE}"
            why_this = _decorate(why_this, chosen, avoided, [], chosen_shelter)
            model = _route_model(
                zone_id, zone_name, chosen_shelter, chosen, why_this, [], now_iso,
                hazards_avoided=avoided, hazards_unavoidable=[],
                shelter_source=shelter_source, shelter_fetched_at=shelter_fetched_at,
            )
            record = model.model_dump(mode="json")
            record["status"] = "road_network"
            record["message"] = why_this
            record["shelter_status"] = facilities_res.get("status")
            record["destination_capacity"] = chosen_shelter.get("capacity")
            record["destination_capacity_note"] = (
                "OpenStreetMap capacity tag"
                if chosen_shelter.get("capacity")
                else "OpenStreetMap capacity tag is missing for this place"
            )
            record["officer_note"] = "Suggested corridor only. Nothing is dispatched until an officer approves it."
            return {"route": model, "record": record, "status": "road_network", "message": why_this}

    if crossing_options:
        # Packed as (duration, distance, ...). Prefer the shorter driving distance.
        duration, distance, shelter, route, road_hits, hot_hits, _count = min(
            crossing_options, key=lambda item: (item[1], item[0])
        )
        unavoidable = _unique(list(road_hits) + list(hot_hits))
        avoided = _unique([
            name
            for item in crossing_options
            if item[3] is not route
            for name in item[4] + item[5]
            if name not in unavoidable
        ])
        route["_road_hits"] = list(road_hits)
        name = shelter.get("name") or "Designated Emergency Shelter"
        listed = ", ".join(road_hits) if road_hits else ", ".join(unavoidable)
        why_this = (
            f"WARNING: this route crosses {listed}; verify on the ground. "
            f"Route calculated via OSRM to '{name}' ({distance / 1000:.1f} km).{cache_note}"
        )
        if road_hits:
            why_this += f" {CLOSURE_STATUS_NOTE}"
        why_this = _decorate(why_this, route, avoided, unavoidable, shelter)
        model = _route_model(
            zone_id, zone_name, shelter, route, why_this, list(road_hits), now_iso,
            hazards_avoided=avoided, hazards_unavoidable=unavoidable,
            shelter_source=shelter_source, shelter_fetched_at=shelter_fetched_at,
        )
        record = model.model_dump(mode="json")
        record["status"] = "road_network"
        record["message"] = why_this
        record["shelter_status"] = facilities_res.get("status")
        record["destination_capacity"] = shelter.get("capacity")
        record["destination_capacity_note"] = (
            "OpenStreetMap capacity tag"
            if shelter.get("capacity")
            else "OpenStreetMap capacity tag is missing for this place"
        )
        record["officer_note"] = "Suggested corridor only. Nothing is dispatched until an officer approves it."
        return {"route": model, "record": record, "status": "road_network", "message": why_this}

    if not osrm_reached:
        logger.warning("OSRM routing request failed. No corridor was invented.")
        message = ROUTING_UNAVAILABLE
    else:
        logger.warning("OSRM returned no driving route. No corridor was invented.")
        message = NO_ROUTE_FROM_ROUTER
    record = _empty_record(zone_id, zone_name, "unavailable", message, facilities_res)
    return {"route": None, "record": record, "status": "unavailable", "message": message}


async def find_evacuation_route(
    start_lat: float,
    start_lng: float,
    zone_id: str,
    zone_name: str,
    hazard_points: Optional[List[Dict[str, Any]]] = None,
) -> Optional[EvacuationRoute]:
    """Fastest OSRM corridor that stays clear of officer-reported closures and nearby hotspots.

    Up to three nearest suitable places are tried. If every alternative still crosses a
    closure or hotspot, the shortest real corridor is returned with an explicit warning.
    When the router is down, this returns None. It does not draw a straight line.
    """
    result = await lookup_evacuation(
        start_lat, start_lng, zone_id, zone_name, hazard_points=hazard_points,
    )
    return result.get("route")


def zone_lat_lng(zone) -> Optional[Tuple[float, float]]:
    geometry = getattr(zone, "polygon", None) or {}
    if not isinstance(geometry, dict):
        return None
    coords = geometry.get("coordinates") or []
    if geometry.get("type") == "Point" and len(coords) >= 2 and not isinstance(coords[0], (list, tuple)):
        return float(coords[1]), float(coords[0])
    return None


def _hotspot_hazards(zones) -> List[Dict[str, Any]]:
    points = []
    for zone in zones:
        level = getattr(zone, "risk_level", None)
        explanation = getattr(zone, "explanation", None)
        historical = bool(getattr(explanation, "historical_flood_prone", False)) if explanation else False
        if (level or 0) < 3 and not historical:
            continue
        point = zone_lat_lng(zone)
        if not point:
            continue
        points.append({
            "zone_id": zone.id,
            "name": zone.name or zone.id,
            "lat": point[0],
            "lng": point[1],
        })
    return points


async def plan_hotspot_evacuations(zones, facilities_res=None, blocked_roads=None) -> List[Dict[str, Any]]:
    """Road-network corridors for the highest-risk hotspots. Missing routes stay missing."""
    ranked = []
    for zone in zones or []:
        if getattr(zone, "risk_level", None) is None:
            continue
        if zone_lat_lng(zone) is None:
            continue
        ranked.append(zone)
    ranked.sort(key=lambda zone: zone.risk_level or 0, reverse=True)
    chosen = ranked[: settings.PREPARE_ROUTE_LIMIT]
    if not chosen:
        return [_empty_record(
            "",
            "",
            "unavailable",
            "No scored hotspot with coordinates was available, so no evacuation route was calculated.",
            facilities_res,
        )]
    hazards = _hotspot_hazards(zones)
    if blocked_roads is None:
        blocked_roads = await fetch_blocked_roads()

    async def one(zone):
        point = zone_lat_lng(zone)
        others = [item for item in hazards if item.get("zone_id") != zone.id]
        try:
            result = await lookup_evacuation(
                point[0], point[1], zone.id, zone.name or zone.id,
                hazard_points=others, blocked_roads=blocked_roads,
            )
            return result["record"]
        except Exception as exc:
            logger.warning("Evacuation lookup failed for %s: %s", zone.id, exc)
            return _empty_record(
                zone.id,
                zone.name or zone.id,
                "unavailable",
                f"Evacuation routing failed before a route could be calculated ({type(exc).__name__}). No route was invented.",
                facilities_res,
            )

    return list(await asyncio.gather(*(one(zone) for zone in chosen)))


async def driving_leg(start_lat: float, start_lng: float, dest_lat: float, dest_lng: float) -> Optional[Dict[str, Any]]:
    """One road-network leg for a unit ETA. None when the router does not answer."""
    routes = await _request_osrm_routes(start_lng, start_lat, dest_lng, dest_lat)
    if not routes:
        return None
    best = min(routes, key=lambda item: (item.get("duration") or 0, item.get("distance") or 0))
    distance = float(best.get("distance") or 0)
    duration = float(best.get("duration") or 0)
    if distance <= 0:
        return None
    freshness = best.get("freshness") or "live"
    basis = "OSRM road network" if freshness != "stale" else "OSRM road network (stale cache)"
    return {
        "distance_km": round(distance / 1000, 2),
        "eta_minutes": round(duration / 60, 1),
        "fetched_at": best.get("fetched_at"),
        "freshness": freshness,
        "basis": basis,
        "source": source_name(),
    }


async def snap_to_nearest_road(lat: float, lng: float) -> Dict[str, Any]:
    """Snap a coordinate (lat, lng) to the nearest drivable road using OSRM nearest service.
    If the point is off-road, moves it to the nearest valid road geometry.
    """
    nearest_base = settings.OSRM_ROUTE_URL.replace("/route/v1/driving", "/nearest/v1/driving")
    url = f"{nearest_base}/{lng},{lat}?number=1"
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                data = resp.json()
                waypoints = data.get("waypoints") or []
                if waypoints and len(waypoints) > 0:
                    wp = waypoints[0]
                    loc = wp.get("location") or [lng, lat]
                    dist_m = float(wp.get("distance", 0.0))
                    road_name = wp.get("name") or ""
                    return {
                        "snapped": True,
                        "original_lat": lat,
                        "original_lng": lng,
                        "lat": loc[1],
                        "lng": loc[0],
                        "distance_m": round(dist_m, 1),
                        "road_name": road_name,
                    }
    except Exception as exc:
        logger.warning("OSRM nearest road snapping error: %s", exc)

    return {
        "snapped": False,
        "original_lat": lat,
        "original_lng": lng,
        "lat": lat,
        "lng": lng,
        "distance_m": 0.0,
        "road_name": "",
    }


async def compute_patrol_route(waypoints: List[Dict[str, float]]) -> Optional[Dict[str, Any]]:
    """Compute driving route connecting multiple patrol waypoints via OSRM."""
    if len(waypoints) < 2:
        return None

    coords_str = ";".join(f"{wp['lng']},{wp['lat']}" for wp in waypoints)
    url = f"{settings.OSRM_ROUTE_URL}/{coords_str}?overview=full&geometries=geojson"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                data = resp.json()
                routes = data.get("routes") or []
                if routes:
                    r = routes[0]
                    return {
                        "distance_meters": round(float(r.get("distance", 0)), 1),
                        "duration_seconds": round(float(r.get("duration", 0)), 1),
                        "geometry": r.get("geometry"),
                        "waypoints": data.get("waypoints", []),
                    }
    except Exception as exc:
        logger.warning("OSRM patrol route computation failed: %s", exc)
    return None

