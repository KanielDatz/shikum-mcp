from pathlib import Path

from shikum_mcp.rights_db import (
    SEED_PUBLIC_RIGHTS,
    PublicRightEntry,
    RightsKnowledgeBase,
)


def test_rights_kb_seeds_and_searches_hebrew(tmp_path: Path):
    kb = RightsKnowledgeBase(db_path=tmp_path / "rights.db")

    hotels_res = kb.search("הבראה מלונות")
    assert len(hotels_res) >= 1
    assert any(r["slug"] == "convalescence-hotels" for r in hotels_res)
    assert any(r["official_url"] == "https://shikum.mod.gov.il/medical" for r in hotels_res)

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


def test_seed_public_rights_breadth_and_zero_phi_urls(tmp_path: Path):
    assert 20 <= len(SEED_PUBLIC_RIGHTS) <= 25
    slugs = [e.slug for e in SEED_PUBLIC_RIGHTS]
    assert len(slugs) == len(set(slugs))
    assert all(e.official_url.startswith("https://shikum.mod.gov.il/") for e in SEED_PUBLIC_RIGHTS)
    assert all("/benefits/" not in e.official_url for e in SEED_PUBLIC_RIGHTS)

    kb = RightsKnowledgeBase(db_path=tmp_path / "rights.db")
    topic_queries = [
        ("חמי מרפא מחוץ למלון", "hot-springs-treatments"),
        ("פסוריאזיס אסתמה", "psoriasis-asthma-convalescence"),
        ("פסיכותרפיה טיפולים נפשיים", "mental-health-psychotherapy"),
        ("פיזיותרפיה הידרותרפיה", "physiotherapy-hydrotherapy-complementary"),
        ("מדרסים אופטיקה שמיעה", "medical-equipment-orthopedics"),
        ("טיפולי שיניים", "dental-treatments"),
        ("הכשרה מקצועית הסבה", "vocational-training"),
        ("עסק עצמאי תעסוקתי", "employment-rehabilitation"),
        ("שכר דירה חוזה שכירות", "rent-assistance"),
        ("משכנתא התאמת דיור", "housing-and-rent"),
        ("רכב רפואי הלוואה עומדת", "medical-vehicle-mobility"),
        ('תגמול טיפול רפואי תט"ר', "living-allowances-general"),
        ("מענקים שנתיים ציוד ביתי ביגוד", "annual-grants-household-clothing"),
        ("מעון צהרון קייטנה", "daycare-kindergarten-reimbursement"),
        ("בני משפחה הורים ילדים", "family-parents-children-support"),
    ]
    for query, expected_slug in topic_queries:
        results = kb.search(query)
        assert any(r["slug"] == expected_slug for r in results), (
            f"Expected slug {expected_slug!r} for query {query!r}, got {[r['slug'] for r in results]}"
        )


def test_list_categories_and_counts(tmp_path: Path):
    kb = RightsKnowledgeBase(db_path=tmp_path / "rights.db")
    categories = kb.list_categories()
    counts = kb.category_counts()

    assert categories == sorted(set(categories))
    assert len(categories) >= 10
    assert set(counts.keys()) == set(categories)
    assert sum(counts.values()) == len(SEED_PUBLIC_RIGHTS)


def test_idempotent_upgrade_preserves_custom_synced_pages(tmp_path: Path):
    db_file = tmp_path / "upgrade_rights.db"
    kb = RightsKnowledgeBase(db_path=db_file)

    # Simulate an older DB that has only a subset of seed entries + a custom synced page
    custom_entry = PublicRightEntry(
        slug="custom-synced-guide",
        title="מדריך פומבי מסונכרן מותאם אישית",
        category="מידע פומבי",
        summary="עמוד פומבי שסונכרן מקומית מהאתר הרשמי.",
        eligibility_criteria="כללי.",
        required_documents="ראה עמוד רשמי.",
        official_url="https://shikum.mod.gov.il/custom-synced-guide",
    )
    kb.upsert_entries([custom_entry])

    # Remove some seed entries to simulate an older DB before upgrade
    with kb._connect() as conn:
        conn.execute("DELETE FROM rights WHERE slug IN ('dental-treatments', 'rent-assistance')")
        conn.commit()

    # Re-initializing RightsKnowledgeBase should detect missing seed slugs and restore them
    # WITHOUT losing custom-synced-guide
    upgraded_kb = RightsKnowledgeBase(db_path=db_file)

    assert any(r["slug"] == "dental-treatments" for r in upgraded_kb.search("שיניים"))
    assert any(r["slug"] == "rent-assistance" for r in upgraded_kb.search("שכר דירה"))
    assert any(r["slug"] == "custom-synced-guide" for r in upgraded_kb.search("מסונכרן"))

    # Repeated upsert_entries is idempotent (no duplicates)
    upgraded_kb.upsert_entries(SEED_PUBLIC_RIGHTS)
    counts = upgraded_kb.category_counts()
    assert sum(counts.values()) == len(SEED_PUBLIC_RIGHTS) + 1
