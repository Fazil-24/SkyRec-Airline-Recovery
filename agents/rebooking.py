"""Rebooking agent: deterministic picks in priority order; Gemini only for exceptions, in batches, and must explain."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import timedelta
from typing import Any

from langgraph.runtime import Runtime

from agents.state import LOW_CONFIDENCE, RunContext, RunState, llm_fields, prompt
from core.llm import LLMUnavailable
from core.models import Assignment, ExceptionBatchResult, ExceptionChoice, Passenger, Plan, RebookingOption
from core.rag import get_index
from core.scenario import ALT_AIRPORT, iso, to_gst
from core.scoring import sort_key

WINDOW = timedelta(hours=24)  # FA-CARE-9.1
EXTENDED = timedelta(hours=72)
CABINS = "FJY"
UPGRADE = {"Y": "J", "J": "F"}
EXCEPTION_BATCH = 10
REASON_QUERIES = {
    "no_option_24h": "no rebooking option within 24 hours, partner carrier, escalate",
    "party_split": "booking must be split across flights, keep family and minors together",
    "assistance_review": "special assistance passenger rebooking, wheelchair medical",
    "airside_hotel_shortage": "transit passenger without UAE entry, airside hotel full, overnight",
}
VALUE = "Gets each booking onto the earliest seat that respects policy, keeping families and connections intact."


class Capacity:
    """Seats as reported by the bookings server, minus tentative allocations made in this run (not yet held)."""

    def __init__(self) -> None:
        self.base: dict[tuple[str, str], int] = {}
        self.used: Counter[tuple[str, str]] = Counter()
        self.flights: dict[str, RebookingOption] = {}

    def see(self, opt: RebookingOption) -> None:
        self.flights.setdefault(opt.flight_no, opt)
        for c in CABINS:
            self.base.setdefault((opt.flight_no, c), getattr(opt, f"avail_{c.lower()}"))

    def free(self, flight: str, cabin: str) -> int:
        return self.base.get((flight, cabin), 0) - self.used[(flight, cabin)]

    def take(self, a: Assignment, sign: int = 1) -> None:
        self.used[(a.flight_no, a.cabin)] += sign * len(a.pax_ids)


def eligible(opts: list[RebookingOption], pax: list[Passenger]) -> list[RebookingOption]:
    if any(p.is_transfer and not p.uae_entry_eligible for p in pax):  # FA-CARE-3.3
        opts = [o for o in opts if o.origin != ALT_AIRPORT]
    if any(p.unaccompanied_minor for p in pax):  # FA-CARE-7.1
        opts = [o for o in opts if o.carrier == "FA"]
    return opts


def rules_choose(plan: Plan, pax: list[Passenger], opts: list[RebookingOption], cap: Capacity) -> dict[str, Any]:
    """Deterministic choice. Returns assignment (or None), an exception code (or None), rationale and citations."""
    n, cabin = plan.party_size, plan.cabin
    cands = eligible(opts, pax)
    cites = ["FA-CARE-3.1"]
    for try_cabin, upgrade in ((cabin, False), (UPGRADE.get(cabin), True)):
        if try_cabin is None or (upgrade and plan.priority.tier > 4):
            continue
        fits = [o for o in cands if cap.free(o.flight_no, try_cabin) >= n]
        if pax[0].onward_dep and (protecting := [o for o in fits if o.protects_onward]):
            fits, cites = protecting, [*cites, "FA-CARE-3.6"]
        if not fits:
            continue
        fa = min((o for o in fits if o.carrier == "FA"), key=lambda o: o.arr, default=None)
        partner = min((o for o in fits if o.carrier != "FA"), key=lambda o: o.arr, default=None)
        if fa and (partner is None or partner.arr > fa.arr - timedelta(hours=3)):
            pick, why = fa, "earliest Falcon Air option"
        else:
            pick, why = partner, "partner arrives 3h+ earlier or no Falcon Air option"
            cites.append("FA-CARE-3.2")
        if upgrade:
            cites.append("FA-CARE-3.5")
            why += f", upgraded {cabin}->{try_cabin} (same cabin full)"
        if pick.origin == ALT_AIRPORT:
            cites.append("FA-CARE-3.3")
        alts = [f"{o.flight_no} {to_gst(o.dep):%d %H:%M}" for o in fits if o.flight_no != pick.flight_no][:3]
        a = Assignment(flight_no=pick.flight_no, cabin=try_cabin, pax_ids=[p.pax_id for p in pax], origin=pick.origin)
        code = "assistance_review" if any(p.assistance != "none" for p in pax) else None
        return {"assignment": a, "code": code, "why": why, "cites": cites, "alts": alts}
    partial = any(cap.free(o.flight_no, cabin) > 0 for o in cands)
    return {
        "assignment": None,
        "code": "party_split" if partial and n > 1 else "no_option_24h",
        "why": "no single flight within 24h has seats for the whole booking",
        "cites": ["FA-CARE-9.1"],
        "alts": [],
    }


def case_brief(
    plan: Plan, pax: list[Passenger], code: str, proposal: Assignment | None, opts: list[RebookingOption], cap: Capacity
) -> dict[str, Any]:
    """What the LLM sees for one exception. No names, phones or emails leave our systems."""
    return {
        "pnr": plan.pnr,
        "reason": code,
        "tier": plan.priority.tier,
        "cabin": plan.cabin,
        "original_dep": iso(plan.original_dep),
        "onward_dep": iso(pax[0].onward_dep) if pax[0].onward_dep else None,
        "party": [
            {
                "pax_id": p.pax_id,
                "age": p.age,
                "assistance": p.assistance,
                "um": p.unaccompanied_minor,
                "transit_no_uae_entry": p.is_transfer and not p.uae_entry_eligible,
            }
            for p in pax
        ],
        "rules_proposal": proposal.model_dump() if proposal else None,
        "options": [
            {
                "flight_no": o.flight_no,
                "carrier": o.carrier,
                "origin": o.origin,
                "dep": iso(o.dep),
                "arr": iso(o.arr),
                "protects_onward": o.protects_onward,
                "free": {c: cap.free(o.flight_no, c) for c in CABINS},
            }
            for o in eligible(opts, pax)[:10]
        ],
    }


def validate(choice: ExceptionChoice, plan: Plan, pax: list[Passenger], cap: Capacity) -> list[str]:
    """Check an LLM choice against hard constraints. Returns problems (empty = valid)."""
    problems = []
    ids = sorted(i for a in choice.assignments for i in a.pax_ids)
    if choice.action != "escalate" and ids != sorted(p.pax_id for p in pax):
        problems.append("assignments must cover every passenger exactly once")
    need = Counter()
    for a in choice.assignments:
        need[(a.flight_no, a.cabin)] += len(a.pax_ids)
        if a.flight_no not in cap.flights:
            problems.append(f"unknown flight {a.flight_no}")
        elif cap.flights[a.flight_no] not in eligible([cap.flights[a.flight_no]], pax):
            problems.append(f"{a.flight_no} not allowed for this party (FA-CARE-3.3/7.1)")
    for (f, c), n in need.items():
        if cap.free(f, c) < n:
            problems.append(f"only {cap.free(f, c)} {c} seats free on {f}")
    return problems


async def rebooking(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx, event = runtime.context, state["event"]
    plans, all_pax = state["plans"], state["pax"]
    rework = state.get("rework") or []
    todo = sorted(
        set(state.get("todo_rebook") or []) | set(rework),
        key=lambda k: sort_key(plans[k].priority.tier, plans[k].priority.score, plans[k].original_dep, k),
    )

    async def options(pnrs: list[str], span: timedelta) -> dict[str, list[RebookingOption]]:
        res = await ctx.toolbox.map(
            "find_rebooking_options",
            [{"pnr": k, "earliest": iso(event.end), "latest": iso(event.end + span)} for k in pnrs],
        )
        return {
            k: [RebookingOption(**o) for o in r] if not isinstance(r, Exception) else []
            for k, r in zip(pnrs, res, strict=True)
        }

    opts = await options(todo, WINDOW)
    cap = Capacity()
    for lst in opts.values():
        for o in lst:
            cap.see(o)
    for k, p in plans.items():  # seats promised to other, not-yet-held plans
        if k not in todo and p.status in ("draft", "approved", "escalated"):
            for a in p.assignments:
                cap.take(a)

    updated: dict[str, Plan] = {}
    exceptions: dict[str, tuple[str, Assignment | None]] = {}
    decisions = []
    for k in todo:
        plan, pax = plans[k], all_pax[k]
        r = rules_choose(plan, pax, opts[k], cap)
        code = "airside_hotel_shortage" if k in rework else r["code"]
        if r["assignment"]:
            cap.take(r["assignment"])
        if code:
            exceptions[k] = (code, r["assignment"])
            continue
        a = r["assignment"]
        opt = cap.flights[a.flight_no]
        updated[k] = plan.model_copy(
            update={
                "assignments": [a],
                "new_dep": opt.dep,
                "decided_by": "rules",
                "rationale": r["why"],
                "escalations": [],
                "status": "draft",
                "batch_id": None,
                "version": plan.version + (k in plans and bool(plan.new_dep)),
            }
        )
        decisions.append(
            ctx.ledger.new(
                "rebooking",
                k,
                f"Rebook on {a.flight_no} ({a.cabin}) dep {to_gst(opt.dep):%d %b %H:%M}",
                key=f"v{updated[k].version}",
                inputs_summary=f"{len(opts[k])} options within 24h; tier {plan.priority.tier}",
                rationale=r["why"],
                policy_citations=r["cites"],
                alternatives_considered=r["alts"],
                business_value=VALUE,
            )
        )

    # Exceptions: wider search, then Gemini in batches (with read-only tool access), validated by code.
    if exceptions:
        wide = await options([k for k, (c, _) in exceptions.items() if c != "assistance_review"], EXTENDED)
        for k, lst in wide.items():
            opts[k] = lst
            for o in lst:
                cap.see(o)
        bridge = ctx.toolbox.bridge(
            ["find_rebooking_options", "get_itinerary"],
            on_result=lambda name, res: (
                [cap.see(RebookingOption(**o)) for o in res] if name == "find_rebooking_options" else None
            ),
        )
        keys = list(exceptions)
        batches = [keys[i : i + EXCEPTION_BATCH] for i in range(0, len(keys), EXCEPTION_BATCH)]
        instructions = state.get("instructions") or "none"
        policy = await asyncio.to_thread(
            get_index().search_many, [REASON_QUERIES[c] for c, _ in exceptions.values()], 3
        )

        async def ask(batch: list[str]) -> tuple[list[str], Any]:
            cases = [case_brief(plans[k], all_pax[k], exceptions[k][0], exceptions[k][1], opts[k], cap) for k in batch]
            clauses = {h.clause_id: h.text for k in batch for h in policy[REASON_QUERIES[exceptions[k][0]]]}
            rules = "\n".join(f"- {cid}: {text}" for cid, text in sorted(clauses.items()))
            user = (
                f"Supervisor instructions: {instructions}\nRelevant policy clauses (Policy RAG):\n{rules}\n"
                f"Cases:\n{json.dumps(cases, indent=1)}"
            )
            try:
                return batch, await ctx.llm.generate(
                    system=prompt("rebooking"), prompt=user, schema=ExceptionBatchResult, tools=bridge
                )
            except LLMUnavailable as exc:
                return batch, exc

        for batch, res in await asyncio.gather(*(ask(b) for b in batches)):
            choices = {} if isinstance(res, Exception) else {c.pnr: c for c in res.value.choices}
            share = (
                {}
                if isinstance(res, Exception)
                else {
                    **llm_fields(res),
                    "tokens_in": res.tokens_in // len(batch),
                    "tokens_out": res.tokens_out // len(batch),
                    "cost_usd": round(res.cost_usd / len(batch), 6),
                }
            )
            for k in batch:
                plan, pax = plans[k], all_pax[k]
                code, proposal = exceptions[k]
                if proposal:
                    cap.take(proposal, -1)
                choice = choices.get(k)
                problems = validate(choice, plan, pax, cap) if choice else ["no LLM answer"]
                if choice and not problems and choice.action != "escalate":
                    assignments = [
                        a.model_copy(update={"origin": cap.flights[a.flight_no].origin}) for a in choice.assignments
                    ]
                    by, why = "llm", choice.rationale
                    conf, alts = choice.confidence, choice.alternatives_considered
                elif (
                    proposal
                    and validate(
                        ExceptionChoice(pnr=k, action="rebook", assignments=[proposal], rationale="", confidence=1),
                        plan,
                        pax,
                        cap,
                    )
                    == []
                ):
                    assignments, by, conf, alts = [proposal], "rules", 0.8, []
                    why = f"Rules proposal kept ({'; '.join(problems) or 'LLM escalated'})."
                elif (late := rules_choose(plan, pax, opts[k], cap))["assignment"]:
                    # Fallback: earliest compliant seat within 72h, proposed to the human (escalated under 9.1).
                    assignments, by, conf, alts = [late["assignment"]], "rules", 0.7, late["alts"]
                    why = f"Earliest compliant seat within 72h ({late['why']}); needs duty-manager approval."
                else:
                    assignments, by, conf, alts = [], "rules", 0.5, []
                    why = choice.rationale if choice else f"No valid option ({'; '.join(problems)})."
                for a in assignments:
                    cap.take(a)
                esc = []
                deps = [cap.flights[a.flight_no].dep for a in assignments]
                if not assignments or max(deps) > event.end + WINDOW:
                    esc.append("FA-CARE-9.1")
                if len({a.flight_no for a in assignments}) > 1:
                    esc.append("FA-CARE-9.3")
                if any(p.assistance == "MEDA" for p in pax):
                    esc.append("FA-CARE-9.2")
                if any(a.cabin != plan.cabin and CABINS.index(a.cabin) > CABINS.index(plan.cabin) for a in assignments):
                    esc.append("FA-CARE-3.4")
                if by == "llm" and conf < LOW_CONFIDENCE:
                    esc.append("FA-CARE-9.6")
                # The model call happened (and cost money) even when code rejected its answer: always record spend.
                fields = {**share, "decided_by": by}
                updated[k] = plan.model_copy(
                    update={
                        "assignments": assignments,
                        "new_dep": min(deps) if deps else None,
                        "decided_by": by,
                        "rationale": why,
                        "escalations": esc,
                        "status": "escalated" if esc else "draft",
                        "batch_id": None,
                        "version": plan.version + bool(plan.new_dep),
                    }
                )
                summary = " + ".join(f"{a.flight_no} ({a.cabin}, {len(a.pax_ids)})" for a in assignments) or "No seat"
                decisions.append(
                    ctx.ledger.new(
                        "rebooking",
                        k,
                        f"Exception [{code}]: {summary}" + (" -> escalate" if esc else ""),
                        key=f"v{updated[k].version}",
                        inputs_summary=f"{len(opts[k])} options within 72h; tier {plan.priority.tier}",
                        rationale=why,
                        policy_citations=sorted({*esc, "FA-CARE-3.7"} if code == "party_split" else set(esc)),
                        alternatives_considered=alts,
                        confidence=conf,
                        business_value=VALUE,
                        **fields,
                    )
                )

    ctx.ledger.record(*decisions)
    return {
        "plans": updated,
        "todo_rebook": [],
        "todo_care": list(updated),
        "rework": [],
        "rework_rounds": state.get("rework_rounds", 0) + bool(rework),
        "last_step": "rebooking",
        "history": ["rebooking"],
    }
