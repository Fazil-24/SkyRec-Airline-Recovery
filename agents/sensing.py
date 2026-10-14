"""Sensing agent: raw NOTAM / ops text -> structured DisruptionEvent (LLM, with a deterministic ICAO-field fallback)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from langgraph.runtime import Runtime
from pydantic import BaseModel, Field

from agents.state import RunContext, RunState, llm_fields, prompt
from core.llm import LLMUnavailable
from core.models import DisruptionEvent
from core.scenario import HUB, to_gst

HUB_ICAO = "OMAA"


class SensingResult(BaseModel):
    relevant: bool = Field(description="True if any notice closes or restricts operations at AUH")
    event: DisruptionEvent | None = None


def parse_notam(notice: dict) -> DisruptionEvent | None:
    """Fallback: read ICAO B) / C) fields (UTC, YYMMDDhhmm) from a notice that names OMAA."""
    text = notice["text"]
    b, c = re.search(r"\bB\)\s*(\d{10})", text), re.search(r"\bC\)\s*(\d{10})(\s*EST)?", text)
    if HUB_ICAO not in text or not (b and c) or "CLSD" not in text:
        return None

    def utc(v: str) -> datetime:
        return datetime.strptime(v, "%y%m%d%H%M").replace(tzinfo=UTC)

    rev = re.search(r"NOTAMR\s+(\S+)", text)
    return DisruptionEvent(
        notice_id=notice["notice_id"],
        airport=HUB,
        start=to_gst(utc(b.group(1))),
        end=to_gst(utc(c.group(1))),
        cause="Airspace closure (parsed from NOTAM fields)",
        confidence=0.65 if c.group(2) else 0.75,
        supersedes=rev.group(1) if rev else None,
        notes="End time is an estimate (EST)." if c.group(2) else "",
    )


async def sensing(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx = runtime.context
    notices = await ctx.toolbox.call("get_closure_notices")
    previous = state.get("event")
    user = (
        f"Current event: {previous.model_dump_json() if previous else 'none'}\n"
        f"Supervisor instructions: {state.get('instructions') or 'none'}\n"
        f"Notices (newest first):\n{json.dumps(notices, indent=1)}"
    )
    try:
        res = await ctx.llm.generate(system=prompt("sensing"), prompt=user, schema=SensingResult)
        event = res.value.event if res.value.relevant else None
        fields = llm_fields(res)
    except LLMUnavailable as exc:
        event = next((e for n in notices if (e := parse_notam(n))), None)
        fields = {"decided_by": "rules", "rationale": f"LLM unavailable ({exc}); parsed ICAO fields."}

    if event is not None and event.end <= event.start:
        event, fields["rationale"] = None, "Rejected: end before start."
    if event is not None:
        event = event.model_copy(update={"start": to_gst(event.start), "end": to_gst(event.end)})
    replan = bool(previous and event and (event.start, event.end) != (previous.start, previous.end))

    ctx.ledger.record(
        ctx.ledger.new(
            "sensing",
            HUB,
            f"Closure {event.start:%d %b %H:%M}–{event.end:%H:%M} GST (notice {event.notice_id})"
            if event
            else "No AUH closure",
            key=f"{len(state.get('history', []))}",
            inputs_summary=f"{len(notices)} notices: {', '.join(n['notice_id'] for n in notices)}",
            rationale=fields.pop("rationale", event.notes if event else ""),
            confidence=event.confidence if event else 1.0,
            alternatives_considered=[n["notice_id"] for n in notices if not event or n["notice_id"] != event.notice_id],
            business_value="Turns a UTC NOTAM into the exact local window that defines which flights are affected.",
            **fields,
        )
    )
    return {
        "event": event or previous,
        "seen_notices": [n["notice_id"] for n in notices],
        "unseen_notices": [],
        "sensing_attempts": state.get("sensing_attempts", 0) + 1,
        "replan": replan,
        "last_step": "sensing",
        "history": ["sensing"],
    }
