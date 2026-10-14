"""Scenario harness (simulator, not an agent): inject events into a run's copy of the airline database."""

from __future__ import annotations

import sqlite3
from pathlib import Path

EXTENSION_NOTICE = "A2251/26"


def publish_notice(run_db: Path, notice_id: str = EXTENSION_NOTICE) -> None:
    """Publish a held-back NOTAM (e.g. the closure extension) so the supervisor sees it on its next turn."""
    con = sqlite3.connect(run_db)
    with con:
        con.execute("UPDATE notices SET published = 1 WHERE notice_id = ?", (notice_id,))
    con.close()
