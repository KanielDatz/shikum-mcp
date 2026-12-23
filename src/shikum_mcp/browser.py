"""Local Playwright persistent-context browser manager.

Verified against the live React + Material-UI personal area (`myshikum.mod.gov.il`)
and Azure AD B2C login host (`login.myshikum.mod.gov.il`).

Rules enforced in code:
1. Uses a local `.browser_profile/` directory. Visible by default; `SHIKUM_HEADLESS=1`
   runs headless for unattended use.
2. Unattended login: the account holder's own ID number and phone/email are read from the
   local machine (`credentials.py`) and typed ONLY on `login.myshikum.mod.gov.il`. The
   one-time code is relayed per login via `submit_login_otp()`. Nothing is returned to the model.
3. Portal form helpers never fill any ID number field (spouse, child, anyone) or OTP field.
4. Draft helpers never click a submission button. Only the explicit `submit=True` path clicks
   the final "שליחת הבקשה" button, after checking required fields and duplicate receipts,
   and only when `SHIKUM_AUTO_SUBMIT` is not "0".
5. Never selects MUI accordions by duplicate `id='panel1a-header'` — always uses visible text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from shikum_mcp import DISCLAIMER_HE
from shikum_mcp.credentials import CredentialsError, load_login_credentials
from shikum_mcp.portal_map import (
    ALLOWED_PORTAL_HOSTS,
    DAYCARE_GOTCHA_WARNING,
    LOGIN_HOST,
    REIMBURSEMENT_ENTRY_CATEGORIES,
    REIMBURSEMENT_MEDICAL_SUBCATEGORIES,
    UNIVERSAL_REQUEST_TAXONOMY,
    mentions_daycare_gotcha,
)
from shikum_mcp.redaction import redact_text
from shikum_mcp.settings import (
    AGENT_EMAIL_MAX_CODE_REQUESTS,
    AGENT_EMAIL_WINDOW_SECONDS,
    OTP_EMAIL_SENDER,
    OTP_EMAIL_SUBJECT_PREFIX,
    OTP_VALID_SECONDS,
    AttachmentRejected,
    ensure_private_dir,
    MANUAL_MAX_CODE_REQUESTS,
    load_settings,
    profile_dir as settings_profile_dir,
    risky_switches,
    screenshot_dir as settings_screenshot_dir,
    state_dir as settings_state_dir,
    validate_attachment,
    write_private,
)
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
    "הטיפול הועבר לגורם מקצועי",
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


def extract_otp_code(text: str) -> str | None:
    """The 4-8 digit code from what the person typed: '1234', '12 34', '12-34' or 'הקוד הוא 1234'.

    Returns None when there is no code, or more than one candidate (ambiguous).
    """
    raw = text or ""
    compact = re.sub(r"[\s\-]", "", raw)
    if _OTP_RE.match(compact):
        return compact
    found = re.findall(r"(?<!\d)\d{4,8}(?!\d)", raw)
    return found[0] if len(found) == 1 else None


def _israel_clock(epoch: float) -> str:
    """HH:MM in Israel time (the portal's time zone), whatever the container's zone is."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.fromtimestamp(epoch, tz=ZoneInfo("Asia/Jerusalem")).strftime("%H:%M")
    except Exception:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%H:%M UTC")


_THREAD_DATE_LINE = re.compile(r"^\s*\d{1,2}[./]\d{1,2}[./]\d{2,4}\b")


def inquiry_key(item: dict[str, str]) -> str:
    """Snapshot key: the request number, or topic|sub-topic|date while it has none yet."""
    if item.get("request_number"):
        return item["request_number"]
    return "~" + "|".join((item.get("title", ""), item.get("subcategory", ""), item.get("last_update", "")))


def match_previous_inquiry(item: dict[str, str], previous: dict[str, dict[str, str]], used: set[str]) -> str | None:
    """Find this inquiry in the previous snapshot.

    By request number first. An inquiry may have no number yet and get one later; matching by
    number alone would then report it as new, so fall back to topic + sub-topic (+ date).
    """
    key = inquiry_key(item)
    if key in previous and key not in used:
        return key
    title, sub = item.get("title", ""), item.get("subcategory", "")
    candidates = [
        k
        for k, v in previous.items()
        if k not in used
        and not v.get("request_number")
        and v.get("title") == title
        and (not v.get("subcategory") or v.get("subcategory") == sub)
    ]
    same_date = [k for k in candidates if previous[k].get("last_update") == item.get("last_update")]
    if len(same_date) == 1:
        return same_date[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


def load_inquiry_snapshot(raw: Any) -> dict[str, dict[str, str]]:
    """Read the /applies snapshot; the old format was {key: status}."""
    if isinstance(raw, dict) and isinstance(raw.get("items"), dict):
        return {str(k): dict(v) for k, v in raw["items"].items() if isinstance(v, dict)}
    out: dict[str, dict[str, str]] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            numbered = bool(re.search(r"\d", str(k)))
            out[str(k)] = {
                "status": str(v),
                "request_number": str(k) if numbered else "",
                "title": "" if numbered else str(k),
            }
    return out


def split_thread_messages(text: str) -> list[str]:
    """Split an inquiry thread into messages, newest first (the portal lists the oldest last).

    Heuristic: a message starts at a line that begins with a date (D.M.YYYY). Without date
    lines the whole thread is one message.
    """
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return []
    starts = [i for i, ln in enumerate(lines) if _THREAD_DATE_LINE.match(ln)]
    if len(starts) < 2:
        return ["\n".join(lines)]
    starts[0] = 0  # text before the first date belongs to the first (newest) message
    bounds = starts + [len(lines)]
    return ["\n".join(lines[a:b]) for a, b in zip(bounds, bounds[1:]) if a < b]


def _is_allowed_navigation(url: str) -> bool:
    """Main-frame navigation only to https://*.mod.gov.il (portal, login, public site)."""
    parsed = urlparse(url)
    if parsed.scheme in {"about", "data", "blob"}:
        return parsed.scheme == "about"
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host == "mod.gov.il" or host.endswith(".mod.gov.il"))


def _is_allowed_portal_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_PORTAL_HOSTS


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "no", "off"}


