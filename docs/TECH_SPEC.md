# Technical Specification: SkyRec

| | |
|---|---|
| Version | 0.1 (prototype), 15 Oct 2026 |
| Audience | Engineers, reviewers, customer IT and security |
| Related | [BRD](BRD.md) · [HLD](HLD.md) · [LLD](LLD.md) · [Run guide](RUN_GUIDE.md) · [Deploy](deploy.md) |

## 1. Summary

SkyRec is a Python 3.12 application. LangGraph agents call Google Gemini through a single gateway, reach airline data
only through three MCP servers, pause for a human approval with a SQLite-checkpointed interrupt, and record every
decision in an audit ledger. A Streamlit UI drives it in Live mode, or replays a recorded run with no secrets.

## 2. Technology stack

| Concern | Choice | Version (locked in `uv.lock`) |
|---|---|---|
| Language / env | CPython via uv | 3.12 · uv 0.13 |
| LLM | Google Gemini via `google-genai` | 2.30 · `gemini-3.8-flash`, `gemini-3.5-flash-lite` |
| Embeddings | `gemini-embedding-001` (768-d) + TF-IDF fallback | — |
| Orchestration | LangGraph `StateGraph`, `interrupt`, `AsyncSqliteSaver` | 1.2 / checkpoint-sqlite 3.1 |
| Data access | MCP Python SDK, FastMCP over stdio | `mcp` 1.30 (pinned < 2) |
| Validation | Pydantic v2 | 2.14 |
| UI | Streamlit + Altair | 1.65 |
| Logs | structlog (JSON) | 26.1 |
| Storage | SQLite (airline data, checkpoints, ledger), NumPy `.npz` (policy index) | — |
| Tracing (optional) | Langfuse | 3.x |
| Tests / lint | pytest, pytest-asyncio, Streamlit AppTest, ruff | — |
| Packaging | hatchling (editable), Dockerfile, Streamlit Cloud | — |

## 3. Configuration

All settings are read once in `core/config.py`, from the environment or `.env`.

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | empty | Enables Live mode and embeddings; empty means Replay only |
| `GEMINI_MODEL` / `GEMINI_MODEL_LITE` | `gemini-3.8-flash` / `gemini-3.5-flash-lite` | Main and bulk/fallback models |
| `GEMINI_EMBEDDING_MODEL` | `gemini-embedding-001` | Policy index |
| `GEMINI_MAX_CONCURRENCY` | 4 | Concurrent model calls (semaphore) |
| `GEMINI_TIMEOUT_S` / `GEMINI_MAX_RETRIES` | 60 / 4 | Per-call timeout; retry budget |
| `SKYREC_DB_PATH` / `SKYREC_RUNS_DIR` | `data/skyrec.db` / `runs` | Data locations (MCP servers receive the per-run copy) |
| `LANGFUSE_PUBLIC_KEY` / `_SECRET_KEY` / `_HOST` | empty | Optional tracing |

Static configuration lives in three places: `config/pricing.yaml` (USD per 1M tokens, labelled as estimates),
`data/policy/*.md` (the care policy) and `agents/prompts/*.md` (one prompt per agent).

## 4. Interfaces

### 4.1 Commands

| Command | Description |
|---|---|
| `make install` | `uv sync --all-extras` |
| `make seed` | Build the synthetic DB and the policy index |
| `make app` | Streamlit UI on :8501 |
| `make run-cli ARGS="…"` | Terminal run: `--offline`, `--auto-approve`, `--extend`, `--run-id`, `--metrics` |
| `make baseline ARGS="--sample N"` | Baseline simulation |
| `make eval` | Golden-set compliance eval; writes `evals/results.json` |
| `make record-demo [ARGS="--from-run ID"]` | Record or export the Replay snapshot |
| `make test` / `make lint` | pytest / ruff |

### 4.2 Graph API (`agents/runner.py`)

```python
async with open_run(run_id, llm) as run:          # per-run DB copy, MCP sessions, checkpointer, ledger, log
    async for chunk in run.stream():              # until END or the approval interrupt
        ...
    payload = await run.pending_interrupt()       # {"briefing", "impact_summary", "batches": [...]}
    async for chunk in run.stream({"decisions": [{"batch_id": "R1-T1-01", "action": "approve",
                                                  "edits": [], "approve_escalated": []}]}):
        ...
state, payload = await read_state(run_id)         # read-only, no MCP
```

### 4.3 MCP tools

