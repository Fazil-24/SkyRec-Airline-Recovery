"""hotels MCP server (stdio): room availability, room holds and meal vouchers."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from core.models import HotelOption, MealVoucher, RoomHold
from mcp_servers.db import connect, now_iso, party, rooms_needed, stable_id

mcp = FastMCP(
    "hotels",
    log_level="WARNING",
    instructions="Falcon Air hotel and voucher desk. hold_* and issue_* are write actions: call only after approval.",
)


@mcp.tool()
def find_rooms(airport: str, nights: int, count: int) -> list[HotelOption]:
    """Hotels serving `airport` with availability for `count` rooms, nearest first. airside=True means usable by
    transit passengers without UAE entry eligibility."""
    with connect() as con:
        rows = con.execute("SELECT * FROM hotels WHERE airport = ? ORDER BY distance_km", (airport.upper(),)).fetchall()
    return [
        HotelOption(
            **dict(r),
            can_fit=r["rooms_available"] >= count,
            estimated_total_aed=r["rate_aed"] * max(nights, 1) * count,
        )
        for r in rows
    ]


@mcp.tool()
def hold_rooms(pnr: str, hotel_id: str, nights: int) -> RoomHold:
    """Hold rooms for the whole PNR (write action). Rooms follow FA-CARE-4.4. Idempotent: the same PNR + hotel +
    nights returns the same hold; a different hotel or nights replaces the previous hold."""
    pnr, hotel_id = pnr.upper(), hotel_id.upper()
    if nights < 1:
        raise ValueError("nights must be >= 1")
    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            rooms = rooms_needed(party(con, pnr))
            hold_id = stable_id("RH", pnr, hotel_id, nights)
            hotel = con.execute("SELECT * FROM hotels WHERE hotel_id = ?", (hotel_id,)).fetchone()
            if hotel is None:
                raise ValueError(f"Unknown hotel {hotel_id}")
            total = hotel["rate_aed"] * rooms * nights
            existing = con.execute("SELECT * FROM room_holds WHERE pnr = ?", (pnr,)).fetchone()
            if existing and existing["hold_id"] == hold_id:
                con.execute("COMMIT")
                return RoomHold(
                    hold_id=hold_id,
                    pnr=pnr,
                    hotel_id=hotel_id,
                    nights=nights,
                    rooms=rooms,
                    total_aed=total,
                    status="already_held",
                )
            if existing:
                con.execute(
                    "UPDATE hotels SET rooms_available = rooms_available + ? WHERE hotel_id = ?",
                    (existing["rooms"], existing["hotel_id"]),
                )
            if (
                hotel["rooms_available"] + (existing["rooms"] if existing and existing["hotel_id"] == hotel_id else 0)
                < rooms
            ):
                raise ValueError(f"{hotel['name']} has only {hotel['rooms_available']} rooms left, need {rooms}")
            con.execute(
                "UPDATE hotels SET rooms_available = rooms_available - ? WHERE hotel_id = ?",
                (rooms, hotel_id),
            )
            con.execute(
                "INSERT OR REPLACE INTO room_holds VALUES (?,?,?,?,?,?,?)",
                (pnr, hold_id, hotel_id, nights, rooms, total, now_iso()),
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    return RoomHold(
        hold_id=hold_id,
        pnr=pnr,
        hotel_id=hotel_id,
        nights=nights,
        rooms=rooms,
        total_aed=total,
        status="replaced" if existing else "held",
    )


@mcp.tool()
def issue_meal_voucher(pnr: str, amount_aed: int) -> MealVoucher:
    """Issue meal vouchers for the whole PNR (write action). `amount_aed` is the PNR's TOTAL meal entitlement.
    Idempotent: the same total returns the same voucher. If a re-plan raises the total, a top-up voucher for the
    difference is issued; if it lowers it, nothing is clawed back."""
    pnr = pnr.upper()
    if not 0 < amount_aed <= 5000:
        raise ValueError("amount_aed must be between 1 and 5000")
    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            party(con, pnr)
            existing = con.execute("SELECT * FROM meal_vouchers WHERE pnr = ?", (pnr,)).fetchone()
            if existing and existing["amount_aed"] >= amount_aed:
                con.execute("COMMIT")
                return MealVoucher(
                    voucher_id=existing["voucher_id"],
                    pnr=pnr,
                    amount_aed=existing["amount_aed"],
                    status="already_issued",
                )
            voucher_id = stable_id("MV", pnr, amount_aed)
            con.execute(
                "INSERT OR REPLACE INTO meal_vouchers VALUES (?,?,?,?)", (pnr, voucher_id, amount_aed, now_iso())
            )
            con.execute("COMMIT")
        except Exception:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
    return MealVoucher(
        voucher_id=voucher_id,
        pnr=pnr,
        amount_aed=amount_aed,
        topped_up_aed=amount_aed - existing["amount_aed"] if existing else 0,
        status="topped_up" if existing else "issued",
    )


if __name__ == "__main__":
    mcp.run()
