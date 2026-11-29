"""Predict chat: persisted turns, Groq history cap, officer isolation, no operations writes."""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import aiosqlite
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.agents import predict_chat as chat
from backend.agents.schemas import HistoryQueryIntent, PredictAgentOutput
from backend.auth.passwords import hash_password
from backend.auth.sessions import ensure_auth_tables, ensure_bootstrap_officer
from backend.config import settings
from backend.db import init_db
from backend.main import app
from tests.test_agent_model_evidence import _evidence, _impacts, _zone

OPS_TABLES = (
    "incidents",
    "units",
    "blocked_roads",
    "officer_decisions",
    "contacts",
    "operations_calendar",
    "sos_send_logs",
)
SECRET = "ONLY-OFFICER-A-SEES-THIS"


async def _insert_officer(path: str, username: str, password: str, display: str, officer_id: str) -> None:
    async with aiosqlite.connect(path) as db:
        await ensure_auth_tables(db)
        await db.execute(
            """
            INSERT INTO officers (id, username, display_name, password_hash, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (officer_id, username, display, hash_password(password), datetime.now(timezone.utc).isoformat()),
        )
        await db.commit()


async def _counts(path: str) -> dict[str, int]:
    async with aiosqlite.connect(path) as db:
        found = {}
        for table in (*OPS_TABLES, "predict_conversations", "predict_chat_turns"):
            async with db.execute(f"SELECT COUNT(*) FROM {table}") as cursor:
                found[table] = int((await cursor.fetchone())[0])
        return found


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


@pytest.fixture()
def chat_client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "predict-chat.db")
    monkeypatch.setattr(settings, "DATABASE_PATH", db_path)
    monkeypatch.setattr("backend.db.DB_PATH", db_path)
    monkeypatch.setattr("backend.auth.sessions.DB_PATH", db_path)
    monkeypatch.setattr("backend.auth.citizens.DB_PATH", db_path)
    monkeypatch.setattr("backend.data_sources.cap_alerts.DB_PATH", db_path)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("test-key"))
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_USERNAME", "officer.a")
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_PASSWORD", SecretStr("password-a"))
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_DISPLAY_NAME", "Officer A")
    asyncio.run(init_db())
    asyncio.run(ensure_bootstrap_officer())
    asyncio.run(_insert_officer(db_path, "officer.b", "password-b", "Officer B", "officer-b"))
    with TestClient(app) as client:
        yield client, db_path


@pytest.fixture()
def groq_box(monkeypatch):
    box = {"calls": []}

    async def fake_groq(system_instruction, context, schema):
        box["calls"].append({"system": system_instruction, "context": json.loads(context)})
        assert schema is PredictAgentOutput
        return PredictAgentOutput(
            summary="SNAPSHOT-REPLY-4.25. An unverified hope of 88.8 mm is not a model output.",
            zone_assessments=[],
            focus_zones=[],
            data_gaps=[],
        )

    async def fake_context(_message):
        return {
            "zones": [_zone()],
            "source_status": {
                "htp-test": {
                    "weather": {
                        "name": "Open-Meteo Weather",
                        "status": "live",
                        "last_updated": "2026-11-29T00:00:00+00:00",
                    },
                    "river": {"name": "Open-Meteo GloFAS", "status": "failed", "last_updated": None},
                }
            },
            "recent_rain_impacts": _impacts(),
            "model_forecasts": _evidence(),
            "context_notes": [],
        }

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("Predict chat must not call Prepare, Respond, or Gemini")

    monkeypatch.setattr("backend.agents.predict_chat.generate_groq_structured", fake_groq)
    monkeypatch.setattr("backend.agents.predict_chat.load_predict_context", fake_context)
    monkeypatch.setattr("backend.agents.workflow.run_prepare_agent", forbidden)
    monkeypatch.setattr("backend.agents.workflow.run_respond_agent", forbidden)
    monkeypatch.setattr("backend.agents.workflow.generate_structured", forbidden)
    return box


def _post_chat(client, headers, message, conversation_id=None, language="en", consent=True):
    return client.post(
        "/api/agents/predict/chat",
        headers=headers,
        json={
            "message": message,
            "conversation_id": conversation_id,
            "language": language,
            "confirm_groq_processing": consent,
        },
    )


def test_select_turns_keeps_newest_within_char_cap(monkeypatch):
    monkeypatch.setattr(chat, "MAX_TURNS_SENT_TO_GROQ", 4)
    monkeypatch.setattr(chat, "MAX_TURN_CHARS", 10)
    monkeypatch.setattr(chat, "MAX_HISTORY_CHARS", 25)
    selected, omitted = chat.select_turns_for_model([
        {"role": "officer", "content": "older-question-text"},
        {"role": "predict", "content": "older-answer-text"},
        {"role": "officer", "content": "newest-question"},
    ])
    assert omitted is True
    assert selected[-1]["content"] == "newest-que"
    assert all(len(item["content"]) <= 10 for item in selected)
    blob = "".join(item["content"] for item in selected)
    assert len(blob) <= 25
    assert "older-question-text" not in blob


def test_chat_requires_a_session(chat_client):
    client, _path = chat_client
    denied = _post_chat(client, {}, "What is the rainfall forecast?")
    assert denied.status_code == 401
    created = client.post("/api/agents/predict/conversations", json={"language": "en"})
    assert created.status_code == 401


def test_missing_groq_key_and_missing_consent(chat_client, groq_box, monkeypatch):
    client, path = chat_client
    headers = _login(client, "officer.a", "password-a")
    monkeypatch.setattr(settings, "GROQ_API_KEY", None)
    missing = _post_chat(client, headers, "What is the rainfall forecast?")
    assert missing.status_code == 503
    assert "GROQ_API_KEY" in missing.json()["detail"]
    assert groq_box["calls"] == []

    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("test-key"))
    refused = _post_chat(client, headers, "What is the rainfall forecast?", consent=False)
    assert refused.status_code == 403
    assert "Confirm Groq" in refused.json()["detail"]
    assert groq_box["calls"] == []
    counts = asyncio.run(_counts(path))
    assert counts["predict_conversations"] == 0
    assert counts["predict_chat_turns"] == 0
    for table in OPS_TABLES:
        assert counts[table] == 0


def test_followup_persists_history_and_does_not_write_operations(chat_client, groq_box):
    client, path = chat_client
    headers = _login(client, "officer.a", "password-a")
    before = asyncio.run(_counts(path))
    created = client.post("/api/agents/predict/conversations", headers=headers, json={"language": "te"})
    assert created.status_code == 200, created.text
    conversation_id = created.json()["conversation_id"]
    assert created.json()["turns"] == []
    assert created.json()["writes_operations"] is False

    first = _post_chat(
        client,
        headers,
        "What is tomorrow's rainfall?",
        conversation_id=conversation_id,
        language="te",
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["conversation_id"] == conversation_id
    assert body["writes_operations"] is False
    assert body["advisory"] is True
    assert body["model_context"]["prior_turns_sent"] == 0
    assert len(body["history"]) == 2
    assert [turn["role"] for turn in body["history"]] == ["officer", "predict"]
    assert body["reply"]["model_forecasts"]["rainfall"]["values"]["rain_next_mm"] == 4.25
    assert "88.8" not in json.dumps(body["reply"]["model_forecasts"])
    assert "not invented" in body["reply"]["content"].lower()
    assert "failed" in body["reply"]["content"].lower()
    assert "Telugu" in groq_box["calls"][0]["system"]
    assert "does not run Prepare" in groq_box["calls"][0]["system"]
    assert "Cite only numbers" in groq_box["calls"][0]["system"]
    assert groq_box["calls"][0]["context"]["trained_model_forecasts"]["rainfall"]["values"]["rain_next_mm"] == 4.25
    assert groq_box["calls"][0]["context"]["conversation"]["earlier_turns"] == []
    assert groq_box["calls"][0]["context"]["conversation"]["latest_officer_message"] == "What is tomorrow's rainfall?"

    second = _post_chat(
        client,
        headers,
        "What about the heavy-rain probability?",
        conversation_id=conversation_id,
        language="te",
    )
    assert second.status_code == 200, second.text
    follow = second.json()
    assert len(follow["history"]) == 4
    earlier = groq_box["calls"][1]["context"]["conversation"]["earlier_turns"]
    assert earlier[0]["content"] == "What is tomorrow's rainfall?"
    assert "SNAPSHOT-REPLY-4.25" in earlier[1]["content"]
    assert groq_box["calls"][1]["context"]["conversation"]["latest_officer_message"] == "What about the heavy-rain probability?"
    assert "0.0081" in json.dumps(groq_box["calls"][1]["context"]["trained_model_forecasts"])

    listed = client.get(f"/api/agents/predict/conversations/{conversation_id}", headers=headers)
    assert listed.status_code == 200
    assert [turn["role"] for turn in listed.json()["turns"]] == ["officer", "predict", "officer", "predict"]
    assert listed.json()["turns"][1]["model_forecasts"]["heavy_rain"]["values"]["p_event"] == 0.0081

    after = asyncio.run(_counts(path))
    for table in OPS_TABLES:
        assert after[table] == before[table] == 0
    assert after["predict_chat_turns"] == 4


def test_groq_history_cap_omits_older_turns(chat_client, groq_box, monkeypatch):
    monkeypatch.setattr(chat, "MAX_TURNS_SENT_TO_GROQ", 2)
    client, path = chat_client
    headers = _login(client, "officer.a", "password-a")
    first_message = "FIRST-QUESTION-ABOUT-RAIN"
    current = None
    for message in (first_message, "second question about heat", "third question about cyclone"):
        response = _post_chat(client, headers, message, conversation_id=current)
        assert response.status_code == 200, response.text
        current = response.json()["conversation_id"]
    earlier = groq_box["calls"][-1]["context"]["conversation"]["earlier_turns"]
    assert len(earlier) <= 2
    assert groq_box["calls"][-1]["context"]["conversation"]["earlier_turns_omitted"] is True
    assert first_message not in json.dumps(earlier)
    listed = client.get(f"/api/agents/predict/conversations/{current}", headers=headers)
    assert listed.status_code == 200
    stored = " ".join(turn["content"] for turn in listed.json()["turns"])
    assert first_message in stored
    assert asyncio.run(_counts(path))["predict_chat_turns"] == 6


def test_stored_turns_drop_the_oldest_past_the_cap(chat_client, groq_box, monkeypatch):
    monkeypatch.setattr(chat, "MAX_STORED_TURNS", 2)
    client, _path = chat_client
    headers = _login(client, "officer.a", "password-a")
    current = None
    for message in ("keep-me-out", "middle question", "newest question"):
        response = _post_chat(client, headers, message, conversation_id=current)
        assert response.status_code == 200, response.text
        current = response.json()["conversation_id"]
    listed = client.get(f"/api/agents/predict/conversations/{current}", headers=headers)
    turns = listed.json()["turns"]
    assert len(turns) == 2
    blob = " ".join(turn["content"] for turn in turns)
    assert "keep-me-out" not in blob
    assert "newest question" in blob


def test_conversations_are_isolated_per_officer(chat_client, groq_box):
    client, path = chat_client
    headers_a = _login(client, "officer.a", "password-a")
    headers_b = _login(client, "officer.b", "password-b")
    opened = _post_chat(client, headers_a, SECRET)
    assert opened.status_code == 200, opened.text
    conversation_id = opened.json()["conversation_id"]
    calls_after_a = len(groq_box["calls"])

    hidden = client.get(f"/api/agents/predict/conversations/{conversation_id}", headers=headers_b)
    assert hidden.status_code == 404
    assert SECRET not in hidden.text
    stolen = _post_chat(client, headers_b, "hello from b", conversation_id=conversation_id)
    assert stolen.status_code == 404
    assert SECRET not in stolen.text
    assert len(groq_box["calls"]) == calls_after_a

    own = _post_chat(client, headers_b, "What is the heat-stress card?")
    assert own.status_code == 200, own.text
    assert own.json()["conversation_id"] != conversation_id
    assert SECRET not in json.dumps(groq_box["calls"][-1]["context"])
    assert asyncio.run(_counts(path))["operations_calendar"] == 0


def test_overlong_history_window_does_not_call_groq(chat_client, monkeypatch):
    client, path = chat_client
    headers = _login(client, "officer.a", "password-a")
    calls = {"groq": 0, "weather": 0}

    async def fake_groq(*_args, **_kwargs):
        calls["groq"] += 1
        raise AssertionError("Groq should not run for an invalid window")

    async def fake_weather(*_args, **_kwargs):
        calls["weather"] += 1
        raise AssertionError("Weather should not be fetched for an invalid window")

    monkeypatch.setattr("backend.agents.predict_chat.generate_groq_structured", fake_groq)
    monkeypatch.setattr("backend.agents.predict_chat._weather_and_history", fake_weather)
    response = _post_chat(client, headers, "Show last 100 days of rain")
    assert response.status_code == 422
    assert "90" in response.json()["detail"]
    assert calls == {"groq": 0, "weather": 0}
    assert asyncio.run(_counts(path))["predict_chat_turns"] == 0


def _patch_live_inputs(monkeypatch, captured):
    async def fake_history(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        start = args[0] if args else None
        end = args[1] if len(args) > 1 else None
        return [_zone()], {}, {"window_start": start, "window_end": end, "events": []}

    async def fake_emerging():
        captured["emerging"] = True
        return [], {}

    async def fake_forecasts(supplied, previous=None):
        captured["supplied"] = supplied
        captured["previous"] = previous
        return _evidence()

    monkeypatch.setattr(chat, "_weather_and_history", fake_history)
    monkeypatch.setattr(chat, "emerging_hotspot_zones", fake_emerging)
    monkeypatch.setattr(chat, "_forecasts_for_agent", fake_forecasts)


@pytest.mark.asyncio
async def test_default_and_relative_windows_match_predict(monkeypatch):
    captured = {}
    _patch_live_inputs(monkeypatch, captured)
    default = await chat.load_predict_context("What is the rainfall forecast?")
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    assert captured["kwargs"]["include_rule_score"] is False
    assert captured["args"][0] == (today - timedelta(days=6)).isoformat()
    assert captured["args"][1] == today.isoformat()
    assert default["recent_rain_impacts"]["window_basis"] == "default_recent_history"
    assert default["model_forecasts"]["rainfall"]["values"]["rain_next_mm"] == 4.25
    assert captured["supplied"] is None
    assert captured["emerging"] is True

    yesterday = await chat.load_predict_context("What fell yesterday?")
    expected = today - timedelta(days=1)
    assert captured["args"][0] == expected.isoformat()
    assert captured["args"][1] == expected.isoformat()
    assert yesterday["recent_rain_impacts"]["window_basis"] == "officer_query"


@pytest.mark.asyncio
async def test_named_month_uses_the_history_interpreter(monkeypatch):
    captured = {}
    _patch_live_inputs(monkeypatch, captured)

    async def fake_intent(_query):
        return HistoryQueryIntent(
            start_date=date(2025, 8, 1),
            end_date=date(2025, 8, 31),
            clarification_needed=False,
        )

    monkeypatch.setattr(chat, "interpret_officer_history_query", fake_intent)
    result = await chat.load_predict_context("What rain fell in August 2025?")
    assert captured["args"][0] == "2025-08-01"
    assert captured["args"][1] == "2025-08-31"
    assert result["recent_rain_impacts"]["window_basis"] == "officer_query"
