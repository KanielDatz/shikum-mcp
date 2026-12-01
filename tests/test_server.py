from pathlib import Path

from shikum_mcp import DISCLAIMER_HE
from shikum_mcp.selectors import PortalSelectors, load_selectors
from shikum_mcp.server import mcp, parse_receipt, search_public_rights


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


def test_search_public_rights_tool_includes_disclaimer(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_RIGHTS_DB", str(tmp_path / "test_rights.db"))
    import shikum_mcp.server as srv

    srv._rights_kb = None
    out = search_public_rights("דיור שכר דירה")
    assert out["disclaimer"] == DISCLAIMER_HE
    assert out["count"] >= 1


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
