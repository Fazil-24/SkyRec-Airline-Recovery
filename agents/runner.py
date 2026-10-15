"""Run lifecycle: per-run folder and DB copy (D-017), MCP sessions, checkpointer, stream / resume."""

from __future__ import annotations

import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiosqlite
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from agents.state import RunContext, RunState
from agents.supervisor import build_graph
from core import models
from core.config import get_settings
from core.ledger import Ledger
from core.llm import LLM
from core.logging import start_run_log
from core.toolbox import Toolbox

# Explicit allow-list for checkpoint deserialisation: only our own Pydantic state models.
SERDE = JsonPlusSerializer(
    allowed_msgpack_modules=[
        ("core.models", name)
        for name, obj in vars(models).items()
        if isinstance(obj, type) and obj.__module__ == "core.models"
    ]
)


def new_run_id(mode: str = "skyrec") -> str:
    return f"{mode}-{datetime.now():%Y%m%d-%H%M%S}"


@dataclass
class RunHandle:
    graph: Any
    config: dict[str, Any]
    context: RunContext

    async def stream(self, resume: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        """Yield {node: update} chunks until the run ends or pauses at the approval interrupt."""
        payload = Command(resume=resume) if resume is not None else {"run_id": self.context.run_id}
        async for chunk in self.graph.astream(payload, self.config, context=self.context, stream_mode="updates"):
            yield chunk

    async def state(self) -> RunState:
        return (await self.graph.aget_state(self.config)).values

    async def pending_interrupt(self) -> dict[str, Any] | None:
        snap = await self.graph.aget_state(self.config)
        for task in snap.tasks:
            for intr in task.interrupts:
                return intr.value
        return None


@asynccontextmanager
async def open_run(run_id: str, llm: LLM) -> AsyncIterator[RunHandle]:
    s = get_settings()
    run_dir = s.runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    db = run_dir / "skyrec.db"
    if not db.exists():
        shutil.copy(s.db_path, db)
    ledger = Ledger(s.runs_dir, run_id)
    start_run_log(run_id, run_dir)
    try:
        async with aiosqlite.connect(run_dir / "checkpoints.db") as conn, Toolbox.open(db) as box:
            saver = AsyncSqliteSaver(conn, serde=SERDE)
            ctx = RunContext(run_id=run_id, run_dir=run_dir, toolbox=box, llm=llm, ledger=ledger)
            graph = build_graph().compile(checkpointer=saver)
            yield RunHandle(
                graph=graph, config={"configurable": {"thread_id": run_id}, "recursion_limit": 500}, context=ctx
            )
    finally:
        ledger.close()


@asynccontextmanager
async def open_readonly(run_id: str) -> AsyncIterator[Any]:
    """Graph + checkpointer only (no MCP servers): for reading state and history in the UI."""
    path = get_settings().runs_dir / run_id / "checkpoints.db"
    async with aiosqlite.connect(path) as conn:
        graph = build_graph().compile(checkpointer=AsyncSqliteSaver(conn, serde=SERDE))
        yield graph, {"configurable": {"thread_id": run_id}}


async def read_state(run_id: str) -> tuple[RunState, dict[str, Any] | None]:
    """Latest state of a run and its pending approval payload (None if not paused)."""
    async with open_readonly(run_id) as (graph, config):
        snap = await graph.aget_state(config)
        payload = next((i.value for t in snap.tasks for i in t.interrupts), None)
        return snap.values, payload


async def first_pause(run_id: str) -> tuple[RunState, dict[str, Any]] | None:
    """State at the run's first approval interrupt (the moment the duty manager first sees the queue)."""
    async with open_readonly(run_id) as (graph, config):
        first = None
        async for snap in graph.aget_state_history(config):  # newest first
            payload = next((i.value for t in snap.tasks for i in t.interrupts), None)
            if payload is not None:
                first = (snap.values, payload)
        return first
