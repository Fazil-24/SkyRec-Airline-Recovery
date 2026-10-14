import sqlite3
from pathlib import Path

from scripts.seed import seed


def _dump(path: Path) -> list[tuple]:
    con = sqlite3.connect(path)
    rows = con.execute("SELECT * FROM passengers ORDER BY pax_id").fetchall()
    rows += con.execute("SELECT * FROM flights ORDER BY flight_no").fetchall()
    con.close()
    return rows


def test_seed_is_deterministic(tmp_path: Path, seeded_db: Path) -> None:
    again = tmp_path / "again.db"
    seed(again)
    assert _dump(again) == _dump(seeded_db)


def test_seed_shape(seeded_db: Path) -> None:
    con = sqlite3.connect(seeded_db)
    pax = con.execute("SELECT COUNT(*) FROM passengers").fetchone()[0]
    langs = {r[0] for r in con.execute("SELECT DISTINCT language FROM passengers")}
    minors = con.execute("SELECT COUNT(*) FROM passengers WHERE unaccompanied_minor = 1").fetchone()[0]
    mixed_cabin_pnrs = con.execute(
        "SELECT COUNT(*) FROM (SELECT pnr FROM passengers GROUP BY pnr HAVING COUNT(DISTINCT cabin) > 1)"
    ).fetchone()[0]
    con.close()
    assert 5000 <= pax <= 7000
    assert langs == {"en", "ar", "hi"}
    assert minors > 0
    assert mixed_cabin_pnrs == 0  # a booking travels in one cabin
