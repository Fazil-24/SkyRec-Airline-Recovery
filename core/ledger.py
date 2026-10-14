"""Decision ledger: every agent decision as a row in runs/ledger.db and a line in runs/<run_id>/ledger.jsonl."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from core.models import Decision

COLUMNS = list(Decision.model_fields)
LIST_COLUMNS = {"policy_citations", "alternatives_considered"}


def decision_id(*parts: object) -> str:
    return "D-" + hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12].upper()


class Ledger:
    def __init__(self, runs_dir: Path, run_id: str) -> None:
        self.run_id = run_id
        self.jsonl = runs_dir / run_id / "ledger.jsonl"
        self.jsonl.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(runs_dir / "ledger.db", timeout=10)
        # No declared types: SQLite keeps numbers as numbers, so the UI and metrics can aggregate directly.
        cols = ", ".join(c if c != "decision_id" else "decision_id TEXT PRIMARY KEY" for c in COLUMNS)
        self.db.execute(f"CREATE TABLE IF NOT EXISTS decisions ({cols})")
        self.db.execute("CREATE INDEX IF NOT EXISTS ix_run ON decisions(run_id, agent)")

    def new(self, agent: str, subject: str, decision: str, key: str = "", **fields: Any) -> Decision:
        """Build a Decision with a deterministic ID, so a re-executed graph node cannot write duplicates."""
        return Decision(
            decision_id=decision_id(self.run_id, agent, subject, key or decision),
            run_id=self.run_id,
            agent=agent,
            subject=subject,
            decision=decision,
            created_at=datetime.now(UTC),
            **fields,
        )

    def record(self, *decisions: Decision) -> None:
        new_rows = []
        with self.db:
            for d in decisions:
                row = d.model_dump(mode="json")
                values = [json.dumps(row[c]) if c in LIST_COLUMNS else row[c] for c in COLUMNS]
                cur = self.db.execute(
                    f"INSERT OR IGNORE INTO decisions VALUES ({','.join('?' * len(COLUMNS))})", values
                )
                if cur.rowcount:
                    new_rows.append(row)
        if new_rows:
            with self.jsonl.open("a", encoding="utf-8") as f:
                f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in new_rows)

    def for_run(self, subject: str | None = None) -> list[Decision]:
        sql, args = "SELECT * FROM decisions WHERE run_id = ?", [self.run_id]
        if subject:
            sql, args = sql + " AND subject = ?", [*args, subject]
        cur = self.db.execute(sql + " ORDER BY created_at", args)
        names = [c[0] for c in cur.description]
        out = []
        for r in cur.fetchall():
            row = dict(zip(names, r, strict=True))
            for c in LIST_COLUMNS:
                row[c] = json.loads(row[c] or "[]")
            out.append(Decision(**row))
        return out

    def close(self) -> None:
        self.db.close()
