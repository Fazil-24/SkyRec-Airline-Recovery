"""Runtime settings, read once from the environment (.env supported). The only place env vars are read."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    gemini_api_key: str | None = Field(default=None, repr=False)
    gemini_model: str = "gemini-3.8-flash"
    gemini_model_lite: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_max_concurrency: int = 4
    gemini_timeout_s: float = 60.0
    gemini_max_retries: int = 4
    db_path: Path = REPO_ROOT / "data" / "skyrec.db"
    runs_dir: Path = REPO_ROOT / "runs"
    langfuse_enabled: bool = False

    @property
    def replay_only(self) -> bool:
        """No API key means the app can only replay a saved run."""
        return not self.gemini_api_key


def _env(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(REPO_ROOT / ".env")
    overrides: dict[str, object] = {
        "gemini_api_key": _env("GEMINI_API_KEY"),
        "gemini_model": _env("GEMINI_MODEL"),
        "gemini_model_lite": _env("GEMINI_MODEL_LITE"),
        "gemini_embedding_model": _env("GEMINI_EMBEDDING_MODEL"),
        "gemini_max_concurrency": _env("GEMINI_MAX_CONCURRENCY"),
        "gemini_timeout_s": _env("GEMINI_TIMEOUT_S"),
        "gemini_max_retries": _env("GEMINI_MAX_RETRIES"),
        "db_path": REPO_ROOT / p if (p := _env("SKYREC_DB_PATH")) else None,
        "runs_dir": REPO_ROOT / p if (p := _env("SKYREC_RUNS_DIR")) else None,
        "langfuse_enabled": bool(_env("LANGFUSE_PUBLIC_KEY") and _env("LANGFUSE_SECRET_KEY")),
    }
    return Settings(**{k: v for k, v in overrides.items() if v is not None})
