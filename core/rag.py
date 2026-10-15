"""Policy RAG: the care policy chunked one clause per chunk, Gemini embeddings in a NumPy index, clause-ID citations.

Falls back to a lexical (TF-IDF) search when no embedding is available (no key, Replay mode, tests), so retrieval
always works and always returns clause IDs.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from core.config import REPO_ROOT, get_settings

POLICY_DIR = REPO_ROOT / "data" / "policy"
INDEX_PATH = REPO_ROOT / "data" / "policy_index.npz"
CLAUSE_RE = re.compile(r"\*\*(FA-CARE-\d+\.\d+)\*\*\s*(.+)")
TOKEN_RE = re.compile(r"[a-z0-9]+")


class Clause(BaseModel):
    clause_id: str
    section: str
    text: str


class PolicyHit(Clause):
    score: float
    method: str


def parse_policy(policy_dir: Path = POLICY_DIR) -> list[Clause]:
    """One chunk per clause; the section heading is kept for context."""
    clauses, section = [], ""
    for path in sorted(policy_dir.glob("*.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                section = line[3:].strip()
            elif m := CLAUSE_RE.match(line.strip()):
                clauses.append(Clause(clause_id=m.group(1), section=section, text=m.group(2).strip()))
    return clauses


def _embed(texts: list[str], task: str) -> np.ndarray:
    from google import genai
    from google.genai import types

    s = get_settings()
    client = genai.Client(api_key=s.gemini_api_key)
    out = []
    for i in range(0, len(texts), 100):
        res = client.models.embed_content(
            model=s.gemini_embedding_model,
            contents=texts[i : i + 100],
            config=types.EmbedContentConfig(task_type=task, output_dimensionality=768),
        )
        out += [e.values for e in res.embeddings]
    vecs = np.asarray(out, dtype=np.float32)
    return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)


def build_index(path: Path = INDEX_PATH, embed: bool = True) -> dict[str, object]:
    """Parse the policy and (if a key is set) embed every clause. Called by `make seed`."""
    clauses = parse_policy()
    docs = [f"{c.section}. {c.text}" for c in clauses]
    dense = embed and not get_settings().replay_only
    vecs = _embed(docs, "RETRIEVAL_DOCUMENT") if dense else np.zeros((len(docs), 0), dtype=np.float32)
    np.savez(
        path,
        vectors=vecs,
        clauses=json.dumps([c.model_dump() for c in clauses]),
        model=get_settings().gemini_embedding_model if dense else "",
    )
    return {"clauses": len(clauses), "embedded": dense, "path": str(path)}


class PolicyIndex:
    def __init__(self, clauses: list[Clause], vectors: np.ndarray, model: str = "") -> None:
        self.clauses = clauses
        self.by_id = {c.clause_id: c for c in clauses}
        self.vectors = vectors
        self.model = model
        docs = [self._tokens(f"{c.section} {c.text}") for c in clauses]
        df = Counter(t for d in docs for t in set(d))
        self.idf = {t: math.log((1 + len(docs)) / (1 + n)) + 1 for t, n in df.items()}
        self.lex = [self._tfidf(d) for d in docs]
        self._qcache: dict[str, np.ndarray] = {}

    @staticmethod
    def _tokens(text: str) -> list[str]:
        return TOKEN_RE.findall(text.lower())

    def _tfidf(self, tokens: list[str]) -> dict[str, float]:
        tf = Counter(tokens)
        vec = {t: n * self.idf.get(t, 0.0) for t, n in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {t: v / norm for t, v in vec.items()}

    @property
    def dense(self) -> bool:
        return self.vectors.size > 0 and not get_settings().replay_only

    def search(self, query: str, k: int = 4) -> list[PolicyHit]:
        """Top-k clauses for a free-text situation. Dense (Gemini embeddings) when possible, else TF-IDF."""
        if self.dense:
            try:
                if query not in self._qcache:
                    self._qcache[query] = _embed([query], "RETRIEVAL_QUERY")[0]
                scores, method = self.vectors @ self._qcache[query], "embedding"
            except Exception:  # embedding outage: retrieval must not stop the run
                scores, method = None, "tfidf"
        else:
            scores, method = None, "tfidf"
        if scores is None:
            q = self._tfidf(self._tokens(query))
            scores = np.array([sum(w * d.get(t, 0.0) for t, w in q.items()) for d in self.lex])
        top = np.argsort(-scores)[:k]
        return [PolicyHit(**self.clauses[i].model_dump(), score=round(float(scores[i]), 4), method=method) for i in top]

    def search_many(self, queries: list[str], k: int = 4) -> dict[str, list[PolicyHit]]:
        """Search several situations, embedding all uncached queries in one batch call."""
        todo = sorted({q for q in queries if q not in self._qcache})
        if self.dense and todo:
            try:
                for q, v in zip(todo, _embed(todo, "RETRIEVAL_QUERY"), strict=True):
                    self._qcache[q] = v
            except Exception:
                pass  # search() falls back per query
        return {q: self.search(q, k) for q in set(queries)}

    def search_situation(self, situation: str, k: int = 6, per_part: int = 3) -> list[PolicyHit]:
        """Multi-query retrieval: a situation is several facts ("overnight; transit without entry; wheelchair").
        Search each fact separately, merge, best score first. One mixed query blurs the topics together."""
        parts = [p.strip() for p in situation.split(";") if p.strip()]
        merged: dict[str, PolicyHit] = {}
        results = self.search_many([situation, *parts], per_part)
        for h in self.search(situation, k):  # the whole situation, plus each fact on its own
            merged[h.clause_id] = h
        for hits in (results[q] for q in parts):
            for h in hits:
                if h.clause_id not in merged or h.score > merged[h.clause_id].score:
                    merged[h.clause_id] = h
        return sorted(merged.values(), key=lambda h: -h.score)

    def get(self, clause_id: str) -> Clause | None:
        return self.by_id.get(clause_id)

    def check(self, clause_ids: list[str]) -> list[str]:
        """Clause IDs cited in code but missing from the policy text (code and policy drifted apart)."""
        return [c for c in clause_ids if c.startswith("FA-CARE-") and c not in self.by_id]


@lru_cache(maxsize=1)
def get_index() -> PolicyIndex:
    if INDEX_PATH.exists():
        data = np.load(INDEX_PATH)
        clauses = [Clause(**c) for c in json.loads(str(data["clauses"]))]
        return PolicyIndex(clauses, data["vectors"], str(data["model"]))
    return PolicyIndex(parse_policy(), np.zeros((0, 0), dtype=np.float32))
