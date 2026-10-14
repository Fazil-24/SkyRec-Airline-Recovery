"""Build the synthetic Falcon Air dataset (fixed seed). Usage: python -m scripts.seed [--db PATH]

Creates ~40 Falcon Air departures from AUH inside the 06:00-14:00 closure window on 2 Sep 2026 (with passengers),
the rest of the 2-3 Sep schedule plus partner flights from AUH/DXB as rebooking capacity, 5 hotels, and NOTAMs.
"""

from __future__ import annotations

import argparse
import random
import sqlite3
import string
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from faker import Faker

from core.config import get_settings
from core.scenario import ALT_AIRPORT, HUB, SCENARIO_DAY, SEED, iso

SCHEMA = """
CREATE TABLE notices (notice_id TEXT PRIMARY KEY, received_at TEXT, source TEXT, text TEXT, published INTEGER);
CREATE TABLE carriers (code TEXT PRIMARY KEY, name TEXT);
CREATE TABLE flights (
  flight_no TEXT PRIMARY KEY, carrier TEXT, origin TEXT, destination TEXT, dep TEXT, arr TEXT,
  aircraft TEXT, haul TEXT, capacity INTEGER, avail_f INTEGER, avail_j INTEGER, avail_y INTEGER);
CREATE INDEX ix_flights_dep ON flights(origin, dep);
CREATE TABLE passengers (
  pax_id TEXT PRIMARY KEY, pnr TEXT, first_name TEXT, last_name TEXT, phone TEXT, email TEXT, language TEXT,
  cabin TEXT, loyalty_tier TEXT, age INTEGER, unaccompanied_minor INTEGER, assistance TEXT,
  is_transfer INTEGER, uae_entry_eligible INTEGER, home_base_auh INTEGER);
CREATE INDEX ix_pax_pnr ON passengers(pnr);
CREATE TABLE segments (
  pnr TEXT, seq INTEGER, flight_no TEXT, carrier TEXT, origin TEXT, destination TEXT, dep TEXT, arr TEXT,
  cabin TEXT, status TEXT, PRIMARY KEY (pnr, seq));
CREATE INDEX ix_seg_flight ON segments(flight_no);
CREATE TABLE hotels (
  hotel_id TEXT PRIMARY KEY, name TEXT, airport TEXT, airside INTEGER, stars INTEGER, distance_km REAL,
  rate_aed INTEGER, rooms_available INTEGER);
CREATE TABLE seat_holds (
  pnr TEXT PRIMARY KEY, hold_id TEXT, flight_no TEXT, cabin TEXT, seats INTEGER, created_at TEXT);
CREATE TABLE room_holds (
  pnr TEXT PRIMARY KEY, hold_id TEXT, hotel_id TEXT, nights INTEGER, rooms INTEGER, total_aed INTEGER,
  created_at TEXT);
CREATE TABLE meal_vouchers (pnr TEXT PRIMARY KEY, voucher_id TEXT, amount_aed INTEGER, created_at TEXT);
"""

# (code, haul, block hours)
SHORT = [
    ("MCT", 1.2),
    ("BAH", 1.3),
    ("KWI", 1.8),
    ("DOH", 1.1),
    ("RUH", 2.0),
    ("JED", 2.9),
    ("DMM", 1.4),
    ("AMM", 3.2),
    ("CAI", 3.6),
    ("BEY", 3.5),
]
MEDIUM = [
    ("BOM", 3.0),
    ("DEL", 3.4),
    ("COK", 4.0),
    ("HYD", 3.6),
    ("BLR", 4.0),
    ("KHI", 2.2),
    ("CMB", 4.4),
    ("MLE", 4.2),
    ("IST", 4.9),
    ("ATH", 5.2),
]
LONG = [
    ("LHR", 7.8),
    ("CDG", 7.5),
    ("FRA", 6.9),
    ("JFK", 14.0),
    ("ORD", 14.5),
    ("SYD", 13.8),
    ("MEL", 13.6),
    ("MNL", 8.8),
    ("BKK", 6.3),
    ("SIN", 7.3),
    ("NRT", 10.0),
    ("JNB", 8.3),
]
DESTS = {c: ("short", h) for c, h in SHORT} | {c: ("medium", h) for c, h in MEDIUM} | {c: ("long", h) for c, h in LONG}
INDIA = {"BOM", "DEL", "COK", "HYD", "BLR", "KHI", "CMB", "MLE"}
ARAB = {"MCT", "BAH", "KWI", "DOH", "RUH", "JED", "DMM", "AMM", "CAI", "BEY"}

