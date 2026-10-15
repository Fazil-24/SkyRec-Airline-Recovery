"""The whole graph against a seeded DB, with a scripted fake LLM: order, approval gate, re-plan, ledger."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from agents.runner import RunHandle, open_run
from core.config import get_settings
from core.llm import OfflineLLM
from core.models import (
    Assignment,
    DisruptionEvent,
    ExceptionBatchResult,
    ExceptionChoice,
    ImpactSummary,
    MessageTemplate,
    SupervisorDecision,
)
from core.scenario import CLOSURE_END, CLOSURE_START
from scripts.scenario import publish_notice
from tests.fakes import ScriptedLLM


@pytest.fixture
def isolated(seeded_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SKYREC_DB_PATH", str(seeded_db))
    monkeypatch.setenv("SKYREC_RUNS_DIR", str(tmp_path / "runs"))
    get_settings.cache_clear()
    yield tmp_path / "runs"
    get_settings.cache_clear()


def scripted() -> ScriptedLLM:
    from agents.sensing import SensingResult

    def sensing(prompt: str) -> SensingResult:
        extended = "A2251/26" in prompt
        end = CLOSURE_END.replace(hour=16) if extended else CLOSURE_END
        return SensingResult(
            relevant=True,
            event=DisruptionEvent(
                notice_id="A2251/26" if extended else "A2240/26",
                airport="AUH",
                start=CLOSURE_START,
                end=end,
                cause="airspace closure",
                confidence=0.9,
                supersedes="A2240/26" if extended else None,
            ),
        )

    def supervisor(prompt: str) -> SupervisorDecision:
        default = prompt.split("Default: ")[1].split("\n")[0]  # follow the guard's default
        return SupervisorDecision(next_step=default, reason="scripted", briefing="Approve tier 1 first.")

    def exceptions(prompt: str) -> ExceptionBatchResult:
        cases = json.loads(prompt.split("Cases:\n", 1)[1])
        out = []
        for c in cases:
            ids = [p["pax_id"] for p in c["party"]]
            opt = next((o for o in c["options"] if o["free"][c["cabin"]] >= len(ids)), None)
            out.append(
                ExceptionChoice(
                    pnr=c["pnr"],
                    action="rebook" if opt else "escalate",
                    confidence=0.8,
                    rationale="scripted",
                    assignments=[Assignment(flight_no=opt["flight_no"], cabin=c["cabin"], pax_ids=ids)] if opt else [],
                )
            )
        return ExceptionBatchResult(choices=out)

    return ScriptedLLM(
        {
            "SensingResult": sensing,
            "SupervisorDecision": supervisor,
            "ExceptionBatchResult": exceptions,
            "ImpactSummary": lambda _: ImpactSummary(summary=["a", "b", "c"]),
            "MessageTemplate": lambda _: MessageTemplate(
                subject="New flight {new_flight}",
                body="Hi {first_name} {pnr} {new_flight} {new_dep} {extras} {decline_link}",
            ),
        }
    )


async def run_until_pause(run: RunHandle, resume: dict | None = None) -> dict | None:
    async for _ in run.stream(resume):
        pass
    return await run.pending_interrupt()


def holds(db: Path) -> int:
    con = sqlite3.connect(db)
    n = sum(
        con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("seat_holds", "room_holds", "meal_vouchers")
    )
    con.close()
    return n


async def test_full_run_with_approval_gate_and_replan(isolated: Path) -> None:
    llm = scripted()
    async with open_run("t1", llm) as run:
        db = run.context.run_dir / "skyrec.db"
        payload = await run_until_pause(run)

        # Paused for the human: plans exist, nothing has been held, issued or sent.
        state = await run.state()
        assert payload and payload["batches"] and payload["briefing"] == "Approve tier 1 first."
        assert len(state["plans"]) > 3000 and holds(db) == 0 and not state.get("messages")
        assert [b["tier"] for b in payload["batches"]] == sorted(b["tier"] for b in payload["batches"])

        # Approve only the first batch.
        first = payload["batches"][0]
        payload = await run_until_pause(run, {"decisions": [{"batch_id": first["batch_id"], "action": "approve"}]})
        state = await run.state()
        notified = {k for k, p in state["plans"].items() if p.status == "notified"}
        assert notified and set(state["messages"]) == notified
        batch_pnrs = set(state["batches"][first["batch_id"]].pnrs)
        assert notified <= batch_pnrs  # nobody outside the approved batch was contacted
        assert all(state["plans"][k].status == "escalated" for k in batch_pnrs - notified)
        assert holds(db) > 0

        # Closure extension: the supervisor must notice the new NOTAM and re-plan before more approvals.
        publish_notice(db)
        payload = await run_until_pause(run, {"decisions": []})
        state = await run.state()
        assert state["event"].end.hour == 16
        assert all(
            p.new_dep is None or p.new_dep >= state["event"].end
            for p in state["plans"].values()
            if p.status in ("draft", "escalated")
        )

        # Approve everything still queued (including round-1 partial batches): settled plans must not be touched,
        # and re-planned passengers' vouchers are topped up rather than failing.
        notified_before = {k for k, p in state["plans"].items() if p.status == "notified"}
        payload = await run_until_pause(
            run, {"decisions": [{"batch_id": b["batch_id"], "action": "approve"} for b in payload["batches"]]}
        )
        state = await run.state()
        assert not any(p.status == "failed" for p in state["plans"].values())
        assert all(state["plans"][k].status == "notified" for k in notified_before)

        # Stop the run.
        assert await run_until_pause(run, {"decisions": [], "stop": True}) is None
        ledger = run.context.ledger.for_run()

    by = {d.decided_by for d in ledger}
    agents = {d.agent for d in ledger}
    assert by == {"rules", "llm", "human"}
    assert {"supervisor", "sensing", "impact", "rebooking", "care", "approval", "fulfil", "comms"} <= agents
    assert all(d.policy_citations for d in ledger if d.agent == "care" and "No entitlements" not in d.decision)
    assert any(name == "ExceptionBatchResult" for name, _ in llm.calls)
    assert not any("Person" in prompt or "@example.com" in prompt for _, prompt in llm.calls)  # no PII to the LLM


async def test_offline_run_uses_rules_fallbacks(isolated: Path) -> None:
    async with open_run("t2", OfflineLLM()) as run:
        payload = await run_until_pause(run)
        assert payload and payload["batches"]
        ledger = run.context.ledger.for_run()
    assert {d.decided_by for d in ledger} == {"rules"}
    sensing = next(d for d in ledger if d.agent == "sensing")
    assert "06:00" in sensing.decision and "14:00" in sensing.decision  # UTC NOTAM parsed to GST
