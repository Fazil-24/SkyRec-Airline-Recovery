"""Tab renderers. Each takes a RunView; none of them calls MCP or Gemini (D-003 / architecture rule)."""

from __future__ import annotations

from collections import Counter
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from app.data import RunView, timeline
from core.rag import get_index
from core.scenario import to_gst
from core.scoring import TIER_NAMES

ACCENT, MUTED = "#0F766E", "#64748B"  # one accent; slate for the baseline/reference (validated, labels always shown)
BY_LABEL = {"rules": "Rules", "llm": "LLM", "human": "Human"}


def hhmm(value: Any) -> str:
    return f"{to_gst(value):%d %b %H:%M}" if value else "—"


def plan_rows(view: RunView, pnrs: list[str]) -> pd.DataFrame:
    rows = []
    for k in pnrs:
        p = view.plans[k]
        rows.append(
            {
                "PNR": k,
                "pax": p.party_size,
                "tier": p.priority.tier,
                "from": p.original_flight.split("/")[0],
                "was": hhmm(p.original_dep),
                "new flight": " + ".join(a.flight_no for a in p.assignments) or "—",
                "new dep": hhmm(p.new_dep),
                "care AED": p.care_cost_aed,
                "decided by": BY_LABEL[p.decided_by],
                "escalations": ", ".join(p.escalations),
                "status": p.status,
                "why": p.rationale,
            }
        )
    return pd.DataFrame(rows)


# --- 1. Ops board -------------------------------------------------------------------------------------------


def kpis(view: RunView) -> None:
    plans = view.plans.values()
    status = Counter(p.status for p in plans)
    cols = st.columns(5)
    cols[0].metric("Affected flights", len(view.state.get("affected_flights") or []))
    cols[1].metric("Bookings", f"{len(view.plans):,}")
    cols[2].metric("Passengers", f"{sum(p.party_size for p in plans):,}")
    cols[3].metric("With a plan", f"{sum(1 for p in plans if p.assignments):,}")
    cols[4].metric("Needs a human", f"{status.get('escalated', 0) + status.get('failed', 0):,}")


def ops_details(view: RunView) -> None:
    if not view.plans:
        return
    if view.state.get("impact_summary"):
        st.markdown("**Impact summary**  \n" + "  \n".join(view.state["impact_summary"]))
    left, right = st.columns([2, 3])
    tiers = Counter(p.priority.tier for p in view.plans.values())
    pax = Counter()
    for p in view.plans.values():
        pax[p.priority.tier] += p.party_size
    df = pd.DataFrame(
        [{"tier": f"{t} · {TIER_NAMES[t]}", "bookings": tiers[t], "passengers": pax[t]} for t in sorted(tiers)]
    )
    with left:
        st.markdown("**Passengers by priority tier** (FA-CARE-2.1)")
        bars = (
            alt.Chart(df)
            .mark_bar(color=ACCENT, cornerRadiusEnd=4)
            .encode(
                x=alt.X("passengers:Q", title=None),
                y=alt.Y("tier:N", sort=None, title=None),
                tooltip=["tier", "bookings", "passengers"],
            )
        )
        st.altair_chart(bars + bars.mark_text(align="left", dx=4).encode(text="passengers:Q"), width="stretch")
    with right:
        st.markdown("**Affected flights**")
        flights: dict[str, dict[str, Any]] = {}
        for p in view.plans.values():
            f = flights.setdefault(
                p.original_flight,
                {
                    "flight": p.original_flight,
                    "to": p.destination,
                    "dep": hhmm(p.original_dep),
                    "bookings": 0,
                    "pax": 0,
                    "tier 1-3": 0,
                },
            )
            f["bookings"] += 1
            f["pax"] += p.party_size
            f["tier 1-3"] += p.priority.tier <= 3
        st.dataframe(pd.DataFrame(sorted(flights.values(), key=lambda r: r["dep"])), hide_index=True, height=320)


def progress_table(rows: pd.DataFrame) -> None:
    if rows.empty:
        st.caption("Waiting for the first step…")
        return
    show = rows.assign(
        time=rows["time"].map(lambda t: f"{to_gst(t):%H:%M:%S}"), decided_by=rows["decided_by"].map(BY_LABEL)
    )
    st.dataframe(
        show[["time", "agent", "seconds", "decided_by", "what happened"]],
        hide_index=True,
        width="stretch",
        height=min(38 + 35 * len(show), 420),
        column_config={"what happened": st.column_config.TextColumn(width="large")},
    )


# --- 2. Approval queue (rendering; actions live in the app shell) ----------------------------------------------


def batch_table(view: RunView, batch_id: str) -> pd.DataFrame:
    batches = view.batches
    return plan_rows(view, batches[batch_id].pnrs) if batch_id in batches else pd.DataFrame()


# --- 3. Passenger view ---------------------------------------------------------------------------------------------


