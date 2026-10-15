# High-Level Design: SkyRec

| | |
|---|---|
| Version | 0.1 (prototype), 15 Oct 2026 |
| Audience | Architects, engineering leads, customer IT |
| Related | [BRD](BRD.md) · [LLD](LLD.md) · [Tech spec](TECH_SPEC.md) · [Decisions](decisions.md) |

## 1. Purpose

SkyRec turns an airspace-closure notice into an approved, policy-compliant recovery plan for every affected
passenger, and notifies them. A team of agents does the work, and a human duty manager approves before anyone is
contacted. This document describes the system's structure, its main flows, and the qualities it is designed for.

## 2. Design principles

1. **Rules for anything countable; AI for language and judgement** (D-001). Priority, default rebooking and
   entitlements are deterministic. The AI reads notices, resolves exceptions, writes summaries and drafts message
   templates.
2. **Humans approve; code enforces it** (D-008, D-011). Safety invariants live in a code guard, not in prompts.
3. **Agents never touch the database** (D-010, D-018). All data access goes through MCP servers, the integration seam
   for real airline systems.
4. **Everything is explainable** (D-024). Every decision goes to a ledger with who, why, clause, confidence and cost.
5. **Degrade, don't fail** (D-019, D-026). The order is Flash, then Flash-Lite, then rules.
6. **Privacy by default** (D-020). No personal data goes to the AI, and logs are redacted.

## 3. System context

```mermaid
flowchart LR
    DM[Duty manager] -->|approve / edit / escalate| UI[SkyRec ops UI]
    NOTAM[NOTAM / ops feed] --> SR
    UI <--> SR[SkyRec agents]
    SR <-->|MCP| RES[(Reservations: bookings)]
    SR <-->|MCP| HOT[(Hotels & vouchers)]
    SR <-->|MCP| OPS[(Flight schedule & notices)]
    SR -->|structured prompts, no PII| GEM[Google Gemini]
    SR -->|messages EN/AR/HI| PAX[Passengers]
    SR --> AUD[(Decision ledger & logs)]
    AUD --> COMP[Compliance / audit]
```

In the prototype, the reservation, hotel and operations systems are simulated by three MCP servers over a synthetic
SQLite database. Passenger messages are generated and recorded, not sent.

## 4. Logical architecture

```mermaid
flowchart TB
    subgraph Experience
        UI[Streamlit UI<br/>Ops board · Approval · Passenger · Ledger · Value<br/>Replay & Live modes]
        CLI[CLI · make run-cli]
    end
    subgraph Orchestration
        SUP[Supervisor agent<br/>Gemini, inside a code guard]
        G[Guard: legal next steps<br/>approval gate · new-notice rule · turn cap]
        CP[(LangGraph SQLite<br/>checkpointer)]
    end
    subgraph Agents
        SEN[Sensing] --> IMP[Impact] --> REB[Rebooking] --> CAR[Care + Policy]
        APR[Approval<br/>interrupt] --> FUL[Fulfil] --> COM[Comms]
    end
    subgraph Platform
        LLM[LLM gateway<br/>core/llm.py]
        TB[Toolbox<br/>MCP client]
        RAG[Policy RAG<br/>42 clauses]
        LED[(Ledger + JSON logs<br/>+ metrics)]
    end
    subgraph Data["Data access (MCP servers)"]
        OD[ops_data]
        BK[bookings ×3]
        HT[hotels ×2]
        DB[(Per-run SQLite copy)]
    end
    UI --> SUP
    CLI --> SUP
    SUP <--> G
    SUP --> Agents
    SUP --- CP
    Agents --> LLM
    Agents --> TB --> OD & BK & HT --> DB
    CAR --> RAG
    REB --> RAG
    Agents --> LED
    LLM -->|Flash → Flash-Lite → rules| GEMINI[Gemini API]
```

| Layer | Responsibility | Main modules |
|---|---|---|
| Experience | Duty-manager UI, terminal driver, Replay | `app/`, `agents/cli.py` |
| Orchestration | Choosing the next step, pausing for approval, resuming, persistence | `agents/supervisor.py`, `agents/state.py`, `agents/runner.py` |
| Agents | Domain work, one module per agent, prompts in `agents/prompts/` | `agents/{sensing,impact,rebooking,care,approval,comms}.py` |
| Platform | The only Gemini caller, the MCP client, policy search, audit, logs, metrics | `core/` |
| Data access | Airline data and write actions as MCP tools | `mcp_servers/` |

