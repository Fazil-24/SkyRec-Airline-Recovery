# Low-Level Design: SkyRec

| | |
|---|---|
| Version | 0.1 (prototype), 15 Oct 2026 |
| Audience | Engineers working on the code |
| Related | [HLD](HLD.md) · [Tech spec](TECH_SPEC.md) · [Decisions](decisions.md) |

## 1. Module map

```
core/
  config.py      Settings: the only place env vars are read (GEMINI_*, SKYREC_*, LANGFUSE_*)
  scenario.py    Fixed clock (2 Sep 2026, GST = UTC+4), seed, to_gst()/iso() helpers
  models.py      Pydantic v2 models: MCP records + agent I/O + Plan + Decision
  llm.py         LLM gateway: GeminiLLM, OfflineLLM, cost estimate, failover, tool loop
  toolbox.py     MCP client: one session per server (pools), call/map/bridge
  mcp_client.py  stdio server parameters
  scoring.py     Deterministic priority (FA-CARE-2.1/2.2/2.3)
  rag.py         Policy index (embeddings or TF-IDF), search_situation()
  ledger.py      Decision ledger: SQLite runs/ledger.db + runs/<id>/ledger.jsonl
  logging.py     structlog JSON per run, contextvars, PII redaction
  metrics.py     RunMetrics, summarise(), llm_usage() from logs
  snapshot.py    State <-> gzip JSON for Replay
agents/
  state.py       RunState, RunContext, legal_steps() (the guard), prompt()
  supervisor.py  supervisor node, logged() wrapper, build_graph()
  sensing.py  impact.py  rebooking.py  care.py  approval.py (approval + fulfil)  comms.py
  runner.py      open_run(), RunHandle (stream/resume), read_state(), first_pause()
  cli.py  baseline.py  prompts/*.md
mcp_servers/     ops_data.py  bookings.py  hotels.py  db.py
app/             streamlit_app.py  views.py  data.py  jobs.py
scripts/         seed.py  record_demo.py  scenario.py
evals/           golden.jsonl  run_evals.py
```

## 2. Run state (`agents/state.py`)

`RunState` is a LangGraph `TypedDict`, checkpointed to `runs/<id>/checkpoints.db`. Keys marked *merge* use a
dict-merge reducer, so a node returns only the entries it changed.

| Key | Type | Written by |
|---|---|---|
| `event` | `DisruptionEvent` | sensing |
| `seen_notices`, `unseen_notices`, `sensing_attempts`, `replan` | lists / int / bool | sensing, supervisor |
| `affected_flights`, `impact_summary` | `list[str]` | impact |
| `pax` *(merge)* | `dict[pnr, list[Passenger]]` | impact |
| `plans` *(merge)* | `dict[pnr, Plan]` | impact, rebooking, care, approval, fulfil, comms |
| `todo_rebook`, `todo_care`, `rework`, `rework_rounds` | work lists | impact, rebooking, care |
| `care_report` | dict | care |
| `batches` *(merge)* | `dict[id, ApprovalBatch]` | approval |
| `messages` *(merge)*, `templates` | `OutboundMessage`, `MessageTemplate` | comms |
| `last_step`, `next_step`, `supervisor_turns`, `instructions`, `briefing`, `stop` | control | supervisor, agents |
| `history` *(append)* | `list[str]` | every agent |

`RunContext` (LangGraph runtime context, not checkpointed) carries `run_id`, `run_dir`, `toolbox`, `llm` and
`ledger`.

**Plan lifecycle:** `draft` or `escalated` → `approved` → `fulfilled` → `notified`. Fulfilment failure gives
`failed`. A re-plan resets a plan to `draft` or `escalated` with `version + 1`.

## 3. Graph and guard

`build_graph()`: `START → supervisor`. The supervisor routes conditionally on `next_step` to one of `sensing, impact,
rebooking, care, approval, fulfil, comms` or `END`. Every agent edges back to `supervisor`. Each node is wrapped by
`logged()`, which binds `agent` and `step` contextvars and logs `step_start` / `step_end`.

`legal_steps(state) -> (legal, default, review)`. The guard is evaluated in this order:

