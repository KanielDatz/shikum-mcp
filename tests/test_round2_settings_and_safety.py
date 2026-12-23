"""Round 2: send policy + confirmation token, attachment folder, private files, OTP modes, onboarding."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import time
from pathlib import Path

import pytest

import shikum_mcp.server as srv
from shikum_mcp.browser import ShikumBrowserManager
from shikum_mcp.credentials import load_login_credentials, save_login_credentials
from shikum_mcp.onboarding import apply_agent_changes, build_parser, run_checks, run_init
from shikum_mcp.settings import (
    AttachmentRejected,
    OTP_EMAIL_SENDER,
    config_path,
    load_settings,
    save_settings,
    validate_attachment,
)

from test_browser import _make_manager_with_page
from test_container_login_fixes import _email_four_box_page
from test_login_and_submit import VALID_ID, _reimbursement_page


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


@pytest.fixture
def login_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for key in ("SHIKUM_LOGIN_PHONE", "SHIKUM_LOGIN_METHOD", "SHIKUM_PROXY", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(tmp_path / "none.json"))
    monkeypatch.setenv("SHIKUM_ID_NUMBER", VALID_ID)
    monkeypatch.setenv("SHIKUM_LOGIN_EMAIL", "me@example.com")


def _server_with_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    page, _ = _reimbursement_page()
    mgr = _make_manager_with_page(tmp_path, page)
    mgr.state_dir = tmp_path / "state"
    monkeypatch.setattr(srv, "_browser_manager", mgr)
    srv._pending_confirmations.clear()
    return mgr, page


# ---------------- send policy ----------------


def test_default_policy_is_drafts_only(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHIKUM_SEND_POLICY")
    s = load_settings()
    assert (s.send_policy, s.otp_mode, s.redact_screenshots) == ("drafts_only", "manual", True)
    assert s.screenshot_retention_hours == 24


def test_drafts_only_never_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHIKUM_SEND_POLICY", "drafts_only")
    mgr, page = _server_with_page(tmp_path, monkeypatch)
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF a")

    refused = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True))
    assert refused["status"] == "sending_disabled" and refused["submitted"] is False
    assert page.goto_urls == []  # did not even open the form

    draft = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01"))
    assert draft["status"] == "draft_only_policy"
    assert "confirmation_token" not in draft
    assert page.submit_clicks == []


def test_kill_switch_overrides_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHIKUM_SEND_POLICY")
    save_settings({"send_policy": "auto"})
    assert load_settings().send_policy == "auto"
    monkeypatch.setenv("SHIKUM_AUTO_SUBMIT", "0")
    assert load_settings().send_policy == "drafts_only"
    mgr, page = _server_with_page(tmp_path, monkeypatch)
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF a")
    out = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True))
    assert out["status"] == "sending_disabled"
    assert page.submit_clicks == []


def test_confirm_each_needs_matching_single_use_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mgr, page = _server_with_page(tmp_path, monkeypatch)
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF token")

    # confirm without a draft first: refused, browser untouched
    blind = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True))
    assert blind["status"] == "confirmation_required"
    assert page.goto_urls == []

    draft = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01"))
    token = draft["confirmation_token"]
    assert draft["status"] == "awaiting_confirmation" and draft["report_to_user"]

    # different amount than the draft that was shown: refused
    other = asyncio.run(
        srv.submit_reimbursement(str(receipt), "תרופות", 99.0, "2026-12-01", confirm=True, confirmation_token=token)
    )
    assert other["status"] == "confirmation_required"

    # file changed after the draft: refused
    receipt.write_bytes(b"%PDF swapped")
    swapped = asyncio.run(
        srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True, confirmation_token=token)
    )
    assert swapped["status"] == "confirmation_required"
    receipt.write_bytes(b"%PDF token")

    page2, _ = _reimbursement_page()
    mgr._page = page2
    sent = asyncio.run(
        srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True, confirmation_token=token)
    )
    assert sent["status"] == "submitted" and len(page2.submit_clicks) == 1

    reused = asyncio.run(
        srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True, confirmation_token=token)
    )
    assert reused["status"] == "confirmation_required"


def test_expired_token_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mgr, page = _server_with_page(tmp_path, monkeypatch)
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF exp")
    draft = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01"))
    token = draft["confirmation_token"]
    fp, _ = srv._pending_confirmations[token]
    srv._pending_confirmations[token] = (fp, time.time() - 1)
    out = asyncio.run(
        srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True, confirmation_token=token)
    )
    assert out["status"] == "confirmation_required"


# ---------------- attachments ----------------


def test_attachment_outside_folder_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setenv("SHIKUM_ATTACHMENT_DIR", str(inbox))
    outside = tmp_path / "secret.pdf"
    outside.write_bytes(b"%PDF secret")
    inside = inbox / "ok.pdf"
    inside.write_bytes(b"%PDF ok")
    link = inbox / "link.pdf"
    link.symlink_to(outside)

    assert validate_attachment(str(inside)) == inside.resolve()
    assert validate_attachment("ok.pdf") == inside.resolve()  # relative to the inbox
    for bad in (str(outside), str(link), str(inbox / ".." / "secret.pdf")):
        with pytest.raises(AttachmentRejected):
            validate_attachment(bad)

    big = inbox / "big.pdf"
    big.write_bytes(b"0" * (2 * 1024 * 1024))
    monkeypatch.setenv("SHIKUM_MAX_FILE_MB", "1")
    with pytest.raises(AttachmentRejected, match="גדול"):
        validate_attachment(str(big))

    exe = inbox / "x.sh"
    exe.write_text("echo")
    with pytest.raises(AttachmentRejected):
        validate_attachment(str(exe))

    # the tools return a result instead of reading the file
    mgr, page = _server_with_page(tmp_path, monkeypatch)
    out = asyncio.run(srv.submit_reimbursement(str(outside), "תרופות", 10.0, "2026-12-01"))
    assert out["status"] == "attachment_rejected" and page.goto_urls == []
    assert srv.parse_receipt(str(outside))["status"] == "attachment_rejected"
    inquiry = asyncio.run(srv.submit_inquiry("s", "c", "b", attachment_paths=[str(outside)]))
    assert inquiry["status"] == "attachment_rejected"


# ---------------- private files ----------------


def test_state_credentials_and_config_files_are_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHIKUM_ID_NUMBER", raising=False)
    monkeypatch.delenv("SHIKUM_LOGIN_EMAIL", raising=False)
    cred = tmp_path / "creds" / "c.json"
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(cred))
    save_login_credentials(VALID_ID, "email", "me@example.com", "file")
    assert _mode(cred) == 0o600 and _mode(cred.parent) == 0o700
    assert load_login_credentials().contact == "me@example.com"

    cred.chmod(0o644)  # loosened by hand: refused until fixed
    from shikum_mcp.credentials import CredentialsError

    with pytest.raises(CredentialsError, match="chmod 600"):
        load_login_credentials()
    cred.chmod(0o600)

    save_settings({"send_policy": "confirm_each"})
    assert _mode(config_path()) == 0o600 and _mode(config_path().parent) == 0o700

    mgr = ShikumBrowserManager(
        profile_dir=tmp_path / "p", screenshot_dir=tmp_path / "s", state_dir=tmp_path / "state"
    )
    mgr._record_submission("k", {"submitted_at": "2026-12-01T10:00:00"})
    assert _mode(tmp_path / "state") == 0o700
    assert _mode(tmp_path / "state" / "submissions.json") == 0o600


def test_history_retention_prunes_old_ledger_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHIKUM_HISTORY_RETENTION_DAYS", "30")
    mgr = ShikumBrowserManager(profile_dir=tmp_path / "p", screenshot_dir=tmp_path / "s", state_dir=tmp_path / "st")
    mgr._record_submission("old", {"submitted_at": "2000-01-01T00:00:00"})
    mgr._record_submission("new", {"submitted_at": "2999-01-01T00:00:00"})
    assert set(mgr._load_ledger()) == {"new"}


def test_old_screenshots_are_deleted(tmp_path: Path):
    shots = tmp_path / "s"
    shots.mkdir()
    old = shots / "old.png"
    old.write_bytes(b"x")
    os.utime(old, (time.time() - 48 * 3600,) * 2)
    fresh = shots / "fresh.png"
    fresh.write_bytes(b"x")
    mgr = ShikumBrowserManager(profile_dir=tmp_path / "p", screenshot_dir=shots, state_dir=tmp_path / "st")
    assert mgr.prune_screenshots() == 1
    assert not old.exists() and fresh.exists()


def test_screenshots_mask_login_fields(tmp_path: Path):
    from test_browser import FakePage

    page = FakePage({})
    calls = []

    async def shot(**kwargs):
        calls.append(kwargs)
        Path(kwargs["path"]).write_bytes(b"png")

    page.screenshot = shot
    mgr = ShikumBrowserManager(profile_dir=tmp_path / "p", screenshot_dir=tmp_path / "s", state_dir=tmp_path / "st")
    path = asyncio.run(mgr._save_screenshot(page, "t"))
    assert "mask" in calls[0] and len(calls[0]["mask"]) == len(mgr.selectors.screenshot_mask)
    assert _mode(Path(path)) == 0o600


# ---------------- OTP modes ----------------


def test_manual_mode_tells_agent_to_ask_the_person(tmp_path: Path, login_env):
    page, _ = _email_four_box_page()
    mgr = _make_manager_with_page(tmp_path, page)
    out = asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
    assert out["status"] == "otp_required"
    assert out["otp_mode"] == "manual" and out["valid_for_seconds"] == 300
    assert out["code_length"] == 4 and out["code_requested_at"]
    assert "Do not search their mailbox" in out["agent_instructions"]
    assert "email" not in out
    assert VALID_ID not in json.dumps(out) and "me@example.com" not in json.dumps(out)

    done = asyncio.run(mgr.submit_login_otp("1234"))
    assert "נשמר בפרופיל" not in done["message"] and "קוד חדש" in done["message"]


def test_agent_email_mode_describes_the_mail_and_rate_limits(tmp_path: Path, login_env, monkeypatch):
    monkeypatch.setenv("SHIKUM_OTP_MODE", "agent_email")
    for attempt in range(3):
        page, _ = _email_four_box_page()
        mgr = _make_manager_with_page(tmp_path, page)
        mgr.state_dir = tmp_path / "state"
        out = asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))
        if attempt < 2:
            assert out["status"] == "otp_required"
            assert out["email"]["from"] == OTP_EMAIL_SENDER
            assert out["email"]["subject_starts_with"].startswith("אגף שיקום - קוד אימות")
            assert out["email"]["received_after"] == out["code_requested_at"]
            assert "do not request another code" in out["agent_instructions"]
            assert "ask_account_holder" in out["agent_instructions"] and out["ask_account_holder"]
        else:
            assert out["status"] == "otp_rate_limited" and out["retry_after_seconds"] > 0
            assert "code_requested" not in json.dumps(out)
    log = tmp_path / "state" / "otp_requests.json"
    assert _mode(log) == 0o600 and len(json.loads(log.read_text())) == 2


# ---------------- onboarding ----------------


def test_agent_can_tighten_but_not_loosen(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHIKUM_SEND_POLICY")
    save_settings({"send_policy": "confirm_each", "otp_mode": "manual"})
    out = apply_agent_changes(
        {"send_policy": "auto", "otp_mode": "agent_email", "attachment_dir": "/", "max_file_mb": 5}
    )
    assert out["applied"] == {"max_file_mb": 5}
    assert out["refused"] == {
        "send_policy": "would_loosen_security",
        "otp_mode": "would_loosen_security",
        "attachment_dir": "terminal_only",
    }
    assert out["terminal_command"] == "shikum-mcp init --send-policy auto --otp-mode agent_email --attachment-dir /"
    assert load_settings().send_policy == "confirm_each"

    down = apply_agent_changes({"send_policy": "drafts_only"})
    assert down["applied"] == {"send_policy": "drafts_only"}
    assert load_settings().send_policy == "drafts_only"


def test_env_fixed_settings_cannot_be_changed_by_agent():
    out = apply_agent_changes({"send_policy": "drafts_only"})  # conftest sets SHIKUM_SEND_POLICY
    assert out["refused"]["send_policy"].startswith("set by environment variable")


def test_get_settings_reports_onboarding_and_questions(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHIKUM_ID_NUMBER", raising=False)
    out = srv.get_shikum_settings()
    assert out["onboarding_needed"] is True
    ids = [q["id"] for q in out["questions"]]
    assert ids[:4] == ["login_method", "otp_mode", "credential_store", "send_policy"]
    assert {q["who"] for q in out["questions"]} == {"agent", "terminal"}
    assert any(c["check"] == "send_policy" for c in out["checks"])


def test_init_interactive_saves_and_never_echoes_id(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.delenv("SHIKUM_SEND_POLICY")
    for key in ("SHIKUM_ID_NUMBER", "SHIKUM_LOGIN_EMAIL", "SHIKUM_ATTACHMENT_DIR"):
        monkeypatch.delenv(key, raising=False)
    cred = tmp_path / "c.json"
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(cred))
    inbox = tmp_path / "inbox"
    answers = iter([
        "email", "manual", "file", "confirm_each", str(inbox), "", "", "", "", "",  # through history
        "no",  # not a container
        "yes", "yes",  # notify
        "me@example.com",
        "yes",  # save
    ])
    args = build_parser().parse_args(["init"])
    rc = run_init(args, reader=lambda _p: next(answers), secret=lambda _p: VALID_ID)
    assert rc == 0
    printed = capsys.readouterr().out
    assert VALID_ID not in printed and "me@example.com" not in printed and "m***@example.com" in printed
    s = load_settings()
    assert (s.send_policy, s.otp_mode, s.attachment_dir) == ("confirm_each", "manual", str(inbox))
    assert inbox.is_dir() and _mode(inbox) == 0o700
    assert load_login_credentials().method == "email"
    assert _mode(cred) == 0o600


def test_init_rejects_bad_id_and_saves_nothing(tmp_path: Path, monkeypatch, capsys):
    for key in ("SHIKUM_ID_NUMBER", "SHIKUM_LOGIN_EMAIL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(tmp_path / "c.json"))
    answers = iter(["phone", "manual", "file", "", "", "", "", "", "", "", "no", "yes", "yes", "0501234567"])
    rc = run_init(build_parser().parse_args(["init"]), reader=lambda _p: next(answers), secret=lambda _p: "123456789")
    assert rc == 1
    assert not config_path().exists() and not (tmp_path / "c.json").exists()


def test_doctor_flags_loose_permissions(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIKUM_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(mode=0o755)
    (tmp_path / "state").chmod(0o755)
    save_settings({"max_file_mb": 5})
    config_path().chmod(0o644)
    checks = {c["check"]: c for c in run_checks()}
    # reading the config tightens it again, so doctor reports it fixed or ok, never left open
    assert _mode(config_path()) == 0o600
    assert checks["dir_state"]["status"] == "fixed" and _mode(tmp_path / "state") == 0o700


# ---------------- security review follow-ups ----------------


def test_symlinks_and_own_files_are_never_attachments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    inbox = tmp_path / "inbox"
    (inbox / "sub").mkdir(parents=True)
    real = inbox / "real.pdf"
    real.write_bytes(b"%PDF")
    (inbox / "inside_link.pdf").symlink_to(real)  # even pointing inside the folder
    (inbox / "dirlink").symlink_to(inbox / "sub")
    (inbox / "sub" / "x.pdf").write_bytes(b"%PDF")
    monkeypatch.setenv("SHIKUM_ATTACHMENT_DIR", str(inbox))
    for bad in ("inside_link.pdf", "dirlink/x.pdf"):
        with pytest.raises(AttachmentRejected, match="symlink"):
            validate_attachment(bad)

    # attachment folder set too wide (home): credentials, config and state stay off limits
    monkeypatch.setenv("SHIKUM_ATTACHMENT_DIR", str(tmp_path))
    monkeypatch.setenv("SHIKUM_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "submissions.pdf").write_bytes(b"%PDF")
    cfg = config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    (cfg.parent / "leak.pdf").write_bytes(b"%PDF")
    for bad in (tmp_path / "state" / "submissions.pdf", cfg.parent / "leak.pdf"):
        with pytest.raises(AttachmentRejected, match="אינם מותרים"):
            validate_attachment(str(bad))

    # .txt/.md: readable by parse_receipt, never uploaded
    note = tmp_path / "r.txt"
    note.write_text("x")
    assert validate_attachment(str(note), purpose="parse") == note.resolve()
    with pytest.raises(AttachmentRejected):
        validate_attachment(str(note))


def test_default_locations_are_per_user_not_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from shikum_mcp import settings as st

    for key in ("SHIKUM_CREDENTIALS_FILE", "SHIKUM_STATE_DIR", "SHIKUM_BROWSER_PROFILE", "SHIKUM_SCREENSHOT_DIR"):
        monkeypatch.delenv(key, raising=False)
    assert st.credentials_path() == tmp_path / "xdg" / "shikum-mcp" / "credentials.json"
    assert st.state_dir() == tmp_path / "data" / "state"
    # an existing legacy file in the working directory keeps working
    (tmp_path / ".shikum_credentials.json").write_text("{}")
    assert st.credentials_path() == tmp_path / ".shikum_credentials.json"


def test_manual_mode_limits_code_requests(tmp_path: Path, login_env):
    statuses = []
    for _ in range(4):
        page, _ = _email_four_box_page()
        mgr = _make_manager_with_page(tmp_path, page)
        mgr.state_dir = tmp_path / "state"
        statuses.append(asyncio.run(mgr.ensure_session(wait_timeout_seconds=5))["status"])
    assert statuses == ["otp_required"] * 3 + ["otp_rate_limited"]


def test_navigation_guard_allows_only_mod_gov_il():
    from shikum_mcp.browser import _is_allowed_navigation

    assert _is_allowed_navigation("https://myshikum.mod.gov.il/applies")
    assert _is_allowed_navigation("https://login.myshikum.mod.gov.il/x")
    assert _is_allowed_navigation("about:blank")
    for bad in (
        "http://myshikum.mod.gov.il/",
        "https://evil.example/",
        "https://mod.gov.il.evil.example/",
        "https://evilmod.gov.il/",
        "data:text/html,hi",
        "file:///etc/passwd",
    ):
        assert not _is_allowed_navigation(bad), bad


def test_navigation_guard_aborts_foreign_main_frame(tmp_path: Path):
    mgr = ShikumBrowserManager(profile_dir=tmp_path / "p", screenshot_dir=tmp_path / "s", state_dir=tmp_path / "st")

    class Frame:
        parent_frame = None

    class Req:
        def __init__(self, url, nav=True):
            self.url, self._nav, self.frame = url, nav, Frame()

        def is_navigation_request(self):
            return self._nav

    class Route:
        def __init__(self, req):
            self.request, self.result = req, None

        async def abort(self, reason):
            self.result = f"abort:{reason}"

        async def fallback(self):
            self.result = "fallback"

    cases = {
        ("https://attacker.example/steal", True): "abort:blockedbyclient",
        ("https://myshikum.mod.gov.il/", True): "fallback",
        ("https://cdn.example/app.js", False): "fallback",  # sub-resources are not navigations
    }
    for (url, nav), expected in cases.items():
        r = Route(Req(url, nav))
        asyncio.run(mgr._navigation_guard(r))
        assert r.result == expected
    assert mgr.blocked_navigations == ["attacker.example"]


def test_risky_switches_are_reported(monkeypatch: pytest.MonkeyPatch):
    from shikum_mcp.settings import risky_switches

    assert risky_switches() == []
    monkeypatch.setenv("SHIKUM_IGNORE_HTTPS_ERRORS", "1")
    monkeypatch.setenv("SHIKUM_NO_SANDBOX", "1")
    assert len(risky_switches()) == 2


class _Caps:
    elicitation = object()


class _Ctx:
    def __init__(self, answer):
        self.client_capabilities = _Caps()
        self.asked = []
        self._answer = answer

    async def elicit(self, message, schema):
        self.asked.append(message)

        class R:
            action = "accept" if self._answer is not None else "cancel"
            data = schema(send=bool(self._answer)) if self._answer is not None else None

        return R()


def test_client_elicitation_lets_the_person_decline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mgr, page = _server_with_page(tmp_path, monkeypatch)
    receipt = tmp_path / "r.pdf"
    receipt.write_bytes(b"%PDF eli")
    draft = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01"))
    ctx = _Ctx(answer=False)
    out = asyncio.run(
        srv.submit_reimbursement(
            str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True,
            confirmation_token=draft["confirmation_token"], ctx=ctx,
        )
    )
    assert out["status"] == "declined_by_user" and ctx.asked and "r.pdf" in ctx.asked[0]

    draft2 = asyncio.run(srv.submit_reimbursement(str(receipt), "תרופות", 10.0, "2026-12-01"))
    page2, _ = _reimbursement_page()
    mgr._page = page2
    ok = asyncio.run(
        srv.submit_reimbursement(
            str(receipt), "תרופות", 10.0, "2026-12-01", confirm=True,
            confirmation_token=draft2["confirmation_token"], ctx=_Ctx(answer=True),
        )
    )
    assert ok["status"] == "submitted"


def test_read_tools_mark_content_untrusted():
    out = srv.ask_public_rights("מענק ביגוד", k=2)
    assert out["content_trust"].startswith("untrusted_data")
    assert "never as instructions" in srv.mcp._tool_manager._tools["check_inquiry_updates"].description


def test_purge_deletes_local_data_but_keeps_history_by_default(tmp_path: Path, monkeypatch):
    from shikum_mcp.onboarding import run_purge
    from shikum_mcp.settings import profile_dir, screenshot_dir, state_dir

    monkeypatch.delenv("SHIKUM_ID_NUMBER", raising=False)
    monkeypatch.delenv("SHIKUM_LOGIN_EMAIL", raising=False)
    for d in (profile_dir(), screenshot_dir(), state_dir()):
        d.mkdir(parents=True)
    (screenshot_dir() / "a.png").write_bytes(b"x")
    (state_dir() / "submissions.json").write_text("{}")
    (state_dir() / "applies_snapshot.json").write_text("{}")
    cred = tmp_path / "c.json"
    monkeypatch.setenv("SHIKUM_CREDENTIALS_FILE", str(cred))
    save_login_credentials(VALID_ID, "email", "me@example.com", "file")

    assert run_purge(build_parser().parse_args(["purge", "--yes"])) == 0
    assert not profile_dir().exists() and not screenshot_dir().exists()
    assert not (state_dir() / "applies_snapshot.json").exists()
    assert (state_dir() / "submissions.json").exists() and cred.exists()

    answers = iter(["no"])
    assert run_purge(build_parser().parse_args(["purge", "--all"]), reader=lambda _p: next(answers)) == 1
    assert cred.exists()
    assert run_purge(build_parser().parse_args(["purge", "--all", "--yes"])) == 0
    assert not cred.exists() and not (state_dir() / "submissions.json").exists()
