"""Multi-turn Predict chat.

Turns are stored in SQLite for the signed-in officer. Each Groq call receives
the same live snapshot as a one-shot Predict run, plus a capped window of
earlier turns. This module does not run Prepare or Respond and does not write
incidents, units, SMS, or the operations calendar.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite

from backend.agents.gemini import AgentConfigurationError, AgentProviderError
from backend.agents.groq import generate_structured as generate_groq_structured
from backend.agents.groq import is_configured as is_groq_configured
from backend.agents.predict_prompt import CHAT_TURN_ADDENDUM, predict_system_instruction
from backend.agents.schemas import PredictAgentOutput
from backend.agents.workflow import (
    AGENT_ZONE_LIMIT,
    _forecasts_for_agent,
    _predict_zone_context,
    _validate_history_window,
    _weather_and_history,
    interpret_officer_history_query,
    resolve_relative_history_window,
    select_agent_zones,
    slim_rain_impacts,
)
from backend.config import settings
from backend.services.grid import emerging_hotspot_zones

logger = logging.getLogger("vanta.agents.predict_chat")

# What is sent to Groq. Older turns stay in SQLite until MAX_STORED_TURNS.
MAX_TURNS_SENT_TO_GROQ = 8
MAX_TURN_CHARS = 1200
MAX_HISTORY_CHARS = 6000
MAX_STORED_TURNS = 40
MAX_OFFICER_MESSAGE_CHARS = 2000

_OVERLONG_WINDOW = re.compile(r"\b(?:last|past)\s+(\d+)\s+days?\b")
_DATE_HINT = re.compile(
    r"\b(?:19|20)\d{2}\b|\b(?:"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
    r")\b",
    re.IGNORECASE,
)
_FAILED_SOURCE = {"failed", "partial", "stale"}
_LOW_CONFIDENCE = {"low", "limited"}


class PredictChatConsentError(Exception):
    """The officer did not confirm that this turn may be sent to Groq."""


class PredictChatNotFound(Exception):
    """No conversation with this id belongs to the officer."""


def _db_path() -> str:
    from backend import db as db_module

    return db_module.DB_PATH


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def ensure_predict_chat_tables(db: aiosqlite.Connection) -> None:
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS predict_conversations (
            id TEXT PRIMARY KEY,
            officer_id TEXT NOT NULL,
            language TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_predict_conversations_officer
        ON predict_conversations (officer_id, updated_at)
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS predict_chat_turns (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            officer_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('officer', 'predict')),
            content TEXT NOT NULL,
            language TEXT NOT NULL,
            payload_json TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_predict_chat_turns_conv
        ON predict_chat_turns (conversation_id, seq)
        """
    )


def select_turns_for_model(turns: list[dict[str, Any]]) -> tuple[list[dict[str, str]], bool]:
    """Newest turns that fit the Groq history cap. Returns (turns, omitted_any)."""
    selected: list[dict[str, str]] = []
    used = 0
    omitted = False
    for turn in reversed(turns):
        if len(selected) >= MAX_TURNS_SENT_TO_GROQ:
            omitted = True
            break
        text = str(turn.get("content") or "").strip()
        if len(text) > MAX_TURN_CHARS:
            text = text[:MAX_TURN_CHARS]
            omitted = True
        if selected and used + len(text) > MAX_HISTORY_CHARS:
            omitted = True
            break
        if not selected and len(text) > MAX_HISTORY_CHARS:
            text = text[:MAX_HISTORY_CHARS]
            omitted = True
        if not text:
            continue
        selected.append({"role": str(turn.get("role") or "officer"), "content": text})
        used += len(text)
    selected.reverse()
    return selected, omitted


