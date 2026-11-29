import asyncio
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Any, Literal, Optional

from backend.agents.gemini import AgentConfigurationError, AgentProviderError, is_configured
from backend.agents.groq import is_configured as is_groq_configured
from backend.agents.llm import allowed_providers, configured_providers, provider_order
from backend.agents.model_evidence import collect_model_forecasts
from backend.agents.workflow import run_predict_prepare_workflow, run_predict_agent, run_prepare_agent, run_respond_agent
from backend.config import settings

router = APIRouter(prefix="/api/agents", tags=["Predict and Prepare Agents"])


class AgentRunApproval(BaseModel):
    confirm_google_processing: bool = False
    confirm_groq_processing: bool = False
    language: Literal["en", "hi", "te"] = "en"
    officer_query: Optional[str] = None
    area_query: Optional[str] = None
    previous_agent_output: Optional[dict] = None
    event_start: Optional[str] = None
    event_end: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    replay_date: Optional[str] = None
    # auto = each agent's default (Predict: Groq, Prepare/Respond: Gemini). The other provider is the fallback.
    provider: Literal["auto", "gemini", "groq"] = "auto"


def _consented(approval: AgentRunApproval) -> set:
    out = set()
    if approval.confirm_google_processing:
        out.add("gemini")
    if approval.confirm_groq_processing:
        out.add("groq")
    return out


def _require_agent_approval(agent_id: str, approval: AgentRunApproval) -> None:
    """Needs at least one provider that is both configured and confirmed by the officer. Sets the allowed set."""
    configured = set(configured_providers())
    if not configured:
        raise HTTPException(status_code=503, detail="No AI provider is configured. Set GEMINI_API_KEY and/or GROQ_API_KEY in backend .env and restart the server.")
    usable = [p for p in provider_order(agent_id, approval.provider) if p in configured and p in _consented(approval)]
    if not usable:
        raise HTTPException(status_code=403, detail="Confirm processing of this agent's summarized operational inputs by a configured AI provider (Google Gemini or Groq).")
    allowed_providers.set(set(usable))


def _require_run_all_approvals(approval: AgentRunApproval) -> None:
    # One working provider is enough: each agent falls back to the other one.
    for agent_id in ("predict", "prepare", "respond"):
        _require_agent_approval(agent_id, approval)


def _agent_error_payload(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, AgentConfigurationError):
        return {"status": 503, "detail": str(exc)}
    if isinstance(exc, AgentProviderError):
        return {"status": 502, "detail": str(exc)}
    if isinstance(exc, ValueError):
        return {"status": 422, "detail": str(exc)}
    if isinstance(exc, HTTPException):
        return {"status": exc.status_code, "detail": str(exc.detail)}
    return {"status": 500, "detail": str(exc) or "Agent workflow failed"}


async def _shared_model_forecasts(approval: AgentRunApproval) -> dict[str, Any] | None:
    """One snapshot for every agent in a combined run. Failures stay inside the collector."""
    try:
        return await collect_model_forecasts(lat=approval.lat, lng=approval.lng, on_date=approval.replay_date)
    except ValueError:
        raise
    except Exception:
        return None


async def _run_all_agent_tasks(approval: AgentRunApproval) -> dict[str, Any]:
    """Run Predict, Prepare, and Respond concurrently.

    They share one trained-model snapshot. They do not wait for each other's prose.
    Officer approval is checked by the caller before this runs.
    """
    forecasts = await _shared_model_forecasts(approval)
    predict_task = run_predict_agent(
        approval.language,
        event_start=approval.event_start,
        event_end=approval.event_end,
        officer_query=approval.officer_query,
        area_query=approval.area_query,
        model_forecasts=forecasts,
        lat=approval.lat,
        lng=approval.lng,
        replay_date=approval.replay_date,
        provider=approval.provider,
    )
    prepare_task = run_prepare_agent(
        approval.language,
        approval.officer_query,
        approval.area_query,
        None,
        approval.event_start,
        approval.event_end,
        model_forecasts=forecasts,
        lat=approval.lat,
        lng=approval.lng,
        replay_date=approval.replay_date,
        provider=approval.provider,
    )
    respond_task = run_respond_agent(
        approval.language,
        approval.officer_query,
        approval.area_query,
        None,
        model_forecasts=forecasts,
        lat=approval.lat,
        lng=approval.lng,
        replay_date=approval.replay_date,
        provider=approval.provider,
    )
    results = await asyncio.gather(predict_task, prepare_task, respond_task, return_exceptions=True)
    keys = ("predict", "prepare", "respond")
    payload: dict[str, Any] = {"predict": None, "prepare": None, "respond": None, "errors": {}}
    for key, result in zip(keys, results):
        if isinstance(result, BaseException):
            payload["errors"][key] = _agent_error_payload(result)
        else:
            payload[key] = result
    return payload


