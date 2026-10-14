"""Deterministic rules: priority scoring, rebooking picks, care entitlements, and the supervisor guard."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

from agents.care import entitlements
from agents.rebooking import Capacity, rules_choose, validate
from agents.state import legal_steps
from core.models import Assignment, DisruptionEvent, ExceptionChoice, HotelOption
from core.scenario import CLOSURE_END, CLOSURE_START
from core.scoring import assess
from tests.factories import DEP, option, pax, plan

# --- priority (FA-CARE-2.1) -------------------------------------------------------------------------------


def test_priority_tiers() -> None:
    assert assess([pax(unaccompanied_minor=True, age=9)], "short").tier == 1
    assert assess([pax(assistance="WCHR")], "short").tier == 2
    assert assess([pax(is_transfer=True)], "long").tier == 3
    assert assess([pax(onward_haul="long")], "short").tier == 3
    assert assess([pax(cabin="J")], "short").tier == 4
    assert assess([pax(loyalty_tier="gold")], "short").tier == 5
    assert assess([pax()], "short").tier == 6


def test_booking_takes_priority_of_its_highest_member() -> None:  # FA-CARE-2.3
    family = [pax(1), pax(2, assistance="MEDA"), pax(3, age=1)]
    a = assess(family, "short")
    assert a.tier == 2 and any("MEDA" in r for r in a.reasons) and any("infant" in r for r in a.reasons)


def test_scoring_is_deterministic() -> None:
    party = [pax(cabin="J", loyalty_tier="platinum", onward_haul="medium")]
    assert assess(party, "medium") == assess(party, "medium")


# --- rebooking rules (FA-CARE-3.x) --------------------------------------------------------------------------


def _cap(*opts):
    cap = Capacity()
    for o in opts:
        cap.see(o)
    return cap


def test_prefers_earliest_falcon_air() -> None:
    p = [pax()]
    opts = [option("FA2", 10), option("FA1", 6), option("SA1", 5, carrier="SA")]
    r = rules_choose(plan(p), p, opts, _cap(*opts))
    assert r["assignment"].flight_no == "FA1" and r["code"] is None  # partner only 1h earlier: FA wins


def test_partner_when_three_hours_earlier() -> None:  # FA-CARE-3.2
    p = [pax()]
    opts = [option("FA1", 12), option("SA1", 5, carrier="SA")]
    r = rules_choose(plan(p), p, opts, _cap(*opts))
    assert r["assignment"].flight_no == "SA1" and "FA-CARE-3.2" in r["cites"]


def test_transit_without_entry_never_via_dxb() -> None:  # FA-CARE-3.3
    p = [pax(is_transfer=True, uae_entry_eligible=False)]
    opts = [option("SA1", 5, carrier="SA", origin="DXB"), option("FA1", 9)]
    assert rules_choose(plan(p), p, opts, _cap(*opts))["assignment"].flight_no == "FA1"


def test_unaccompanied_minor_falcon_air_only() -> None:  # FA-CARE-7.1
    p = [pax(unaccompanied_minor=True, age=10)]
    opts = [option("SA1", 2, carrier="SA")]
    assert rules_choose(plan(p, tier=1), p, opts, _cap(*opts))["assignment"] is None


def test_upgrade_only_for_priority_tiers() -> None:  # FA-CARE-3.5
    p = [pax()]
    opts = [option("FA1", 6, y=0, j=4)]
    assert rules_choose(plan(p, tier=6), p, opts, _cap(*opts))["assignment"] is None
    r = rules_choose(plan(p, tier=3), p, opts, _cap(*opts))
    assert r["assignment"].cabin == "J" and "FA-CARE-3.5" in r["cites"]


def test_family_that_does_not_fit_is_a_split_exception() -> None:
    p = [pax(i) for i in range(1, 5)]
    opts = [option("FA1", 6, y=2), option("FA2", 8, y=2)]
    r = rules_choose(plan(p), p, opts, _cap(*opts))
    assert r["assignment"] is None and r["code"] == "party_split"


def test_validate_rejects_overbooking_and_unknown_flights() -> None:
    p = [pax(1), pax(2)]
    opts = [option("FA1", 6, y=1)]
    cap = _cap(*opts)
    bad = ExceptionChoice(
        pnr="ABC123",
        action="rebook",
        rationale="",
        confidence=0.9,
        assignments=[Assignment(flight_no="FA1", cabin="Y", pax_ids=["P000001", "P000002"])],
    )
    assert any("seats" in x for x in validate(bad, plan(p), p, cap))
    ghost = bad.model_copy(
        update={"assignments": [Assignment(flight_no="ZZ9", cabin="Y", pax_ids=["P000001", "P000002"])]}
    )
    assert any("unknown flight" in x for x in validate(ghost, plan(p), p, cap))


# --- care entitlements (FA-CARE-4/5/6) -------------------------------------------------------------------

HOTELS = [
    HotelOption(
        hotel_id="H01",
        name="Airside",
        airport="AUH",
        airside=True,
        stars=4,
        distance_km=0,
        rate_aed=500,
        rooms_available=1,
        can_fit=True,
        estimated_total_aed=0,
    ),
    HotelOption(
        hotel_id="H02",
        name="Lodge",
        airport="AUH",
        airside=False,
        stars=3,
        distance_km=4,
        rate_aed=300,
        rooms_available=50,
        can_fit=True,
        estimated_total_aed=0,
    ),
    HotelOption(
        hotel_id="H03",
        name="Bay",
        airport="AUH",
        airside=False,
        stars=5,
        distance_km=28,
        rate_aed=800,
        rooms_available=50,
        can_fit=True,
        estimated_total_aed=0,
    ),
]


def _care(party, hours, rooms=None, **plan_kw):
    pl = plan(party, **plan_kw).model_copy(
        update={
            "new_dep": DEP + timedelta(hours=hours),
            "assignments": [Assignment(flight_no="FA9", cabin=party[0].cabin, pax_ids=[x.pax_id for x in party])],
        }
    )
    left = Counter(rooms or {h.hotel_id: h.rooms_available for h in HOTELS})
    return entitlements(pl, party, HOTELS, left)


def clauses(ents):
    return {e.clause for e in ents}


def test_meal_thresholds() -> None:
    assert clauses(_care([pax()], 1)[0]) == set()
    assert clauses(_care([pax()], 3)[0]) == {"FA-CARE-5.1"}
    assert clauses(_care([pax()], 7)[0]) == {"FA-CARE-5.2"}


def test_overnight_gets_hotel_transfers_and_meals() -> None:
    ents, esc, _ = _care([pax(1), pax(2), pax(3)], 24)
    hotel = next(e for e in ents if e.kind == "hotel")
    assert hotel.hotel_id == "H02" and "2 room" in hotel.description and hotel.nights == 1
    assert {"FA-CARE-4.1", "FA-CARE-6.1", "FA-CARE-5.3"} <= clauses(ents) and esc == []


def test_resident_goes_home_by_taxi() -> None:  # FA-CARE-4.2 / 6.3
    ents, _, _ = _care([pax(home_base_auh=True)], 24)
    assert "FA-CARE-6.3" in clauses(ents) and not any(e.kind == "hotel" for e in ents)


def test_premium_gets_five_star() -> None:  # FA-CARE-4.5
    ents, _, _ = _care([pax(cabin="J")], 24)
    assert next(e for e in ents if e.kind == "hotel").hotel_id == "H03" and "FA-CARE-5.4" in clauses(ents)


def test_transit_without_entry_airside_and_shortage_escalates() -> None:  # FA-CARE-4.3 / 9.5
    t = [pax(is_transfer=True, uae_entry_eligible=False)]
    assert next(e for e in _care(t, 24)[0] if e.kind == "hotel").hotel_id == "H01"
    ents, esc, shortage = _care(t, 24, rooms={"H01": 0, "H02": 50, "H03": 50})
    assert esc == ["FA-CARE-9.5"] and shortage and not any(e.kind == "hotel" for e in ents)


def test_high_cost_escalates() -> None:  # FA-CARE-9.4
    _, esc, _ = _care([pax(i, cabin="J") for i in range(1, 5)], 60)
    assert "FA-CARE-9.4" in esc


# --- supervisor guard (D-011) ------------------------------------------------------------------------------

EVENT = DisruptionEvent(notice_id="N1", airport="AUH", start=CLOSURE_START, end=CLOSURE_END, cause="x", confidence=0.9)


def test_guard_starts_with_sensing_and_caps_turns() -> None:
    assert legal_steps({})[0] == ["sensing"]
    assert legal_steps({"event": EVENT, "supervisor_turns": 999})[0] == ["end"]


def test_guard_never_allows_fulfil_or_comms_before_approval() -> None:
    for last in ("sensing", "impact", "rebooking", "care"):
        legal, _, _ = legal_steps({"event": EVENT, "last_step": last})
        assert not {"fulfil", "comms"} & set(legal)


def test_guard_after_approval_fulfils_only_approved_work() -> None:
    p = [pax()]
    approved = plan(p).model_copy(update={"status": "approved"})
    assert legal_steps({"event": EVENT, "last_step": "approval", "plans": {"ABC123": approved}})[0] == ["fulfil"]
    assert legal_steps({"event": EVENT, "last_step": "fulfil", "plans": {}})[0] == ["comms"]


def test_guard_offers_resensing_on_low_confidence_and_new_notices() -> None:
    low = EVENT.model_copy(update={"confidence": 0.4})
    legal, default, review = legal_steps({"event": low, "last_step": "sensing", "sensing_attempts": 1})
    assert legal == ["sensing", "impact"] and default == "sensing" and review
    for last in ("comms", "approval", "care"):  # a new NOTAM can never be skipped
        legal, _, review = legal_steps({"event": EVENT, "last_step": last, "unseen_notices": ["N2"]})
        assert legal == ["sensing"] and review


def test_guard_rework_is_optional_and_bounded() -> None:
    s = {"event": EVENT, "last_step": "care", "rework": ["ABC123"]}
    assert legal_steps(s)[0] == ["rebooking", "approval"]
    assert legal_steps({**s, "rework_rounds": 1})[0] == ["approval"]
