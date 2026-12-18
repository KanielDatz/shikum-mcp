"""Hybrid retrieval with a deterministic fake embedder (no model download)."""

from __future__ import annotations

import gzip
import json
import time
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from shikum_mcp.rag import format_context, rrf_merge, split_passages
from shikum_mcp.rights_db import RightsKnowledgeBase

# Concept vocabulary: words that mean the same thing map to the same axis, like a real model would.
CONCEPTS = {
    0: ["ביגוד", "בגדים", "clothing", "clothes"],
    1: ["דירה", "שכירות", "rent", "דיור"],
    2: ["רכב", "car", "נסיעות"],
}


class FakeEmbedder:
    name = "fake-concepts"

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        out = []
        for t in texts:
            v = [0.01, 0.01, 0.01, 0.01]
            low = t.lower()
            for axis, words in CONCEPTS.items():
                v[axis] += sum(low.count(w) for w in words)
            out.append(v)
        return out


def _corpus(tmp_path: Path) -> Path:
    pages = [
        {
            "url": "https://shikum.mod.gov.il/rights/clothing",
            "path": "/rights/clothing",
            "section": "rights",
            "category": "זכויות",
            "title": "מענק שנתי",
            "description": "",
            "lastmod": "2026-01-01",
            "crawled_at": "2026-12-01",
            "links": [],
            "sections": [{"heading": "מענק ביגוד", "text": "מענק שנתי לרכישת ביגוד לנכים עם 50% ומעלה."}],
        },
        {
            "url": "https://shikum.mod.gov.il/housing/rent",
            "path": "/housing/rent",
            "section": "housing",
            "category": "דיור",
            "title": "השתתפות בשכר דירה",
            "description": "",
            "lastmod": "2026-02-01",
            "crawled_at": "2026-12-01",
            "links": [],
            "sections": [{"heading": "", "text": "השתתפות בתשלום שכירות חודשי למי שאין לו דירה."}],
        },
    ]
    path = tmp_path / "corpus.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for p in pages:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    return path


def test_split_passages_respects_size_and_overlap():
    text = ". ".join(f"משפט מספר {i}" for i in range(200))
    parts = split_passages(text, size=200, overlap=40)
    assert len(parts) > 5
    assert all(len(p) <= 200 for p in parts)
    assert split_passages("קצר") == ["קצר"]
    assert split_passages("   ") == []


def test_rrf_prefers_items_in_both_lists():
    merged = [i for i, _ in rrf_merge([[1, 2, 3], [3, 4]])]
    assert merged[0] == 3


def test_meaning_search_finds_paraphrase_keyword_misses(tmp_path: Path):
    emb = FakeEmbedder()
    kb = RightsKnowledgeBase(db_path=tmp_path / "kb.db", corpus_path=_corpus(tmp_path), embedder=emb)
    assert kb.semantic_status() == "not_built"
    # "clothes" never appears on the site: keyword search has nothing
    assert kb.search_site("clothes", mode="keyword") == []

    assert kb.build_vectors() > 0
    assert kb.semantic_status() == "ready"
    hits = kb.search_site("clothes", limit=3)
    assert hits[0]["official_url"].endswith("/rights/clothing")
    assert hits[0]["matched_by"] == ["meaning"]
    # building again is a no-op while the corpus is unchanged
    assert kb.build_vectors() == 0

    both = kb.search_site("שכירות", limit=3)
    assert both[0]["official_url"].endswith("/housing/rent")
    assert both[0]["matched_by"] == ["keyword", "meaning"]


def test_retrieve_builds_in_background_and_returns_citable_context(tmp_path: Path):
    kb = RightsKnowledgeBase(db_path=tmp_path / "kb.db", corpus_path=_corpus(tmp_path), embedder=FakeEmbedder())
    first = kb.retrieve("שכירות")
    assert first["semantic_index"] in {"building", "ready"}
    assert first["sources"][0]["url"].endswith("/housing/rent")
    for _ in range(50):
        if kb.semantic_status() == "ready":
            break
        time.sleep(0.05)
    out = kb.retrieve("help with rent", k=2)
    assert out["retrieval"] == "hybrid"
    assert out["context"].startswith("[1] השתתפות בשכר דירה (עודכן 2026-02-01)\nhttps://shikum.mod.gov.il/housing/rent")
    assert out["sources"][0]["n"] == 1


def test_without_embedder_everything_stays_keyword(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_SEMANTIC", "0")
    kb = RightsKnowledgeBase(db_path=tmp_path / "kb.db", corpus_path=_corpus(tmp_path))
    assert kb.semantic_status() == "unavailable"
    out = kb.retrieve("מענק ביגוד")
    assert out["retrieval"] == "keyword"
    assert out["sources"][0]["url"].endswith("/rights/clothing")
    assert kb.build_vectors() == 0


def test_format_context_numbers_hits():
    ctx = format_context(
        [{"page_title": "א", "section": "ב", "page_updated": "", "official_url": "u", "text": "t"}]
    )
    assert ctx == "[1] א › ב\nu\nt"
