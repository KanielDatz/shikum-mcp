"""Local Playwright persistent-context browser manager (Human-in-the-Loop, Draft-Only).

Verified against the live React + Material-UI personal area (`myshikum.mod.gov.il`)
and Azure AD B2C login host (`login.myshikum.mod.gov.il`).

Non-negotiable guardrails enforced in code:
1. Always runs visibly (`headless=False`) using a local `.browser_profile/` directory.
2. Never stores or enters user credentials, passwords, or SMS OTP codes.
3. HARD RULE: Never auto-fills ANY government ID number (`תעודת זהות` / `identityNumber`)
   into any input (login, spouse, child, or any other person).
4. Never clicks any final "שליחת הבקשה" / "שלח" / "אישור" / submit button — fills drafts,
   attaches files, saves a local verification screenshot, and hands control back to the user.
5. Never selects MUI accordions by duplicate `id='panel1a-header'` — always uses visible text.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from shikum_mcp import DISCLAIMER_HE
from shikum_mcp.portal_map import (
    ALLOWED_PORTAL_HOSTS,
    DAYCARE_GOTCHA_WARNING,
    LOGIN_HOST,
    mentions_daycare_gotcha,
)
from shikum_mcp.redaction import redact_text
from shikum_mcp.selectors import (
    APPLIES_URL,
    INQUIRY_URL,
    PERSONAL_AREA_URL,
    QUICK_MEDICAL_EQUIPMENT_REFUND_URL,
    QUICK_REFUND_ACCEPTED_EXTENSIONS,
    REIMBURSEMENT_URL,
    REQUEST_NOTE_MAX_LENGTH,
    UPDATE_PERSONAL_DETAILS_URL,
    PortalSelectors,
    load_selectors,
)

# Text / aria-label tokens that identify final submission buttons — NEVER clicked automatically.
_SUBMIT_TEXT_DENYLIST: tuple[str, ...] = (
    "שליחת הבקשה",
    "אישור ושליחה",
    "אישור",
    "שליחה",
    "שלח",
    "הגש",
)

# Tokens identifying government ID number or OTP inputs — NEVER auto-filled.
_ID_OR_OTP_TOKENS: tuple[str, ...] = (
    "תעודת זהות",
    "ת.ז",
    'ת"ז',
    "ת״ז",
    "identitynumber",
    "identity_number",
    "identity-number",
    "idnumber",
    "id_number",
    "one-time-code",
    "otp",
)

# Status keywords observed on https://myshikum.mod.gov.il/applies
_KNOWN_APPLIES_STATUSES: tuple[str, ...] = (
    "התקבל מענה מהגורם המקצועי",
    "בהמתנה לטיפול",
    "בטיפול",
    "טופל",
    "הסתיימות",
    "סגור",
    "אושר",
    "נדחה",
)


def _is_submit_like_element(info: dict[str, str]) -> bool:
    """Return True if element metadata indicates a submit button (must never be clicked)."""
    tag = info.get("tag", "").lower()
    el_type = info.get("type", "").lower()
    text = info.get("text", "").strip()
    aria_label = info.get("aria_label", "").strip()
    combined = f"{text} {aria_label}".strip()
    if el_type == "submit":
        return True
    if tag in {"button", "input"} or info.get("role", "").lower() == "button":
        if any(tok in combined for tok in _SUBMIT_TEXT_DENYLIST):
            return True
    return False


def _is_id_or_otp_field(info: dict[str, str]) -> bool:
    """Return True if element metadata looks like a government ID number or OTP input.

    HARD RULE: Never auto-fill a government ID number (user, spouse, child, anyone) or OTP.
    """
    haystack = " ".join(
        [
            info.get("name", ""),
            info.get("id", ""),
            info.get("placeholder", ""),
            info.get("aria_label", ""),
            info.get("autocomplete", ""),
        ]
    ).lower()
    if any(tok in haystack for tok in _ID_OR_OTP_TOKENS):
        return True
    # Also guard exact short 'tz' / 'identity' field names
    name = info.get("name", "").lower()
    el_id = info.get("id", "").lower()
    if "identity" in name or "identity" in el_id or name in {"tz", "id", "idnum"}:
        return True
    return False


def _is_allowed_portal_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_PORTAL_HOSTS


def _default_profile_dir() -> Path:
    custom = os.environ.get("SHIKUM_BROWSER_PROFILE", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (Path.cwd() / ".browser_profile").resolve()


def _default_screenshot_dir() -> Path:
    custom = os.environ.get("SHIKUM_SCREENSHOT_DIR", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (Path.cwd() / ".draft_screenshots").resolve()


def _default_state_dir() -> Path:
    custom = os.environ.get("SHIKUM_STATE_DIR", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (Path.cwd() / ".shikum_state").resolve()


@dataclass
class DraftResult:
    """Structured result returned after preparing a draft (NEVER submitted)."""

    status: str
    submitted: bool
    message: str
    page_url: str
    filled_fields: dict[str, Any]
    missing_fields: list[str]
    screenshot_path: str | None
    warnings: list[str] = field(default_factory=list)
    manual_steps_required: list[str] = field(default_factory=list)
    disclaimer: str = DISCLAIMER_HE

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ShikumBrowserManager:
    """Manages a single local visible Playwright persistent browser context."""

    def __init__(
        self,
        profile_dir: Path | None = None,
        screenshot_dir: Path | None = None,
        state_dir: Path | None = None,
        selectors: PortalSelectors | None = None,
    ) -> None:
        self.profile_dir = profile_dir or _default_profile_dir()
        self.screenshot_dir = screenshot_dir or _default_screenshot_dir()
        self.state_dir = state_dir or _default_state_dir()
        self.selectors = selectors or load_selectors()
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None

    async def _ensure_context(self) -> Any:
        if self._context is not None and self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                pass

        from playwright.async_api import async_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

        if self._pw is None:
            self._pw = await async_playwright().start()

        # Non-negotiable: ALWAYS visible (headless=False) for Human-in-the-Loop login & review.
        self._context = await self._pw.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=False,
            locale="he-IL",
            viewport={"width": 1280, "height": 900},
        )
        self._page = (
            self._context.pages[0]
            if self._context.pages
            else await self._context.new_page()
        )
        return self._page

    async def _first_visible(self, page: Any, candidates: tuple[str, ...]) -> Any | None:
        for selector in candidates:
            loc = page.locator(selector).first
            try:
                if await loc.count() > 0 and await loc.is_visible():
                    return loc
            except Exception:
                continue
        return None

    async def _is_on_login_page(self, page: Any) -> bool:
        host = (urlparse(str(getattr(page, "url", ""))).hostname or "").lower()
        if host == LOGIN_HOST:
            return True
        indicator = await self._first_visible(page, self.selectors.login_page_indicators)
        return indicator is not None

    async def _is_logged_in(self, page: Any) -> bool:
        host = (urlparse(str(getattr(page, "url", ""))).hostname or "").lower()
        if host == LOGIN_HOST:
            return False
        indicator = await self._first_visible(page, self.selectors.logged_in_indicators)
        return indicator is not None

    async def _save_screenshot(self, page: Any, prefix: str) -> str:
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self.screenshot_dir / f"{prefix}_{ts}.png"
        await page.screenshot(path=str(path), full_page=True)
        return str(path)

    async def ensure_session(self, wait_timeout_seconds: int = 120) -> dict[str, Any]:
        """Open myshikum.mod.gov.il visibly and verify or wait for manual Azure B2C SMS login.

        HARD RULE: Never enters ID number or OTP; waits for the account holder to authenticate
        manually on login.myshikum.mod.gov.il and land back on myshikum.mod.gov.il.
        """
        page = await self._ensure_context()
        await page.goto(PERSONAL_AREA_URL, wait_until="domcontentloaded", timeout=30_000)

        if await self._is_logged_in(page):
            return {
                "authenticated": True,
                "url": page.url,
                "message": "מחובר לאזור האישי של אגף השיקום (myshikum.mod.gov.il).",
                "disclaimer": DISCLAIMER_HE,
            }

        deadline_ms = max(5, wait_timeout_seconds) * 1000
        step_ms = 2000
        elapsed = 0
        while elapsed < deadline_ms:
            if await self._is_logged_in(page):
                return {
                    "authenticated": True,
                    "url": page.url,
                    "message": "ההזדהות הידנית (ת\"ז + SMS OTP) הושלמה בהצלחה. הסשן המקומי פעיל.",
                    "disclaimer": DISCLAIMER_HE,
                }
            await page.wait_for_timeout(step_ms)
            elapsed += step_ms

        return {
            "authenticated": False,
            "on_login_page": await self._is_on_login_page(page),
            "url": page.url,
            "message": (
                f"חלון הדפדפן פתוח וממתין להזדהות ידנית ב-{LOGIN_HOST} (ת\"ז + קוד חד פעמי ב-SMS). "
                "לאחר ההתחברות בדפדפן, הפעל שוב את הפעולה."
            ),
            "disclaimer": DISCLAIMER_HE,
        }

    async def _inspect_element(self, loc: Any) -> dict[str, str]:
        """Inspect tag, ARIA attributes, type, name/id/placeholder, and text for safety checks."""
        raw = await loc.evaluate(
            "el => ({"
            "tag: (el.tagName || '').toLowerCase(), "
            "role: (el.getAttribute && el.getAttribute('role') || '').toLowerCase(), "
            "haspopup: (el.getAttribute && el.getAttribute('aria-haspopup') || '').toLowerCase(), "
            "type: (el.getAttribute && el.getAttribute('type') || '').toLowerCase(), "
            "name: (el.getAttribute && el.getAttribute('name') || ''), "
            "id: (el.id || ''), "
            "placeholder: (el.getAttribute && el.getAttribute('placeholder') || ''), "
            "aria_label: (el.getAttribute && el.getAttribute('aria-label') || ''), "
            "autocomplete: (el.getAttribute && el.getAttribute('autocomplete') || ''), "
            "text: (el.innerText || el.textContent || '').trim()"
            "})"
        )
        if isinstance(raw, dict):
            return {
                "tag": str(raw.get("tag", "")).lower(),
                "role": str(raw.get("role", "")).lower(),
                "haspopup": str(raw.get("haspopup", "")).lower(),
                "type": str(raw.get("type", "")).lower(),
                "name": str(raw.get("name", "")),
                "id": str(raw.get("id", "")),
                "placeholder": str(raw.get("placeholder", "")),
                "aria_label": str(raw.get("aria_label", "")),
                "autocomplete": str(raw.get("autocomplete", "")),
                "text": str(raw.get("text", "")),
            }
        return {
            "tag": str(raw).lower(),
            "role": "",
            "haspopup": "",
            "type": "",
            "name": "",
            "id": "",
            "placeholder": "",
            "aria_label": "",
            "autocomplete": "",
            "text": "",
        }

    async def _click_visible_text(self, page: Any, text: str) -> bool:
        """Click a non-submit MUI button/chip/accordion/card by visible text (never #panel1a-header)."""
        clean = text.strip()
        if not clean:
            return False
        quoted = json.dumps(clean, ensure_ascii=False)
        candidates = (
            f"button:has-text({quoted})",
            f"[role='button']:has-text({quoted})",
            f"a:has-text({quoted})",
            f"label:has-text({quoted})",
            f"text={clean}",
        )
        loc = await self._first_visible(page, candidates)
        if loc is None:
            return False
        info = await self._inspect_element(loc)
        if _is_submit_like_element(info):
            return False
        await loc.click()
        return True

    async def _find_aria_option(self, page: Any, value: str) -> Any | None:
        """Locate a visible option inside an open React/MUI or ARIA listbox overlay."""
        quoted = json.dumps(value, ensure_ascii=False)
        option_candidates = (
            f"[role='option']:has-text({quoted})",
            f"li[role='option']:has-text({quoted})",
            f".MuiMenuItem-root:has-text({quoted})",
            f"[role='listbox'] [role='option']:has-text({quoted})",
            f"[role='menuitem']:has-text({quoted})",
            f"mat-option:has-text({quoted})",
            f".mat-mdc-option:has-text({quoted})",
        )
        return await self._first_visible(page, option_candidates)

    async def _select_aria_dropdown(self, page: Any, loc: Any, value: str, tag: str) -> bool:
        """Select a value from a custom MUI/ARIA combobox or listbox dropdown.

        Never presses Enter and never clicks submit buttons.
        """
        await loc.click()
        option = await self._find_aria_option(page, value)
        if option is not None:
            opt_info = await self._inspect_element(option)
            if _is_submit_like_element(opt_info):
                return False
            await option.click()
            return True

        if tag == "input":
            await loc.fill(value)
            option = await self._find_aria_option(page, value)
            if option is not None:
                opt_info = await self._inspect_element(option)
                if not _is_submit_like_element(opt_info):
                    await option.click()
            return True

        # Close unmatched popup cleanly without submitting (Escape only, NEVER Enter)
        try:
            await loc.press("Escape")
        except Exception:
            pass
        return False

    async def _fill_field(
        self,
        page: Any,
        candidates: tuple[str, ...],
        value: str,
        field_name: str,
        filled: dict[str, Any],
        missing: list[str],
    ) -> None:
        loc = await self._first_visible(page, candidates)
        if loc is None:
            missing.append(field_name)
            return

        info = await self._inspect_element(loc)
        if _is_submit_like_element(info):
            # Hard safety refusal: never click or interact with submit controls
            missing.append(field_name)
            return
        if _is_id_or_otp_field(info):
            # Hard privacy refusal: never auto-fill government ID number or OTP inputs
            missing.append(f"{field_name} (blocked_id_or_otp_field)")
            return

        tag = info["tag"]
        role = info["role"]
        haspopup = info["haspopup"]

        if tag == "select":
            try:
                await loc.select_option(label=value)
            except Exception:
                await loc.select_option(value=value)
            filled[field_name] = value
            return

        is_custom_dropdown = (
            role in {"combobox", "listbox"}
            or haspopup in {"listbox", "menu", "true"}
            or tag in {"mat-select", "p-dropdown", "ng-select"}
            or tag == "button"
        )
        if is_custom_dropdown:
            selected = await self._select_aria_dropdown(page, loc, value, tag)
            if selected:
                filled[field_name] = value
            else:
                missing.append(field_name)
            return

        await loc.fill(value)
        filled[field_name] = value

    async def _attach_files(
        self,
        page: Any,
        candidates: tuple[str, ...],
        paths: list[Path],
        attachment_chip_label: str | None = None,
    ) -> tuple[bool, bool]:
        """Optionally click a categorized attachment chip (e.g. 'חשבונית מס / קבלה'), then set input files."""
        chip_clicked = False
        if attachment_chip_label:
            chip_clicked = await self._click_visible_text(page, attachment_chip_label)

        for sel in candidates:
            loc = page.locator(sel).first
            try:
                if await loc.count() > 0:
                    payload: str | list[str] = str(paths[0]) if len(paths) == 1 else [str(p) for p in paths]
                    await loc.set_input_files(payload)
                    return True, chip_clicked
            except Exception:
                continue
        return False, chip_clicked

    async def diagnose_selectors(self, url: str | None = None) -> dict[str, Any]:
        """Check which configured selectors match on the current open page (100% read-only).

        Allows only official Shikum hosts (`myshikum.mod.gov.il`, `shikum.mod.gov.il`,
        `login.myshikum.mod.gov.il`). Never modifies inputs, attaches files, or clicks buttons.
        """
        if url is not None and not _is_allowed_portal_url(url):
            raise ValueError(
                f"Only official Shikum hosts {ALLOWED_PORTAL_HOSTS} are allowed for diagnostics: {url}"
            )

        page = await self._ensure_context()
        if url is not None:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)

        groups: dict[str, Any] = {}
        matched_groups: list[str] = []
        unmatched_groups: list[str] = []

        for group_name, candidates in asdict(self.selectors).items():
            matches: list[dict[str, Any]] = []
            first_visible_selector: str | None = None
            any_matched = False

            for selector in candidates:
                count = 0
                visible = False
                try:
                    locator = page.locator(selector)
                    count = int(await locator.count())
                    if count > 0:
                        visible = bool(await locator.first.is_visible())
                except Exception:
                    count = 0
                    visible = False

                if count > 0:
                    any_matched = True
                    if visible and first_visible_selector is None:
                        first_visible_selector = selector

                matches.append(
                    {
                        "selector": selector,
                        "count": count,
                        "visible": visible,
                    }
                )

            groups[group_name] = {
                "matched": any_matched,
                "first_visible_selector": first_visible_selector,
                "matches": matches,
            }
            if any_matched:
                matched_groups.append(group_name)
            else:
                unmatched_groups.append(group_name)

        return {
            "page_url": page.url,
            "read_only": True,
            "submitted": False,
            "logged_in": await self._is_logged_in(page),
            "on_login_page": await self._is_on_login_page(page),
            "summary": {
                "matched_groups": matched_groups,
                "unmatched_groups": unmatched_groups,
            },
            "groups": groups,
            "disclaimer": DISCLAIMER_HE,
        }

    async def prepare_reimbursement_draft(
        self,
        file_path: str,
        category: str,
        amount: float,
        date: str,
        notes: str = "",
        subcategory: str = "",
        attachment_type: str = "חשבונית מס / קבלה",
    ) -> DraftResult:
        """Prepare a reimbursement draft on myshikum.mod.gov.il and STOP before submission.

        Supports both the live React+MUI picker -> `#request-note` (max 500 chars) +
        categorized attachment chip flow AND dedicated amount/date fields when present.
        """
        receipt = Path(file_path).expanduser().resolve()
        if not receipt.exists() or not receipt.is_file():
            raise FileNotFoundError(f"Receipt file not found: {receipt}")

        page = await self._ensure_context()
        await page.goto(REIMBURSEMENT_URL, wait_until="domcontentloaded", timeout=30_000)

        filled: dict[str, Any] = {}
        missing: list[str] = []
        warnings: list[str] = []

        if mentions_daycare_gotcha(f"{category} {subcategory} {notes}"):
            warnings.append(DAYCARE_GOTCHA_WARNING)

        # Try clicking the category card/accordion by visible text (live MUI flow),
        # falling back to form select/combobox if present.
        if await self._click_visible_text(page, category):
            filled["category"] = category
        else:
            await self._fill_field(
                page, self.selectors.reimbursement_category, category, "category", filled, missing
            )

        if subcategory:
            if await self._click_visible_text(page, subcategory):
                filled["subcategory"] = subcategory
            else:
                missing.append("subcategory")

        # Try filling dedicated amount/date inputs if the selected sub-flow exposes them
        amount_missing: list[str] = []
        date_missing: list[str] = []
        await self._fill_field(
            page,
            self.selectors.reimbursement_amount,
            f"{amount:.2f}",
            "amount",
            filled,
            amount_missing,
        )
        await self._fill_field(
            page,
            self.selectors.reimbursement_date,
            date,
            "date",
            filled,
            date_missing,
        )

        # Compose #request-note text (respecting observed 500-char maxlength on live portal)
        note_parts: list[str] = []
        if amount_missing:
            note_parts.append(f"סכום: {amount:.2f} ש\"ח")
        if date_missing:
            note_parts.append(f"תאריך קבלה: {date}")
        if notes:
            note_parts.append(notes.strip())

        composed_note = " | ".join(note_parts) if note_parts else ""
        if len(composed_note) > REQUEST_NOTE_MAX_LENGTH:
            warnings.append(
                f"טקסט הפירוט קוצר ל-{REQUEST_NOTE_MAX_LENGTH} תווים (מגבלת #request-note באתר)."
            )
            composed_note = composed_note[:REQUEST_NOTE_MAX_LENGTH]

        if composed_note:
            await self._fill_field(
                page, self.selectors.reimbursement_notes, composed_note, "notes", filled, missing
            )

        # Only report amount/date as missing if neither dedicated fields NOR #request-note received them
        if amount_missing and "notes" not in filled:
            missing.extend(amount_missing)
        if date_missing and "notes" not in filled:
            missing.extend(date_missing)

        attached, chip_clicked = await self._attach_files(
            page,
            self.selectors.reimbursement_file_input,
            [receipt],
            attachment_chip_label=attachment_type,
        )
        if attached:
            filled["attachment"] = receipt.name
            if chip_clicked:
                filled["attachment_type"] = attachment_type
        else:
            missing.append("attachment")

        # HARD STOP: NEVER click button[aria-label='שליחת הבקשה'] or any submit button.
        screenshot_path = await self._save_screenshot(page, "reimbursement_draft")

        return DraftResult(
            status="draft_ready_awaiting_manual_submit",
            submitted=False,
            message=(
                "טיוטת בקשת ההחזר מולאה ונעצרה לפני שליחה. "
                "בדוק את הנתונים בחלון הדפדפן ובצילום המסך, ולחץ ידנית על 'שליחת הבקשה' אם הכל תקין."
            ),
            page_url=page.url,
            filled_fields=filled,
            missing_fields=missing,
            screenshot_path=screenshot_path,
            warnings=warnings,
            manual_steps_required=["בדיקת הטיוטה ולחיצה ידנית על כפתור 'שליחת הבקשה'."],
        )

    async def prepare_quick_medical_equipment_refund(self, file_path: str) -> DraftResult:
        """Upload a single medical-equipment invoice to /refunds/medical-equipment OCR wizard and STOP.

        The live portal extracts amount/vendor/date server-side via OCR; the MCP never pre-fills
        those fields and never clicks continue/submit.
        """
        invoice = Path(file_path).expanduser().resolve()
        if not invoice.exists() or not invoice.is_file():
            raise FileNotFoundError(f"Invoice file not found: {invoice}")

        ext = invoice.suffix.lower()
        if ext not in QUICK_REFUND_ACCEPTED_EXTENSIONS:
            raise ValueError(
                f"Unsupported file extension '{ext}' for /refunds/medical-equipment. "
                f"Accepted: {', '.join(QUICK_REFUND_ACCEPTED_EXTENSIONS)}"
            )

        page = await self._ensure_context()
        await page.goto(
            QUICK_MEDICAL_EQUIPMENT_REFUND_URL, wait_until="domcontentloaded", timeout=30_000
        )

        filled: dict[str, Any] = {}
        missing: list[str] = []

        attached, _ = await self._attach_files(
            page,
            self.selectors.quick_medical_equipment_file_input,
            [invoice],
        )
        if attached:
            filled["invoice_upload"] = invoice.name
        else:
            missing.append("invoice_upload")

        screenshot_path = await self._save_screenshot(page, "quick_medical_equipment_refund")

        return DraftResult(
            status="draft_ready_awaiting_manual_submit",
            submitted=False,
            message=(
                "החשבונית הועלתה לאשף 'החזר מהיר: ציוד רפואי' ונעצרה לפני המשך/שליחה. "
                "המערכת באתר מפענחת את פרטי החשבונית (OCR) — בדוק את הנתונים שחולצו ואשר ידנית בדפדפן."
            ),
            page_url=page.url,
            filled_fields=filled,
            missing_fields=missing,
            screenshot_path=screenshot_path,
            manual_steps_required=[
                "אימות הנתונים שפוענחו אוטומטית על ידי האתר והשלמת השלבים הבאים ידנית."
            ],
        )

    async def prepare_inquiry_draft(
        self,
        subject: str,
        category: str,
        body: str,
        attachment_paths: list[str] | None = None,
        subcategory: str = "",
        attachment_type: str = "אחר",
    ) -> DraftResult:
        """Prepare an inquiry draft on myshikum.mod.gov.il/universalRequest/3 and STOP before submission."""
        resolved_attachments: list[Path] = []
        for raw_p in attachment_paths or []:
            p = Path(raw_p).expanduser().resolve()
            if not p.exists() or not p.is_file():
                raise FileNotFoundError(f"Attachment file not found: {p}")
            resolved_attachments.append(p)

        page = await self._ensure_context()
        await page.goto(INQUIRY_URL, wait_until="domcontentloaded", timeout=30_000)

        filled: dict[str, Any] = {}
        missing: list[str] = []
        warnings: list[str] = []

        if mentions_daycare_gotcha(f"{category} {subcategory} {subject} {body}"):
            warnings.append(DAYCARE_GOTCHA_WARNING)

        # Select topic & optional subtopic by visible text (never duplicate #panel1a-header)
        if await self._click_visible_text(page, category):
            filled["category"] = category
        else:
            await self._fill_field(
                page, self.selectors.inquiry_category, category, "category", filled, missing
            )

        if subcategory:
            if await self._click_visible_text(page, subcategory):
                filled["subcategory"] = subcategory
            else:
                missing.append("subcategory")

        # Dedicated subject input if present; otherwise prepend subject into #request-note
        subject_missing: list[str] = []
        await self._fill_field(
            page, self.selectors.inquiry_subject, subject, "subject", filled, subject_missing
        )

        final_body = f"{subject}\n{body}".strip() if (subject_missing and subject) else body.strip()
        if len(final_body) > REQUEST_NOTE_MAX_LENGTH:
            warnings.append(
                f"תוכן הפנייה קוצר ל-{REQUEST_NOTE_MAX_LENGTH} תווים (מגבלת #request-note באתר)."
            )
            final_body = final_body[:REQUEST_NOTE_MAX_LENGTH]

        await self._fill_field(
            page, self.selectors.inquiry_body, final_body, "body", filled, missing
        )
        if subject_missing and "body" not in filled:
            missing.extend(subject_missing)

        if resolved_attachments:
            attached, chip_clicked = await self._attach_files(
                page,
                self.selectors.inquiry_file_input,
                resolved_attachments,
                attachment_chip_label=attachment_type,
            )
            if attached:
                filled["attachments"] = [p.name for p in resolved_attachments]
                if chip_clicked:
                    filled["attachment_type"] = attachment_type
            else:
                missing.append("attachments")

        # HARD STOP: NEVER click button[aria-label='שליחת הבקשה'] or any submit button.
        screenshot_path = await self._save_screenshot(page, "inquiry_draft")

        return DraftResult(
            status="draft_ready_awaiting_manual_submit",
            submitted=False,
            message=(
                "טיוטת הפנייה לאגף השיקום מולאה ונעצרה לפני שליחה. "
                "בדוק את הנוסח והקבצים בחלון הדפדפן ובצילום המסך, ולחץ ידנית על 'שליחת הבקשה' אם הכל תקין."
            ),
            page_url=page.url,
            filled_fields=filled,
            missing_fields=missing,
            screenshot_path=screenshot_path,
            warnings=warnings,
            manual_steps_required=["בדיקת הטיוטה ולחיצה ידנית על כפתור 'שליחת הבקשה'."],
        )

    async def prepare_add_child_draft(
        self,
        first_name: str,
        last_name: str,
        birth_date: str,
        gender: str,
    ) -> DraftResult:
        """Prepare the add-child section on /requests/update-personal-details/8/18.

        HARD PRIVACY & SAFETY RULES:
        - Fills ONLY gender (בן/בת), first name, last name, and birth date.
        - DELIBERATELY leaves the child's government ID number (`תעודת זהות` / `identityNumber`)
          empty for manual entry by the account holder.
        - NEVER clicks 'המשך' or any submit button.
        """
        norm_gender = gender.strip()
        if norm_gender not in {"בן", "בת"}:
            raise ValueError("gender must be 'בן' or 'בת'")

        page = await self._ensure_context()
        await page.goto(UPDATE_PERSONAL_DETAILS_URL, wait_until="domcontentloaded", timeout=30_000)

        filled: dict[str, Any] = {}
        missing: list[str] = []

        # Expand the collapsed add-child section
        if await self._click_visible_text(page, "הוספת ילד או ילדה"):
            filled["section_expanded"] = "הוספת ילד או ילדה"
        else:
            missing.append("add_child_section_trigger")

        # Select gender radio ('בן' / 'בת')
        if await self._click_visible_text(page, norm_gender):
            filled["gender"] = norm_gender
        else:
            missing.append("gender")

        await self._fill_field(
            page, self.selectors.add_child_first_name, first_name.strip(), "first_name", filled, missing
        )
        await self._fill_field(
            page, self.selectors.add_child_last_name, last_name.strip(), "last_name", filled, missing
        )
        await self._fill_field(
            page, self.selectors.add_child_birth_date, birth_date.strip(), "birth_date", filled, missing
        )

        # HARD STOP: NEVER fill identityNumber and NEVER click 'המשך' / submit.
        screenshot_path = await self._save_screenshot(page, "add_child_draft")

        return DraftResult(
            status="draft_ready_awaiting_manual_id_and_submit",
            submitted=False,
            message=(
                "פרטי הילד/ה (שם, תאריך לידה ומין) מולאו בטיוטה בלבד. "
                "בהתאם לכללי האבטחה, שדה תעודת הזהות הושאר ריק במכוון — יש להזין את מספר ת\"ז ידנית "
                "בדפדפן, לבדוק את הפרטים ולהמשיך/לאשר ידנית."
            ),
            page_url=page.url,
            filled_fields=filled,
            missing_fields=missing,
            screenshot_path=screenshot_path,
            manual_steps_required=[
                "הזנת מספר תעודת הזהות של הילד/ה ידנית בדפדפן (לעולם לא ממולא אוטומטית).",
                "בדיקת הפרטים ולחיצה ידנית על 'המשך' ואישור.",
            ],
        )

    async def check_daycare_eligibility_prereq(self) -> dict[str, Any]:
        """Read-only, Zero-PHI check before filing daycare/kindergarten reimbursement.

        Inspects /requests/update-personal-details/8/18 strictly for presence/count of
        registered child records — NEVER extracts or returns names, IDs, or personal values.
        """
        page = await self._ensure_context()
        await page.goto(UPDATE_PERSONAL_DETAILS_URL, wait_until="domcontentloaded", timeout=30_000)

        if await self._is_on_login_page(page):
            return {
                "read_only": True,
                "submitted": False,
                "authenticated": False,
                "has_registered_children": None,
                "message": "יש להתחבר תחילה לאזור האישי באמצעות ensure_shikum_session().",
                "disclaimer": DISCLAIMER_HE,
            }

        # Read-only DOM count check — returns ONLY booleans/counts, zero personal strings
        add_more_loc = page.locator("button:has-text('הוספת ילד נוסף')").first
        add_first_loc = page.locator("button:has-text('הוספת ילד או ילדה')").first
        child_row_loc = page.locator("[data-testid*='child'], [class*='child-item']")

        has_add_more = (await add_more_loc.count()) > 0
        has_add_first = (await add_first_loc.count()) > 0
        explicit_rows = int(await child_row_loc.count())

        if explicit_rows > 0 or has_add_more:
            has_children: bool | None = True
            action_needed = False
            msg = "זוהה כי קיימים ילדים רשומים בפרופיל האישי — ניתן להמשיך לבדיקת זכאות להחזר מעון/צהרון/קייטנה."
        elif has_add_first:
            has_children = False
            action_needed = True
            msg = (
                "לא זוהו ילדים רשומים בפרופיל האישי. בקשת החזר מעון/צהרון/קייטנה/פנימייה עלולה להידחות "
                "ללא רישום הילד/ה קודם דרך prepare_add_child_draft() (עם הזנת ת\"ז ידנית)."
            )
        else:
            has_children = None
            action_needed = True
            msg = (
                "לא ניתן היה לאמת אוטומטית את רשימת הילדים בעמוד. מומלץ לוודא ידנית ב-"
                f"{UPDATE_PERSONAL_DETAILS_URL} שהילד/ה רשומים לפני הגשת בקשת החזר מעון/צהרון."
            )

        return {
            "read_only": True,
            "submitted": False,
            "authenticated": True,
            "page_url": page.url,
            "has_registered_children": has_children,
            "detected_child_rows": explicit_rows,
            "action_needed": action_needed,
            "message": msg,
            "gotcha_note": DAYCARE_GOTCHA_WARNING,
            "disclaimer": DISCLAIMER_HE,
        }

    def _snapshot_path(self) -> Path:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        return self.state_dir / "applies_snapshot.json"

    @staticmethod
    def _parse_applies_row_text(raw_text: str) -> dict[str, str] | None:
        """Parse a single inquiry-tracker row from /applies and redact any accidental PII."""
        safe = redact_text(raw_text).redacted_text
        lines = [ln.strip() for ln in safe.splitlines() if ln.strip()]
        if not lines:
            return None
        joined = " | ".join(lines)

        req_match = re.search(r"(?:מספר\s*פנייה\s*[:\-]?\s*|#)?(\d{5,12})", joined)
        date_match = re.search(r"\b(\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4})\b", joined)
        status = next((st for st in _KNOWN_APPLIES_STATUSES if st in joined), "")

        req_no = req_match.group(1) if req_match else ""
        if not req_no and not status:
            return None

        title = lines[0][:120]
        subcategory = lines[1][:120] if len(lines) > 1 and lines[1] != status else ""
        return {
            "request_number": req_no,
            "title": title,
            "subcategory": subcategory,
            "last_update": date_match.group(1) if date_match else "",
            "status": status or "לא זוהה סטטוס",
        }

    async def check_inquiry_updates(self) -> dict[str, Any]:
        """Read-only poll of https://myshikum.mod.gov.il/applies with local status diffing.

        Compares (request_number, status) against `.shikum_state/applies_snapshot.json`
        and surfaces only new inquiries and status transitions. Zero submission risk.
        """
        page = await self._ensure_context()
        await page.goto(APPLIES_URL, wait_until="domcontentloaded", timeout=30_000)

        if await self._is_on_login_page(page):
            return {
                "read_only": True,
                "submitted": False,
                "authenticated": False,
                "message": "יש להתחבר תחילה לאזור האישי באמצעות ensure_shikum_session().",
                "disclaimer": DISCLAIMER_HE,
            }

        raw_rows: list[str] = []
        for sel in self.selectors.applies_rows:
            loc = page.locator(sel)
            try:
                cnt = int(await loc.count())
            except Exception:
                cnt = 0
            if cnt > 0:
                if hasattr(loc, "all_inner_texts"):
                    raw_rows = list(await loc.all_inner_texts())
                else:
                    info = await self._inspect_element(loc.first)
                    if info.get("text"):
                        raw_rows = [info["text"]]
                if raw_rows:
                    break

        inquiries: list[dict[str, str]] = []
        seen_keys: set[str] = set()
        for raw in raw_rows:
            parsed = self._parse_applies_row_text(raw)
            if not parsed:
                continue
            key = parsed["request_number"] or f"{parsed['title']}|{parsed['last_update']}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            inquiries.append(parsed)

        snap_file = self._snapshot_path()
        previous: dict[str, str] = {}
        if snap_file.exists():
            try:
                previous = json.loads(snap_file.read_text(encoding="utf-8"))
            except Exception:
                previous = {}

        current_map: dict[str, str] = {}
        new_inquiries: list[dict[str, str]] = []
        status_changes: list[dict[str, str]] = []

        for item in inquiries:
            key = item["request_number"] or item["title"]
            current_map[key] = item["status"]
            if key not in previous:
                new_inquiries.append(item)
            elif previous[key] != item["status"]:
                status_changes.append(
                    {
                        **item,
                        "previous_status": previous[key],
                    }
                )

        snap_file.write_text(
            json.dumps(current_map, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        return {
            "read_only": True,
            "submitted": False,
            "authenticated": True,
            "page_url": page.url,
            "total_inquiries": len(inquiries),
            "new_inquiries": new_inquiries,
            "status_changes": status_changes,
            "all_inquiries": inquiries,
            "first_run": len(previous) == 0,
            "disclaimer": DISCLAIMER_HE,
        }

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
            self._context = None
            self._page = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None
