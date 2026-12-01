"""Unit tests for portal_map.py (verified routes, 13-topic taxonomy, GovForms, daycare gotcha)."""

from shikum_mcp.portal_map import (
    EXTERNAL_ACTION_ROUTES,
    PERSONAL_AREA_ROUTES,
    PUBLIC_RIGHTS_URLS,
    UNIVERSAL_REQUEST_TAXONOMY,
    lookup_portal_action,
    search_taxonomy,
)


def test_taxonomy_completeness():
    assert len(UNIVERSAL_REQUEST_TAXONOMY) == 13
    total_subtopics = sum(len(v) for v in UNIVERSAL_REQUEST_TAXONOMY.values())
    assert total_subtopics >= 100
    assert "תגמולים והטבות" in UNIVERSAL_REQUEST_TAXONOMY
    assert "החזר מעון/צהרון/קייטנה/פנימייה" in UNIVERSAL_REQUEST_TAXONOMY["תגמולים והטבות"]


def test_search_taxonomy_flags_daycare_gotcha():
    out = search_taxonomy(query="מעון")
    assert out["matched_topics_count"] >= 1
    assert any("החזר מעון/צהרון/קייטנה/פנימייה" in subs for subs in out["topics"].values())
    assert len(out["warnings"]) >= 1
    assert "הוספת ילד" in out["warnings"][0]


def test_lookup_portal_action_distinguishes_in_app_vs_external_govforms():
    # External GovForm action (medical vehicle)
    car = lookup_portal_action("רכב רפואי")
    assert any("govforms.gov.il/mw/forms/medcar@Mod.gov.il" in r["url"] for r in car["external_routes"])

    # External MyVisit appointment
    appt = lookup_portal_action("זימון תור")
    assert any("myvisit.com" in r["url"] for r in appt["external_routes"])

    # In-app React route (quick OCR medical equipment refund)
    equip = lookup_portal_action("ציוד רפואי")
    assert any(
        "myshikum.mod.gov.il/refunds/medical-equipment" in r["url"] for r in equip["in_app_routes"]
    )

    # All public URLs live on official shikum.mod.gov.il
    assert all(url.startswith("https://shikum.mod.gov.il/") for url in PUBLIC_RIGHTS_URLS.values())
    assert all(
        url.startswith("https://myshikum.mod.gov.il/")
        for sec in PERSONAL_AREA_ROUTES.values()
        for url in sec.values()
    )
    assert len(EXTERNAL_ACTION_ROUTES) >= 14
