"""Prepare evacuation routes come from OSRM. A failed router does not invent a line."""
import asyncio
import json

import aiosqlite
import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agents.schemas import PrepareAgentOutput, ReadinessAction, ZonePreparationNote
from backend.agents.workflow import run_prepare_agent
from backend.cache import global_cache
from backend.main import app
from backend.models import BlockedRoad, RiskZone, Unit
from backend.services.prepositioning import generate_prepositioning_suggestions
from backend.services.routing import lookup_evacuation

client = TestClient(app)

START = (17.39, 78.47)
NEAR = {"name": "Near Shelter", "type": "shelter", "lat": 17.40, "lng": 78.48}
DIRECT = {"type": "LineString", "coordinates": [[78.47, 17.39], [78.48, 17.40]]}
CLEAR = {
    "type": "LineString",
    "coordinates": [[78.47, 17.39], [78.47, 17.38], [78.49, 17.38], [78.49, 17.41], [78.48, 17.41], [78.48, 17.40]],
}
CLOSURE = {"type": "LineString", "coordinates": [[78.47, 17.40], [78.48, 17.39]]}
CATALOG = {
    "source": "OpenStreetMap Overpass API",
    "status": "live",
    "last_updated": "2026-11-29T08:00:00+00:00",
    "data": [NEAR],
    "error": None,
}


def _closure():
    return BlockedRoad(
        id="block-test",
        name="Tank Bund",
        geometry=CLOSURE,
        reason="water over the carriageway",
        reported_by="Control Room",
        timestamp="2026-11-29T08:00:00+00:00",
    )


class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _client_factory(calls, status_code, payload, error=None):
    class _Client:
        def __init__(self, *args, **kwargs):
            self.timeout = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            calls.append(url)
            if error:
                raise error
            return _Response(status_code, payload)

    return _Client


def _osrm_body(*routes):
    return {"routes": [{"distance": distance, "duration": duration, "geometry": geometry} for distance, duration, geometry in routes]}


def test_http_success_returns_a_driving_line(monkeypatch):
    global_cache.clear()
    calls = []
    monkeypatch.setattr(
        "backend.services.routing.httpx.AsyncClient",
        _client_factory(calls, 200, _osrm_body((4200, 510, CLEAR))),
    )

    async def run():
        return await lookup_evacuation(*START, "zone-1", "Nampally", catalog=CATALOG, blocked_roads=[])

    result = asyncio.run(run())
    assert result["status"] == "road_network"
    route = result["route"]
    assert route.geometry["type"] == "LineString"
    assert route.distance_meters == 4200
    assert route.duration_seconds == 510
    assert route.source.startswith("OSRM (")
    assert route.fetched_at
    assert route.freshness == "live"
    assert route.shelter_name == "Near Shelter"
    assert "straight" not in route.why_this.lower()
    assert calls and "router.project-osrm.org" in calls[0] or "geometries=geojson" in calls[0]

    async def again():
        return await lookup_evacuation(*START, "zone-1", "Nampally", catalog=CATALOG, blocked_roads=[])

    cached = asyncio.run(again())
    assert cached["route"].freshness == "cached"
    assert len(calls) == 1


def test_http_blocked_alternative_is_rejected(monkeypatch):
    global_cache.clear()
    calls = []
    monkeypatch.setattr(
        "backend.services.routing.httpx.AsyncClient",
        _client_factory(calls, 200, _osrm_body((1500, 100, DIRECT), (8000, 400, CLEAR))),
    )

    async def run():
        return await lookup_evacuation(*START, "zone-1", "Nampally", catalog=CATALOG, blocked_roads=[_closure()])

    route = asyncio.run(run())["route"]
    assert route.duration_seconds == 400
    assert route.blocked_road_conflicts == []
    assert "Tank Bund" in route.hazards_avoided
    assert route.geometry == CLEAR
    assert calls


