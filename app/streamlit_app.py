"""SkyRec ops UI. Five tabs; Replay mode needs no API key.   make app"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # hosts that don't install the package (e.g. Cloud)

from app import jobs, views  # noqa: E402
from app.data import RunView, demo_available, first_approval_index, live_runs, load_demo, load_live, timeline
from core.config import get_settings  # noqa: E402
from scripts.seed import seed  # noqa: E402

st.set_page_config(page_title="SkyRec · Falcon Air", layout="wide")
st.markdown(
    """<style>
.block-container {padding-top: 2rem; max-width: 1400px}
.msg {border-left: 3px solid #0F766E; padding: .75rem 1rem; background: rgba(15,118,110,.06); border-radius: 4px}
</style>""",
    unsafe_allow_html=True,
)

ss = st.session_state
has_key = not get_settings().replay_only

# --- sidebar --------------------------------------------------------------------------------------------------
with st.sidebar:
    st.title("SkyRec")
    st.caption("Disruption-recovery copilot for Falcon Air (fictional), hub AUH. Prototype; all data synthetic.")
    ss.setdefault("replay", True)
    if not has_key:
        ss.replay = True
    replay = st.toggle(
        "Replay mode",
        key="replay",
        disabled=not has_key,
        help="Plays back a recorded live run. On automatically when no GEMINI_API_KEY is set.",
    )
    if not has_key:
        st.info("No GEMINI_API_KEY: showing a recorded run.")
    offline = False
    if not replay:
        offline = st.checkbox("Rules only (no LLM calls)", value=False)
        runs = live_runs()
        current = ss.get("run_id")
        if current and current not in runs:  # a run just started has no checkpoint yet
            runs.insert(0, current)
        if runs:
            ss.run_id = st.selectbox("Run", runs, index=runs.index(current) if current in runs else 0)
    st.divider()
    st.caption(
        "Decided by: **Rules** (countable, auditable) · **LLM** (language, exceptions) · **Human** (approval). "
        "Nothing is held or sent before a duty manager approves."
    )


# --- controllers ----------------------------------------------------------------------------------------------
REPLAY_STEP_MAX, REPLAY_STEP_MIN = 2.5, 0.5  # seconds on screen per recorded step: real order, compressed pacing


def replay_rows() -> tuple[pd.DataFrame, int, list[float]]:
    final = load_demo_cached("final")
    rows = timeline(final)
    pause_at = first_approval_index(final.events)
    pause_time = pd.Timestamp(final.events[pause_at]["timestamp"]) if pause_at < len(final.events) else None
    n_before = int((rows.time < pause_time).sum()) if pause_time is not None else len(rows)
    offsets = (rows.seconds.clip(REPLAY_STEP_MIN, REPLAY_STEP_MAX) + 0.3).cumsum().tolist()
    return rows, n_before, offsets


@st.cache_resource(show_spinner="Loading recorded run…")
def load_demo_cached(stage: str) -> RunView:
    return load_demo(stage)


@st.cache_resource(show_spinner="Reading run state…", max_entries=4)
def load_live_cached(run_id: str, stamp: float) -> RunView:
    return load_live(run_id)


def live_view(run_id: str) -> RunView:
    db = get_settings().runs_dir / run_id / "checkpoints.db"
    return load_live_cached(run_id, db.stat().st_mtime if db.exists() else 0.0)


def current_view() -> RunView | None:
    if replay:
        phase = ss.get("replay_phase", "idle")
        return None if phase in ("idle", "playing1") else load_demo_cached("paused" if phase == "paused" else "final")
    run_id = ss.get("run_id")
    job = jobs.get(run_id) if run_id else None
    if not run_id or (job and job.status == "running"):
        return None
    return live_view(run_id)


# --- header -----------------------------------------------------------------------------------------------------
st.markdown("### Falcon Air · AUH airspace closure recovery")
view = current_view()
event = view.state.get("event") if view else None
st.caption(
    f"NOTAM {event.notice_id}: {event.cause}. Closed {views.hhmm(event.start)}–{views.hhmm(event.end)[-5:]} GST."
    if event
    else "Scenario: NOTAMs for 2 Sep 2026 are waiting in the ops feed."
)

tab_ops, tab_appr, tab_pax, tab_led, tab_val = st.tabs(
    ["Ops board", "Approval queue", "Passenger view", "Decision ledger + trace", "Value"]
)

# --- 1. Ops board -----------------------------------------------------------------------------------------------
with tab_ops:
    b1, b2 = st.columns([1, 4])
    if replay:
        if b1.button("Trigger closure", type="primary", disabled=not demo_available()):
            ss.replay_phase, ss.replay_t0 = "playing1", time.time()
            st.rerun()
        b2.caption("Replay: a recorded live Gemini run, played back at compressed speed.")
    else:
        if b1.button("Trigger closure", type="primary", disabled=jobs.busy()):
            if not get_settings().db_path.exists():  # fresh deploy: build the synthetic airline once
                with st.spinner("Building the synthetic airline database…"):
                    seed(get_settings().db_path)
            ss.run_id = jobs.start(offline=offline).run_id
            st.rerun()
        b2.caption("Live: agents run now against the MCP servers and Gemini.")

    @st.fragment(
        run_every=0.5
        if (replay and ss.get("replay_phase") in ("playing1", "playing2")) or (not replay and jobs.busy())
        else None
    )
    def progress() -> None:
        st.markdown("**Agent progress**")
        if replay:
            phase = ss.get("replay_phase", "idle")
            if phase == "idle":
                st.caption("Press Trigger closure to start.")
                return
            rows, n_before, offsets = replay_rows()
            elapsed = time.time() - ss.replay_t0
            if phase == "playing1":
                shown = sum(1 for o in offsets[:n_before] if o <= elapsed)
                views.progress_table(rows.head(shown))
                if shown >= n_before:
                    ss.replay_phase = "paused"
                    st.rerun(scope="app")
            elif phase == "playing2":
                base = offsets[n_before - 1] if n_before else 0
                shown = n_before + sum(1 for o in offsets[n_before:] if o - base <= elapsed)
                views.progress_table(rows.head(shown))
                if shown >= len(rows):
                    ss.replay_phase = "done"
                    st.rerun(scope="app")
            else:
                views.progress_table(rows.head(n_before if phase == "paused" else len(rows)))
                if phase == "paused":
                    st.success("Plans are ready. The run is paused for the duty manager: open the Approval queue.")
            return
        run_id = ss.get("run_id")
        if not run_id:
            st.caption("Press Trigger closure to start a live run.")
            return
        job = jobs.get(run_id)
        rows = timeline(load_live(run_id) if job and job.status == "running" else live_view(run_id))
        views.progress_table(rows)
        if job and job.status == "error":
            st.error(job.error)
        elif job and job.status != "running" and ss.get("seen_status") != (run_id, job.status):
            ss.seen_status = (run_id, job.status)
            st.rerun(scope="app")

    progress()
    if view:
        views.kpis(view)
        views.ops_details(view)

# --- 2. Approval queue ------------------------------------------------------------------------------------------
with tab_appr:
    if view is None or not view.interrupt:
        st.info("Nothing waiting for approval." if view else "Trigger the closure on the Ops board first.")
    else:
        if view.state.get("briefing"):
            st.info(f"**Supervisor briefing.** {view.state['briefing']}")
        batches = view.interrupt["batches"]
        overview = pd.DataFrame(batches)
        overview["escalation_reasons"] = overview.escalation_reasons.map(
            lambda d: ", ".join(f"{k.replace('FA-CARE-', '')} ×{v}" for k, v in d.items())
        )
        cols = [
            "batch_id",
            "title",
            "pnrs",
            "passengers",
            "escalated",
            "llm_decided",
            "care_cost_aed",
            "escalation_reasons",
        ]
        st.dataframe(overview[cols], hide_index=True, width="stretch")
        decisions: dict[str, dict] = ss.setdefault("decisions", {})
        ids = [b["batch_id"] for b in batches]
        bid = st.selectbox(
            "Review a batch",
            ids,
            format_func=lambda x: next(
                f"{b['title']} · {b['pnrs']} bookings · {b['escalated']} escalated"
                for b in batches
                if b["batch_id"] == x
            ),
        )
        batch = view.batches[bid]
        st.dataframe(
            views.batch_table(view, bid),
            hide_index=True,
            width="stretch",
            height=300,
            column_config={"why": st.column_config.TextColumn(width="large")},
        )
        c1, c2 = st.columns([1, 2])
        action = c1.radio(
            "Decision for this batch", ["Approve", "Escalate", "Leave"], index=2, key=f"act-{bid}", horizontal=True
        )
        approve_esc = c2.multiselect(
            "Also approve these escalated bookings individually", batch.escalated_pnrs, key=f"esc-{bid}"
        )
        e1, e2, e3 = st.columns([2, 2, 1])
        pnr = e1.selectbox("Edit one booking", ["—", *batch.pnrs], key=f"ep-{bid}")
        flight = e2.text_input("Move it to flight", placeholder="e.g. FA905/02SEP", key=f"ef-{bid}")
        cabin = e3.selectbox("Cabin", ["same", "F", "J", "Y"], key=f"ec-{bid}")
        edits = (
            [
                {
                    "pnr": pnr,
                    "flight_no": flight.strip().upper(),
                    "cabin": None if cabin == "same" else cabin,
                    "note": "Duty manager edit",
                }
            ]
            if pnr != "—" and flight.strip()
            else []
        )
        if action != "Leave" or edits or approve_esc:
            decisions[bid] = {
                "batch_id": bid,
                "action": "escalate" if action == "Escalate" else "approve",
                "edits": edits,
                "approve_escalated": approve_esc,
            }
        else:
            decisions.pop(bid, None)
        if decisions:
            st.caption(
                "Pending decisions: "
                + "; ".join(
                    f"{d['batch_id']} {d['action']}"
                    + (f" +{len(d['edits'])} edit" if d["edits"] else "")
                    + (f" +{len(d['approve_escalated'])} escalated" if d["approve_escalated"] else "")
                    for d in decisions.values()
                )
            )
        s1, s2, s3 = st.columns([1, 1, 3])
        approve_all = s1.button("Approve all batches", type="primary")
        submit = s2.button(f"Submit {len(decisions)} decision(s)", disabled=not decisions)
        s3.caption(
            "Approving a batch approves its routine plans. Escalated plans need an individual approval "
            "(FA-CARE-9.x). Submitting resumes the paused run."
        )
        if approve_all or submit:
            payload = {
                "decisions": [{"batch_id": b["batch_id"], "action": "approve"} for b in batches]
                if approve_all
                else list(decisions.values())
            }
            ss.decisions = {}
            if replay:
                ss.replay_phase, ss.replay_t0 = "playing2", time.time()
                st.toast("Replay: the recorded run approved all batches; playing back what happened next.")
            else:
                jobs.start(ss.run_id, resume=payload, offline=offline)
            st.rerun()

# --- 3-5 --------------------------------------------------------------------------------------------------------
with tab_pax:
    views.passenger(view) if view else st.info("Trigger the closure on the Ops board first.")
with tab_led:
    views.ledger(view) if view else st.info("Trigger the closure on the Ops board first.")
with tab_val:
    views.value(view) if view else st.info("Trigger the closure on the Ops board first.")
