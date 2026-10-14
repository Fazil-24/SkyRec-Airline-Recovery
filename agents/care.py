"""Care + Policy agent: hotel, meal, transport and assistance entitlements. Deterministic; every line cites a clause."""

from __future__ import annotations

import math
from collections import Counter
from datetime import timedelta

from langgraph.runtime import Runtime

from agents.state import RunContext, RunState
from core.models import Entitlement, HotelOption, Passenger, Plan
from core.scenario import ALT_AIRPORT, HUB, to_gst

COST_ESCALATION_AED = 3000  # FA-CARE-9.4
VALUE = "Gives every passenger exactly what policy owes them: no under-care complaints, no over-spend."


def rooms_for(pax: list[Passenger]) -> int:
    return math.ceil(len(pax) / 2) + any(p.unaccompanied_minor for p in pax)  # FA-CARE-4.4


def entitlements(
    plan: Plan, pax: list[Passenger], hotels: list[HotelOption], rooms_left: Counter[str]
) -> tuple[list[Entitlement], list[str], bool]:
    """Return (entitlements, escalation clauses, airside_shortage). Mutates rooms_left for any hotel allocated."""
    if not plan.assignments or plan.new_dep is None:
        return [], [], False
    n, lead = len(pax), pax[0]
    orig, new = to_gst(plan.original_dep), to_gst(plan.new_dep)
    wait = new - orig  # FA-CARE-1.4
    overnight = new.date() > orig.date() or new.hour >= 22
    nights = max(1, (new.date() - orig.date()).days)  # FA-CARE-4.6
    premium = plan.cabin in ("F", "J") or any(p.loyalty_tier == "platinum" for p in pax)
    airside_only = any(p.is_transfer and not p.uae_entry_eligible for p in pax)
    ents: list[Entitlement] = []
    esc: list[str] = []
    shortage = False
    hotel = None

    if wait >= timedelta(hours=8) and overnight:  # FA-CARE-4.1
        if lead.home_base_auh and not airside_only:
            # FA-CARE-4.2: based in Abu Dhabi, so no hotel; taxi home and back instead.
            ents.append(
                Entitlement(
                    kind="transport",
                    description="Taxi home and back, up to AED 150 each way",
                    amount_aed=300 * n,
                    clause="FA-CARE-6.3",
                )
            )
        else:
            need = rooms_for(pax)
            if airside_only:
                pool = [h for h in hotels if h.airside]
            else:
                landside = [h for h in hotels if not h.airside]
                five = [h for h in landside if h.stars == 5]
                pool = (five if premium else []) + [h for h in landside if h.stars <= 4]
            hotel = next((h for h in pool if rooms_left[h.hotel_id] >= need), None)
            if hotel is None:
                esc.append("FA-CARE-9.5")
                shortage = airside_only
            else:
                rooms_left[hotel.hotel_id] -= need
                clause = (
                    "FA-CARE-4.3"
                    if airside_only
                    else ("FA-CARE-4.5" if premium and hotel.stars == 5 else "FA-CARE-4.1")
                )
                ents.append(
                    Entitlement(
                        kind="hotel",
                        description=f"{hotel.name}, {need} room(s)",
                        amount_aed=hotel.rate_aed * need * nights,
                        hotel_id=hotel.hotel_id,
                        nights=nights,
                        clause=clause,
                    )
                )
                if not hotel.airside:
                    ents.append(
                        Entitlement(
                            kind="transport", description="Return transfers AUH <-> hotel", clause="FA-CARE-6.1"
                        )
                    )
    has_hotel = any(e.kind == "hotel" for e in ents)
    if has_hotel:
        ents.append(
            Entitlement(
                kind="meal",
                description=f"Meal voucher AED 80 x {n} pax x {nights} night(s)",
                amount_aed=80 * n * nights,
                clause="FA-CARE-5.3",
            )
        )
    elif wait >= timedelta(hours=6):
        ents.append(
            Entitlement(
                kind="meal", description=f"Meal voucher AED 120 x {n} pax", amount_aed=120 * n, clause="FA-CARE-5.2"
            )
        )
    elif wait >= timedelta(hours=2):
        ents.append(
            Entitlement(
                kind="meal", description=f"Meal voucher AED 50 x {n} pax", amount_aed=50 * n, clause="FA-CARE-5.1"
            )
        )
    if any(a.origin == ALT_AIRPORT for a in plan.assignments):
        ents.append(
            Entitlement(kind="transport", description="Coach AUH -> DXB, 4h before departure", clause="FA-CARE-6.2")
        )
    if premium:
        ents.append(Entitlement(kind="lounge", description="Lounge access while waiting at AUH", clause="FA-CARE-5.4"))
    if any(p.assistance in ("WCHR", "BLND", "DEAF") for p in pax):
        ents.append(
            Entitlement(
                kind="assistance", description="Assistance booked on new flight; accessible room", clause="FA-CARE-7.3"
            )
        )
    if any(p.unaccompanied_minor for p in pax):
        ents.append(
            Entitlement(
                kind="escort",
                description="Named Falcon Air escort; guardian called within 60 min",
                clause="FA-CARE-7.1",
            )
        )
    members = sum(p.loyalty_tier in ("gold", "platinum") for p in pax)
    if members and wait > timedelta(hours=12):
        ents.append(Entitlement(kind="miles", description=f"5,000 goodwill miles x {members}", clause="FA-CARE-10.2"))
    if sum(e.amount_aed for e in ents) > COST_ESCALATION_AED:
        esc.append("FA-CARE-9.4")
    return ents, esc, shortage


