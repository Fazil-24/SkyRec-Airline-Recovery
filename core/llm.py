"""The only module that calls Gemini (D-003).

Structured output via JSON schema -> Pydantic, one retry with the validation error fed back, exponential backoff on
429/5xx/timeouts, a hard per-call timeout, a concurrency cap, an optional MCP tool-calling loop, and token/cost capture.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol

import yaml
from pydantic import BaseModel, ValidationError

from core.config import REPO_ROOT, Settings, get_settings

RETRYABLE = {408, 429, 500, 502, 503, 504}


class LLMUnavailable(Exception):
    """Raised when no valid answer could be obtained. Agents catch this and fall back to rules."""


@dataclass
class LLMResult[T: BaseModel]:
    value: T
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    tool_calls: list[str] = field(default_factory=list)


class ToolBridge(Protocol):
    """MCP tools offered to the model: JSON-schema declarations plus an executor."""

    declarations: list[dict[str, Any]]

    async def call(self, name: str, args: dict[str, Any]) -> Any: ...


class LLM(Protocol):
    async def generate[T: BaseModel](
        self, *, system: str, prompt: str, schema: type[T], lite: bool = False, tools: ToolBridge | None = None
    ) -> LLMResult[T]: ...


@lru_cache(maxsize=1)
def _prices() -> dict[str, Any]:
    return yaml.safe_load((REPO_ROOT / "config" / "pricing.yaml").read_text(encoding="utf-8"))


def estimate_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    """USD estimate from config/pricing.yaml (labelled as an estimate everywhere it is shown)."""
    p = _prices()["models"].get(model, _prices()["default"])
    return round(tokens_in * p["input"] / 1e6 + tokens_out * p["output"] / 1e6, 6)


class GeminiLLM:
    def __init__(self, settings: Settings | None = None, max_tool_rounds: int = 4) -> None:
        from google import genai
        from google.genai import types

        self.s = settings or get_settings()
        if not self.s.gemini_api_key:
            raise LLMUnavailable("GEMINI_API_KEY is not set")
        self.types = types
        self.client = genai.Client(
            api_key=self.s.gemini_api_key, http_options=types.HttpOptions(timeout=int(self.s.gemini_timeout_s * 1000))
        )
        self.sem = asyncio.Semaphore(self.s.gemini_max_concurrency)
        self.max_tool_rounds = max_tool_rounds

    async def generate[T: BaseModel](
        self, *, system: str, prompt: str, schema: type[T], lite: bool = False, tools: ToolBridge | None = None
    ) -> LLMResult[T]:
        t = self.types
        model = self.s.gemini_model_lite if lite else self.s.gemini_model
        contents: list[Any] = [t.Content(role="user", parts=[t.Part(text=prompt)])]
        usage = {"in": 0, "out": 0}
        called: list[str] = []
        started = time.perf_counter()
        base = {"system_instruction": system, "thinking_config": t.ThinkingConfig(thinking_level=t.ThinkingLevel.LOW)}

        async with self.sem:
            if tools and tools.declarations:  # tool loop: the model may look things up before answering
                decls = [t.FunctionDeclaration(**d) for d in tools.declarations]
                cfg = t.GenerateContentConfig(**base, tools=[t.Tool(function_declarations=decls)])
                for _ in range(self.max_tool_rounds):
                    resp = await self._call(model, contents, cfg, usage)
                    calls = resp.function_calls or []
                    if not calls:
                        break
                    contents.append(resp.candidates[0].content)
                    parts = []
                    for fc in calls:
                        called.append(fc.name)
                        try:
                            out = {"result": await tools.call(fc.name, dict(fc.args or {}))}
                        except Exception as exc:  # tool errors go back to the model, not up the stack
                            out = {"error": str(exc)}
                        parts.append(
                            t.Part.from_function_response(
                                name=fc.name, response=json.loads(json.dumps(out, default=str))
                            )
                        )
                    contents.append(t.Content(role="user", parts=parts))
                contents.append(t.Content(role="user", parts=[t.Part(text="Now give your final answer as JSON.")]))

            cfg = t.GenerateContentConfig(
                **base, response_mime_type="application/json", response_json_schema=schema.model_json_schema()
            )
            for attempt in range(2):
                resp = await self._call(model, contents, cfg, usage)
                try:
                    value = schema.model_validate_json(resp.text or "")
                    break
                except ValidationError as exc:
                    if attempt == 1:
                        raise LLMUnavailable(f"invalid output after retry: {exc.error_count()} errors") from exc
                    contents.append(resp.candidates[0].content)
                    contents.append(
                        t.Content(
                            role="user",
                            parts=[
                                t.Part(
                                    text=(
                                        f"Your JSON failed validation:\n{exc}\nReturn corrected JSON only, matching the schema."
                                    )
                                )
                            ],
                        )
                    )

        return LLMResult(
            value=value,
            model=model,
            tokens_in=usage["in"],
            tokens_out=usage["out"],
            latency_ms=int((time.perf_counter() - started) * 1000),
            cost_usd=estimate_cost(model, usage["in"], usage["out"]),
            tool_calls=called,
        )

    async def _call(self, model: str, contents: list[Any], cfg: Any, usage: dict[str, int]) -> Any:
        from google.genai import errors

        last: Exception | None = None
        for attempt in range(self.s.gemini_max_retries + 1):
            try:
                resp = await asyncio.wait_for(
                    self.client.aio.models.generate_content(model=model, contents=contents, config=cfg),
                    timeout=self.s.gemini_timeout_s,
                )
                u = resp.usage_metadata
                if u:
                    usage["in"] += u.prompt_token_count or 0
                    usage["out"] += (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
                return resp
            except errors.APIError as exc:
                if exc.code not in RETRYABLE:
                    raise LLMUnavailable(f"Gemini error {exc.code}: {exc.message}") from exc
                last = exc
            except (TimeoutError, OSError) as exc:
                last = exc
            await asyncio.sleep(min(30.0, 2**attempt + random.random()))
        raise LLMUnavailable(f"Gemini unavailable after retries: {last}")


class OfflineLLM:
    """No model available (no key, or forced). Every call fails, so every agent takes its rules fallback."""

    async def generate(self, **_: Any) -> LLMResult[Any]:
        raise LLMUnavailable("offline mode")


class ScriptedLLM:
    """Test double: responders keyed by schema class name return a model instance (or raise)."""

    def __init__(self, responders: dict[str, Callable[[str], BaseModel | Awaitable[BaseModel]]]) -> None:
        self.responders = responders
        self.calls: list[tuple[str, str]] = []

    async def generate[T: BaseModel](
        self, *, system: str, prompt: str, schema: type[T], lite: bool = False, tools: ToolBridge | None = None
    ) -> LLMResult[T]:
        self.calls.append((schema.__name__, prompt))
        fn = self.responders.get(schema.__name__)
        if fn is None:
            raise LLMUnavailable(f"no scripted response for {schema.__name__}")
        value = fn(prompt)
        if asyncio.iscoroutine(value):
            value = await value
        return LLMResult(value=value, model="scripted", tokens_in=len(prompt) // 4, tokens_out=50)


def make_llm(offline: bool = False) -> LLM:
    if offline or get_settings().replay_only:
        return OfflineLLM()
    return GeminiLLM()
