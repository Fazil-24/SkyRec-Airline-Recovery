"""Deterministic passenger priority (FA-CARE-2.1 / 2.2 / 2.3). Pure functions: same input, same ranking."""

from __future__ import annotations

from datetime import datetime

from core.models import Haul, Passenger, PriorityAssessment

TIER_NAMES = {
    1: "Unaccompanied minors",
    2: "Special assistance",
    3: "Long-haul connections",
    4: "Premium cabin",
    5: "Platinum / Gold",
    6: "All other passengers",
}


def assess(party: list[Passenger], flight_haul: Haul) -> PriorityAssessment:
    """Priority of a whole booking = its highest-priority passenger (FA-CARE-2.3), plus secondary points for ordering."""
    reasons: list[str] = []
    tiers = [6]
    score = 0.0

    if any(p.unaccompanied_minor for p in party):
        tiers.append(1)
        reasons.append("Unaccompanied minor (FA-CARE-2.1, 7.1)")
    assisted = [p.assistance for p in party if p.assistance != "none"]
    if assisted:
        tiers.append(2)
        reasons.append(f"Special assistance: {', '.join(sorted(set(assisted)))} (FA-CARE-2.1)")
        score += 30 if "MEDA" in assisted else 15
    lead = party[0]
    long_connection = (lead.is_transfer and flight_haul == "long") or lead.onward_haul == "long"
    if long_connection:
        tiers.append(3)
        reasons.append("Long-haul connection broken (FA-CARE-2.1)")
    elif lead.onward_haul:
        score += 10
        reasons.append(f"Onward {lead.onward_haul}-haul connection at risk")
    if lead.cabin in ("F", "J"):
        tiers.append(4)
        reasons.append(f"{'First' if lead.cabin == 'F' else 'Business'} cabin (FA-CARE-2.1)")
    top_tier = max((p.loyalty_tier for p in party), key=["none", "silver", "gold", "platinum"].index)
    if top_tier in ("gold", "platinum"):
        tiers.append(5)
        reasons.append(f"{top_tier.title()} member (FA-CARE-2.1)")
        score += 8 if top_tier == "platinum" else 4
    if any(p.age < 2 for p in party):
        score += 12
        reasons.append("Travelling with an infant (FA-CARE-1.3)")
    if lead.is_transfer and not lead.uae_entry_eligible:
        score += 6
        reasons.append("In transit without UAE entry: airside-only options")

    tier = min(tiers)
    if not reasons:
        reasons.append("No priority factors (FA-CARE-2.1 group 6)")
    return PriorityAssessment(tier=tier, score=round((7 - tier) * 100 + score, 1), reasons=reasons)


def sort_key(tier: int, score: float, original_dep: datetime, pnr: str) -> tuple:
    """Tier first, then earliest original departure (FA-CARE-2.2), then score, then PNR for a stable order."""
    return (tier, original_dep, -score, pnr)
