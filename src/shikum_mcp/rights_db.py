"""Local SQLite FTS5 public rights knowledge base (Phase B, Zero-PHI).

Stores only general public eligibility guides from shikum.mod.gov.il so users
can query eligibility rules, required documents, and official links locally
without ever exposing medical diagnoses or personal health information.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import urllib.request
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PublicRightEntry:
    slug: str
    title: str
    category: str
    summary: str
    eligibility_criteria: str
    required_documents: str
    official_url: str


# Curated public baseline from shikum.mod.gov.il (general public info only, zero PHI)
SEED_PUBLIC_RIGHTS: tuple[PublicRightEntry, ...] = (
    PublicRightEntry(
        slug="convalescence-hotels",
        title="ימי הבראה וחמי מרפא במלונות",
        category="הבראה",
        summary=(
            "זכאות לימי הבראה או חמי מרפא בבתי מלון מוסדרים בישראל דרך חברות התיירות "
            "הזכייניות (אשת טורס והשטיח המעופף), בהתאם לכללי אגף השיקום."
        ),
        eligibility_criteria=(
            "נקבע בהתאם לטווח אחוזי הנכות המוכרים ולסוג הזכאות הפומבי (הבראה שנתית, "
            "חמי מרפא במלון/מחוץ למלון, או זכאויות מיוחדות לפי הנחיות האגף). "
            "יש לוודא זכאות שנתית מעודכנת באזור האישי."
        ),
        required_documents="הזמנה דרך חברת התיירות הזכיינית לפי יתרת הימים באזור האישי.",
        official_url="https://shikum.mod.gov.il/benefits/convalescence",
    ),
    PublicRightEntry(
        slug="medical-reimbursements",
        title="החזר הוצאות רפואיות ותרופות",
        category="החזרי הוצאות",
        summary=(
            "הגשת קבלות להחזר הוצאות עבור תרופות, ציוד רפואי, טיפולים מוכרים ונסיעות "
            "לטיפולים דרך האזור האישי באתר אגף השיקום."
        ),
        eligibility_criteria=(
            "מותנה בהפניה או אישור מתאים בהתאם לסוג ההוצאה וכללי ההחזר הפומביים של האגף."
        ),
        required_documents=(
            "חשבונית מס / קבלה מקורית הכוללת תאריך, סכום ופירוט השירות או התרופה; "
            "הפניה/מרשם במידת הצורך."
        ),
        official_url="https://shikum.mod.gov.il/services/reimbursements",
    ),
    PublicRightEntry(
        slug="higher-education",
        title="לימודים אקדמיים, השכלה גבוהה והכשרה מקצועית",
        category="לימודים",
        summary=(
            "סיוע במימון שכר לימוד, דמי מחיה, שיעורי עזר וציוד לימודי למוסדות אקדמיים "
            "מוכרים והכשרות מקצועיות."
        ),
        eligibility_criteria=(
            "זכאות כללית לשיקום לימודי נקבעת לפי אחוזי נכות מוכרים (לרוב החל מ-20% "
            "לזכאות מלאה או מסלולים ייעודיים) ובאישור עובד/ת השיקום במחוז."
        ),
        required_documents=(
            "אישור קבלה למוסד לימודים מוכר, מערכת שעות, שובר שכר לימוד ותוכנית שיקום."
        ),
        official_url="https://shikum.mod.gov.il/benefits/education",
    ),
    PublicRightEntry(
        slug="housing-and-rent",
        title="סיוע בדיור, שכר דירה ומשכנתא",
        category="דיור",
        summary=(
            "מענקים, הלוואות וסיוע בשכר דירה או רכישת דירה ראשונה / התאמת דיור בהתאם "
            "לקריטריונים הכלליים של האגף."
        ),
        eligibility_criteria=(
            "נקבע לפי טווח אחוזי נכות מוכרים, מצב מגורים (בעלות/שכירות) וזכאויות דיור פומביות."
        ),
        required_documents=(
            "חוזה שכירות תקף או הסכם רכישה, נסח טאבו / אישור זכויות וטפסי בקשה מהאזור האישי."
        ),
        official_url="https://shikum.mod.gov.il/benefits/housing",
    ),
    PublicRightEntry(
        slug="medical-vehicle-mobility",
        title="רכב רפואי, ניידות ודמי נסיעות",
        category="רכב וניידות",
        summary=(
            "זכאות לרכב רפואי, הלוואה עומדת, מענקי החלפה, אחזקת רכב או החזר דמי ניידות "
            "ונסיעות לטיפולים."
        ),
        eligibility_criteria=(
            "נקבע לפי סף אחוזי הנכות והקריטריונים הפומביים לניידות ורכב רפואי באגף השיקום."
        ),
        required_documents=(
            "רישיון נהיגה תקף, מסמכי בעלות/רכישה או קבלות נסיעה לטיפולים."
        ),
        official_url="https://shikum.mod.gov.il/benefits/vehicle",
    ),
    PublicRightEntry(
        slug="employment-rehabilitation",
        title="שיקום תעסוקתי והסבה מקצועית",
        category="תעסוקה",
        summary=(
            "ליווי תעסוקתי, אבחון, קורסי הסבה, השמה בעבודה וסיוע בהקמת עסק עצמאי."
        ),
        eligibility_criteria=(
            "זמין לזכאים בהתאם לכללי השיקום התעסוקתי ותיאום מול עובד/ת השיקום במחוז."
        ),
        required_documents="קורות חיים, תוכנית הכשרה/עסקית במידת הצורך ופנייה באזור האישי.",
        official_url="https://shikum.mod.gov.il/benefits/employment",
    ),
    PublicRightEntry(
        slug="travel-reimbursement-treatments",
        title="החזר נסיעות וחניה לטיפולים",
        category="נסיעות",
        summary=(
            "החזר עבור נסיעות בתחבורה ציבורית, מוניות (באישור) או חניה בעת הגעה לטיפולים "
            "מוכרים וועדות."
        ),
        eligibility_criteria=(
            "מותנה בהגעה לטיפול מאושר או לזימון רשמי של האגף ובהתאם לתעריפי ההחזר הפומביים."
        ),
        required_documents="קבלות נסיעה/חניה ואישור ביקור בטיפול או הזמנה לוועדה.",
        official_url="https://shikum.mod.gov.il/services/travel-reimbursement",
    ),
)


def default_db_path() -> Path:
    custom = os.environ.get("SHIKUM_RIGHTS_DB", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (Path.cwd() / "data" / "public_rights.db").resolve()


class RightsKnowledgeBase:
    """Local SQLite FTS5 store for public Shikum eligibility information."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rights (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    eligibility_criteria TEXT NOT NULL,
                    required_documents TEXT NOT NULL,
                    official_url TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS rights_fts USING fts5(
                    title,
                    category,
                    summary,
                    eligibility_criteria,
                    required_documents,
                    content='rights',
                    content_rowid='id',
                    tokenize='unicode61'
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rights_ai AFTER INSERT ON rights BEGIN
                    INSERT INTO rights_fts(rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES (new.id, new.title, new.category, new.summary, new.eligibility_criteria, new.required_documents);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rights_ad AFTER DELETE ON rights BEGIN
                    INSERT INTO rights_fts(rights_fts, rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES ('delete', old.id, old.title, old.category, old.summary, old.eligibility_criteria, old.required_documents);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rights_au AFTER UPDATE ON rights BEGIN
                    INSERT INTO rights_fts(rights_fts, rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES ('delete', old.id, old.title, old.category, old.summary, old.eligibility_criteria, old.required_documents);
                    INSERT INTO rights_fts(rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES (new.id, new.title, new.category, new.summary, new.eligibility_criteria, new.required_documents);
                END;
                """
            )

            count = conn.execute("SELECT COUNT(*) FROM rights").fetchone()[0]
            if count == 0:
                self.upsert_entries(SEED_PUBLIC_RIGHTS, conn=conn)

    def upsert_entries(
        self,
        entries: tuple[PublicRightEntry, ...] | list[PublicRightEntry],
        conn: sqlite3.Connection | None = None,
    ) -> int:
        own = conn is None
        c = conn or self._connect()
        try:
            for e in entries:
                c.execute(
                    """
                    INSERT INTO rights (slug, title, category, summary, eligibility_criteria, required_documents, official_url)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        title=excluded.title,
                        category=excluded.category,
                        summary=excluded.summary,
                        eligibility_criteria=excluded.eligibility_criteria,
                        required_documents=excluded.required_documents,
                        official_url=excluded.official_url
                    """,
                    (
                        e.slug,
                        e.title,
                        e.category,
                        e.summary,
                        e.eligibility_criteria,
                        e.required_documents,
                        e.official_url,
                    ),
                )
            if own:
                c.commit()
            return len(entries)
        finally:
            if own:
                c.close()

    def search(
        self, query: str, category: str | None = None, limit: int = 8
    ) -> list[dict[str, Any]]:
        """Search the local public rights SQLite FTS5 database."""
        clean_q = re.sub(r"[^\w\u0590-\u05FF\s]", " ", query).strip()
        tokens = [t for t in clean_q.split() if len(t) >= 2]

        with self._connect() as conn:
            rows: list[sqlite3.Row] = []
            if tokens:
                fts_expr = " OR ".join(f'"{t}"*' for t in tokens)
                sql = """
                    SELECT r.slug, r.title, r.category, r.summary,
                           r.eligibility_criteria, r.required_documents, r.official_url
                    FROM rights_fts f
                    JOIN rights r ON r.id = f.rowid
                    WHERE rights_fts MATCH ?
                """
                params: list[Any] = [fts_expr]
                if category:
                    sql += " AND r.category LIKE ?"
                    params.append(f"%{category}%")
                sql += " ORDER BY bm25(rights_fts) LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()

            # Fallback substring search for Hebrew inflections / prefixes (e.g. להבראה -> הבראה)
            if not rows:
                like_clauses: list[str] = []
                params = []
                search_terms = tokens or ([clean_q] if clean_q else [])
                for term in search_terms:
                    # Strip common Hebrew single-letter prefixes (ב/ה/ו/כ/ל/מ/ש) for recall
                    stem = term[1:] if len(term) >= 4 and term[0] in "בהוכלמש" else term
                    like_clauses.append(
                        "(title LIKE ? OR category LIKE ? OR summary LIKE ? OR eligibility_criteria LIKE ? OR required_documents LIKE ?)"
                    )
                    pat = f"%{stem}%"
                    params.extend([pat, pat, pat, pat, pat])

                sql = """
                    SELECT slug, title, category, summary,
                           eligibility_criteria, required_documents, official_url
                    FROM rights
                """
                where_parts: list[str] = []
                if like_clauses:
                    where_parts.append("(" + " OR ".join(like_clauses) + ")")
                if category:
                    where_parts.append("category LIKE ?")
                    params.append(f"%{category}%")
                if where_parts:
                    sql += " WHERE " + " AND ".join(where_parts)
                sql += " LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()

            return [dict(r) for r in rows]


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self.title = ""
        self._in_title = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip = True
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip = False
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._in_title:
            self.title += text
        else:
            self.parts.append(text)


def sync_public_urls(urls: list[str], db_path: Path | None = None) -> int:
    """Fetch public shikum.mod.gov.il pages and index them into the local FTS5 database."""
    kb = RightsKnowledgeBase(db_path=db_path)
    entries: list[PublicRightEntry] = []
    for url in urls:
        if not url.startswith("https://shikum.mod.gov.il/"):
            raise ValueError(f"Only public shikum.mod.gov.il URLs are allowed: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "shikum-mcp-public-indexer/0.1"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        parser = _TextExtractor()
        parser.feed(html)
        slug = re.sub(r"[^a-zA-Z0-9\-]+", "-", url.replace("https://shikum.mod.gov.il/", "")).strip("-") or "home"
        body_text = " ".join(parser.parts)[:4000]
        entries.append(
            PublicRightEntry(
                slug=slug,
                title=parser.title or slug,
                category="מידע פומבי",
                summary=body_text[:600],
                eligibility_criteria=body_text[600:2000] or body_text[:600],
                required_documents="ראה פירוט מלא בעמוד הרשמי של אגף השיקום.",
                official_url=url,
            )
        )
    return kb.upsert_entries(entries)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="shikum-mcp-sync-rights",
        description="Initialize or sync the local SQLite FTS5 public rights database.",
    )
    parser.add_argument("--db", help="Path to SQLite database file.")
    parser.add_argument("--url", action="append", default=[], help="Public shikum.mod.gov.il URL to fetch & index.")
    parser.add_argument("--query", help="Run a test search query against the local DB.")
    args = parser.parse_args(argv)

    db_path = Path(args.db).expanduser().resolve() if args.db else default_db_path()
    kb = RightsKnowledgeBase(db_path=db_path)
    if args.url:
        count = sync_public_urls(args.url, db_path=db_path)
        print(f"Indexed {count} public page(s) into {db_path}")
    if args.query:
        results = kb.search(args.query)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    elif not args.url:
        print(f"Local public rights DB ready at {db_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
