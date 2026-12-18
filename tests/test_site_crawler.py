"""Tests for the public-site crawler parser and the section-level site index."""

from __future__ import annotations

from pathlib import Path

from shikum_mcp.rights_db import RightsKnowledgeBase
from shikum_mcp.site_crawler import (
    PageSection,
    SitePage,
    load_corpus,
    page_to_markdown,
    parse_page,
    read_sitemap,
    write_corpus,
    write_skill_references,
)

URL = "https://shikum.mod.gov.il/rights/injury-type/leg-amputee"

HTML = """
<html><head><title>זכויות לדוגמה | אגף השיקום</title>
<meta name="description" content="תיאור קצר של העמוד"></head>
<body>
<header><nav><a href="/medical">טיפול רפואי</a></nav></header>
<main>
  <h1>זכויות לדוגמה</h1>
  <div>הקראה קולית</div><div>שיתוף</div>
  <div>מה בעמוד</div>
  <ul><li>שחרור מבית החולים</li></ul>
  <p>פתיח על הזכויות.</p>
  <h3><button><span>תשלום כספי</span></button></h3>
  <div><p>תשלום הוצאות אשפוז החל מ-<b>2,635 ₪</b> לחודש.</p>
  <p><a href="https://myshikum.mod.gov.il/universalRequest/1/5">לפנות למחלקת הרווחה</a></p></div>
  <h2>שחרור מבית החולים</h2>
  <p>הכנה לשגרה הביתית החדשה.</p>
  <script>var x = 1;</script>
</main>
<footer>© אגף השיקום</footer>
</body></html>
"""


def test_parse_page_extracts_sections_without_chrome():
    page = parse_page(HTML, URL, lastmod="2026-10-21")
    assert page.title == "זכויות לדוגמה"
    assert page.description == "תיאור קצר של העמוד"
    assert page.section == "rights"
    assert page.lastmod == "2026-10-21"
    headings = [s.heading for s in page.sections]
    assert headings == ["זכויות לדוגמה", "תשלום כספי", "שחרור מבית החולים"]
    money = page.sections[1].text
    assert "2,635 ₪" in money
    full = page.full_text
    assert "הקראה קולית" not in full and "var x" not in full and "©" not in full
    assert {"text": "לפנות למחלקת הרווחה", "href": "https://myshikum.mod.gov.il/universalRequest/1/5"} in page.links


def test_read_sitemap():
    xml = "<urlset><url><loc>https://shikum.mod.gov.il/a</loc><lastmod>2026-10-21T07:02:56Z</lastmod></url></urlset>"
    assert read_sitemap(xml) == [("https://shikum.mod.gov.il/a", "2026-10-21")]


def _corpus(tmp_path: Path, extra_text: str = "") -> Path:
    pages = [
        parse_page(HTML, URL, "2026-10-21"),
        SitePage(
            url="https://shikum.mod.gov.il/transportation/car",
            path="/transportation/car",
            section="transportation",
            category="רכב ונסיעות",
            title="רכב רפואי",
            description="",
            breadcrumbs=[],
            sections=[PageSection("רכב רפואי", "מענק והלוואה לרכישת רכב רפואי." + extra_text)],
        ),
    ]
    path = tmp_path / "corpus.jsonl.gz"
    write_corpus(pages, path)
    return path


def test_corpus_roundtrip_and_site_search(tmp_path: Path):
    corpus = _corpus(tmp_path)
    assert len(load_corpus(corpus)) == 2

    kb = RightsKnowledgeBase(db_path=tmp_path / "kb.db", corpus_path=corpus)
    stats = kb.site_stats()
    assert stats["pages"] == 2 and stats["sections"] == 4

    hits = kb.search_site("תשלום אשפוז")
    assert hits and hits[0]["section"] == "תשלום כספי"
    assert hits[0]["official_url"] == URL
    assert "2,635" in hits[0]["text"]

    # Hebrew one-letter prefix is stripped for recall (לרכב -> רכב)
    assert any(h["page_title"] == "רכב רפואי" for h in kb.search_site("לרכב"))
    assert kb.search_site("רכב", category="transportation")[0]["page_title"] == "רכב רפואי"

    page = kb.get_page("/rights/injury-type/leg-amputee")
    assert page and page["title"] == "זכויות לדוגמה" and len(page["sections"]) == 3
    assert kb.get_page("רכב רפואי")["official_url"].endswith("/transportation/car")
    assert kb.get_page("לא קיים בכלל") is None
    assert [p["title"] for p in kb.list_pages("rights")] == ["זכויות לדוגמה"]


def test_index_reloads_when_corpus_changes(tmp_path: Path):
    corpus = _corpus(tmp_path)
    db = tmp_path / "kb.db"
    RightsKnowledgeBase(db_path=db, corpus_path=corpus)
    _corpus(tmp_path, extra_text=" מילהחדשהייחודית")
    kb = RightsKnowledgeBase(db_path=db, corpus_path=corpus)
    assert kb.search_site("מילהחדשהייחודית")
    assert kb.site_stats()["pages"] == 2


def test_skill_references(tmp_path: Path):
    pages = load_corpus(_corpus(tmp_path))
    files = write_skill_references(pages, tmp_path / "refs")
    names = sorted(f.name for f in files)
    assert names == ["rights__injury-type__leg-amputee.md", "site-index.md"]
    md = page_to_markdown(pages[0])
    assert md.startswith("# ") and URL in md