def _grounding_lines(
    focus_zones,
    supplied_count: int,
    source_status: dict[str, Any],
    forecasts: dict[str, Any],
) -> list[str]:
    lines: list[str] = []
    for zone in focus_zones:
        sources = source_status.get(zone.id) or {}
        if not isinstance(sources, dict):
            continue
        for source in sources.values():
            if isinstance(source, dict) and source.get("status") in _FAILED_SOURCE:
                name = source.get("name") or "source"
                lines.append(f"{zone.name}: {name} is {source['status']}.")
    if supplied_count > len(focus_zones):
        lines.append(
            f"Only {len(focus_zones)} of {supplied_count} HTP/grid points were sent to the model "
            "(Major-preferred focus set) so the request fits provider size limits."
        )
    if any(zone.id.startswith("htp-") or zone.id.startswith("hyd-hotspot-") for zone in focus_zones):
        lines.append(
            "Mapped hotspot locations come from the live Hyderabad Traffic Police waterlogging page "
            "(GHMC divisions such as Khairatabad and Golconda); verify each point remains vulnerable when the page updates."
        )
    for key in ("rainfall", "heavy_rain", "heatwave", "cyclone"):
        card = forecasts.get(key)
        if not isinstance(card, dict):
            continue
        label = card.get("name") or key
        if card.get("available") is False and card.get("unavailable_reason"):
            lines.append(f"{label}: {card['unavailable_reason']}")
        confidence = str(card.get("confidence") or "").lower()
        if card.get("available") is True and confidence in _LOW_CONFIDENCE:
            lines.append(f"{label}: confidence is {card.get('confidence')}.")
    return lines


def compose_reply(summary: str, data_gaps: list[str]) -> str:
    """Officer-facing text. Gaps from the snapshot are appended when the model skipped them."""
    text = (summary or "").strip()
    lowered = text.lower()
    extras = [gap for gap in data_gaps if gap and gap.lower()[:60] not in lowered]
    if extras:
        block = " ".join(extras)
        text = f"{text}\n\n{block}" if text else block
    if not text:
        return (
            "No advisory text was returned. The model-forecast snapshot is attached; "
            "a feed or model that did not return a value is listed as unavailable there."
        )
    return text


def sources_note(recent: dict[str, Any], source_status: dict[str, Any]) -> str:
    start = recent.get("window_start")
    end = recent.get("window_end")
    basis = recent.get("window_basis") or "unknown"
    basis_text = {
        "officer_query": "officer-requested window",
        "default_recent_history": "default recent seven-day window",
        "requested_dates": "requested dates",
    }.get(str(basis), str(basis))
    if start and end:
        window = f"History window {start} to {end} ({basis_text})."
    else:
        window = "History window was not available."
    flagged: list[str] = []
    for sources in (source_status or {}).values():
        if not isinstance(sources, dict):
            continue
        for source in sources.values():
            if isinstance(source, dict) and source.get("status") in _FAILED_SOURCE:
                flagged.append(f"{source.get('name') or 'source'} is {source['status']}")
    unique = list(dict.fromkeys(flagged))[:6]
    if unique:
        return window + " Source status: " + "; ".join(unique) + "."
    return window + " No failed, partial, or stale source was flagged on the supplied zones."


def _reject_overlong_relative_window(message: str) -> None:
    """'last 100 days' is explicit. Do not quietly shrink it to the seven-day default."""
    text = f" {re.sub(r'[^a-z0-9]+', ' ', (message or '').lower())} "
    match = _OVERLONG_WINDOW.search(text)
    if match and int(match.group(1)) > 90:
        raise ValueError("A rainfall comparison window cannot exceed 90 days.")


