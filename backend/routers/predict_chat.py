"""Predict chat HTTP API. Advisory only: no Prepare, Respond, or operations writes."""

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.agents.gemini import AgentConfigurationError, AgentProviderError
from backend.agents.predict_chat import (
    MAX_OFFICER_MESSAGE_CHARS,
    PredictChatConsentError,
    PredictChatNotFound,
    create_conversation,
    get_conversation,
    run_predict_chat,
)
from backend.auth.officer import require_officer

router = APIRouter(prefix="/api/agents/predict", tags=["Predict chat"])


class PredictChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_OFFICER_MESSAGE_CHARS)
    conversation_id: Optional[str] = Field(default=None, max_length=80)
    language: Literal["en", "hi", "te"] = "en"
    confirm_groq_processing: bool = False


class NewPredictConversation(BaseModel):
    language: Literal["en", "hi", "te"] = "en"


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PredictChatConsentError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, PredictChatNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AgentConfigurationError):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, AgentProviderError):
        return HTTPException(status_code=502, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    raise exc


@router.post("/conversations")
async def start_predict_conversation(body: NewPredictConversation, request: Request):
    """Start an empty Predict thread for the signed-in officer."""
    officer = require_officer(request)
    try:
        return await create_conversation(officer.id, body.language)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/conversations/{conversation_id}")
async def read_predict_conversation(conversation_id: str, request: Request):
    """Return one officer's Predict thread. Another officer's id is not found."""
    officer = require_officer(request)
    try:
        return await get_conversation(officer.id, conversation_id)
    except PredictChatNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/chat")
async def predict_chat(body: PredictChatRequest, request: Request):
    """One grounded Predict turn. Does not dispatch or write live operations."""
    officer = require_officer(request)
    conversation_id = (body.conversation_id or "").strip() or None
    try:
        return await run_predict_chat(
            officer_id=officer.id,
            message=body.message,
            language=body.language,
            conversation_id=conversation_id,
            confirm_groq_processing=body.confirm_groq_processing,
        )
    except (PredictChatConsentError, PredictChatNotFound, AgentConfigurationError, AgentProviderError, ValueError) as exc:
        raise _http_error(exc) from exc
