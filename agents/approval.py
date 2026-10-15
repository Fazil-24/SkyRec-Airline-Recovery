"""Human approval (LangGraph interrupt) and fulfilment (write tools), which only ever runs on approved plans."""

from __future__ import annotations

import asyncio
from collections import Counter

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from agents.care import entitlements
from agents.state import RunContext, RunState
from core.models import ApprovalBatch, Assignment, BatchDecision, HotelOption, Plan
from core.scenario import HUB, to_gst
from core.scoring import TIER_NAMES, sort_key

BATCH_MAX = 250


def build_batches(plans: dict[str, Plan], existing: dict[str, ApprovalBatch]) -> dict[str, ApprovalBatch]:
    """Group plans not yet in a batch by priority tier, in policy order (FA-CARE-2.1/2.2). Deterministic."""
    fresh = [p for p in plans.values() if p.batch_id is None and p.status in ("draft", "escalated")]
    if not fresh:
        return {}
    rnd = 1 + max((int(b.batch_id.split("-")[0][1:]) for b in existing.values()), default=0)
    out: dict[str, ApprovalBatch] = {}
    for tier in sorted({p.priority.tier for p in fresh}):
        group = sorted(
            (p for p in fresh if p.priority.tier == tier),
            key=lambda p: sort_key(tier, p.priority.score, p.original_dep, p.pnr),
        )
        chunks = [group[i : i + BATCH_MAX] for i in range(0, len(group), BATCH_MAX)]
        for i, chunk in enumerate(chunks, 1):
            bid = f"R{rnd}-T{tier}-{i:02d}"
            out[bid] = ApprovalBatch(
                batch_id=bid,
                tier=tier,
                pnrs=[p.pnr for p in chunk],
                title=f"Tier {tier} · {TIER_NAMES[tier]}" + (f" ({i}/{len(chunks)})" if len(chunks) > 1 else ""),
                escalated_pnrs=[p.pnr for p in chunk if p.status == "escalated"],
            )
    return out


def batch_view(b: ApprovalBatch, plans: dict[str, Plan]) -> dict:
    ps = [plans[k] for k in b.pnrs]
    return {
        "batch_id": b.batch_id,
        "title": b.title,
        "tier": b.tier,
        "pnrs": len(ps),
        "passengers": sum(p.party_size for p in ps),
        "escalated": len(b.escalated_pnrs),
        "llm_decided": sum(p.decided_by == "llm" for p in ps),
        "care_cost_aed": sum(p.care_cost_aed for p in ps),
        "escalation_reasons": dict(Counter(c for p in ps for c in p.escalations)),
    }


