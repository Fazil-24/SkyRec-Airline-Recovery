"""Agents' only route to data: one MCP stdio session per server for the duration of a run."""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import stdio_client

from core.logging import log
from core.mcp_client import SERVERS, server_params


class ToolCallError(Exception):
    pass


class FastClientSession(ClientSession):
    """Skips the client's jsonschema re-validation of structured results (~20 ms per call on large lists).
    Results are still validated: agents load every result into the same Pydantic models the servers emit.
    Relies on a private hook of mcp 1.x, which is pinned (<2) in pyproject.toml."""

    async def _validate_tool_result(self, name: str, result: Any) -> None:
        return None


# Per-call MCP overhead (~15 ms on stdio) dominates the 1 ms queries, so busy servers run as small process pools.
POOL = {"ops_data": 1, "bookings": 3, "hotels": 2}


@dataclass
class Toolbox:
    sessions: dict[str, list[ClientSession]]
    owner: dict[str, str]  # tool name -> server name
    schemas: dict[str, dict[str, Any]]  # tool name -> {description, inputSchema}
    calls: Counter[str] = field(default_factory=Counter)
    latency_ms: Counter[str] = field(default_factory=Counter)

    @classmethod
    @asynccontextmanager
    async def open(cls, db_path: Path) -> AsyncIterator[Toolbox]:
        async with AsyncExitStack() as stack:
            sessions, owner, schemas = {}, {}, {}
            for name in SERVERS:
                for _ in range(POOL.get(name, 1)):
                    read, write = await stack.enter_async_context(stdio_client(server_params(name, db_path)))
                    session = await stack.enter_async_context(FastClientSession(read, write))
                    await session.initialize()
                    sessions.setdefault(name, []).append(session)
                for tool in (await sessions[name][0].list_tools()).tools:
                    owner[tool.name] = name
                    schemas[tool.name] = {"description": tool.description or "", "inputSchema": tool.inputSchema}
            yield cls(sessions, owner, schemas)

    async def call(self, tool: str, **args: Any) -> Any:
        started = time.perf_counter()
        pool = self.sessions[self.owner[tool]]
        result = await pool[self.calls[tool] % len(pool)].call_tool(tool, args)
        self.calls[tool] += 1
        ms = int((time.perf_counter() - started) * 1000)
        self.latency_ms[tool] += ms
        log.info("tool_call", tool=tool, server=self.owner[tool], latency_ms=ms, ok=not result.isError)
        if result.isError:
            raise ToolCallError(" ".join(getattr(c, "text", "") for c in result.content))
        data = result.structuredContent
        if data is None:
            data = json.loads(result.content[0].text)
        return data["result"] if isinstance(data, dict) and set(data) == {"result"} else data

    async def map(self, tool: str, arg_list: list[dict[str, Any]], limit: int = 8) -> list[Any]:
        """Call one tool for many argument sets with bounded concurrency; errors are returned, not raised."""
        sem = asyncio.Semaphore(limit)

        async def one(args: dict[str, Any]) -> Any:
            async with sem:
                try:
                    return await self.call(tool, **args)
                except ToolCallError as exc:
                    return exc

        return await asyncio.gather(*(one(a) for a in arg_list))

    def bridge(self, tools: list[str], on_result: Callable[[str, Any], None] | None = None) -> ToolBridge:
        """Expose a read-only subset of tools to the LLM for function calling."""
        return ToolBridge(self, tools, on_result)


class ToolBridge:
    def __init__(self, box: Toolbox, tools: list[str], on_result: Callable[[str, Any], None] | None = None) -> None:
        self.box = box
        self.on_result = on_result
        self.declarations = [
            {
                "name": t,
                "description": box.schemas[t]["description"],
                "parameters_json_schema": box.schemas[t]["inputSchema"],
            }
            for t in tools
        ]
        self.allowed = set(tools)

    async def call(self, name: str, args: dict[str, Any]) -> Any:
        if name not in self.allowed:
            raise ToolCallError(f"tool {name} is not available to this agent")
        result = await self.box.call(name, **args)
        if self.on_result:
            self.on_result(name, result)
        return result
