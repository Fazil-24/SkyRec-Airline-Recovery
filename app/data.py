"""One data model for the UI, whether it reads a live run (checkpoints + ledger + log) or the Replay snapshot."""

from __future__ import annotations

import asyncio
import gzip
import json
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any

import pandas as pd

from agents.approval import build_batches
from agents.runner import read_state
from core.config import get_settings
from core.ledger import Ledger
from core.metrics import RunMetrics, load
from core.snapshot import from_jsonable, read_gz

DEMO = get_settings().runs_dir / "demo"


@dataclass
class RunView:
    run_id: str
    state: dict[str, Any]
    interrupt: dict[str, Any] | None
    ledger: pd.DataFrame
    events: list[dict[str, Any]]
    metrics: RunMetrics | None = None
    baseline: RunMetrics | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def plans(self) -> dict[str, Any]:
        return self.state.get("plans") or {}

    @cached_property
    def batches(self) -> dict[str, Any]:
        """Existing batches plus those the paused approval step is presenting (same deterministic function)."""
        existing = self.state.get("batches") or {}
        return {**existing, **build_batches(self.plans, existing)}


def ledger_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if not df.empty:
        df["created_at"] = pd.to_datetime(df["created_at"], utc=True, format="ISO8601")
        df = df.sort_values("created_at", kind="stable").reset_index(drop=True)
    return df


def load_demo(stage: str) -> RunView:
    """stage = 'paused' (first approval queue) or 'final' (after approvals, extension and comms)."""
    snap = read_gz(DEMO / f"{stage}.json.gz")
    meta = json.loads((DEMO / "meta.json").read_text(encoding="utf-8"))
    with gzip.open(DEMO / "events.json.gz", "rt", encoding="utf-8") as f:
        events = json.load(f)
    baseline = DEMO / "baseline.json"
    return RunView(
        run_id=meta["source_run"],
        state=from_jsonable(snap["state"]),
        interrupt=snap.get("interrupt"),
        ledger=ledger_frame(read_gz(DEMO / "ledger.json.gz")),
        events=events,
        metrics=load(DEMO),
        baseline=RunMetrics.model_validate_json(baseline.read_text(encoding="utf-8")) if baseline.exists() else None,
        meta=meta,
    )


def load_live(run_id: str) -> RunView:
    s = get_settings()
    run_dir = s.runs_dir / run_id
    state, payload = asyncio.run(read_state(run_id)) if (run_dir / "checkpoints.db").exists() else ({}, None)
    ledger = Ledger(s.runs_dir, run_id)
    rows = [d.model_dump(mode="json") for d in ledger.for_run()]
    ledger.close()
    log = run_dir / "run.log.jsonl"
    events = (
        [
            e
            for line in log.read_text(encoding="utf-8").splitlines()
            if (e := json.loads(line)).get("event") in ("step_start", "step_end", "llm_call")
        ]
        if log.exists()
        else []
    )
    base = sorted(d for d in s.runs_dir.glob("baseline-*") if (d / "metrics.json").exists())
    return RunView(
        run_id=run_id,
        state=state,
        interrupt=payload,
        ledger=ledger_frame(rows),
        events=events,
        metrics=load(run_dir),
        baseline=load(base[-1]) if base else None,
    )


def live_runs() -> list[str]:
    runs = get_settings().runs_dir
    found = [
        d for prefix in ("skyrec-", "offline-") for d in runs.glob(f"{prefix}*") if (d / "checkpoints.db").exists()
    ]
    return [d.name for d in sorted(found, key=lambda d: d.stat().st_mtime, reverse=True)]


def timeline(view: RunView) -> pd.DataFrame:
    """One row per completed step: when, which agent, how long, what it decided (from the ledger)."""
    led = view.ledger
    rows, starts = [], {}
    sup = led[led.agent == "supervisor"].reset_index(drop=True) if not led.empty else led
    sup_i = 0
    for e in view.events:
        ts = datetime.fromisoformat(e["timestamp"])
        if e["event"] == "step_start":
            starts[e.get("agent")] = ts
            continue
        if e["event"] != "step_end":
            continue
        agent, start = e.get("agent"), starts.get(e.get("agent"), ts)
        if agent == "supervisor":
            if sup_i < len(sup):
                r = sup.iloc[sup_i]
                text = f"{r.decision} — {r.rationale}"
                by = r.decided_by
                sup_i += 1
            else:
                text, by = f"Next: {e.get('next_step')}", "rules"
        else:
            window = led[
                (led.agent == agent) & (led.created_at >= pd.Timestamp(start)) & (led.created_at <= pd.Timestamp(ts))
            ]
            counts = window.decided_by.value_counts().to_dict() if not window.empty else {}
            summary = window[window.subject == "run"].rationale.tolist() if agent == "impact" else []
            text = f"{len(window)} decision{'s' if len(window) != 1 else ''}: " + ", ".join(
                f"{v} by {k}" for k, v in counts.items()
            )
            if summary:
                text += " — " + summary[-1]
            by = "llm" if counts.get("llm") else ("human" if counts.get("human") else "rules")
        rows.append(
            {
                "time": ts,
                "agent": agent,
                "seconds": round(e.get("latency_ms", 0) / 1000, 1),
                "decided_by": by,
                "what happened": text,
            }
        )
    return pd.DataFrame(rows)


def first_approval_index(events: list[dict[str, Any]]) -> int:
    """Index of the first approval step_start: where the replay pauses for the duty manager."""
    return next(
        (i for i, e in enumerate(events) if e["event"] == "step_start" and e.get("agent") == "approval"), len(events)
    )


def demo_available() -> bool:
    return (DEMO / "paused.json.gz").exists()


def runs_dir() -> Path:
    return get_settings().runs_dir
