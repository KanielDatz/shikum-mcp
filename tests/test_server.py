import asyncio
from pathlib import Path

from shikum_mcp import DISCLAIMER_HE
from shikum_mcp.selectors import PortalSelectors, load_selectors
from shikum_mcp.server import (
    check_portal_selectors,
    list_public_rights_categories,
    mcp,
    parse_receipt,
    search_public_rights,
)


def test_mcp_exposes_all_five_required_tools():
    tool_names = set(mcp._tool_manager._tools.keys())
    expected = {
        "ensure_shikum_session",
        "parse_receipt",
        "prepare_reimbursement_draft",
        "prepare_inquiry_draft",
        "search_public_rights",
    }
    assert expected.issubset(tool_names)
    assert "list_public_rights_categories" in tool_names
    assert "check_portal_selectors" in tool_names


def test_search_public_rights_tool_includes_disclaimer(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_RIGHTS_DB", str(tmp_path / "test_rights.db"))
    import shikum_mcp.server as srv

    srv._rights_kb = None
    out = search_public_rights("דיור שכר דירה")
    assert out["disclaimer"] == DISCLAIMER_HE
    assert out["count"] >= 1
    assert isinstance(out["available_categories"], list)
    assert len(out["available_categories"]) >= 10


def test_list_public_rights_categories_tool(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_RIGHTS_DB", str(tmp_path / "test_cats.db"))
    import shikum_mcp.server as srv

    srv._rights_kb = None
    out = list_public_rights_categories()
    assert out["disclaimer"] == DISCLAIMER_HE
    assert out["total_entries"] >= 18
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
                "page_url": url or "https://shikum.mod.gov.il/personal-area",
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


def test_submit_denylist_cannot_be_overridden(tmp_path: Path, monkeypatch):
    override = tmp_path / "selectors.json"
    override.write_text('{"submit_button_denylist": []}', encoding="utf-8")
    monkeypatch.setenv("SHIKUM_SELECTORS_FILE", str(override))
    sel = load_selectors()
    assert sel.submit_button_denylist == PortalSelectors().submit_button_denylist
    assert len(sel.submit_button_denylist) >= 4
