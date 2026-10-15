"""Pydantic v2 models. Domain records returned by the MCP servers (agent I/O models are added in Phase 3)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Cabin = Literal["F", "J", "Y"]
Haul = Literal["short", "medium", "long"]
Language = Literal["en", "ar", "hi"]
LoyaltyTier = Literal["none", "silver", "gold", "platinum"]
Assistance = Literal["none", "WCHR", "MEDA", "BLND", "DEAF"]


# --- ops_data -----------------------------------------------------------------------------------------


class ClosureNotice(BaseModel):
    notice_id: str
    received_at: datetime
    source: str
    text: str


class Flight(BaseModel):
    flight_no: str
    carrier: str
    carrier_name: str
    origin: str
    destination: str
    dep: datetime
    arr: datetime
    aircraft: str
    haul: Haul
    capacity: int
    avail_f: int
    avail_j: int
    avail_y: int


class FlightDetail(Flight):
    pnr_count: int
    passenger_count: int


# --- bookings -----------------------------------------------------------------------------------------


class Passenger(BaseModel):
    pax_id: str
    pnr: str
    first_name: str
    last_name: str
    phone: str
    email: str
    language: Language
    cabin: Cabin
    loyalty_tier: LoyaltyTier
    age: int
    unaccompanied_minor: bool
    assistance: Assistance
    is_transfer: bool = Field(description="Connecting at AUH from an inbound flight")
    uae_entry_eligible: bool = Field(description="May leave the airport (visa) — else airside hotel only")
    home_base_auh: bool = Field(description="Lives near AUH, so no hotel is needed")
    party_size: int
    onward_haul: Haul | None = Field(default=None, description="Haul of the onward flight after destination")
    onward_dep: datetime | None = None


class Segment(BaseModel):
    seq: int
    flight_no: str
    carrier: str
    origin: str
    destination: str
    dep: datetime
    arr: datetime
    cabin: Cabin
    status: Literal["flown", "scheduled"]


class Itinerary(BaseModel):
    pnr: str
    passengers: list[Passenger]
    segments: list[Segment]
    disrupted_flight_no: str


class RebookingOption(BaseModel):
    flight_no: str
    carrier: str
    carrier_name: str
    origin: str
    destination: str
    dep: datetime
    arr: datetime
    booked_cabin: Cabin
    avail_f: int
    avail_j: int
    avail_y: int
    fits_party_same_cabin: bool
    alternative_airport: bool
    protects_onward: bool | None = Field(description="None when the PNR has no onward connection")
    delay_hours: float = Field(description="Hours after the original departure")


class SeatHold(BaseModel):
    hold_id: str
    pnr: str
    flight_no: str
    cabin: Cabin
    seats: int
    status: Literal["held", "already_held", "replaced"]


# --- hotels -------------------------------------------------------------------------------------------


class HotelOption(BaseModel):
    hotel_id: str
    name: str
    airport: str
    airside: bool
    stars: int
    distance_km: float
    rate_aed: int
    rooms_available: int
    can_fit: bool
    estimated_total_aed: int


class RoomHold(BaseModel):
    hold_id: str
    pnr: str
    hotel_id: str
    nights: int
    rooms: int
    total_aed: int
    status: Literal["held", "already_held", "replaced"]


class MealVoucher(BaseModel):
    voucher_id: str
    pnr: str
    amount_aed: int = Field(description="Total meal entitlement now covered for the PNR")
    topped_up_aed: int = 0
    status: Literal["issued", "already_issued", "topped_up"]


# === Agent I/O ===========================================================================================

DecidedBy = Literal["rules", "llm", "human"]
Step = Literal["sensing", "impact", "rebooking", "care", "approval", "fulfil", "comms", "end"]


class Decision(BaseModel):
    """One row of the decision ledger: who decided what, why, under which policy, at what cost."""

    decision_id: str
    run_id: str
    agent: str
    subject: str = Field(description="flight number, PNR or batch id")
    decision: str
    inputs_summary: str = ""
    rationale: str = ""
    policy_citations: list[str] = []
    alternatives_considered: list[str] = []
    confidence: float = 1.0
    decided_by: DecidedBy = "rules"
    business_value: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    created_at: datetime | None = None


class DisruptionEvent(BaseModel):
    notice_id: str = Field(description="ID of the notice this event is based on")
    airport: str = Field(description="IATA code of the affected airport, e.g. AUH")
    start: datetime = Field(description="Closure start, ISO-8601 with offset")
    end: datetime = Field(description="Closure end, ISO-8601 with offset")
    cause: str = Field(description="Short neutral description of the cause")
    confidence: float = Field(ge=0, le=1)
    supersedes: str | None = Field(default=None, description="Notice ID this one revises, if any")
    notes: str = Field(default="", description="Ambiguities a duty manager should know about")


class SupervisorDecision(BaseModel):
    next_step: Step
    reason: str = Field(description="One or two sentences, written for the duty manager")
    instructions: str = Field(default="", description="Optional guidance passed to the next agent")
    briefing: str = Field(default="", description="Optional note shown to the duty manager in the approval queue")
    confidence: float = Field(ge=0, le=1, default=0.8)


class ImpactSummary(BaseModel):
    summary: list[str] = Field(description="Exactly three short lines for the duty manager", min_length=3, max_length=3)


class PriorityAssessment(BaseModel):
    tier: int = Field(ge=1, le=6, description="FA-CARE-2.1 priority group")
    score: float
    reasons: list[str]


class Assignment(BaseModel):
    flight_no: str
    cabin: Cabin
    pax_ids: list[str]
    origin: str = Field(default="AUH", description="Departure airport; filled by code from the flight record")


class Entitlement(BaseModel):
    kind: Literal["hotel", "meal", "transport", "lounge", "assistance", "miles", "escort"]
    description: str
    amount_aed: int = 0
    hotel_id: str | None = None
    nights: int = 0
    clause: str


class Plan(BaseModel):
    """Recovery plan for one booking (PNR)."""

    pnr: str
    original_flight: str
    original_dep: datetime
    destination: str
    party_size: int
    cabin: Cabin
    language: Language
    priority: PriorityAssessment
    assignments: list[Assignment] = []
    new_dep: datetime | None = None
    entitlements: list[Entitlement] = []
    care_cost_aed: int = 0
    escalations: list[str] = Field(default=[], description="Clause IDs that require a human decision")
    decided_by: DecidedBy = "rules"
    rationale: str = ""
    status: Literal["draft", "approved", "escalated", "fulfilled", "notified", "failed"] = "draft"
    batch_id: str | None = None
    hold_refs: list[str] = []
    version: int = 1

    @property
    def needs_human(self) -> bool:
        return bool(self.escalations)


class ExceptionChoice(BaseModel):
    pnr: str
    action: Literal["rebook", "split", "escalate"]
    assignments: list[Assignment] = Field(default=[], description="Empty when action is escalate")
    rationale: str
    alternatives_considered: list[str] = []
    confidence: float = Field(ge=0, le=1)


class ExceptionBatchResult(BaseModel):
    choices: list[ExceptionChoice]


class ApprovalBatch(BaseModel):
    batch_id: str
    title: str
    tier: int
    pnrs: list[str]
    escalated_pnrs: list[str] = []
    status: Literal["pending", "approved", "escalated", "partial"] = "pending"


class PlanEdit(BaseModel):
    pnr: str
    flight_no: str
    cabin: Cabin | None = None
    note: str = ""


class BatchDecision(BaseModel):
    batch_id: str
    action: Literal["approve", "escalate"]
    edits: list[PlanEdit] = []
    approve_escalated: list[str] = Field(default=[], description="Escalated PNRs the human explicitly approves")
    approver: str = "duty_manager"
    note: str = ""


class MessageTemplate(BaseModel):
    subject: str
    body: str = Field(description="Message body using {placeholders} only from the allowed list")


class OutboundMessage(BaseModel):
    pnr: str
    language: Language
    segment: str
    channel: Literal["sms_email"] = "sms_email"
    subject: str
    body: str