def test_http_failure_does_not_invent_a_line(monkeypatch):
    global_cache.clear()
    calls = []
    monkeypatch.setattr(
        "backend.services.routing.httpx.AsyncClient",
        _client_factory(calls, 503, {}, error=httpx.TimeoutException("timed out")),
    )

    async def run():
        return await lookup_evacuation(*START, "zone-1", "Nampally", catalog=CATALOG, blocked_roads=[])

    result = asyncio.run(run())
    assert result["status"] == "unavailable"
    assert result["route"] is None
    record = result["record"]
    assert record["geometry"] is None
    assert record["distance_meters"] is None
    assert "No route was invented" in record["message"]
    assert calls


def test_hotspot_on_the_direct_line_is_avoided(monkeypatch):
    global_cache.clear()

    async def osrm(start_lng, start_lat, dest_lng, dest_lat):
        return [
            {"distance": 1500, "duration": 90, "geometry": DIRECT, "fetched_at": "2026-11-29T08:00:00+00:00", "freshness": "live"},
            {"distance": 8000, "duration": 400, "geometry": CLEAR, "fetched_at": "2026-11-29T08:00:00+00:00", "freshness": "live"},
        ]

    monkeypatch.setattr("backend.services.routing._request_osrm_routes", osrm)
    hotspot = {"zone_id": "other", "name": "Afzal Gunj underpass", "lat": 17.395, "lng": 78.475}

    async def run():
        return await lookup_evacuation(
            *START, "zone-1", "Nampally",
            hazard_points=[hotspot], catalog=CATALOG, blocked_roads=[],
        )

    route = asyncio.run(run())["route"]
    assert route.geometry == CLEAR
    assert route.blocked_road_conflicts == []
    assert "Afzal Gunj underpass" in route.hazards_avoided
    assert route.hazards_unavoidable == []


def test_route_endpoint_reports_router_failure(monkeypatch, officer_headers):
    async def down(**kwargs):
        return {
            "status": "unavailable",
            "message": "Road-network routing is unavailable. No route was invented.",
            "route": None,
        }

    monkeypatch.setattr("backend.routers.routes.lookup_evacuation", down)
    response = client.post("/api/evacuation-route", headers=officer_headers, json={
        "zone_id": "zone-1",
        "zone_name": "Nampally",
        "lat": 17.39,
        "lng": 78.47,
    })
    assert response.status_code == 503
    assert "No route was invented" in response.json()["detail"]


def test_preposition_uses_road_eta_and_labels_the_fallback(monkeypatch):
    calls = {"n": 0}

    async def osrm(start_lng, start_lat, dest_lng, dest_lat):
        calls["n"] += 1
        if calls["n"] == 1:
            return [{
                "distance": 5000,
                "duration": 600,
                "geometry": CLEAR,
                "fetched_at": "2026-11-29T09:00:00+00:00",
                "freshness": "live",
            }]
        return None

    monkeypatch.setattr("backend.services.routing._request_osrm_routes", osrm)
    unit = Unit(
        id="unit-1", kind="patrol", lat=17.39, lng=78.47, capacity=2,
        status="available", station="Abids", position_updated_at="2026-11-29T00:00:00+00:00",
    )
    zone = RiskZone(
        id="z1", name="Nampally", risk_level=4,
        polygon={"type": "Point", "coordinates": [78.48, 17.40]},
        derived_from=["test"], computed_at="2026-11-29T00:00:00+00:00",
    )
    suggestions = asyncio.run(generate_prepositioning_suggestions([unit], [zone]))
    assert suggestions[0].eta_basis == "OSRM road network"
    assert suggestions[0].distance_km == 5.0
    assert suggestions[0].eta_minutes == 10.0
    assert "straight-line estimate" not in suggestions[0].why_this

    async def offline(*_args, **_kwargs):
        return None

    monkeypatch.setattr("backend.services.routing._request_osrm_routes", offline)
    fallback = asyncio.run(generate_prepositioning_suggestions([unit], [zone]))
    assert fallback[0].eta_basis == "straight-line estimate"
    assert "straight-line estimate" in fallback[0].why_this


