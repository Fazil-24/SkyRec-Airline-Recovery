# SkyRec build plan

Prototype of a multi-agent disruption-recovery copilot for **Falcon Air** (fictional), hub **AUH**.
Target: a 5–10 minute demo. Budget: about 2,500 lines of app code.

## Verified stack (2026-10-13)

| Piece | Choice | Version / ID |
| --- | --- | --- |
| Python / env | uv-managed CPython | 3.12, uv 0.13 |
| LLM (default) | Gemini Flash | `gemini-3.8-flash` |
| LLM (bulk/cheap) | Gemini Flash-Lite | `gemini-3.5-flash-lite` |
| Embeddings | Gemini Embedding (stable) | `gemini-embedding-001` |
| Gemini SDK | `google-genai` | 2.30 |
| Orchestration | LangGraph + SQLite checkpointer | 1.2 / 3.1 |
| MCP | `mcp` (FastMCP, stdio) + `langchain-mcp-adapters` | 1.30 (<2) / 0.3 |
| UI | Streamlit | 1.65 |
| Logs | structlog (JSON) | 26.1 |
| Vector index | NumPy cosine over clause chunks | — |

## Scenario

On a fixed scenario date (2 Sep 2026), a NOTAM-style notice closes AUH airspace from 06:00 to 14:00 local.
About 40 Falcon Air departures and about 6,000 passengers are affected. The run must produce a plan for every passenger, show it to a duty manager in batches, and contact passengers only after approval.

## Phases (stop after each): all six complete as of 2026-10-15

1. **Plan + scaffold**: verify models and SDKs, set up the repo skeleton, Makefile, `.env.example`, config, first decisions. *(this phase)*
2. **Data + MCP**: `scripts/seed.py` (Faker, fixed seed), the policy markdown with clause IDs, the `ops_data`, `bookings` and `hotels` FastMCP servers, and pytest coverage that calls every tool through an MCP stdio client.
3. **Agents + graph**: Pydantic models, `core/llm.py` (structured output, validation retry, backoff, timeout, semaphore, token capture), `core/scoring.py`, the five agent nodes plus their prompts, the supervisor `StateGraph` with an `interrupt` for approval and the SQLite checkpointer, and `make run-cli`.
4. **RAG + ledger + logging**: clause-chunked policy index with citations, the decision ledger (SQLite + JSONL), per-run structlog files with PII redaction, cost from `config/pricing.yaml`, baseline mode, and run metrics.
5. **Streamlit UI**: Ops board, Approval queue (resumes the interrupt), Passenger view, Ledger + trace, Value, and Replay mode.
6. **Evals, tests, deploy**: a 30-case golden set and scorer, `make record-demo`, a Dockerfile, deploy notes (Streamlit Community Cloud, Render) and a README with screenshots.

## Graph shape (Phase 3)

```
START → supervisor → sensing → supervisor → impact → supervisor → rebooking → supervisor → care
      → supervisor → approval (interrupt) → supervisor → comms → supervisor → END
```

The supervisor is an LLM agent (Flash) that chooses the next step, but only from the steps a code guard allows at that point. Agents never route themselves (see D-011).

- **Guard (code):** a small state machine lists the legal next steps. Approval cannot be skipped, Comms and write tools run only after approval, and a loop limit stops runaway routing.
- **Supervisor (LLM):** picks among the legal steps and records why in the ledger. Its real judgement calls are:
  - re-run Sensing when the notice is ambiguous or its confidence is low;
  - send exceptions back to Rebooking when Care finds no hotel capacity;
  - re-plan when a revised notice extends the closure;
  - escalate to the duty manager early when impact crosses a threshold;
  - decide the order in which approval batches are presented.
- **Fallback:** if the LLM fails, returns an illegal step, or the app is in Replay mode, the guard's default next step is used. This is logged as `decided_by="rules"`.

## Approval batches

Plans are grouped into batches by priority tier and flight: Tier 1 (minors, medical/assistance) first, then missed long-haul connections, then premium cabins, then everyone else.
The duty manager can approve a batch, edit a single plan or escalate. Write actions (`hold_seat`, `hold_rooms`, `issue_meal_voucher`) and Comms run only for approved plans.

## Out of scope for the prototype

Real airline integrations, auth, multi-hub events, payments, and outbound SMS or email sending. Comms produces the message text and records it, but does not deliver it.
