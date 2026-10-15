"""Live mode: run or resume the graph in a background thread so the Streamlit UI stays responsive.

Progress is not passed through the thread: the UI polls the run's JSON log and ledger, the same sources it uses for
finished runs and for Replay mode.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from typing import Any

from agents.runner import new_run_id, open_run
from core.llm import make_llm


@dataclass
class Job:
    run_id: str
    status: str = "running"  # running | paused | done | error
    error: str | None = None
    thread: threading.Thread | None = field(default=None, repr=False)


_JOBS: dict[str, Job] = {}


def get(run_id: str) -> Job | None:
    return _JOBS.get(run_id)


def busy() -> bool:
    return any(j.status == "running" for j in _JOBS.values())


def start(run_id: str | None = None, resume: dict[str, Any] | None = None, offline: bool = False) -> Job:
    job = Job(run_id or new_run_id("offline" if offline else "skyrec"))
    _JOBS[job.run_id] = job

    async def go() -> None:
        async with open_run(job.run_id, make_llm(offline=offline)) as run:
            async for _ in run.stream(resume):
                pass
            job.status = "paused" if await run.pending_interrupt() else "done"

    def target() -> None:
        try:
            asyncio.run(go())
        except Exception as exc:  # surfaced in the UI, never swallowed
            job.status, job.error = "error", f"{type(exc).__name__}: {exc}"

    job.thread = threading.Thread(target=target, name=f"skyrec-{job.run_id}", daemon=True)
    job.thread.start()
    return job
