"""Structured JSON logs (structlog): one file per run at runs/<run_id>/run.log.jsonl, PII redacted.

Context (run_id, agent, step) is bound with contextvars by the graph node wrapper, so every tool and LLM event
logged inside a node carries it automatically, including events from concurrent asyncio tasks.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

import structlog

PII_KEYS = {"first_name", "last_name", "name", "phone", "email"}
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"\+\d{1,3}[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{3,4}")
_FILES: dict[str, Path] = {}
_LOCK = threading.Lock()


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "[redacted]" if k in PII_KEYS else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return PHONE_RE.sub("[phone]", EMAIL_RE.sub("[email]", value))
    return value


def _redact_processor(_: Any, __: str, event: dict[str, Any]) -> dict[str, Any]:
    return redact(event)


class _RunFileLogger:
    """Writes each JSON line to the file of the run named in the event (no run bound = dropped)."""

    def msg(self, line: str) -> None:
        run_id = json.loads(line).get("run_id")
        path = _FILES.get(run_id)
        if path:
            with _LOCK, path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    info = debug = warning = error = critical = exception = msg


def configure() -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redact_processor,
            structlog.processors.JSONRenderer(ensure_ascii=False, default=str),
        ],
        logger_factory=lambda *_: _RunFileLogger(),
        cache_logger_on_first_use=True,
    )


def start_run_log(run_id: str, run_dir: Path) -> Path:
    configure()
    path = run_dir / "run.log.jsonl"
    _FILES[run_id] = path
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(run_id=run_id)
    return path


log = structlog.get_logger("skyrec")