def test_prepare_returns_routes_without_storing_a_calendar(monkeypatch, tmp_path):
    """Prepare keeps the OSRM route on the result and does not write a calendar."""
    db_path = str(tmp_path / "prepare.db")
    monkeypatch.setattr("backend.db.DB_PATH", db_path)
    monkeypatch.setattr("backend.agents.workflow.DB_PATH", db_path)
    from backend.db import init_db
    asyncio.run(init_db())

    zone = RiskZone(
        id="htp-test", name="Test Nala", risk_level=4,
        polygon={"type": "Point", "coordinates": [78.48, 17.38]},
        derived_from=["test"], computed_at="2026-11-29T00:00:00+00:00",
    )
    captured = {}

    async def history(*_args, **_kwargs):
        return [zone], {}, {"events": [], "window_start": "2026-11-23", "window_end": "2026-11-29"}

    async def empty_list(*_args, **_kwargs):
        return []

    async def shelters(*_args, **_kwargs):
        return {"source": "OpenStreetMap Overpass API", "status": "live", "last_updated": "2026-11-29T08:00:00+00:00", "data": [], "error": None}

    async def plan(*_args, **_kwargs):
        return [{
            "status": "road_network",
            "zone_id": "htp-test",
            "zone_name": "Test Nala",
            "shelter_name": "Community Hall",
            "distance_meters": 2400.0,
            "duration_seconds": 420.0,
            "source": "OSRM (https://router.project-osrm.org/route/v1/driving)",
            "fetched_at": "2026-11-29T12:00:00+00:00",
            "geometry": {"type": "LineString", "coordinates": [[78.48, 17.38], [78.49, 17.39]]},
            "hazards_avoided": ["Tank Bund"],
            "hazards_unavoidable": [],
            "message": "Road network route to Community Hall",
        }]

    async def forecasts(*_args, **_kwargs):
        return {"rainfall": {"available": False}}

    async def gemini(system_instruction, context, schema):
        captured["system"] = system_instruction
        captured["context"] = context
        return PrepareAgentOutput(
            summary="Stage for Test Nala.",
            zone_notes=[ZonePreparationNote(zone_id="htp-test", note="Check the nala bank.", officer_check="Walk the bank.")],
            readiness_actions=[ReadinessAction(action="Confirm the corridor", reason="OSRM line supplied", zone_id="htp-test", officer_check="Open the map.")],
            readiness_gaps=["No unit is registered."],
        )

    monkeypatch.setattr("backend.agents.workflow._weather_and_history", history)
    monkeypatch.setattr("backend.agents.workflow.fetch_units", empty_list)
    monkeypatch.setattr("backend.agents.workflow.fetch_blocked_roads", empty_list)
    monkeypatch.setattr("backend.agents.workflow.get_real_shelters_and_stations", shelters)
    monkeypatch.setattr("backend.agents.workflow.plan_hotspot_evacuations", plan)
    monkeypatch.setattr("backend.agents.workflow._forecasts_for_agent", forecasts)
    monkeypatch.setattr("backend.agents.workflow.generate_structured", gemini)

    result = asyncio.run(run_prepare_agent())
    assert "operations_calendar" not in result
    assert result["prepare"]["summary"] == "Stage for Test Nala."
    assert result["prepare"]["zone_notes"][0]["note"] == "Check the nala bank."
    assert result["prepare"]["readiness_actions"][0]["action"] == "Confirm the corridor"
    assert result["prepare"]["readiness_gaps"] == ["No unit is registered."]
    payload = json.loads(captured["context"])
    assert "operations_calendar_validity_window" not in payload
    assert payload["evacuation_routes"][0]["shelter_name"] == "Community Hall"
    assert payload["evacuation_routes"][0]["hazards_avoided"] == ["Tank Bund"]
    assert "geometry" not in payload["evacuation_routes"][0]
    assert "do not fill in a route" in captured["system"].lower() or "Do not invent" in captured["system"]
    assert result["evacuation_routes"][0]["geometry"]["type"] == "LineString"

    async def calendar_rows():
        async with aiosqlite.connect(db_path) as db:
            async with db.execute("SELECT COUNT(*) FROM operations_calendar") as cursor:
                row = await cursor.fetchone()
                return row[0]

    assert asyncio.run(calendar_rows()) == 0