def passenger(view: RunView) -> None:
    plans = view.plans
    if not plans:
        st.info("No plans yet.")
        return
    interesting = sorted(plans, key=lambda k: (plans[k].decided_by != "llm", plans[k].priority.tier, k))
    query = st.text_input("Find a PNR", placeholder="e.g. K7XQ2M").strip().upper()
    options = [k for k in interesting if query in k] if query else interesting
    if not options:
        st.warning("No booking matches.")
        return
    k = st.selectbox(
        "Booking",
        options,
        format_func=lambda x: (
            f"{x} · tier {plans[x].priority.tier} · {plans[x].status} · {BY_LABEL[plans[x].decided_by]}"
        ),
    )
    p, pax = plans[k], view.state["pax"][k]
    before, after = st.columns(2)
    with before:
        st.markdown("**Before**")
        st.write(f"{p.original_flight} to {p.destination}, departs {hhmm(p.original_dep)} GST, cabin {p.cabin}")
        st.caption(f"Priority tier {p.priority.tier} ({TIER_NAMES[p.priority.tier]}): " + "; ".join(p.priority.reasons))
    with after:
        st.markdown(f"**After** · status `{p.status}` · decided by **{BY_LABEL[p.decided_by]}**")
        for a in p.assignments:
            st.write(f"{a.flight_no} from {a.origin}, cabin {a.cabin}, {len(a.pax_ids)} pax")
        st.write(f"New departure {hhmm(p.new_dep)} GST" if p.new_dep else "No seat yet: with the duty manager")
        if p.escalations:
            st.warning("Escalated: " + ", ".join(p.escalations))
        if p.rationale:
            st.caption(p.rationale)
    st.markdown("**Party**")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "name": f"{x.first_name} {x.last_name}",
                    "age": x.age,
                    "language": x.language,
                    "loyalty": x.loyalty_tier,
                    "assistance": x.assistance,
                    "unaccompanied minor": x.unaccompanied_minor,
                    "transit": x.is_transfer,
                    "UAE entry": x.uae_entry_eligible,
                    "lives in AUH": x.home_base_auh,
                }
                for x in pax
            ]
        ),
        hide_index=True,
    )
    st.markdown("**Entitlements** (every line cites the policy)")
    index = get_index()
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "kind": e.kind,
                    "what": e.description,
                    "AED": e.amount_aed,
                    "clause": e.clause,
                    "policy text": (c.text if (c := index.get(e.clause)) else ""),
                }
                for e in p.entitlements
            ]
        )
        if p.entitlements
        else pd.DataFrame([{"what": "None"}]),
        hide_index=True,
        width="stretch",
    )
    msg = (view.state.get("messages") or {}).get(k)
    st.markdown("**Message sent**")
    if msg:
        rtl = ' dir="rtl" style="text-align:right"' if msg.language == "ar" else ""
        body = msg.body.replace("\n", "<br>")
        st.markdown(f"<div{rtl} class='msg'><b>{msg.subject}</b><br><br>{body}</div>", unsafe_allow_html=True)
    else:
        st.caption("Not contacted: no message is sent before a duty manager approves the plan (FA-CARE-8.1).")
    st.markdown("**Decision trail**")
    trail = view.ledger[view.ledger.subject == k] if not view.ledger.empty else view.ledger
    st.dataframe(ledger_columns(trail), hide_index=True, width="stretch")


# --- 4. Ledger + trace -----------------------------------------------------------------------------------------------


