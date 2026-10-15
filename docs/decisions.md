# SkyRec — decision log

Each entry records the context, the options considered, the choice and the business reason. Newest entries go at the bottom.

---

## D-001 Deterministic code for anything countable; LLM for language, judgement on exceptions and summaries

- **Context:** Recovery decisions affect thousands of passengers and carry regulatory and cost exposure. An auditor or a duty manager must be able to ask "why?" for any of them.
- **Options:** (a) one LLM agent decides everything; (b) the LLM decides per passenger with tools; (c) rules decide whatever can be counted or checked, and the LLM handles free text, exceptions and explanations.
- **Choice:** (c). Priority scoring, default rebooking picks and entitlement amounts are pure functions. The LLM parses the closure notice, handles rebooking exceptions (no option within 24h, split families, assistance needs), writes duty-manager summaries and drafts passenger messages.
- **Business reason:** Results are reproducible (the same input gives the same plan), cost scales with the number of exceptions rather than with passenger count, and every number can be defended to a regulator. The LLM is used only where language or judgement adds value.

## D-002 Gemini models: Flash by default, Flash-Lite for bulk text

- **Context:** The brief requires Gemini only. The model IDs were checked on 2026-10-13 against ai.google.dev/gemini-api/docs/models. `gemini-3.8-flash` and `gemini-3.5-flash-lite` are both current and stable, so the defaults in the brief are correct.
- **Options:** run every agent on Flash; run every agent on Flash-Lite; mix them.
- **Choice:** Use `GEMINI_MODEL` (Flash) for Sensing and rebooking exceptions, where getting it wrong costs money or strands a passenger. Use `GEMINI_MODEL_LITE` for the Impact summary and Comms drafting, which are high volume and low risk. Both IDs come from env.
- **Business reason:** Spend goes where judgement matters. Messages and summaries are templated around data fields, so a cheaper model is good enough there and keeps cost per recovered passenger low.

## D-003 Call Gemini through `google-genai` directly, behind one wrapper (`core/llm.py`)

- **Context:** LangGraph works with any callable node. We need retries, timeouts, a concurrency cap and token/cost capture on every call.
- **Options:** `langchain-google-genai` chat models; the `google-genai` SDK wrapped in our own module.
- **Choice:** The `google-genai` SDK with a response schema mapped to Pydantic, all inside `core/llm.py`. No other module imports the SDK.
- **Business reason:** There is a single choke point for cost control, rate limiting, PII hygiene and ledger capture. Swapping models or adding guardrails is a one-file change, which is what you want in week one at a customer.

## D-004 Pin the MCP SDK to the 1.x line

- **Context:** `mcp` 2.3.0 is the latest release, but `langchain-mcp-adapters` 0.3.2 declares `mcp<2.0.0`.
- **Options:** use mcp 2.x and write our own client glue; use mcp 1.x (latest 1.30) with the official adapters.
- **Choice:** `mcp>=1.30,<2` together with `langchain-mcp-adapters>=0.3.2`. FastMCP in 1.x supports stdio servers as specified.
- **Business reason:** A supported, documented integration beats custom glue in a prototype. We can upgrade once the adapter supports 2.x.

## D-005 Use `gemini-embedding-001` and a NumPy index for the Policy RAG

- **Context:** The policy is 8–12 short sections, which comes to about 40 clause chunks. The docs list `gemini-embedding-2-preview` (preview) and `gemini-embedding-001` (stable).
- **Options:** Chroma or NumPy for the index; the preview or the stable embedding model.
- **Choice:** The stable `gemini-embedding-001`, with a cosine-similarity search over a `.npz` file. Every chunk is one clause and carries its clause ID.
- **Business reason:** At this size a vector DB adds deployment weight without benefit. Using one clause per chunk means every entitlement can cite an exact clause ID, which is the audit requirement. A stable model avoids preview deprecations breaking a recorded demo.

## D-006 SQLite for operational data, checkpoints and the ledger

- **Context:** The prototype must run locally and on Streamlit Community Cloud with no external services.
- **Choice:** One SQLite file for synthetic airline data (`data/skyrec.db`), the LangGraph SQLite checkpointer (`data/checkpoints.db`), and the ledger table, mirrored to JSONL per run under `runs/<run_id>/`.
- **Business reason:** There is zero infrastructure to stand up for a demo, and the JSONL ledger is a portable audit artefact that can be handed to a customer's compliance team.

