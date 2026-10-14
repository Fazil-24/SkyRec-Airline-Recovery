"""Every MCP tool, called through a real stdio MCP client against a freshly seeded database."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_mcp_adapters.client import MultiServerMCPClient

from core.mcp_client import connections
from core.models import (
    ClosureNotice,
    Flight,
    FlightDetail,
    HotelOption,
    Itinerary,
    Passenger,
    RebookingOption,
)
from core.scenario import CLOSURE_END, CLOSURE_START, iso
from tests.conftest import ToolError, open_server

WINDOW = {"airport": "AUH", "start": iso(CLOSURE_START), "end": iso(CLOSURE_END)}


async def test_ops_data_tools(seeded_db: Path) -> None:
    async with open_server("ops_data", seeded_db) as s:
        tools = {t.name for t in (await s.session.list_tools()).tools}
        assert tools == {"get_closure_notices", "list_flights", "get_flight"}

        notices = [ClosureNotice(**n) for n in await s.call("get_closure_notices")]
        assert [n.notice_id for n in notices] == ["A2240/26", "A2231/26"]  # unpublished revision is hidden

        flights = [Flight(**f) for f in await s.call("list_flights", **WINDOW)]
        assert len(flights) == 40 and all(f.carrier == "FA" for f in flights)
        assert all(CLOSURE_START <= f.dep < CLOSURE_END for f in flights)

        # Window given in UTC must give the same answer (NOTAMs are in UTC).
        utc = await s.call("list_flights", airport="AUH", start="2026-09-02T02:00:00Z", end="2026-09-02T10:00:00Z")
        assert len(utc) == 40

        detail = FlightDetail(**await s.call("get_flight", flight_no=flights[0].flight_no))
        assert detail.passenger_count > 50 and detail.pnr_count <= detail.passenger_count

        with pytest.raises(ToolError, match="Unknown flight"):
            await s.call("get_flight", flight_no="FA000/02SEP")


async def test_bookings_read_tools(seeded_db: Path) -> None:
    async with open_server("ops_data", seeded_db) as ops:
        flight = Flight(**(await ops.call("list_flights", **WINDOW))[0])

    async with open_server("bookings", seeded_db) as s:
        pax = [Passenger(**p) for p in await s.call("list_passengers", flight_no=flight.flight_no)]
        assert pax and all(p.party_size >= 1 for p in pax)

        pnr = pax[0].pnr
        itin = Itinerary(**await s.call("get_itinerary", pnr=pnr))
        assert itin.disrupted_flight_no == flight.flight_no
        assert len(itin.passengers) == pax[0].party_size

        opts = [
            RebookingOption(**o)
            for o in await s.call(
                "find_rebooking_options",
                pnr=pnr,
                earliest=iso(CLOSURE_END),
                latest="2026-09-03T14:00:00+04:00",
            )
        ]
        assert opts, "every destination should have some option within 24h"
        assert all(o.destination == flight.destination and o.dep >= CLOSURE_END for o in opts)
        assert all(o.flight_no != flight.flight_no for o in opts)
        assert [o.dep for o in opts] == sorted(o.dep for o in opts)


async def test_bookings_onward_connection_flag(seeded_db: Path) -> None:
    async with open_server("ops_data", seeded_db) as ops:
        flights = [Flight(**f) for f in await ops.call("list_flights", **WINDOW)]
    async with open_server("bookings", seeded_db) as s:
        for f in flights:
            pax = [Passenger(**p) for p in await s.call("list_passengers", flight_no=f.flight_no)]
            connecting = next((p for p in pax if p.onward_dep), None)
            if connecting:
                break
        assert connecting is not None
        opts = [
            RebookingOption(**o)
            for o in await s.call(
                "find_rebooking_options",
                pnr=connecting.pnr,
                earliest=iso(CLOSURE_END),
                latest="2026-09-03T14:00:00+04:00",
            )
        ]
        assert all(o.protects_onward is not None for o in opts)


async def test_hold_seat_is_idempotent(fresh_db: Path) -> None:
    async with open_server("ops_data", fresh_db) as ops:
        flight = Flight(**(await ops.call("list_flights", **WINDOW))[0])
    async with open_server("bookings", fresh_db) as s:
        pnr = (await s.call("list_passengers", flight_no=flight.flight_no))[0]["pnr"]
        opts = [
            RebookingOption(**o)
            for o in await s.call(
                "find_rebooking_options",
                pnr=pnr,
                earliest=iso(CLOSURE_END),
                latest="2026-09-03T14:00:00+04:00",
            )
        ]
        a, b = [o for o in opts if o.fits_party_same_cabin][:2]
        col = f"avail_{a.booked_cabin.lower()}"

        first = await s.call("hold_seat", pnr=pnr, flight_no=a.flight_no)
        again = await s.call("hold_seat", pnr=pnr, flight_no=a.flight_no)
        assert first["status"] == "held" and again["status"] == "already_held"
        assert first["hold_id"] == again["hold_id"]

        async with open_server("ops_data", fresh_db) as ops:
            after = await ops.call("get_flight", flight_no=a.flight_no)
        assert after[col] == getattr(a, col) - first["seats"]  # decremented once, not twice

        moved = await s.call("hold_seat", pnr=pnr, flight_no=b.flight_no)
        assert moved["status"] == "replaced"
        async with open_server("ops_data", fresh_db) as ops:
            restored = await ops.call("get_flight", flight_no=a.flight_no)
        assert restored[col] == getattr(a, col)  # old hold released


async def test_hotels_tools_and_idempotency(fresh_db: Path) -> None:
    async with open_server("ops_data", fresh_db) as ops:
        flight = Flight(**(await ops.call("list_flights", **WINDOW))[0])
    async with open_server("bookings", fresh_db) as b:
        pnr = (await b.call("list_passengers", flight_no=flight.flight_no))[0]["pnr"]

    async with open_server("hotels", fresh_db) as s:
        hotels = [HotelOption(**h) for h in await s.call("find_rooms", airport="AUH", nights=1, count=2)]
        assert len(hotels) == 5 and sum(h.airside for h in hotels) == 1
        assert [h.distance_km for h in hotels] == sorted(h.distance_km for h in hotels)

        h = hotels[1]
        first = await s.call("hold_rooms", pnr=pnr, hotel_id=h.hotel_id, nights=1)
        again = await s.call("hold_rooms", pnr=pnr, hotel_id=h.hotel_id, nights=1)
        assert first["hold_id"] == again["hold_id"] and again["status"] == "already_held"
        left = next(
            x for x in await s.call("find_rooms", airport="AUH", nights=1, count=1) if x["hotel_id"] == h.hotel_id
        )
        assert left["rooms_available"] == h.rooms_available - first["rooms"]

        v1 = await s.call("issue_meal_voucher", pnr=pnr, amount_aed=120)
        v2 = await s.call("issue_meal_voucher", pnr=pnr, amount_aed=120)
        assert v1["voucher_id"] == v2["voucher_id"] and v2["status"] == "already_issued"
        with pytest.raises(ToolError, match="already issued"):
            await s.call("issue_meal_voucher", pnr=pnr, amount_aed=200)


async def test_langchain_adapter_loads_all_tools(seeded_db: Path) -> None:
    """The path agents use: MultiServerMCPClient -> LangChain tools."""
    client = MultiServerMCPClient(connections(seeded_db))
    tools = {t.name: t for t in await client.get_tools()}
    assert set(tools) == {
        "get_closure_notices",
        "list_flights",
        "get_flight",
        "list_passengers",
        "get_itinerary",
        "find_rebooking_options",
        "hold_seat",
        "find_rooms",
        "hold_rooms",
        "issue_meal_voucher",
    }
    out = await tools["get_flight"].ainvoke({"flight_no": "FA901/02SEP"})
    assert "FA901/02SEP" in str(out)
