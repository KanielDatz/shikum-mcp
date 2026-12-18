"""FastMCP stdio server for shikum-mcp (Local-First, Zero-PHI, unattended login and submit).

Mapped against the verified React + Material-UI personal portal (`myshikum.mod.gov.il`)
and Azure AD B2C human-in-the-loop sign-in (`login.myshikum.mod.gov.il`).
"""

from __future__ import annotations

import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # pragma: no cover - fallback for mcp < 2.0
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from shikum_mcp import DISCLAIMER_HE, __version__
from shikum_mcp.browser import ShikumBrowserManager
from shikum_mcp.portal_map import (
    TECH_STACK,
    lookup_portal_action as _lookup_portal_action,
    search_taxonomy as _search_taxonomy,
)
from shikum_mcp.receipt_parser import parse_receipt as _parse_receipt
from shikum_mcp.rights_db import RightsKnowledgeBase

mcp = _MCPServer(
    "shikum-mcp",
    instructions=(
        f"{DISCLAIMER_HE}\n"
        "Local-first, privacy-first MCP server for myshikum.mod.gov.il & shikum.mod.gov.il. "
        "LOGIN: ensure_shikum_session fills the account holder's ID and phone/email from local "
        "configuration and requests a one-time code; when it returns status 'otp_required', ask "
        "the account holder for the code and pass it to submit_login_otp. Never ask for or repeat "
        "the ID number in chat. SENDING: submit_reimbursement, submit_quick_medical_equipment_refund "
        "and submit_inquiry first fill the form and return a screenshot (status "
        "'awaiting_confirmation'); show it to the account holder and only after they approve call "
        "the same tool again with confirm=True to send. prepare_* tools only fill a draft. Identical receipts are not sent twice unless "
        "allow_duplicate=True. Never fill a spouse's or child's ID number. "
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
    """Log in to myshikum.mod.gov.il.

    If a saved session exists, returns status 'logged_in'. Otherwise fills the ID number and
    phone/email configured locally (SHIKUM_ID_NUMBER, SHIKUM_LOGIN_PHONE or SHIKUM_LOGIN_EMAIL),
    requests the one-time code and returns status 'otp_required' with a masked destination.
    Then call submit_login_otp with the code. Credentials are never returned.
    """
    return await _get_browser().ensure_session(wait_timeout_seconds=wait_timeout_seconds)


@mcp.tool()
async def submit_login_otp(code: str) -> dict[str, Any]:
    """Complete login with the one-time code (4-8 digits) sent by SMS or email.

    Call after ensure_shikum_session (or any submit_* tool) returned status 'otp_required'.
    """
    return await _get_browser().submit_login_otp(code)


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
    subcategory: str = "",
    attachment_type: str = "חשבונית מס / קבלה",
) -> dict[str, Any]:
    """Fill a reimbursement draft on myshikum.mod.gov.il/reimbursements and STOP before submission.

    Selects topic/subtopic by visible text, fills `#request-note` (respecting the 500-char limit),
    clicks the attachment category chip ('חשבונית מס / קבלה', 'המלצת רופא', or 'אחר'),
    attaches the receipt file, captures a local screenshot, and NEVER clicks 'שליחת הבקשה'.
    """
    draft = await _get_browser().prepare_reimbursement_draft(
        file_path=file_path,
        category=category,
        amount=amount,
        date=date,
        notes=notes,
        subcategory=subcategory,
        attachment_type=attachment_type,
    )
    return draft.to_dict()


def _confirmation_gate(result: dict[str, Any], confirm: bool) -> dict[str, Any]:
    """Mark an unconfirmed fill as waiting for the account holder's go-ahead."""
    if not confirm and result.get("status") == "draft_ready_awaiting_manual_submit":
        result["status"] = "awaiting_confirmation"
        result["message"] = (
            "הטופס מולא ולא נשלח. הצג לבעל החשבון את צילום המסך והפרטים, ואם אישר "
            "קרא שוב לאותו כלי עם אותם פרמטרים ו-confirm=True."
        )
        result["manual_steps_required"] = ["אישור בעל החשבון, ואז קריאה חוזרת עם confirm=True."]
    return result


@mcp.tool()
async def submit_reimbursement(
    file_path: str,
    category: str,
    amount: float,
    date: str,
    notes: str = "",
    subcategory: str = "",
    attachment_type: str = "חשבונית מס / קבלה",
    allow_duplicate: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    """Fill a reimbursement request on myshikum.mod.gov.il/reimbursements; send it only with confirm=True.

    Two steps, because a sent request cannot be undone:
    1. Call with confirm=False (default): fills the form, returns status
       'awaiting_confirmation' and a screenshot. Show it to the account holder.
    2. After they say to send, call again with the same arguments and confirm=True.

    Pass both category (e.g. 'תרופות, ציוד וטיפול רפואי') and subcategory
    (e.g. 'ציוד ואביזרי עזר'): the form opens only after the subtopic is chosen.
    Amount and date go into the free-text note, since the form has no dedicated fields.
    The request number (format YY-NNNNNNN) may be assigned later; then check_inquiry_updates shows it.

    Fills topic/subtopic, amount/date/notes, attaches the receipt, clicks 'שליחת הבקשה' and
    waits for the portal confirmation. Returns status 'submitted' with request_number on success.
    Does not send if required fields are missing, or if the same receipt file was already sent
    (status 'duplicate_skipped') unless allow_duplicate=True. Returns 'login_required' if a
    one-time code is needed first.
    """
    result = await _get_browser().prepare_reimbursement_draft(
        file_path=file_path,
        category=category,
        amount=amount,
        date=date,
        notes=notes,
        subcategory=subcategory,
        attachment_type=attachment_type,
        submit=confirm,
        allow_duplicate=allow_duplicate,
    )
    return _confirmation_gate(result.to_dict(), confirm)


@mcp.tool()
async def submit_quick_medical_equipment_refund(
    file_path: str, allow_duplicate: bool = False, confirm: bool = False
) -> dict[str, Any]:
    """Upload a medical-equipment invoice via /refunds/medical-equipment; send only with confirm=True.

    First call without confirm returns 'awaiting_confirmation' with a screenshot; call again with
    confirm=True after the account holder approves.

    Uploads the invoice, lets the portal OCR it, steps through 'המשך', clicks the final send
    button and returns the confirmation. Duplicate receipts are skipped unless allow_duplicate=True.
    """
    result = await _get_browser().prepare_quick_medical_equipment_refund(
        file_path=file_path, submit=confirm, allow_duplicate=allow_duplicate
    )
    return _confirmation_gate(result.to_dict(), confirm)


@mcp.tool()
async def submit_inquiry(
    subject: str,
    category: str,
    body: str,
    attachment_paths: list[str] | None = None,
    subcategory: str = "",
    attachment_type: str = "אחר",
    confirm: bool = False,
) -> dict[str, Any]:
    """Fill an inquiry on myshikum.mod.gov.il/universalRequest/3; send only with confirm=True.

    First call without confirm returns 'awaiting_confirmation' with a screenshot; call again with
    confirm=True after the account holder approves.

    Returns status 'submitted' with request_number when the portal confirms.
    """
    result = await _get_browser().prepare_inquiry_draft(
        subject=subject,
        category=category,
        body=body,
        attachment_paths=attachment_paths or [],
        subcategory=subcategory,
        attachment_type=attachment_type,
        submit=confirm,
    )
    return _confirmation_gate(result.to_dict(), confirm)


@mcp.tool()
async def prepare_quick_medical_equipment_refund(file_path: str) -> dict[str, Any]:
    """Upload a single medical-equipment invoice to /refunds/medical-equipment OCR wizard and STOP.

    Accepts .doc, .docx, .jpg, .jpeg, .png, .pdf, .tif, .tiff (single file).
    Does NOT pre-fill amount/date because the portal runs server-side OCR; stops immediately
    and takes a screenshot so the user can review extracted fields and proceed manually.
    """
    draft = await _get_browser().prepare_quick_medical_equipment_refund(file_path=file_path)
    return draft.to_dict()


@mcp.tool()
async def prepare_inquiry_draft(
    subject: str,
    category: str,
    body: str,
    attachment_paths: list[str] | None = None,
    subcategory: str = "",
    attachment_type: str = "אחר",
) -> dict[str, Any]:
    """Fill an inquiry draft on myshikum.mod.gov.il/universalRequest/3 and STOP before submission.

    Never clicks 'שליחת הבקשה'. Captures a local verification screenshot for manual review.
    """
    draft = await _get_browser().prepare_inquiry_draft(
        subject=subject,
        category=category,
        body=body,
        attachment_paths=attachment_paths or [],
        subcategory=subcategory,
        attachment_type=attachment_type,
    )
    return draft.to_dict()


@mcp.tool()
async def prepare_add_child_draft(
    first_name: str,
    last_name: str,
    birth_date: str,
    gender: str,
) -> dict[str, Any]:
    """Prepare the add-child section on /requests/update-personal-details/8/18 (Draft-Only, No-ID Rule).

    Fills ONLY gender ('בן' or 'בת'), first_name, last_name, and birth_date.
    DELIBERATELY leaves the child's government ID number (תעודת זהות) blank for human entry
    and NEVER clicks 'המשך' or submit.
    """
    draft = await _get_browser().prepare_add_child_draft(
        first_name=first_name,
        last_name=last_name,
        birth_date=birth_date,
        gender=gender,
    )
    return draft.to_dict()


@mcp.tool()
async def check_daycare_eligibility_prereq() -> dict[str, Any]:
    """Read-only Zero-PHI check before filing daycare/kindergarten reimbursement.

    Verifies whether children appear to be registered in the personal profile before
    filing 'החזר מעון/צהרון/קייטנה/פנימייה' (a known hidden rejection prerequisite).
    Returns ONLY boolean/count status — never returns names, IDs, or personal values.
    """
    return await _get_browser().check_daycare_eligibility_prereq()


@mcp.tool()
async def check_inquiry_updates() -> dict[str, Any]:
    """Read-only tracker for https://myshikum.mod.gov.il/applies.

    Polls the inquiry status list, redacts any accidental PII, diffs (request_number, status)
    against the local gitignored snapshot, and surfaces new inquiries or status changes.
    """
    return await _get_browser().check_inquiry_updates()


@mcp.tool()
def list_request_taxonomy(
    topic: str | None = None, query: str | None = None
) -> dict[str, Any]:
    """Browse or search the verified 13-topic / ~110-subtopic universalRequest taxonomy offline.

    Also lists /reimbursements entry categories and flags known prerequisites (such as
    registering a child in personal details before daycare/kindergarten reimbursement).
    """
    out = _search_taxonomy(topic=topic, query=query)
    out["disclaimer"] = DISCLAIMER_HE
    return out


@mcp.tool()
def lookup_portal_action(query: str) -> dict[str, Any]:
    """Resolve an action to its exact myshikum.mod.gov.il route, taxonomy topic, or external GovForm.

    Clearly distinguishes in-app React routes from external GovForms (govforms.gov.il),
    MyVisit appointments (myvisit.com), and disability recognition (recognition.mod.gov.il).
    """
    out = _lookup_portal_action(query)
    out["tech_stack"] = TECH_STACK
    out["disclaimer"] = DISCLAIMER_HE
    return out


@mcp.tool()
def search_public_rights(query: str, category: str | None = None, limit: int = 8) -> dict[str, Any]:
    """Search the public shikum.mod.gov.il knowledge base (whole site, crawled locally).

    Use for any question about rights, eligibility, amounts, documents or procedures, e.g.
    'זכויות קטיעת רגל', 'רכב רפואי', 'מענק ביגוד', 'השתתפות בשכר דירה', 'הבראה'.
    `site_results` are page sections from the official site with a snippet, the section text
    and the official URL: quote them and link the URL. `results` are short curated summaries.
    Amounts change: mention `page_updated` / `crawled_at` and link the page for the current figure.
    Use get_public_page for the full text of one page.
    """
    kb = _get_rights_kb()
    if kb.semantic_status() == "not_built":
        kb.start_background_build()
    site_results = kb.search_site(query=query, category=category, limit=limit)
    results = kb.search(query=query, category=category)
    return {
        "disclaimer": DISCLAIMER_HE,
        "privacy_notice": "חיפוש מקומי במידע פומבי בלבד. אינו שומר או שולח מידע אישי או רפואי.",
        "query": query,
        "category": category,
        "count": len(site_results) + len(results),
        "site_results": site_results,
        "results": results,
        "corpus": {k: v for k, v in kb.site_stats().items() if k != "pages_by_category"},
        "semantic_index": kb.semantic_status(),
    }


@mcp.tool()
def ask_public_rights(question: str, k: int = 6, category: str | None = None) -> dict[str, Any]:
    """RAG retrieval over the public shikum.mod.gov.il site: the best passages for a question.

    Ask in natural language, Hebrew or English ('מגיע לי משהו על ביגוד?', 'help with rent').
    Returns `context`: numbered passages [1]..[k], each with title, date and official URL, and
    `sources`. Answer ONLY from the context, cite as [n], link the URL, give dates for amounts,
    and say so if the context does not answer the question.
    Retrieval is hybrid (keyword + meaning) once the local embedding index is built (it builds
    itself in the background on first use when the `rag` extra is installed), keyword-only before.
    """
    out = _get_rights_kb().retrieve(question, k=max(1, min(int(k), 15)), category=category)
    out.pop("hits", None)
    out["disclaimer"] = DISCLAIMER_HE
    out["privacy_notice"] = "חיפוש מקומי במידע פומבי בלבד. השאלה אינה נשלחת לשום שרת."
    return out


@mcp.tool()
def get_public_page(page: str) -> dict[str, Any]:
    """Return the full text of one public shikum.mod.gov.il page, section by section.

    `page` may be a URL (https://shikum.mod.gov.il/rights/injury-type/leg-amputee), a path
    (/rights/injury-type/leg-amputee) or part of a title ('קטיעת רגל').
    Injury-type guides live under /rights/injury-type/: head, mental, visual-impairment,
    arm-amputee, leg-amputee, paralysis, burns, hearing-impairment.
    """
    found = _get_rights_kb().get_page(page)
    if found is None:
        return {"found": False, "page": page, "hint": "נסה search_public_rights או list_public_pages."}
    found["found"] = True
    found["disclaimer"] = DISCLAIMER_HE
    return found


@mcp.tool()
def list_public_pages(category: str | None = None, limit: int = 200) -> dict[str, Any]:
    """List crawled public pages (title, URL, description), optionally by category or section.

    Sections: rights, medical, rehabilitation, payments, housing, family, transportation, study,
    recognition, groups, hotels, calculators, contactus, updates, about.
    """
    kb = _get_rights_kb()
    pages = kb.list_pages(category=category, limit=limit)
    return {"category": category, "count": len(pages), "pages": pages, "disclaimer": DISCLAIMER_HE}


@mcp.tool()
def list_public_rights_categories() -> dict[str, Any]:
    """List knowledge-base categories: crawled site pages per category plus curated entries."""
    kb = _get_rights_kb()
    counts = kb.category_counts()
    return {
        "disclaimer": DISCLAIMER_HE,
        "privacy_notice": "קטגוריות של מידע פומבי בלבד — ללא מידע אישי או רפואי.",
        "site": kb.site_stats(),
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
