"""Unit tests for ShikumBrowserManager with mocked Playwright pages.

Strictly verifies Draft-Only guardrails:
- Fields are filled (native <select>, <input>, <textarea>, and ARIA/Angular Material comboboxes)
- Files are attached via set_input_files
- Verification screenshot is saved locally
- submitted is ALWAYS False
- NO submit button is ever clicked, and Enter is never pressed
- diagnose_selectors() is 100% read-only
- Browser always launches with headless=False
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from shikum_mcp import DISCLAIMER_HE
from shikum_mcp.browser import ShikumBrowserManager
from shikum_mcp.selectors import INQUIRY_URL, REIMBURSEMENT_URL, PortalSelectors


@dataclass
class FakeElement:
    selector: str
    tag: str = "input"
    role: str = ""
    haspopup: str = ""
    el_type: str = "text"
    text: str = ""
    visible: bool = True
    is_submit: bool = False
    value: Any = None
    files: Any = None
    clicks: int = 0
    presses: list[str] = field(default_factory=list)
    opens_options: list[FakeElement] = field(default_factory=list)


class FakeLocator:
    def __init__(self, page: "FakePage", selector: str, element: FakeElement | None) -> None:
        self._page = page
        self._selector = selector
        self._el = element

    @property
    def first(self) -> "FakeLocator":
        return self

    async def count(self) -> int:
        return 1 if self._el is not None else 0

    async def is_visible(self) -> bool:
        return bool(self._el is not None and self._el.visible)

    async def evaluate(self, _expr: str) -> dict[str, str]:
        assert self._el is not None
        return {
            "tag": self._el.tag,
            "role": self._el.role,
            "haspopup": self._el.haspopup,
            "type": self._el.el_type,
            "text": self._el.text,
        }

    async def select_option(self, label: str | None = None, value: str | None = None) -> None:
        assert self._el is not None
        self._el.value = label if label is not None else value
        self._page.actions.append(("select_option", self._selector, self._el.value))

    async def fill(self, value: str) -> None:
        assert self._el is not None
        self._el.value = value
        self._page.actions.append(("fill", self._selector, value))

    async def click(self) -> None:
        assert self._el is not None
        self._el.clicks += 1
        self._page.actions.append(("click", self._selector, self._el.text))
        if self._el.is_submit:
            self._page.submit_clicks.append(self._selector)
        for opt in self._el.opens_options:
            opt.visible = True

    async def press(self, key: str) -> None:
        assert self._el is not None
        self._el.presses.append(key)
        self._page.actions.append(("press", self._selector, key))

    async def set_input_files(self, files: str | list[str]) -> None:
        assert self._el is not None
        self._el.files = files
        self._page.actions.append(("set_input_files", self._selector, files))


class FakePage:
    def __init__(self, elements: dict[str, FakeElement], url: str = REIMBURSEMENT_URL) -> None:
        self._elements = elements
        self.url = url
        self.actions: list[tuple[str, str, Any]] = []
        self.submit_clicks: list[str] = []
        self.screenshots: list[str] = []
        self.goto_urls: list[str] = []

    def is_closed(self) -> bool:
        return False

    async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30_000) -> None:
        self.url = url
        self.goto_urls.append(url)

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector, self._elements.get(selector))

    async def screenshot(self, path: str, full_page: bool = True) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x89PNG\r\n\x1a\nFAKE_DRAFT_SCREENSHOT")
        self.screenshots.append(str(p))

    async def wait_for_timeout(self, ms: int) -> None:
        return None


def _make_manager_with_page(tmp_path: Path, page: FakePage, selectors: PortalSelectors | None = None) -> ShikumBrowserManager:
    mgr = ShikumBrowserManager(
        profile_dir=tmp_path / "profile",
        screenshot_dir=tmp_path / "screenshots",
        selectors=selectors or PortalSelectors(),
    )
    mgr._context = object()
    mgr._page = page
    return mgr


def test_prepare_reimbursement_draft_native_select_never_submits(tmp_path: Path):
    receipt = tmp_path / "pharmacy_receipt.pdf"
    receipt.write_bytes(b"%PDF-1.4 fake")

    elements = {
        "select[name*='category' i]": FakeElement(
            selector="select[name*='category' i]", tag="select"
        ),
        "input[name*='amount' i]": FakeElement(
            selector="input[name*='amount' i]", tag="input"
        ),
        "input[type='date']": FakeElement(
            selector="input[type='date']", tag="input", el_type="date"
        ),
        "textarea[name*='note' i]": FakeElement(
            selector="textarea[name*='note' i]", tag="textarea"
        ),
        "input[type='file']": FakeElement(
            selector="input[type='file']", tag="input", el_type="file"
        ),
        "button[type='submit']": FakeElement(
            selector="button[type='submit']",
            tag="button",
            el_type="submit",
            text="שלח",
            is_submit=True,
        ),
        "button:has-text('שלח')": FakeElement(
            selector="button:has-text('שלח')",
            tag="button",
            el_type="submit",
            text="שלח",
            is_submit=True,
        ),
    }
    page = FakePage(elements)
    mgr = _make_manager_with_page(tmp_path, page)

    result = asyncio.run(
        mgr.prepare_reimbursement_draft(
            file_path=str(receipt),
            category="תרופות וציוד רפואי",
            amount=185.9,
            date="2026-10-21",
            notes="קבלה 458921",
        )
    )

    assert result.submitted is False
    assert result.status == "draft_ready_awaiting_manual_submit"
    assert result.disclaimer == DISCLAIMER_HE
    assert result.missing_fields == []
    assert result.filled_fields == {
        "category": "תרופות וציוד רפואי",
        "amount": "185.90",
        "date": "2026-10-21",
        "notes": "קבלה 458921",
        "attachment": "pharmacy_receipt.pdf",
    }
    assert elements["select[name*='category' i]"].value == "תרופות וציוד רפואי"
    assert elements["input[name*='amount' i]"].value == "185.90"
    assert elements["input[type='date']"].value == "2026-10-21"
    assert elements["textarea[name*='note' i]"].value == "קבלה 458921"
    assert elements["input[type='file']"].files == str(receipt.resolve())

    # Verification screenshot saved on disk
    assert result.screenshot_path is not None
    assert Path(result.screenshot_path).exists()
    assert len(page.screenshots) == 1

    # HARD GUARDRAIL: Zero submit clicks ever
    assert page.submit_clicks == []
    assert elements["button[type='submit']"].clicks == 0
    assert elements["button:has-text('שלח')"].clicks == 0


def test_prepare_reimbursement_draft_aria_combobox_mat_select(tmp_path: Path):
    receipt = tmp_path / "physio.pdf"
    receipt.write_bytes(b"%PDF-1.4 fake")

    option_selector = 'mat-option:has-text("טיפולים רפואיים ופיזיותרפיה")'
    option_el = FakeElement(
        selector=option_selector,
        tag="mat-option",
        role="option",
        text="טיפולים רפואיים ופיזיותרפיה",
        visible=False,  # Becomes visible only after mat-select is clicked
    )
    mat_select_sel = "mat-select[formcontrolname*='category' i]"
    elements = {
        mat_select_sel: FakeElement(
            selector=mat_select_sel,
            tag="mat-select",
            role="combobox",
            haspopup="listbox",
            opens_options=[option_el],
        ),
        option_selector: option_el,
        "input[aria-label*='סכום']": FakeElement(
            selector="input[aria-label*='סכום']", tag="input"
        ),
        "input[aria-label*='תאריך']": FakeElement(
            selector="input[aria-label*='תאריך']", tag="input"
        ),
        "input[type='file']": FakeElement(
            selector="input[type='file']", tag="input", el_type="file"
        ),
        "button:has-text('אישור ושליחה')": FakeElement(
            selector="button:has-text('אישור ושליחה')",
            tag="button",
            el_type="submit",
            text="אישור ושליחה",
            is_submit=True,
        ),
    }
    page = FakePage(elements)
    mgr = _make_manager_with_page(tmp_path, page)

    result = asyncio.run(
        mgr.prepare_reimbursement_draft(
            file_path=str(receipt),
            category="טיפולים רפואיים ופיזיותרפיה",
            amount=1250.0,
            date="2026-11-05",
        )
    )

    assert result.submitted is False
    assert result.missing_fields == []
    assert result.filled_fields["category"] == "טיפולים רפואיים ופיזיותרפיה"
    assert result.filled_fields["amount"] == "1250.00"
    assert result.filled_fields["attachment"] == "physio.pdf"
    assert elements[mat_select_sel].clicks == 1
    assert option_el.clicks == 1
    assert Path(result.screenshot_path or "").exists()

    # Never clicked submit, never pressed Enter
    assert page.submit_clicks == []
    assert not any(act == "press" and val == "Enter" for act, _, val in page.actions)


def test_prepare_inquiry_draft_fills_attaches_screenshots_and_never_submits(tmp_path: Path):
    att1 = tmp_path / "doc1.pdf"
    att2 = tmp_path / "doc2.pdf"
    att1.write_bytes(b"%PDF-1.4 one")
    att2.write_bytes(b"%PDF-1.4 two")

    opt_sel = '[role=\'option\']:has-text("הבראה")'
    opt_el = FakeElement(
        selector=opt_sel,
        tag="li",
        role="option",
        text="הבראה",
        visible=False,
    )
    combo_sel = "[role='combobox'][aria-label*='תחום']"
    elements = {
        combo_sel: FakeElement(
            selector=combo_sel,
            tag="div",
            role="combobox",
            haspopup="listbox",
            opens_options=[opt_el],
        ),
        opt_sel: opt_el,
        "input[name*='subject' i]": FakeElement(
            selector="input[name*='subject' i]", tag="input"
        ),
        "textarea[name*='body' i]": FakeElement(
            selector="textarea[name*='body' i]", tag="textarea"
        ),
        "input[type='file']": FakeElement(
            selector="input[type='file']", tag="input", el_type="file"
        ),
        "button[type='submit']": FakeElement(
            selector="button[type='submit']",
            tag="button",
            el_type="submit",
            text="שליחה",
            is_submit=True,
        ),
    }
    page = FakePage(elements, url=INQUIRY_URL)
    mgr = _make_manager_with_page(tmp_path, page)

    result = asyncio.run(
        mgr.prepare_inquiry_draft(
            subject="בירור יתרת ימי הבראה",
            category="הבראה",
            body="שלום רב, אשמח לברר את יתרת ימי ההבראה השנתית שלי.",
            attachment_paths=[str(att1), str(att2)],
        )
    )

    assert result.submitted is False
    assert result.status == "draft_ready_awaiting_manual_submit"
    assert result.disclaimer == DISCLAIMER_HE
    assert result.missing_fields == []
    assert result.filled_fields == {
        "category": "הבראה",
        "subject": "בירור יתרת ימי הבראה",
        "body": "שלום רב, אשמח לברר את יתרת ימי ההבראה השנתית שלי.",
        "attachments": ["doc1.pdf", "doc2.pdf"],
    }
    assert elements["input[type='file']"].files == [str(att1.resolve()), str(att2.resolve())]
    assert result.screenshot_path is not None and Path(result.screenshot_path).exists()

    # HARD GUARDRAIL: submit button NEVER clicked
    assert page.submit_clicks == []
    assert elements["button[type='submit']"].clicks == 0


def test_fill_field_refuses_to_click_submit_button_even_if_matched(tmp_path: Path):
    receipt = tmp_path / "r.txt"
    receipt.write_text("ok", encoding="utf-8")

    # Misconfigured category selector pointing at a submit button
    bad_selectors = PortalSelectors(reimbursement_category=("button[type='submit']",))
    submit_btn = FakeElement(
        selector="button[type='submit']",
        tag="button",
        el_type="submit",
        text="שלח",
        is_submit=True,
    )
    page = FakePage({"button[type='submit']": submit_btn})
    mgr = _make_manager_with_page(tmp_path, page, selectors=bad_selectors)

    result = asyncio.run(
        mgr.prepare_reimbursement_draft(
            file_path=str(receipt),
            category="תרופות",
            amount=50.0,
            date="2026-10-01",
        )
    )

    assert result.submitted is False
    assert "category" in result.missing_fields
    assert submit_btn.clicks == 0
    assert page.submit_clicks == []


def test_diagnose_selectors_is_strictly_read_only(tmp_path: Path):
    elements = {
        "button:has-text('התנתקות')": FakeElement(
            selector="button:has-text('התנתקות')", tag="button", text="התנתקות"
        ),
        "input[name*='amount' i]": FakeElement(
            selector="input[name*='amount' i]", tag="input"
        ),
        "input[type='file']": FakeElement(
            selector="input[type='file']", tag="input", el_type="file"
        ),
        "button[type='submit']": FakeElement(
            selector="button[type='submit']",
            tag="button",
            el_type="submit",
            text="שלח",
            is_submit=True,
        ),
    }
    page = FakePage(elements, url=REIMBURSEMENT_URL)
    mgr = _make_manager_with_page(tmp_path, page)

    report = asyncio.run(mgr.diagnose_selectors())

    assert report["read_only"] is True
    assert report["submitted"] is False
    assert report["logged_in"] is True
    assert report["page_url"] == REIMBURSEMENT_URL
    assert report["disclaimer"] == DISCLAIMER_HE
    assert "reimbursement_amount" in report["summary"]["matched_groups"]
    assert "reimbursement_notes" in report["summary"]["unmatched_groups"]
    assert report["groups"]["reimbursement_amount"]["first_visible_selector"] == "input[name*='amount' i]"

    # Strictly read-only: ZERO mutations, clicks, fills, or submissions
    assert page.actions == []
    assert page.submit_clicks == []

    # Rejects external non-shikum URLs
    with pytest.raises(ValueError, match="shikum.mod.gov.il"):
        asyncio.run(mgr.diagnose_selectors(url="https://evil.example.com"))


def test_ensure_context_enforces_headless_false(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured_kwargs: dict[str, Any] = {}

    class _FakeContext:
        def __init__(self) -> None:
            self.pages = [FakePage({})]

        async def close(self) -> None:
            return None

    class _FakeChromium:
        async def launch_persistent_context(self, **kwargs: Any) -> _FakeContext:
            captured_kwargs.update(kwargs)
            return _FakeContext()

    class _FakePW:
        chromium = _FakeChromium()

        async def stop(self) -> None:
            return None

    class _FakeAsyncPlaywright:
        async def start(self) -> _FakePW:
            return _FakePW()

    import playwright.async_api as pw_async

    monkeypatch.setattr(pw_async, "async_playwright", lambda: _FakeAsyncPlaywright())

    mgr = ShikumBrowserManager(
        profile_dir=tmp_path / "prof",
        screenshot_dir=tmp_path / "shots",
    )
    asyncio.run(mgr._ensure_context())

    assert captured_kwargs["headless"] is False
    assert captured_kwargs["user_data_dir"] == str(tmp_path / "prof")
    assert captured_kwargs["locale"] == "he-IL"