## D-007 Fixed scenario clock and fixed random seed

- **Context:** The demo, the evals and the baseline comparison must be repeatable.
- **Choice:** Seed Faker and `random` with a fixed seed, and anchor all times to a scenario date (2 Sep 2026, AUH local time, UTC+4) instead of the wall clock.
- **Business reason:** Repeated runs give identical passenger sets and priority rankings, so the Value tab compares like with like and the recorded demo matches a live run.

## D-008 Approval in batches by priority tier, enforced with a LangGraph interrupt

- **Context:** No passenger may be contacted, and no seat or room held, before a human approves. A duty manager cannot review 6,000 plans one by one.
- **Options:** approve each plan individually; approve once for the whole run; approve per batch.
- **Choice:** Plans are grouped by tier and flight. The graph pauses with `interrupt`, and the UI resumes it with per-batch decisions (approve, edit one plan, or escalate). Write tools and Comms run only on approved items, and they are idempotent per PNR and action.
- **Business reason:** The highest-risk passengers get human eyes first. Control stays with ops, which is the precondition for an airline to trust automation. Idempotency means a retried or double-clicked approval never double-books a room.

## D-009 Install the project as a package with top-level modules

- **Context:** The brief's layout uses top-level `app/`, `agents/`, `core/` and `mcp_servers/`. Streamlit and MCP stdio servers run as separate processes and need imports to resolve the same way in each.
- **Choice:** Build with hatchling. `uv sync` installs the project in editable mode, so `from core.models import ...` works from Streamlit, the MCP servers, the CLI and pytest without `sys.path` hacks.
- **Business reason:** Fewer "works on my machine" failures during a live demo or a deploy.

## D-010 Use a fictional airline, synthetic data and PII redaction

- **Context:** The demo is shown to airline stakeholders and recruiters.
- **Choice:** Use "Falcon Air", hub AUH, with a neutral teal accent and no real carrier names, liveries or colours. All passengers come from Faker. Logs redact names and phone numbers even though the data is synthetic.
- **Business reason:** There is no IP or privacy exposure, and the redaction shows the production habits a customer would expect from day one.

## D-011 The supervisor is an LLM agent, fenced by a code guard

- **Context:** The supervisor was first planned as plain routing code. In review, the product owner wanted it to be a real orchestrating agent: the "duty manager's chief of staff" that looks at the situation as a whole, not a fixed pipeline.
- **Options:** (a) a deterministic router, which is predictable but has no judgement; (b) a free LLM router, which is flexible but could skip approval or loop; (c) an LLM supervisor that chooses among the steps a code guard allows.
- **Choice:** (c).
  - **Guard (code):** a state machine computes the legal next steps. Approval cannot be bypassed, Comms and write tools need an approved batch, and there is a maximum number of supervisor turns.
  - **Supervisor (Flash):** returns a `SupervisorDecision` (next step, reason, optional instructions to the agent). It decides whether to re-run Sensing on a low-confidence or ambiguous notice, re-plan when the closure is extended, return exceptions to Rebooking when hotels run out, escalate early on high impact, and order the approval batches.
  - **Fallback:** an illegal choice, an LLM error, or Replay mode falls back to the guard's default step (`decided_by="rules"`).
  - **Ledger:** every routing decision is written to the ledger with its reason.
- **Business reason:** The airline gets an agent that adapts when the situation changes mid-recovery (a revised NOTAM, hotels sold out), which is when manual processes break down. The guarantees an auditor and the ops controller care about (human approval before any contact, no runaway cost) are still enforced in code, not by a prompt. Cost stays small: about 6–10 supervisor calls per run, against thousands of passengers.

## D-012 Store all times in Gulf Standard Time; flight numbers carry the date

- **Context:** NOTAMs are published in UTC, ops control works in local time, and the same flight number operates every day.
- **Choice:** Every stored time is ISO-8601 in GST (UTC+4), and every tool accepts any offset and normalises it. Flights are keyed as `FA123/02SEP`, the usual ops notation.
- **Business reason:** Converting from UTC to local time is a classic source of disruption errors. Doing it once, in the data layer, means a closure stated in UTC selects exactly the right departures. The test suite checks this.

