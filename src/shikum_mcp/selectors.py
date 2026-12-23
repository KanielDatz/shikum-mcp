"""Centralized selectors & portal URLs for myshikum.mod.gov.il & shikum.mod.gov.il.

Verified against the live React + Material-UI (MUI) personal area (`myshikum.mod.gov.il`)
and Azure AD B2C sign-in host (`login.myshikum.mod.gov.il`).

Provides an interactive local Playwright inspector/recorder CLI (`shikum-mcp-inspect`)
and read-only selector diagnostics (`--diagnose`) so maintainers can verify or override
selectors if the portal DOM changes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from shikum_mcp.portal_map import ALLOWED_PORTAL_HOSTS, LOGIN_HOST, PUBLIC_SITE_URL

PORTAL_BASE_URL = "https://myshikum.mod.gov.il"
PERSONAL_AREA_URL = "https://myshikum.mod.gov.il/"
REIMBURSEMENT_URL = "https://myshikum.mod.gov.il/reimbursements"
QUICK_MEDICAL_EQUIPMENT_REFUND_URL = "https://myshikum.mod.gov.il/refunds/medical-equipment"
INQUIRY_URL = "https://myshikum.mod.gov.il/universalRequest/3"
APPLIES_URL = "https://myshikum.mod.gov.il/applies"
PERSONAL_DETAILS_URL = "https://myshikum.mod.gov.il/personal-details"
UPDATE_PERSONAL_DETAILS_URL = "https://myshikum.mod.gov.il/requests/update-personal-details/8/18"

# Allowed file extensions observed on /refunds/medical-equipment
QUICK_REFUND_ACCEPTED_EXTENSIONS: tuple[str, ...] = (
    ".doc",
    ".docx",
    ".jpg",
    ".jpeg",
    ".png",
    ".pdf",
    ".tif",
    ".tiff",
)

# Observed maxlength on #request-note in universalRequest / generic reimbursement flows
REQUEST_NOTE_MAX_LENGTH = 500


@dataclass(frozen=True)
class PortalSelectors:
    """CSS/ARIA selector candidates for the live React + MUI Shikum personal portal.

    Each field holds ordered fallback selectors so minor DOM updates are resilient.
    Users can override non-safety selectors locally via `SHIKUM_SELECTORS_FILE` (JSON).
    Safety denylists (`submit_button_denylist`, `id_number_field_denylist`) are immutable.
    """

    # Verified logged-in indicators on myshikum.mod.gov.il
    logged_in_indicators: tuple[str, ...] = (
        "button[aria-label='הצוות שלך']",
        "button:has-text('התנתקות')",
        "a:has-text('התנתקות')",
        "a:has-text('פרטים אישיים')",
        "button:has-text('פרטים אישיים')",
        "[data-testid='user-menu']",
    )

    # Verified login/OTP gate indicators on login.myshikum.mod.gov.il (Azure AD B2C)
    login_page_indicators: tuple[str, ...] = (
        "input[placeholder='תעודת זהות (חובה)']",
        "button:has-text('התחברות עם קוד חד פעמי')",
        "input[name*='otp' i]",
        "input[autocomplete='one-time-code']",
        "text=הזדהות לאומית",
    )

    # ---- Unattended login on login.myshikum.mod.gov.il (Azure AD B2C) ----
    # Used ONLY on the login host, with credentials read from the local machine.
    # Mapped from the live B2C_1A_PA_signin custom policy (3 screens on one URL):
    # (1) ID number -> 'התחברות עם קוד חד פעמי'; (2) phone/email radio + contact -> #continue-button;
    # (3) #verificationCode -> verify -> #continue[form='attributeVerification'].
    login_id_input: tuple[str, ...] = (
        "input[type='number'][placeholder*='תעודת זהות']",
        "input[placeholder='תעודת זהות (חובה)']",
        "input[placeholder*='תעודת זהות']",
        "input[aria-label*='תעודת זהות']",
    )
    login_otp_method_button: tuple[str, ...] = (
        "button:has-text('התחברות עם קוד חד פעמי')",
        "a:has-text('התחברות עם קוד חד פעמי')",
    )
    login_method_phone_option: tuple[str, ...] = (
        "#otp-phone",
        "input[name='otp-option'][id*='phone' i]",
        "label:has-text('נייד')",
    )
    login_method_email_option: tuple[str, ...] = (
        "#otp-email",
        "input[name='otp-option'][id*='email' i]",
        "label:has-text('דואר אלקטרוני')",
    )
    login_phone_input: tuple[str, ...] = (
        "#phone-number",
        "input[name='phone']",
        "input[autocomplete='tel']",
        "input[placeholder*='טלפון']",
    )
    login_email_input: tuple[str, ...] = (
        "#email",
        "input[type='email']",
        "input[placeholder*='דואר אלקטרוני']",
    )
    login_send_code_button: tuple[str, ...] = (
        "#continue-button",
        "button.blue.button",
    )
    # Masked (black boxes) in every screenshot when redact_screenshots is on.
    screenshot_mask: tuple[str, ...] = (
        "input[placeholder*='תעודת זהות']",
        "input[type='tel']",
        "input[type='email']",
        "input[autocomplete='tel']",
        "input[autocomplete='username']",
        "#phone-number",
        "#email",
        "#verificationCode",
        "input[id^='otp']:not([type='radio'])",
        "input[name*='idNumber' i]",
        "input[id*='idNumber' i]",
    )
    # Email flow shows four visible boxes #otp1..#otp4 (RTL: #otp1 is rightmost) and keeps
    # #verificationCode hidden; the boxes are filled digit by digit (see browser._otp_boxes).
    login_otp_input: tuple[str, ...] = (
        "#otp1",
        "#verificationCode",
        "input[aria-label='verification Code']",
        "input[autocomplete='one-time-code']",
    )
    login_verify_button: tuple[str, ...] = (
        "#continue-valid-button",
        "#DisplayControlVerification_but_verify_code",
        "button.verifyCode",
        "button[aria-label='Verify code']",
    )
    login_final_continue_button: tuple[str, ...] = (
        "#continue-valid-button",
        "#continue[form='attributeVerification']",
        "button#continue",
    )
    login_error_indicators: tuple[str, ...] = (
        "#claimVerificationServerError",
        "#fieldIncorrect",
        "#requiredFieldMissing",
        ".error.pageLevel",
        ".error_container",
        ".error.itemLevel",
        "[role='alert']",
    )

    # ---- Final submission (used ONLY by the submit_* tools) ----
    final_submit_button: tuple[str, ...] = (
        "button[aria-label='שליחת הבקשה']",
        "button:has-text('שליחת הבקשה')",
        "button:has-text('שליחת הפנייה')",
        "button:has-text('אישור ושליחה')",
    )
    wizard_next_button: tuple[str, ...] = (
        "button:has-text('המשך')",
        "button:has-text('הבא')",
    )
    # Mapped: success route is /universalRequest/{group}/{topic}/{form}/success with
    # heading 'פנייתך התקבלה בהצלחה'. That page has a SECOND 'שליחת הבקשה' (optional
    # follow-up) which must never be clicked.
    submit_success_indicators: tuple[str, ...] = (
        "text=פנייתך התקבלה בהצלחה",
        "text=התקבלה בהצלחה",
        "text=הבקשה נשלחה",
        "text=נשלחה בהצלחה",
    )
    # Only field-level MUI errors: generic [role=alert] banners (e.g. 'מעבר לתהליך מותאם')
    # are present on normal forms and must not be read as a rejection.
    form_error_indicators: tuple[str, ...] = (
        "#request-note-helper-text.Mui-error",
        "p.MuiFormHelperText-root.Mui-error",
        ".MuiFormHelperText-root.Mui-error",
    )

    # Shared universalRequest / generic reimbursement note & attachment chips
    request_note: tuple[str, ...] = (
        "#request-note",
        "textarea[placeholder*='זה המקום לפרט']",
        "textarea[name*='note' i]",
        "textarea[aria-label*='הערות']",
        "textarea",
    )
    attachment_category_chips: tuple[str, ...] = (
        "button:has-text('חשבונית מס / קבלה')",
        "button:has-text('המלצת רופא')",
        "button:has-text('אחר')",
    )

    # Quick OCR medical equipment reimbursement wizard (/refunds/medical-equipment)
    quick_medical_equipment_file_input: tuple[str, ...] = (
        "input#medical-equipment-upload",
        "input[type='file']",
    )

    # Reimbursement form selectors (draft fill ONLY; MUI + standard fallbacks)
    reimbursement_category: tuple[str, ...] = (
        "select[name*='category' i]",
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
        "#request-note",
        "textarea[placeholder*='זה המקום לפרט']",
        "textarea[name*='note' i]",
        "textarea[name*='comment' i]",
        "textarea[aria-label*='הערות']",
        "textarea",
    )
    # Hidden input that renders only after an attachment-type chip is clicked
    reimbursement_file_input: tuple[str, ...] = (
        "input[type='file'][aria-label='בחר קבצים להעלאה']",
        "input[type='file']",
    )

    # Inquiry form selectors (universalRequest /3 — draft fill ONLY)
    inquiry_subject: tuple[str, ...] = (
        "input[name*='subject' i]",
        "input[aria-label*='נושא']",
        "input[placeholder*='נושא']",
    )
    inquiry_category: tuple[str, ...] = (
        "select[name*='category' i]",
        "[role='combobox'][aria-label*='תחום']",
        "[role='combobox'][aria-label*='נושא פנייה']",
        "[aria-label*='תחום']",
        "[aria-label*='נושא פנייה']",
    )
    inquiry_body: tuple[str, ...] = (
        "#request-note",
        "textarea[placeholder*='זה המקום לפרט']",
        "textarea[name*='body' i]",
        "textarea[name*='message' i]",
        "textarea[aria-label*='תוכן']",
        "textarea",
    )
    inquiry_file_input: tuple[str, ...] = (
        "input[type='file'][aria-label='בחר קבצים להעלאה']",
        "input[type='file']",
    )

    # Add-child section inside /requests/update-personal-details/8/18
    # NOTE: Child ID number (תעודת זהות) is intentionally EXCLUDED (human entry only!)
    add_child_trigger: tuple[str, ...] = (
        "button:has-text('הוספת ילד או ילדה')",
        "text=הוספת ילד או ילדה",
    )
    add_child_first_name: tuple[str, ...] = (
        "input[name*='firstName' i]",
        "input[aria-label*='שם פרטי']",
        "input[placeholder*='שם פרטי']",
    )
    add_child_last_name: tuple[str, ...] = (
        "input[name*='lastName' i]",
        "input[aria-label*='שם משפחה']",
        "input[placeholder*='שם משפחה']",
    )
    add_child_birth_date: tuple[str, ...] = (
        "input[name*='birthDate' i]",
        "input[aria-label*='תאריך לידה']",
        "input[placeholder*='תאריך לידה']",
        "input[type='date']",
    )

    # Read-only /applies inquiry tracker row candidates
    applies_empty_indicators: tuple[str, ...] = (
        "text=אין פניות",
        "text=לא נמצאו פניות",
        "text=אין לך פניות",
        "text=לא נמצאו תוצאות",
    )
    applies_rows: tuple[str, ...] = (
        "div.MuiAccordion-heading",
        "table tbody tr",
        "[role='row']",
        ".MuiAccordion-root",
        "[data-testid*='apply']",
    )

    # Expanding one /applies inquiry (read-only): the accordion, its header button and its body.
    applies_accordion: tuple[str, ...] = (".MuiAccordion-root",)
    applies_accordion_summary: tuple[str, ...] = (
        "button.MuiAccordionSummary-root",
        ".MuiAccordionSummary-root",
    )
    applies_accordion_details: tuple[str, ...] = (
        ".MuiAccordionDetails-root",
        ".MuiCollapse-root",
    )

    # The form area for screenshots (screenshot_scope="form"): skips header, side menu, footer.
    screenshot_form_area: tuple[str, ...] = (
        "main form",
        "form",
        "main",
        "[role='main']",
        "#root .MuiContainer-root",
    )

    # Topic / sub-topic picker cards on /reimbursements and /universalRequest/3, used to list
    # the available options when a category or subcategory is not found.
    picker_options: tuple[str, ...] = (
        "button[aria-label^='נווט אל']",
        ".MuiCardActionArea-root",
        ".MuiCard-root",
        "main [role='button']",
        "main button",
    )

    # SAFETY DENYLIST #1: Submission buttons are never clicked by draft/fill helpers.
    # Only the explicit submit_* tools click `final_submit_button`.
    submit_button_denylist: tuple[str, ...] = field(
        default=(
            "button[aria-label='שליחת הבקשה']",
            "button:has-text('שליחת הבקשה')",
            "button[type='submit']",
            "input[type='submit']",
            "button:has-text('אישור ושליחה')",
            "button:has-text('אישור')",
            "button:has-text('שלח')",
            "button:has-text('שליחה')",
            "button:has-text('הגש')",
        )
    )

    # SAFETY DENYLIST #2: ID number / OTP fields are never filled by portal form helpers.
    # The account holder's own ID is entered ONLY by the login flow, ONLY on the login host.
    id_number_field_denylist: tuple[str, ...] = field(
        default=(
            "input[placeholder*='תעודת זהות']",
            "input[aria-label*='תעודת זהות']",
            "input[name*='identity' i]",
            "input[id*='identity' i]",
            "input[name*='tz' i]",
            "input[name*='otp' i]",
            "input[autocomplete='one-time-code']",
        )
    )


_IMMUTABLE_SAFETY_FIELDS = frozenset({"submit_button_denylist", "id_number_field_denylist"})


def load_selectors() -> PortalSelectors:
    """Load default selectors, optionally overlaid from SHIKUM_SELECTORS_FILE.

    Immutable safety denylists can never be weakened or cleared via overrides.
    """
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
        if key in merged and key not in _IMMUTABLE_SAFETY_FIELDS:
            if isinstance(val, list):
                merged[key] = tuple(str(x) for x in val)
    return PortalSelectors(**merged)


def run_inspector_cli(argv: list[str] | None = None) -> int:
    """Launch Playwright codegen/inspector or read-only selector diagnostics locally."""
    parser = argparse.ArgumentParser(
        prog="shikum-mcp-inspect",
        description="Inspect and record CSS/ARIA selectors on myshikum.mod.gov.il locally.",
    )
    parser.add_argument(
        "--url",
        default=PERSONAL_AREA_URL,
        help=f"Portal URL to open in Playwright Inspector (default: {PERSONAL_AREA_URL}).",
    )
    parser.add_argument(
        "--dump-defaults",
        action="store_true",
        help="Print default selectors JSON to stdout and exit.",
    )
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="Run read-only selector diagnostics against --url using the local persistent profile.",
    )
    args = parser.parse_args(argv)

    if args.dump_defaults:
        print(json.dumps(asdict(load_selectors()), ensure_ascii=False, indent=2))
        return 0

    if args.diagnose:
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
        f"Opening Playwright Inspector locally ({args.url}). Complete Azure B2C login manually "
        f"on {LOGIN_HOST} if needed, then pick elements to update SHIKUM_SELECTORS_FILE."
    )
    cmd = [sys.executable, "-m", "playwright", "codegen", args.url]
    return subprocess.call(cmd)


__all__ = [
    "ALLOWED_PORTAL_HOSTS",
    "APPLIES_URL",
    "INQUIRY_URL",
    "LOGIN_HOST",
    "PERSONAL_AREA_URL",
    "PERSONAL_DETAILS_URL",
    "PORTAL_BASE_URL",
    "PUBLIC_SITE_URL",
    "QUICK_MEDICAL_EQUIPMENT_REFUND_URL",
    "QUICK_REFUND_ACCEPTED_EXTENSIONS",
    "REIMBURSEMENT_URL",
    "REQUEST_NOTE_MAX_LENGTH",
    "UPDATE_PERSONAL_DETAILS_URL",
    "PortalSelectors",
    "load_selectors",
    "run_inspector_cli",
]