async def load_predict_context(message: str) -> dict[str, Any]:
    """Live Predict inputs for this turn. No Groq answer is produced here."""
    _reject_overlong_relative_window(message)
    ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    notes: list[str] = []
    event_start: str | None = None
    event_end: str | None = None
    window_basis = "default_recent_history"
    relative = resolve_relative_history_window(message, ist_now)
    if relative:
        _validate_history_window(relative[0], relative[1], ist_now)
        event_start = relative[0].isoformat()
        event_end = relative[1].isoformat()
        window_basis = "officer_query"
    elif _DATE_HINT.search(message or ""):
        intent = None
        try:
            intent = await interpret_officer_history_query(message)
        except (AgentProviderError, AgentConfigurationError) as exc:
            logger.warning("Predict chat could not interpret a date: %s", exc.__class__.__name__)
            notes.append(
                "The date in the question could not be resolved. The default recent seven-day window was used."
            )
        if intent and intent.start_date and intent.end_date and not intent.clarification_needed:
            _validate_history_window(intent.start_date, intent.end_date, ist_now)
            event_start = intent.start_date.isoformat()
            event_end = intent.end_date.isoformat()
            window_basis = "officer_query"
        elif intent is not None:
            notes.append(
                "The question did not resolve to a complete past date range. "
                "The default recent seven-day window was used."
            )
    if window_basis == "default_recent_history":
        event_end = ist_now.isoformat()
        event_start = (ist_now - timedelta(days=6)).isoformat()

    zones, source_status, recent = await _weather_and_history(
        event_start,
        event_end,
        None,
        include_rule_score=False,
        area_query=None,
    )
    emerging_zones, emerging_status = await emerging_hotspot_zones()
    zones = [*zones, *emerging_zones]
    source_status = dict(source_status)
    source_status.update(emerging_status or {})
    recent = dict(recent)
    recent["window_basis"] = window_basis
    forecasts = await _forecasts_for_agent(None)
    return {
        "zones": zones,
        "source_status": source_status,
        "recent_rain_impacts": recent,
        "model_forecasts": forecasts,
        "context_notes": notes,
    }


def _public_turn(row: aiosqlite.Row) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    raw = row["payload_json"]
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {}
        if isinstance(parsed, dict):
            payload = parsed
    return {
        "id": row["id"],
        "seq": row["seq"],
        "role": row["role"],
        "content": row["content"],
        "language": row["language"],
        "created_at": row["created_at"],
        "model_forecasts": payload.get("model_forecasts"),
        "data_gaps": payload.get("data_gaps") or [],
        "zone_assessments": payload.get("zone_assessments") or [],
        "focus_zones": payload.get("focus_zones") or [],
        "sources_note": payload.get("sources_note"),
        "provider": payload.get("provider"),
        "model": payload.get("model"),
        "history_omitted": payload.get("history_omitted"),
    }


async def _fetch_turns(db: aiosqlite.Connection, conversation_id: str, officer_id: str) -> list[dict[str, Any]]:
    async with db.execute(
        """
        SELECT id, seq, role, content, language, payload_json, created_at
        FROM predict_chat_turns
        WHERE conversation_id = ? AND officer_id = ?
        ORDER BY seq ASC
        """,
        (conversation_id, officer_id),
    ) as cursor:
        rows = await cursor.fetchall()
    return [_public_turn(row) for row in rows]


async def _owned_conversation(db: aiosqlite.Connection, conversation_id: str, officer_id: str):
    async with db.execute(
        """
        SELECT id, officer_id, language, created_at, updated_at
        FROM predict_conversations
        WHERE id = ? AND officer_id = ?
        """,
        (conversation_id, officer_id),
    ) as cursor:
        return await cursor.fetchone()