# aircraft: (F, J, Y)
AIRCRAFT = {
    "A320": (0, 12, 148),
    "A321LR": (0, 16, 184),
    "B787-8": (0, 22, 218),
    "B787-10": (0, 32, 268),
    "B777-300ER": (8, 40, 302),
}
AIRCRAFT_BY_HAUL = {"short": ["A320"], "medium": ["A321LR", "B787-8"], "long": ["B787-10", "B777-300ER"]}

CARRIERS = [("FA", "Falcon Air"), ("SA", "Sandline Airways"), ("CQ", "Corniche Air")]
INBOUND_ORIGINS = ["MNL", "BOM", "DEL", "CAI", "LHR", "FRA", "BKK", "KHI", "CMB", "JNB", "SYD", "AMM"]
ONWARD_POINTS = {
    "short": ["SLL", "TIF", "ELQ"],
    "medium": ["GOI", "IXE", "TRV"],
    "long": ["YYZ", "BOS", "MAN", "AKL", "LAX", "CPT", "DUB"],
}

ARABIC_FIRST = [
    "Ahmed",
    "Fatima",
    "Omar",
    "Mariam",
    "Khalid",
    "Aisha",
    "Yousef",
    "Noura",
    "Hamad",
    "Layla",
    "Saeed",
    "Hessa",
    "Rashid",
    "Amna",
    "Sultan",
    "Reem",
    "Majid",
    "Shamma",
    "Faisal",
    "Huda",
]
ARABIC_LAST = [
    "Al Mansoori",
    "Al Hashimi",
    "Al Suwaidi",
    "Al Ketbi",
    "Al Nuaimi",
    "Haddad",
    "Khoury",
    "Al Farsi",
    "Al Qasimi",
    "Nasser",
    "Saleh",
    "Al Ameri",
    "Barakat",
    "Al Zaabi",
    "Mansour",
]

HOTELS = [
    ("H01", "Falcon Transit Hotel (airside)", HUB, 1, 4, 0.0, 520, 110),
    ("H02", "Al Raha Airport Lodge", HUB, 0, 3, 4.5, 290, 380),
    ("H03", "Corniche Bay Hotel", HUB, 0, 5, 28.0, 780, 210),
    ("H04", "Gateway Garden Suites", HUB, 0, 4, 9.0, 460, 320),
    ("H05", "Khalifa Park Inn", HUB, 0, 3, 16.0, 310, 300),
]

NOTICES = [
    (
        "A2231/26",
        "2026-09-01T22:05:00+04:00",
        "NOTAM feed",
        "A2231/26 NOTAMN Q) OMAE/QMRLC/IV/NBO/A/000/999 A) OMDB B) 2609011800 C) 2609020400 "
        "E) RWY 12R/30L CLSD DUE MAINT. ACFT TO EXP RWY 12L/30R.",
        1,
    ),
    (
        "A2240/26",
        "2026-09-02T05:20:00+04:00",
        "NOTAM feed",
        "A2240/26 NOTAMN Q) OMAE/QAFLC/IV/NBO/E/000/999 A) OMAE B) 2609020200 C) 2609021000 EST "
        "E) PART OF EMIRATES FIR INCL TMA OF OMAA (ABU DHABI INTL) CLSD TO ALL CIVIL ACFT DUE REGIONAL "
        "SECURITY SITUATION. DEPARTURES AND ARRIVALS OMAA SUSPENDED. FURTHER UPDATES WILL FOLLOW.",
        1,
    ),
    # Revision for the "closure extended" re-plan path. Stays unpublished until a scenario step publishes it.
    (
        "A2251/26",
        "2026-09-02T09:30:00+04:00",
        "NOTAM feed",
        "A2251/26 NOTAMR A2240/26 Q) OMAE/QAFLC/IV/NBO/E/000/999 A) OMAE B) 2609020200 C) 2609021200 "
        "E) CLOSURE OF OMAA TMA EXTENDED. ALL OTHER DETAILS UNCHANGED.",
        0,
    ),
]


