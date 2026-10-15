"""Phase 4: policy RAG, log redaction, LLM failover and cost capture, run metrics."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from core.config import REPO_ROOT, Settings
from core.llm import GeminiLLM, LLMUnavailable, estimate_cost
from core.logging import redact
from core.metrics import NOTICE_RECEIVED, summarise
from core.models import ImpactSummary
from core.rag import PolicyIndex, parse_policy
from tests.factories import pax, plan

# --- policy RAG ---------------------------------------------------------------------------------------------


def lexical_index() -> PolicyIndex:
    return PolicyIndex(parse_policy(), np.zeros((0, 0), dtype=np.float32))


def test_policy_parses_one_chunk_per_clause() -> None:
    clauses = parse_policy()
    ids = [c.clause_id for c in clauses]
    assert len(ids) == len(set(ids)) >= 40
    assert all(c.section and c.text for c in clauses)


def test_every_clause_cited_in_code_exists_in_policy() -> None:
    """Drift guard: rules and prompts may only cite clauses the policy actually contains."""
    cited = set()
    for path in [
        *REPO_ROOT.glob("agents/**/*.py"),
        *REPO_ROOT.glob("agents/prompts/*.md"),
        REPO_ROOT / "core/scoring.py",
    ]:
        cited |= set(re.findall(r"FA-CARE-\d+\.\d+", path.read_text(encoding="utf-8")))
    assert cited and lexical_index().check(sorted(cited)) == []


@pytest.mark.parametrize(
    ("query", "clause"),
    [
        ("transit passenger without UAE entry eligibility airside hotel", "FA-CARE-4.3"),
        ("meal voucher wait 6 hours", "FA-CARE-5.2"),
        ("passenger based in Abu Dhabi taxi home", "FA-CARE-6.3"),
        ("unaccompanied minor escort guardian", "FA-CARE-7.1"),
    ],
)
def test_lexical_fallback_retrieves_the_right_clause(query: str, clause: str) -> None:
    hits = lexical_index().search(query, k=3)
    assert clause in [h.clause_id for h in hits] and hits[0].method == "tfidf"


# --- logging --------------------------------------------------------------------------------------------------


def test_redaction_masks_pii_keys_and_patterns() -> None:
    out = redact({"first_name": "Aisha", "note": "call +971 501 234 5678 or aisha.k@example.com", "pnr": "ABC123"})
    assert out["first_name"] == "[redacted]" and out["pnr"] == "ABC123"
    assert "[phone]" in out["note"] and "[email]" in out["note"] and "example.com" not in out["note"]


# --- LLM failover and cost -------------------------------------------------------------------------------------


class _Resp:
    def __init__(self, text: str) -> None:
        self.text = text
        self.function_calls = None
        self.usage_metadata = type(
            "U", (), {"prompt_token_count": 100, "candidates_token_count": 20, "thoughts_token_count": 10}
        )()


class _FakeModels:
    def __init__(self) -> None:
        self.models_called: list[str] = []

    async def generate_content(self, model: str, contents, config):  # noqa: ANN001
        from google.genai import errors

        self.models_called.append(model)
        if model == "flash":
            raise errors.APIError(503, {"error": {"message": "high demand", "status": "UNAVAILABLE"}})
        return _Resp('{"summary": ["a", "b", "c"]}')


def _fake_llm() -> tuple[GeminiLLM, _FakeModels]:
    llm = GeminiLLM(
        Settings(
            gemini_api_key="test",
            gemini_model="flash",
            gemini_model_lite="lite",
            gemini_max_retries=3,
            gemini_timeout_s=5,
        )
    )
    fake = _FakeModels()
    llm.client = type("C", (), {"aio": type("A", (), {"models": fake})()})()
    return llm, fake


async def test_flash_outage_fails_over_to_lite_and_opens_breaker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.llm.asyncio.sleep", lambda *_: _noop())
    llm, fake = _fake_llm()
    res = await llm.generate(system="s", prompt="p", schema=ImpactSummary)
    assert fake.models_called == ["flash", "flash", "lite"] and res.model == "lite"
    assert res.tokens_in == 100 and res.tokens_out == 30 and res.cost_usd == estimate_cost("lite", 100, 30)
    fake.models_called.clear()
    await llm.generate(system="s", prompt="p", schema=ImpactSummary)  # breaker open: straight to lite
    assert fake.models_called == ["lite"] and llm.stats["failovers"] == 1


async def test_non_retryable_error_raises_unavailable() -> None:
    llm, fake = _fake_llm()

    async def bad(**_):  # noqa: ANN003
        from google.genai import errors

        raise errors.APIError(400, {"error": {"message": "bad request", "status": "INVALID_ARGUMENT"}})

    fake.generate_content = bad
    with pytest.raises(LLMUnavailable, match="400"):
        await llm.generate(system="s", prompt="p", schema=ImpactSummary, lite=True)


async def _noop() -> None:
    return None


def test_cost_estimate_uses_pricing_config() -> None:
    assert estimate_cost("gemini-3.8-flash", 1_000_000, 0) == pytest.approx(0.75)
    assert estimate_cost("unknown-model", 0, 1_000_000) == pytest.approx(5.0)


# --- metrics ---------------------------------------------------------------------------------------------------


def test_metrics_share_before_departure_and_high_priority_time() -> None:
    early = plan([pax(pnr="AAA111")], tier=1, original_dep=NOTICE_RECEIVED + timedelta(minutes=30))
    late = plan([pax(pnr="BBB222")], tier=6, original_dep=NOTICE_RECEIVED + timedelta(hours=5))
    plans = {"AAA111": early, "BBB222": late}
    elapsed = {"AAA111": timedelta(minutes=45), "BBB222": timedelta(minutes=50)}
    m = summarise(
        "r", "baseline", "simulation", plans, elapsed, {"calls": 2, "tokens_in": 0, "tokens_out": 0, "cost": 0.01}, 0
    )
    assert m.share_planned_before_departure == 0.5  # first planned after its departure, second before
    assert m.minutes_to_high_priority_plans == 45.0 and m.minutes_to_all_plans == 50.0
    assert m.passengers_recovered == 0 and m.cost_per_recovered_pax_usd is None


def test_metrics_missing_plan_times_report_none() -> None:
    p = plan([pax(pnr="AAA111")], tier=1)
    m = summarise(
        "r", "skyrec", "measured", {"AAA111": p}, {}, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0}, 0
    )
    assert m.minutes_to_high_priority_plans is None


def test_run_log_has_events_and_no_pii(tmp_path: Path) -> None:
    from core.logging import log, start_run_log

    start_run_log("log-test", tmp_path)
    log.info("tool_call", tool="list_passengers", result={"first_name": "Aisha", "email": "a@example.com"})
    text = (tmp_path / "run.log.jsonl").read_text(encoding="utf-8")
    assert '"run_id": "log-test"' in text and "tool_call" in text
    assert "Aisha" not in text and "example.com" not in text
