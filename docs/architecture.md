# SkyRec architecture (summary)

> The full design is in [HLD.md](HLD.md) (high level) and [LLD.md](LLD.md) (low level). This page is the one-screen summary.

```
Closure event ──► Supervisor (LangGraph) ──► Ops UI (Streamlit)
                      │
     ┌──────────┬─────┴─────┬──────────────┬──────────┐
  Sensing    Impact     Rebooking     Care+Policy    Comms
                            └──► HUMAN APPROVAL ◄──┘     ▲
                                       └── approved ─────┘
     All agents reach data ONLY via:
     ops_data MCP · bookings MCP · hotels MCP · Policy RAG
     Observability: JSON logs · decision ledger · run metrics
```

## Layers

| Layer | Modules | Rule |
| --- | --- | --- |
| UI | `app/` | Reads state, the ledger and metrics, and resumes the graph. Never calls MCP or Gemini directly. |
| Orchestration | `agents/supervisor.py` | An LLM supervisor agent constrained by a code guard (legal next steps), plus the approval `interrupt`. |
| Agents | `agents/*.py`, `agents/prompts/*.md` | Each agent has its own prompt, typed Pydantic I/O and its tool list. |
| Core | `core/` | `llm.py` is the only Gemini caller. The other modules are `scoring.py`, `rag.py`, `ledger.py`, `logging.py`, `models.py` and `config.py`. |
| Data access | `mcp_servers/` | FastMCP over stdio is the only code that opens `skyrec.db`. |

## Who decides what

| Decision | Decided by | Why |
| --- | --- | --- |
| Next step in the run (re-sense, re-plan, escalate, batch order) | LLM supervisor (Flash) within the code guard | Judgement about the situation as a whole. The guard keeps the safety invariants in code. |
| Parse closure notice → `DisruptionEvent` | LLM (Flash) | The input is free text. |
| Affected flights and passengers | rules (MCP queries) | It is a countable lookup. |
| Passenger priority | rules (`core/scoring.py`) | It must be auditable and reproducible. |
| Default rebooking | rules | Earliest same-cabin option that protects the connection. |
| Rebooking exceptions | LLM (Flash) | Needs judgement, and the LLM must explain its choice. |
| Hotel, meal and transport entitlement | rules, grounded by Policy RAG | Every amount maps to a clause ID. RAG retrieves the clause text and checks agreement (D-025). |
| Approve, edit or escalate | human | Accountability stays with ops. |
| Message text | LLM (Flash-Lite) | Language only. Names, flights and times are filled from data. |

The phases are described in [plan.md](plan.md) and the reasoning in [decisions.md](decisions.md).
