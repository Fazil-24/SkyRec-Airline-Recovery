"""Run state <-> compact JSON. Used for Replay mode (runs/demo/) so the deployed app needs no API key or checkpoints."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from core.models import ApprovalBatch, DisruptionEvent, MessageTemplate, OutboundMessage, Passenger, Plan

DICT_MODELS = {"plans": Plan, "batches": ApprovalBatch, "messages": OutboundMessage, "templates": MessageTemplate}


def to_jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_jsonable(v) for v in value]
    return value


def from_jsonable(raw: dict[str, Any]) -> dict[str, Any]:
    state = dict(raw)
    for key, model in DICT_MODELS.items():
        state[key] = {k: model(**v) for k, v in (raw.get(key) or {}).items()}
    state["pax"] = {k: [Passenger(**p) for p in v] for k, v in (raw.get("pax") or {}).items()}
    state["event"] = DisruptionEvent(**raw["event"]) if raw.get("event") else None
    return state


def write_gz(path: Path, obj: Any) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(to_jsonable(obj), f, ensure_ascii=False, separators=(",", ":"))


def read_gz(path: Path) -> Any:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)
