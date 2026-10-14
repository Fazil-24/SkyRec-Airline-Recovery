"""Graph state, the per-run context, and the code guard that fences the LLM supervisor (D-011)."""

from __future__ import annotations

import operator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, TypedDict

from core.ledger import Ledger
from core.llm import LLM, LLMResult
from core.models import ApprovalBatch, DisruptionEvent, MessageTemplate, OutboundMessage, Passenger, Plan, Step
from core.toolbox import Toolbox

PROMPTS = Path(__file__).parent / "prompts"
MAX_SUPERVISOR_TURNS = 80
LOW_CONFIDENCE = 0.6  # FA-CARE-9.6


def merge[K, V](left: dict[K, V] | None, right: dict[K, V] | None) -> dict[K, V]:
    return {**(left or {}), **(right or {})}


class RunState(TypedDict, total=False):
    run_id: str
    event: DisruptionEvent | None
    seen_notices: list[str]
    sensing_attempts: int
    replan: bool
    affected_flights: list[str]
    impact_summary: list[str]
    pax: Annotated[dict[str, list[Passenger]], merge]
    plans: Annotated[dict[str, Plan], merge]
    todo_rebook: list[str]
    todo_care: list[str]
    rework: list[str]
    rework_rounds: int
    care_report: dict[str, Any]
    batches: Annotated[dict[str, ApprovalBatch], merge]
    messages: Annotated[dict[str, OutboundMessage], merge]
    templates: dict[str, MessageTemplate]
    last_step: str
    next_step: str
    unseen_notices: list[str]
    supervisor_turns: int
    instructions: str
    briefing: str
    stop: bool
    history: Annotated[list[str], operator.add]


@dataclass
class RunContext:
    run_id: str
    run_dir: Path
    toolbox: Toolbox
    llm: LLM
    ledger: Ledger


@lru_cache
def prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def llm_fields(res: LLMResult[Any]) -> dict[str, Any]:
    """Ledger fields for a decision made by the LLM."""
    return {
        "decided_by": "llm",
        "tokens_in": res.tokens_in,
        "tokens_out": res.tokens_out,
        "latency_ms": res.latency_ms,
        "cost_usd": res.cost_usd,
    }


def pending_work(state: RunState) -> bool:
    """Plans waiting for a human: in a pending batch, or drafted but not yet batched."""
    if any(b.status == "pending" for b in (state.get("batches") or {}).values()):
        return True
    return any(
        p.status == "draft" and p.assignments or p.status == "escalated" and not p.batch_id
        for p in (state.get("plans") or {}).values()
    )


def to_fulfil(state: RunState) -> list[str]:
    return [k for k, p in (state.get("plans") or {}).items() if p.status == "approved"]


def legal_steps(state: RunState) -> tuple[list[Step], Step, bool]:
    """Return (legal next steps, default step, is_review_point).

    Invariants enforced here, not in a prompt: nothing is held or sent before approval; comms only follow fulfilment;
    the run cannot loop forever. The LLM supervisor is consulted only at review points with a real choice to make.
    """
    last = state.get("last_step", "start")
    if state.get("supervisor_turns", 0) >= MAX_SUPERVISOR_TURNS or state.get("stop"):
        return ["end"], "end", False
    if state.get("event") is None:
        if last == "sensing":  # sensing ran and found nothing actionable
            return ["end"], "end", False
        return ["sensing"], "sensing", False
    if last in ("approval", "fulfil") and to_fulfil(state):  # finish what the human approved first
        return ["fulfil"], "fulfil", False
    if last == "fulfil":
        return ["comms"], "comms", False
    if state.get("unseen_notices"):  # a new NOTAM is always read before anything else is approved or sent
        return ["sensing"], "sensing", True
    if last == "approval":
        return ["approval", "end"], "approval", False
    if last == "sensing":
        ev = state["event"]
        if ev.confidence < LOW_CONFIDENCE and state.get("sensing_attempts", 0) < 2:
            return ["sensing", "impact"], "sensing", True
        return ["impact"], "impact", True
    if last == "impact":
        return ["rebooking"], "rebooking", True
    if last == "rebooking":
        return ["care"], "care", False
    if last == "care":
        if state.get("rework") and state.get("rework_rounds", 0) < 1:
            return ["rebooking", "approval"], "approval", True
        return ["approval"], "approval", True
    if last == "comms":
        return (["approval"], "approval", False) if pending_work(state) else (["end"], "end", False)
    return [_continue_step(state)], _continue_step(state), False


def _continue_step(state: RunState) -> Step:
    last = state.get("last_step", "start")
    nxt: dict[str, Step] = {"sensing": "impact", "impact": "rebooking", "rebooking": "care", "care": "approval"}
    if last in nxt:
        return nxt[last]
    return "approval" if pending_work(state) else "end"
