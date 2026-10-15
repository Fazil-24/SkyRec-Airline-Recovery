# SkyRec

A multi-agent disruption-recovery copilot for **Falcon Air** (a fictional airline), built with Gemini, LangGraph, MCP and Streamlit.
When the AUH hub's airspace closes at short notice, SkyRec finds the affected passengers, ranks them by risk, plans rebooking and care with policy citations, and waits for a duty manager to approve each batch before anyone is contacted.

> Status: **Phase 5 (Streamlit UI)**. See [docs/plan.md](docs/plan.md).

## Quick start

```bash
pip install uv            # if not already installed
cp .env.example .env      # add GEMINI_API_KEY, or leave it empty for Replay mode
make install
make seed      # builds data/skyrec.db: 40 affected departures, ~5,900 passengers, recovery capacity, hotels
make test
```

Run the whole closure scenario in the terminal:

```bash
make run-cli                                    # live Gemini; you approve each batch at the prompt
make run-cli ARGS="--auto-approve --extend"     # approve all, then publish the closure-extension NOTAM
make run-cli ARGS="--offline --auto-approve"    # no API key: every agent uses its rules fallback
```

Each run writes `runs/<run_id>/`: its own copy of the airline DB, the LangGraph checkpoints, `ledger.jsonl`
(every decision), `run.log.jsonl` (structured, PII-redacted) and `metrics.json`.

Compare with the baseline (sequential, LLM on every booking; a measured sample extrapolated, labelled simulation):

```bash
make baseline ARGS="--sample 30"
```

Run an MCP server by hand, for example with the MCP Inspector: `uv run python -m mcp_servers.bookings`.

Open the ops UI:

```bash
make app            # http://localhost:8501
```

- **Replay mode** (default, and forced when no `GEMINI_API_KEY` is set) plays back a recorded live run from `runs/demo/`.
- **Live mode** (sidebar toggle) runs the agents now. Tick "Rules only" to run without LLM calls.

The tabs are Ops board, Approval queue (resumes the paused run), Passenger view, Decision ledger + trace, and Value.

`make record-demo` re-records the Replay snapshot from a fresh live run. Phase 6 adds `make eval` and deployment.

LLM costs are estimates from `config/pricing.yaml`. If Gemini Flash is overloaded, calls fail over to Flash-Lite, then to rules.

## Docs

- [docs/plan.md](docs/plan.md): build plan and verified stack
- [docs/architecture.md](docs/architecture.md): layers and who decides what
- [docs/decisions.md](docs/decisions.md): decision log with business reasoning

All airline, passenger and policy data is synthetic.
