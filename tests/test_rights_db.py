from pathlib import Path

from shikum_mcp.rights_db import RightsKnowledgeBase


def test_rights_kb_seeds_and_searches_hebrew(tmp_path: Path):
    kb = RightsKnowledgeBase(db_path=tmp_path / "rights.db")

    hotels_res = kb.search("הבראה מלונות")
    assert len(hotels_res) >= 1
    assert any("convalescence" in r["official_url"] for r in hotels_res)

    edu_res = kb.search("שכר לימוד אוניברסיטה")
    assert len(edu_res) >= 1
    assert any(r["slug"] == "higher-education" for r in edu_res)


def test_rights_kb_category_filter(tmp_path: Path):
    kb = RightsKnowledgeBase(db_path=tmp_path / "rights.db")

    res = kb.search("החזר", category="נסיעות")
    assert len(res) >= 1
    assert all("נסיעות" in r["category"] for r in res)


def test_rights_kb_prefix_fallback(tmp_path: Path):
    kb = RightsKnowledgeBase(db_path=tmp_path / "rights.db")

    # Hebrew prefixed form "להבראה" should still find "הבראה"
    res = kb.search("להבראה")
    assert len(res) >= 1
    assert any(r["slug"] == "convalescence-hotels" for r in res)
