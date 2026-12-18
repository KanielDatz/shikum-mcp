"""Regression tests for the fixes from the 2026-12-19 NanoClaw container login test."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from shikum_mcp.browser import ShikumBrowserManager, _proxy_from_env, browser_launch_options
from shikum_mcp.selectors import APPLIES_URL, PERSONAL_AREA_URL

from test_browser import FakeElement, FakePage, _make_manager_with_page
from test_login_and_submit import LOGIN_URL, VALID_ID, RedirectingPage, _reimbursement_page


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for key in (
        "SHIKUM_ID_NUMBER", "SHIKUM_LOGIN_PHONE", "SHIKUM_LOGIN_EMAIL", "SHIKUM_LOGIN_METHOD",
        "SHIKUM_AUTO_SUBMIT", "SHIKUM_PROXY", "HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy",
        "SHIKUM_CHROMIUM_PATH", "SHIKUM_NO_SANDBOX", "SHIKUM_IGNORE_HTTPS_ERRORS", "SHIKUM_HEADLESS",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(tmp_path / "none.json"))
    monkeypatch.setenv("SHIKUM_ID_NUMBER", VALID_ID)
    monkeypatch.setenv("SHIKUM_LOGIN_EMAIL", "me@example.com")


class SlowLoginPage(RedirectingPage):
    """Login SPA whose ID field appears only after `delay_ticks` waits."""

    def __init__(self, elements, logged_in_el: FakeElement, id_el: FakeElement, delay_ticks: int) -> None:
        super().__init__(elements, logged_in_el)
        self._id_el = id_el
        self._ticks = 0
        self._delay = delay_ticks

    async def wait_for_timeout(self, ms: int) -> None:
        self._ticks += 1
        if self._ticks >= self._delay:
            self._id_el.visible = True


def _email_four_box_page(id_delay_ticks: int = 0) -> tuple[RedirectingPage, dict[str, FakeElement]]:
    """Live email flow: four #otpN boxes, '#continue-valid-button', hidden B2C controls."""
    logged_in = FakeElement(
        selector="button[aria-label='הצוות שלך']", tag="button", aria_label="הצוות שלך", visible=False
    )
    boxes = [
        FakeElement(selector=f"#otp{i}", tag="input", el_type="number", el_id=f"otp{i}", visible=False)
        for i in range(1, 5)
    ]
    cont_valid = FakeElement(
        selector="#continue-valid-button", tag="button", text="המשך", visible=False, opens_options=[logged_in]
    )
    hidden_single = FakeElement(selector="#verificationCode", tag="input", visible=False)
    hidden_verify = FakeElement(selector="#DisplayControlVerification_but_verify_code", tag="button", visible=False)
    hidden_continue = FakeElement(
        selector="#continue[form='attributeVerification']", tag="button", visible=False, enabled=False
    )
    email_radio = FakeElement(selector="#otp-email", tag="input", el_type="radio", visible=False)
    email = FakeElement(selector="#email", tag="input", el_type="email", visible=False)
    email_radio.opens_options = [email]
    send = FakeElement(selector="#continue-button", tag="button", visible=False, opens_options=[*boxes, cont_valid])
    id_input = FakeElement(
        selector="input[type='number'][placeholder*='תעודת זהות']",
        tag="input",
        el_type="number",
        placeholder="תעודת זהות (חובה)",
        visible=id_delay_ticks == 0,
    )
    els: dict[str, FakeElement] = {
        "input[type='number'][placeholder*='תעודת זהות']": id_input,
        "button:has-text('התחברות עם קוד חד פעמי')": FakeElement(
            selector="button:has-text('התחברות עם קוד חד פעמי')",
            tag="button",
            text="התחברות עם קוד חד פעמי",
            opens_options=[email_radio, send],
        ),
        "#otp-email": email_radio,
        "#email": email,
        "#continue-button": send,
        "#continue-valid-button": cont_valid,
        "#verificationCode": hidden_single,
        "#DisplayControlVerification_but_verify_code": hidden_verify,
        "#continue[form='attributeVerification']": hidden_continue,
        "button[aria-label='הצוות שלך']": logged_in,
    }
    for b in boxes:
        els[b.selector] = b
    if id_delay_ticks:
        return SlowLoginPage(els, logged_in, id_input, id_delay_ticks), els
    return RedirectingPage(els, logged_in), els


