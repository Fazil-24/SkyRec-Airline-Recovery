"""SQLite access shared by the MCP servers. The servers are the only code that opens skyrec.db."""

from __future__ import annotations

import hashlib
import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from core.config import get_settings

_CON: sqlite3.Connection | None = None


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """One connection per server process (the server handles one request at a time), reused across tool calls."""
    global _CON
    if _CON is None:
        path = get_settings().db_path
        if not path.exists():
            raise FileNotFoundError(f"{path} not found — run `make seed` first")
        _CON = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)  # explicit BEGIN
        _CON.row_factory = sqlite3.Row
        _CON.execute("PRAGMA journal_mode=WAL")  # many small idempotent writes during fulfilment
        _CON.execute("PRAGMA synchronous=NORMAL")
    yield _CON


def stable_id(prefix: str, *parts: object) -> str:
    """Deterministic ID, so a repeated write action returns the same identifier (idempotency)."""
    digest = hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:10].upper()
    return f"{prefix}-{digest}"


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def party(con: sqlite3.Connection, pnr: str) -> list[sqlite3.Row]:
    rows = con.execute("SELECT * FROM passengers WHERE pnr = ? ORDER BY pax_id", (pnr,)).fetchall()
    if not rows:
        raise ValueError(f"Unknown PNR {pnr}")
    return rows


def rooms_needed(rows: list[sqlite3.Row]) -> int:
    """FA-CARE-4.4: one room per two passengers, plus an adjoining escort room for an unaccompanied minor."""
    return math.ceil(len(rows) / 2) + (1 if any(r["unaccompanied_minor"] for r in rows) else 0)