## D-013 Calibrate rebooking capacity, including recovery flights, so about 9% of passengers are exceptions

- **Context:** With normal loads on the remaining schedule, 43% of passengers had no same-cabin seat within 24 hours. That is realistic for a large closure, but most of the run would then be LLM exceptions.
- **Options:** keep the 43%; raise free capacity at random; model what airlines actually do.
- **Choice:** Model network control's response: 8 extra Falcon Air recovery flights (FA9xx) on the evening of 2 Sep to the busiest destinations, plus normal 70–95% loads on the remaining flights. Result: about 9% of passengers lack a same-cabin seat within 24 hours.
- **Business reason:** This keeps the demo realistic (recovery flights are standard practice) and shows the intended split: rules handle the bulk, and the LLM and humans focus on the hard 10%. The seed is a parameter, so a harsher scenario can be generated for a stress demo.

## D-014 Write tools are idempotent through deterministic IDs and one active hold per PNR; approval is enforced in the graph

- **Context:** The brief requires `hold_*` and `issue_*` to be idempotent and to run only after approval.
- **Choice:**
  - **Hold IDs:** each hold ID is a hash of (PNR, target, parameters). A repeated call returns the same ID with status `already_held`.
  - **Replacing a hold:** asking for a different flight or hotel releases the old hold and returns `replaced`, so seat and room counts stay correct after a duty manager edits a plan.
  - **Vouchers:** a meal voucher for a different amount is rejected, never duplicated.
  - **Approval gate:** the approval check lives in the graph's code guard (D-011), not in the servers. The servers stay plain data services, and the gate is tested in one place.
  - **Extra parameter:** `hold_seat` takes an optional `cabin` argument, beyond the brief's signature, so the policy upgrade (FA-CARE-3.5) can be held.
- **Business reason:** A double-clicked approval or a retried network call can never double-book rooms or issue two vouchers, which is a real cost leak in manual recovery. An edit cleanly moves inventory.

## D-015 Model transit passengers, UAE entry eligibility and home-base passengers

- **Context:** At a Gulf hub, about half the passengers are in transit. Many of them cannot leave the airport, and local residents should go home rather than to a hotel.
- **Choice:** Each passenger carries three flags: `is_transfer`, `uae_entry_eligible` and `home_base_auh`. The policy uses them: airside hotel only (FA-CARE-4.3), no rebooking via DXB without entry eligibility (FA-CARE-3.3), and a taxi home instead of a hotel (FA-CARE-4.2, 6.3).
- **Business reason:** These distinctions drive most of the real care cost and most of the customer-service failures in a hub closure. Getting them right is where a copilot earns trust with ops.

## D-016 The NOTAM feed includes noise and a held-back revision

- **Context:** The Sensing agent should do real work, and the supervisor (D-011) needs a reason to re-plan.
- **Choice:** The feed contains a DXB runway NOTAM that is not relevant, and the AUH closure stated in UTC (02:00–10:00Z, which is 06:00–14:00 GST). A revision extending the closure to 16:00 GST is seeded unpublished; a later scenario step publishes it to trigger the re-plan path.
- **Business reason:** This shows the LLM doing what rules do badly (reading messy operational text) and lets the demo show the system adapting mid-recovery, which is the moment manual processes break down.

## D-017 Every run gets its own copy of the database (planned for Phase 3)

- **Context:** Holds and vouchers change inventory, while demos and the baseline comparison need identical starting conditions.
- **Choice:** The MCP servers read `SKYREC_DB_PATH`. Each run copies the seeded database to `runs/<run_id>/skyrec.db` and launches its servers against that copy.
- **Business reason:** Runs are isolated and reproducible, and each run folder is a complete audit package: inputs, ledger, logs and the final inventory state.

## D-018 Agents use the official MCP client directly; busy servers run as small process pools

- **Context:** Agents call Gemini through `google-genai` (D-003), not LangChain, so `langchain-mcp-adapters` added a layer we did not use. Profiling also showed that about 20 ms of every ~25 ms tool call went on the MCP client re-validating results against their JSON schema.
- **Choice:**
  - **Client:** one `mcp.ClientSession` per server per run (`core/toolbox.py`). The adapter dependency is removed, which supersedes D-004's reason for it; `mcp<2` stays pinned.
  - **Validation:** the client's duplicate schema re-check is skipped, because every result is loaded into the same Pydantic models the server emits.
  - **Pools:** `bookings` runs as 3 processes and `hotels` as 2.
  - **SQLite:** servers keep one connection each, in WAL mode.