def _conversation_payload(row, turns: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "conversation_id": row["id"],
        "language": row["language"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "turns": turns,
        "advisory": True,
        "writes_operations": False,
    }


async def create_conversation(officer_id: str, language: str = "en") -> dict[str, Any]:
    if language not in ("en", "hi", "te"):
        raise ValueError("Language must be en, hi, or te.")
    conversation_id = str(uuid.uuid4())
    now = _now()
    async with aiosqlite.connect(_db_path()) as db:
        db.row_factory = aiosqlite.Row
        await ensure_predict_chat_tables(db)
        await db.execute(
            """
            INSERT INTO predict_conversations (id, officer_id, language, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (conversation_id, officer_id, language, now, now),
        )
        await db.commit()
        row = await _owned_conversation(db, conversation_id, officer_id)
    return _conversation_payload(row, [])


async def get_conversation(officer_id: str, conversation_id: str) -> dict[str, Any]:
    async with aiosqlite.connect(_db_path()) as db:
        db.row_factory = aiosqlite.Row
        await ensure_predict_chat_tables(db)
        row = await _owned_conversation(db, conversation_id, officer_id)
        if row is None:
            raise PredictChatNotFound("No Predict conversation with that id for this officer.")
        turns = await _fetch_turns(db, conversation_id, officer_id)
    return _conversation_payload(row, turns)


def _require_groq_and_consent(confirm_groq_processing: bool) -> None:
    if not is_groq_configured():
        raise AgentConfigurationError(
            "Groq is not configured. Set GROQ_API_KEY in backend .env and restart the server."
        )
    if not confirm_groq_processing:
        raise PredictChatConsentError(
            "Confirm Groq processing before sending a Predict chat message. "
            "This sends the message and the live forecast snapshot to Groq."
        )


async def run_predict_chat(
    *,
    officer_id: str,
    message: str,
    language: str = "en",
    conversation_id: str | None = None,
    confirm_groq_processing: bool = False,
) -> dict[str, Any]:
    """Answer one officer message. Persists the exchange only after Groq returns."""
    text = (message or "").strip()
    if not text:
        raise ValueError("Enter a message for Predict.")
    if len(text) > MAX_OFFICER_MESSAGE_CHARS:
        raise ValueError(f"Predict chat messages are limited to {MAX_OFFICER_MESSAGE_CHARS} characters.")
    if language not in ("en", "hi", "te"):
        raise ValueError("Language must be en, hi, or te.")
    _require_groq_and_consent(confirm_groq_processing)

    prior: list[dict[str, Any]] = []
    async with aiosqlite.connect(_db_path()) as db:
        db.row_factory = aiosqlite.Row
        await ensure_predict_chat_tables(db)
        if conversation_id:
            owned = await _owned_conversation(db, conversation_id, officer_id)
            if owned is None:
                raise PredictChatNotFound("No Predict conversation with that id for this officer.")
            prior = await _fetch_turns(db, conversation_id, officer_id)
        else:
            conversation_id = str(uuid.uuid4())

    history_for_model, omitted = select_turns_for_model(prior)
    live = await load_predict_context(text)
    zones = list(live.get("zones") or [])
    source_status = live.get("source_status") or {}
    recent = live.get("recent_rain_impacts") or {}
    forecasts = live.get("model_forecasts") or {}
    focus_zones = select_agent_zones(zones)
    allowed_ids = {zone.id for zone in focus_zones}
    context_notes = list(live.get("context_notes") or [])
    context = {
        "current_zone_observations": [
            _predict_zone_context(zone, source_status.get(zone.id, {})) for zone in focus_zones
        ],
        "officer_history_question": text,
        "selected_historical_rain_event_and_logged_impacts": slim_rain_impacts(recent, allowed_ids),
        "trained_model_forecasts": forecasts,
        "focus_selection": {
            "supplied_zone_count": len(zones),
            "analyzed_zone_count": len(focus_zones),
            "rule": "Major HTP points preferred; capped for LLM provider size limits",
        },
        "conversation": {
            "note": (
                "Earlier turns are prior advisory replies. They are not measurements. "
                "Ground this answer in the live blocks in this request."
            ),
            "earlier_turns": history_for_model,
            "earlier_turns_omitted": omitted,
            "latest_officer_message": text,
        },
    }
    if context_notes:
        context["context_notes"] = context_notes
    system_instruction = f"{predict_system_instruction(language)} {CHAT_TURN_ADDENDUM}"
    output = await generate_groq_structured(
        system_instruction,
        json.dumps(context, ensure_ascii=False),
        PredictAgentOutput,
    )
    output.focus_zones = [item for item in output.focus_zones if item.zone_id in allowed_ids][:3]
    output.zone_assessments = [
        item for item in output.zone_assessments if item.zone_id in allowed_ids
    ][:AGENT_ZONE_LIMIT]
    merged_gaps = list(dict.fromkeys(
        _grounding_lines(focus_zones, len(zones), source_status, forecasts)
        + list(context_notes)
        + list(output.data_gaps)
    ))[:12]
    output.data_gaps = merged_gaps
    reply_text = compose_reply(output.summary, merged_gaps)
    note = sources_note(recent, source_status)
    now = _now()
    officer_turn_id = str(uuid.uuid4())
    predict_turn_id = str(uuid.uuid4())
    payload = {
        "summary": output.summary,
        "model_forecasts": forecasts,
        "data_gaps": merged_gaps,
        "zone_assessments": [item.model_dump(mode="json") for item in output.zone_assessments],
        "focus_zones": [item.model_dump(mode="json") for item in output.focus_zones],
        "sources_note": note,
        "provider": "Groq",
        "model": settings.GROQ_MODEL,
        "history_omitted": omitted,
        "advisory": True,
    }

    async with aiosqlite.connect(_db_path()) as db:
        db.row_factory = aiosqlite.Row
        await ensure_predict_chat_tables(db)
        existing = await _owned_conversation(db, conversation_id, officer_id)
        if conversation_id and prior and existing is None:
            raise PredictChatNotFound("No Predict conversation with that id for this officer.")
        if existing is None:
            await db.execute(
                """
                INSERT INTO predict_conversations (id, officer_id, language, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (conversation_id, officer_id, language, now, now),
            )
            next_seq = 1
        else:
            async with db.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM predict_chat_turns WHERE conversation_id = ?",
                (conversation_id,),
            ) as cursor:
                next_seq = int((await cursor.fetchone())[0]) + 1
            await db.execute(
                "UPDATE predict_conversations SET language = ?, updated_at = ? WHERE id = ? AND officer_id = ?",
                (language, now, conversation_id, officer_id),
            )
        await db.execute(
            """
            INSERT INTO predict_chat_turns
                (id, conversation_id, officer_id, seq, role, content, language, payload_json, created_at)
            VALUES (?, ?, ?, ?, 'officer', ?, ?, NULL, ?)
            """,
            (officer_turn_id, conversation_id, officer_id, next_seq, text, language, now),
        )
        await db.execute(
            """
            INSERT INTO predict_chat_turns
                (id, conversation_id, officer_id, seq, role, content, language, payload_json, created_at)
            VALUES (?, ?, ?, ?, 'predict', ?, ?, ?, ?)
            """,
            (
                predict_turn_id,
                conversation_id,
                officer_id,
                next_seq + 1,
                reply_text,
                language,
                json.dumps(payload, ensure_ascii=False),
                now,
            ),
        )
        async with db.execute(
            """
            SELECT id FROM predict_chat_turns
            WHERE conversation_id = ? AND officer_id = ?
            ORDER BY seq DESC
            """,
            (conversation_id, officer_id),
        ) as cursor:
            stored_ids = [row["id"] for row in await cursor.fetchall()]
        extra_ids = stored_ids[MAX_STORED_TURNS:]
        for extra_id in extra_ids:
            await db.execute(
                "DELETE FROM predict_chat_turns WHERE id = ? AND officer_id = ?",
                (extra_id, officer_id),
            )
        await db.commit()
        row = await _owned_conversation(db, conversation_id, officer_id)
        turns = await _fetch_turns(db, conversation_id, officer_id)

    reply = next((turn for turn in reversed(turns) if turn["id"] == predict_turn_id), None)
    return {
        "conversation_id": conversation_id,
        "language": row["language"] if row else language,
        "created_at": row["created_at"] if row else now,
        "updated_at": row["updated_at"] if row else now,
        "advisory": True,
        "writes_operations": False,
        "reply": reply,
        "history": turns,
        "model_context": {
            "prior_turns_sent": len(history_for_model),
            "prior_turns_omitted": omitted,
            "max_turns": MAX_TURNS_SENT_TO_GROQ,
            "max_history_chars": MAX_HISTORY_CHARS,
        },
    }
