"""Fixed scenario clock (D-007). All stored times use Gulf Standard Time, the ops-control reference clock (D-012)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

GST = timezone(timedelta(hours=4), "GST")
SEED = 20260902

HUB = "AUH"
ALT_AIRPORT = "DXB"
SCENARIO_DAY = datetime(2026, 9, 2, tzinfo=GST)
CLOSURE_START = SCENARIO_DAY.replace(hour=6)
CLOSURE_END = SCENARIO_DAY.replace(hour=14)


def to_gst(value: datetime | str) -> datetime:
    """Parse ISO text (any offset, or 'Z') and normalise to GST. Naive values are assumed to be GST."""
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=GST)
    return dt.astimezone(GST)


def iso(dt: datetime) -> str:
    """Canonical storage format, so SQL string comparison orders correctly."""
    return to_gst(dt).isoformat(timespec="seconds")
