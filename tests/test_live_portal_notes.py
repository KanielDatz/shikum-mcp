"""Fixes from field notes on the live portal (running unattended in a container).

- a visible warning when no config file is found (instead of silently using the defaults)
- an unknown category / subcategory stops with the options seen on the page
- screenshots cropped to the form area
- login code: ready chat message, digits taken from a free-text reply, expiry status
- /applies: unnumbered inquiries that later get a number are not reported as new
- read_inquiry_messages: newest message per inquiry, diffed against the previous run
- examples/imap_otp_reader.py: parses only the portal's code mail
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import time
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import shikum_mcp.server as srv
from shikum_mcp.browser import (
    extract_otp_code,
    inquiry_key,
    load_inquiry_snapshot,
    match_previous_inquiry,
    split_thread_messages,
)
from shikum_mcp.onboarding import run_checks
from shikum_mcp.settings import config_file_warning, load_settings, save_settings

from test_browser import FakeElement, FakePage, _make_manager_with_page
from test_container_login_fixes import _email_four_box_page
from test_login_and_submit import VALID_ID

ROOT = Path(__file__).resolve().parents[1]


# ---------------- config file warning ----------------


def test_missing_config_file_is_reported_not_silent(tmp_path: Path):
    warning = config_file_warning()
    assert warning and "SHIKUM_CONFIG_FILE points to" in warning and "drafts_only" in warning
    checks = {c["check"]: c for c in run_checks()}
    # an explicit SHIKUM_CONFIG_FILE that does not exist is a lost volume: fail, not warn
    assert checks["config_file"]["status"] == "fail"

    save_settings({"max_file_mb": 5})
    assert config_file_warning() is None
    assert {c["check"]: c for c in run_checks()}["config_file"]["status"] == "ok"


def test_missing_default_config_file_explains_containers(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHIKUM_CONFIG_FILE")
    warning = config_file_warning()
    assert warning and "No config file" in warning and "SHIKUM_CONFIG_FILE" in warning
    assert {c["check"]: c for c in run_checks()}["config_file"]["status"] == "warn"


def test_get_shikum_settings_carries_the_warning():
    assert "config_warning" in srv.get_shikum_settings()
    save_settings({"max_file_mb": 5})
    assert "config_warning" not in srv.get_shikum_settings()


# ---------------- category / subcategory not found ----------------


def _picker_page() -> tuple[FakePage, dict[str, FakeElement]]:
    """/reimbursements: topic cards; clicking one shows sub-topic cards (no form yet)."""
    cards = FakeElement(
        selector="button[aria-label^='נווט אל']",
        tag="button",
        row_texts=["תרופות, ציוד וטיפול רפואי\nתיאור קצר", "טיפול נפשי עבורך ועבור המשפחה", "רכב ונסיעות"],
    )
    family = FakeElement(
        selector='button:has-text("טיפול נפשי עבורך ועבור המשפחה")',
        tag="button",
        text="טיפול נפשי עבורך ועבור המשפחה",
    )
    elements = {cards.selector: cards, family.selector: family}
    page = FakePage(elements)
    return page, elements


def test_unknown_category_stops_and_lists_the_options(tmp_path: Path):
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF-1.4")
    page, elements = _picker_page()
    mgr = _make_manager_with_page(tmp_path, page)
    out = asyncio.run(
        mgr.prepare_reimbursement_draft(file_path=str(receipt), category="טיפול פסיכולוגי", amount=300, date="2026-12-01")
    ).to_dict()
    assert out["status"] == "category_not_found" and out["submitted"] is False
    assert out["missing_fields"] == ["category"]
    assert out["available_options"] == [
        "תרופות, ציוד וטיפול רפואי",
        "טיפול נפשי עבורך ועבור המשפחה",
        "רכב ונסיעות",
    ]
    assert "טיפול נפשי עבורך ועבור המשפחה" in out["known_options"]
    # nothing was filled or attached
    assert not any(a[0] in {"fill", "set_input_files"} for a in page.actions)
    assert page.submit_clicks == []


def test_unknown_subcategory_stops(tmp_path: Path):
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF-1.4")
    page, _ = _picker_page()
    mgr = _make_manager_with_page(tmp_path, page)
    out = asyncio.run(
        mgr.prepare_reimbursement_draft(
            file_path=str(receipt),
            category="טיפול נפשי עבורך ועבור המשפחה",
            subcategory="טיפול לבני משפחה",
            amount=300,
            date="2026-12-01",
        )
    ).to_dict()
    assert out["status"] == "subcategory_not_found"
    assert out["filled_fields"] == {"category": "טיפול נפשי עבורך ועבור המשפחה"}
    assert out["available_options"]
    assert not any(a[0] in {"fill", "set_input_files"} for a in page.actions)


def test_topic_that_needs_a_subcategory_says_so(tmp_path: Path):
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF-1.4")
    page, _ = _picker_page()
    mgr = _make_manager_with_page(tmp_path, page)
    out = asyncio.run(
        mgr.prepare_reimbursement_draft(
            file_path=str(receipt), category="טיפול נפשי עבורך ועבור המשפחה", amount=300, date="2026-12-01"
        )
    ).to_dict()
    assert out["status"] == "subcategory_required" and out["missing_fields"] == ["subcategory"]


def test_unknown_inquiry_topic_stops(tmp_path: Path):
    page, _ = _picker_page()
    mgr = _make_manager_with_page(tmp_path, page)
    out = asyncio.run(mgr.prepare_inquiry_draft(subject="x", category="נושא שלא קיים", body="שלום")).to_dict()
    assert out["status"] == "category_not_found"
    assert len(out["known_options"]) >= 10  # the offline 13-topic taxonomy
    assert not any(a[0] in {"fill", "set_input_files"} for a in page.actions)


# ---------------- screenshots ----------------


def test_screenshot_is_cropped_to_the_form(tmp_path: Path):
    shots: list[dict[str, Any]] = []
    form = FakeElement(selector="main form", tag="form")
    page = FakePage({"main form": form})
    mgr = _make_manager_with_page(tmp_path, page)

    orig_locator = page.locator

    def locator(sel: str):
        loc = orig_locator(sel)
        if sel == "main form":
            async def screenshot(**kwargs: Any) -> None:
                Path(kwargs["path"]).write_bytes(b"\x89PNG form")
                shots.append(kwargs)

            loc.screenshot = screenshot  # type: ignore[attr-defined]
        return loc

    page.locator = locator  # type: ignore[assignment]
    path = asyncio.run(mgr._save_screenshot(page, "x"))
    assert Path(path).read_bytes() == b"\x89PNG form"
    assert len(shots) == 1 and "mask" in shots[0]  # masking applies to the crop too
    assert page.screenshots == []

    save_settings({"screenshot_scope": "full"})
    asyncio.run(mgr._save_screenshot(page, "y"))
    assert len(page.screenshots) == 1


def test_screenshot_falls_back_to_full_page_without_a_form(tmp_path: Path):
    page = FakePage({})
    mgr = _make_manager_with_page(tmp_path, page)
    asyncio.run(mgr._save_screenshot(page, "x"))
    assert len(page.screenshots) == 1


def test_agent_may_set_screenshot_scope_either_way():
    out = srv.configure_shikum({"screenshot_scope": "full"})
    assert out["applied"] == {"screenshot_scope": "full"}
    assert load_settings().screenshot_scope == "full"
    assert srv.configure_shikum({"screenshot_scope": "everything"})["refused"]


# ---------------- login code ----------------


@pytest.mark.parametrize(
    "typed,code",
    [("1234", "1234"), ("12 34", "1234"), ("12-34", "1234"), ("הקוד הוא 5678", "5678"), ("code: 90123.", "90123")],
)
def test_code_is_taken_from_a_free_text_reply(typed: str, code: str):
    assert extract_otp_code(typed) == code


@pytest.mark.parametrize("typed", ["", "abc", "123", "1234 and 5678"])
def test_no_or_ambiguous_code_is_refused(typed: str):
    assert extract_otp_code(typed) is None


@pytest.fixture
def login_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for key in ("SHIKUM_LOGIN_PHONE", "SHIKUM_LOGIN_METHOD", "SHIKUM_PROXY", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(tmp_path / "none.json"))
    monkeypatch.setenv("SHIKUM_ID_NUMBER", VALID_ID)
    monkeypatch.setenv("SHIKUM_LOGIN_EMAIL", "me@example.com")


def test_otp_required_has_a_ready_chat_message(tmp_path: Path, login_env):
    page, _ = _email_four_box_page()
    mgr = _make_manager_with_page(tmp_path, page)
    out = asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
    assert out["status"] == "otp_required"
    assert "4 ספרות" in out["ask_account_holder"] and "תקף עד" in out["ask_account_holder"]
    assert "4-digit" in out["ask_account_holder_en"]
    assert "ask_account_holder" in out["agent_instructions"]
    blob = json.dumps(out, ensure_ascii=False)
    assert VALID_ID not in blob and "me@example.com" not in blob

    done = asyncio.run(mgr.submit_login_otp("הקוד הוא 1234"))
    assert done["status"] == "logged_in"


def test_late_code_is_reported_as_expired(tmp_path: Path, login_env):
    page, els = _email_four_box_page()
    mgr = _make_manager_with_page(tmp_path, page)
    asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
    els["#continue-valid-button"].opens_options = []  # the portal does not accept it
    mgr._code_requested_at = time.time() - 400
    out = asyncio.run(mgr.submit_login_otp("1234"))
    assert out["status"] == "otp_expired" and "ensure_shikum_session" in out["message"]


# ---------------- /applies snapshot matching ----------------


def _item(num: str, title: str = "טיפול נפשי", sub: str = "טיפול נפשי לבני משפחה", date: str = "1.12.2026", status: str = "בטיפול"):
    return {"request_number": num, "title": title, "subcategory": sub, "last_update": date, "status": status}


def test_inquiry_that_gets_a_number_is_not_new():
    before = _item("")
    previous = {inquiry_key(before): before}
    later = _item("26-1234567", date="3.12.2026")
    assert match_previous_inquiry(later, previous, set()) == inquiry_key(before)


def test_two_unnumbered_same_topic_prefer_the_same_date():
    a, b = _item("", date="1.12.2026"), _item("", date="2.12.2026")
    previous = {inquiry_key(a): a, inquiry_key(b): b}
    assert match_previous_inquiry(_item("26-7654321", date="2.12.2026"), previous, set()) == inquiry_key(b)
    # ambiguous (two candidates, no date match): treated as new rather than guessed
    assert match_previous_inquiry(_item("26-7654321", date="9.12.2026"), previous, set()) is None


def test_old_snapshot_format_still_reads():
    old = {"26-1111111": "בטיפול", "טיפול נפשי": "בהמתנה לטיפול"}
    items = load_inquiry_snapshot(old)
    assert items["26-1111111"]["request_number"] == "26-1111111"
    assert items["טיפול נפשי"]["title"] == "טיפול נפשי"
    assert match_previous_inquiry(_item("26-2222222"), items, set()) == "טיפול נפשי"


class _AppliesLocator:
    """Minimal /applies DOM: accordions, each with a header button and a details body."""

    def __init__(self, page: "_AppliesPage", sel: str, idx: int | None = None, parent: int | None = None):
        self.page, self.sel, self.idx, self.parent = page, sel, idx, parent

    @property
    def first(self) -> "_AppliesLocator":
        return self

    def nth(self, i: int) -> "_AppliesLocator":
        return _AppliesLocator(self.page, self.sel, i)

    def locator(self, sel: str) -> "_AppliesLocator":
        return _AppliesLocator(self.page, sel, parent=self.idx)

    async def count(self) -> int:
        if self.sel == ".MuiAccordion-root" and self.parent is None:
            return len(self.page.items)
        if self.parent is not None and self.sel in ("button.MuiAccordionSummary-root", ".MuiAccordionDetails-root"):
            return 1
        return 0

    async def is_visible(self) -> bool:
        return await self.count() > 0

    def _it(self) -> dict[str, Any]:
        return self.page.items[self.parent if self.parent is not None else self.idx]

    async def inner_text(self) -> str:
        it = self._it()
        if self.sel == "button.MuiAccordionSummary-root":
            return it["summary"]
        if self.sel == ".MuiAccordionDetails-root":
            return it["details"] if it["expanded"] else ""
        return it["summary"] + "\n" + (it["details"] if it["expanded"] else "")

    async def get_attribute(self, name: str) -> str:
        return "true" if self._it()["expanded"] else "false"

    async def evaluate(self, _expr: str) -> dict[str, str]:
        return {"tag": "button", "type": "button", "text": self._it()["summary"]}

    async def click(self) -> None:
        self._it()["expanded"] = True
        self.page.clicks.append(self.sel)


class _AppliesPage:
    url = "https://myshikum.mod.gov.il/applies"

    def __init__(self, items: list[dict[str, Any]]):
        self.items, self.clicks = items, []

    def is_closed(self) -> bool:
        return False

    async def goto(self, url: str, **_: Any) -> None:
        self.url = url

    def locator(self, sel: str) -> _AppliesLocator:
        return _AppliesLocator(self, sel)

    async def wait_for_timeout(self, ms: int) -> None:
        return None

    async def screenshot(self, path: str, **_: Any) -> None:
        Path(path).write_bytes(b"\x89PNG")


def _summary(num: str, status: str = "בטיפול") -> str:
    return (
        f"פנייה באתר\nטיפול נפשי עבורך ועבור המשפחה\nטיפול נפשי לבני משפחה\n"
        f"מספר פנייה\n{num or 'ייקבע בהמשך'}\nתאריך עדכון\n2.12.2026\nמצב טיפול\n{status}"
    )


def test_read_inquiry_messages_reports_only_what_changed(tmp_path: Path):
    items = [
        {"summary": _summary("26-1234567"), "details": "2.12.2026 נציג\nהבקשה בבדיקה\n1.12.2026 פנייה\nמצורפת קבלה", "expanded": False},
        {"summary": _summary(""), "details": "1.12.2026 פנייה\nשאלה כללית", "expanded": False},
    ]
    page = _AppliesPage(items)
    mgr = _make_manager_with_page(tmp_path, page)  # type: ignore[arg-type]
    mgr.state_dir = tmp_path / "state"

    first = asyncio.run(mgr.read_inquiry_messages())
    assert first["first_run"] is True and first["new_message_count"] == 2
    top = first["inquiries"][0]
    assert top["request_number"] == "26-1234567" and top["message_count"] == 2
    assert top["newest_message"].startswith("2.12.2026 נציג")  # newest first: the portal lists the oldest last
    assert page.clicks.count("button.MuiAccordionSummary-root") == 2  # expanded, nothing else clicked

    # Second run: nothing changed.
    for it in items:
        it["expanded"] = False
    again = asyncio.run(mgr.read_inquiry_messages(only_new=True))
    assert again["first_run"] is False and again["inquiries"] == []

    # A reply arrives on the first; the second gets its number. Only the reply is new.
    items[0]["details"] = "3.12.2026 נציג\nאושר\n" + items[0]["details"]
    items[1]["summary"] = _summary("26-7654321")
    for it in items:
        it["expanded"] = False
    third = asyncio.run(mgr.read_inquiry_messages())
    by_num = {r["request_number"]: r for r in third["inquiries"]}
    assert by_num["26-1234567"]["has_new_message"] is True
    assert by_num["26-1234567"]["newest_message"].startswith("3.12.2026 נציג\nאושר")
    assert by_num["26-1234567"]["previous_message_count"] == 2
    assert by_num["26-7654321"]["has_new_message"] is False


def test_read_inquiry_messages_one_request(tmp_path: Path):
    items = [
        {"summary": _summary("26-1234567"), "details": "x", "expanded": False},
        {"summary": _summary("26-7654321"), "details": "y", "expanded": False},
    ]
    page = _AppliesPage(items)
    mgr = _make_manager_with_page(tmp_path, page)  # type: ignore[arg-type]
    mgr.state_dir = tmp_path / "state"
    out = asyncio.run(mgr.read_inquiry_messages(request_number="26-7654321"))
    assert [r["request_number"] for r in out["inquiries"]] == ["26-7654321"]
    assert page.clicks == ["button.MuiAccordionSummary-root"]


def test_split_thread_without_dates_is_one_message():
    assert split_thread_messages("שלום\nעוד שורה") == ["שלום\nעוד שורה"]
    assert split_thread_messages("") == []


# ---------------- IMAP reader example ----------------


def _imap_module():
    spec = importlib.util.spec_from_file_location("imap_otp_reader", ROOT / "examples" / "imap_otp_reader.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _mail(sender: str, subject: str, body: str, when: datetime) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    msg["Date"] = format_datetime(when)
    msg.set_content(body)
    return msg.as_bytes()


def test_imap_reader_takes_only_the_portal_code_mail():
    mod = _imap_module()
    now = datetime.now(timezone.utc)
    subject = mod.SUBJECT_PREFIX
    good = _mail(f"אגף שיקום <{mod.SENDER}>", subject, "קוד האימות שלך: 4821", now)
    assert mod.code_from_message(good, now.timestamp() - 30) == "4821"
    # older than the request: the new code has not arrived yet
    assert mod.code_from_message(good, now.timestamp() + 60) is None
    # another sender or subject: never used
    assert mod.code_from_message(_mail("x@evil.example", subject, "4821", now), 0) is None
    assert mod.code_from_message(_mail(mod.SENDER, "Your order 4821", "4821", now), 0) is None