| # | Condition | Legal | Review (LLM consulted) |
|---|---|---|---|
| 1 | `supervisor_turns ≥ 80` or `stop` | end | no |
| 2 | no event yet | sensing (end if sensing already found nothing) | no |
| 3 | last ∈ {approval, fulfil} and any plan `approved` | fulfil | no |
| 4 | last = fulfil | comms | no |
| 5 | unseen notices exist | **sensing only** (D-021) | yes |
| 6 | last = approval | approval, end | no |
| 7 | last = sensing | impact (plus sensing if confidence < 0.6 and attempts < 2) | yes |
| 8 | last = impact | rebooking | yes (instructions) |
| 9 | last = rebooking | care | no |
| 10 | last = care | approval (plus rebooking if rework pending and rounds < 1) | yes (briefing) |
| 11 | last = comms | approval if pending batches, else end | no |

At a review point the supervisor calls Gemini with a PII-free `situation()` summary and gets a
`SupervisorDecision`. A step that isn't legal, or an LLM error, falls back to the default (`decided_by = rules`).

## 4. Agents

### 4.1 Sensing
1. `get_closure_notices()` (MCP).
2. The LLM returns a `SensingResult {relevant, event}`. The fallback is `parse_notam()`, which reads ICAO `B)`/`C)`
   (UTC `YYMMDDhhmm`) from notices naming `OMAA` with `CLSD`, giving confidence 0.75, or 0.65 if `EST`.
3. Validates `end > start` and normalises to GST.
4. Sets `replan` if the window changed.

### 4.2 Impact
1. `list_flights(AUH, start, end)`, filtered to `carrier == FA`. Then `list_passengers` for each flight, concurrently
   (`Toolbox.map`, limit 8).
2. Group by PNR → `assess(pax, haul)` (`core/scoring.py`):
   - **Tier:** 1 UM · 2 any assistance · 3 long-haul connection (transfer on a long-haul flight, or long onward) ·
     4 F/J · 5 Gold/Platinum · 6 other.
   - **Score:** `(7 − tier) × 100` + secondary points (MEDA +30, other assistance +15, short or medium onward +10,
     Platinum +8 / Gold +4, infant +12, transit without entry +6).
   - **Sort key:** `(tier, original_dep, −score, pnr)`.
3. Re-plan: plans whose `new_dep < event.end` go back onto `todo_rebook`.
4. LLM (Flash-Lite) writes a 3-line `ImpactSummary` from aggregate stats. The fallback is a templated summary.

### 4.3 Rebooking
1. For each todo PNR in priority order, `find_rebooking_options(pnr, end, end + 24h)`.
2. `Capacity` tracks seats seen per `(flight, cabin)` minus tentative allocations, including seats promised to other
   unheld plans.
3. `rules_choose()`:
   - **Filter:** no DXB for transit without entry (3.3); FA only for UMs (7.1).
   - **Cabin:** same cabin first; a one-cabin upgrade for tiers 1–4 (3.5).
   - **Connections:** prefer options that protect the onward connection, arriving 90 min before it (3.6).
   - **Carrier:** the earliest-arriving FA flight, unless a partner arrives at least 3h earlier (3.2).
   - **Exception codes:** `no_option_24h`, `party_split`, `assistance_review`, and `airside_hotel_shortage` (rework).
4. Exceptions are re-searched over 72h, then sent to the LLM in batches of 10 with:
   - PII-free case briefs;
   - RAG-retrieved clause text;
   - supervisor instructions;
   - a read-only tool bridge (`find_rebooking_options`, `get_itinerary`).
5. `validate()` checks every passenger is assigned once, the flights are known and eligible, and the seats are free.
   If it fails, fall back to the rules proposal, then to the earliest compliant seat within 72h.
6. **Escalations:**
   - 9.1: no seat, or a departure beyond 24h.
   - 9.3: split booking.
   - 9.2: MEDA passenger.
   - 3.4: downgrade.
   - 9.6: LLM confidence below 0.6.

### 4.4 Care + Policy (`entitlements()`)
Wait = new departure − original departure. Overnight = a later date, or departure at or after 22:00.

| Condition | Entitlement | Clause |
|---|---|---|
| wait ≥ 8h and overnight, AUH resident | taxi, AED 300 per pax | 6.3 (via 4.2) |
| … transit without entry | airside hotel H01, else escalate | 4.3 / 9.5 |
| … premium or Platinum | 5-star (H03) if rooms, else nearest 3–4 star | 4.5 / 4.1 |
| … others | nearest 3–4 star | 4.1 |
| rooms | ceil(pax / 2), +1 escort room for a UM | 4.4 |
| nights | max(1, days between) | 4.6 |
| hotel guest | meal AED 80 × pax × nights | 5.3 |
| else wait ≥ 6h / ≥ 2h | meal AED 120 / AED 50 per pax | 5.2 / 5.1 |
| landside hotel | return transfers | 6.1 |
| rebooked from DXB | coach | 6.2 |
| F/J or Platinum | lounge | 5.4 |
| WCHR / BLND / DEAF | assistance + accessible room | 7.3 |
| UM | escort + guardian contact | 7.1 |
| Gold/Platinum, wait > 12h | 5,000 goodwill miles each | 10.2 |
| total > AED 3,000 | escalate | 9.4 |