- **Result:** reads fell from 16 ms to 6.6 ms per call and writes from about 60 ms to 3 ms. A full 3,435-booking run went from 8 minutes to about 1–2.
- **Business reason:** The duty manager gets the full plan within a couple of minutes of the NOTAM. The MCP boundary is kept: the swap-in-real-systems story (D-010) costs nothing in speed.

## D-019 Every LLM step has a rules fallback

- **Context:** Gemini can be rate-limited, time out or return invalid JSON, and a recruiter may run the app with no key at all.
- **Choice:** Each agent catches `LLMUnavailable` and degrades as follows:
  - **Sensing:** parses the ICAO B)/C) fields.
  - **Impact:** writes a templated summary.
  - **Rebooking:** proposes the earliest compliant seat within 72h and escalates it.
  - **Comms:** uses reviewed EN/AR/HI templates.
  - **Supervisor:** takes the guard's default step.

  Fallback decisions are logged as `decided_by="rules"` with the reason. `make run-cli ARGS=--offline` exercises this path, and a test asserts it.
- **Business reason:** An LLM outage slows the recovery down; it never stops it. Ops leaders ask about this first.

## D-020 PII minimisation: names, phones and emails never go to the LLM

- **Choice:**
  - **Exception cases** reach Gemini as pax IDs, ages, cabin, assistance codes and transit flags only.
  - **Supervisor** sees aggregate counts only.
  - **Comms templates** use placeholders, and code fills in names, flights and times.
  - **Test:** a graph test asserts that no prompt contains a passenger name or email.
- **Business reason:** This keeps the prototype on the right side of UAE PDPL and GDPR thinking from day one. Templates also make wording consistent and reviewable, and they stop the model from inventing a flight number or amount.

## D-021 A newly published NOTAM always forces a sensing pass (found by testing)

- **Context:** The first version of the guard offered the supervisor a choice between "sensing" and "approval" when a new notice appeared. The graph test showed a supervisor could legally keep approving plans against a superseded closure window.
- **Choice:** When a new notice is published, the only legal next step is `sensing`, unless the duty manager has already approved work that must be secured first. The supervisor can still add instructions. Impact then invalidates every plan that departs inside the new window, and those passengers are re-planned (versioned in the ledger) before more approvals.
- **Business reason:** Acting on stale closure information is the most expensive error in a disruption. It is now impossible by construction, not merely unlikely.

## D-022 Comms writes one template per language and situation, plus a fixed phrase table for entitlements

- **Choice:** Gemini Flash-Lite writes about 9 templates in total (EN/AR/HI × hotel / home / same-day), validated for allowed and required placeholders and cached for later approval rounds. Entitlement lines come from a reviewed EN/AR/HI phrase table, so every entitlement is always stated (FA-CARE-8.3). One message goes to each booking's lead passenger after fulfilment.
- **Business reason:** About 9 LLM calls instead of about 3,000 per run. Messages are consistent, legally reviewable and in the passenger's own language.

## D-023 Escalated plans need an individual human approval

- **Choice:** Approving a batch approves its routine plans only. Escalated plans (FA-CARE-9.x, 3.4) stay with the duty manager until they are approved by name or edited. Edits move the whole booking to another flight and re-derive the care entitlements automatically.
- **Business reason:** Bulk approval speeds up the 90% of routine cases without rubber-stamping the cases policy reserves for human judgement.

## D-024 The ledger lives outside the graph state, with deterministic IDs

- **Context:** LangGraph re-executes the interrupted node on resume, and checkpointing about 16,000 decisions in state would bloat every checkpoint.
- **Choice:** Agents write `Decision` rows straight to `runs/ledger.db` and `runs/<run_id>/ledger.jsonl`. IDs are hashes of (run, agent, subject, version), and inserts are `OR IGNORE`, so a re-executed node cannot duplicate rows. This part of Phase 4 was built early because every agent needs it.
- **Business reason:** There is one audit trail per decision, even across pauses, retries and restarts.

## D-025 Policy RAG grounds and checks the rules; it does not replace them

