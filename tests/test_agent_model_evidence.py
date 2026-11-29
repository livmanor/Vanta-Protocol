"""Predict cites the trained-model services. A failed model adds no stand-in number."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.agents.model_evidence import collect_model_forecasts
from backend.agents.schemas import (
    OperationsCalendar,
    PredictAgentOutput,
    PrepareAgentOutput,
    RespondAgentOutput,
    SmsDraft,
)
from backend.agents.workflow import PredictAgent, PrepareAgent, RespondAgent, run_predict_agent
from backend.models import RiskZone

NOW = datetime(2026, 11, 29, 6, 0, tzinfo=timezone.utc)
RAIN_MM = 4.25
HEAVY_P = 0.0081
HEAT_P = 0.041
CYCLONE_P = 0.187


def _zone() -> RiskZone:
    return RiskZone(
        id="htp-test",
        name="Test Nala",
        polygon={"type": "Point", "coordinates": [78.48, 17.38]},
        derived_from=["test"],
        computed_at="2026-11-29T00:00:00+00:00",
    )


def _impacts() -> dict:
    return {
        "window_start": "2026-11-23",
        "window_end": "2026-11-29",
        "window_basis": "default_recent_history",
        "events": [],
    }


def _evidence() -> dict:
    return {
        "source": "test",
        "rainfall": {
            "id": "rainfall",
            "name": "Next-day rainfall forecaster",
            "available": True,
            "method": "ml",
            "for_date": "2026-11-29",
            "headline": "2026-11-29: 4.25 mm next-day rain, probability of ≥ 15.6 mm is 0.0711.",
            "alert": None,
            "threshold": None,
            "confidence": "reported",
            "version": "pre_2024_evaluated_model",
            "values": {"rain_next_mm": RAIN_MM, "p_heavy": 0.0711, "heavy_mm_threshold": 15.6},
            "test_metrics": {"roc_auc": 0.845, "pr_auc": 0.2033, "precision_at_0_20": 0.270},
            "limitation": "Predicts next-day rainfall at the Hyderabad grid cell, not flooding.",
            "unavailable_reason": None,
        },
        "heavy_rain": {
            "id": "heavy_rain",
            "name": "Heavy-rain hazard",
            "available": True,
            "method": "ml",
            "for_date": "2026-11-29",
            "headline": f"2026-11-29: heavy-rain probability {HEAVY_P} against alert threshold 0.0944. Alert is False.",
            "alert": False,
            "threshold": 0.0944,
            "confidence": "reported",
            "version": "rf_leaf5",
            "values": {"p_event": HEAVY_P},
            "test_metrics": {"roc_auc": 0.8768, "pr_auc": 0.2262, "precision": 0.1613},
            "limitation": "Not a flood forecast.",
            "unavailable_reason": None,
        },
        "heatwave": {
            "id": "heatwave",
            "name": "Heat-stress hazard",
            "available": True,
            "method": "ml",
            "for_date": "2026-11-29",
            "headline": f"2026-11-29: ERA5 heat-stress probability {HEAT_P}. This is not an IMD heat-wave warning.",
            "alert": False,
            "threshold": 0.06,
            "confidence": "limited",
            "version": "hgb_depth5",
            "values": {"p_event": HEAT_P},
            "test_metrics": {"roc_auc": 0.963, "pr_auc": 0.36, "precision": 0.1765},
            "limitation": "ERA5 heat-stress day, not an IMD heat-wave declaration.",
            "unavailable_reason": None,
        },
        "cyclone": {
            "id": "cyclone",
            "name": "Cyclone intensification",
            "available": False,
            "scored": False,
            "method": None,
            "for_date": None,
            "headline": None,
            "alert": None,
            "threshold": None,
            "confidence": None,
            "version": None,
            "values": {},
            "test_metrics": {},
            "limitation": "Track-only 24-hour intensification model. A position was not invented.",
            "unavailable_reason": "No active cyclone fix in the last 48 hours with a real latitude and longitude. A position was not invented.",
            "observed_fix": None,
        },
    }


def _unavailable() -> dict:
    reason = "Model output is unavailable."
    card = {
        "available": False,
        "method": None,
        "for_date": None,
        "headline": None,
        "alert": None,
        "threshold": None,
        "confidence": None,
        "version": None,
        "values": {},
        "test_metrics": {},
        "unavailable_reason": reason,
    }
    return {
        "source": "test",
        "rainfall": {**card, "id": "rainfall", "name": "Next-day rainfall forecaster", "limitation": "not flooding"},
        "heavy_rain": {**card, "id": "heavy_rain", "name": "Heavy-rain hazard", "limitation": "not a flood"},
        "heatwave": {**card, "id": "heatwave", "name": "Heat-stress hazard", "limitation": "not an IMD declaration"},
        "cyclone": {
            **card,
            "id": "cyclone",
            "name": "Cyclone intensification",
            "scored": False,
            "observed_fix": None,
            "limitation": "position not invented",
            "unavailable_reason": "No active cyclone fix in the last 48 hours with a real latitude and longitude.",
        },
    }


def _assert_card_has_no_numbers(card: dict) -> None:
    assert card["available"] is False
    assert card["values"] == {}
    assert card["test_metrics"] == {}
    assert card["headline"] is None
    dumped = json.dumps({"values": card["values"], "test_metrics": card["test_metrics"], "headline": card["headline"]})
    assert "88.8" not in dumped
    assert "4.25" not in dumped


@pytest.fixture
def zone():
    return _zone()


def test_predict_schema_does_not_ask_the_llm_for_model_numbers():
    schema = PredictAgentOutput.model_json_schema()
    assert "model_forecasts" not in schema.get("properties", {})
    assert "rain_next_mm" not in json.dumps(schema)


@pytest.mark.asyncio
async def test_predict_prompt_and_response_carry_model_outputs(monkeypatch, zone):
    evidence = _evidence()
    captured = {}

    async def fake_groq(system_instruction, context, schema):
        captured["system"] = system_instruction
        captured["context"] = context
        captured["schema"] = schema
        return PredictAgentOutput(
            summary=(
                "The rainfall model gives 4.25 mm for 2026-11-29. "
                "Heavy-rain probability is 0.0081 and the alert threshold 0.0944 is not crossed. "
                "Heat-stress probability is 0.041 with limited confidence. "
                "Cyclone model output is unavailable: no active fix with a real position."
            ),
            zone_assessments=[],
            focus_zones=[],
            data_gaps=[],
        )

    async def fake_history(*_args, **_kwargs):
        return [zone], {}, _impacts()

    async def fake_emerging():
        return [], {}

    monkeypatch.setattr("backend.agents.groq.is_configured", lambda: True)
    monkeypatch.setattr("backend.agents.workflow.generate_groq_structured", fake_groq)
    monkeypatch.setattr("backend.agents.workflow._weather_and_history", fake_history)
    monkeypatch.setattr("backend.agents.workflow.emerging_hotspot_zones", fake_emerging)

    result = await run_predict_agent("en", model_forecasts=evidence)

    assert "4.25" in captured["context"]
    assert "0.0081" in captured["context"]
    assert "0.041" in captured["context"]
    assert "trained_model_forecasts" in captured["context"]
    assert "A position was not invented" in captured["context"]
    assert "Cite only numbers" in captured["system"]
    assert "do not invent" in captured["system"].lower()
    assert result["model_forecasts"]["rainfall"]["values"]["rain_next_mm"] == RAIN_MM
    assert result["model_forecasts"]["heavy_rain"]["values"]["p_event"] == HEAVY_P
    assert result["model_forecasts"]["heatwave"]["confidence"] == "limited"
    assert result["model_forecasts"]["cyclone"]["available"] is False
    assert result["model_forecasts"]["cyclone"]["values"] == {}
    assert result["predict"]["summary"].startswith("The rainfall model gives 4.25 mm")
    assert "model_forecasts" not in result["predict"]


@pytest.mark.asyncio
async def test_predict_failure_does_not_fabricate_numbers(monkeypatch, zone):
    evidence = _unavailable()
    captured = {}

    async def fake_groq(system_instruction, context, schema):
        captured["system"] = system_instruction
        captured["context"] = context
        return PredictAgentOutput(
            summary="Rainfall model output is unavailable. An officer might hope for 88.8 mm, which is not a model output.",
            zone_assessments=[],
            focus_zones=[],
            data_gaps=["Rainfall model output is unavailable."],
        )

    async def fake_history(*_args, **_kwargs):
        return [zone], {}, _impacts()

    async def fake_emerging():
        return [], {}

    monkeypatch.setattr("backend.agents.groq.is_configured", lambda: True)
    monkeypatch.setattr("backend.agents.workflow.generate_groq_structured", fake_groq)
    monkeypatch.setattr("backend.agents.workflow._weather_and_history", fake_history)
    monkeypatch.setattr("backend.agents.workflow.emerging_hotspot_zones", fake_emerging)

    result = await run_predict_agent("en", model_forecasts=evidence)

    assert result["status"] == "complete"
    for key in ("rainfall", "heavy_rain", "heatwave", "cyclone"):
        _assert_card_has_no_numbers(result["model_forecasts"][key])
    assert "88.8" not in json.dumps(result["model_forecasts"])
    assert "unavailable" in captured["context"]
    assert "If a model's available field is false" in captured["system"]


@pytest.mark.asyncio
async def test_collect_turns_service_failures_into_empty_cards(monkeypatch):
    async def _none(*_args, **_kwargs):
        return None

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("artifact missing")

    async def _feed_down():
        return {"status": "failed", "systems": [], "error": "timeout", "fetched_at": None}

    monkeypatch.setattr("backend.services.ml_model.predict_live", _boom)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heavy_rain", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heatwave", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_cyclone", _boom)
    monkeypatch.setattr("backend.data_sources.ibtracs_active.load_active_snapshot", _feed_down)

    evidence = await collect_model_forecasts(NOW)
    for key in ("rainfall", "heavy_rain", "heatwave", "cyclone"):
        _assert_card_has_no_numbers(evidence[key])
    assert evidence["cyclone"]["observed_fix"] is None
    reason = evidence["cyclone"]["unavailable_reason"].lower()
    assert "unreachable" in reason
    assert "invented" in reason


@pytest.mark.asyncio
async def test_historical_tracks_are_not_scored_as_a_live_cyclone(monkeypatch):
    calls = []

    async def _none():
        return None

    async def _cyclone(**kwargs):
        calls.append(kwargs)
        return {"p_event": 0.99}

    monkeypatch.setattr("backend.services.ml_model.predict_live", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heavy_rain", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heatwave", _none)
    async def _empty_feed():
        return {"status": "live", "systems": [], "error": None, "fetched_at": "2026-11-29T00:00:00+00:00"}

    monkeypatch.setattr("backend.services.ml_hazards.predict_cyclone", _cyclone)
    monkeypatch.setattr("backend.data_sources.ibtracs_active.load_active_snapshot", _empty_feed)

    evidence = await collect_model_forecasts(NOW)
    assert calls == []
    assert evidence["cyclone"]["available"] is False
    assert evidence["cyclone"]["values"] == {}
    assert "0.99" not in json.dumps(evidence["cyclone"])


@pytest.mark.asyncio
async def test_active_fix_is_scored_only_with_its_own_position(monkeypatch):
    fresh = (NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")

    async def _snapshot():
        return {
            "status": "live",
            "systems": [{
                "name": "REAL",
                "sid": "TEST",
                "time": fresh,
                "lat": 14.5,
                "lon": 85.0,
                "wind_kt": 21.6,
                "pres_hpa": 1002.0,
            }],
            "error": None,
            "fetched_at": fresh,
        }

    calls = []

    async def _none(*_args, **_kwargs):
        return None

    async def _cyclone(**kwargs):
        calls.append(kwargs)
        return {
            "p_event": CYCLONE_P,
            "alert": True,
            "threshold": 0.1841,
            "confidence": "low",
            "model": "rf_leaf5",
            "wind_kt": kwargs["wind_kt"],
            "dist2land_km": 372.0,
            "dist2land_source": "natural_earth_50m",
            "imputed_fields": ["d_wind_6h", "age_h"],
            "test_roc_auc": 0.8679,
            "test_pr_auc": 0.5436,
        }

    monkeypatch.setattr("backend.services.ml_model.predict_live", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heavy_rain", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heatwave", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_cyclone", _cyclone)
    monkeypatch.setattr("backend.data_sources.ibtracs_active.load_active_snapshot", _snapshot)

    evidence = await collect_model_forecasts(NOW)
    assert len(calls) == 1
    assert calls[0]["lat"] == 14.5
    assert calls[0]["lon"] == 85.0
    assert calls[0]["wind_kt"] == 21.6
    assert calls[0]["pres_hpa"] == 1002.0
    assert calls[0]["dist2land_km"] is None
    card = evidence["cyclone"]
    assert card["available"] is True
    assert card["values"]["p_event"] == CYCLONE_P
    assert card["values"]["lat"] == 14.5
    assert card["values"]["lon"] == 85.0
    assert card["confidence"] == "low"


@pytest.mark.asyncio
async def test_a_system_already_at_cyclone_strength_is_not_scored(monkeypatch):
    fresh = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")

    async def _snapshot():
        return {
            "status": "live",
            "systems": [{
                "name": "STRONG",
                "sid": "STRONG1",
                "time": fresh,
                "lat": 16.2,
                "lon": 80.6,
                "wind_kt": 59.4,
            }],
            "error": None,
            "fetched_at": fresh,
        }

    calls = []

    async def _none(*_args, **_kwargs):
        return None

    async def _cyclone(**kwargs):
        calls.append(kwargs)
        return {"p_event": 0.5}

    monkeypatch.setattr("backend.services.ml_model.predict_live", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heavy_rain", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heatwave", _none)
    monkeypatch.setattr("backend.services.ml_hazards.predict_cyclone", _cyclone)
    monkeypatch.setattr("backend.data_sources.ibtracs_active.load_active_snapshot", _snapshot)

    evidence = await collect_model_forecasts(NOW)
    assert calls == []
    card = evidence["cyclone"]
    assert card["available"] is False
    assert card["values"] == {}
    assert card["observed_fix"]["lat"] == 16.2
    assert card["observed_fix"]["lon"] == 80.6
    assert "0.5" not in json.dumps(card["values"])
    assert "34" in card["unavailable_reason"]


@pytest.mark.asyncio
async def test_prepare_and_respond_receive_the_same_model_snapshot(monkeypatch, zone):
    evidence = _evidence()
    captured = {}
    now = datetime.now(timezone.utc)

    async def fake_gemini(system_instruction, context, schema):
        captured.setdefault("calls", []).append({
            "system": system_instruction,
            "context": context,
            "schema": schema,
        })
        if schema is PrepareAgentOutput:
            return PrepareAgentOutput(
                summary="Prepare using the rainfall model value 4.25 mm.",
                zone_notes=[],
                readiness_actions=[],
                readiness_gaps=[],
                operations_calendar=OperationsCalendar(
                    valid_from=now,
                    valid_until=now + timedelta(hours=72),
                    events=[],
                ),
            )
        return RespondAgentOutput(
            summary="Respond using heavy-rain probability 0.0081.",
            priorities=[],
            immediate_checks=[],
            data_gaps=[],
            sms_draft=SmsDraft(en="Check the forecast.", hi="पूर्वानुमान जाँचें।", te="అంచనాను తనిఖీ చేయండి."),
        )

    monkeypatch.setattr("backend.agents.workflow.generate_structured", fake_gemini)

    await PrepareAgent().run(
        [zone], [], {}, _impacts(), "en",
        previous_agent_output={"summary": "Predict prose"},
        model_forecasts=evidence,
    )
    await RespondAgent().run([zone], {"previous_predict_agent_structured_output": {"summary": "Predict prose"}}, "en", model_forecasts=evidence)

    assert len(captured["calls"]) == 2
    for call in captured["calls"]:
        payload = json.loads(call["context"])
        assert payload["trained_model_forecasts"]["rainfall"]["values"]["rain_next_mm"] == RAIN_MM
        assert payload["trained_model_forecasts"]["cyclone"]["available"] is False
        assert "Cite only numbers" in call["system"]
    assert captured["calls"][0]["schema"] is PrepareAgentOutput
    assert captured["calls"][1]["schema"] is RespondAgentOutput


@pytest.mark.asyncio
async def test_agents_receive_the_chosen_replay_snapshot(monkeypatch, zone):
    seen = {}

    async def _rain(lat=None, lng=None, on_date=None):
        seen["rain"] = (lat, lng, on_date)
        return {
            "available": True,
            "mode": "replay",
            "read_only": True,
            "for_date": on_date,
            "feature_through": "2025-08-03",
            "rain_next_mm": 6.4,
            "p_heavy": 0.12,
            "heavy_mm_threshold": 15.6,
            "actual_rain_mm": 22.5,
            "actual_heavy": True,
            "location_scope": "extrapolated",
            "confidence": "low",
            "location": {"lat": lat, "lng": lng, "scope": "extrapolated", "distance_km": 18.2},
            "version": "test",
            "test_roc_auc": 0.8,
        }

    async def _unavailable(lat=None, lng=None, on_date=None):
        seen["other"] = (lat, lng, on_date)
        return {"available": False, "reason": "withheld in this test"}

    async def _empty_feed():
        return {"status": "live", "systems": [], "error": None, "fetched_at": "2026-11-29T00:00:00+00:00"}

    monkeypatch.setattr("backend.services.ml_model.predict_live", _rain)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heavy_rain", _unavailable)
    monkeypatch.setattr("backend.services.ml_hazards.predict_heatwave", _unavailable)
    monkeypatch.setattr("backend.data_sources.ibtracs_active.load_active_snapshot", _empty_feed)

    evidence = await collect_model_forecasts(NOW, lat=17.50, lng=78.40, on_date="2025-08-04")
    assert seen["rain"] == (17.50, 78.40, "2025-08-04")
    assert seen["other"] == (17.50, 78.40, "2025-08-04")
    assert evidence["request"] == {"lat": 17.50, "lng": 78.40, "date": "2025-08-04"}
    assert evidence["rainfall"]["mode"] == "replay"
    assert evidence["rainfall"]["read_only"] is True
    assert evidence["rainfall"]["location_scope"] == "extrapolated"
    assert evidence["rainfall"]["values"]["rain_next_mm"] == 6.4
    assert evidence["rainfall"]["values"]["actual_rain_mm"] == 22.5
    assert evidence["rainfall"]["headline"].startswith("Replay, read-only.")
    assert "live IBTrACS" in evidence["cyclone"]["replay_note"]

    captured = []

    async def fake_groq(system_instruction, context, schema):
        captured.append(json.loads(context))
        return PredictAgentOutput(summary="Replay.", zone_assessments=[], focus_zones=[], data_gaps=[])

    async def fake_gemini(system_instruction, context, schema):
        captured.append(json.loads(context))
        now = datetime.now(timezone.utc)
        if schema is PrepareAgentOutput:
            return PrepareAgentOutput(
                summary="Prepare from the replay snapshot.",
                zone_notes=[],
                readiness_actions=[],
                readiness_gaps=[],
                operations_calendar=OperationsCalendar(
                    valid_from=now,
                    valid_until=now + timedelta(hours=72),
                    events=[],
                ),
            )
        return RespondAgentOutput(
            summary="Respond from the replay snapshot.",
            priorities=[],
            immediate_checks=[],
            data_gaps=[],
            sms_draft=SmsDraft(en="Check the replay.", hi="रीप्ले जाँचें।", te="రిప్లేను తనిఖీ చేయండి."),
        )

    monkeypatch.setattr("backend.agents.groq.is_configured", lambda: True)
    monkeypatch.setattr("backend.agents.workflow.generate_groq_structured", fake_groq)
    monkeypatch.setattr("backend.agents.workflow.generate_structured", fake_gemini)

    await PredictAgent().run(
        [zone], {}, _impacts(), "en",
        model_forecasts=evidence, lat=17.50, lng=78.40, on_date="2025-08-04",
    )
    await PrepareAgent().run([zone], [], {}, _impacts(), "en", model_forecasts=evidence)
    await RespondAgent().run([zone], {}, "en", model_forecasts=evidence)

    assert len(captured) == 3
    for payload in captured:
        forecasts = payload["trained_model_forecasts"]
        assert forecasts["rainfall"]["mode"] == "replay"
        assert forecasts["rainfall"]["values"]["actual_rain_mm"] == 22.5
        assert forecasts["rainfall"]["values"]["rain_next_mm"] == 6.4
        assert forecasts["request"]["date"] == "2025-08-04"
        assert forecasts["request"]["lat"] == 17.50
