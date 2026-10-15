# Business Requirements Document: SkyRec

| | |
|---|---|
| Product | SkyRec, a disruption-recovery copilot |
| Customer (fictional) | Falcon Air, hub Abu Dhabi (AUH) |
| Document owner | [Your name], Forward Deployed AI Engineer |
| Status | Prototype complete (v0.1), 15 Oct 2026 |
| Related | [HLD](HLD.md) · [LLD](LLD.md) · [Tech spec](TECH_SPEC.md) · [Decision log](decisions.md) |

---

## 1. Background

On **28 February 2026** Gulf states closed their airspace after military strikes on Iran:

- The UAE said its airspace was temporarily and partially closed, and Dubai suspended all flights at both its
  airports (The National, 28 Feb 2026).
- Cirium counted **232 cancellations out of 3,422** scheduled flights to the region on the first day (same source).
- Etihad suspended all Abu Dhabi flights until 2pm on **3 March**, while a vendor outage took down its contact-centre
  lines (Gulf News, 2 Mar 2026).
- Reuters reported **tens of thousands of stranded travellers** (4 Mar 2026).
- UAE air traffic restrictions were only fully lifted on **3 May 2026** (Al Jazeera).

In such an event an airline must, within hours, answer five questions for every affected passenger: *Who is
affected? Who is most at risk? What do we rebook them on? What care do we owe them? How do we tell them?* Today the
answers are spread across operations control, the contact centre and airport teams, and are coordinated by hand,
while every channel is overloaded.

## 2. Problem statement

Manual disruption recovery at a hub is **slow**, **inconsistent** (care entitlements depend on who handles the case)
and **hard to audit** (decisions are not recorded with their reasons). Vulnerable passengers are not reliably handled
first, and passengers are often contacted late or more than once.

## 3. Business objectives

| ID | Objective | Measure |
|---|---|---|
| BO-1 | Produce a recovery plan for every affected booking quickly | Minutes from notice to a full plan |
| BO-2 | Handle the most vulnerable passengers first | Time until all high-priority bookings have a plan |
| BO-3 | Apply the care policy consistently and defensibly | Policy-compliance accuracy on a golden set |
| BO-4 | Keep humans accountable for passenger-facing decisions | 100% of contacts preceded by an approval |
| BO-5 | Keep the cost of AI low and predictable | AI calls and cost per recovered passenger |
| BO-6 | Make every decision explainable to an auditor | Share of decisions in the ledger with reason and clause |

## 4. Stakeholders

| Stakeholder | Interest |
|---|---|
| Duty manager (ops control) | Approves plans; needs speed, priorities and clear exceptions |
| Head of operations | Recovery time, cost, passenger outcomes |
| Customer care / contact centre | Fewer inbound calls; consistent messages |
| Airport services | Hotel, transport and assistance logistics |
| Compliance and legal | Policy adherence, audit trail, privacy |
| IT / enterprise architecture | Integration with reservation and hotel systems, security |
| Passengers | Fast, correct, understandable information in their language |

## 5. Scope

**In scope (prototype)**
- Detecting a closure from NOTAM / operations notices.
- Identifying affected flights and passengers, and ranking them by risk.
- Rebooking within policy, with AI only for exceptions.
- Hotel, meal, transport, assistance and goodwill entitlements, with policy clauses.
- Human approval by batch, with individual sign-off for escalations.
- Holding seats and rooms, and issuing vouchers, after approval.
- Passenger messages in English, Arabic and Hindi.
- Re-planning when a revised notice extends the closure.
- Decision ledger, structured logs, metrics, and a baseline comparison.

**Out of scope (prototype)**
- Live integration with a real reservation system, GDS or hotel platform (simulated via MCP servers).
- Sending real SMS or email (messages are generated and recorded).
- Payments, refunds processing, cash compensation, crew and aircraft recovery.
- Multi-hub events, authentication and role-based access.

## 6. Business requirements

| ID | Requirement | Priority |
|---|---|---|
| BR-01 | The system shall read operational notices and determine the affected airport and closure window in local time, ignoring irrelevant notices | Must |
| BR-02 | The system shall identify every booking on departures inside the closure window | Must |
| BR-03 | The system shall rank bookings using the care policy's priority order: unaccompanied minors, special assistance, long-haul connections, premium cabin, loyalty, others | Must |
| BR-04 | The system shall propose a rebooking for each booking that follows the policy (same cabin, earliest compliant flight, partner and alternative-airport rules, connection protection) | Must |
| BR-05 | The system shall keep a booking together unless no single flight has seats, and never separate minors or assisted passengers from their companions | Must |
| BR-06 | The system shall calculate hotel, meal, transport, lounge, assistance and goodwill entitlements, and cite the policy clause for each | Must |
| BR-07 | The system shall escalate to a human: no seat within 24h, medical passengers, split bookings or downgrades, care cost over AED 3,000, hotel unavailable, AI confidence below 0.6 | Must |
| BR-08 | The system shall not contact any passenger, or commit any seat, room or voucher, before a duty manager approves | Must |
| BR-09 | A duty manager shall be able to approve a batch, edit a booking's flight, escalate a batch, and approve escalated bookings individually | Must |
| BR-10 | The system shall message each approved booking in the passenger's language (EN, AR, HI), stating the new flight, every entitlement and how to decline | Must |
| BR-11 | When a revised notice changes the closure, the system shall re-plan affected bookings before further approvals | Must |
| BR-12 | Every decision shall be recorded with who decided (rules, AI or human), rationale, policy citations, confidence and cost | Must |
| BR-13 | Personal data (names, phone numbers, emails) shall not be sent to the AI model, and shall be redacted in logs | Must |
| BR-14 | The system shall continue working, possibly more slowly, if the AI service is unavailable | Should |
| BR-15 | The system shall report recovery metrics and compare them with a baseline approach | Should |
| BR-16 | Stakeholders shall be able to view a full recorded run without an API key | Should |

## 7. Success criteria (prototype acceptance)

| Criterion | Target | Result |
|---|---|---|
| Time to a full plan for about 3,400 bookings | Under 15 min | **5.4 min** (live, during a Flash outage) |
| Policy-compliance accuracy (30 golden cases) | 100% | **100%** |
| Contacts without prior approval | 0 | **0** (enforced in code, tested) |
| AI calls per run | Far below one per booking | **70** for 3,435 bookings |
| Decisions with a recorded reason | 100% | **100%** (about 17k ledger rows) |
| Personal data sent to the AI | None | **None** (asserted in tests) |

## 8. Assumptions and constraints

- Data is synthetic, and the airline and its care policy are fictional. The scenario date (2 Sep 2026) is simulated.
- The care policy (`data/policy/`) is the source of truth for entitlements and escalation.
- The AI provider is Google Gemini only. Free-tier rate limits apply.
- Costs are estimates from list prices (`config/pricing.yaml`).

## 9. Risks

| Risk | Mitigation |
|---|---|
| AI gives a wrong rebooking | AI used for exceptions only; every answer validated by code; low confidence escalates |
| AI service overloaded during a real crisis | Flash → Flash-Lite failover, then rules; proven during live runs |
| Policy and code drift apart | Golden-set eval and a drift test on clause IDs |
| Over-automation erodes accountability | Mandatory approval; escalated cases need individual sign-off |
| Privacy exposure | No personal data to the AI; redacted logs; synthetic data in the prototype |

## 10. Next steps

1. Connect the reservation, hotel and operations feeds behind the existing MCP servers.
2. Run in shadow mode beside duty managers on real disruptions.
3. Pilot one station with approval on, measured against today's process.
