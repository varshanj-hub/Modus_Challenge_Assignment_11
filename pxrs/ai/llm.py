"""LLM adapter. The only module that talks to a model provider.

Swapping provider is a change to LLM_PROVIDER in the environment. If a free tier
becomes paid or unavailable, OllamaAdapter runs the same contract locally with
no other code change — which is the contingency answer the brief asks for.

The contract is deliberately narrow: give it a schema and some text, get back
validated structured output. Nothing above this layer writes a prompt string.
"""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from typing import Type, TypeVar

from pydantic import BaseModel, ValidationError

from pxrs.config import get_settings

T = TypeVar("T", bound=BaseModel)

MAX_ATTEMPTS = 3


class LLMError(RuntimeError):
    pass


class LLMAdapter(ABC):
    """Implement this to add a provider."""

    name: str = "base"

    @abstractmethod
    def complete(self, system: str, user: str) -> tuple[str, dict]:
        """Return (text, usage_metadata)."""

    def extract(self, schema: Type[T], system: str, user: str) -> T:
        """Structured extraction with retry on parse failure.

        Parse failures are fed back to the model as an error message rather than
        discarded, which recovers most malformed responses on the second attempt.
        """
        last_error: str | None = None
        for attempt in range(MAX_ATTEMPTS):
            prompt = user
            if last_error:
                prompt = (
                    f"{user}\n\nYour previous response failed validation with:\n"
                    f"{last_error}\nReturn only valid JSON matching the schema."
                )
            text, _ = self.complete(system, prompt)
            try:
                return schema.model_validate_json(_strip_fences(text))
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = str(exc)[:500]
        raise LLMError(f"extraction failed after {MAX_ATTEMPTS} attempts: {last_error}")

    def verify(self, question: str, context: str) -> bool | None:
        """Yes/no judgement used by the resolver. None when the model is unsure."""
        text, _ = self.complete(
            "Answer with exactly one word: yes, no, or unsure.",
            f"{question}\n\n{context}",
        )
        answer = text.strip().lower()
        if answer.startswith("yes"):
            return True
        if answer.startswith("no"):
            return False
        return None


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0]
    return text.strip()


class GeminiAdapter(LLMAdapter):
    name = "gemini"
    BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, model: str, api_key: str, timeout: float = 30.0):
        import httpx

        if not api_key:
            raise LLMError("LLM_API_KEY is not set")
        self._model = model
        self._key = api_key
        self._client = httpx.Client(timeout=timeout)

    def complete(self, system: str, user: str) -> tuple[str, dict]:
        started = time.perf_counter()
        response = self._client.post(
            f"{self.BASE}/{self._model}:generateContent",
            params={"key": self._key},
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0.1},
            },
        )
        response.raise_for_status()
        payload = response.json()
        try:
            text = payload["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"unexpected response shape: {payload}") from exc

        usage = payload.get("usageMetadata", {})
        usage["latency_ms"] = int((time.perf_counter() - started) * 1000)
        usage["model"] = self._model
        return text, usage


class GroqAdapter(LLMAdapter):
    """Groq. OpenAI-compatible chat completions, free tier, very fast.

    Added when Google moved new API keys to the Interactions API and refused
    generateContent calls mid-build. Swapping provider touched this file only,
    which is the whole point of the adapter boundary.
    """

    name = "groq"
    BASE = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, model: str, api_key: str, timeout: float = 60.0):
        if not api_key:
            raise LLMError("LLM_API_KEY is not set")

        import httpx

        self._model = model
        self._client = httpx.Client(
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )

    def complete(self, system: str, user: str) -> tuple[str, dict]:
        started = time.perf_counter()
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.1,
        }

        # Free tiers rate-limit aggressively. Respect Retry-After rather than
        # hammering, so a bulk classification run degrades instead of failing.
        # A daily-quota exhaustion (TPD) is a different failure mode from a
        # short-lived per-minute burst: no amount of retrying within a demo's
        # time budget will succeed, so it fails immediately instead of
        # burning up to 4 x 30s = two minutes finding that out the hard way -
        # measured live during verification (see VERIFICATION_REPORT.md).
        for attempt in range(4):
            response = self._client.post(self.BASE, json=payload)
            if response.status_code == 429:
                if "tokens per day" in response.text.lower():
                    raise LLMError(
                        f"groq daily token quota exhausted: {response.text[:400]}"
                    )
                wait = float(response.headers.get("retry-after", 2 ** attempt))
                time.sleep(min(wait, 30))
                continue
            break

        if response.status_code >= 400:
            raise LLMError(
                f"groq {response.status_code}: {response.text[:400]}"
            )

        body = response.json()
        try:
            text = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"unexpected response shape: {body}") from exc

        usage = body.get("usage", {})
        return text, {
            "model": self._model,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "promptTokenCount": usage.get("prompt_tokens"),
            "candidatesTokenCount": usage.get("completion_tokens"),
        }


class OllamaAdapter(LLMAdapter):
    """Local fallback. Same contract, no external dependency."""

    name = "ollama"

    def __init__(self, model: str = "llama3.1",
                 host: str = "http://localhost:11434", timeout: float = 120.0):
        import httpx

        self._model = model
        self._host = host
        self._client = httpx.Client(timeout=timeout)

    def complete(self, system: str, user: str) -> tuple[str, dict]:
        started = time.perf_counter()
        response = self._client.post(
            f"{self._host}/api/chat",
            json={
                "model": self._model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "stream": False,
                "options": {"temperature": 0.1},
            },
        )
        response.raise_for_status()
        payload = response.json()
        return payload["message"]["content"], {
            "model": self._model,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }


_REGISTRY: dict[str, type[LLMAdapter]] = {
    "gemini": GeminiAdapter,
    "groq": GroqAdapter,
    "ollama": OllamaAdapter,
}

_instance: LLMAdapter | None = None


def get_llm() -> LLMAdapter:
    global _instance
    if _instance is not None:
        return _instance

    settings = get_settings()
    provider = settings.llm_provider.lower()
    if provider not in _REGISTRY:
        raise LLMError(f"unknown provider '{provider}'; "
                       f"available: {sorted(_REGISTRY)}")

    if provider == "ollama":
        _instance = OllamaAdapter(model=settings.llm_model)
    else:
        _instance = _REGISTRY[provider](
            model=settings.llm_model,
            api_key=settings.llm_api_key or "",
            timeout=settings.request_timeout,
        )
    return _instance