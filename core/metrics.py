"""Run metrics for the Value comparison (SkyRec vs baseline). Built from the ledger and the per-run JSON log."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from core.models import Decision, Plan
from core.scenario import to_gst

NOTICE_RECEIVED = to_gst("2026-09-02T05:20:00+04:00")  # when ops control received NOTAM A2240/26
HIGH_PRIORITY_TIERS = (1, 2, 3)  # minors, assistance, long-haul connections


class RunMetrics(BaseModel):
    run_id: str
    mode: Literal["skyrec", "baseline"]
    label: str
    pnrs: int
    passengers: int
    high_priority_pnrs: int
    minutes_to_high_priority_plans: float | None
    minutes_to_all_plans: float | None
    share_planned_before_departure: float
    llm_calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    escalations: int
    passengers_recovered: int
    cost_per_recovered_pax_usd: float | None
    care_cost_aed: int = 0
    notes: str = ""


def llm_usage(run_dir: Path) -> dict[str, float]:
    """Count real model calls from the run's JSON log (works across paused/resumed processes)."""
    calls = tokens_in = tokens_out = 0
    cost = 0.0
    log = run_dir / "run.log.jsonl"
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e.get("event") == "llm_call":
                calls += 1
                tokens_in += e.get("tokens_in", 0)
                tokens_out += e.get("tokens_out", 0)
                cost += e.get("cost_usd", 0.0)
    return {"calls": calls, "tokens_in": tokens_in, "tokens_out": tokens_out, "cost": cost}


def plan_times(plans: dict[str, Plan], ledger: list[Decision]) -> dict[str, timedelta]:
    """Elapsed time from run start until each booking first had a rebooking decision."""
    start = min(d.created_at for d in ledger)
    first: dict[str, datetime] = {}
    for d in ledger:
        if d.agent == "rebooking" and d.subject in plans and d.subject not in first:
            first[d.subject] = d.created_at
    return {k: t - start for k, t in first.items()}


def summarise(
    run_id: str,
    mode: Literal["skyrec", "baseline"],
    label: str,
    plans: dict[str, Plan],
    elapsed: dict[str, timedelta],
    usage: dict[str, float],
    escalations: int,
    notes: str = "",
) -> RunMetrics:
    """Shared maths for both modes. `elapsed` = time after the NOTAM until each booking had a plan."""

    def minutes(keys: list[str]) -> float | None:
        times = [elapsed[k] for k in keys if k in elapsed]
        return round(max(times).total_seconds() / 60, 1) if times and len(times) == len(keys) else None

    high = [k for k, p in plans.items() if p.priority.tier in HIGH_PRIORITY_TIERS]
    before = sum(1 for k, p in plans.items() if k in elapsed and NOTICE_RECEIVED + elapsed[k] < to_gst(p.original_dep))
    recovered = sum(p.party_size for p in plans.values() if p.assignments)
    return RunMetrics(
        run_id=run_id,
        mode=mode,
        label=label,
        pnrs=len(plans),
        passengers=sum(p.party_size for p in plans.values()),
        high_priority_pnrs=len(high),
        minutes_to_high_priority_plans=minutes(high),
        minutes_to_all_plans=minutes(list(plans)),
        share_planned_before_departure=round(before / len(plans), 3) if plans else 0.0,
        llm_calls=int(usage["calls"]),
        tokens_in=int(usage["tokens_in"]),
        tokens_out=int(usage["tokens_out"]),
        cost_usd=round(usage["cost"], 4),
        escalations=escalations,
        passengers_recovered=recovered,
        cost_per_recovered_pax_usd=round(usage["cost"] / recovered, 5) if recovered else None,
        care_cost_aed=sum(p.care_cost_aed for p in plans.values()),
        notes=notes,
    )


def skyrec_metrics(run_id: str, run_dir: Path, plans: dict[str, Plan], ledger: list[Decision]) -> RunMetrics:
    m = summarise(
        run_id,
        "skyrec",
        "measured",
        plans,
        plan_times(plans, ledger),
        llm_usage(run_dir),
        escalations=sum(1 for p in plans.values() if p.escalations),
        notes="Time to plan, measured from run start; human approval time is excluded for both modes.",
    )
    save(m, run_dir)
    return m


def save(m: RunMetrics, run_dir: Path) -> None:
    (run_dir / "metrics.json").write_text(m.model_dump_json(indent=2), encoding="utf-8")


def load(run_dir: Path) -> RunMetrics | None:
    p = run_dir / "metrics.json"
    return RunMetrics.model_validate_json(p.read_text(encoding="utf-8")) if p.exists() else None