- **Context:** The brief asks Care to decide entitlements by querying the Policy RAG, with every entitlement citing a clause ID. Letting retrieval pick amounts would make outcomes depend on embedding similarity, which is not auditable.
- **Options:** (a) the LLM reads retrieved clauses and decides amounts; (b) rules decide and RAG is decoration; (c) rules decide, and RAG grounds, checks and explains.
- **Choice:** (c).
  - **Index:** the policy is chunked one clause per chunk (42 chunks), embedded with `gemini-embedding-001` (768-d, RETRIEVAL_DOCUMENT) and stored in `data/policy_index.npz` by `make seed`.
  - **Per booking:** Care turns the booking's situation into a query, for example "wait over 8 hours overnight, hotel; transit passenger without UAE entry eligibility". All distinct situations are embedded in one batch call. Each care decision records the retrieved clauses and the **agreement rate**: how many rule-cited clauses retrieval also found.
  - **Drift guard:** a test fails if any clause ID cited in code or prompts is missing from the policy.
  - **Exception prompts:** rebooking exceptions receive the RAG-retrieved clause text, so Gemini reasons against the actual policy wording.
  - **Fallback:** with no key or during an embedding outage, retrieval falls back to TF-IDF, so citations never disappear.
- **Business reason:** Amounts stay deterministic and defensible. The RAG gives auditors the exact clause text behind every entitlement, plus a measurable signal (agreement) that code and policy still match after a policy update.

## D-026 Fail over from Flash to Flash-Lite, with a circuit breaker (found in the first live run)

- **Context:** On 2026-10-14 the first live run met `503 high demand` on `gemini-3.8-flash`, and Flash-Lite answered in up to 44 s. With plain retries, every Flash call spent about 1.7 minutes failing before the rules fallback.
- **Choice:** After 2 retryable failures on Flash, the same call moves to Flash-Lite. A 120 s circuit breaker then sends new calls straight to Flash-Lite. Results record the model actually used, and cost is computed per model. Rules remain the final fallback (D-019). A unit test covers the fake-outage path.
- **Business reason:** In a real disruption the model provider is often under load at the same moment the airline is. Degrading to a cheaper, available model keeps planning moving, and the ledger shows exactly which model made each decision.

## D-027 One JSON log per run, PII redacted, metrics derived from logs

- **Choice:** `structlog` writes `runs/<run_id>/run.log.jsonl`. Every line carries `run_id`, `agent` and `step` (bound with contextvars by the graph-node wrapper, so concurrent tool and LLM calls inherit them), plus `tool`, `latency_ms`, tokens and cost.
  - **Redaction:** a processor masks name, phone and email keys and patterns.
  - **Metrics:** LLM call counts and costs come from these logs, so they stay correct when a run is paused in the UI and resumed in another process.
  - **Langfuse:** traces are sent only when `LANGFUSE_*` keys are set; prompts are already PII-free (D-020).
- **Business reason:** Ops and IT can answer "what happened at 06:12, and what did it cost?" from one file per incident, with no personal data in it.

## D-028 Baseline is a sampled simulation, not a full second run

- **Context:** The brief's baseline handles bookings one at a time, in file order, with the LLM on every booking: about 3,400 sequential Flash calls. On the free tier, and given today's latency, that would take hours and could hit rate limits.
- **Choice:** `make baseline` measures N real sequential calls (default 30) on the first bookings in file order and extrapolates time, tokens, cost and escalation rate to the full workload. The result is labelled "simulation: N real LLM calls extrapolated to M bookings".
  - **Optimistic assumptions for the baseline:** no seat conflicts, every non-escalated booking counts as recovered.
  - **Same for both modes:** human approval time is excluded.
  - **SkyRec numbers** are measured from the full run.
- **Business reason:** This gives an honest, reproducible comparison at a cost of cents, with the assumptions written next to the numbers. Optimistic assumptions for the baseline mean any SkyRec advantage is understated, not inflated.

## D-029 Meal vouchers are a running total: top up, never claw back (found in the live re-plan)

- **Context:** In the live extension run, 97 re-planned bookings failed fulfilment. Their meal entitlement changed (for example from AED 120 same-day to AED 80 per night with a hotel), and the voucher tool rejected a second amount.
- **Choice:** `issue_meal_voucher(pnr, amount_aed)` now takes the booking's *total* entitlement.
  - **Same total:** the same voucher comes back (idempotent).
  - **Higher total:** a top-up voucher for the difference is issued.
  - **Lower total:** nothing changes; the passenger keeps what they already hold.
