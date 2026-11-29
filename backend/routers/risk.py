from fastapi import APIRouter, HTTPException
from typing import List
from backend.models import RiskGridResponse, RiskZone
from backend.services.feed_ingest import get_risk_zones_for_request
from backend.services.grid import compute_risk_grid

router = APIRouter(prefix="/api", tags=["Risk Analysis"])

@router.get("/risk-zones", response_model=List[RiskZone])
async def get_risk_zones():
    """HTP GHMC waterlogging points by division (live page, Major/Minor tagged). cell_type is hotspot.

    A snapshot saved on a previous run is returned immediately and marked stale.
    """
    try:
        zones = await get_risk_zones_for_request()
        return zones
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to compute risk zones: {str(e)}")


@router.get("/risk-grid", response_model=RiskGridResponse)
async def get_risk_grid():
    """GHMC monitoring grid. Failed weather stays null and is marked data unavailable."""
    try:
        return await compute_risk_grid()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to compute the city risk grid: {str(e)}")