@router.get("/status")
async def agent_status():
    return {
        "provider": "Google Gemini",
        "configured": is_configured(),
        "model": settings.GEMINI_MODEL,
        "groq_configured": is_groq_configured(),
        "providers": configured_providers(),
        "groq_provider": "Groq",
        "groq_model": settings.GROQ_MODEL,
        "sms_test_mode": settings.SMS_TEST_MODE,
        "sms_sender": settings.SMS_SENDER or ("Test mode — no SMS sent" if settings.SMS_TEST_MODE else "Not configured"),
        "sms_provider": settings.SMS_PROVIDER,
        "agents": [
            {"id": "predict", "name": "Weather Predict", "goal": "Explain the trained rainfall, heavy-rain, heat-stress, and cyclone outputs next to the live forecast and recorded impacts."},
            {"id": "prepare", "name": "Prepare", "goal": "Build evidence-based pre-event readiness checks and positioning recommendations."},
            {"id": "respond", "name": "Respond", "goal": "Review active incidents and support officer-led response coordination."},
        ],
    }


@router.post("/run")
async def run_agents(approval: AgentRunApproval):
    for agent_id in ("predict", "prepare"):
        _require_agent_approval(agent_id, approval)
    try:
        return await run_predict_prepare_workflow(
            approval.language, lat=approval.lat, lng=approval.lng, replay_date=approval.replay_date,
        )
    except AgentConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AgentProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/run/{agent_id}")
async def run_single_agent(agent_id: Literal["predict", "prepare", "respond"], approval: AgentRunApproval):
    """Run one selected agent; each agent has an independent goal and output."""
    _require_agent_approval(agent_id, approval)
    try:
        if agent_id == "predict":
            return await run_predict_agent(
                approval.language,
                event_start=approval.event_start,
                event_end=approval.event_end,
                officer_query=approval.officer_query,
                area_query=approval.area_query,
                lat=approval.lat,
                lng=approval.lng,
                replay_date=approval.replay_date,
                provider=approval.provider,
            )
        elif agent_id == "prepare":
            return await run_prepare_agent(
                approval.language,
                approval.officer_query,
                approval.area_query,
                approval.previous_agent_output,
                approval.event_start,
                approval.event_end,
                lat=approval.lat,
                lng=approval.lng,
                replay_date=approval.replay_date,
                provider=approval.provider,
            )
        else:
            return await run_respond_agent(
                approval.language, approval.officer_query, approval.area_query, approval.previous_agent_output,
                lat=approval.lat, lng=approval.lng, replay_date=approval.replay_date,
                provider=approval.provider,
            )
    except AgentConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AgentProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/run-all")
async def run_all_agents(approval: AgentRunApproval):
    """Run Predict, Prepare, and Respond concurrently. Failures are returned per agent."""
    _require_run_all_approvals(approval)
    try:
        return await _run_all_agent_tasks(approval)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/run-all/stream")
async def run_all_agents_stream(
    confirm_google_processing: bool = False,
    confirm_groq_processing: bool = False,
    language: Literal["en", "hi", "te"] = "en",
    officer_query: Optional[str] = None,
    area_query: Optional[str] = None,
    event_start: Optional[str] = None,
    event_end: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    replay_date: Optional[str] = None,
    provider: Literal["auto", "gemini", "groq"] = "auto",
):
    """SSE stream: emit one event per agent as each finishes.

    The three agents share one trained-model snapshot and do not wait for each other's prose.
    """
    approval = AgentRunApproval(
        confirm_google_processing=confirm_google_processing,
        confirm_groq_processing=confirm_groq_processing,
        language=language,
        officer_query=officer_query,
        area_query=area_query,
        event_start=event_start,
        event_end=event_end,
        lat=lat,
        lng=lng,
        replay_date=replay_date,
        provider=provider,
    )
    _require_run_all_approvals(approval)
    try:
        forecasts = await _shared_model_forecasts(approval)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def event_generator():
        tasks = {
            "predict": asyncio.create_task(
                run_predict_agent(
                    approval.language,
                    event_start=approval.event_start,
                    event_end=approval.event_end,
                    officer_query=approval.officer_query,
                    area_query=approval.area_query,
                    model_forecasts=forecasts,
                    lat=approval.lat,
                    lng=approval.lng,
                    replay_date=approval.replay_date,
                    provider=approval.provider,
                )
            ),
            "prepare": asyncio.create_task(
                run_prepare_agent(
                    approval.language,
                    approval.officer_query,
                    approval.area_query,
                    None,
                    approval.event_start,
                    approval.event_end,
                    model_forecasts=forecasts,
                    lat=approval.lat,
                    lng=approval.lng,
                    replay_date=approval.replay_date,
                    provider=approval.provider,
                )
            ),
            "respond": asyncio.create_task(
                run_respond_agent(
                    approval.language,
                    approval.officer_query,
                    approval.area_query,
                    None,
                    model_forecasts=forecasts,
                    lat=approval.lat,
                    lng=approval.lng,
                    replay_date=approval.replay_date,
                    provider=approval.provider,
                )
            ),
        }
        pending = set(tasks.values())
        task_to_id = {task: agent_id for agent_id, task in tasks.items()}
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                agent_id = task_to_id[task]
                try:
                    result = task.result()
                    payload = {"agent": agent_id, "ok": True, "result": result}
                except BaseException as exc:
                    payload = {"agent": agent_id, "ok": False, "error": _agent_error_payload(exc)}
                yield f"data: {json.dumps(payload)}\n\n"
        yield f"data: {json.dumps({'agent': 'done', 'ok': True})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