def ledger_columns(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.assign(
        time=df.created_at.map(lambda t: f"{to_gst(t):%H:%M:%S}"),
        citations=df.policy_citations.map(lambda c: ", ".join(c) if isinstance(c, list) else c),
        alternatives=df.alternatives_considered.map(lambda c: ", ".join(c) if isinstance(c, list) else c),
    )
    return out[
        [
            "time",
            "agent",
            "subject",
            "decided_by",
            "decision",
            "rationale",
            "citations",
            "alternatives",
            "confidence",
            "business_value",
            "tokens_in",
            "tokens_out",
            "latency_ms",
            "cost_usd",
        ]
    ]


def ledger(view: RunView) -> None:
    df = view.ledger
    if df.empty:
        st.info("No decisions yet.")
        return
    c1, c2, c3, c4 = st.columns([2, 2, 2, 3])
    agents = c1.multiselect("Agent", sorted(df.agent.unique()))
    by = c2.multiselect("Decided by", ["rules", "llm", "human"])
    conf = c3.slider("Confidence", 0.0, 1.0, (0.0, 1.0), 0.05)
    text = c4.text_input("Search subject, decision or rationale")
    f = df[df.confidence.between(*conf)]
    if agents:
        f = f[f.agent.isin(agents)]
    if by:
        f = f[f.decided_by.isin(by)]
    if text:
        hay = f.subject.str.cat([f.decision, f.rationale], sep=" ").str.lower()
        f = f[hay.str.contains(text.lower(), regex=False)]
    st.caption(f"{len(f):,} of {len(df):,} decisions")
    st.dataframe(ledger_columns(f.head(3000)), hide_index=True, width="stretch", height=380)
    st.download_button("Download filtered ledger (CSV)", ledger_columns(f).to_csv(index=False), "ledger.csv")

    st.markdown("**Step timeline**")
    tl = timeline(view)
    if not tl.empty:
        tl = tl.assign(start=tl.time - pd.to_timedelta(tl.seconds, unit="s"))
        st.altair_chart(
            alt.Chart(tl)
            .mark_bar(color=ACCENT, cornerRadius=3)
            .encode(
                x=alt.X("start:T", title="time (UTC)"),
                x2="time:T",
                y=alt.Y("agent:N", title=None, sort=None),
                tooltip=["agent", "seconds", "what happened"],
            ),
            width="stretch",
        )
    llm = pd.DataFrame([e for e in view.events if e["event"] == "llm_call"])
    if not llm.empty:
        st.markdown("**LLM calls by agent** (cost is an estimate, see config/pricing.yaml)")
        agg = (
            llm.groupby("agent")
            .agg(
                calls=("model", "size"),
                tokens_in=("tokens_in", "sum"),
                tokens_out=("tokens_out", "sum"),
                cost_usd=("cost_usd", "sum"),
                median_latency_s=("latency_ms", lambda s: round(s.median() / 1000, 1)),
                models=("model", lambda s: ", ".join(sorted(set(s)))),
            )
            .reset_index()
        )
        st.dataframe(agg, hide_index=True, width="stretch")


# --- 5. Value ------------------------------------------------------------------------------------------------------


def value(view: RunView) -> None:
    sky, base = view.metrics, view.baseline
    if sky is None:
        st.info("Metrics appear when a run finishes.")
        return
    if base is None:
        st.info("No baseline yet: run `make baseline`.")
        return
    c = st.columns(4)
    c[0].metric(
        "Faster to a full plan",
        f"{base.minutes_to_all_plans / sky.minutes_to_all_plans:.0f}x" if sky.minutes_to_all_plans else "—",
        f"{sky.minutes_to_all_plans} vs {base.minutes_to_all_plans} min",
        delta_color="off",
        delta_arrow="off",
    )
    c[1].metric(
        "Fewer LLM calls",
        f"{base.llm_calls / max(sky.llm_calls, 1):.0f}x",
        f"{sky.llm_calls} vs {base.llm_calls:,}",
        delta_color="off",
        delta_arrow="off",
    )
    c[2].metric(
        "LLM cost per recovered passenger",
        f"${sky.cost_per_recovered_pax_usd:.5f}",
        f"baseline ${base.cost_per_recovered_pax_usd:.5f}",
        delta_color="off",
        delta_arrow="off",
    )
    c[3].metric(
        "Cases routed to a human, with clause",
        f"{sky.escalations:,}",
        f"baseline {base.escalations}",
        delta_color="off",
        delta_arrow="off",
    )
    rows = [
        ("Minutes until all high-priority bookings have a plan", "minutes_to_high_priority_plans"),
        ("Minutes until every booking has a plan", "minutes_to_all_plans"),
        ("Share planned before original departure", "share_planned_before_departure"),
        ("LLM calls", "llm_calls"),
        ("LLM cost (USD, estimate)", "cost_usd"),
        ("LLM cost per recovered passenger (USD)", "cost_per_recovered_pax_usd"),
        ("Escalated to a human under a policy clause", "escalations"),
        ("Passengers recovered", "passengers_recovered"),
    ]

    def fmt(attr: str, v: float | int | None) -> str:
        if v is None:
            return "—"
        return f"{v:.0%}" if attr == "share_planned_before_departure" else f"{v:,}"

    table = pd.DataFrame(
        [
            {
                "metric": n,
                "Baseline (simulation)": fmt(a, getattr(base, a)),
                "SkyRec (measured)": fmt(a, getattr(sky, a)),
            }
            for n, a in rows
        ]
    )
    st.dataframe(table, hide_index=True, width="stretch")
    charts = st.columns(3)
    for col, (name, attr) in zip(charts, [rows[1], rows[3], rows[4]], strict=True):
        df = pd.DataFrame(
            [{"run": "Baseline", "value": getattr(base, attr)}, {"run": "SkyRec", "value": getattr(sky, attr)}]
        )
        bars = (
            alt.Chart(df, title=name)
            .mark_bar(cornerRadiusEnd=4)
            .encode(
                y=alt.Y("run:N", title=None, sort=["SkyRec", "Baseline"]),
                x=alt.X("value:Q", title=None),
                color=alt.Color(
                    "run:N", scale=alt.Scale(domain=["SkyRec", "Baseline"], range=[ACCENT, MUTED]), legend=None
                ),
                tooltip=["run", "value"],
            )
        )
        col.altair_chart(
            bars  # labels in text ink, not the series colour: a separate layer without a colour encoding
            + alt.Chart(df)
            .mark_text(align="left", dx=4)
            .encode(y=alt.Y("run:N", sort=["SkyRec", "Baseline"]), x="value:Q", text="value:Q"),
            width="stretch",
        )
    st.caption(
        f"Baseline: {base.label}. {base.notes} SkyRec: {sky.label} on run {sky.run_id}. {sky.notes} "
        "The baseline is given optimistic assumptions (no seat conflicts) and escalates nothing: it silently "
        "auto-decides cases the policy reserves for a human."
    )