- **Business reason:** This matches how airline voucher desks work. A passenger never loses a voucher they were promised, and a re-plan never double-issues one.

## D-030 Approval never touches a plan that is already settled (found in the live re-plan)

- **Context:** After the extension, the approval queue still showed round-1 "partial" batches, so their escalated plans could be approved. Approving such a batch flipped already-notified plans back to `approved`, which would have re-secured and re-messaged them.
- **Choice:** Approval only acts on plans in `draft` or `escalated`. Approved, fulfilled and notified plans are immutable to batch actions; they change only through a re-plan, which creates a new versioned plan. The graph test now approves everything after an extension and asserts zero fulfilment failures and no re-notification.
- **Business reason:** Passengers get exactly one message per plan version, so no duplicate "your new flight" texts, a classic complaint driver in real disruptions.

## D-031 Tests are hermetic: no real keys, no network, no spend

- **Context:** The Langfuse 401 errors seen during `pytest` showed that tests were picking up the developer's real `.env`, so the Care step was also calling live embeddings.
- **Choice:** `tests/conftest.py` blanks `GEMINI_API_KEY` and `LANGFUSE_*` before any project import. Retrieval in tests uses the TF-IDF fallback, and the LLM is scripted.
- **Business reason:** CI is free, deterministic and safe to run anywhere. Live behaviour is checked deliberately with `make run-cli`, not as a side effect of tests.

## D-032 First measured comparison (2026-10-15): what the numbers say, and do not say

- **Measured:** SkyRec (live run `skyrec-20261014-222052`, during a Flash outage, so on Flash-Lite) planned all 3,435 bookings in **6.1 min**, using **74 LLM calls** at an estimated **$0.74**. 643 plans were routed to a human under named clauses.
- **Simulated baseline:** 30 real sequential Flash-Lite calls (median 1.1 s each), extrapolated. It plans everything in about **62 min**, using **3,435 LLM calls** at about **$1.31**, and escalates **0** cases.
- **Reading:** SkyRec is about 10x faster to a full plan and costs about half as much in LLM spend. The bigger difference is governance. The baseline silently auto-decided every case policy reserves for a human (MEDA, no seat within 24h, split families), with no clause citations. On a day when the model answers in 30–90 s rather than 1 s, the baseline's sequential design scales linearly with that delay, while SkyRec's rules-first design barely notices.
- **Honest caveats, also shown in the Value tab:**
  - The baseline is a labelled simulation.
  - Both modes exclude human approval time.
  - The baseline is given optimistic assumptions (no seat conflicts).
  - One baseline call stalled for 8.6 h while the laptop slept, so projections use the median.

## D-033 The UI runs the graph in a background thread and reads progress from the same log and ledger as everything else

- **Context:** Streamlit re-runs its script on every interaction, while a recovery run takes minutes, spawns MCP servers and pauses for approval.
- **Choice:**
  - **Live runs:** each run or resume starts the graph in a daemon thread with its own event loop (`app/jobs.py`).
  - **Progress:** the UI polls every 0.5 s through a Streamlit fragment, and builds the step timeline from the run's JSON log plus the ledger. Live runs, finished runs and Replay all use this one timeline function.
  - **Approval:** "Submit" starts a resume job with `Command(resume=...)` against the SQLite checkpointer, so a duty manager can close the browser and approve later.
  - **No direct calls:** the UI never calls MCP or Gemini itself.
- **Business reason:** What the duty manager sees is exactly what auditors read later: the same ledger and log, not a separate UI-only state.

## D-034 Replay mode plays a recorded live run from a 1.4 MB snapshot

- **Choice:** `make record-demo` runs the scenario live (auto-approve plus closure extension), or exports an existing run with `--from-run`. Into `runs/demo/` it writes:
  - the state at the first approval pause, and the final state;
  - the ledger and the step and LLM events;
  - SkyRec and baseline metrics, plus metadata.

  Replay shows the recorded steps in their real order at compressed pacing (0.5–2.5 s per step), pauses at the approval queue, and plays the rest after "Approve".
- **Business reason:** A recruiter or stakeholder clicking the deployed link sees the real recorded behaviour (real Gemini reasoning, real numbers) instantly, with no API key and no cost. Live mode is one toggle away when a key is set.

