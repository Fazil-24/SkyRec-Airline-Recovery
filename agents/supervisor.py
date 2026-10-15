"""Supervisor: an LLM agent that picks the next step at review points, fenced by the code guard (D-011)."""

from __future__ import annotations

import json
import time
from collections import Counter

import structlog
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from agents.approval import approval, fulfil
from agents.care import care
from agents.comms import comms
from agents.impact import impact
from agents.rebooking import rebooking
from agents.sensing import sensing
from agents.state import RunContext, RunState, legal_steps, llm_fields, prompt
from core.llm import LLMUnavailable
from core.logging import log
from core.models import SupervisorDecision

AGENTS = {
    "sensing": sensing,
    "impact": impact,
    "rebooking": rebooking,
    "care": care,
    "approval": approval,
    "fulfil": fulfil,
    "comms": comms,
}


def situation(state: RunState) -> dict:
    """Compact, PII-free picture of the run for the supervisor."""
    plans = (state.get("plans") or {}).values()
    ev = state.get("event")
    return {
        "last_step": state.get("last_step", "start"),
        "event": ev.model_dump(mode="json") if ev else None,
        "unseen_notices": state.get("unseen_notices", []),
        "impact_summary": state.get("impact_summary", []),
        "plans_by_status": dict(Counter(p.status for p in plans)),
        "plans_by_tier": dict(Counter(p.priority.tier for p in plans)),
        "decided_by": dict(Counter(p.decided_by for p in plans)),
        "escalations_by_clause": dict(Counter(c for p in plans for c in p.escalations)),
        "care_report": {k: v for k, v in (state.get("care_report") or {}).items() if k != "rooms_left"},
        "rework_candidates": len(state.get("rework") or []),
        "rework_rounds_used": state.get("rework_rounds", 0),
        "batches_by_status": dict(Counter(b.status for b in (state.get("batches") or {}).values())),
        "recent_steps": (state.get("history") or [])[-8:],
    }


async def supervisor(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx = runtime.context
    unseen: list[str] = []
    if state.get("event") is not None:
        seen = set(state.get("seen_notices") or [])
        unseen = [n["notice_id"] for n in await ctx.toolbox.call("get_closure_notices") if n["notice_id"] not in seen]
    state = {**state, "unseen_notices": unseen}
    legal, default, review = legal_steps(state)

    choice = SupervisorDecision(
        next_step=default, confidence=1.0, reason="Only legal step." if len(legal) == 1 else "Guard default."
    )
    fields: dict = {"decided_by": "rules"}
    if review:
        user = f"Legal next steps: {legal}\nDefault: {default}\nSituation:\n{json.dumps(situation(state), indent=1, default=str)}"
        try:
            res = await ctx.llm.generate(system=prompt("supervisor"), prompt=user, schema=SupervisorDecision)
            if res.value.next_step in legal:
                choice, fields = res.value, llm_fields(res)
            else:
                choice.reason = f"LLM proposed illegal step '{res.value.next_step}'; guard default used."
                fields = {**llm_fields(res), "decided_by": "rules"}
        except LLMUnavailable as exc:
            choice.reason = f"LLM unavailable ({exc}); guard default used."

    ctx.ledger.record(
        ctx.ledger.new(
            "supervisor",
            "run",
            f"Next: {choice.next_step}",
            key=f"turn-{state.get('supervisor_turns', 0)}",
            inputs_summary=f"after {state.get('last_step', 'start')}; legal {legal}",
            rationale=choice.reason + (f" Instructions: {choice.instructions}" if choice.instructions else ""),
            alternatives_considered=[s for s in legal if s != choice.next_step],
            confidence=choice.confidence,
            business_value="Keeps the recovery moving in the right order and adapts when the situation changes.",
            **fields,
        )
    )
    out: RunState = {
        "next_step": choice.next_step,
        "unseen_notices": unseen,
        "supervisor_turns": state.get("supervisor_turns", 0) + 1,
    }
    if review:
        out["instructions"] = choice.instructions
        if choice.briefing:
            out["briefing"] = choice.briefing
    return out


def logged(name: str, fn):
    """Bind agent/step to every log line emitted inside the node, and log the step's duration."""

    async def node(state: RunState, runtime: Runtime[RunContext]) -> RunState:
        with structlog.contextvars.bound_contextvars(agent=name, step=len(state.get("history") or [])):
            started = time.perf_counter()
            log.info("step_start")
            out = await fn(state, runtime)
            log.info(
                "step_end",
                latency_ms=int((time.perf_counter() - started) * 1000),
                next_step=out.get("next_step") if name == "supervisor" else None,
            )
            return out

    node.__name__ = name
    return node


def build_graph() -> StateGraph:
    g = StateGraph(RunState, context_schema=RunContext)
    g.add_node("supervisor", logged("supervisor", supervisor))
    for name, fn in AGENTS.items():
        g.add_node(name, logged(name, fn))
        g.add_edge(name, "supervisor")
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next_step"], {**{n: n for n in AGENTS}, "end": END})
    return g
