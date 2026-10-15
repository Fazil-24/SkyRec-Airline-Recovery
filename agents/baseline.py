"""Baseline for the Value tab (SIMULATION): one booking at a time, in file order, no prioritisation, the LLM on
every booking. A sample of real Gemini calls is measured and extrapolated to the full workload.

    make baseline  [ARGS="--sample 30"]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import statistics
import sys
import time
from datetime import timedelta

from pydantic import BaseModel

from agents.sensing import parse_notam
from agents.state import prompt
from core.config import get_settings
from core.ledger import Ledger
from core.llm import LLM, LLMUnavailable, make_llm
from core.logging import start_run_log
from core.metrics import load, save, summarise
from core.models import Flight, Passenger, Plan, RebookingOption
from core.scenario import iso
from core.scoring import assess
from core.toolbox import Toolbox


class BaselineChoice(BaseModel):
    flight_no: str | None
    escalate: bool
    care: str
    rationale: str


async def run_baseline(run_id: str, llm: LLM, sample: int = 30) -> dict:
    s = get_settings()
    run_dir = s.runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    db = run_dir / "skyrec.db"
    shutil.copy(s.db_path, db)
    start_run_log(run_id, run_dir)
    ledger = Ledger(s.runs_dir, run_id)
    async with Toolbox.open(db) as box:
        event = next(e for n in await box.call("get_closure_notices") if (e := parse_notam(n)))
        flights = [
            Flight(**f)
            for f in await box.call("list_flights", airport="AUH", start=iso(event.start), end=iso(event.end))
        ]
        plans: dict[str, Plan] = {}
        party: dict[str, list[Passenger]] = {}
        for f in flights:  # file order: by departure, then PNR as stored. No prioritisation.
            for p in await box.call("list_passengers", flight_no=f.flight_no):
                party.setdefault(p["pnr"], []).append(Passenger(**p))
            for k, pax in party.items():
                if k not in plans:
                    plans[k] = Plan(
                        pnr=k,
                        original_flight=f.flight_no,
                        original_dep=f.dep,
                        destination=f.destination,
                        party_size=len(pax),
                        cabin=pax[0].cabin,
                        language=pax[0].language,
                        priority=assess(pax, f.haul),
                    )  # measured for the metric only, not used to order

        order = list(plans)
        per_pnr, escalated, costs, tokens = [], 0, [], [0, 0]
        for k in order[:sample]:
            started = time.perf_counter()
            opts = [
                RebookingOption(**o)
                for o in await box.call(
                    "find_rebooking_options",
                    pnr=k,
                    earliest=iso(event.end),
                    latest=iso(event.end + timedelta(hours=24)),
                )
            ]
            case = {
                "cabin": plans[k].cabin,
                "original_dep": iso(plans[k].original_dep),
                "party": [
                    {"pax_id": p.pax_id, "age": p.age, "assistance": p.assistance, "um": p.unaccompanied_minor}
                    for p in party[k]
                ],
                "options": [
                    {
                        "flight_no": o.flight_no,
                        "dep": iso(o.dep),
                        "free": {"F": o.avail_f, "J": o.avail_j, "Y": o.avail_y},
                    }
                    for o in opts[:10]
                ],
            }
            res = await llm.generate(system=prompt("baseline"), prompt=json.dumps(case), schema=BaselineChoice)
            per_pnr.append(time.perf_counter() - started)
            escalated += res.value.escalate or not res.value.flight_no
            costs.append(res.cost_usd)
            tokens[0] += res.tokens_in
            tokens[1] += res.tokens_out
            ledger.record(
                ledger.new(
                    "baseline",
                    k,
                    f"{res.value.flight_no or 'escalate'}",
                    decided_by="llm",
                    rationale=res.value.rationale,
                    tokens_in=res.tokens_in,
                    tokens_out=res.tokens_out,
                    latency_ms=res.latency_ms,
                    cost_usd=res.cost_usd,
                )
            )
    ledger.close()

    n, m = len(order), len(per_pnr)
    # Median, not mean: one stalled call (network hiccup, laptop sleep) must not distort the projection.
    avg_s, avg_cost = statistics.median(per_pnr), sum(costs) / m
    elapsed = {k: timedelta(seconds=avg_s * (i + 1)) for i, k in enumerate(order)}  # strictly sequential
    usage = {"calls": n, "tokens_in": tokens[0] / m * n, "tokens_out": tokens[1] / m * n, "cost": avg_cost * n}
    metrics = summarise(
        run_id,
        "baseline",
        f"simulation: {m} real LLM calls extrapolated to {n} bookings",
        plans,
        elapsed,
        usage,
        escalations=round(escalated / m * n),
        notes=f"Median {avg_s:.1f}s and mean ${avg_cost:.5f} per booking, measured on the first {m} bookings in file order.",
    )
    # Optimistic for the baseline: every non-escalated booking counts as recovered, ignoring seat conflicts.
    metrics.passengers_recovered = round(metrics.passengers * (1 - escalated / m))
    metrics.cost_per_recovered_pax_usd = round(metrics.cost_usd / max(metrics.passengers_recovered, 1), 5)
    save(metrics, run_dir)
    return metrics.model_dump()


def compare(baseline: dict) -> None:
    runs = sorted((d for d in get_settings().runs_dir.glob("skyrec-*") if (d / "metrics.json").exists()), reverse=True)
    sky = load(runs[0]).model_dump() if runs else None
    rows = [
        "minutes_to_high_priority_plans",
        "minutes_to_all_plans",
        "share_planned_before_departure",
        "llm_calls",
        "cost_usd",
        "cost_per_recovered_pax_usd",
        "escalations",
    ]
    print(f"\n{'metric':<34}{'baseline (simulation)':>24}{'SkyRec (measured)':>20}")
    for r in rows:
        print(f"{r:<34}{baseline[r]!s:>24}{(sky or {}).get(r, '-')!s:>20}")
    print(f"\n{baseline['label']}. {baseline['notes']}")


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sample", type=int, default=30, help="real LLM calls to measure before extrapolating")
    args = ap.parse_args()
    try:
        llm = make_llm()
        if type(llm).__name__ == "OfflineLLM":
            raise LLMUnavailable("no GEMINI_API_KEY")
    except LLMUnavailable as exc:
        sys.exit(f"Baseline needs live Gemini calls to measure: {exc}")
    run_id = f"baseline-{time.strftime('%Y%m%d-%H%M%S')}"
    print(f"Baseline {run_id}: measuring {args.sample} sequential LLM calls...")
    compare(await run_baseline(run_id, llm, args.sample))


if __name__ == "__main__":
    asyncio.run(main())
