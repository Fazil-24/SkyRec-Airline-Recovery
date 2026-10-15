# SkyRec demo video script (about 7 minutes)

**Setup before recording:**
- Run `make app`, keep Replay mode on, and use a fresh browser tab.
- Have the Passenger view ready to search **2P5FFR**.
- Speak slowly; the timings below assume a calm pace.

**Tone:** an FDE talking to an airline ops director. Explain the problem first, then what the system does, then why
it is built that way. Every technical point should end in a business reason.

---

## 1. The problem (0:00 – 0:45)

**Screen:** App open on the Ops board, before triggering. Or a title slide: "SkyRec: disruption recovery copilot".

**Say:**
> When a hub's airspace closes at short notice, as the Gulf saw this year, an airline has a few hours to answer five
> questions: who is affected, who is most at risk, what do we rebook them on, what care do we owe them, and how do we
> tell each one.
>
> Today that work is split across ops control, the contact centre and the airport teams, mostly by hand.
>
> I built SkyRec as a week-one prototype for a fictional airline, Falcon Air, at Abu Dhabi. It does the recovery
> work with a team of AI agents, and it **stops for a human duty manager before any passenger is contacted**.

---

## 2. Trigger the closure (0:45 – 2:00)

**Screen:** Click **Trigger closure**. Let the agent progress table fill in.

**Say:**
> This is a replay of a real run against Google Gemini. A NOTAM, the official airspace notice, has just come in.
>
> **Sensing** reads the raw notice. It ignores an unrelated Dubai runway notice, and converts the closure from UTC to
> local time: 6am to 2pm. Getting that conversion wrong is a classic disruption error.
>
> **Impact** finds 40 departures, 5,860 passengers and 3,435 bookings. It ranks every booking with plain, auditable
> rules: unaccompanied minors first, then special assistance, then long-haul connections, premium, loyalty.

**Point at a supervisor row.**
> On top sits a **supervisor agent**. Here it noticed 711 transit bookings who can't legally leave the airport, and
> told the rebooking agent to prefer same-day flights for them. That's the judgement a good duty manager would apply.
>
> **Rebooking** shows the core design choice. About 95% of bookings are rebooked by deterministic rules. Gemini only
> handles the hard exceptions, like no seat within 24 hours or a family that would be split, and every answer it gives
> is checked by code.
>
> **Care** then works out hotels, meals and transport, and every line cites the exact policy clause.

**When "Plans are ready" appears:**
> Four and a half thousand decisions in about five minutes. Nothing has been booked and nobody has been messaged yet.

---

## 3. Human approval (2:00 – 3:00)

**Screen:** Open **Approval queue**. Point at the supervisor briefing, then the batch table.

**Say:**
> The run is now paused, waiting for a person. The supervisor writes a briefing: what to approve first, and what
> needs personal attention.
>
> Plans arrive in batches, most vulnerable passengers first. A duty manager can approve a batch in one click, edit a
> single booking, or escalate it.
>
> One rule matters here: **approving a batch never approves the escalated cases inside it**. Medical passengers, or
> anyone without a seat within 24 hours, need an individual sign-off. That's written into the policy, and the code
> enforces it.

**Click Approve all batches.**
> Only after this click does the system hold seats, book hotel rooms, issue meal vouchers and message passengers, in
> English, Arabic or Hindi.

---

## 4. The plan changes mid-recovery (3:00 – 3:45)

**Screen:** Back to the Ops board. Let the replay continue to the second sensing step.

**Say:**
> In a real disruption the first notice is rarely the last. Here the closure is extended to 4pm, after passengers
> were already contacted.
>
> The supervisor is **not allowed to ignore a new notice**; that's a rule in code, not a prompt. It re-reads it, finds
> the plans that now fall inside the closure, re-plans only those, and sends them back for approval.
>
> Passengers get one updated message, never a duplicate, and meal vouchers are topped up rather than reissued.

---

## 5. Why did it do that? (3:45 – 5:00)

**Screen:** **Passenger view**. Search **2P5FFR**.

**Say:**
> The question I always expect from a client is: *why did the system do that?* Here is one passenger.
>
> A wheelchair user booked in Business. There was no Business seat, so Gemini found an Economy seat that keeps the
> assistance arrangements. Policy says a downgrade needs human consent, so it was **escalated, not auto-approved**.
>
> Below that: the hotel, transfers and lounge, each with the policy clause text pulled from the policy document. And
> the full decision trail: which agent decided, whether it was rules, the AI or a human, its confidence, its cost, and
> the business reason.

**Screen:** **Decision ledger + trace**. Filter *Decided by → LLM*.
> Every decision in the run is in this ledger, about 17,000 rows, and you can export it for an auditor. It also shows
> exactly how many AI calls each agent made and what they cost.

---

## 6. The value (5:00 – 6:15)

**Screen:** **Value** tab.

**Say:**
> I compared SkyRec with a simple baseline: one AI assistant handling bookings one at a time, the way most first
> attempts are built. The baseline is a labelled simulation from real calls.
>
> - **Time to a full plan:** about 5 minutes against an hour.
> - **AI calls:** 70 against more than 3,400, for about half the cost, roughly 70 cents for 5,800 passengers.
>
> The number I care most about is this one. The baseline escalated **zero** cases to a human. SkyRec escalated **544**,
> each with the policy clause that requires it. The baseline isn't safer; it silently decides things a person should
> decide.
>
> And on policy compliance, I wrote 30 test cases by hand from the policy. The care rules match all 30.

---

## 7. How it's built, and why (6:15 – 7:00)

**Screen:** The README architecture diagram, or stay on the app.

**Say:**
> Three design choices make this deployable, not just a demo:
>
> 1. **Rules for anything countable, AI for language and judgement.** Results are reproducible, cost scales with the
>    hard cases rather than with passenger numbers, and every decision is defensible to a regulator.
> 2. **Agents never touch the database.** They go through MCP servers: bookings, hotels and operations data. In week
>    two at a real airline, I'd swap those connectors for the airline's real systems, and the agents wouldn't change.
> 3. **It keeps working when the AI doesn't.** During my live runs, Gemini's main model was overloaded. The system
>    switched to the lighter model automatically, and every agent can fall back to rules.
>
> Next steps at a real customer would be connecting the reservation system, a pilot with one duty-manager team, and
> measuring time-to-rebook against today's process.
>
> Thanks for watching.

---

### Quick reference: numbers on screen

| Fact | Value |
|---|---|
| Closure | 02 Sep, 06:00–14:00 GST, later extended to 16:00 |
| Affected | 40 flights · 3,435 bookings · 5,860 passengers |
| Transit bookings that can't leave the airport | 711 |
| Time to a full plan | 5.4 min (baseline 61.8 min, simulated) |
| AI calls / cost | 70 / $0.70 (baseline 3,435 / $1.31) |
| Escalated to a human, with clause | 544 (baseline 0) |
| Policy compliance (30 golden cases) | 100% |
| Policy clause retrieval recall | 0.99 |

### Recording tips
- Do one practice run of the replay first so you know where the pauses fall.
- If you run long, cut section 4 (re-plan) to two sentences; sections 3, 5 and 6 carry the message.
- Don't read the numbers off the slide; point at them on screen and say what they mean.