The Policy RAG step:
1. `situation()` turns the booking into facts.
2. `search_situation()` runs multi-query retrieval: the whole situation plus each fact, merged by score.
3. All distinct facts are embedded in one batch call.
4. Each decision records the retrieved clauses and the agreement rate, and `check()` flags clause IDs missing from
   the policy.

Airside shortages become the `rework` list.

### 4.5 Approval (`interrupt`)
1. `build_batches()` groups un-batched draft or escalated plans by tier, sorted, in chunks of 250, with ids
   `R{round}-T{tier}-{nn}`. It is a pure function, so it is safe on re-execution and the UI reuses it.
2. `interrupt({briefing, impact_summary, batches})`.
3. The resume payload is `{"decisions": [BatchDecision], "stop": bool}`. For each decision:
   - **escalate:** the batch's plans become `escalated`, tagged `duty-manager`.
   - **approve:** routine plans become `approved`. Escalated plans need `approve_escalated` or an edit.
   - **edits:** `apply_edit()` moves the whole booking and re-derives the entitlements.
   - **Settled plans** (approved, fulfilled, notified) are never touched (D-030).

### 4.6 Fulfil
For each `approved` plan (8 concurrently):
1. `hold_seat` for a single assignment; a split is marked `MANUAL-SPLIT`.
2. `hold_rooms` for any hotel entitlement.
3. `issue_meal_voucher(total)`.

Any error sets `failed` with the `fulfilment-failed` escalation.

### 4.7 Comms
- Templates are keyed by `(language, care_type ∈ {hotel, home, day})` and cached in `templates`.
- The LLM (Flash-Lite) returns a `MessageTemplate`, checked by `template_problems()`:
  - allowed placeholders: `first_name, pnr, old_flight, new_flight, new_dep, destination, cause, extras, decline_link`;
  - required: `pnr, new_flight, new_dep, extras, decline_link`.
  - If it fails, the reviewed `FALLBACK[lang]` is used.
- `extras` is built by code from a fixed EN/AR/HI phrase table, one line per entitlement (8.3).
- Only `fulfilled` plans are messaged (8.1).

## 5. LLM gateway (`core/llm.py`)

`GeminiLLM.generate(system, prompt, schema, lite=False, tools=None) -> LLMResult[T]`:

1. **Model:** Lite if `lite`, or if the breaker is open (`time < flash_down_until`); otherwise Flash.
2. **Concurrency:** an `asyncio.Semaphore(GEMINI_MAX_CONCURRENCY)`. Latency is measured after the slot is acquired.
3. **Optional tool loop** (at most 4 rounds): FunctionDeclarations from the MCP input schemas; function results fed
   back as `Part.from_function_response`.
4. **Structured call:** `response_mime_type=json`, `response_json_schema=schema.model_json_schema()`,
   `thinking_level=LOW`. If validation fails, one retry with the error appended; then `LLMUnavailable`.
5. **`_call`:**
   - `wait_for(timeout)`, with retries on 408/429/5xx/timeouts using exponential backoff (cap 30s).
   - After 2 failures on Flash, switch to Lite and open a 120s breaker.
   - Usage includes thinking tokens; cost is computed per model from `config/pricing.yaml`.
6. **Observability:** a `llm_call` log event, plus an optional Langfuse generation.

`OfflineLLM` always raises `LLMUnavailable`, which drives every rules fallback. `tests/fakes.ScriptedLLM` is the test
double.

## 6. MCP contracts (`mcp_servers/`)

