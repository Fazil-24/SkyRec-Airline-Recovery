"""Impact agent: affected flights and passengers via MCP, deterministic priority scoring, LLM 3-line summary."""

from __future__ import annotations

import json
from collections import Counter

from langgraph.runtime import Runtime

from agents.state import RunContext, RunState, llm_fields, prompt
from core.llm import LLMUnavailable
from core.models import Flight, ImpactSummary, Passenger, Plan
from core.scenario import iso, to_gst
from core.scoring import TIER_NAMES, assess


async def impact(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx, event = runtime.context, state["event"]
    led = ctx.ledger
    flights = [
        Flight(**f)
        for f in await ctx.toolbox.call(
            "list_flights", airport=event.airport, start=iso(event.start), end=iso(event.end)
        )
    ]
    flights = [f for f in flights if f.carrier == "FA"]
    rosters = await ctx.toolbox.map("list_passengers", [{"flight_no": f.flight_no} for f in flights])

    plans = state.get("plans") or {}
    new_pax: dict[str, list[Passenger]] = {}
    new_plans: dict[str, Plan] = {}
    decisions = []
    for f, roster in zip(flights, rosters, strict=True):
        if isinstance(roster, Exception):
            raise roster
        party: dict[str, list[Passenger]] = {}
        for p in roster:
            party.setdefault(p["pnr"], []).append(Passenger(**p))
        decisions.append(
            led.new(
                "impact",
                f.flight_no,
                f"Affected: {f.destination}, {len(roster)} pax / {len(party)} PNRs",
                inputs_summary=f"Departs {f.dep:%H:%M} GST inside closure {event.start:%H:%M}–{event.end:%H:%M}",
                business_value="Defines the recovery workload the moment the NOTAM lands.",
            )
        )
        for pnr, pax in party.items():
            if pnr in plans:
                continue
            pr = assess(pax, f.haul)
            new_pax[pnr] = pax
            new_plans[pnr] = Plan(
                pnr=pnr,
                original_flight=f.flight_no,
                original_dep=f.dep,
                destination=f.destination,
                party_size=len(pax),
                cabin=pax[0].cabin,
                language=pax[0].language,
                priority=pr,
            )
            decisions.append(
                led.new(
                    "impact",
                    pnr,
                    f"Priority tier {pr.tier}: {TIER_NAMES[pr.tier]}",
                    key="priority",
                    inputs_summary=f"{len(pax)} pax, cabin {pax[0].cabin}, {f.flight_no}",
                    rationale="; ".join(pr.reasons),
                    policy_citations=["FA-CARE-2.1", "FA-CARE-2.2", "FA-CARE-2.3"],
                    business_value="The most vulnerable and highest-risk passengers are planned and approved first.",
                )
            )

    # Re-plan: plans whose new departure now falls inside the (extended) closure must be redone.
    invalid = [k for k, p in plans.items() if p.new_dep and to_gst(p.new_dep) < event.end]
    todo = list(new_plans) + invalid
    all_plans = {**plans, **new_plans}
    tiers = Counter(p.priority.tier for p in all_plans.values())
    stats = {
        "closure": f"{event.start:%d %b %H:%M}–{event.end:%H:%M} GST",
        "flights": len(flights),
        "pnrs": len(all_plans),
        "passengers": sum(p.party_size for p in all_plans.values()),
        "bookings_by_tier": {TIER_NAMES[t]: n for t, n in sorted(tiers.items())},
        "transit_bookings_without_uae_entry": sum(
            1 for v in new_pax.values() if v[0].is_transfer and not v[0].uae_entry_eligible
        ),
        "plans_invalidated_by_replan": len(invalid),
    }
    try:
        res = await ctx.llm.generate(system=prompt("impact"), prompt=json.dumps(stats), schema=ImpactSummary, lite=True)
        summary, fields = res.value.summary, llm_fields(res)
    except LLMUnavailable:
        summary = [
            f"{stats['flights']} departures inside the closure; {stats['passengers']} passengers on {stats['pnrs']} bookings.",
            f"Priority: {tiers.get(1, 0)} UM, {tiers.get(2, 0)} assistance, {tiers.get(3, 0)} long-haul connection bookings.",
            f"{stats['transit_bookings_without_uae_entry']} transit bookings cannot leave the airport: airside capacity is the constraint.",
        ]
        fields = {"decided_by": "rules"}
    decisions.append(
        led.new(
            "impact",
            "run",
            "Impact summary",
            key=f"summary-{len(state.get('history', []))}",
            inputs_summary=json.dumps(stats),
            rationale=" | ".join(summary),
            business_value="Gives the duty manager the shape of the problem in three lines.",
            **fields,
        )
    )
    led.record(*decisions)
    return {
        "affected_flights": [f.flight_no for f in flights],
        "impact_summary": summary,
        "pax": new_pax,
        "plans": new_plans,
        "todo_rebook": todo,
        "replan": False,
        "last_step": "impact",
        "history": ["impact"],
    }
