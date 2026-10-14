"""bookings MCP server (stdio): passengers, itineraries, rebooking options and seat holds."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from mcp.server.fastmcp import FastMCP

from core.models import Cabin, Itinerary, Passenger, RebookingOption, SeatHold, Segment
from core.scenario import ALT_AIRPORT, HUB, iso, to_gst
from mcp_servers.db import connect, now_iso, party, stable_id

mcp = FastMCP(
    "bookings",
    log_level="WARNING",
    instructions="Falcon Air reservations. hold_seat is a write action: call only after approval.",
)

MIN_CONNECT = timedelta(minutes=90)  # FA-CARE-3.6


def _segments(con: sqlite3.Connection, pnr: str) -> tuple[list[Segment], Segment]:
    segs = [Segment(**dict(r)) for r in con.execute("SELECT * FROM segments WHERE pnr = ? ORDER BY seq", (pnr,))]
    disrupted = next((s for s in segs if s.origin == HUB and s.carrier == "FA" and s.status == "scheduled"), None)
    if disrupted is None:
        raise ValueError(f"PNR {pnr} has no Falcon Air departure from {HUB}")
    return segs, disrupted


def _passengers(rows: list[sqlite3.Row], segs: list[Segment], disrupted: Segment) -> list[Passenger]:
    onward = next((s for s in segs if s.seq > disrupted.seq), None)
    onward_haul = None
    if onward:
        hours = (onward.arr - onward.dep).total_seconds() / 3600
        onward_haul = "short" if hours < 3 else "medium" if hours < 6 else "long"
    return [
        Passenger(
            **{k: r[k] for k in r.keys()},
            party_size=len(rows),
            onward_haul=onward_haul,
            onward_dep=onward.dep if onward else None,
        )
        for r in rows
    ]


@mcp.tool()
def list_passengers(flight_no: str) -> list[Passenger]:
    """List every passenger booked on a flight, with priority-relevant flags and onward-connection info."""
    with connect() as con:
        pnrs = [
            r[0] for r in con.execute("SELECT pnr FROM segments WHERE flight_no = ? ORDER BY pnr", (flight_no.upper(),))
        ]
        result: list[Passenger] = []
        for pnr in pnrs:
            segs, disrupted = _segments(con, pnr)
            result += _passengers(party(con, pnr), segs, disrupted)
    return result


@mcp.tool()
def get_itinerary(pnr: str) -> Itinerary:
    """Full booking: all passengers and all segments (flown inbound, the disrupted AUH departure, any onward)."""
    with connect() as con:
        segs, disrupted = _segments(con, pnr.upper())
        pax = _passengers(party(con, pnr.upper()), segs, disrupted)
    return Itinerary(pnr=pnr.upper(), passengers=pax, segments=segs, disrupted_flight_no=disrupted.flight_no)


@mcp.tool()
def find_rebooking_options(pnr: str, earliest: str, latest: str) -> list[RebookingOption]:
    """Flights from AUH or DXB to the PNR's destination departing between earliest and latest (ISO-8601),
    with seat availability per cabin and whether each option protects an onward connection."""
    pnr = pnr.upper()
    with connect() as con:
        segs, disrupted = _segments(con, pnr)
        size = len(party(con, pnr))
        onward = next((s for s in segs if s.seq > disrupted.seq), None)
        rows = con.execute(
            "SELECT f.*, c.name AS carrier_name FROM flights f JOIN carriers c ON c.code = f.carrier "
            "WHERE f.destination = ? AND f.origin IN (?, ?) AND f.dep >= ? AND f.dep <= ? AND f.flight_no != ? "
            "ORDER BY f.dep",
            (
                disrupted.destination,
                HUB,
                ALT_AIRPORT,
                iso(to_gst(earliest)),
                iso(to_gst(latest)),
                disrupted.flight_no,
            ),
        ).fetchall()
    options = []
    for r in rows:
        dep, arr = to_gst(r["dep"]), to_gst(r["arr"])
        options.append(
            RebookingOption(
                flight_no=r["flight_no"],
                carrier=r["carrier"],
                carrier_name=r["carrier_name"],
                origin=r["origin"],
                destination=r["destination"],
                dep=dep,
                arr=arr,
                booked_cabin=disrupted.cabin,
                avail_f=r["avail_f"],
                avail_j=r["avail_j"],
                avail_y=r["avail_y"],
                fits_party_same_cabin=r[f"avail_{disrupted.cabin.lower()}"] >= size,
                alternative_airport=r["origin"] != HUB,
                protects_onward=None if onward is None else arr + MIN_CONNECT <= onward.dep,
                delay_hours=round((dep - disrupted.dep).total_seconds() / 3600, 2),
            )
        )
    return options


@mcp.tool()
def hold_seat(pnr: str, flight_no: str, cabin: Cabin | None = None) -> SeatHold:
    """Hold seats for the whole PNR on a flight (write action). Idempotent: the same PNR + flight + cabin returns
    the same hold. Holding a different flight releases the previous hold. cabin defaults to the booked cabin
    (pass a higher cabin for a policy upgrade, FA-CARE-3.5)."""
    pnr, flight_no = pnr.upper(), flight_no.upper()
    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            _, disrupted = _segments(con, pnr)
            cabin = cabin or disrupted.cabin
            seats = len(party(con, pnr))
            hold_id = stable_id("SH", pnr, flight_no, cabin)
            existing = con.execute("SELECT * FROM seat_holds WHERE pnr = ?", (pnr,)).fetchone()
            if existing and existing["hold_id"] == hold_id:
                con.execute("COMMIT")
                return SeatHold(
                    hold_id=hold_id,
                    pnr=pnr,
                    flight_no=flight_no,
                    cabin=cabin,
                    seats=seats,
                    status="already_held",
                )
            col = f"avail_{cabin.lower()}"
            row = con.execute(f"SELECT {col} FROM flights WHERE flight_no = ?", (flight_no,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown flight {flight_no}")
            if row[0] < seats:
                raise ValueError(f"Only {row[0]} {cabin} seats left on {flight_no}, need {seats}")
            if existing:
                old_col = f"avail_{existing['cabin'].lower()}"
                con.execute(
                    f"UPDATE flights SET {old_col} = {old_col} + ? WHERE flight_no = ?",
                    (existing["seats"], existing["flight_no"]),
                )
            con.execute(f"UPDATE flights SET {col} = {col} - ? WHERE flight_no = ?", (seats, flight_no))
            con.execute(
                "INSERT OR REPLACE INTO seat_holds VALUES (?,?,?,?,?,?)",
                (pnr, hold_id, flight_no, cabin, seats, now_iso()),
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    return SeatHold(
        hold_id=hold_id,
        pnr=pnr,
        flight_no=flight_no,
        cabin=cabin,
        seats=seats,
        status="replaced" if existing else "held",
    )


if __name__ == "__main__":
    mcp.run()
