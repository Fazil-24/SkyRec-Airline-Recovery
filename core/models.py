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
    amount_aed: int
    status: Literal["issued", "already_issued"]
