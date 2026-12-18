"""Local retrieval (RAG) over the public shikum.mod.gov.il corpus.

Hybrid retrieval, entirely on the local machine:
- keyword: the SQLite FTS5 section index in `rights_db`
- meaning: a multilingual embedding model run locally with `fastembed` (ONNX, CPU), over
  passages cut from each section; vectors are cached in the same SQLite file

Both rankings are merged with reciprocal-rank fusion. Without the optional `rag` extra
(`pip install -e ".[rag]"`) retrieval silently falls back to keyword only.

Environment:
  SHIKUM_EMBED_MODEL   fastembed model name (default: paraphrase-multilingual-MiniLM-L12-v2)
  SHIKUM_MODEL_DIR     where the model is downloaded once (default: ~/.cache/shikum-mcp/models)
  SHIKUM_SEMANTIC=0    disable the embedding side
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

DEFAULT_EMBED_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
PASSAGE_CHARS = 700
PASSAGE_OVERLAP = 120
RRF_K = 60


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class FastEmbedder:
    """fastembed wrapper; the model is downloaded on first use, then runs offline."""

    def __init__(self, model_name: str | None = None, cache_dir: str | None = None) -> None:
        from fastembed import TextEmbedding  # optional dependency

        self.name = model_name or os.environ.get("SHIKUM_EMBED_MODEL", "").strip() or DEFAULT_EMBED_MODEL
        cache = cache_dir or os.environ.get("SHIKUM_MODEL_DIR", "").strip() or str(
            Path.home() / ".cache" / "shikum-mcp" / "models"
        )
        self._model = TextEmbedding(self.name, cache_dir=cache)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._model.embed(texts, batch_size=64)]


def semantic_model_name() -> str | None:
    """Configured model name, or None when embeddings are disabled or fastembed is not installed.

    Cheap: does not load the model.
    """
    import importlib.util

    if os.environ.get("SHIKUM_SEMANTIC", "").strip().lower() in {"0", "false", "off", "no"}:
        return None
    if importlib.util.find_spec("fastembed") is None or importlib.util.find_spec("numpy") is None:
        return None
    return os.environ.get("SHIKUM_EMBED_MODEL", "").strip() or DEFAULT_EMBED_MODEL


_EMBEDDER: Embedder | None = None
_EMBEDDER_FAILED = False


def default_embedder() -> Embedder | None:
    """The process-wide embedder, or None when the rag extra is missing or disabled."""
    global _EMBEDDER, _EMBEDDER_FAILED
    if semantic_model_name() is None:
        return None
    if _EMBEDDER is None and not _EMBEDDER_FAILED:
        try:
            _EMBEDDER = FastEmbedder()
        except Exception:
            _EMBEDDER_FAILED = True
    return _EMBEDDER


def split_passages(text: str, size: int = PASSAGE_CHARS, overlap: int = PASSAGE_OVERLAP) -> list[str]:
    """Cut text into passages near `size` chars, breaking on line or sentence ends."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind("\n"), window.rfind(". "), window.rfind("? "))
            if cut > size // 2:
                end = start + cut + 1
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [p for p in out if p]


def _to_blob(vec: Iterable[float]) -> bytes:
    import numpy as np

    a = np.asarray(list(vec), dtype=np.float32)
    n = float(np.linalg.norm(a)) or 1.0
    return (a / n).astype(np.float32).tobytes()