| Server | Tool | Input | Output | Notes |
|---|---|---|---|---|
| ops_data | `get_closure_notices()` | — | `list[ClosureNotice]` | published only, newest first |
| | `list_flights(airport, start, end)` | IATA, ISO times (any offset) | `list[Flight]` | departures with start ≤ dep < end |
| | `get_flight(flight_no)` | `FA123/02SEP` | `FlightDetail` | + PNR and passenger counts |
| bookings | `list_passengers(flight_no)` | | `list[Passenger]` | party size, onward haul and time |
| | `get_itinerary(pnr)` | | `Itinerary` | flown, disrupted and onward segments |
| | `find_rebooking_options(pnr, earliest, latest)` | | `list[RebookingOption]` | AUH + DXB, seats per cabin, `protects_onward` |
| | `hold_seat(pnr, flight_no, cabin?)` | | `SeatHold` | **write**; id = hash(pnr, flight, cabin); replaces an old hold |
| hotels | `find_rooms(airport, nights, count)` | | `list[HotelOption]` | nearest first; `airside` flag |
| | `hold_rooms(pnr, hotel_id, nights)` | | `RoomHold` | **write**; rooms per 4.4; idempotent and replaceable |
| | `issue_meal_voucher(pnr, amount_aed)` | total entitlement | `MealVoucher` | **write**; same total = same; higher = top-up; lower = no change |

Each server process keeps one SQLite connection (WAL, `synchronous=NORMAL`); writes use `BEGIN IMMEDIATE`. The
client (`Toolbox`) uses pools (bookings ×3, hotels ×2) and `FastClientSession`, which skips the duplicate jsonschema
re-validation; results are validated by Pydantic in the agents.

## 7. Data schemas

**Airline DB** (`scripts/seed.py`, copied per run):
- `notices(notice_id, received_at, source, text, published)`
- `carriers(code, name)`
- `flights(flight_no PK, carrier, origin, destination, dep, arr, aircraft, haul, capacity, avail_f, avail_j, avail_y)`
- `passengers(pax_id PK, pnr, first_name, last_name, phone, email, language, cabin, loyalty_tier, age,
  unaccompanied_minor, assistance, is_transfer, uae_entry_eligible, home_base_auh)`
- `segments(pnr, seq, flight_no, carrier, origin, destination, dep, arr, cabin, status)`
- `hotels(hotel_id PK, name, airport, airside, stars, distance_km, rate_aed, rooms_available)`
- `seat_holds(pnr PK, …)`, `room_holds(pnr PK, …)`, `meal_vouchers(pnr PK, voucher_id, amount_aed, created_at)`

All times are ISO-8601 in GST.

**Ledger** (`runs/ledger.db` table `decisions`, plus `runs/<id>/ledger.jsonl`):
`decision_id (PK, hash of run/agent/subject/key), run_id, agent, subject, decision, inputs_summary, rationale,
policy_citations[], alternatives_considered[], confidence, decided_by (rules|llm|human), business_value, tokens_in,
tokens_out, latency_ms, cost_usd, created_at`. Inserts use `OR IGNORE`, so a re-executed node never duplicates rows.

**Run log** (`runs/<id>/run.log.jsonl`): events `step_start`, `step_end`, `tool_call`, `llm_call` and
`langfuse_error`, with `run_id`, `agent`, `step`, `timestamp`, latency, tokens and cost. PII is redacted.

## 8. UI internals (`app/`)

- `jobs.start(run_id?, resume?, offline)` runs `open_run` + `stream` in a daemon thread with `asyncio.run`, and sets
  `status` to running, paused, done or error.
- `data.RunView`: `state`, `interrupt`, `ledger` DataFrame, `events`, `metrics`, `baseline`. `batches` is a cached
  property that rebuilds pending batches.
- `timeline()`: one row per `step_end`, joined to ledger decisions in the step window.
- Replay: offsets are the cumulative `clip(seconds, 0.5, 2.5) + 0.3`. It pauses at the first approval `step_start`;
  "Approve" plays the rest. A fragment with `run_every=0.5s` drives the progress.

## 9. Error handling summary

| Failure | Behaviour |
|---|---|
| Gemini 429/5xx/timeout | Retry with backoff → failover to Lite → `LLMUnavailable` → rules fallback |
| Invalid LLM JSON | One corrective retry → fallback |
| Illegal supervisor step | Guard default; logged with the spend |
| LLM rebooking violates constraints | Rejected by `validate()` → rules proposal → 72h earliest → escalate |
| MCP tool error | `ToolCallError`; `map()` returns errors per item; fulfil marks the plan `failed` |
| Inventory changed before a hold | `failed` + `fulfilment-failed` escalation |
| Process restart mid-run | Resume from the SQLite checkpoint; idempotent writes and ledger make it safe |