# ---------------- 1 + 2: four OTP boxes and '#continue-valid-button' ----------------


def test_email_login_with_four_otp_boxes_reaches_portal(tmp_path: Path):
    page, els = _email_four_box_page()
    mgr = _make_manager_with_page(tmp_path, page)

    out = asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
    assert out["status"] == "otp_required", out
    assert "code_requested" in out["steps"]
    assert els["#email"].value == "me@example.com"

    done = asyncio.run(mgr.submit_login_otp("4821"))
    assert done["status"] == "logged_in", done
    assert [els[f"#otp{i}"].value for i in range(1, 5)] == ["4", "8", "2", "1"]
    assert els["#continue-valid-button"].clicks == 1
    # Hidden / disabled B2C controls are never touched
    assert els["#verificationCode"].value is None
    assert els["#DisplayControlVerification_but_verify_code"].clicks == 0
    assert els["#continue[form='attributeVerification']"].clicks == 0
    assert page.url == PERSONAL_AREA_URL


def test_otp_length_must_match_number_of_boxes(tmp_path: Path):
    page, els = _email_four_box_page()
    mgr = _make_manager_with_page(tmp_path, page)
    asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))

    out = asyncio.run(mgr.submit_login_otp("123456"))
    assert out["status"] == "otp_length_mismatch"
    assert all(els[f"#otp{i}"].value is None for i in range(1, 5))
    assert els["#continue-valid-button"].clicks == 0


def test_otp_box_probe_ignores_method_radios(tmp_path: Path):
    radio = FakeElement(selector="#otp-email", tag="input", el_type="radio")
    page = FakePage({"#otp-email": radio}, url=LOGIN_URL)
    mgr = _make_manager_with_page(tmp_path, page)
    assert asyncio.run(mgr._otp_boxes(page)) == []


# ---------------- 3: slow login SPA ----------------


def test_login_waits_for_slow_id_field(tmp_path: Path):
    page, els = _email_four_box_page(id_delay_ticks=12)  # ~6 s of 500 ms polls
    mgr = _make_manager_with_page(tmp_path, page)

    out = asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
    assert out["status"] == "otp_required", out
    assert els["input[type='number'][placeholder*='תעודת זהות']"].value == VALID_ID
    assert "login_page_reloaded" not in out["steps"]


def test_login_reloads_once_then_reports_unrecognized(tmp_path: Path):
    page, els = _email_four_box_page(id_delay_ticks=10_000)  # never appears
    mgr = _make_manager_with_page(tmp_path, page)

    out = asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
    assert out["status"] == "login_form_not_recognized"
    assert out["steps"] == ["login_page_reloaded"]
    assert page.goto_urls.count(PERSONAL_AREA_URL) == 2


# ---------------- 4: proxy and bundled browser ----------------


def test_proxy_credentials_are_split_out(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://agent%40corp:p%3Ass@proxy.local:3128")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    assert _proxy_from_env() == {
        "server": "http://proxy.local:3128",
        "username": "agent@corp",
        "password": "p:ss",
        "bypass": "localhost,127.0.0.1",
    }
    monkeypatch.setenv("SHIKUM_PROXY", "other:8080")
    assert _proxy_from_env()["server"] == "http://other:8080"
    monkeypatch.setenv("SHIKUM_PROXY", "none")
    assert _proxy_from_env() is None


