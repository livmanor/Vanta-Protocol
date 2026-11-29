"""One place that decides which LLM provider answers an agent, with fallback.

Gemini and Groq both return the same pydantic schemas. An agent asks for a
preferred provider; if it is not configured or it fails (quota, 5xx, bad JSON,
retired model), the other one is tried. The provider that actually answered is
returned so the UI never claims the wrong one.
"""
import logging
from contextvars import ContextVar
from typing import Literal, Type, TypeVar

from pydantic import BaseModel

from backend.agents import gemini as _gemini
from backend.agents import groq as _groq
from backend.agents.gemini import AgentConfigurationError, AgentProviderError
from backend.config import settings

T = TypeVar("T", bound=BaseModel)
logger = logging.getLogger("vanta.agents.llm")

Provider = Literal["auto", "gemini", "groq"]
# Providers the officer has consented to for the current request. None means no restriction.
allowed_providers: ContextVar[set | None] = ContextVar("allowed_providers", default=None)
DEFAULT_PROVIDER = {"predict": "groq", "prepare": "gemini", "respond": "gemini"}


def provider_label(name: str) -> str:
    if name == "gemini":
        return f"Google Gemini ({_gemini.model_used()})"
    return f"Groq ({settings.GROQ_MODEL})"


def configured_providers() -> list[str]:
    found = []
    if _gemini.is_configured():
        found.append("gemini")
    if _groq.is_configured():
        found.append("groq")
    return found


def provider_order(agent: str, requested: str | None) -> list[str]:
    first = requested if requested in ("gemini", "groq") else DEFAULT_PROVIDER.get(agent, "gemini")
    second = "groq" if first == "gemini" else "gemini"
    return [first, second]


async def generate_with_provider(
    agent: str,
    requested: str | None,
    system_instruction: str,
    context: str,
    schema: Type[T],
) -> tuple[T, str]:
    available = set(configured_providers())
    allowed = allowed_providers.get()
    if allowed is not None:
        available &= allowed
    if not available:
        raise AgentConfigurationError(
            "No AI provider is configured. Set GEMINI_API_KEY and/or GROQ_API_KEY in the backend .env and restart."
        )
    failures: list[str] = []
    for name in provider_order(agent, requested):
        if name not in available:
            continue
        try:
            fn = _gemini.generate_structured if name == "gemini" else _groq.generate_structured
            output = await fn(system_instruction, context, schema)
            return output, provider_label(name)
        except AgentProviderError as exc:
            logger.warning("%s agent: %s failed (%s)", agent, name, exc)
            failures.append(f"{name}: {exc}")
    raise AgentProviderError("; ".join(failures) or "No provider returned a result.")
