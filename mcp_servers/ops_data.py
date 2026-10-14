"""ops_data MCP server (stdio): closure notices and the flight schedule. Read-only."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from core.models import ClosureNotice, Flight, FlightDetail
from core.scenario import iso, to_gst
from mcp_servers.db import connect

mcp = FastMCP(
    "ops_data",
    log_level="WARNING",
    instructions="Falcon Air operations data: NOTAMs and flight schedule. Times are GST (UTC+4).",
)

FLIGHT_SQL = """
SELECT f.*, c.name AS carrier_name FROM flights f JOIN carriers c ON c.code = f.carrier
"""


@mcp.tool()
def get_closure_notices() -> list[ClosureNotice]:
    """Return published NOTAMs and ops notices, newest first. Not every notice concerns AUH."""
    with connect() as con:
        rows = con.execute(
            "SELECT notice_id, received_at, source, text FROM notices WHERE published = 1 ORDER BY received_at DESC"
        ).fetchall()
    return [ClosureNotice(**dict(r)) for r in rows]


@mcp.tool()
def list_flights(airport: str, start: str, end: str) -> list[Flight]:
    """List all departures from `airport` (IATA) with start <= departure < end. start/end are ISO-8601 datetimes."""
    with connect() as con:
        rows = con.execute(
            FLIGHT_SQL + " WHERE f.origin = ? AND f.dep >= ? AND f.dep < ? ORDER BY f.dep",
            (airport.upper(), iso(to_gst(start)), iso(to_gst(end))),
        ).fetchall()
    return [Flight(**dict(r)) for r in rows]


@mcp.tool()
def get_flight(flight_no: str) -> FlightDetail:
    """Get one flight (e.g. 'FA123/02SEP') with its booked PNR and passenger counts."""
    with connect() as con:
        row = con.execute(FLIGHT_SQL + " WHERE f.flight_no = ?", (flight_no.upper(),)).fetchone()
        if row is None:
            raise ValueError(f"Unknown flight {flight_no}")
        pnr_count, pax_count = con.execute(
            "SELECT COUNT(DISTINCT s.pnr), COUNT(p.pax_id) FROM segments s JOIN passengers p ON p.pnr = s.pnr "
            "WHERE s.flight_no = ?",
            (row["flight_no"],),
        ).fetchone()
    return FlightDetail(**dict(row), pnr_count=pnr_count, passenger_count=pax_count)


if __name__ == "__main__":
    mcp.run()
