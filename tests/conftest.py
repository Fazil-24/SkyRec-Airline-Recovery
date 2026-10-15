from __future__ import annotations

import os

# Hermetic tests: never call Gemini or Langfuse with the developer's real .env keys (load_dotenv won't override these).
for _key in ("GEMINI_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
    os.environ[_key] = ""

import json
import shutil
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession
from mcp.client.stdio import stdio_client

from core.mcp_client import server_params
from scripts.seed import seed


@pytest.fixture(scope="session")
def seeded_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("data") / "skyrec.db"
    seed(path)
    return path


@pytest.fixture
def fresh_db(seeded_db: Path, tmp_path: Path) -> Path:
    """A private copy for tests that write (holds, vouchers)."""
    path = tmp_path / "skyrec.db"
    shutil.copy(seeded_db, path)
    return path


ToolCall = Callable[..., Coroutine[Any, Any, Any]]


class McpSession:
    """Thin test helper: call a tool and return its structured result (or raise on tool error)."""

    def __init__(self, session: ClientSession) -> None:
        self.session = session

    async def call(self, tool: str, **args: Any) -> Any:
        result = await self.session.call_tool(tool, args)
        if result.isError:
            raise ToolError(" ".join(getattr(c, "text", "") for c in result.content))
        data = result.structuredContent
        if data is None:
            data = json.loads(result.content[0].text)
        return data["result"] if isinstance(data, dict) and set(data) == {"result"} else data


class ToolError(Exception):
    pass


def open_server(name: str, db_path: Path):
    """Async context manager yielding an McpSession connected to one stdio server."""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _cm():
        async with stdio_client(server_params(name, db_path)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield McpSession(session)

    return _cm()
