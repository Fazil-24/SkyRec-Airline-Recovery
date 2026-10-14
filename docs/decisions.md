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
