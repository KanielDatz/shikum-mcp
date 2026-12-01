"""FastMCP stdio server for shikum-mcp (Local-First, Draft-Only, Zero-PHI)."""

from __future__ import annotations

import json
import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # pragma: no cover - fallback for mcp < 2.0
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from shikum_mcp import DISCLAIMER_HE, __version__
from shikum_mcp.browser import ShikumBrowserManager
from shikum_mcp.receipt_parser import parse_receipt as _parse_receipt
from shikum_mcp.rights_db import RightsKnowledgeBase

mcp = _MCPServer(
    "shikum-mcp",
    instructions=(
        f"{DISCLAIMER_HE}\n"
        "Local-first, privacy-first MCP server. Never submit forms automatically; "
        "always prepare drafts and let the user review and click Send manually. "
        "Never ask for medical diagnoses or sensitive PHI."
    ),
)

_browser_manager: ShikumBrowserManager | None = None
_rights_kb: RightsKnowledgeBase | None = None


def _get_browser() -> ShikumBrowserManager:
    global _browser_manager
    if _browser_manager is None:
        _browser_manager = ShikumBrowserManager()
    return _browser_manager


def _get_rights_kb() -> RightsKnowledgeBase:
    global _rights_kb
    if _rights_kb is None:
        _rights_kb = RightsKnowledgeBase()
    return _rights_kb


@mcp.tool()
async def ensure_shikum_session(wait_timeout_seconds: int = 120) -> dict[str, Any]:
    """Open the Shikum personal area in a visible local Chromium window (headless=False).

    Detects an existing authenticated session or waits for the user to complete
    manual SMS / National ID authentication. Never stores or enters credentials.
    """
    return await _get_browser().ensure_session(wait_timeout_seconds=wait_timeout_seconds)


@mcp.tool()
def parse_receipt(file_path: str) -> dict[str, Any]:
    """Parse a local receipt (PDF, image, or text) 100% locally with PII/PHI redaction.

    Returns vendor, date, amount, currency, receipt_number, suggested_category,
    and redacted raw text (Israeli IDs, case numbers, phone numbers, and doctor
    names are masked before returning to the model).
    """
    parsed = _parse_receipt(file_path)
    result = parsed.to_dict()
    result["disclaimer"] = DISCLAIMER_HE
    return result


@mcp.tool()
async def prepare_reimbursement_draft(
    file_path: str,
    category: str,
    amount: float,
    date: str,
    notes: str = "",
) -> dict[str, Any]:
    """Fill the reimbursement form and attach the receipt file, then STOP before submission.

    Never clicks the final Send button. Captures a local verification screenshot
    so the user can inspect the draft and submit manually.
    """
    draft = await _get_browser().prepare_reimbursement_draft(
        file_path=file_path,
        category=category,
        amount=amount,
        date=date,
        notes=notes,
    )
    return draft.to_dict()


@mcp.tool()
async def prepare_inquiry_draft(
    subject: str,
    category: str,
    body: str,
    attachment_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Fill an inquiry form in the Shikum personal area and STOP before submission.

    Never clicks the final Send button. Captures a local verification screenshot
    for manual review and submission by the user.
    """
    draft = await _get_browser().prepare_inquiry_draft(
        subject=subject,
        category=category,
        body=body,
        attachment_paths=attachment_paths or [],
    )
    return draft.to_dict()


@mcp.tool()
def search_public_rights(query: str, category: str | None = None) -> dict[str, Any]:
    """Search the local SQLite FTS5 knowledge base of public shikum.mod.gov.il rights.

    Zero-PHI: accepts only general non-identifying eligibility topics (e.g. הבראה,
    לימודים, דיור, רכב, החזרי הוצאות) and returns public eligibility rules,
    required documents, and official shikum.mod.gov.il links.
    """
    kb = _get_rights_kb()
    results = kb.search(query=query, category=category)
    return {
        "disclaimer": DISCLAIMER_HE,
        "privacy_notice": "חיפוש זה מתבצע מקומית על מאגר זכויות פומבי בלבד ואינו שומר או שולח מידע רפואי.",
        "query": query,
        "category": category,
        "count": len(results),
        "available_categories": kb.list_categories(),
        "results": results,
    }


@mcp.tool()
def list_public_rights_categories() -> dict[str, Any]:
    """List all public rights categories available in the local SQLite FTS5 database.

    Zero-PHI: returns only public category names and entry counts stored locally.
    """
    kb = _get_rights_kb()
    counts = kb.category_counts()
    return {
        "disclaimer": DISCLAIMER_HE,
        "privacy_notice": "קטגוריות זכויות פומביות בלבד מהמאגר המקומי — ללא מידע אישי או רפואי.",
        "categories": kb.list_categories(),
        "counts": counts,
        "total_entries": sum(counts.values()),
    }


@mcp.tool()
async def check_portal_selectors(url: str | None = None) -> dict[str, Any]:
    """Read-only diagnostic: check which configured CSS/ARIA selectors match on the open portal page.

    Never modifies form inputs, never attaches files, never clicks buttons, and never submits forms.
    """
    return await _get_browser().diagnose_selectors(url=url)


def main() -> None:
    """Run the shikum-mcp server over stdio (100% local)."""
    # Print mandatory disclaimer to stderr (stdout is reserved for JSON-RPC stdio frames)
    print(f"[shikum-mcp v{__version__}] {DISCLAIMER_HE}", file=sys.stderr, flush=True)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
