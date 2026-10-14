"""Small builders for unit tests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from core.models import Passenger, Plan, PriorityAssessment, RebookingOption
from core.scenario import SCENARIO_DAY

DEP = SCENARIO_DAY.replace(hour=9)


def pax(i: int = 1, pnr: str = "ABC123", **kw: Any) -> Passenger:
    base = dict(
        pax_id=f"P{i:06d}",
        pnr=pnr,
        first_name="Test",
        last_name="Person",
        phone="+44 000 000 000",
        email="t@example.com",
        language="en",
        cabin="Y",
        loyalty_tier="none",
        age=35,
        unaccompanied_minor=False,
        assistance="none",
        is_transfer=False,
        uae_entry_eligible=True,
        home_base_auh=False,
        party_size=1,
    )
    return Passenger(**{**base, **kw})


def plan(party: list[Passenger], tier: int = 6, **kw: Any) -> Plan:
    base = dict(
        pnr=party[0].pnr,
        original_flight="FA101/02SEP",
        original_dep=DEP,
        destination="LHR",
        party_size=len(party),
        cabin=party[0].cabin,
        language="en",
        priority=PriorityAssessment(tier=tier, score=100, reasons=[]),
    )
    return Plan(**{**base, **kw})


def option(
    flight_no: str,
    hours_after: float,
    carrier: str = "FA",
    origin: str = "AUH",
    y: int = 50,
    j: int = 5,
    f: int = 0,
    protects: bool | None = None,
) -> RebookingOption:
    dep = DEP + timedelta(hours=hours_after)
    return RebookingOption(
        flight_no=flight_no,
        carrier=carrier,
        carrier_name=carrier,
        origin=origin,
        destination="LHR",
        dep=dep,
        arr=dep + timedelta(hours=8),
        booked_cabin="Y",
        avail_f=f,
        avail_j=j,
        avail_y=y,
        fits_party_same_cabin=True,
        alternative_airport=origin != "AUH",
        protects_onward=protects,
        delay_hours=hours_after,
    )