class Seeder:
    def __init__(self) -> None:
        self.rng = random.Random(SEED)
        Faker.seed(SEED)
        self.fake = {"en": Faker(["en_GB", "en_US", "en_AU"]), "hi": Faker("en_IN")}
        self.pnrs: set[str] = set()
        self.flights: list[tuple] = []
        self.passengers: list[tuple] = []
        self.segments: list[tuple] = []
        self.pax_seq = 0

    # --- schedule ---------------------------------------------------------------------------------------

    def build_schedule(self) -> list[tuple[str, str]]:
        """Return the 2 Sep in-window flights (flight_no, dest) and populate self.flights for 2-3 Sep."""
        rng = self.rng
        window = [c for c, _ in SHORT] + ["MCT", "DOH", "BAH", "RUH"]
        window += [c for c, _ in MEDIUM] + ["BOM", "DEL", "KHI"] + [c for c, _ in LONG] + ["LHR"]
        rng.shuffle(window)
        window_times = sorted(SCENARIO_DAY.replace(hour=6) + timedelta(minutes=rng.randint(0, 475)) for _ in window)
        evening = rng.sample(list(DESTS), 24)
        evening_times = sorted(
            SCENARIO_DAY.replace(hour=14, minute=10) + timedelta(minutes=rng.randint(0, 585)) for _ in evening
        )
        early = rng.sample(list(DESTS), 6)
        early_times = sorted(
            SCENARIO_DAY.replace(hour=0, minute=30) + timedelta(minutes=rng.randint(0, 320)) for _ in early
        )
        daily = (
            list(zip(early, early_times, strict=True))
            + list(zip(window, window_times, strict=True))
            + list(zip(evening, evening_times, strict=True))
        )

        affected: list[tuple[str, str]] = []
        for i, (dest, t) in enumerate(daily):
            number = f"FA{101 + i}"
            haul = DESTS[dest][0]
            aircraft = rng.choice(AIRCRAFT_BY_HAUL[haul])
            for day in (0, 1):
                dep = t + timedelta(days=day)
                flight_no = f"{number}/{dep:%d%b}".upper()
                in_window = day == 0 and 6 <= dep.hour < 14
                load = 0.0 if in_window else rng.uniform(0.70, 0.90)  # in-window loads come from real passengers
                self._add_flight(flight_no, "FA", HUB, dest, dep, aircraft, load)
                if in_window:
                    affected.append((flight_no, dest))

        # Partner capacity from AUH (after the closure) and from DXB (alternative airport, coach transfer).
        for code, base in (("SA", 301), ("CQ", 601)):
            for n, dest in enumerate(rng.sample(list(DESTS), 22)):
                for day in (0, 1):
                    origin = rng.choice([HUB, ALT_AIRPORT])
                    start_h = 14 if day == 0 else 0
                    dep = SCENARIO_DAY + timedelta(
                        days=day, hours=start_h, minutes=rng.randint(10, (24 - start_h) * 60 - 20)
                    )
                    flight_no = f"{code}{base + n}/{dep:%d%b}".upper()
                    aircraft = rng.choice(AIRCRAFT_BY_HAUL[DESTS[dest][0]])
                    self._add_flight(flight_no, code, origin, dest, dep, aircraft, rng.uniform(0.80, 0.95))
        return affected

    def _add_flight(
        self, flight_no: str, carrier: str, origin: str, dest: str, dep: datetime, aircraft: str, load: float
    ) -> None:
        haul, hours = DESTS[dest]
        f, j, y = AIRCRAFT[aircraft]
        avail = [round(c * (1 - load)) for c in (f, j, y)]
        arr = dep + timedelta(hours=hours)
        self.flights.append([flight_no, carrier, origin, dest, iso(dep), iso(arr), aircraft, haul, f + j + y, *avail])

    def add_recovery_flights(self, count: int = 8) -> None:
        """Extra sections network control adds after a closure: FA9xx, empty, evening of 2 Sep, busiest destinations."""
        pax_per_pnr = Counter(p[1] for p in self.passengers)
        demand = Counter()
        for seg in self.segments:
            if seg[4] == HUB and seg[9] == "scheduled":
                demand[seg[5]] += pax_per_pnr[seg[0]]
        for i, (dest, _) in enumerate(demand.most_common(count)):
            dep = SCENARIO_DAY.replace(hour=16) + timedelta(minutes=self.rng.randint(0, 420))
            aircraft = AIRCRAFT_BY_HAUL[DESTS[dest][0]][-1]
            self._add_flight(f"FA{901 + i}/{dep:%d%b}".upper(), "FA", HUB, dest, dep, aircraft, 0.0)

    # --- passengers -------------------------------------------------------------------------------------

    def fill_flight(self, flight: list) -> None:
        rng = self.rng
        flight_no, _, _, dest, dep, arr, aircraft, haul = flight[:8]
        f_cap, j_cap, y_cap = AIRCRAFT[aircraft]
        targets = {
            "F": round(f_cap * rng.uniform(0.4, 0.9)),
            "J": round(j_cap * rng.uniform(0.55, 0.9)),
            "Y": round(y_cap * rng.uniform(0.52, 0.72)),
        }
        for cabin, target in targets.items():
            seated = 0
            while seated < target:
                size = min(target - seated, rng.choices([1, 2, 3, 4, 5], [60, 22, 8, 7, 3])[0])
                self._make_pnr(
                    flight_no,
                    dest,
                    datetime.fromisoformat(dep),
                    datetime.fromisoformat(arr),
                    haul,
                    cabin,
                    size,
                )
                seated += size
        flight[9:12] = [f_cap - targets["F"], j_cap - targets["J"], y_cap - targets["Y"]]

    def _new_pnr(self) -> str:
        alphabet = "".join(c for c in string.ascii_uppercase + string.digits if c not in "O0I1")
        while (pnr := "".join(self.rng.choices(alphabet, k=6))) in self.pnrs:
            pass
        self.pnrs.add(pnr)
        return pnr

    def _language(self, dest: str) -> str:
        weights = (30, 10, 60) if dest in INDIA else (35, 60, 5) if dest in ARAB else (70, 15, 15)
        return self.rng.choices(["en", "ar", "hi"], weights)[0]

    def _name(self, language: str, last: str | None) -> tuple[str, str]:
        if language == "ar":
            return self.rng.choice(ARABIC_FIRST), last or self.rng.choice(ARABIC_LAST)
        fake = self.fake[language if language == "hi" else "en"]
        return fake.first_name(), last or fake.last_name()

    def _phone(self, language: str) -> str:
        cc = {"ar": self.rng.choice(["+971", "+966"]), "hi": "+91"}.get(language) or self.rng.choice(
            ["+44", "+1", "+61"]
        )
        digits = "".join(self.rng.choices(string.digits, k=9))
        return f"{cc} {digits[:3]} {digits[3:6]} {digits[6:]}"

    def _make_pnr(
        self, flight_no: str, dest: str, dep: datetime, arr: datetime, haul: str, cabin: str, size: int
    ) -> None:
        rng = self.rng
        pnr = self._new_pnr()
        language = self._language(dest)
        is_minor = size == 1 and cabin == "Y" and rng.random() < 0.012
        is_transfer = rng.random() < (0.55 if haul == "long" else 0.40)
        uae_entry = rng.random() < 0.55 if is_transfer else True
        home_base = (not is_transfer) and rng.random() < 0.6 and not is_minor
        tier_weights = {"F": (10, 20, 35, 35), "J": (30, 25, 28, 17), "Y": (65, 20, 11, 4)}[cabin]

        family_last = None
        for i in range(size):
            if is_minor:
                age = rng.randint(7, 14)
            elif i >= 2:
                age = rng.choice([1, 3, 5, 8, 11, 14])
            else:
                age = rng.randint(18, 78)
            first, last = self._name(language, family_last)
            family_last = family_last or last
            assistance = rng.choices(
                ["none", "WCHR", "MEDA", "BLND", "DEAF"], [976, 15 + (25 if age > 65 else 0), 3, 2, 2]
            )[0]
            self.pax_seq += 1
            self.passengers.append(
                (
                    f"P{self.pax_seq:06d}",
                    pnr,
                    first,
                    last,
                    self._phone(language),
                    f"{first}.{last}{rng.randint(1, 99)}@example.com".lower().replace(" ", ""),
                    language,
                    cabin,
                    rng.choices(["none", "silver", "gold", "platinum"], tier_weights)[0] if age >= 18 else "none",
                    age,
                    int(is_minor),
                    assistance,
                    int(is_transfer),
                    int(uae_entry),
                    int(home_base),
                )
            )

        seq = 1
        if is_transfer:
            origin = rng.choice([o for o in INBOUND_ORIGINS if o != dest])
            in_arr = dep - timedelta(minutes=rng.randint(70, 240))
            in_dep = in_arr - timedelta(hours=rng.uniform(1.5, 9))
            self.segments.append(
                (
                    pnr,
                    seq,
                    f"FA{rng.randint(400, 699)}",
                    "FA",
                    origin,
                    HUB,
                    iso(in_dep),
                    iso(in_arr),
                    cabin,
                    "flown",
                )
            )
            seq += 1
        self.segments.append((pnr, seq, flight_no, "FA", HUB, dest, iso(dep), iso(arr), cabin, "scheduled"))
        if rng.random() < 0.10 and not is_minor:
            onward_haul = rng.choices(["short", "medium", "long"], [3, 2, 5])[0]
            on_dep = arr + timedelta(minutes=rng.randint(90, 330))
            on_arr = on_dep + timedelta(hours={"short": 1.5, "medium": 4, "long": 9}[onward_haul])
            carrier = rng.choice(["SA", "CQ"])
            self.segments.append(
                (
                    pnr,
                    seq + 1,
                    f"{carrier}{rng.randint(1000, 1999)}",
                    carrier,
                    dest,
                    rng.choice(ONWARD_POINTS[onward_haul]),
                    iso(on_dep),
                    iso(on_arr),
                    cabin,
                    "scheduled",
                )
            )


