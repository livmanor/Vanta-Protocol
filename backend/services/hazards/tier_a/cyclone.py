"""Cyclone track points from the NOAA IBTrACS ACTIVE list.

Only systems in that feed are drawn. The bundled historical JSON is not a
live source. A failed fetch draws nothing.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from backend.data_sources.ibtracs_active import ACTIVE_URL, SOURCE_NAME, load_active_snapshot
from backend.models import (
    ContributingFactor,
    DataFreshness,
    HazardItem,
    HazardModuleStatus,
    RecommendedAction,
)
from backend.services.forecast_request import haversine_km
from backend.services.hazards.base import BaseHazardModule
from backend.config import settings

logger = logging.getLogger("vanta.hazards.cyclone")


class CycloneHazardModule(BaseHazardModule):
    @property
    def hazard_id(self) -> str:
        return "cyclone"

    @property
    def name(self) -> str:
        return "Cyclone Track & Wind Exposure"

    @property
    def tier(self) -> str:
        return "A"

    @property
    def data_source(self) -> str:
        return SOURCE_NAME

    async def get_status(self) -> HazardModuleStatus:
        snapshot = await load_active_snapshot()
        count = len(snapshot.get("systems") or [])
        if snapshot.get("status") == "failed":
            message = "IBTrACS ACTIVE feed is unreachable. No track is shown."
        elif count == 0:
            message = "IBTrACS ACTIVE has no North Indian Ocean system. No track is shown."
        else:
            message = f"{count} North Indian Ocean system(s) in the IBTrACS ACTIVE file."
        return HazardModuleStatus(
            hazard_id=self.hazard_id,
            name=self.name,
            tier=self.tier,
            status="implemented",
            data_source=self.data_source,
            message=message,
            last_updated=snapshot.get("fetched_at") or datetime.now(timezone.utc).isoformat(),
            items_count=count,
        )

    async def assess(self, bbox: Optional[Dict[str, float]] = None) -> List[HazardItem]:
        snapshot = await load_active_snapshot()
        if snapshot.get("status") == "failed":
            logger.warning("Cyclone map layer withheld: %s", snapshot.get("error"))
            return []

        min_lat = bbox.get("min_lat", settings.INDIA_BBOX_MIN_LAT) if bbox else settings.INDIA_BBOX_MIN_LAT
        max_lat = bbox.get("max_lat", settings.INDIA_BBOX_MAX_LAT) if bbox else settings.INDIA_BBOX_MAX_LAT
        min_lon = bbox.get("min_lon", settings.INDIA_BBOX_MIN_LON) if bbox else settings.INDIA_BBOX_MIN_LON
        max_lon = bbox.get("max_lon", settings.INDIA_BBOX_MAX_LON) if bbox else settings.INDIA_BBOX_MAX_LON
        now_iso = snapshot.get("fetched_at") or datetime.now(timezone.utc).isoformat()
        results: List[HazardItem] = []

        for system in snapshot.get("systems") or []:
            track = [fix for fix in system.get("track") or [] if fix.get("lat") is not None and fix.get("lon") is not None]
            if not track and system.get("lat") is not None and system.get("lon") is not None:
                track = [system]
            if not track:
                continue
            last = track[-1]
            last_lat, last_lon = float(last["lat"]), float(last["lon"])
            in_box = any(min_lat <= float(fix["lat"]) <= max_lat and min_lon <= float(fix["lon"]) <= max_lon for fix in track)
            if not in_box:
                continue
            distance = round(haversine_km(settings.DEFAULT_LAT, settings.DEFAULT_LNG, last_lat, last_lon), 1)
            name = system.get("name") or "UNNAMED"
            sid = system.get("sid") or "unknown"
            wind = system.get("wind_kt")
            pressure = system.get("pres_hpa")
            factors = [
                ContributingFactor(
                    name="latest_wind",
                    value=None if wind is None else float(wind),
                    unit="kt" if wind is not None else None,
                    note=system.get("wind_source") or "wind not in the ACTIVE row",
                ),
            ]
            if pressure is not None:
                factors.append(ContributingFactor(name="central_pressure", value=float(pressure), unit="hPa"))
            factors.append(ContributingFactor(name="distance_from_hyderabad_reference", value=distance, unit="km"))
            wind_text = f"{wind} kt ({system.get('wind_source')})" if wind is not None else "wind not reported"
            pressure_text = f"{pressure} hPa" if pressure is not None else "pressure not reported"
            freshness = DataFreshness(
                source=SOURCE_NAME,
                status=snapshot.get("status") or "failed",
                fetched_at=now_iso,
            )
            warning = (
                "Observed IBTrACS ACTIVE fix. Wind exposure is separate from urban flood scores. "
                "The file covers storms from the last 7 days and is updated about three times a week."
            )
            coords = [[float(fix["lon"]), float(fix["lat"])] for fix in track]
            results.append(HazardItem(
                id=f"cyclone-track-{sid}",
                hazard_id="cyclone",
                name=f"{name} track",
                geometry={"type": "LineString", "coordinates": coords},
                is_observed=True,
                severity_level=None,
                severity_label=wind_text,
                event_time=str(last.get("time") or now_iso),
                forecast_window_h=0,
                method="observed",
                model_version="IBTrACS-v04r01-ACTIVE",
                probability=None,
                contributing_factors=factors,
                data_freshness=[freshness],
                sources=["NOAA National Centers for Environmental Information (NCEI) IBTrACS ACTIVE"],
                warnings=[warning],
                summary=(
                    f"{name} latest fix {last_lat:.2f}N, {last_lon:.2f}E at {last.get('time')}. "
                    f"{wind_text}; {pressure_text}. {distance} km from the Hyderabad reference point."
                ),
                recommended_actions=[RecommendedAction(
                    id=f"act-cyc-verify-{sid}",
                    hazard_id="cyclone",
                    action_type="coastal_coordination",
                    description=f"Verify the IMD RSMC New Delhi bulletin for {name} before treating this fix as current.",
                    priority="medium",
                    status="suggested",
                    suggested_at=now_iso,
                )],
            ))
            results.append(HazardItem(
                id=f"cyclone-eye-{sid}",
                hazard_id="cyclone",
                name=f"{name} latest fix",
                geometry={"type": "Point", "coordinates": [last_lon, last_lat]},
                is_observed=True,
                severity_level=None,
                severity_label=wind_text,
                event_time=str(last.get("time") or now_iso),
                forecast_window_h=0,
                method="observed",
                model_version="IBTrACS-v04r01-ACTIVE",
                probability=None,
                contributing_factors=factors,
                data_freshness=[freshness],
                sources=[ACTIVE_URL],
                warnings=["Latest observed fix from IBTrACS ACTIVE. Not a forecast position. Wind exposure is separate from urban flood scores."],
                summary=f"Latest fix of {name} at {last_lat:.2f}N, {last_lon:.2f}E.",
                recommended_actions=[],
            ))
        return results
