"""Run the AUH closure scenario end to end in the terminal.  make run-cli  [ARGS="--offline --auto-approve --extend"]"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections import Counter

from agents.runner import RunHandle, new_run_id, open_run
from core.llm import LLMUnavailable, make_llm
from core.metrics import skyrec_metrics
from scripts.scenario import publish_notice


def describe(node: str, update: dict) -> str:
    if node == "supervisor":
        return f"supervisor -> {update.get('next_step')}"
    if node == "sensing" and (ev := update.get("event")):
        return f"sensing: closure {ev.start:%d %b %H:%M}-{ev.end:%H:%M} GST, confidence {ev.confidence:.2f}"
    if node == "impact":
        plans = update.get("plans", {})
        return (
            f"impact: {len(update.get('affected_flights', []))} flights, {len(plans)} new bookings\n    "
            + "\n    ".join(update.get("impact_summary", []))
        )
    if node in ("rebooking", "care", "fulfil", "comms", "approval"):
        plans = update.get("plans", {}).values()
        by = Counter(p.status for p in plans)
        extra = f", {Counter(p.decided_by for p in plans)}" if node == "rebooking" else ""
        if node == "care":
            extra = f", care report {update.get('care_report', {}) | {'rooms_left': '...'}}"
        if node == "comms":
            extra = f", {len(update.get('messages', {}))} messages"
        return f"{node}: {dict(by)}{extra}"
    return node


def decide(payload: dict, auto: bool) -> dict:
    print("\n=== APPROVAL QUEUE ===")
    if payload.get("briefing"):
        print(f"Supervisor briefing: {payload['briefing']}")
    for b in payload["batches"]:
        print(
            f"  {b['batch_id']:<12} {b['title']:<42} {b['pnrs']:>4} PNRs {b['passengers']:>5} pax  "
            f"escalated {b['escalated']:>3}  LLM {b['llm_decided']:>3}  care AED {b['care_cost_aed']:,}"
        )
    if auto:
        print("  --auto-approve: approving all batches (escalated plans stay with the duty manager)")
        return {"decisions": [{"batch_id": b["batch_id"], "action": "approve"} for b in payload["batches"]]}
    decisions = []
    for b in payload["batches"]:
        ans = input(f"{b['batch_id']} [a]pprove / [e]scalate / [s]kip / [A]pprove rest / [q]uit: ").strip() or "a"
        if ans == "q":
            return {"decisions": decisions, "stop": True}
        if ans == "A":
            decisions += [
                {"batch_id": x["batch_id"], "action": "approve"}
                for x in payload["batches"][payload["batches"].index(b) :]
            ]
            break
        if ans in ("a", "e"):
            decisions.append({"batch_id": b["batch_id"], "action": "approve" if ans == "a" else "escalate"})
    return {"decisions": decisions}


async def drive(run: RunHandle, auto: bool, extend: bool) -> None:
    resume, extended = None, False
    while True:
        async for chunk in run.stream(resume):
            for node, update in chunk.items():
                if node != "__interrupt__" and update:
                    print(f"[{time.strftime('%H:%M:%S')}] {describe(node, update)}")
        payload = await run.pending_interrupt()
        if extend and not extended and (await run.state()).get("messages"):
            # Once passengers have been contacted, the closure is extended. A finished run is simply re-invoked:
            # its state is kept and the supervisor sees the new NOTAM on its next turn.
            publish_notice(run.context.run_dir / "skyrec.db")
            print("\n*** Scenario: NOTAM A2251/26 published (closure extended) ***")
            extended = True
            if payload is None:
                resume = None
                continue
        if payload is None:
            return
        resume = decide(payload, auto)


def summary(run: RunHandle, state: dict, elapsed: float) -> None:
    plans = state.get("plans", {}).values()
    decisions = run.context.ledger.for_run()
    llm = [d for d in decisions if d.decided_by == "llm"]
    print("\n=== RUN SUMMARY ===")
    print(f"run_id          {run.context.run_id}   ({elapsed:.0f}s)")
    print(f"plans           {dict(Counter(p.status for p in plans))}")
    print(f"decided by      {dict(Counter(p.decided_by for p in plans))}")
    print(f"escalations     {dict(Counter(c for p in plans for c in p.escalations))}")
    print(
        f"messages        {len(state.get('messages', {}))}  {dict(Counter(m.language for m in state.get('messages', {}).values()))}"
    )
    print(f"ledger          {len(decisions)} decisions, {len(llm)} by LLM")
    print(
        f"LLM tokens      in {sum(d.tokens_in for d in decisions):,} / out {sum(d.tokens_out for d in decisions):,}"
        f"   est. cost ${sum(d.cost_usd for d in decisions):.4f} (estimate, see config/pricing.yaml)"
    )
    print(f"MCP tool calls  {dict(run.context.toolbox.calls)}")
    print(f"artefacts       {run.context.run_dir}")


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true", help="no Gemini: every agent uses its rules fallback")
    ap.add_argument("--auto-approve", action="store_true", help="approve every batch without prompting")
    ap.add_argument("--extend", action="store_true", help="publish the closure-extension NOTAM after the first round")
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--metrics", action="store_true", help="only (re)compute metrics.json for --run-id")
    args = ap.parse_args()
    try:
        llm = make_llm(offline=args.offline)
    except LLMUnavailable as exc:
        sys.exit(f"{exc}. Set GEMINI_API_KEY in .env or pass --offline.")
    run_id = args.run_id or new_run_id("offline" if args.offline else "skyrec")
    print(f"SkyRec run {run_id} ({type(llm).__name__})")
    started = time.perf_counter()
    async with open_run(run_id, llm) as run:
        if not args.metrics:
            await drive(run, args.auto_approve, args.extend)
        state = await run.state()
        summary(run, state, time.perf_counter() - started)
        m = skyrec_metrics(run_id, run.context.run_dir, state.get("plans", {}), run.context.ledger.for_run())
        print(
            f"metrics         high-priority planned in {m.minutes_to_high_priority_plans} min, all in "
            f"{m.minutes_to_all_plans} min, {m.share_planned_before_departure:.0%} before departure, "
            f"{m.llm_calls} LLM calls, ${m.cost_usd}  -> {run.context.run_dir / 'metrics.json'}"
        )


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    asyncio.run(main())