## D-035 Approval UI: one batch in focus, batches rebuilt deterministically

- **Context:** At the pause, batch membership exists only inside the interrupted approval step. Rendering 18 expanders of 250-row tables made the page slow.
- **Choice:** The UI rebuilds pending batches with the same pure `build_batches` function the graph uses, so they are guaranteed identical. It shows an overview table plus one selected batch with its actions: approve, escalate, approve named escalated bookings, or edit one booking's flight. Decisions accumulate and are submitted together, or "Approve all batches" approves the routine plans in one click.
- **Business reason:** The duty manager reviews the highest-risk tier first at a glance, and the approval screen stays fast on a laptop during an incident.

## D-036 The golden set is written from the policy text, not from the code

- **Context:** An eval whose expected answers come from running the code only proves the code agrees with itself.
- **Choice:** `evals/golden.jsonl` holds 30 cases. Each case's expected entitlements, amounts, clause IDs and
  escalations were written by hand from the policy wording.
  - **Coverage:** every meal threshold boundary, hotels and nights, rooms per party, residents, transit without entry,
    an airside-full escalation, premium and Platinum, Gold miles at >12h, DXB coach, assistance, minors, the AED 3,000
    escalation, a 5-star sell-out, and the no-seat case.
  - **Scoring:** policy-compliance accuracy (exact match per case), clause precision and recall, and Policy RAG clause
    recall.
  - **Gate:** `make eval` runs the eval, and pytest enforces 100% compliance as a regression gate.
- **Result (2026-10-15):** 30/30 compliant, clause precision and recall 1.0.
- **Business reason:** "Is the copilot policy-compliant?" is the first question a customer's compliance team asks.
  This answers it with a number that cannot drift silently.

## D-037 Policy RAG: multi-query retrieval with domain query expansion (recall 0.75 → 0.99)

- **Context:** The eval showed single-query retrieval found only 75% of the clauses an entitlement relies on. One
  query mixing "overnight; transit; premium; wheelchair" blurs those topics together.
- **Choice:** Care describes a booking as separate facts, each naming what it implies (for example, "overnight wait of
  8 hours or more: hotel accommodation"). Retrieval searches the whole situation plus each fact and merges by best
  score. All distinct facts are embedded in one batched call per run.
- **Result:** clause recall rose to 0.99 with Gemini embeddings (0.97 with the offline TF-IDF fallback). Compliance
  is unchanged at 100%, because the rules still decide (D-025).
- **Business reason:** Every entitlement shown to a duty manager or auditor now comes with its supporting clause text,
  not just an ID.

## D-038 Deployment: Streamlit Community Cloud (primary), Render via Docker (backup); Replay by default

- **Choice:**
  - **Community Cloud** installs from `uv.lock`, its first-priority dependency file. The app adds the repo root to
    `sys.path`, so it works whether or not the host installs the project.
  - **Render** uses `render.yaml` with the Dockerfile (uv, frozen lockfile, DB seeded at build time).
  - **No secrets needed:** the Replay snapshot (1.4 MB) and the policy index (130 KB) are committed, so a link with no
    secrets shows the full recorded run. Live mode builds the DB on first use when a key is present.
  - **Caveat:** the Dockerfile was not built on the development machine, which has no Docker. Verify it on first deploy.
- **Business reason:** A recruiter or stakeholder link always works, costs nothing, and cannot burn the Gemini quota.

## D-039 Code size: trimmed dead code, kept the features (about 4k lines against a 2.5k target)

- **Context:** The brief asked for about 2,500 lines. The app (app, agents, core, mcp_servers) is about 3,950
  non-blank lines including docstrings, and `scripts/seed.py` adds about 420 more.
- **Choice:** Removed the dead LangChain connection helper and an unused property, moved test doubles into `tests/`,
  and tightened formatting. The remaining weight comes from features that earned their place in the live runs:
  - re-planning on a closure extension;
  - Flash failover;
  - the Replay snapshot;
  - the baseline;
  - idempotent fulfilment with voucher top-ups;
  - the LLM supervisor and its guard.

  Cutting further would remove a demo story or a safety property.
- **Business reason:** A smaller codebase that fails during the live demo, or cannot answer "what if the NOTAM
  changes?", is worth less than 1,500 extra readable lines.
