"""Test doubles."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from pydantic import BaseModel

from core.llm import LLMResult, LLMUnavailable, ToolBridge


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