async def approval(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx = runtime.context
    plans = state["plans"]
    batches = {**(state.get("batches") or {}), **build_batches(plans, state.get("batches") or {})}
    pending = [b for b in batches.values() if b.status in ("pending", "partial")]
    pending.sort(key=lambda b: (b.tier, b.batch_id))

    # Everything above runs again when the graph resumes, so it must stay deterministic and side-effect free.
    resume = interrupt(
        {
            "briefing": state.get("briefing", ""),
            "impact_summary": state.get("impact_summary", []),
            "batches": [batch_view(b, plans) for b in pending],
        }
    )

    decisions = [BatchDecision(**d) for d in (resume or {}).get("decisions", [])]
    updated: dict[str, Plan] = {
        k: plans[k].model_copy(update={"batch_id": b.batch_id})
        for b in batches.values()
        for k in b.pnrs
        if plans[k].batch_id != b.batch_id
    }
    led, records = ctx.ledger, []
    for d in decisions:
        b = batches[d.batch_id]
        edits = {e.pnr: e for e in d.edits}
        for k in b.pnrs:
            plan = updated.get(k, plans[k])
            if plan.status not in ("draft", "escalated"):
                continue  # already approved, secured or notified in an earlier round: never touch it again
            if d.action == "escalate":
                updated[k] = plan.model_copy(
                    update={"status": "escalated", "escalations": sorted({*plan.escalations, "duty-manager"})}
                )
                continue
            if k in edits:
                try:
                    plan = await apply_edit(ctx, plan, state, edits[k].flight_no, edits[k].cabin)
                except Exception as exc:
                    records.append(
                        led.new(
                            "approval",
                            k,
                            f"Edit rejected: {exc}",
                            key=f"edit-{d.batch_id}",
                            decided_by="rules",
                            confidence=0.0,
                        )
                    )
                    continue
                records.append(
                    led.new(
                        "approval",
                        k,
                        f"Edited: {edits[k].flight_no}",
                        key=f"edit-{d.batch_id}",
                        decided_by="human",
                        rationale=edits[k].note or "Duty manager edit",
                        business_value="Human judgement overrides the plan where it knows better.",
                    )
                )
            if plan.status == "escalated" and k not in d.approve_escalated and k not in edits:
                continue  # escalated plans need an explicit, individual human approval
            if plan.status == "escalated":
                records.append(
                    led.new(
                        "approval",
                        k,
                        "Escalated plan approved",
                        key=f"esc-{d.batch_id}",
                        decided_by="human",
                        policy_citations=plan.escalations,
                        rationale=d.note or "Reviewed individually by duty manager",
                        business_value="Accountable human sign-off on the cases policy reserves for people.",
                    )
                )
            updated[k] = plan.model_copy(update={"status": "approved"})
        left = [k for k in b.pnrs if updated.get(k, plans[k]).status == "escalated"]
        status = "escalated" if d.action == "escalate" else ("partial" if left else "approved")
        batches[d.batch_id] = b.model_copy(update={"status": status})
        records.append(
            led.new(
                "approval",
                d.batch_id,
                f"Batch {d.action}d: {b.title}",
                key=f"batch-{d.action}",
                decided_by="human",
                inputs_summary=f"{len(b.pnrs)} PNRs, {len(b.escalated_pnrs)} escalated, {len(d.edits)} edits",
                rationale=d.note or f"{d.approver} {d.action}d the batch",
                policy_citations=["FA-CARE-8.1"],
                business_value="No passenger is contacted and no inventory is committed without a human decision.",
            )
        )
    led.record(*records)
    return {
        "plans": updated,
        "batches": batches,
        "stop": bool((resume or {}).get("stop")),
        "last_step": "approval",
        "history": ["approval"],
    }


async def apply_edit(ctx: RunContext, plan: Plan, state: RunState, flight_no: str, cabin: str | None) -> Plan:
    """Duty-manager edit: move the whole booking to another flight, re-derive care entitlements."""
    flight = await ctx.toolbox.call("get_flight", flight_no=flight_no)
    cabin = cabin or plan.cabin
    pax = state["pax"][plan.pnr]
    if flight[f"avail_{cabin.lower()}"] < len(pax):
        raise ValueError(f"{flight_no} has no {len(pax)} {cabin} seats")
    plan = plan.model_copy(
        update={
            "assignments": [
                Assignment(
                    flight_no=flight["flight_no"], cabin=cabin, pax_ids=[p.pax_id for p in pax], origin=flight["origin"]
                )
            ],
            "new_dep": to_gst(flight["dep"]),
            "decided_by": "human",
            "rationale": "Edited by duty manager",
            "escalations": [],
            "version": plan.version + 1,
        }
    )
    hotels = [HotelOption(**h) for h in await ctx.toolbox.call("find_rooms", airport=HUB, nights=1, count=1)]
    ents, esc, _ = entitlements(plan, pax, hotels, Counter({h.hotel_id: h.rooms_available for h in hotels}))
    return plan.model_copy(
        update={"entitlements": ents, "escalations": esc, "care_cost_aed": sum(e.amount_aed for e in ents)}
    )


async def fulfil(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Write actions (idempotent MCP tools) for approved plans only."""
    ctx = runtime.context
    plans = {k: p for k, p in state["plans"].items() if p.status == "approved"}
    sem = asyncio.Semaphore(8)

    async def one(plan: Plan) -> tuple[Plan, str]:
        refs, notes = [], []
        async with sem:
            try:
                if len(plan.assignments) == 1:
                    a = plan.assignments[0]
                    refs.append(
                        (await ctx.toolbox.call("hold_seat", pnr=plan.pnr, flight_no=a.flight_no, cabin=a.cabin))[
                            "hold_id"
                        ]
                    )
                else:
                    notes.append("split booking: ticketing desk splits PNR manually")
                    refs.append("MANUAL-SPLIT")
                for e in plan.entitlements:
                    if e.kind == "hotel" and e.hotel_id:
                        refs.append(
                            (await ctx.toolbox.call("hold_rooms", pnr=plan.pnr, hotel_id=e.hotel_id, nights=e.nights))[
                                "hold_id"
                            ]
                        )
                meal = sum(e.amount_aed for e in plan.entitlements if e.kind == "meal")
                if meal:
                    refs.append(
                        (await ctx.toolbox.call("issue_meal_voucher", pnr=plan.pnr, amount_aed=meal))["voucher_id"]
                    )
                return plan.model_copy(update={"status": "fulfilled", "hold_refs": refs}), "; ".join(notes)
            except Exception as exc:  # inventory moved since planning: back to a human
                return plan.model_copy(
                    update={
                        "status": "failed",
                        "hold_refs": refs,
                        "escalations": sorted({*plan.escalations, "fulfilment-failed"}),
                    }
                ), str(exc)

    results = await asyncio.gather(*(one(p) for p in plans.values()))
    ctx.ledger.record(
        *(
            ctx.ledger.new(
                "fulfil",
                p.pnr,
                f"{p.status}: {', '.join(p.hold_refs) or 'no holds'}",
                key=f"v{p.version}",
                rationale=note,
                decided_by="rules",
                confidence=1.0 if p.status == "fulfilled" else 0.0,
                business_value="Seats, rooms and vouchers are secured exactly once, after approval.",
            )
            for p, note in results
        )
    )
    return {"plans": {p.pnr: p for p, _ in results}, "last_step": "fulfil", "history": ["fulfil"]}