There are ten tools across `ops_data`, `bookings` and `hotels`. The contracts are in [LLD §6](LLD.md#6-mcp-contracts-mcp_servers).
Three of them write: `hold_seat`, `hold_rooms` and `issue_meal_voucher`. Each is idempotent, and they are only ever
called by the `fulfil` node after approval.

### 4.4 Outputs per run (`runs/<run_id>/`)

| File | Content |
|---|---|
| `skyrec.db` | This run's airline inventory (holds and vouchers applied) |
| `checkpoints.db` | LangGraph state history (resumable) |
| `ledger.jsonl` (+ `runs/ledger.db`) | Every decision |
| `run.log.jsonl` | Structured events, PII redacted |
| `metrics.json` | `RunMetrics` |

## 5. Non-functional requirements and measured results

| NFR | Target | Measured (live run `skyrec-20261015-081047`) |
|---|---|---|
| Time to a full plan (3,435 bookings) | < 15 min | 5.4 min (during a Flash outage; all calls on Flash-Lite) |
| Offline (rules-only) full run | < 3 min | about 1–2 min |
| AI calls per run | ≪ bookings | 70 |
| AI cost per run (estimate) | < $2 | $0.70 |
| MCP read / write latency | — | 6.6 ms / 2.9 ms per call |
| Policy compliance | 100% | 100% (30/30 golden cases) |
| Policy clause recall (RAG) | ≥ 0.9 | 0.99 embeddings · 0.97 TF-IDF |
| Contacts before approval | 0 | 0 (guard + tests) |
| Replay demo size | < 5 MB | 1.4 MB |

## 6. Security and privacy

- **Secrets:** read only from env or `.env` (git-ignored). The key is excluded from `Settings` repr. Tests blank all
  keys (`tests/conftest.py`).
- **PII minimisation:** AI prompts carry pax IDs, ages, flags and aggregates only, never names, phones or emails.
  Message templates use placeholders filled by code. A test asserts no PII appears in any prompt.
- **Log redaction:** keys `first_name`, `last_name`, `name`, `phone` and `email` are masked, and phone and email
  patterns are scrubbed.
- **Least privilege:** agents get a read-only tool bridge for AI tool calls. Write tools run only from `fulfil`, after
  approval.
- **Checkpoint deserialisation:** an explicit allow-list of `core.models` types.
- **Data:** synthetic only; the airline is fictional. Not production-hardened: there is no auth or RBAC in the UI.

## 7. Observability

- **Ledger:** who decided (rules, LLM or human), why, clauses, alternatives, confidence, business value, tokens,
  latency and cost, for every decision.
- **JSON logs:** `step_start/end` with latency, `tool_call` with server and latency, and `llm_call` with model,
  tokens, cost, tool calls and failover flag.
- **Metrics:** time to high-priority plans and to all plans, share planned before departure, AI calls and cost, cost
  per recovered passenger, escalations.
- **UI:** step timeline chart, LLM calls by agent, filterable ledger with CSV export.
- **Langfuse** (optional): one generation per model call.

## 8. Resilience

- Gemini: timeout, retries with backoff, failover from Flash to Lite after 2 failures, then a 120 s breaker, then
  rules fallback in every agent.
- AI output: JSON-schema-constrained, validated by Pydantic, one corrective retry, and domain validation of
  rebookings.
- Runs are resumable from the SQLite checkpoints. Writes are idempotent (deterministic hold and voucher ids, one
  active hold per PNR, voucher top-ups).
- A new NOTAM forces re-sensing and re-planning before more approvals. Settled plans are immutable to batch actions.

## 9. Testing strategy

| Level | What | Where |
|---|---|---|
| Unit | Scoring, rebooking rules, care entitlements, guard invariants, redaction, cost, failover (fake client), metrics | `test_rules.py`, `test_observability.py` |
| Integration | Every MCP tool through a real stdio client; idempotency of writes | `test_mcp_servers.py` |
| System | Full graph with a scripted LLM: approval gate, partial approval, re-plan, voucher top-up, no PII; offline run | `test_graph.py` |
| UI | AppTest: idle, paused (approve advances replay), finished (all tabs) | `test_app.py` |
| Evaluation | 30 hand-written golden cases → compliance accuracy and RAG recall (regression gate at 100%) | `test_evals.py`, `make eval` |
| Data | Seed determinism and shape | `test_seed.py` |

51 tests run hermetically: no network, no keys. Live behaviour is exercised deliberately with `make run-cli`,
`make baseline` and `make record-demo`.

## 10. Deployment

- **Streamlit Community Cloud** (primary): entry `app/streamlit_app.py`, Python 3.12, dependencies from `uv.lock`,
  optional secrets.
- **Render** (backup): `render.yaml` with the Dockerfile (`python:3.12-slim` + uv, frozen lockfile, DB seeded at build
  time).
- **Replay** needs no secrets. Live mode needs `GEMINI_API_KEY`.
- Details: [deploy.md](deploy.md). The Dockerfile has not yet been built on CI (D-038).

## 11. Cost model

The estimated cost per run is the sum of (input tokens × input price + output and thinking tokens × output price) per
model, from `config/pricing.yaml`:

- Flash: $0.75 / $3.75 per 1M tokens (promotional to 31 Dec 2026).
- Flash-Lite: $0.30 / $2.50 per 1M tokens.

The baseline (one call per booking) is about 3,400 calls. SkyRec makes about 70, so cost scales with the number of
exceptions rather than the number of passengers.

## 12. Known limitations and open items

| Item | Status |
|---|---|
| Real PSS, GDS or hotel integrations | Not built; the MCP seam is ready |
| Message delivery (SMS/email) | Recorded only |
| AuthN/AuthZ, multi-user approval | Not in the prototype |
| Docker image | Written, not CI-built |
| Code size | About 4k lines against a 2.5k target, by choice (D-039) |
| Langfuse | Optional; needs valid region and keys |
| Scenario | Single hub and event type; synthetic data; simulated date of 2 Sep 2026 |