def seed(db_path: Path) -> dict[str, int]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    s = Seeder()
    affected = s.build_schedule()
    by_no = {f[0]: f for f in s.flights}
    for flight_no, _ in affected:
        s.fill_flight(by_no[flight_no])
    s.add_recovery_flights()

    con = sqlite3.connect(db_path)
    with con:
        con.executescript(SCHEMA)
        con.executemany("INSERT INTO notices VALUES (?,?,?,?,?)", NOTICES)
        con.executemany("INSERT INTO carriers VALUES (?,?)", CARRIERS)
        con.executemany("INSERT INTO flights VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", s.flights)
        con.executemany("INSERT INTO passengers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", s.passengers)
        con.executemany("INSERT INTO segments VALUES (?,?,?,?,?,?,?,?,?,?)", s.segments)
        con.executemany("INSERT INTO hotels VALUES (?,?,?,?,?,?,?,?)", HOTELS)
    con.close()

    pax = s.passengers
    return {
        "affected_flights": len(affected),
        "flights_total": len(s.flights),
        "pnrs": len(s.pnrs),
        "passengers": len(pax),
        "transfer_pax": sum(p[12] for p in pax),
        "premium_pax": sum(p[7] in "FJ" for p in pax),
        "unaccompanied_minors": sum(p[10] for p in pax),
        "assistance_pax": sum(p[11] != "none" for p in pax),
        "onward_connections": sum(1 for seg in s.segments if seg[1] >= 2 and seg[4] != HUB and seg[9] == "scheduled"),
        **{f"lang_{k}": v for k, v in Counter(p[6] for p in pax).items()},
        "hotel_rooms": sum(h[7] for h in HOTELS),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=get_settings().db_path)
    args = parser.parse_args()
    stats = seed(args.db)
    print(f"Seeded {args.db}")
    for key, value in stats.items():
        print(f"  {key:<22} {value}")


if __name__ == "__main__":
    main()
