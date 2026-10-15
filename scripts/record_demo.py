"""Record the Replay-mode demo into runs/demo/.

make record-demo                          # fresh live run (auto-approve + closure extension), then export
make record-demo ARGS="--from-run <id>"   # export an existing run
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime

from agents.runner import first_pause, read_state
from core.config import get_settings
from core.ledger import Ledger
from core.snapshot import write_gz

KEEP_EVENTS = {"step_start", "step_end", "llm_call"}


def latest(prefix: str) -> str | None:
    runs = sorted(d.name for d in get_settings().runs_dir.glob(f"{prefix}-*") if (d / "metrics.json").exists())
    return runs[-1] if runs else None


async def export(run_id: str) -> None:
    s = get_settings()
    src, dest = s.runs_dir / run_id, s.runs_dir / "demo"
    paused = await first_pause(run_id)
    final, _ = await read_state(run_id)
    if paused is None:
        sys.exit(f"{run_id} never paused for approval; nothing to replay")
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    write_gz(dest / "paused.json.gz", {"state": paused[0], "interrupt": paused[1]})
    write_gz(dest / "final.json.gz", {"state": final})
    ledger = Ledger(s.runs_dir, run_id)
    write_gz(dest / "ledger.json.gz", [d.model_dump(mode="json") for d in ledger.for_run()])
    ledger.close()
    events = [
        e
        for line in (src / "run.log.jsonl").read_text(encoding="utf-8").splitlines()
        if (e := json.loads(line)).get("event") in KEEP_EVENTS
    ]
    with gzip.open(dest / "events.json.gz", "wt", encoding="utf-8") as f:
        json.dump(events, f)
    shutil.copy(src / "metrics.json", dest / "metrics.json")
    if base := latest("baseline"):
        shutil.copy(s.runs_dir / base / "metrics.json", dest / "baseline.json")
    (dest / "meta.json").write_text(
        json.dumps(
            {
                "source_run": run_id,
                "baseline_run": base,
                "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "models": sorted({e.get("model") for e in events if e.get("model")}),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    size = sum(p.stat().st_size for p in dest.iterdir()) / 1e6
    print(f"Exported {run_id} -> {dest} ({size:.1f} MB)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from-run", default=None, help="export this run instead of recording a new one")
    args = ap.parse_args()
    run_id = args.from_run
    if run_id is None:
        run_id = f"skyrec-{datetime.now():%Y%m%d-%H%M%S}"
        cmd = [sys.executable, "-m", "agents.cli", "--run-id", run_id, "--auto-approve", "--extend"]
        if subprocess.call(cmd) != 0:
            sys.exit("live run failed")
    asyncio.run(export(run_id))


if __name__ == "__main__":
    main()