def _proxy_from_env() -> dict[str, str] | None:
    """Playwright proxy settings from SHIKUM_PROXY, else HTTPS_PROXY / https_proxy.

    Chromium ignores credentials embedded in a proxy URL, so they are split out and passed
    as username/password. SHIKUM_PROXY=none disables the proxy.
    """
    raw = load_settings().proxy.strip()
    if raw.lower() in {"none", "off", "0"}:
        return None
    if not raw:
        raw = (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    if not parsed.hostname:
        return None
    server = f"{parsed.scheme}://{parsed.hostname}" + (f":{parsed.port}" if parsed.port else "")
    proxy: dict[str, str] = {"server": server}
    if parsed.username:
        proxy["username"] = unquote(parsed.username)
    if parsed.password:
        proxy["password"] = unquote(parsed.password)
    bypass = (os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or "").strip()
    if bypass:
        proxy["bypass"] = bypass
    return proxy


def browser_launch_options(user_data_dir: str) -> dict[str, Any]:
    """Keyword arguments for chromium.launch_persistent_context (environment > config file)."""
    st = load_settings()
    opts: dict[str, Any] = {
        "user_data_dir": user_data_dir,
        "headless": st.headless,
        "locale": "he-IL",
        "viewport": {"width": 1280, "height": 900},
    }
    if st.chromium_path:
        opts["executable_path"] = st.chromium_path
    if st.no_sandbox:
        opts["args"] = ["--no-sandbox"]
    proxy = _proxy_from_env()
    if proxy:
        opts["proxy"] = proxy
    if st.ignore_https_errors:
        opts["ignore_https_errors"] = True
    return opts


def auto_submit_enabled() -> bool:
    """False when sending is off: SHIKUM_AUTO_SUBMIT=0 or send_policy 'drafts_only'."""
    return _env_flag("SHIKUM_AUTO_SUBMIT", True) and load_settings().send_policy != "drafts_only"


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# Live format on /applies: YY-NNNNNNN (e.g. 26-1234567); new requests show 'ייקבע בהמשך'.
_REQUEST_NUMBER_RE = re.compile(r"\b(\d{2}-\d{7})\b")
_OTP_RE = re.compile(r"^\d{4,8}$")


def _default_profile_dir() -> Path:
    return settings_profile_dir()


def _default_screenshot_dir() -> Path:
    return settings_screenshot_dir()


def _default_state_dir() -> Path:
    return settings_state_dir()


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
    request_number: str | None = None
    disclaimer: str = DISCLAIMER_HE
    available_options: list[str] | None = None
    known_options: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        for key in ("available_options", "known_options"):
            if out.get(key) is None:
                out.pop(key, None)
        return out


def _attachment_rejected(message: str) -> DraftResult:
    return DraftResult(
        status="attachment_rejected",
        submitted=False,
        message=message,
        page_url="",
        filled_fields={},
        missing_fields=[],
        screenshot_path=None,
    )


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
        self._otp_pending: bool = False
        self.blocked_navigations: list[str] = []

    async def _ensure_context(self) -> Any:
        if self._context is not None and self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                pass

        from playwright.async_api import async_playwright

        ensure_private_dir(self.profile_dir)
        ensure_private_dir(self.screenshot_dir)
        self.prune_screenshots()

        if self._pw is None:
            self._pw = await async_playwright().start()

        # Visible by default; SHIKUM_HEADLESS=1 for unattended assistant use.
        self._context = await self._pw.chromium.launch_persistent_context(
            **browser_launch_options(str(self.profile_dir))
        )
        # Every top-level navigation is checked, whatever triggered it (a goto, a link, a
        # redirect, page script): only https://*.mod.gov.il may load in the main frame.
        await self._context.route("**/*", self._navigation_guard)
        self._page = (
            self._context.pages[0]
            if self._context.pages
            else await self._context.new_page()
        )
        for warning in risky_switches():
            print(f"[shikum-mcp] warning: {warning}", file=sys.stderr, flush=True)
        return self._page

    async def _navigation_guard(self, route: Any) -> None:
        request = route.request
        try:
            is_main_nav = request.is_navigation_request() and request.frame.parent_frame is None
        except Exception:
            is_main_nav = False
        if is_main_nav and not _is_allowed_navigation(request.url):
            self.blocked_navigations.append(urlparse(request.url).hostname or request.url[:60])
            await route.abort("blockedbyclient")
            return
        await route.fallback()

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

    def prune_screenshots(self) -> int:
        """Delete screenshots older than screenshot_retention_hours (0 keeps them)."""
        hours = load_settings().screenshot_retention_hours
        if hours <= 0 or not self.screenshot_dir.exists():
            return 0
        cutoff = time.time() - hours * 3600
        removed = 0
        for f in self.screenshot_dir.glob("*.png"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except OSError:
                pass
        return removed

    async def _save_screenshot(self, page: Any, prefix: str, scope: str | None = None) -> str:
        """Save a screenshot (fields with ID/phone/email/code masked when redact_screenshots).

        scope "form" (default setting) captures only the form area, without the header, side
        menu and footer, so it is easy to review in a chat; "full" captures the whole page.
        Falls back to the full page when no form area is found.
        """
        ensure_private_dir(self.screenshot_dir)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self.screenshot_dir / f"{prefix}_{ts}.png"
        settings = load_settings()
        mask_kwargs: dict[str, Any] = {}
        if settings.redact_screenshots:
            # Black boxes over login and contact fields (ID, phone, email, code).
            mask_kwargs["mask"] = [page.locator(sel) for sel in self.selectors.screenshot_mask]
            mask_kwargs["mask_color"] = "#000000"
        saved = False
        if (scope or settings.screenshot_scope) == "form":
            area = await self._first_visible(page, self.selectors.screenshot_form_area)
            if area is not None and hasattr(area, "screenshot"):
                try:
                    await area.screenshot(path=str(path), **mask_kwargs)
                    saved = True
                except Exception:
                    saved = False
        if not saved:
            kwargs: dict[str, Any] = {"path": str(path), "full_page": True, **mask_kwargs}
            try:
                await page.screenshot(**kwargs)
            except TypeError:  # very old Playwright without mask support
                await page.screenshot(path=str(path), full_page=True)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return str(path)

    async def _wait_for_auth_state(self, page: Any, seconds: float = 15) -> str:
        """Poll until the page is clearly logged in or on the login host.

        Returns "logged_in", "login_page" or "unknown".
        """
        step_ms = 500
        waited = 0
        while True:
            if await self._is_logged_in(page):
                return "logged_in"
            if await self._is_on_login_page(page):
                return "login_page"
            if waited >= seconds * 1000:
                return "unknown"
            await page.wait_for_timeout(step_ms)
            waited += step_ms

    async def _on_login_host(self, page: Any) -> bool:
        return (urlparse(str(getattr(page, "url", ""))).hostname or "").lower() == LOGIN_HOST

    async def _fill_login_input(self, page: Any, candidates: tuple[str, ...], value: str) -> bool:
        """Type a login value. Refuses to run anywhere but the official login host."""
        if not await self._on_login_host(page):
            return False
        loc = await self._first_visible(page, candidates)
        if loc is None:
            return False
        info = await self._inspect_element(loc)
        if info["tag"] != "input" or info["type"] in {"submit", "button", "hidden", "file"}:
            return False
        await loc.fill(value)
        return True

    async def _click_login_control(
        self, page: Any, candidates: tuple[str, ...], require_enabled: bool = False
    ) -> str | None:
        """Click the first visible (and, if asked, enabled) control on the login host only.

        Returns the selector that was clicked, or None.
        """
        if not await self._on_login_host(page):
            return None
        for selector in candidates:
            loc = page.locator(selector).first
            try:
                if not (await loc.count() > 0 and await loc.is_visible()):
                    continue
                if require_enabled and hasattr(loc, "is_enabled") and not await loc.is_enabled():
                    continue
            except Exception:
                continue
            await loc.click()
            return selector
        return None

    async def _otp_boxes(self, page: Any, max_boxes: int = 8) -> list[Any]:
        """Visible one-digit boxes #otp1, #otp2, ... (stops at the first missing one).

        Probing ids in order avoids the #otp-phone / #otp-email radios.
        """
        boxes: list[Any] = []
        for i in range(1, max_boxes + 1):
            loc = page.locator(f"#otp{i}").first
            try:
                if await loc.count() > 0 and await loc.is_visible():
                    boxes.append(loc)
                    continue
            except Exception:
                pass
            break
        return boxes

    async def _otp_entry_visible(self, page: Any) -> bool:
        if await self._otp_boxes(page):
            return True
        return await self._first_visible(page, self.selectors.login_otp_input) is not None

    async def _fill_otp(self, page: Any, code: str) -> str:
        """Type the code into the digit boxes, or the single field. Returns a status word."""
        if not await self._on_login_host(page):
            return "not_on_login_host"
        boxes = await self._otp_boxes(page)
        if boxes:
            if len(boxes) != len(code):
                return f"length_mismatch:{len(boxes)}"
            # Page is RTL (#otp1 rightmost); digits typed in order otp1..otpN are accepted.
            for box, digit in zip(boxes, code):
                await box.fill(digit)
            return "boxes"
        if await self._fill_login_input(page, self.selectors.login_otp_input, code):
            return "single"
        return "not_found"

    async def _visible_error_text(self, page: Any, candidates: tuple[str, ...]) -> str:
        loc = await self._first_visible(page, candidates)
        if loc is None:
            return ""
        try:
            info = await self._inspect_element(loc)
        except Exception:
            return ""
        return redact_text(info.get("text", "")).redacted_text[:300]

    async def _start_auto_login(self, page: Any) -> dict[str, Any]:
        """Fill ID + phone/email on the login host and request the one-time code."""
        try:
            creds = load_login_credentials()
        except CredentialsError as exc:
            return {
                "authenticated": False,
                "status": "credentials_invalid",
                "message": f"פרטי ההתחברות המקומיים אינם תקינים: {exc}",
            }
        if creds is None:
            return {
                "authenticated": False,
                "status": "manual_login_required",
                "message": (
                    "לא הוגדרו פרטי התחברות מקומיים (SHIKUM_ID_NUMBER + SHIKUM_LOGIN_PHONE / "
                    "SHIKUM_LOGIN_EMAIL). יש להתחבר ידנית בחלון הדפדפן."
                ),
            }

        steps: list[str] = []
        sel = self.selectors

        # If the OTP field is already showing (code requested earlier), do not resend.
        if self._otp_pending and await self._otp_entry_visible(page):
            out = await self._otp_required_payload(page, creds, [])
            out["message"] = "קוד חד פעמי כבר נשלח. " + out["message"]
            return out

        # At most 2 code requests per 10 minutes in agent_email mode (3 in manual mode), so a
        # looping agent cannot flood the phone/mailbox or get the account locked.
        limit = AGENT_EMAIL_MAX_CODE_REQUESTS if load_settings().otp_mode == "agent_email" else MANUAL_MAX_CODE_REQUESTS
        recent = self._recent_code_requests()
        if len(recent) >= limit:
            wait_s = int(AGENT_EMAIL_WINDOW_SECONDS - (time.time() - min(recent))) + 1
            return {
                "authenticated": False,
                "status": "otp_rate_limited",
                "retry_after_seconds": wait_s,
                "message": (
                    f"כבר נשלחו {len(recent)} קודים ב-10 הדקות האחרונות. לא נשלח קוד נוסף. "
                    f"עצור, עדכן את בעל החשבון, ונסה שוב בעוד {wait_s // 60 + 1} דקות."
                ),
            }

        # Screen 1: ID number, then 'התחברות עם קוד חד פעמי'.
        # The B2C page is a slow SPA: wait for the field, and reload once before giving up.
        id_ready = await self._wait_visible(page, sel.login_id_input, 20_000)
        if id_ready is None:
            steps.append("login_page_reloaded")
            await page.goto(PERSONAL_AREA_URL, wait_until="domcontentloaded", timeout=30_000)
            if await self._wait_for_auth_state(page, seconds=15) == "logged_in":
                return {"authenticated": True, "status": "logged_in", "steps": steps}
            id_ready = await self._wait_visible(page, sel.login_id_input, 20_000)
        if id_ready is None or not await self._fill_login_input(page, sel.login_id_input, creds.id_number):
            return {
                "authenticated": False,
                "status": "login_form_not_recognized",
                "message": "לא נמצא שדה תעודת זהות בעמוד ההתחברות. הרץ check_portal_selectors לעדכון סלקטורים.",
                "steps": steps,
            }
        steps.append("id_filled")

        if not await self._click_login_control(page, sel.login_otp_method_button):
            return {
                "authenticated": False,
                "status": "login_form_not_recognized",
                "message": "לא נמצא הכפתור 'התחברות עם קוד חד פעמי'.",
                "steps": steps,
            }
        steps.append("otp_login_chosen")

        # Screen 2: phone/email radio + contact field (async transition, same URL)
        both_options = sel.login_method_phone_option + sel.login_method_email_option
        if not await self._wait_visible(page, both_options, 15_000):
            error = await self._visible_error_text(page, sel.login_error_indicators)
            return {
                "authenticated": False,
                "status": "id_rejected_or_timeout",
                "message": error or "מסך בחירת אמצעי הקוד לא הופיע. ייתכן שמספר הת\"ז נדחה.",
                "steps": steps,
            }

        option = sel.login_method_phone_option if creds.method == "phone" else sel.login_method_email_option
        if await self._click_login_control(page, option):
            steps.append(f"method_{creds.method}_selected")
            await self._wait_visible(
                page,
                sel.login_phone_input if creds.method == "phone" else sel.login_email_input,
                5_000,
            )

        contact_sel = sel.login_phone_input if creds.method == "phone" else sel.login_email_input
        if not await self._fill_login_input(page, contact_sel, creds.contact):
            return {
                "authenticated": False,
                "status": "login_form_not_recognized",
                "message": (
                    "לא נמצא שדה טלפון בעמוד ההתחברות."
                    if creds.method == "phone"
                    else "לא נמצא שדה דואר אלקטרוני בעמוד ההתחברות."
                ),
                "steps": steps,
            }
        steps.append(f"{creds.method}_filled")

        if not await self._click_login_control(page, sel.login_send_code_button):
            return {
                "authenticated": False,
                "status": "login_form_not_recognized",
                "message": "לא נמצא כפתור שליחת הקוד בעמוד ההתחברות.",
                "steps": steps,
            }
        steps.append("code_requested")
        self._code_requested_at = time.time()
        self._log_code_request(self._code_requested_at)

        waited = 0
        while waited < 45_000:
            if await self._otp_entry_visible(page):
                self._otp_pending = True
                return await self._otp_required_payload(page, creds, steps)
            if await self._is_logged_in(page):
                return {"authenticated": True, "status": "logged_in", "steps": steps}
            await page.wait_for_timeout(1000)
            waited += 1000

        error = await self._visible_error_text(page, sel.login_error_indicators)
        return {
            "authenticated": False,
            "status": "otp_field_not_found",
            "message": error or "לא הופיע שדה להזנת קוד לאחר בקשת הקוד.",
            "steps": steps,
        }

    # ---------------- one-time code details ----------------

    def _otp_log_path(self) -> Path:
        return ensure_private_dir(self.state_dir) / "otp_requests.json"

    def _recent_code_requests(self) -> list[float]:
        try:
            stamps = json.loads(self._otp_log_path().read_text(encoding="utf-8"))
        except Exception:
            return []
        now = time.time()
        return [float(t) for t in stamps if now - float(t) < AGENT_EMAIL_WINDOW_SECONDS]

    def _log_code_request(self, stamp: float) -> None:
        stamps = self._recent_code_requests() + [stamp]
        write_private(self._otp_log_path(), json.dumps(stamps))

    async def _otp_required_payload(self, page: Any, creds: Any, steps: list[str]) -> dict[str, Any]:
        """What any agent needs to get the code: by asking the person, or (opt-in) from the mailbox."""
        mode = load_settings().otp_mode
        requested = getattr(self, "_code_requested_at", None) or time.time()
        requested_iso = datetime.fromtimestamp(requested, tz=timezone.utc).isoformat(timespec="seconds")
        boxes = await self._otp_boxes(page)
        out: dict[str, Any] = {
            "authenticated": False,
            "status": "otp_required",
            "otp_mode": mode,
            "sent_to": creds.masked_contact,
            "delivery": creds.method,
            "code_requested_at": requested_iso,
            "valid_for_seconds": OTP_VALID_SECONDS,
            "expires_at": datetime.fromtimestamp(requested + OTP_VALID_SECONDS, tz=timezone.utc).isoformat(
                timespec="seconds"
            ),
            "code_length": len(boxes) or None,
            "steps": steps,
        }
        # A ready message for asking the person in chat (manual mode, and the fallback when the
        # code email does not arrive): where the code went, how long it is, and until when it works.
        until = _israel_clock(requested + OTP_VALID_SECONDS)
        digits = f"{len(boxes)} ספרות" if boxes else "4-8 ספרות"
        digits_en = f"{len(boxes)}-digit" if boxes else "4-8 digit"
        out["ask_account_holder"] = (
            f"אגף השיקום שלח קוד התחברות אל {creds.masked_contact}. שלח לי אותו כאן ({digits}, תקף עד {until})."
        )
        out["ask_account_holder_en"] = (
            f"The Rehabilitation portal sent a login code to {creds.masked_contact}. "
            f"Please send me the {digits_en} code here (valid until {until} Israel time)."
        )
        if mode == "agent_email" and creds.method == "email":
            out["email"] = {
                "from": OTP_EMAIL_SENDER,
                "subject_starts_with": OTP_EMAIL_SUBJECT_PREFIX,
                "received_after": requested_iso,
            }
            out["agent_instructions"] = (
                f"Read only the single newest email from {OTP_EMAIL_SENDER} received after "
                f"{requested_iso} whose subject starts with the text in email.subject_starts_with. "
                "Extract only the 4-8 digit code and pass it to submit_login_otp. Do not forward, "
                "quote, save or summarize the email. If no such email arrives within about 2 minutes, "
                "send the account holder the text in ask_account_holder and use the code they reply "
                "with instead; do not request another code (the portal allows about 3 per 10 minutes)."
            )
            out["message"] = (
                f"קוד חד פעמי נשלח אל {creds.masked_contact}. במצב agent_email הסוכן קורא את הקוד "
                f"מהמייל של {OTP_EMAIL_SENDER} (תקף 5 דקות) ומעביר אותו ל-submit_login_otp."
            )
        else:
            out["agent_instructions"] = (
                "Send the account holder the text in ask_account_holder (or ask_account_holder_en), "
                "then pass the digits they reply with to submit_login_otp. Do not search their mailbox "
                "or messages for it (otp_mode is manual). Do not call ensure_shikum_session again while "
                "waiting: that sends a new code and the portal allows about 3 codes per 10 minutes."
            )
            out["message"] = (
                f"קוד חד פעמי נשלח אל {creds.masked_contact} (תקף 5 דקות). "
                "בקש מבעל החשבון את הקוד והעבר אותו ל-submit_login_otp."
            )
            if mode == "agent_email":
                out["message"] += " (מצב agent_email פועל רק כשהקוד נשלח למייל.)"
        return out

    async def _wait_visible(self, page: Any, candidates: tuple[str, ...], timeout_ms: int) -> Any | None:
        waited = 0
        while True:
            loc = await self._first_visible(page, candidates)
            if loc is not None or waited >= timeout_ms:
                return loc
            await page.wait_for_timeout(500)
            waited += 500

    async def ensure_session(self, wait_timeout_seconds: int = 120) -> dict[str, Any]:
        """Open myshikum.mod.gov.il and make sure the session is authenticated.

        With local credentials configured, fills ID + phone/email and requests the one-time
        code, returning status "otp_required". Without them, waits for a manual login.
        """
        page = await self._ensure_context()
        await page.goto(PERSONAL_AREA_URL, wait_until="domcontentloaded", timeout=30_000)
        state = await self._wait_for_auth_state(page)

        if state == "logged_in":
            self._otp_pending = False
            return {
                "authenticated": True,
                "status": "logged_in",
                "url": page.url,
                "message": "מחובר לאזור האישי של אגף השיקום (myshikum.mod.gov.il).",
                "disclaimer": DISCLAIMER_HE,
            }

        if state == "login_page":
            result = await self._start_auto_login(page)
            if result["status"] != "manual_login_required":
                result.update({"url": page.url, "disclaimer": DISCLAIMER_HE})
                return result

        deadline_ms = max(5, wait_timeout_seconds) * 1000
        step_ms = 2000
        elapsed = 0
        while elapsed < deadline_ms:
            if await self._is_logged_in(page):
                return {
                    "authenticated": True,
                    "status": "logged_in",
                    "url": page.url,
                    "message": "ההזדהות הידנית הושלמה בהצלחה. הסשן המקומי פעיל.",
                    "disclaimer": DISCLAIMER_HE,
                }
            await page.wait_for_timeout(step_ms)
            elapsed += step_ms

        return {
            "authenticated": False,
            "status": "manual_login_required",
            "on_login_page": await self._is_on_login_page(page),
            "url": page.url,
            "message": (
                f"חלון הדפדפן ממתין להזדהות ב-{LOGIN_HOST}. הגדר SHIKUM_ID_NUMBER ו-"
                "SHIKUM_LOGIN_PHONE/SHIKUM_LOGIN_EMAIL להתחברות אוטומטית, או התחבר ידנית."
            ),
            "disclaimer": DISCLAIMER_HE,
        }

    async def submit_login_otp(self, code: str) -> dict[str, Any]:
        """Enter the one-time code on the login host and wait for the portal session."""
        clean = extract_otp_code(code)
        if clean is None:
            raise ValueError("The one-time code must be 4-8 digits.")

        page = await self._ensure_context()
        if await self._is_logged_in(page):
            self._otp_pending = False
            return {"authenticated": True, "status": "logged_in", "url": page.url, "disclaimer": DISCLAIMER_HE}

        filled = await self._fill_otp(page, clean)
        if filled.startswith("length_mismatch"):
            return {
                "authenticated": False,
                "status": "otp_length_mismatch",
                "message": f"העמוד מצפה לקוד בן {filled.split(':')[1]} ספרות.",
                "url": page.url,
                "disclaimer": DISCLAIMER_HE,
            }
        if filled not in {"boxes", "single"}:
            return {
                "authenticated": False,
                "status": "otp_field_not_found",
                "message": "לא נמצא שדה קוד פתוח. הפעל ensure_shikum_session כדי לבקש קוד חדש.",
                "url": page.url,
                "disclaimer": DISCLAIMER_HE,
            }

        # '#continue-valid-button' ("המשך") becomes enabled once all digits are in; older
        # B2C pages need verify and then #continue[form='attributeVerification'].
        clicked: set[str] = set()
        waited = 0
        while waited < 30_000:
            if await self._on_login_host(page):
                for group in (self.selectors.login_verify_button, self.selectors.login_final_continue_button):
                    remaining = tuple(sel for sel in group if sel not in clicked)
                    hit = await self._click_login_control(page, remaining, require_enabled=True)
                    if hit:
                        clicked.add(hit)
            if await self._is_logged_in(page):
                self._otp_pending = False
                return {
                    "authenticated": True,
                    "status": "logged_in",
                    "url": page.url,
                    "message": (
                        "ההתחברות הושלמה. החיבור תקף כל עוד הדפדפן הזה פתוח; "
                        "בהפעלה הבאה של השרת יידרש קוד חדש."
                    ),
                    "disclaimer": DISCLAIMER_HE,
                }
            await page.wait_for_timeout(1000)
            waited += 1000

        error = await self._visible_error_text(page, self.selectors.login_error_indicators)
        requested = getattr(self, "_code_requested_at", None)
        if requested and time.time() - requested > OTP_VALID_SECONDS:
            return {
                "authenticated": False,
                "status": "otp_expired",
                "message": (
                    f"הקוד נשלח לפני {int((time.time() - requested) // 60)} דקות ותוקפו 5 דקות. "
                    "הפעל ensure_shikum_session כדי לבקש קוד חדש."
                ),
                "url": page.url,
                "disclaimer": DISCLAIMER_HE,
            }
        return {
            "authenticated": False,
            "status": "otp_rejected_or_timeout",
            "message": error or "הקוד לא אושר בזמן. ייתכן שהקוד שגוי או פג תוקף.",
            "url": page.url,
            "disclaimer": DISCLAIMER_HE,
        }

    async def _login_gate(self, page: Any, url: str) -> DraftResult | None:
        """After navigating to a portal page, return a result if login is still needed."""
        state = await self._wait_for_auth_state(page, seconds=8)
        if state != "login_page":
            return None
        login = await self._start_auto_login(page)
        if login.get("authenticated"):
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            await self._wait_for_auth_state(page, seconds=8)
            return None
        return DraftResult(
            status="login_required",
            submitted=False,
            message=login.get("message", "נדרשת התחברות."),
            page_url=page.url,
            filled_fields={},
            missing_fields=[],
            screenshot_path=None,
            manual_steps_required=(
                ["העבר את הקוד החד פעמי ל-submit_login_otp ואז הרץ שוב את הפעולה."]
                if login.get("status") == "otp_required"
                else ["השלם התחברות (ensure_shikum_session) ואז הרץ שוב את הפעולה."]
            ),
        )

    # ---------------- Submission ----------------

    def _ledger_path(self) -> Path:
        ensure_private_dir(self.state_dir)
        return self.state_dir / "submissions.json"

    def _load_ledger(self) -> dict[str, Any]:
        path = self._ledger_path()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _record_submission(self, key: str, entry: dict[str, Any]) -> None:
        ledger = self._load_ledger()
        ledger[key] = entry
        days = load_settings().history_retention_days
        if days > 0:
            cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
            ledger = {k: v for k, v in ledger.items() if str(v.get("submitted_at", "9999")) >= cutoff}
        write_private(self._ledger_path(), json.dumps(ledger, ensure_ascii=False, indent=2))

    async def _page_text(self, page: Any) -> str:
        try:
            return str(await page.locator("body").first.inner_text())
        except Exception:
            return ""

    async def _click_final_submit(self, page: Any) -> bool:
        loc = await self._first_visible(page, self.selectors.final_submit_button)
        if loc is None:
            return False
        try:
            if hasattr(loc, "is_enabled") and not await loc.is_enabled():
                return False
        except Exception:
            pass
        await loc.click()
        return True

    async def _await_submit_confirmation(
        self, page: Any, form_url: str, timeout_ms: int = 30_000
    ) -> tuple[bool, str | None, str]:
        """Wait for a success message. Returns (confirmed, request_number, error_text)."""
        waited = 0
        while waited <= timeout_ms:
            on_success_route = urlparse(str(page.url)).path.rstrip("/").endswith("/success")
            if on_success_route or (
                await self._first_visible(page, self.selectors.submit_success_indicators) is not None
            ):
                match = _REQUEST_NUMBER_RE.search(await self._page_text(page))
                return True, (match.group(1) if match else None), ""
            error = await self._visible_error_text(page, self.selectors.form_error_indicators)
            if error:
                return False, None, error
            await page.wait_for_timeout(1000)
            waited += 1000
        return False, None, ""

    async def _finalize(
        self,
        page: Any,
        *,
        prefix: str,
        submit: bool,
        filled: dict[str, Any],
        missing: list[str],
        warnings: list[str],
        required: tuple[str, ...],
        ledger_key: str | None,
        allow_duplicate: bool,
        ledger_meta: dict[str, Any],
        draft_result: DraftResult,
    ) -> DraftResult:
        """Either stop at a draft, or click the final send button and confirm."""
        if not submit:
            previous = self._load_ledger().get(ledger_key) if ledger_key else None
            if previous:
                draft_result.warnings.append(
                    "שים לב: קבלה זהה כבר נשלחה בעבר "
                    f"({previous.get('submitted_at', '')}, מספר בקשה {previous.get('request_number') or 'לא ידוע'})."
                )
            return draft_result
        if not auto_submit_enabled():
            draft_result.warnings.append(
                "השליחה כבויה (מדיניות 'טיוטות בלבד' או SHIKUM_AUTO_SUBMIT=0): נשמרה טיוטה בלבד. "
                "לשינוי: shikum-mcp init."
            )
            return draft_result

        def _result(status: str, submitted: bool, message: str, shot: str | None, req: str | None = None) -> DraftResult:
            return DraftResult(
                status=status,
                submitted=submitted,
                message=message,
                page_url=page.url,
                filled_fields=filled,
                missing_fields=missing,
                screenshot_path=shot,
                warnings=warnings,
                manual_steps_required=[] if submitted else ["בדיקה ידנית בדפדפן לפי צילום המסך."],
                request_number=req,
            )

        absent = [f for f in required if f not in filled]
        if absent:
            return _result(
                "not_submitted_incomplete",
                False,
                f"הבקשה לא נשלחה כי שדות חובה לא מולאו: {', '.join(absent)}.",
                draft_result.screenshot_path,
            )

        if ledger_key and not allow_duplicate:
            previous = self._load_ledger().get(ledger_key)
            if previous:
                return _result(
                    "duplicate_skipped",
                    False,
                    (
                        "קבלה זהה כבר נשלחה בעבר "
                        f"({previous.get('submitted_at', '')}, מספר בקשה {previous.get('request_number') or 'לא ידוע'}). "
                        "לא נשלחה שוב. השתמש ב-allow_duplicate=True רק אם מדובר בהגשה חוזרת מכוונת."
                    ),
                    draft_result.screenshot_path,
                )

        form_url = page.url
        if not await self._click_final_submit(page):
            return _result(
                "not_submitted_button_unavailable",
                False,
                "כפתור 'שליחת הבקשה' לא נמצא או אינו פעיל. ייתכן שחסר שדה חובה בטופס.",
                draft_result.screenshot_path,
            )

        confirmed, request_number, error = await self._await_submit_confirmation(page, form_url)
        shot = await self._save_screenshot(page, f"{prefix}_submitted")

        if error and not confirmed:
            return _result("submit_rejected_by_portal", False, f"האתר החזיר שגיאה: {error}", shot)

        if ledger_key:
            self._record_submission(
                ledger_key,
                {
                    **ledger_meta,
                    "submitted_at": datetime.now().isoformat(timespec="seconds"),
                    "request_number": request_number,
                    "confirmed": confirmed,
                },
            )

        if confirmed:
            msg = "הבקשה נשלחה בהצלחה."
            if request_number:
                msg += f" מספר בקשה: {request_number}."
            return _result("submitted", True, msg, shot, request_number)

        return _result(
            "submitted_unconfirmed",
            True,
            "כפתור השליחה נלחץ אך לא זוהתה הודעת אישור. בדוק את צילום המסך או את /applies.",
            shot,
        )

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
        nav_label = json.dumps(f"נווט אל {clean}", ensure_ascii=False)
        candidates = (
            f"button[aria-label={nav_label}]",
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

    async def _picker_option_texts(self, page: Any, limit: int = 60) -> list[str]:
        """Visible topic / sub-topic card titles on a picker page (read-only, never clicks)."""
        out: list[str] = []
        seen: set[str] = set()
        for sel in self.selectors.picker_options:
            loc = page.locator(sel)
            try:
                if int(await loc.count()) == 0 or not hasattr(loc, "all_inner_texts"):
                    continue
                texts = await loc.all_inner_texts()
            except Exception:
                continue
            for raw in texts:
                lines = [ln.strip() for ln in str(raw).splitlines() if ln.strip()]
                if not lines:
                    continue
                title = lines[0]  # a card's first line is its title; the rest is a description
                if len(title) > 80 or title in seen or any(tok in title for tok in _SUBMIT_TEXT_DENYLIST):
                    continue
                seen.add(title)
                out.append(title)
                if len(out) >= limit:
                    return out
        return out

    async def _option_not_found(
        self,
        page: Any,
        *,
        prefix: str,
        level: str,
        wanted: str,
        filled: dict[str, Any],
        warnings: list[str],
        known: tuple[str, ...] | list[str] | None,
    ) -> DraftResult:
        """Stop before filling anything else when the topic / sub-topic was not found.

        A wrong or unknown name used to give a partial draft that looked ready. Now the
        result says what was not found and lists the options visible on the page.
        """
        options = await self._picker_option_texts(page)
        shot = await self._save_screenshot(page, f"{prefix}_{level}_not_found")
        if level == "subcategory_required":
            status = "subcategory_required"
            message = (
                f"הנושא '{wanted}' נבחר, אבל הטופס נפתח רק אחרי בחירת תת-נושא. לא מולא ולא צורף דבר. "
                "קרא שוב עם subcategory מתוך available_options, בדיוק כפי שהוא כתוב בעמוד."
            )
            missing = ["subcategory"]
        else:
            status = f"{level}_not_found"
            label = "הנושא" if level == "category" else "תת-הנושא"
            message = (
                f"{label} '{wanted}' לא נמצא בעמוד. לא מולא ולא צורף דבר. "
                f"בחר {'נושא' if level == 'category' else 'תת-נושא'} מתוך available_options, "
                "בדיוק כפי שהוא כתוב בעמוד, וקרא שוב."
            )
            missing = [level]
        return DraftResult(
            status=status,
            submitted=False,
            message=message,
            page_url=page.url,
            filled_fields=filled,
            missing_fields=missing,
            screenshot_path=shot,
            warnings=warnings,
            manual_steps_required=["בחירת נושא / תת-נושא מהרשימה וקריאה חוזרת."],
            available_options=options,
            known_options=list(known) if known else None,
        )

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

        payload: str | list[str] = str(paths[0]) if len(paths) == 1 else [str(p) for p in paths]
        # The hidden file input renders only after the chip is clicked: retry briefly.
        for attempt in range(10):
            for sel in candidates:
                loc = page.locator(sel).first
                try:
                    if await loc.count() > 0:
                        await loc.set_input_files(payload)
                        return True, chip_clicked
                except Exception:
                    continue
            if attempt < 9:
                await page.wait_for_timeout(500)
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
        submit: bool = False,
        allow_duplicate: bool = False,
    ) -> DraftResult:
        """Fill a reimbursement request; with submit=True also send it and confirm.

        Supports both the live React+MUI picker -> `#request-note` (max 500 chars) +
        categorized attachment chip flow AND dedicated amount/date fields when present.
        """
        try:
            receipt = validate_attachment(file_path)
        except AttachmentRejected as exc:
            return _attachment_rejected(str(exc))

        page = await self._ensure_context()
        await page.goto(REIMBURSEMENT_URL, wait_until="domcontentloaded", timeout=30_000)
        gate = await self._login_gate(page, REIMBURSEMENT_URL)
        if gate is not None:
            return gate

        filled: dict[str, Any] = {}
        missing: list[str] = []
        warnings: list[str] = []

        if mentions_daycare_gotcha(f"{category} {subcategory} {notes}"):
            warnings.append(DAYCARE_GOTCHA_WARNING)

        # Try clicking the category card/accordion by visible text (live MUI flow),
        # falling back to form select/combobox if present.
        via_picker = False
        if await self._click_visible_text(page, category):
            filled["category"] = category
            via_picker = True
        else:
            await self._fill_field(
                page, self.selectors.reimbursement_category, category, "category", filled, missing
            )
        if "category" not in filled:
            return await self._option_not_found(
                page, prefix="reimbursement", level="category", wanted=category, filled=filled,
                warnings=warnings, known=REIMBURSEMENT_ENTRY_CATEGORIES,
            )

        known_sub = REIMBURSEMENT_MEDICAL_SUBCATEGORIES if category == REIMBURSEMENT_ENTRY_CATEGORIES[0] else None
        if subcategory:
            if await self._click_visible_text(page, subcategory):
                filled["subcategory"] = subcategory
            else:
                return await self._option_not_found(
                    page, prefix="reimbursement", level="subcategory", wanted=subcategory, filled=filled,
                    warnings=warnings, known=known_sub,
                )

        # Subtopic navigates to /universalRequest/{group}/{topic}/{form}: wait for the form.
        await self._wait_visible(page, self.selectors.reimbursement_notes, 10_000)
        if via_picker and not subcategory:
            form_fields = (
                self.selectors.reimbursement_notes
                + self.selectors.reimbursement_amount
                + self.selectors.reimbursement_file_input
            )
            if await self._first_visible(page, form_fields) is None:
                return await self._option_not_found(
                    page, prefix="reimbursement", level="subcategory_required", wanted=category,
                    filled=filled, warnings=warnings, known=known_sub,
                )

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

        screenshot_path = await self._save_screenshot(page, "reimbursement_draft")

        draft = DraftResult(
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
        return await self._finalize(
            page,
            prefix="reimbursement",
            submit=submit,
            filled=filled,
            missing=missing,
            warnings=warnings,
            required=("category", "attachment", "notes") if "amount" not in filled else ("category", "attachment"),
            ledger_key=f"receipt:{_file_sha256(receipt)}",
            allow_duplicate=allow_duplicate,
            ledger_meta={
                "kind": "reimbursement",
                "file": receipt.name,
                "category": category,
                "subcategory": subcategory,
                "amount": round(float(amount), 2),
                "date": date,
            },
            draft_result=draft,
        )

    async def prepare_quick_medical_equipment_refund(
        self,
        file_path: str,
        submit: bool = False,
        allow_duplicate: bool = False,
        max_wizard_steps: int = 5,
    ) -> DraftResult:
        """Upload a single medical-equipment invoice to /refunds/medical-equipment OCR wizard and STOP.

        The live portal extracts amount/vendor/date server-side via OCR; the MCP never pre-fills
        those fields and never clicks continue/submit.
        """
        try:
            invoice = validate_attachment(file_path)
        except AttachmentRejected as exc:
            return _attachment_rejected(str(exc))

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
        gate = await self._login_gate(page, QUICK_MEDICAL_EQUIPMENT_REFUND_URL)
        if gate is not None:
            return gate

        filled: dict[str, Any] = {}
        missing: list[str] = []
        warnings: list[str] = []

        attached, _ = await self._attach_files(
            page,
            self.selectors.quick_medical_equipment_file_input,
            [invoice],
        )
        if attached:
            filled["invoice_upload"] = invoice.name
        else:
            missing.append("invoice_upload")

        if submit and attached and auto_submit_enabled():
            # Walk the OCR wizard: press 'המשך' until the final send button appears.
            for _ in range(max(1, max_wizard_steps)):
                await page.wait_for_timeout(2000)
                if await self._first_visible(page, self.selectors.final_submit_button) is not None:
                    break
                nxt = await self._first_visible(page, self.selectors.wizard_next_button)
                if nxt is None:
                    break
                await nxt.click()
                filled["wizard_steps"] = int(filled.get("wizard_steps", 0)) + 1

        screenshot_path = await self._save_screenshot(page, "quick_medical_equipment_refund")

        draft = DraftResult(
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
        return await self._finalize(
            page,
            prefix="quick_medical_equipment_refund",
            submit=submit,
            filled=filled,
            missing=missing,
            warnings=warnings,
            required=("invoice_upload",),
            ledger_key=f"receipt:{_file_sha256(invoice)}",
            allow_duplicate=allow_duplicate,
            ledger_meta={"kind": "quick_medical_equipment_refund", "file": invoice.name},
            draft_result=draft,
        )

    async def prepare_inquiry_draft(
        self,
        subject: str,
        category: str,
        body: str,
        attachment_paths: list[str] | None = None,
        subcategory: str = "",
        attachment_type: str = "אחר",
        submit: bool = False,
    ) -> DraftResult:
        """Fill an inquiry on /universalRequest/3; with submit=True also send it and confirm."""
        resolved_attachments: list[Path] = []
        for raw_p in attachment_paths or []:
            try:
                resolved_attachments.append(validate_attachment(raw_p))
            except AttachmentRejected as exc:
                return _attachment_rejected(str(exc))

        page = await self._ensure_context()
        await page.goto(INQUIRY_URL, wait_until="domcontentloaded", timeout=30_000)
        gate = await self._login_gate(page, INQUIRY_URL)
        if gate is not None:
            return gate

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
        if "category" not in filled:
            return await self._option_not_found(
                page, prefix="inquiry", level="category", wanted=category, filled=filled,
                warnings=warnings, known=tuple(UNIVERSAL_REQUEST_TAXONOMY),
            )

        if subcategory:
            if await self._click_visible_text(page, subcategory):
                filled["subcategory"] = subcategory
            else:
                return await self._option_not_found(
                    page, prefix="inquiry", level="subcategory", wanted=subcategory, filled=filled,
                    warnings=warnings, known=UNIVERSAL_REQUEST_TAXONOMY.get(category),
                )

        # The live topic list is a flat set of subtopic buttons; either click opens the form.
        if filled.get("subcategory") or (not subcategory and filled.get("category")):
            filled["topic_selected"] = filled.get("subcategory") or filled["category"]
        await self._wait_visible(page, self.selectors.inquiry_body, 10_000)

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

        screenshot_path = await self._save_screenshot(page, "inquiry_draft")

        draft = DraftResult(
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
        required = ["topic_selected", "body"]
        if resolved_attachments:
            required.append("attachments")
        return await self._finalize(
            page,
            prefix="inquiry",
            submit=submit,
            filled=filled,
            missing=missing,
            warnings=warnings,
            required=tuple(required),
            ledger_key=None,
            allow_duplicate=True,
            ledger_meta={},
            draft_result=draft,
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
        ensure_private_dir(self.state_dir)
        return self.state_dir / "applies_snapshot.json"

    @staticmethod
    def _parse_applies_row_text(raw_text: str) -> dict[str, str] | None:
        """Parse one /applies row and redact any accidental PII.

        Live rows are label/value pairs: source, topic, subtopic, 'מספר פנייה' <number or
        'ייקבע בהמשך'>, 'תאריך עדכון' <D.M.YYYY>, 'מצב טיפול' <status>.
        """
        safe = redact_text(raw_text).redacted_text
        lines = [ln.strip() for ln in safe.splitlines() if ln.strip()]
        if not lines:
            return None
        joined = " | ".join(lines)

        labels = {"מספר פנייה": "", "תאריך עדכון": "", "מצב טיפול": ""}
        label_idx: list[int] = []
        for i, ln in enumerate(lines):
            for label in labels:
                if ln.startswith(label):
                    label_idx.append(i)
                    rest = ln[len(label):].strip(" :-")
                    if rest:
                        labels[label] = rest
                    elif i + 1 < len(lines):
                        labels[label] = lines[i + 1]

        req_no = labels["מספר פנייה"]
        if req_no and not re.search(r"\d", req_no):
            req_no = ""  # 'ייקבע בהמשך' (number not assigned yet)
        if not req_no:
            m = _REQUEST_NUMBER_RE.search(joined) or re.search(
                r"(?:מספר\s*פנייה\s*[:\-]?\s*|#)?(\d{5,12})", joined
            )
            req_no = m.group(1) if m else ""
        else:
            m = _REQUEST_NUMBER_RE.search(req_no) or re.search(r"\d{5,12}", req_no)
            req_no = m.group(1) if (m and m.groups()) else (m.group(0) if m else req_no)

        date = labels["תאריך עדכון"]
        dm = re.search(r"\b(\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4})\b", date or joined)
        date = dm.group(1) if dm else ""

        status = labels["מצב טיפול"] or next((st for st in _KNOWN_APPLIES_STATUSES if st in joined), "")

        if not req_no and not status:
            return None

        first_label = min(label_idx) if label_idx else len(lines)
        head = [ln for ln in lines[:first_label] if ln != status]
        sources = {"פנייה באתר", "פנייה טלפונית", "פנייה יזומה מהאגף"}
        source = head[0] if head and head[0] in sources else ""
        if source:
            head = head[1:]
        title = (head[0] if head else lines[0])[:120]
        subcategory = head[1][:120] if len(head) > 1 else ""
        out = {
            "request_number": req_no,
            "title": title,
            "subcategory": subcategory,
            "last_update": date,
            "status": status or "לא זוהה סטטוס",
        }
        if source:
            out["source"] = source
        return out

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

        # The list renders after the page loads: wait for rows or an explicit empty marker.
        raw_rows: list[str] = []
        list_state = "not_detected"
        waited = 0
        while waited <= 20_000:
            for sel in self.selectors.applies_rows:
                loc = page.locator(sel)
                try:
                    cnt = int(await loc.count())
                except Exception:
                    cnt = 0
                if cnt > 0:
                    if hasattr(loc, "all_inner_texts"):
                        raw_rows = [t for t in await loc.all_inner_texts() if t.strip()]
                    else:
                        info = await self._inspect_element(loc.first)
                        raw_rows = [info["text"]] if info.get("text") else []
                    if raw_rows:
                        list_state = "rows"
                        break
            if raw_rows:
                break
            if await self._first_visible(page, self.selectors.applies_empty_indicators) is not None:
                list_state = "empty"
                break
            await page.wait_for_timeout(1000)
            waited += 1000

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
        had_snapshot = snap_file.exists()
        previous: dict[str, dict[str, str]] = {}
        if had_snapshot:
            try:
                previous = load_inquiry_snapshot(json.loads(snap_file.read_text(encoding="utf-8")))
            except Exception:
                previous = {}

        current_items: dict[str, dict[str, str]] = {}
        new_inquiries: list[dict[str, str]] = []
        status_changes: list[dict[str, str]] = []
        number_assigned: list[dict[str, str]] = []
        used: set[str] = set()

        # Numbered inquiries first, so an exact number match wins over a topic match.
        for item in sorted(inquiries, key=lambda it: not it["request_number"]):
            current_items[inquiry_key(item)] = {
                k: item.get(k, "") for k in ("request_number", "title", "subcategory", "last_update", "status")
            }
            match = match_previous_inquiry(item, previous, used)
            if match is None:
                new_inquiries.append(item)
                continue
            used.add(match)
            before = previous[match]
            if item["request_number"] and not before.get("request_number"):
                number_assigned.append({**item, "previous_key": "(no number yet)"})
            if before.get("status") != item["status"]:
                status_changes.append({**item, "previous_status": before.get("status", "")})

        warnings: list[str] = []
        if list_state == "not_detected" or (list_state == "rows" and not inquiries):
            # Never overwrite a good snapshot with an empty read: the next run would then
            # report every request as new.
            warnings.append(
                "רשימת הפניות לא זוהתה בעמוד (ייתכן שלא נטענה או שהמבנה השתנה). "
                "הסטטוסים השמורים לא עודכנו. הרץ check_portal_selectors על /applies."
            )
            screenshot = await self._save_screenshot(page, "applies_not_detected")
            return {
                "read_only": True,
                "submitted": False,
                "authenticated": True,
                "page_url": page.url,
                "list_state": list_state,
                "total_inquiries": None,
                "new_inquiries": [],
                "status_changes": [],
                "all_inquiries": [],
                "first_run": not had_snapshot,
                "warnings": warnings,
                "screenshot_path": screenshot,
                "disclaimer": DISCLAIMER_HE,
            }

        write_private(snap_file, json.dumps({"version": 2, "items": current_items}, ensure_ascii=False, indent=2))

        return {
            "read_only": True,
            "submitted": False,
            "authenticated": True,
            "page_url": page.url,
            "total_inquiries": len(inquiries),
            "new_inquiries": new_inquiries,
            "status_changes": status_changes,
            "number_assigned": number_assigned,
            "all_inquiries": inquiries,
            "list_state": list_state,
            "first_run": not had_snapshot,
            "disclaimer": DISCLAIMER_HE,
        }

    def _threads_path(self) -> Path:
        ensure_private_dir(self.state_dir)
        return self.state_dir / "inquiry_threads.json"

    async def read_inquiry_messages(
        self, request_number: str = "", only_new: bool = False, limit: int = 20
    ) -> dict[str, Any]:
        """Read-only: open each /applies inquiry and return its newest message.

        Each inquiry is an MUI accordion; its header (button.MuiAccordionSummary-root) is
        clicked only to expand it, and the thread inside is read (oldest message last). The
        thread is redacted and fingerprinted, and compared with the previous run, so
        has_new_message says reliably whether something was posted since the last read.
        """
        page = await self._ensure_context()
        await page.goto(APPLIES_URL, wait_until="domcontentloaded", timeout=30_000)
        if await self._is_on_login_page(page):
            return {
                "read_only": True,
                "authenticated": False,
                "status": "login_required",
                "message": "יש להתחבר תחילה לאזור האישי באמצעות ensure_shikum_session().",
                "disclaimer": DISCLAIMER_HE,
            }

        sel = self.selectors
        accordions = None
        waited = 0
        while waited <= 20_000:
            for cand in sel.applies_accordion:
                loc = page.locator(cand)
                try:
                    if int(await loc.count()) > 0:
                        accordions = loc
                        break
                except Exception:
                    continue
            if accordions is not None:
                break
            if await self._first_visible(page, sel.applies_empty_indicators) is not None:
                return {
                    "read_only": True,
                    "authenticated": True,
                    "list_state": "empty",
                    "inquiries": [],
                    "disclaimer": DISCLAIMER_HE,
                }
            await page.wait_for_timeout(1000)
            waited += 1000
        if accordions is None:
            return {
                "read_only": True,
                "authenticated": True,
                "list_state": "not_detected",
                "inquiries": [],
                "warnings": ["רשימת הפניות לא זוהתה בעמוד. הרץ check_portal_selectors על /applies."],
                "screenshot_path": await self._save_screenshot(page, "applies_threads_not_detected", scope="full"),
                "disclaimer": DISCLAIMER_HE,
            }

        threads_file = self._threads_path()
        first_run = not threads_file.exists()
        try:
            state: dict[str, Any] = json.loads(threads_file.read_text(encoding="utf-8")) if not first_run else {}
        except Exception:
            state = {}
        wanted = re.sub(r"\s", "", request_number or "")
        limit = max(1, min(int(limit), 100))

        results: list[dict[str, Any]] = []
        touched: set[str] = set()  # state keys already rewritten in this run
        total = int(await accordions.count())
        for i in range(min(total, 200)):
            if len(results) >= limit:
                break
            acc = accordions.nth(i)
            summary = None
            for cand in sel.applies_accordion_summary:
                loc = acc.locator(cand).first
                try:
                    if int(await loc.count()) > 0:
                        summary = loc
                        break
                except Exception:
                    continue
            if summary is None:
                continue
            summary_text = str(await summary.inner_text())
            if wanted and wanted not in re.sub(r"\s", "", summary_text):
                continue
            parsed = self._parse_applies_row_text(summary_text) or {
                "request_number": "",
                "title": redact_text(summary_text).redacted_text.strip().splitlines()[0][:120] if summary_text.strip() else "",
                "subcategory": "",
                "last_update": "",
                "status": "",
            }

            # Expand (read-only). Never a submit control.
            try:
                expanded = await summary.get_attribute("aria-expanded")
            except Exception:
                expanded = None
            if expanded != "true":
                info = await self._inspect_element(summary)
                if info.get("type") == "submit":
                    continue
                await summary.click()
                await page.wait_for_timeout(800)

            details_text = ""
            for cand in sel.applies_accordion_details:
                loc = acc.locator(cand).first
                try:
                    if int(await loc.count()) > 0:
                        details_text = str(await loc.inner_text())
                        if details_text.strip():
                            break
                except Exception:
                    continue
            if not details_text.strip():
                whole = str(await acc.inner_text())
                details_text = whole.replace(summary_text, "", 1) if summary_text and summary_text in whole else whole

            safe = redact_text(details_text).redacted_text.strip()
            messages = split_thread_messages(safe)
            key = inquiry_key(parsed)
            digest = hashlib.sha256(safe.encode("utf-8")).hexdigest()
            before = state.get(key)
            if before is None:
                # A number may have been assigned (or the date moved) since the last read:
                # match by topic + sub-topic (+ date), as check_inquiry_updates does.
                prev_items = {k: v.get("item", {}) for k, v in state.items() if isinstance(v, dict)}
                match = match_previous_inquiry(parsed, prev_items, touched)
                before = state.get(match) if match else None
                if match:
                    state.pop(match, None)
            has_new = before is None or before.get("thread_hash") != digest
            touched.add(key)
            state[key] = {
                "thread_hash": digest,
                "message_count": len(messages),
                "item": {k: parsed.get(k, "") for k in ("request_number", "title", "subcategory", "last_update", "status")},
                "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            if only_new and not has_new:
                continue
            newest = messages[0] if messages else ""
            results.append(
                {
                    **parsed,
                    "has_new_message": has_new,
                    "message_count": len(messages),
                    "previous_message_count": (before or {}).get("message_count"),
                    "newest_message": newest[:1500],
                    "newest_message_truncated": len(newest) > 1500,
                }
            )

        write_private(threads_file, json.dumps(state, ensure_ascii=False, indent=2))
        return {
            "read_only": True,
            "authenticated": True,
            "list_state": "rows",
            "first_run": first_run,
            "inquiries_on_page": total,
            "inquiries": results,
            "new_message_count": sum(1 for r in results if r["has_new_message"]),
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