async def care(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx = runtime.context
    plans, all_pax = state["plans"], state["pax"]
    todo = state.get("todo_care") or []
    hotels = [HotelOption(**h) for h in await ctx.toolbox.call("find_rooms", airport=HUB, nights=1, count=1)]
    rooms_left: Counter[str] = Counter({h.hotel_id: h.rooms_available for h in hotels})
    for k, p in plans.items():  # rooms promised to other plans that are not yet held
        if k not in todo and p.status in ("draft", "approved", "escalated"):
            for e in p.entitlements:
                if e.kind == "hotel" and e.hotel_id:
                    rooms_left[e.hotel_id] -= rooms_for(all_pax[k])
    updated, decisions, shortage = {}, [], []
    for k in sorted(todo, key=lambda k: (plans[k].priority.tier, plans[k].original_dep, k)):
        plan, pax = plans[k], all_pax[k]
        ents, esc, short = entitlements(plan, pax, hotels, rooms_left)
        if short:
            shortage.append(k)
        escalations = sorted(set(plan.escalations) | set(esc))
        cost = sum(e.amount_aed for e in ents)
        updated[k] = plan.model_copy(
            update={
                "entitlements": ents,
                "care_cost_aed": cost,
                "escalations": escalations,
                "status": "escalated" if escalations else plan.status,
            }
        )
        decisions.append(
            ctx.ledger.new(
                "care",
                k,
                "; ".join(e.description for e in ents) or "No entitlements (no new flight yet)",
                key=f"v{plan.version}-{state.get('rework_rounds', 0)}",
                inputs_summary=f"wait {(to_gst(plan.new_dep) - to_gst(plan.original_dep)) if plan.new_dep else 'n/a'}, "
                f"{len(pax)} pax, cabin {plan.cabin}",
                rationale=f"Care cost AED {cost}" + (f"; escalate {', '.join(esc)}" if esc else ""),
                policy_citations=sorted({e.clause for e in ents} | set(esc)),
                business_value=VALUE,
            )
        )
    ctx.ledger.record(*decisions)
    report = {
        "plans_costed": len(updated),
        "care_cost_aed": sum(p.care_cost_aed for p in updated.values()),
        "hotel_bookings": sum(any(e.kind == "hotel" for e in p.entitlements) for p in updated.values()),
        "airside_shortage": len(shortage),
        "rooms_left": dict(rooms_left),
    }
    can_rework = state.get("rework_rounds", 0) < 1
    return {
        "plans": updated,
        "todo_care": [],
        "care_report": report,
        "rework": shortage if can_rework else [],
        "last_step": "care",
        "history": ["care"],
    }