class VectorIndex:
    """Passage vectors stored next to the FTS index, rebuilt when the corpus or model changes."""

    def __init__(self, conn_factory: Callable[[], sqlite3.Connection], corpus_signature: str) -> None:
        self._connect = conn_factory
        self._sig = corpus_signature
        self._matrix: Any = None
        self._passage_section: list[int] = []
        self._passage_text: list[str] = []
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS site_passages (
                    id INTEGER PRIMARY KEY,
                    section_id INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    vector BLOB NOT NULL
                )
                """
            )
            conn.execute("CREATE TABLE IF NOT EXISTS kb_meta (key TEXT PRIMARY KEY, value TEXT)")

    def _signature(self, model_name: str) -> str:
        return f"{self._sig}|{model_name}|{PASSAGE_CHARS}|{PASSAGE_OVERLAP}"

    def is_built(self, model_name: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM kb_meta WHERE key='vector_signature'").fetchone()
        return row is not None and row[0] == self._signature(model_name)

    def build(self, embedder: Embedder, log: Callable[[str], None] | None = None) -> int:
        """Embed every passage. About 1-3 minutes on a laptop CPU for the full site."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.id, p.title, s.heading, s.text
                FROM site_sections s JOIN site_pages p ON p.id = s.page_id
                ORDER BY s.id
                """
            ).fetchall()
        items: list[tuple[int, str]] = []
        for sid, title, heading, text in rows:
            prefix = title if heading in ("", title) else f"{title} — {heading}"
            for passage in split_passages(text):
                items.append((sid, f"{prefix}\n{passage}"))

        vectors: list[bytes] = []
        batch = 256
        t0 = time.time()
        for i in range(0, len(items), batch):
            chunk = [t for _, t in items[i : i + batch]]
            vectors += [_to_blob(v) for v in embedder.embed(chunk)]
            if log:
                log(f"embedded {min(i + batch, len(items))}/{len(items)} passages ({time.time() - t0:.0f}s)")

        with self._connect() as conn:
            conn.execute("DELETE FROM site_passages")
            conn.executemany(
                "INSERT INTO site_passages(section_id, text, vector) VALUES (?, ?, ?)",
                [(sid, text, vec) for (sid, text), vec in zip(items, vectors)],
            )
            conn.execute(
                "INSERT INTO kb_meta(key, value) VALUES('vector_signature', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (self._signature(embedder.name),),
            )
        self._matrix = None
        return len(items)

    def _load(self) -> None:
        import numpy as np

        with self._connect() as conn:
            rows = conn.execute("SELECT section_id, text, vector FROM site_passages ORDER BY id").fetchall()
        self._passage_section = [int(r[0]) for r in rows]
        self._passage_text = [str(r[1]) for r in rows]
        self._matrix = (
            np.vstack([np.frombuffer(r[2], dtype=np.float32) for r in rows]) if rows else np.zeros((0, 1))
        )

    def search(self, embedder: Embedder, query: str, limit: int = 30) -> list[tuple[int, float, str]]:
        """(section_id, cosine, passage) for the best passages, best section passage only."""
        import numpy as np

        if self._matrix is None:
            self._load()
        if self._matrix.shape[0] == 0:
            return []
        q = np.frombuffer(_to_blob(embedder.embed([query])[0]), dtype=np.float32)
        scores = self._matrix @ q
        order = np.argsort(-scores)
        out: list[tuple[int, float, str]] = []
        seen: set[int] = set()
        for idx in order[: limit * 4]:
            sid = self._passage_section[int(idx)]
            if sid in seen:
                continue
            seen.add(sid)
            out.append((sid, float(scores[int(idx)]), self._passage_text[int(idx)]))
            if len(out) >= limit:
                break
        return out


def rrf_merge(rankings: list[list[int]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Reciprocal-rank fusion of several ranked id lists."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda kv: -kv[1])


def format_context(hits: list[dict[str, Any]]) -> str:
    """Numbered, citation-ready context block for an agent prompt."""
    blocks: list[str] = []
    for i, h in enumerate(hits, 1):
        head = h["page_title"] if h["section"] in ("", h["page_title"]) else f"{h['page_title']} › {h['section']}"
        dated = f" (עודכן {h['page_updated']})" if h.get("page_updated") else ""
        blocks.append(f"[{i}] {head}{dated}\n{h['official_url']}\n{h['text']}")
    return "\n\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="shikum-mcp-build-index",
        description="Download the local embedding model (once) and embed the public rights corpus.",
    )
    parser.add_argument("--db", help="Path to the knowledge-base SQLite file.")
    parser.add_argument("--query", help="Run a test retrieval after building.")
    args = parser.parse_args(argv)

    from shikum_mcp.rights_db import RightsKnowledgeBase

    db = Path(args.db).expanduser().resolve() if args.db else None
    kb = RightsKnowledgeBase(db_path=db)
    embedder = default_embedder()
    if embedder is None:
        print('Embedding model unavailable: install the extra with  pip install -e ".[rag]"', file=sys.stderr)
        return 1
    n = kb.build_vectors(log=lambda m: print(m, file=sys.stderr, flush=True), force=True)
    print(f"Embedded {n} passages with {embedder.name} into {kb.db_path}")
    if args.query:
        out = kb.retrieve(args.query)
        print(format_context(out["hits"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
