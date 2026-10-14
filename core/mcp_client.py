"""How agents reach data: stdio MCP servers, launched as subprocesses of this Python interpreter."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from mcp import StdioServerParameters

from core.config import REPO_ROOT, get_settings

SERVERS = ("ops_data", "bookings", "hotels")


def _env(db_path: Path | None) -> dict[str, str]:
    return {"SKYREC_DB_PATH": str(db_path or get_settings().db_path), "PYTHONIOENCODING": "utf-8"}


def server_params(name: str, db_path: Path | None = None) -> StdioServerParameters:
    """Parameters for the low-level `mcp` stdio client."""
    return StdioServerParameters(
        command=sys.executable, args=["-m", f"mcp_servers.{name}"], env=_env(db_path), cwd=str(REPO_ROOT)
    )


def connections(db_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Connection map for langchain_mcp_adapters.client.MultiServerMCPClient."""
    return {
        name: {
            "transport": "stdio",
            "command": sys.executable,
            "args": ["-m", f"mcp_servers.{name}"],
            "env": _env(db_path),
            "cwd": str(REPO_ROOT),
        }
        for name in SERVERS
    }
