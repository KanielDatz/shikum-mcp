"""Tests for unattended login (ID + phone/email + relayed OTP) and real submission."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from shikum_mcp.credentials import (
    CredentialsError,
    is_valid_israeli_id,
    load_login_credentials,
)
from shikum_mcp.selectors import PERSONAL_AREA_URL, REIMBURSEMENT_URL

from test_browser import FakeElement, FakePage, _make_manager_with_page

VALID_ID = "123456782"
LOGIN_URL = "https://login.myshikum.mod.gov.il/b2c_1a_pa_signin/oauth2/v2.0/authorize"


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for key in (
        "SHIKUM_ID_NUMBER",
        "SHIKUM_LOGIN_PHONE",
        "SHIKUM_LOGIN_EMAIL",
        "SHIKUM_LOGIN_METHOD",
        "SHIKUM_AUTO_SUBMIT",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(tmp_path / "no_such_creds.json"))


# ---------------- credentials ----------------


def test_israeli_id_checksum():
    assert is_valid_israeli_id(VALID_ID)
    assert not is_valid_israeli_id("123456789")
    assert not is_valid_israeli_id("")


def test_credentials_from_env_are_masked(monkeypatch: pytest.MonkeyPatch):
    assert load_login_credentials() is None

    monkeypatch.setenv("SHIKUM_ID_NUMBER", VALID_ID)
    monkeypatch.setenv("SHIKUM_LOGIN_PHONE", "050-123-4567")
    creds = load_login_credentials()
    assert creds is not None
    assert creds.method == "phone"
    assert creds.contact == "0501234567"
    assert VALID_ID not in repr(creds)
    assert "0501234567" not in repr(creds)
    assert creds.masked_contact.endswith("4567")


def test_credentials_from_file_with_email(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    f = tmp_path / "creds.json"
    f.write_text(json.dumps({"id_number": VALID_ID, "email": "me@example.com"}), encoding="utf-8")
    f.chmod(0o600)
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(f))
    creds = load_login_credentials()
    assert creds is not None and creds.method == "email"
    assert creds.masked_contact == "m***@example.com"


def test_invalid_credentials_raise(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHIKUM_ID_NUMBER", "123456789")
    monkeypatch.setenv("SHIKUM_LOGIN_PHONE", "0501234567")
    with pytest.raises(CredentialsError):
        load_login_credentials()


# ---------------- login flow ----------------


class RedirectingPage(FakePage):
    """Portal URL redirects to the B2C host until logged in."""

    def __init__(self, elements, logged_in_el: FakeElement) -> None:
        self._logged_in_el = logged_in_el
        self._target = PERSONAL_AREA_URL
        super().__init__(elements, url=LOGIN_URL)

    @property
    def url(self) -> str:
        return self._target if self._logged_in_el.visible else LOGIN_URL

    @url.setter
    def url(self, value: str) -> None:
        if not value.startswith(LOGIN_URL):
            self._target = value

    async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30_000) -> None:
        self.goto_urls.append(url)
        self.url = url


def _login_page() -> tuple[RedirectingPage, dict[str, FakeElement]]:
    """Mirrors the mapped 3-screen B2C_1A_PA_signin flow."""
    logged_in = FakeElement(
        selector="button[aria-label='הצוות שלך']", tag="button", aria_label="הצוות שלך", visible=False
    )
    final_continue = FakeElement(
        selector="#continue[form='attributeVerification']",
        tag="button",
        el_type="submit",
        visible=False,
        opens_options=[logged_in],
    )
    otp = FakeElement(selector="#verificationCode", tag="input", el_id="verificationCode", visible=False)
    verify = FakeElement(
        selector="#DisplayControlVerification_but_verify_code",
        tag="button",
        visible=False,
        opens_options=[final_continue],
    )
    phone_radio = FakeElement(selector="#otp-phone", tag="input", el_type="radio", visible=False)
    email_radio = FakeElement(selector="#otp-email", tag="input", el_type="radio", visible=False)
    phone = FakeElement(selector="#phone-number", tag="input", el_id="phone-number", visible=False)
    email = FakeElement(selector="#email", tag="input", el_type="email", visible=False)
    send = FakeElement(
        selector="#continue-button", tag="button", visible=False, opens_options=[otp, verify]
    )
    phone_radio.opens_options = [phone]
    email_radio.opens_options = [email]
    els = {
        "input[type='number'][placeholder*='תעודת זהות']": FakeElement(
            selector="input[type='number'][placeholder*='תעודת זהות']",
            tag="input",
            el_type="number",
            placeholder="תעודת זהות (חובה)",
        ),
        "button:has-text('התחברות עם קוד חד פעמי')": FakeElement(
            selector="button:has-text('התחברות עם קוד חד פעמי')",
            tag="button",
            text="התחברות עם קוד חד פעמי",
            opens_options=[phone_radio, email_radio, send],
        ),
        "#otp-phone": phone_radio,
        "#otp-email": email_radio,
        "#phone-number": phone,
        "#email": email,
        "#continue-button": send,
        "#verificationCode": otp,
        "#DisplayControlVerification_but_verify_code": verify,
        "#continue[form='attributeVerification']": final_continue,
        "button[aria-label='הצוות שלך']": logged_in,
    }
    return RedirectingPage(els, logged_in), els


def test_auto_login_fills_id_and_phone_then_completes_with_otp(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_ID_NUMBER", VALID_ID)
    monkeypatch.setenv("SHIKUM_LOGIN_PHONE", "0501234567")
    page, els = _login_page()
    mgr = _make_manager_with_page(tmp_path, page)

    out = asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
    assert out["status"] == "otp_required"
    assert out["authenticated"] is False
    assert els["input[type='number'][placeholder*='תעודת זהות']"].value == VALID_ID
    assert els["#otp-phone"].clicks == 1
    assert els["#phone-number"].value == "0501234567"
    assert els["#continue-button"].clicks == 1
    # Credentials never leak into the tool result
    assert VALID_ID not in json.dumps(out, ensure_ascii=False)
    assert "0501234567" not in json.dumps(out, ensure_ascii=False)

    with pytest.raises(ValueError):
        asyncio.run(mgr.submit_login_otp("abc"))

    done = asyncio.run(mgr.submit_login_otp("123 456"))
    assert done["authenticated"] is True
    assert els["#verificationCode"].value == "123456"
    assert els["#DisplayControlVerification_but_verify_code"].clicks == 1
    assert els["#continue[form='attributeVerification']"].clicks == 1


def test_login_inputs_are_never_typed_off_the_login_host(tmp_path: Path):
    sel = "input[type='number'][placeholder*='תעודת זהות']"
    id_input = FakeElement(selector=sel, tag="input", el_type="number", placeholder="תעודת זהות (חובה)")
    page = FakePage({sel: id_input}, url=PERSONAL_AREA_URL)
    mgr = _make_manager_with_page(tmp_path, page)
    ok = asyncio.run(mgr._fill_login_input(page, (sel,), VALID_ID))
    assert ok is False
    assert id_input.value is None


def test_action_on_login_page_returns_login_required(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_ID_NUMBER", VALID_ID)
    monkeypatch.setenv("SHIKUM_LOGIN_EMAIL", "me@example.com")
    page, els = _login_page()
    mgr = _make_manager_with_page(tmp_path, page)
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF")

    res = asyncio.run(
        mgr.prepare_reimbursement_draft(str(receipt), "תרופות", 10.0, "2026-12-01", submit=True)
    )
    assert res.status == "login_required"
    assert res.submitted is False
    assert els["#otp-email"].clicks == 1
    assert els["#email"].value == "me@example.com"
    assert els["#phone-number"].value is None


# ---------------- submission ----------------


def _reimbursement_page(with_file_input: bool = True) -> tuple[FakePage, dict[str, FakeElement]]:
    success = FakeElement(
        selector="text=פנייתך התקבלה בהצלחה", tag="h1", text="פנייתך התקבלה בהצלחה", visible=False
    )
    els = {
        'button:has-text("תרופות")': FakeElement(
            selector='button:has-text("תרופות")', tag="button", text="תרופות"
        ),
        "#request-note": FakeElement(selector="#request-note", tag="textarea"),
        "button[aria-label='שליחת הבקשה']": FakeElement(
            selector="button[aria-label='שליחת הבקשה']",
            tag="button",
            aria_label="שליחת הבקשה",
            text="שליחת הבקשה",
            is_submit=True,
            opens_options=[success],
        ),
        "text=פנייתך התקבלה בהצלחה": success,
        "body": FakeElement(selector="body", tag="body", text="פנייתך התקבלה בהצלחה. מספר פנייה 26-7781234"),
    }
    if with_file_input:
        els["input[type='file']"] = FakeElement(selector="input[type='file']", tag="input", el_type="file")
    return FakePage(els, url=REIMBURSEMENT_URL), els


def test_submit_reimbursement_sends_confirms_and_blocks_duplicates(tmp_path: Path):
    receipt = tmp_path / "pharm.pdf"
    receipt.write_bytes(b"%PDF-1.4 receipt")
    page, els = _reimbursement_page()
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"

    res = asyncio.run(
        mgr.prepare_reimbursement_draft(str(receipt), "תרופות", 99.9, "2026-12-01", submit=True)
    )
    assert res.status == "submitted"
    assert res.submitted is True
    assert res.request_number == "26-7781234"
    assert len(page.submit_clicks) == 1
    ledger = json.loads((tmp_path / "state" / "submissions.json").read_text(encoding="utf-8"))
    assert list(ledger.values())[0]["request_number"] == "26-7781234"

    # Same receipt again: skipped, no second click
    page2, _ = _reimbursement_page()
    mgr._page = page2
    res2 = asyncio.run(
        mgr.prepare_reimbursement_draft(str(receipt), "תרופות", 99.9, "2026-12-01", submit=True)
    )
    assert res2.status == "duplicate_skipped"
    assert page2.submit_clicks == []

    # Explicit override sends it
    page3, _ = _reimbursement_page()
    mgr._page = page3
    res3 = asyncio.run(
        mgr.prepare_reimbursement_draft(
            str(receipt), "תרופות", 99.9, "2026-12-01", submit=True, allow_duplicate=True
        )
    )
    assert res3.status == "submitted"
    assert len(page3.submit_clicks) == 1


def test_submit_refuses_when_attachment_missing(tmp_path: Path):
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF")
    page, _ = _reimbursement_page(with_file_input=False)
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"

    res = asyncio.run(mgr.prepare_reimbursement_draft(str(receipt), "תרופות", 5.0, "2026-12-01", submit=True))
    assert res.status == "not_submitted_incomplete"
    assert res.submitted is False
    assert page.submit_clicks == []


def test_kill_switch_keeps_draft(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_AUTO_SUBMIT", "0")
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF")
    page, _ = _reimbursement_page()
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"

    res = asyncio.run(mgr.prepare_reimbursement_draft(str(receipt), "תרופות", 5.0, "2026-12-01", submit=True))
    assert res.submitted is False
    assert res.status == "draft_ready_awaiting_manual_submit"
    assert page.submit_clicks == []


def test_submit_inquiry_and_quick_refund_wizard(tmp_path: Path):
    # Inquiry
    page, els = _reimbursement_page(with_file_input=False)
    els['button:has-text("הבראה")'] = FakeElement(selector='button:has-text("הבראה")', tag="button", text="הבראה")
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"
    res = asyncio.run(mgr.prepare_inquiry_draft("ימי הבראה", "הבראה", "שלום, מה היתרה?", submit=True))
    assert res.status == "submitted"
    assert res.request_number == "26-7781234"

    # Quick refund: upload, press 'המשך' once, then final send appears
    inv = tmp_path / "equip.pdf"
    inv.write_bytes(b"%PDF equip")
    success = FakeElement(selector="text=הבקשה נשלחה", tag="div", text="הבקשה נשלחה", visible=False)
    final_btn = FakeElement(
        selector="button[aria-label='שליחת הבקשה']",
        tag="button",
        text="שליחת הבקשה",
        is_submit=True,
        visible=False,
        opens_options=[success],
    )
    qels = {
        "input#medical-equipment-upload": FakeElement(
            selector="input#medical-equipment-upload", tag="input", el_type="file"
        ),
        "button:has-text('המשך')": FakeElement(
            selector="button:has-text('המשך')", tag="button", text="המשך", opens_options=[final_btn]
        ),
        "button[aria-label='שליחת הבקשה']": final_btn,
        "text=הבקשה נשלחה": success,
    }
    qpage = FakePage(qels)
    mgr._page = qpage
    qres = asyncio.run(mgr.prepare_quick_medical_equipment_refund(str(inv), submit=True))
    assert qres.status == "submitted"
    assert qres.filled_fields["wizard_steps"] == 1
    assert len(qpage.submit_clicks) == 1


class _NavigatingActions(list):
    """Action log that moves the fake page to the /success route when send is clicked."""

    def __init__(self, page: FakePage) -> None:
        super().__init__()
        self._page = page

    def append(self, action) -> None:  # type: ignore[override]
        super().append(action)
        if action[0] == "click" and action[1] == "button[aria-label='שליחת הבקשה']":
            self._page.url = "https://myshikum.mod.gov.il/universalRequest/1/12/129/success"


def test_success_detected_by_route_and_second_send_never_clicked(tmp_path: Path):
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF route")
    page, els = _reimbursement_page()
    del els["text=פנייתך התקבלה בהצלחה"]  # no heading match: rely on the URL alone
    els["button[aria-label='שליחת הבקשה']"].opens_options = []
    page.actions = _NavigatingActions(page)
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"

    res = asyncio.run(mgr.prepare_reimbursement_draft(str(receipt), "תרופות", 1.0, "2026-12-01", submit=True))
    assert res.status == "submitted"
    assert res.page_url.endswith("/success")
    # The success page's follow-up 'שליחת הבקשה' is never pressed
    assert len(page.submit_clicks) == 1


def test_portal_form_helpers_still_refuse_id_fields(tmp_path: Path):
    """Child/spouse ID fields on the portal remain untouched even with login creds configured."""
    child_id = FakeElement(selector="input[name='identityNumber']", tag="input", name="identityNumber")
    page = FakePage({"input[name='identityNumber']": child_id})
    mgr = _make_manager_with_page(tmp_path, page)
    filled: dict = {}
    missing: list = []
    asyncio.run(mgr._fill_field(page, ("input[name='identityNumber']",), VALID_ID, "x", filled, missing))
    assert child_id.value is None


def test_applies_row_parses_live_request_number_format():
    from shikum_mcp.browser import ShikumBrowserManager

    row = ShikumBrowserManager._parse_applies_row_text(
        "פנייה באתר\nטיפול רפואי ובדיקות\nהבראה וחמי מרפא\nמספר פנייה\n26-1234581\n"
        "תאריך עדכון\n3.12.2026\nמצב טיפול\nהטיפול הועבר לגורם מקצועי"
    )
    assert row is not None
    assert row["request_number"] == "26-1234581"
    assert row["last_update"] == "3.12.2026"
    assert row["status"] == "הטיפול הועבר לגורם מקצועי"
