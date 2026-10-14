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
