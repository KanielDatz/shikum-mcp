"""Local Playwright persistent-context browser manager (Human-in-the-Loop, Draft-Only).

Non-negotiable guardrails enforced in code:
1. Always runs visibly (`headless=False`) using a local `.browser_profile/` directory.
2. Never stores or enters user credentials, passwords, or SMS OTP codes.
3. Never clicks any final "שלח" / submit button — fills drafts, attaches files,
   saves a local verification screenshot, and hands control back to the user.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from shikum_mcp import DISCLAIMER_HE
from shikum_mcp.selectors import (
    INQUIRY_URL,
    PERSONAL_AREA_URL,
    REIMBURSEMENT_URL,
    PortalSelectors,
    load_selectors,
)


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
    disclaimer: str = DISCLAIMER_HE

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ShikumBrowserManager:
    """Manages a single local visible Playwright persistent browser context."""

    def __init__(
        self,
        profile_dir: Path | None = None,
        screenshot_dir: Path | None = None,
        selectors: PortalSelectors | None = None,
    ) -> None:
        self.profile_dir = profile_dir or _default_profile_dir()
        self.screenshot_dir = screenshot_dir or _default_screenshot_dir()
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

    async def _is_logged_in(self, page: Any) -> bool:
        indicator = await self._first_visible(page, self.selectors.logged_in_indicators)
        return indicator is not None

    async def _save_screenshot(self, page: Any, prefix: str) -> str:
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self.screenshot_dir / f"{prefix}_{ts}.png"
        await page.screenshot(path=str(path), full_page=True)
        return str(path)

    async def ensure_session(self, wait_timeout_seconds: int = 120) -> dict[str, Any]:
        """Open the Shikum personal area visibly and verify or wait for manual SMS login."""
        page = await self._ensure_context()
        await page.goto(PERSONAL_AREA_URL, wait_until="domcontentloaded", timeout=30_000)

        if await self._is_logged_in(page):
            return {
                "authenticated": True,
                "url": page.url,
                "message": "מחובר לאזור האישי של אגף השיקום.",
                "disclaimer": DISCLAIMER_HE,
            }

        # Wait for the user to complete manual SMS / National ID authentication
        # without ever touching credentials or OTP inputs.
        deadline_ms = max(5, wait_timeout_seconds) * 1000
        step_ms = 2000
        elapsed = 0
        while elapsed < deadline_ms:
            if await self._is_logged_in(page):
                return {
                    "authenticated": True,
                    "url": page.url,
                    "message": "ההזדהות הידנית הושלמה בהצלחה. הסשן המקומי פעיל.",
                    "disclaimer": DISCLAIMER_HE,
                }
            await page.wait_for_timeout(step_ms)
            elapsed += step_ms

        return {
            "authenticated": False,
            "url": page.url,
            "message": (
                "חלון הדפדפן פתוח וממתין להזדהות ידנית (SMS / הזדהות לאומית). "
                "לאחר ההתחברות בדפדפן, הפעל שוב את הפעולה."
            ),
            "disclaimer": DISCLAIMER_HE,
        }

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
        tag = await loc.evaluate("el => el.tagName.toLowerCase()")
        if tag == "select":
            try:
                await loc.select_option(label=value)
            except Exception:
                await loc.select_option(value=value)
        else:
            await loc.fill(value)
        filled[field_name] = value

    async def prepare_reimbursement_draft(
        self,
        file_path: str,
        category: str,
        amount: float,
        date: str,
        notes: str = "",
    ) -> DraftResult:
        """Fill the reimbursement form and attach the receipt file, then STOP before submission."""
        receipt = Path(file_path).expanduser().resolve()
        if not receipt.exists() or not receipt.is_file():
            raise FileNotFoundError(f"Receipt file not found: {receipt}")

        page = await self._ensure_context()
        await page.goto(REIMBURSEMENT_URL, wait_until="domcontentloaded", timeout=30_000)

        filled: dict[str, Any] = {}
        missing: list[str] = []

        await self._fill_field(
            page, self.selectors.reimbursement_category, category, "category", filled, missing
        )
        await self._fill_field(
            page,
            self.selectors.reimbursement_amount,
            f"{amount:.2f}",
            "amount",
            filled,
            missing,
        )
        await self._fill_field(
            page, self.selectors.reimbursement_date, date, "date", filled, missing
        )
        if notes:
            await self._fill_field(
                page, self.selectors.reimbursement_notes, notes, "notes", filled, missing
            )

        # Attach receipt file
        file_input = None
        for sel in self.selectors.reimbursement_file_input:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                file_input = loc
                break

        if file_input is not None:
            await file_input.set_input_files(str(receipt))
            filled["attachment"] = receipt.name
        else:
            missing.append("attachment")

        # HARD STOP: NEVER click submit. Save screenshot for user verification.
        screenshot_path = await self._save_screenshot(page, "reimbursement_draft")

        return DraftResult(
            status="draft_ready_awaiting_manual_submit",
            submitted=False,
            message=(
                "טיוטת בקשת ההחזר מולאה ונעצרה לפני שליחה. "
                "בדוק את הנתונים בחלון הדפדפן ובצילום המסך, ולחץ ידנית על 'שלח' אם הכל תקין."
            ),
            page_url=page.url,
            filled_fields=filled,
            missing_fields=missing,
            screenshot_path=screenshot_path,
        )

    async def prepare_inquiry_draft(
        self,
        subject: str,
        category: str,
        body: str,
        attachment_paths: list[str] | None = None,
    ) -> DraftResult:
        """Fill the portal inquiry form and optional attachments, then STOP before submission."""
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

        await self._fill_field(
            page, self.selectors.inquiry_category, category, "category", filled, missing
        )
        await self._fill_field(
            page, self.selectors.inquiry_subject, subject, "subject", filled, missing
        )
        await self._fill_field(
            page, self.selectors.inquiry_body, body, "body", filled, missing
        )

        if resolved_attachments:
            file_input = None
            for sel in self.selectors.inquiry_file_input:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    file_input = loc
                    break
            if file_input is not None:
                await file_input.set_input_files([str(p) for p in resolved_attachments])
                filled["attachments"] = [p.name for p in resolved_attachments]
            else:
                missing.append("attachments")

        # HARD STOP: NEVER click submit. Save screenshot for user verification.
        screenshot_path = await self._save_screenshot(page, "inquiry_draft")

        return DraftResult(
            status="draft_ready_awaiting_manual_submit",
            submitted=False,
            message=(
                "טיוטת הפנייה לאגף השיקום מולאה ונעצרה לפני שליחה. "
                "בדוק את הנוסח והקבצים בחלון הדפדפן ובצילום המסך, ולחץ ידנית על 'שלח' אם הכל תקין."
            ),
            page_url=page.url,
            filled_fields=filled,
            missing_fields=missing,
            screenshot_path=screenshot_path,
        )

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
            self._context = None
            self._page = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None
