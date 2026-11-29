import asyncio
from typing import List, Optional, Tuple
from backend.models import Unit, RiskZone, PrepositionSuggestion
from backend.services.routing import ROAD_ETA_LIMIT, driving_leg, haversine_distance_km, zone_lat_lng

def _zone_point(zone: RiskZone) -> Optional[Tuple[float, float]]:
    point = zone_lat_lng(zone)
    if point:
        return point
    geometry = zone.polygon or {}
    coords = geometry.get("coordinates") or []
    ring = coords[0] if coords and isinstance(coords[0], list) else []
    if not ring:
        return None
    avg_lng = sum(point[0] for point in ring) / len(ring)
    avg_lat = sum(point[1] for point in ring) / len(ring)
    return avg_lat, avg_lng


async def generate_prepositioning_suggestions(
    units: List[Unit],
    risk_zones: List[RiskZone]
) -> List[PrepositionSuggestion]:
    """Generates human-in-the-loop prepositioning suggestions matching real registered units
    to priority risk zones based on proximity, unit capability, and risk severity.
    """
    suggestions: List[PrepositionSuggestion] = []
    
    # Filter available units
    available_units = [u for u in units if u.status == "available"]
    scored_zones = [zone for zone in risk_zones if zone.risk_level is not None]
    if not available_units or not scored_zones:
        return []

    # Sort risk zones descending by risk level
    high_risk_zones = sorted(scored_zones, key=lambda z: z.risk_level, reverse=True)

    assigned_unit_ids = set()

    pending = []
    for zone in high_risk_zones:
        point = _zone_point(zone)
        if not point:
            continue
        avg_lat, avg_lng = point

        # Match best available unit
        best_unit = None
        best_score = float("-inf")
        best_dist = float("inf")

        for unit in available_units:
            if unit.id in assigned_unit_ids:
                continue

            dist_km = haversine_distance_km(unit.lat, unit.lng, avg_lat, avg_lng)
            
            # Unit capability scoring
            suitability = 1.0
            if zone.risk_level >= 3:
                if unit.kind == "rescue_boat":
                    suitability = 3.0  # Boat heavily favored for severe inundation zones
                elif unit.kind == "patrol":
                    suitability = 2.0
            else:
                if unit.kind == "patrol":
                    suitability = 2.5
                elif unit.kind == "rescue_boat":
                    suitability = 1.0

            # Proximity factor (closer is better)
            score = (suitability * 10) - (dist_km * 1.5)
            if score > best_score:
                best_score = score
                best_unit = unit
                best_dist = dist_km

        if best_unit:
            assigned_unit_ids.add(best_unit.id)
            pending.append((zone, best_unit, avg_lat, avg_lng, best_dist))

    legs = []
    for index, (zone, best_unit, avg_lat, avg_lng, best_dist) in enumerate(pending):
        if index < ROAD_ETA_LIMIT:
            legs.append(driving_leg(best_unit.lat, best_unit.lng, avg_lat, avg_lng))
        else:
            legs.append(asyncio.sleep(0, result=None))
    driven = await asyncio.gather(*legs) if legs else []

    for index, (zone, best_unit, avg_lat, avg_lng, straight_km) in enumerate(pending):
        leg = driven[index] if index < len(driven) else None
        if leg:
            distance_km = leg["distance_km"]
            eta_mins = leg["eta_minutes"]
            basis = leg["basis"]
            fetched_at = leg.get("fetched_at")
        else:
            distance_km = round(straight_km, 2)
            eta_mins = round((straight_km / 30.0) * 60, 1)
            basis = "straight-line estimate"
            fetched_at = None
            if index >= ROAD_ETA_LIMIT:
                basis = "straight-line estimate"
        cap_note = ""
        if leg is None and index >= ROAD_ETA_LIMIT:
            cap_note = " Road-network ETA was not requested for this lower-priority match, to limit calls to the public OSRM demo."
        elif leg is None:
            cap_note = " Road-network ETA was unavailable, so this is a straight-line estimate."
        reasons = [
            f"Risk Level {zone.risk_level} area requiring {best_unit.kind.replace('_', ' ')} asset",
            f"Closest available unit ({distance_km:.1f} km from {best_unit.station})",
            f"Estimated ETA: ~{eta_mins} mins ({basis})",
        ]
        if best_unit.kind == "rescue_boat":
            reasons.append("Equipped for waterborne extraction at a historically mapped waterlogging hotspot")
        suggestions.append(
            PrepositionSuggestion(
                id=f"prep-{best_unit.id}-{zone.id}",
                unit_id=best_unit.id,
                unit_kind=best_unit.kind,
                current_lat=best_unit.lat,
                current_lng=best_unit.lng,
                station=best_unit.station,
                target_zone_id=zone.id,
                target_zone_name=zone.name,
                target_lat=round(avg_lat, 5),
                target_lng=round(avg_lng, 5),
                risk_level=zone.risk_level,
                distance_km=distance_km,
                eta_minutes=eta_mins,
                eta_basis=basis,
                eta_fetched_at=fetched_at,
                why_this="; ".join(reasons) + cap_note,
                status="recommended",
            )
        )

    return suggestions