def test_launch_options_for_restricted_container(monkeypatch: pytest.MonkeyPatch):
    assert browser_launch_options("/p") == {
        "user_data_dir": "/p",
        "headless": False,
        "locale": "he-IL",
        "viewport": {"width": 1280, "height": 900},
    }
    monkeypatch.setenv("SHIKUM_HEADLESS", "1")
    monkeypatch.setenv("SHIKUM_CHROMIUM_PATH", "/usr/bin/chromium")
    monkeypatch.setenv("SHIKUM_NO_SANDBOX", "1")
    monkeypatch.setenv("SHIKUM_IGNORE_HTTPS_ERRORS", "1")
    monkeypatch.setenv("HTTPS_PROXY", "http://u:p@proxy:3128")
    opts = browser_launch_options("/p")
    assert opts["headless"] is True
    assert opts["executable_path"] == "/usr/bin/chromium"
    assert opts["args"] == ["--no-sandbox"]
    assert opts["ignore_https_errors"] is True
    assert opts["proxy"] == {"server": "http://proxy:3128", "username": "u", "password": "p"}


# ---------------- 5: /applies, confirm step ----------------


class LateListPage(FakePage):
    def __init__(self, elements, row_el: FakeElement, texts: list[str], ticks: int) -> None:
        super().__init__(elements, url=APPLIES_URL)
        self._row_el, self._texts, self._ticks = row_el, texts, ticks

    async def wait_for_timeout(self, ms: int) -> None:
        self._ticks -= 1
        if self._ticks <= 0:
            self._row_el.row_texts = self._texts


LIVE_ROW = (
    "פנייה באתר\nתגמולים והטבות\nבקשה לתגמול ימי מחלה\nמספר פנייה\nייקבע בהמשך\n"
    "תאריך עדכון\n29.10.2026\nמצב טיפול\nבהמתנה לטיפול"
)


def test_applies_waits_for_late_list_and_parses_labels(tmp_path: Path):
    row = FakeElement(selector="div.MuiAccordion-heading", tag="div")
    page = LateListPage({"div.MuiAccordion-heading": row}, row, [LIVE_ROW], ticks=5)
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"

    out = asyncio.run(mgr.check_inquiry_updates())
    assert out["list_state"] == "rows"
    assert out["total_inquiries"] == 1
    item = out["all_inquiries"][0]
    assert item["title"] == "תגמולים והטבות"
    assert item["subcategory"] == "בקשה לתגמול ימי מחלה"
    assert item["request_number"] == ""
    assert item["last_update"] == "29.10.2026"
    assert item["status"] == "בהמתנה לטיפול"
    assert item["source"] == "פנייה באתר"


def test_applies_not_detected_keeps_previous_snapshot(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    snap = state / "applies_snapshot.json"
    snap.write_text(json.dumps({"26-1234581": "בטיפול"}), encoding="utf-8")

    page = FakePage({}, url=APPLIES_URL)
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = state

    out = asyncio.run(mgr.check_inquiry_updates())
    assert out["list_state"] == "not_detected"
    assert out["total_inquiries"] is None
    assert out["first_run"] is False
    assert out["warnings"]
    assert json.loads(snap.read_text(encoding="utf-8")) == {"26-1234581": "בטיפול"}


def test_applies_empty_marker(tmp_path: Path):
    page = FakePage({"text=אין פניות": FakeElement(selector="text=אין פניות", tag="div")}, url=APPLIES_URL)
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"
    out = asyncio.run(mgr.check_inquiry_updates())
    assert out["list_state"] == "empty"
    assert out["total_inquiries"] == 0


def test_submit_tools_need_confirm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import shikum_mcp.server as srv

    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF confirm")
    page, _ = _reimbursement_page()
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"
    monkeypatch.setattr(srv, "_browser_manager", mgr)

    first = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01"))
    assert first["status"] == "awaiting_confirmation"
    assert first["submitted"] is False
    assert first["screenshot_path"]
    assert page.submit_clicks == []

    page2, _ = _reimbursement_page()
    mgr._page = page2
    sent = asyncio.run(
        srv.submit_reimbursement(
            str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True,
            confirmation_token=first["confirmation_token"],
        )
    )
    assert sent["status"] == "submitted"
    assert len(page2.submit_clicks) == 1

    # Same receipt again: the unconfirmed fill already warns it was sent before
    page3, _ = _reimbursement_page()
    mgr._page = page3
    again = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01"))
    assert again["status"] == "awaiting_confirmation"
    assert any("כבר נשלחה" in w for w in again["warnings"])
