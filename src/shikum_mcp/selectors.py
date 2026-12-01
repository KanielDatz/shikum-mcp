"""Centralized selectors & portal URLs for shikum.mod.gov.il.

Provides an interactive local Playwright inspector/recorder CLI (`shikum-mcp-inspect`)
so contributors can rapidly verify or update CSS/ARIA selectors when the portal UI changes.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path


PORTAL_BASE_URL = "https://shikum.mod.gov.il"
PERSONAL_AREA_URL = "https://shikum.mod.gov.il/personal-area"
REIMBURSEMENT_URL = "https://shikum.mod.gov.il/personal-area/reimbursements"
INQUIRY_URL = "https://shikum.mod.gov.il/personal-area/inquiries"


@dataclass(frozen=True)
class PortalSelectors:
    """CSS/ARIA selector candidates for the Shikum personal portal.

    Each field holds ordered fallback selectors so minor DOM updates are resilient.
    Users can override any selector locally via `SHIKUM_SELECTORS_FILE` (JSON).
    """

    # Indicators that the user is already authenticated in the personal area
    logged_in_indicators: tuple[str, ...] = (
        "button:has-text('התנתקות')",
        "a:has-text('התנתקות')",
        "button:has-text('יציאה')",
        "[data-testid='user-menu']",
        ".personal-area-dashboard",
    )

    # Indicators that the page is awaiting manual login / National ID / SMS OTP
    login_page_indicators: tuple[str, ...] = (
        "text=הזדהות לאומית",
        "text=כניסה לאזור האישי",
        "input[name*='otp' i]",
        "input[autocomplete='one-time-code']",
        "button:has-text('שלח קוד')",
    )

    # Reimbursement form selectors (draft fill ONLY)
    reimbursement_category: tuple[str, ...] = (
        "select[name*='category' i]",
        "mat-select[formcontrolname*='category' i]",
        "mat-select[aria-label*='קטגוריה']",
        "mat-select[aria-label*='סוג החזר']",
        "[role='combobox'][aria-label*='קטגוריה']",
        "[role='combobox'][aria-label*='סוג החזר']",
        "[aria-label*='קטגוריה']",
        "[aria-label*='סוג החזר']",
        "[data-testid='reimbursement-category']",
    )
    reimbursement_amount: tuple[str, ...] = (
        "input[name*='amount' i]",
        "input[aria-label*='סכום']",
        "input[placeholder*='סכום']",
        "[data-testid='reimbursement-amount']",
    )
    reimbursement_date: tuple[str, ...] = (
        "input[type='date']",
        "input[name*='date' i]",
        "input[aria-label*='תאריך']",
        "input[placeholder*='תאריך']",
    )
    reimbursement_notes: tuple[str, ...] = (
        "textarea[name*='note' i]",
        "textarea[name*='comment' i]",
        "textarea[aria-label*='הערות']",
        "textarea",
    )
    reimbursement_file_input: tuple[str, ...] = (
        "input[type='file']",
    )

    # Inquiry form selectors (draft fill ONLY)
    inquiry_subject: tuple[str, ...] = (
        "input[name*='subject' i]",
        "input[aria-label*='נושא']",
        "input[placeholder*='נושא']",
    )
    inquiry_category: tuple[str, ...] = (
        "select[name*='category' i]",
        "mat-select[formcontrolname*='category' i]",
        "mat-select[aria-label*='תחום']",
        "mat-select[aria-label*='נושא פנייה']",
        "[role='combobox'][aria-label*='תחום']",
        "[role='combobox'][aria-label*='נושא פנייה']",
        "[aria-label*='תחום']",
        "[aria-label*='נושא פנייה']",
    )
    inquiry_body: tuple[str, ...] = (
        "textarea[name*='body' i]",
        "textarea[name*='message' i]",
        "textarea[aria-label*='תוכן']",
        "textarea",
    )
    inquiry_file_input: tuple[str, ...] = (
        "input[type='file']",
    )

    # HARD SAFETY DENYLIST: These buttons must NEVER be clicked automatically.
    submit_button_denylist: tuple[str, ...] = field(
        default=(
            "button[type='submit']",
            "input[type='submit']",
            "button:has-text('שלח')",
            "button:has-text('שליחה')",
            "button:has-text('הגש')",
            "button:has-text('אישור ושליחה')",
        )
    )


def load_selectors() -> PortalSelectors:
    """Load default selectors, optionally overlaid from SHIKUM_SELECTORS_FILE."""
    default = PortalSelectors()
    override_path = os.environ.get("SHIKUM_SELECTORS_FILE", "").strip()
    if not override_path:
        return default
    path = Path(override_path).expanduser()
    if not path.exists():
        return default
    data = json.loads(path.read_text(encoding="utf-8"))
    merged = asdict(default)
    for key, val in data.items():
        if key in merged and key != "submit_button_denylist":
            if isinstance(val, list):
                merged[key] = tuple(str(x) for x in val)
    return PortalSelectors(**merged)


def run_inspector_cli(argv: list[str] | None = None) -> int:
    """Launch Playwright codegen/inspector or run read-only selector diagnostics locally."""
    parser = argparse.ArgumentParser(
        prog="shikum-mcp-inspect",
        description="Inspect, record, or diagnose CSS/ARIA selectors on shikum.mod.gov.il locally.",
    )
    parser.add_argument(
        "--url",
        default=PERSONAL_AREA_URL,
        help="Portal URL to open in Playwright Inspector or diagnose (default: personal area).",
    )
    parser.add_argument(
        "--dump-defaults",
        action="store_true",
        help="Print default selectors JSON to stdout and exit.",
    )
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="Open the local persistent Chromium profile and check which selectors match (read-only).",
    )
    args = parser.parse_args(argv)

    if args.dump_defaults:
        print(json.dumps(asdict(load_selectors()), ensure_ascii=False, indent=2))
        return 0

    if args.diagnose:
        import asyncio
        from shikum_mcp.browser import ShikumBrowserManager

        async def _run_diag() -> dict:
            mgr = ShikumBrowserManager()
            try:
                return await mgr.diagnose_selectors(url=args.url)
            finally:
                await mgr.close()

        report = asyncio.run(_run_diag())
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(
        "Opening Playwright Inspector locally. Complete login manually if needed, "
        "then hover/pick elements to copy selectors into your local SHIKUM_SELECTORS_FILE."
    )
    cmd = [sys.executable, "-m", "playwright", "codegen", args.url]
    return subprocess.call(cmd)
