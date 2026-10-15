# SkyRec: run and test it locally

This guide takes you from a fresh machine to a running app, a full scenario in the terminal, and a green test suite.
Each step says **what to run** and **what it does**, in plain words.

> **Two ways to try it.**
> **Replay mode** needs no API key: you watch a recorded real run.
> **Live mode** needs a free Gemini API key: the agents run for real.

---

## 1. What you need

| Tool | Why | Check it |
|---|---|---|
| Python 3.10+ (any version) | Only to install `uv`. `uv` then fetches Python 3.12 for the project | `python --version` |
| `uv` | Creates the project's virtual environment and installs dependencies | `uv --version` |
| `make` | Short commands like `make app` (optional: every command has a plain equivalent) | `make --version` |
| Git | To clone the repo | `git --version` |
| A Gemini API key (optional) | Only for Live mode. Free from https://aistudio.google.com/apikey | — |

Install `uv`:

```bash
pip install uv
```

> **Windows tip:** if `uv` is "not recognized" after installing, add
> `C:\Users\<you>\AppData\Roaming\Python\Python3xx\Scripts` to your user `Path`
> (Start → "Edit environment variables for your account" → Path → New), then open a new terminal.

No `make` on Windows? Install it with `choco install make`, or use the plain commands shown under each step.

---

## 2. Get the code and install

```bash
git clone <your-repo-url> SkyRec
cd SkyRec
make install
```

**What it does:** creates `.venv/` with Python 3.12 and installs every library pinned in `uv.lock`
(Gemini SDK, LangGraph, MCP, Streamlit and so on). Without make: `uv sync --all-extras`.

---

## 3. Optional: add your Gemini key

```bash
cp .env.example .env
```

Open `.env` and set:

```
GEMINI_API_KEY=your-key-here
```

**What it does:** turns on Live mode and the Gemini embeddings for the policy search. Leave it empty to use Replay
mode only. `.env` is git-ignored, so the key is never committed.

Other settings in `.env` (the defaults are fine):

| Setting | Meaning |
|---|---|
| `GEMINI_MODEL` / `GEMINI_MODEL_LITE` | Main model and the cheaper or fallback model |
| `GEMINI_MAX_CONCURRENCY` | How many AI calls run at once (keep it low on the free tier) |
| `GEMINI_TIMEOUT_S`, `GEMINI_MAX_RETRIES` | Per-call timeout and retry budget |
| `LANGFUSE_*` | Optional tracing; leave empty if you don't use Langfuse |

---

## 4. Build the synthetic airline

```bash
make seed
```

**What it does:**

1. Creates `data/skyrec.db`, a fictional airline: 40 departures from Abu Dhabi inside the closure window, about 5,900
   passengers, rebooking capacity, 5 hotels and the closure notices. It uses a fixed random seed, so it is the same
   every time.
2. Builds `data/policy_index.npz`, the searchable index of the 42 policy clauses (Gemini embeddings if a key is set,
   otherwise a keyword index).

Without make: `uv run python -m scripts.seed`, then
`uv run python -c "from core.rag import build_index; print(build_index())"`.

---

## 5. Open the app

```bash
make app
```

Then open **http://localhost:8501**. The first load takes 15–20 seconds.

**Replay mode (default):**

1. **Ops board** → **Trigger closure**. Watch the agents work, step by step.
2. When it says *Plans are ready*, open **Approval queue**. Read the supervisor's briefing and look at a batch.
   Then click **Approve all batches**.
3. Watch the rest play out: seats held, messages sent, then the closure is extended and affected plans are re-planned.
4. **Passenger view**: search **2P5FFR** (a wheelchair passenger who had to be downgraded, so the case was escalated).
5. **Decision ledger + trace**: filter by *Decided by → llm* to see every AI decision and its cost.
6. **Value**: SkyRec against the baseline.

**Live mode** (needs a key): switch off **Replay mode** in the sidebar, optionally tick **Rules only**, then click
**Trigger closure**. A run takes about 1–2 minutes with rules only, and about 5–10 minutes with Gemini, depending on
how busy the API is. When it pauses, approve in the Approval queue and the run continues.

---

## 6. Run the whole scenario in the terminal

```bash
make run-cli ARGS="--offline --auto-approve"
```

**What it does:** runs every agent with rules only (no AI calls), approves every batch, and prints a summary.
This is a good smoke test, and costs nothing.

```bash
make run-cli ARGS="--auto-approve --extend"
```

The same with Gemini, plus a closure extension halfway through to show re-planning.

```bash
make run-cli
```

Interactive: you approve or escalate each batch at the prompt.

Every run writes a folder `runs/<run_id>/` with its own copy of the airline database, `ledger.jsonl` (every
decision), `run.log.jsonl` (structured logs, personal data redacted) and `metrics.json`.

---

## 7. Test it

```bash
make test
```

**What it does:** runs about 50 automated tests in 4–7 minutes. They never call Gemini or the network, even if your
`.env` has a key.

| Test file | What it proves |
|---|---|
| `test_mcp_servers.py` | Every data tool works through a real MCP client; holds and vouchers are safe to repeat |
| `test_rules.py` | Priority, rebooking and care rules, plus the guard (no comms before approval, new notices always read) |
| `test_graph.py` | The full agent flow with a fake AI: approval gate, re-plan, no personal data sent to the AI |
| `test_observability.py` | Policy search, log redaction, Flash→Lite failover, cost and metrics maths |
| `test_evals.py` | The golden set: 100% policy compliance |
| `test_app.py` | The UI renders every tab, and approving moves the replay on |
| `test_seed.py`, `test_config.py` | Same data every time; settings and secrets behave |

Run one file: `uv run pytest -q tests/test_rules.py`.

---

## 8. Measure it

```bash
make eval
```

Scores the care rules against 30 cases written by hand from the policy. Expected output:
`policy_compliance_accuracy 1.0` and `rag_clause_recall` of about 0.99 with a key, or about 0.97 without.

```bash
make baseline ARGS="--sample 30"
```

Needs a key. Measures 30 real "one AI call per booking" decisions and extrapolates, for the Value tab.

```bash
make record-demo
```

Needs a key. Runs a fresh live scenario and saves it as the Replay demo in `runs/demo/`.

---

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| `uv: command not found` | Add the Python Scripts folder to `Path` (see section 1), then open a new terminal |
| `data/skyrec.db not found` | Run `make seed` |
| Live run is slow, or the logs show `503 high demand` | Gemini is busy. SkyRec switches to Flash-Lite automatically, and to rules if needed. Wait, or use Rules only |
| `Langfuse … 401` in the output | Your Langfuse keys or `LANGFUSE_HOST` region are wrong. Fix them, or blank them; nothing else is affected |
| App stuck on "Running…" on first load | First import takes 15–20 s; refresh once |
| Port 8501 in use | Stop the other Streamlit, or run `uv run streamlit run app/streamlit_app.py --server.port 8502` |
| Want a clean slate | Delete `runs/skyrec-*`, `runs/offline-*` and `runs/ledger.db`. Keep `runs/demo/` |
