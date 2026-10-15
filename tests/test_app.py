"""UI smoke tests on the recorded demo (Replay mode): every tab renders in every phase, approval advances the replay."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from app.data import demo_available
from core.config import REPO_ROOT

pytestmark = pytest.mark.skipif(not demo_available(), reason="runs/demo not recorded")
APP = str(REPO_ROOT / "app" / "streamlit_app.py")


def run(phase: str) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["replay_phase"] = phase
    at.session_state["replay_t0"] = 0.0
    return at.run()


def text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption] + [i.value for i in at.info]
    return " ".join(str(p) for p in parts)


def test_idle_shows_trigger_and_no_errors() -> None:
    at = run("idle")
    assert not at.exception
    assert [b.label for b in at.button] == ["Trigger closure"]


def test_paused_approval_queue_renders_and_approving_continues_replay() -> None:
    at = run("paused")
    assert not at.exception, at.exception
    assert "Supervisor briefing" in text(at)
    assert at.selectbox[0].label == "Review a batch" or any(s.label == "Review a batch" for s in at.selectbox)
    approve = next(b for b in at.button if b.label == "Approve all batches")
    at = approve.click().run()
    assert not at.exception
    assert at.session_state["replay_phase"] == "playing2"


def test_done_renders_all_tabs() -> None:
    at = run("done")
    assert not at.exception, at.exception
    body = text(at)
    for heading in ("Before", "Entitlements", "Message sent", "Decision trail", "Step timeline"):
        assert heading in body
    assert any("Faster to a full plan" in m.label for m in at.metric)
