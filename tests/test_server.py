import asyncio
from pathlib import Path

from shikum_mcp import DISCLAIMER_HE
from shikum_mcp.selectors import PortalSelectors, load_selectors
from shikum_mcp.server import (
    check_portal_selectors,
    list_public_rights_categories,
    mcp,
    parse_receipt,
    ask_public_rights,
    search_public_rights,
)


def test_mcp_exposes_all_required_and_recon_tools():
    tool_names = set(mcp._tool_manager._tools.keys())
    expected = {
        "ensure_shikum_session",
        "parse_receipt",
        "prepare_reimbursement_draft",
        "prepare_quick_medical_equipment_refund",
        "prepare_inquiry_draft",
        "prepare_add_child_draft",
        "check_daycare_eligibility_prereq",
        "check_inquiry_updates",
        "list_request_taxonomy",
        "lookup_portal_action",
        "search_public_rights",
        "ask_public_rights",
        "list_public_rights_categories",
        "check_portal_selectors",
        "submit_login_otp",
        "submit_reimbursement",
        "submit_quick_medical_equipment_refund",
        "submit_inquiry",
        "get_public_page",
        "list_public_pages",
    }
    assert expected.issubset(tool_names)


def test_search_public_rights_tool_includes_disclaimer(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_RIGHTS_DB", str(tmp_path / "test_rights.db"))
    import shikum_mcp.server as srv

    srv._rights_kb = None
    out = search_public_rights("דיור שכר דירה")
    assert out["disclaimer"] == DISCLAIMER_HE
    assert out["count"] >= 1
    assert isinstance(out["site_results"], list)
    assert isinstance(out["results"], list) and out["results"]
    assert "pages" in out["corpus"]


def test_ask_public_rights_returns_citable_context(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_RIGHTS_DB", str(tmp_path / "test_ask.db"))
    import shikum_mcp.server as srv

    srv._rights_kb = None
    out = ask_public_rights("מענק ביגוד", k=3)
    assert out["retrieval"] == "keyword" and out["semantic_index"] == "unavailable"
    assert out["context"].startswith("[1] ")
    assert len(out["sources"]) == 3 and out["sources"][0]["url"].startswith("https://shikum.mod.gov.il/")
    assert "hits" not in out


def test_list_public_rights_categories_tool(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_RIGHTS_DB", str(tmp_path / "test_cats.db"))
    import shikum_mcp.server as srv

    srv._rights_kb = None
    out = list_public_rights_categories()
    assert out["disclaimer"] == DISCLAIMER_HE
    assert out["total_entries"] >= 20
    assert "הבראה" in out["categories"]
    assert "דיור" in out["categories"]
    assert sum(out["counts"].values()) == out["total_entries"]


def test_check_portal_selectors_tool_delegates_read_only(monkeypatch):
    import shikum_mcp.server as srv

    called_urls: list[str | None] = []

    class _FakeBrowser:
        async def diagnose_selectors(self, url: str | None = None):
            called_urls.append(url)
            return {
                "page_url": url or "https://myshikum.mod.gov.il/",
                "read_only": True,
                "submitted": False,
                "logged_in": True,
                "summary": {"matched_groups": ["logged_in_indicators"], "unmatched_groups": []},
                "groups": {},
                "disclaimer": DISCLAIMER_HE,
            }

    monkeypatch.setattr(srv, "_browser_manager", _FakeBrowser())
    out = asyncio.run(check_portal_selectors())
    assert out["read_only"] is True
    assert out["submitted"] is False
    assert out["disclaimer"] == DISCLAIMER_HE
    assert called_urls == [None]


def test_parse_receipt_tool_includes_disclaimer(tmp_path: Path):
    f = tmp_path / "sample.txt"
    f.write_text('מרפאת שיקום\nתאריך: 01/06/2026\nסה"כ לתשלום: 220 ש"ח\n', encoding="utf-8")
    out = parse_receipt(str(f))
    assert out["disclaimer"] == DISCLAIMER_HE
    assert out["amount"] == 220.0


def test_safety_denylists_cannot_be_overridden(tmp_path: Path, monkeypatch):
    override = tmp_path / "selectors.json"
    override.write_text(
        '{"submit_button_denylist": [], "id_number_field_denylist": []}',
        encoding="utf-8",
    )
    monkeypatch.setenv("SHIKUM_SELECTORS_FILE", str(override))
    sel = load_selectors()
    assert sel.submit_button_denylist == PortalSelectors().submit_button_denylist
    assert sel.id_number_field_denylist == PortalSelectors().id_number_field_denylist
    assert "button[aria-label='שליחת הבקשה']" in sel.submit_button_denylist
    assert "input[placeholder*='תעודת זהות']" in sel.id_number_field_denylist
