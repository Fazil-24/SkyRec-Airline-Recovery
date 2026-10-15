# SkyRec: disruption-recovery copilot (prototype)

![Python 3.12](https://img.shields.io/badge/python-3.12-0F766E) ![Tests 51 passing](https://img.shields.io/badge/tests-51%20passing-0F766E) ![Policy compliance 100%](https://img.shields.io/badge/policy%20compliance-100%25-0F766E) ![Gemini](https://img.shields.io/badge/LLM-Gemini-0F766E) ![Status prototype](https://img.shields.io/badge/status-prototype-64748B)

When an airline hub's airspace closes at short notice, the airline has a few hours to work out which passengers are
affected, who is most at risk, what to rebook them on, what care it owes them, and how to tell each one.
**SkyRec** does that recovery work with a team of agents, and **stops for a human duty manager to approve each batch
before anyone is contacted**.

The airline is fictional: **Falcon Air**, hub **AUH**. All passengers are synthetic. Built with Google Gemini, LangGraph,
MCP and Streamlit.

![Ops board](docs/screenshots/ops_board.png)

## What happens in a run

```
NOTAM (UTC) ──► Supervisor (Gemini, inside a code guard) ──► Streamlit ops UI
                     │
   ┌──────────┬──────┴─────┬──────────────┬──────────┐
 Sensing    Impact     Rebooking     Care+Policy    Comms
 (LLM)    (rules +     (rules; LLM   (rules +       (LLM templates,
          LLM summary)  exceptions)   Policy RAG)    data-filled)
                           └──► HUMAN APPROVAL ◄──┘     ▲
                                      └── approved ─────┘
 Agents reach data ONLY via MCP: ops_data · bookings · hotels   ·   Policy RAG (Gemini embeddings)
 Observability: decision ledger (every decision) · JSON logs per run · run metrics
```

1. **Sensing** reads the NOTAM feed, ignores the irrelevant DXB notice, and turns `B) 2609020200 C) 2609021000` (UTC)
   into a closure of 06:00–14:00 GST.
2. **Impact** finds 40 departures and 5,860 passengers through MCP and ranks every booking with a deterministic
   priority score (unaccompanied minors, then assistance, then long-haul connections, then premium, then loyalty).
3. **Rebooking** uses rules for about 95% of bookings. Gemini handles only the exceptions (no seat within 24h, families
   that would be split, assistance cases), in batches, with the retrieved policy text, and code validates every answer.
4. **Care + Policy** works out hotel, meal and transport entitlements. Every line cites a clause (`FA-CARE-4.3`), and
   the Policy RAG retrieves the clause text.
5. **The supervisor** decides what happens next at review points: re-read an unclear notice, give agents instructions,
   send stranded transit passengers back for a rework round, brief the duty manager. **A code guard** makes skipping
   approval, contacting passengers early, or ignoring a new NOTAM impossible.
6. **Human approval**: the graph pauses (LangGraph `interrupt` with a SQLite checkpointer). The duty manager approves,
   edits or escalates batches. Escalated cases need an individual sign-off.
7. **Fulfil + Comms**: idempotent holds and vouchers through MCP, then one message per booking in EN, AR or HI, with
   every booking-specific field filled from data, never by the LLM.

If the closure is extended mid-recovery, the supervisor must re-sense; invalidated plans are re-planned and
re-approved.

## Results from a real run

| | Baseline (simulation) | SkyRec (measured) |
|---|---|---|
| Time until every booking has a plan | ~62 min | **5.4 min** |
| LLM calls | 3,435 | **70** |
| LLM cost (estimate) | ~$1.31 | **$0.70** |
| Cases routed to a human, with the clause that requires it | 0 | **544** |

The baseline handles one booking at a time, in file order, with the LLM on every booking: 30 real calls,
extrapolated. Its silent "0 escalations" is the point: it auto-decides cases the policy reserves for a human. The
Value tab shows the live numbers and their assumptions. The recorded run (`runs/demo/meta.json`) was made while
Gemini Flash was returning 503s, so every call failed over to Flash-Lite (D-026); the run still finished in 5.4 min.

**Evals:** `make eval` runs 30 golden cases written by hand from the policy, and reports **100% policy-compliance
accuracy** and **0.99 Policy RAG clause recall**.

## Screens

| Approval queue | Passenger view |
|---|---|
| ![Approval queue](docs/screenshots/approval_queue.png) | ![Passenger view](docs/screenshots/passenger_view.png) |
| **Decision ledger + trace** | **Value** |
| ![Ledger](docs/screenshots/ledger.png) | ![Value](docs/screenshots/value.png) |

## Quick start

```bash
pip install uv
cp .env.example .env      # add GEMINI_API_KEY (optional: without it the app runs in Replay mode)
make install              # Python 3.12 venv + dependencies
make seed                 # synthetic airline DB + policy embedding index
make app                  # http://localhost:8501
```

| Command | What it does |
|---|---|
| `make app` | Streamlit UI: Ops board, Approval queue, Passenger view, Decision ledger + trace, Value |
| `make run-cli ARGS="--auto-approve --extend"` | Whole scenario in the terminal (add `--offline` for rules only) |
| `make baseline` | Baseline simulation for the Value comparison |
| `make eval` | Golden-set policy-compliance eval |
| `make test` | 50+ tests: MCP tools through a real MCP client, rules, guard, full graph with a fake LLM, UI |
| `make record-demo` | Re-record the Replay snapshot from a fresh live run |

**Replay mode** (the default, and forced when no API key is set) plays back a recorded live Gemini run, so anyone
with the link sees the full flow instantly and at no cost. Deployment: [docs/deploy.md](docs/deploy.md).

## Documentation

| Document | For whom | What's in it |
|---|---|---|
| [Run and test guide](docs/RUN_GUIDE.md) | Anyone | Install, run, test and troubleshoot, step by step |
| [Business Requirements (BRD)](docs/BRD.md) | Business, ops, compliance | Problem, objectives, scope, requirements, success criteria |
| [High-Level Design (HLD)](docs/HLD.md) | Architects, customer IT | Context, layers, main flow, quality attributes, deployment |
| [Low-Level Design (LLD)](docs/LLD.md) | Engineers | Modules, state, guard state machine, algorithms, MCP contracts, schemas |
| [Technical Specification](docs/TECH_SPEC.md) | Engineers, security | Stack, config, interfaces, NFRs with measured results, security, testing |
| [Decision log](docs/decisions.md) | Everyone | 39 decisions, each with context, options, choice and business reason |
| [Deploy](docs/deploy.md) | Engineers | Streamlit Community Cloud, Render (Docker), local Docker |
| [Demo video script](docs/video_script.md) | Presenter | A 7-minute walkthrough with on-screen numbers |
| Value deck | Stakeholders | 14-slide presentation (link shared separately) |

## Design decisions

Every choice is recorded with its context, options and business reason in [docs/decisions.md](docs/decisions.md).
The core one:

> **Deterministic code for anything countable or auditable; the LLM for language, judgement on exceptions, and
> summaries.** Results are reproducible, cost scales with exceptions instead of passengers, and every decision is
> defensible to an auditor. (D-001)

Other highlights:

- **The supervisor is an LLM inside a code guard** (D-011, D-021): the model has judgement, and the invariants are
  enforced in code.
- **Agents never touch the database**; MCP is the seam where a real airline system plugs in later (D-010, D-018).
- **Flash falls back to Flash-Lite, then to rules** (D-019, D-026). This was proven during a real Gemini 503 outage.
- **No passenger names, phones or emails reach the LLM** (D-020); logs are redacted (D-027).
- **Re-planning is safe**: one message per plan version, vouchers top up and are never clawed back (D-029, D-030).

## Repository

```
app/          Streamlit UI (shell, views, data layer, background jobs)
agents/       supervisor + 5 agents, approval/fulfil, runner, CLI, baseline, prompts/ (one file per agent)
core/         models, llm (only Gemini caller), toolbox (MCP client), scoring, rag, ledger, logging, metrics
mcp_servers/  ops_data, bookings, hotels (FastMCP, stdio)
data/policy/  Falcon Air Disruption Care Policy (42 clauses)
evals/        golden.jsonl (30 cases) + run_evals.py
scripts/      seed, record_demo, scenario harness
runs/demo/    Replay snapshot (recorded live run)
docs/         decisions, architecture, plan, deploy
```

## Limits (it is a prototype)

- Data is synthetic and the airline is fictional. Messages are generated and recorded, not sent.
- Costs are estimates from `config/pricing.yaml`. The baseline is a labelled simulation.
- About 4k lines of app code: over the original 2.5k budget, because replay, re-planning, failover and the baseline
  were kept rather than cut.