## 5. Main flow

```mermaid
sequenceDiagram
    participant UI as Duty manager (UI)
    participant S as Supervisor + guard
    participant A as Agents
    participant M as MCP servers
    participant G as Gemini
    UI->>S: Trigger closure
    S->>A: Sensing
    A->>M: get_closure_notices
    A->>G: parse NOTAM → closure window
    S->>A: Impact (rules) + summary (AI)
    A->>M: list_flights, list_passengers ×40
    S->>A: Rebooking (rules; AI for exceptions, validated)
    A->>M: find_rebooking_options ×3,400
    S->>A: Care (rules + Policy RAG)
    S-->>UI: interrupt: batches + briefing
    UI->>S: decisions (approve / edit / escalate)
    S->>A: Fulfil (holds, vouchers; idempotent)
    A->>M: hold_seat, hold_rooms, issue_meal_voucher
    S->>A: Comms (AI templates, data-filled)
    Note over S: A new NOTAM forces sensing → re-plan → re-approve
```

## 6. Key design decisions

| Decision | Reason | Ref |
|---|---|---|
| Deterministic rules for priority, rebooking defaults and entitlements | Reproducible, auditable; cost scales with exceptions | D-001 |
| AI supervisor inside a code guard | Adapts mid-recovery; invariants cannot be prompted away | D-011, D-021 |
| MCP for all data access, server pools | Integration seam; speed (MCP overhead dominates query time) | D-004, D-018 |
| Human approval by tier-ordered batches; individual sign-off for escalations | Accountability without slowing routine cases | D-008, D-023, D-035 |
| Policy RAG grounds rules (multi-query retrieval) | Clause text for auditors; measured recall 0.99 | D-025, D-037 |
| Per-run database copy, SQLite checkpoints | Isolated, reproducible, auditable runs | D-006, D-017 |
| Idempotent writes; one message per plan version | No double holds or duplicate texts on retries and re-plans | D-014, D-029, D-030 |
| Flash → Flash-Lite → rules | Keeps working when the model is overloaded | D-019, D-026 |
| Replay snapshot of a real run | Zero-cost, zero-key stakeholder demo | D-034, D-038 |

## 7. Quality attributes

| Attribute | How it is achieved | Evidence |
|---|---|---|
| Performance | Rules first; batched AI exceptions; MCP server pools; SQLite WAL | 5.4 min for 3,435 bookings (live) |
| Cost | About 70 AI calls per run; Flash-Lite for bulk text | About $0.70 per run (estimate) |
| Safety | Code guard; approval gate; mandatory re-sense on new notices | Guard and graph tests |
| Correctness | Validated AI answers; golden set | 100% policy compliance |
| Auditability | Ledger of every decision; JSON logs; metrics | About 17k decisions per run |
| Resilience | Retries, backoff, timeouts, failover, rules fallback, resumable runs | Live run during a Flash 503 outage |
| Privacy | No PII to the AI; log redaction; hermetic tests | Graph test asserts no PII in prompts |
| Portability | uv lockfile; Docker; Streamlit Cloud; Replay without secrets | `docs/deploy.md` |

## 8. Deployment view

```mermaid
flowchart LR
    subgraph Host["Streamlit Community Cloud / Render (Docker)"]
        APP[Streamlit app] --> JOB[Background run thread]
        JOB --> MCP1[MCP: ops_data]
        JOB --> MCP2[MCP: bookings ×3]
        JOB --> MCP3[MCP: hotels ×2]
        APP --> DEMO[(runs/demo snapshot)]
        JOB --> RUNS[(runs/&lt;run_id&gt;/: DB copy, checkpoints, ledger, logs)]
    end
    JOB -->|HTTPS| GEM[Gemini API]
```

- With **no key**, only Replay mode runs and there are no outbound calls.
- With **a key**, Live mode spawns the MCP servers as local subprocesses (stdio) and calls Gemini over HTTPS.
- At a customer, the MCP servers would sit in the airline's network, in front of its real systems.

## 9. Constraints and limitations

- Single hub, single event type (airspace closure). Synthetic data.
- Messages are recorded, not delivered. No authentication or roles in the prototype UI.
- Free-tier Gemini latency and availability vary. The design tolerates this, but run time grows.
- App code is about 4k lines, over the original 2.5k target, by choice (D-039).
