"""First-run onboarding, `shikum-mcp init` and `shikum-mcp doctor`.

Agent-neutral: the same questions are returned by the `get_shikum_settings` MCP tool, so any
agent (Claude, GPT, ...) can walk the account holder through them one at a time. Settings that
could widen what the agent may do (sending policy, reading the mailbox, which files it may
upload, browser/proxy switches) and the login details themselves are written only by
`shikum-mcp init`, run by the person at a terminal.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path
from typing import Any, Callable

from shikum_mcp.credentials import (
    CredentialsError,
    credentials_status,
    is_valid_israeli_id,
    keyring_available,
    save_login_credentials,
)
from shikum_mcp.settings import (
    CREDENTIAL_STORES,
    OTP_EMAIL_SENDER,
    OTP_MODES,
    SEND_POLICIES,
    Settings,
    config_file_warning,
    config_path,
    ensure_private_dir,
    file_mode,
    is_safer_or_equal,
    load_settings,
    save_settings,
)

# One entry per question, in the order to ask them. `who`: "agent" means the configure_shikum
# tool may set it (only toward the safer value); "terminal" means only `shikum-mcp init`.
QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "login_method",
        "who": "terminal",
        "question": "לאן לשלוח את קוד ההתחברות: SMS לנייד או דואר אלקטרוני?",
        "explain": (
            "האתר שולח קוד חד פעמי בכל התחברות. בוחרים לאן הוא יגיע, ומקלידים את המספר או הכתובת "
            "פעם אחת. אחר כך הם מוצגים רק בצורה מוסתרת."
        ),
        "options": ["phone", "email"],
        "default": "phone",
    },
    {
        "id": "otp_mode",
        "who": "agent",
        "question": "מי מעביר את הקוד: אתה (מומלץ) או שהסוכן קורא אותו מהמייל?",
        "explain": (
            "manual: הסוכן שואל אותך מה הקוד ואתה עונה. agent_email: אם לסוכן יש גישה לתיבת המייל "
            "שלך, הוא קורא את הקוד בעצמו. הסיכון: כך הסוכן יכול להתחבר לאזור האישי בלי שתדע. "
            "עובד רק כשהקוד נשלח למייל."
        ),
        "options": list(OTP_MODES),
        "default": "manual",
    },
    {
        "id": "credential_store",
        "who": "terminal",
        "question": "איפה לשמור את מספר תעודת הזהות ואת הנייד או המייל?",
        "explain": (
            "keyring: מחזיק הסיסמאות של מערכת ההפעלה (מומלץ כשזמין). env: משתני סביבה שתגדיר "
            "בעצמך. file: קובץ מקומי שרק המשתמש שלך יכול לקרוא (0600). מספר הזהות נבדק לפי ספרת "
            "הביקורת, לא מוצג על המסך ולא עובר דרך הסוכן."
        ),
        "options": list(CREDENTIAL_STORES),
        "default": "keyring",
    },
    {
        "id": "send_policy",
        "who": "agent",
        "question": "מה מותר לסוכן לעשות עם בקשות?",
        "explain": (
            "drafts_only (ברירת מחדל): ממלא טפסים ולא שולח. confirm_each: ממלא, מראה לך צילום "
            "מסך, ושולח רק אחרי שאישרת את הבקשה הזו. auto: שולח בלי לשאול. בקשה שנשלחה אי אפשר "
            "לבטל."
        ),
        "options": list(SEND_POLICIES),
        "default": "drafts_only",
    },
    {
        "id": "attachment_dir",
        "who": "terminal",
        "question": "מאיזו תיקייה מותר להעלות קבלות ומסמכים?",
        "explain": (
            "הסוכן יוכל לקרוא ולהעלות קבצים רק מהתיקייה הזו (וגודל מקסימלי לקובץ). שים בה את "
            "הקבלות שאתה רוצה לשלוח."
        ),
        "options": None,
        "default": "~/ShikumInbox",
    },
    {
        "id": "max_file_mb",
        "who": "agent",
        "question": "גודל מקסימלי לקובץ (MB)?",
        "explain": "קבצים גדולים יותר יידחו.",
        "options": None,
        "default": 10,
    },
    {
        "id": "screenshot_retention_hours",
        "who": "agent",
        "question": "כמה זמן לשמור צילומי מסך של טיוטות (שעות, 0 = לא למחוק)?",
        "explain": "צילומי המסך נשמרים במחשב שלך כדי שתוכל לבדוק טיוטה. ברירת המחדל: מחיקה אחרי 24 שעות.",
        "options": None,
        "default": 24,
    },
    {
        "id": "redact_screenshots",
        "who": "agent",
        "question": "להסתיר בצילומי המסך שדות של ת\"ז, נייד, מייל וקוד?",
        "explain": "מומלץ. שדות אלה יופיעו כמלבן שחור.",
        "options": [True, False],
        "default": True,
    },
    {
        "id": "screenshot_scope",
        "who": "agent",
        "question": "צילומי מסך: רק אזור הטופס (מומלץ) או כל העמוד?",
        "explain": (
            "form: רק אזור הטופס, בלי כותרת, תפריט צד ותחתית, כך שקל לבדוק אותו בצ'אט. "
            "full: כל העמוד. ההסתרה של ת\"ז, נייד ומייל זהה בשני המצבים."
        ),
        "options": ["form", "full"],
        "default": "form",
    },
    {
        "id": "history_retention_days",
        "who": "agent",
        "question": "כמה ימים לזכור אילו קבלות כבר נשלחו?",
        "explain": "הרשימה מונעת שליחה כפולה של אותה קבלה. ברירת מחדל: 365 ימים.",
        "options": None,
        "default": 365,
    },
    {
        "id": "environment",
        "who": "terminal",
        "question": "האם השרת רץ בקונטיינר או בשרת בלי מסך?",
        "explain": (
            "רק לקונטיינרים: נתיב לדפדפן Chromium של המערכת, הרצה בלי חלון (headless), פרוקסי, "
            "ו-no_sandbox. במחשב רגיל אין צורך לשנות כלום."
        ),
        "options": None,
        "default": "no",
    },
    {
        "id": "notify",
        "who": "agent",
        "question": "מה הסוכן ידווח לך אחרי כל פעולה?",
        "explain": "צילום מסך של הטיוטה, ומספר הבקשה כשהאתר נותן אותו.",
        "options": ["draft_screenshot", "request_number"],
        "default": ["draft_screenshot", "request_number"],
    },
]

AGENT_SETTABLE = {
    "otp_mode",
    "send_policy",
    "max_file_mb",
    "screenshot_retention_hours",
    "redact_screenshots",
    "screenshot_scope",
    "history_retention_days",
    "headless",
    "notify_draft_screenshot",
    "notify_request_number",
}

_INIT_FLAGS = {
    "otp_mode": "--otp-mode",
    "send_policy": "--send-policy",
    "credential_store": "--credential-store",
    "attachment_dir": "--attachment-dir",
    "max_file_mb": "--max-file-mb",
    "screenshot_retention_hours": "--screenshot-retention-hours",
    "screenshot_scope": "--screenshot-scope",
    "history_retention_days": "--history-retention-days",
    "chromium_path": "--chromium-path",
    "proxy": "--proxy",
}
_INIT_BOOL_FLAGS = {
    "redact_screenshots": ("--redact-screenshots", "--no-redact-screenshots"),
    "headless": ("--headless", "--no-headless"),
    "no_sandbox": ("--no-sandbox", "--sandbox"),
    "ignore_https_errors": ("--ignore-https-errors", "--verify-https"),
}


def init_command_for(changes: dict[str, Any]) -> str:
    parts = ["shikum-mcp", "init"]
    for key, value in changes.items():
        if key in _INIT_FLAGS:
            parts += [_INIT_FLAGS[key], str(value)]
        elif key in _INIT_BOOL_FLAGS:
            parts.append(_INIT_BOOL_FLAGS[key][0 if value else 1])
    return " ".join(parts)


def onboarding_needed(settings: Settings | None = None) -> bool:
    return not config_path().exists() or not credentials_status().get("valid")


def apply_agent_changes(changes: dict[str, Any]) -> dict[str, Any]:
    """configure_shikum: apply only changes an agent may make, toward the safer side."""
    current = load_settings()
    applied: dict[str, Any] = {}
    refused: dict[str, str] = {}
    for key, value in changes.items():
        if key not in AGENT_SETTABLE:
            refused[key] = "terminal_only"
            continue
        if current.sources.get(key, "").startswith("env:"):
            refused[key] = f"set by environment variable ({current.sources[key][4:]})"
            continue
        try:
            if not is_safer_or_equal(key, getattr(current, key), value):
                refused[key] = "would_loosen_security"
                continue
        except (TypeError, ValueError):
            refused[key] = "invalid_value"
            continue
        applied[key] = value
    new = save_settings(applied) if applied else current
    terminal = {k: v for k, v in changes.items() if k in refused and refused[k] in {"terminal_only", "would_loosen_security"}}
    return {
        "applied": applied,
        "refused": refused,
        "terminal_command": init_command_for(terminal) if terminal else None,
        "settings": new.public_dict(),
    }


# ---------------- doctor ----------------


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"check": name, "status": status, "detail": detail}


def _dirs() -> dict[str, Path]:
    from shikum_mcp.browser import _default_profile_dir, _default_screenshot_dir, _default_state_dir

    return {
        "browser_profile": _default_profile_dir(),
        "state": _default_state_dir(),
        "screenshots": _default_screenshot_dir(),
    }


def run_checks(launch: bool = False, network: bool = False, login_dry_run: bool = False) -> list[dict[str, str]]:
    from shikum_mcp.credentials import _credentials_file

    s = load_settings()
    out: list[dict[str, str]] = []

    cfg = config_path()
    if cfg.exists():
        mode = file_mode(cfg)
        out.append(_check("config_file", "ok" if mode == "0o600" else "fail", f"{cfg} ({mode})"))
    else:
        # An explicit SHIKUM_CONFIG_FILE that is missing is almost always a lost volume: fail loudly.
        explicit = bool(os.environ.get("SHIKUM_CONFIG_FILE", "").strip())
        out.append(_check("config_file", "fail" if explicit else "warn", config_file_warning() or str(cfg)))

    cs = credentials_status()
    if cs.get("valid"):
        out.append(_check("credentials", "ok", f"{cs['method']} -> {cs['sent_to']}"))
    elif cs.get("configured") is False and "error" not in cs:
        out.append(_check("credentials", "warn", "not configured: run `shikum-mcp init`"))
    else:
        out.append(_check("credentials", "fail", cs.get("error", "invalid")))
    cred_file = _credentials_file()
    if cred_file.exists():
        mode = file_mode(cred_file)
        out.append(_check("credentials_file", "ok" if mode == "0o600" else "fail", f"{cred_file} ({mode})"))
    out.append(_check("keyring", "ok" if keyring_available() else "info", "available" if keyring_available() else "not available"))

    for label, path in _dirs().items():
        if path.exists():
            mode = file_mode(path)
            if mode != "0o700":
                ensure_private_dir(path)
                out.append(_check(f"dir_{label}", "fixed", f"{path} was {mode}, now 0o700"))
            else:
                out.append(_check(f"dir_{label}", "ok", f"{path} (0o700)"))

    root = s.attachment_root()
    out.append(
        _check(
            "attachment_dir",
            "ok" if root.is_dir() else "warn",
            f"{root} (max {s.max_file_mb:g}MB)" + ("" if root.is_dir() else " missing: create it and put receipts there"),
        )
    )

    out.append(
        _check(
            "send_policy",
            {"drafts_only": "ok", "confirm_each": "ok", "auto": "warn"}[s.send_policy],
            s.send_policy + (" (requests are sent without asking you)" if s.send_policy == "auto" else ""),
        )
    )
    if s.otp_mode == "agent_email":
        detail = (
            f"the agent must be able to read email from {OTP_EMAIL_SENDER}; shikum-mcp holds no mailbox "
            "access and cannot test it. Ask the agent to fetch one code after a dry run."
        )
        if cs.get("valid") and cs.get("method") != "email":
            out.append(_check("otp_mode", "fail", "agent_email needs login method email; current is phone"))
        else:
            out.append(_check("otp_mode", "warn", "agent_email: " + detail))
    else:
        out.append(_check("otp_mode", "ok", "manual (the agent asks you for each code)"))

    if s.chromium_path:
        p = Path(s.chromium_path)
        ok = p.is_file() and os.access(p, os.X_OK)
        out.append(_check("browser", "ok" if ok else "fail", f"{p} {'found' if ok else 'not executable / missing'}"))
    else:
        found = next((shutil.which(n) for n in ("chromium", "chromium-browser", "google-chrome") if shutil.which(n)), None)
        out.append(
            _check(
                "browser",
                "info",
                "Playwright's bundled Chromium" + (f" (system browser found at {found}; set chromium_path to use it)" if found else ""),
            )
        )

    from shikum_mcp.settings import risky_switches

    for warning in risky_switches(s):
        out.append(_check("container_switch", "warn", warning))

    from shikum_mcp.browser import _proxy_from_env

    proxy = _proxy_from_env()
    out.append(
        _check(
            "proxy",
            "info",
            (proxy["server"] + (" with credentials" if "username" in proxy else "")) if proxy else "none",
        )
    )

    if launch:
        out.append(_launch_check())
    if network:
        out.append(_network_check(proxy))
    if login_dry_run:
        out.append(_login_dry_run())
    return out


def _launch_check() -> dict[str, str]:
    try:
        from playwright.sync_api import sync_playwright

        from shikum_mcp.browser import browser_launch_options

        import tempfile

        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            opts = browser_launch_options(tmp)
            opts["headless"] = True
            ctx = pw.chromium.launch_persistent_context(**opts)
            version = ctx.browser.version if ctx.browser else "?"
            ctx.close()
        return _check("browser_launch", "ok", f"Chromium {version} started headless")
    except Exception as exc:
        return _check("browser_launch", "fail", f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}")


def _network_check(proxy: dict[str, str] | None) -> dict[str, str]:
    url = "https://login.myshikum.mod.gov.il/"
    handlers: list[Any] = []
    if proxy:
        from urllib.parse import quote, urlparse

        p = urlparse(proxy["server"])
        auth = ""
        if "username" in proxy:
            auth = quote(proxy["username"], safe="") + ":" + quote(proxy.get("password", ""), safe="") + "@"
        full = f"{p.scheme}://{auth}{p.netloc}"
        handlers.append(urllib.request.ProxyHandler({"http": full, "https": full}))
    try:
        opener = urllib.request.build_opener(*handlers)
        with opener.open(urllib.request.Request(url, method="HEAD"), timeout=15) as resp:
            return _check("network", "ok", f"{url} -> HTTP {resp.status}")
    except urllib.error.HTTPError as exc:  # any HTTP answer means the host is reachable
        return _check("network", "ok", f"{url} -> HTTP {exc.code}")
    except Exception as exc:
        return _check("network", "fail", f"{url}: {type(exc).__name__}: {exc}")


def _login_dry_run() -> dict[str, str]:
    from shikum_mcp.browser import ShikumBrowserManager

    async def run() -> dict[str, Any]:
        mgr = ShikumBrowserManager()
        try:
            return await mgr.ensure_session(wait_timeout_seconds=10)
        finally:
            await mgr.close()

    try:
        res = asyncio.run(run())
    except Exception as exc:
        return _check("login_dry_run", "fail", f"{type(exc).__name__}: {exc}")
    status = res.get("status", "?")
    ok = status in {"otp_required", "logged_in"}
    detail = status + (f" (code sent to {res.get('sent_to')}; it was not used)" if status == "otp_required" else "")
    if not ok:
        detail += f": {res.get('message', '')} steps={res.get('steps')}"
    return _check("login_dry_run", "ok" if ok else "fail", detail)


# ---------------- init ----------------


def _ask(prompt: str, default: Any, options: list[Any] | None, reader: Callable[[str], str]) -> str:
    shown = f" [{default}]" if default not in (None, "") else ""
    if options:
        shown = f" ({' / '.join(str(o) for o in options)}){shown}"
    while True:
        answer = reader(f"{prompt}{shown}: ").strip()
        if not answer:
            return str(default)
        if not options or answer in [str(o) for o in options]:
            return answer
        print(f"  בחר אחת מהאפשרויות: {', '.join(str(o) for o in options)}")


def _yes(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y", "כן", "on"}


def run_init(args: argparse.Namespace, reader: Callable[[str], str] = input, secret: Callable[[str], str] = getpass.getpass) -> int:
    current = load_settings()
    interactive = not args.non_interactive
    changes: dict[str, Any] = {}
    print("הגדרת shikum-mcp. Enter משאיר את הערך הנוכחי בסוגריים.\n")

    def explain(qid: str) -> None:
        q = next(q for q in QUESTIONS if q["id"] == qid)
        print(f"\n{q['question']}\n  {q['explain']}")

    # 1. login method + contact
    cs = credentials_status()
    method = args.login_method or (cs.get("method") if cs.get("valid") else None)
    keep_creds = False
    if interactive and cs.get("valid") and not args.login_method:
        keep_creds = _yes(_ask(f"פרטי התחברות קיימים ({cs['method']} -> {cs['sent_to']}). להשאיר?", "yes", None, reader))
    if not keep_creds and interactive and not args.login_method:
        explain("login_method")
        method = _ask("שיטה", method or "phone", ["phone", "email"], reader)
    method = method or "phone"

    # 2. OTP mode
    otp_mode = args.otp_mode
    if otp_mode is None and interactive:
        explain("otp_mode")
        otp_mode = _ask("מצב קוד", current.otp_mode, list(OTP_MODES), reader)
    if otp_mode is not None:
        if otp_mode == "agent_email" and method != "email":
            print("  agent_email עובד רק עם קוד במייל. נשאר manual.")
            otp_mode = "manual"
        changes["otp_mode"] = otp_mode

    # 3. credential store
    store = args.credential_store
    if store is None and interactive and not keep_creds:
        explain("credential_store")
        default_store = current.credential_store if (current.credential_store != "keyring" or keyring_available()) else "file"
        store = _ask("אחסון", default_store, list(CREDENTIAL_STORES), reader)
    if store:
        if store == "keyring" and not keyring_available():
            print("  אין כאן keyring זמין (pip install keyring, או מערכת בלי מחזיק סיסמאות). נשמר בקובץ 0600.")
            store = "file"
        changes["credential_store"] = store

    # 4-8: the rest
    simple = [
        ("send_policy", list(SEND_POLICIES)),
        ("attachment_dir", None),
        ("max_file_mb", None),
        ("screenshot_retention_hours", None),
        ("redact_screenshots", ["yes", "no"]),
        ("screenshot_scope", ["form", "full"]),
        ("history_retention_days", None),
    ]
    for key, options in simple:
        given = getattr(args, key, None)
        if given is not None:
            changes[key] = given
            continue
        if not interactive:
            continue
        explain(key)
        cur = getattr(current, key)
        if key == "redact_screenshots":
            changes[key] = _yes(_ask("להסתיר", "yes" if cur else "no", options, reader))
        else:
            changes[key] = _ask(key, cur, options, reader)

    env_given = any(getattr(args, k, None) is not None for k in ("chromium_path", "headless", "proxy", "no_sandbox", "ignore_https_errors"))
    if env_given:
        for k in ("chromium_path", "headless", "proxy", "no_sandbox", "ignore_https_errors"):
            if getattr(args, k, None) is not None:
                changes[k] = getattr(args, k)
    elif interactive:
        explain("environment")
        if _yes(_ask("קונטיינר / בלי מסך?", "no", ["yes", "no"], reader)):
            found = next((shutil.which(n) for n in ("chromium", "chromium-browser") if shutil.which(n)), "")
            changes["chromium_path"] = _ask("נתיב ל-Chromium (ריק = של Playwright)", current.chromium_path or found, None, reader)
            changes["headless"] = True
            changes["no_sandbox"] = _yes(_ask("--no-sandbox (נדרש לרוב כשרצים כ-root בקונטיינר)", "yes", ["yes", "no"], reader))
            changes["proxy"] = _ask("פרוקסי (ריק = לפי HTTPS_PROXY)", current.proxy, None, reader)
            changes["ignore_https_errors"] = _yes(
                _ask("להתעלם משגיאות תעודה (רק אם הפרוקסי חותם מחדש TLS)", "no", ["yes", "no"], reader)
            )

    if interactive:
        explain("notify")
        changes["notify_draft_screenshot"] = _yes(_ask("צילום מסך של כל טיוטה", "yes", ["yes", "no"], reader))
        changes["notify_request_number"] = _yes(_ask("מספר בקשה כשמתקבל", "yes", ["yes", "no"], reader))

    # credentials last, so the ID is typed once right before saving
    contact = ""
    id_number = ""
    if not keep_creds:
        contact = os.environ.get("SHIKUM_INIT_CONTACT", "") if not interactive else ""
        id_number = os.environ.get("SHIKUM_INIT_ID_NUMBER", "") if not interactive else ""
        if interactive:
            label = "מספר נייד" if method == "phone" else "כתובת מייל"
            contact = reader(f"\n{label} לקבלת הקוד: ").strip()
            for _ in range(3):
                id_number = secret("מספר תעודת זהות (לא יוצג): ").strip()
                if is_valid_israeli_id(id_number):
                    break
                print("  מספר הזהות לא עובר את בדיקת ספרת הביקורת. נסה שוב.")
            else:
                print("לא נשמר דבר.")
                return 1

    final_store = changes.get("credential_store", current.credential_store)
    from dataclasses import replace

    from shikum_mcp.settings import _coerce

    try:
        preview = replace(current, **{k: _coerce(k, v) for k, v in changes.items()})
    except (TypeError, ValueError) as exc:
        print(f"ערך לא תקין: {exc}. לא נשמר דבר.")
        return 1

    print("\nסיכום:")
    print(f"  קוד התחברות: {method}" + ("" if keep_creds or not contact else f" -> {_mask(method, contact)}") + (" (קיים)" if keep_creds else ""))
    print(f"  מי מעביר את הקוד: {preview.otp_mode}")
    print(f"  אחסון פרטים: {final_store}")
    print(f"  שליחה: {preview.send_policy}")
    print(f"  תיקיית קבצים: {preview.attachment_dir} (עד {preview.max_file_mb}MB)")
    print(
        f"  צילומי מסך: מחיקה אחרי {preview.screenshot_retention_hours} שעות, הסתרה={preview.redact_screenshots}, "
        f"היקף={preview.screenshot_scope}"
    )
    print(f"  היסטוריית שליחות: {preview.history_retention_days} ימים")
    if preview.chromium_path or preview.headless or preview.no_sandbox or preview.proxy:
        print(f"  דפדפן: {preview.chromium_path or 'Playwright'}, headless={preview.headless}, no_sandbox={preview.no_sandbox}")
    if not args.yes and interactive and not _yes(_ask("\nלשמור?", "yes", ["yes", "no"], reader)):
        print("לא נשמר דבר.")
        return 1

    try:
        new = save_settings(changes)
    except ValueError as exc:
        print(f"שגיאה: {exc}. לא נשמר דבר.")
        return 1
    ensure_private_dir(new.attachment_root())

    if not keep_creds and contact and id_number:
        try:
            where = save_login_credentials(id_number, method, contact, final_store)
        except CredentialsError as exc:
            print(f"פרטי ההתחברות לא נשמרו: {exc}")
            return 1
        if where == "env":
            var = "SHIKUM_LOGIN_PHONE" if method == "phone" else "SHIKUM_LOGIN_EMAIL"
            print(f"\nהגדר בסביבת השרת: SHIKUM_ID_NUMBER=<מספר הזהות>, {var}=<...>, SHIKUM_LOGIN_METHOD={method}")
        else:
            print(f"\nפרטי ההתחברות נשמרו ({where}).")
    print(f"ההגדרות נשמרו ב-{config_path()} (0600). להרצה חוזרת: shikum-mcp init. לבדיקה: shikum-mcp doctor")
    return 0


def _mask(method: str, contact: str) -> str:
    from shikum_mcp.credentials import _mask_email, _mask_phone

    return _mask_phone(contact) if method == "phone" else _mask_email(contact)


def _bool_arg(parser: argparse.ArgumentParser, key: str, on: str, off: str) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(on, dest=key, action="store_true", default=None)
    group.add_argument(off, dest=key, action="store_false", default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shikum-mcp", description="Shikum MCP server (no subcommand: run over stdio).")
    sub = parser.add_subparsers(dest="command")

    init = sub.add_parser("init", help="first-run setup / change preferences (asks one question at a time)")
    init.add_argument("--login-method", choices=["phone", "email"])
    init.add_argument("--otp-mode", choices=list(OTP_MODES))
    init.add_argument("--credential-store", choices=list(CREDENTIAL_STORES))
    init.add_argument("--send-policy", choices=list(SEND_POLICIES))
    init.add_argument("--attachment-dir")
    init.add_argument("--max-file-mb", type=float)
    init.add_argument("--screenshot-retention-hours", type=float)
    init.add_argument("--screenshot-scope", choices=["form", "full"])
    init.add_argument("--history-retention-days", type=int)
    init.add_argument("--chromium-path")
    init.add_argument("--proxy")
    _bool_arg(init, "redact_screenshots", "--redact-screenshots", "--no-redact-screenshots")
    _bool_arg(init, "headless", "--headless", "--no-headless")
    _bool_arg(init, "no_sandbox", "--no-sandbox", "--sandbox")
    _bool_arg(init, "ignore_https_errors", "--ignore-https-errors", "--verify-https")
    init.add_argument("--non-interactive", action="store_true", help="use flags only; ID/contact from SHIKUM_INIT_ID_NUMBER / SHIKUM_INIT_CONTACT")
    init.add_argument("--yes", action="store_true", help="save without the final confirmation")

    doc = sub.add_parser("doctor", help="check permissions, credentials, browser, proxy and (optionally) login")
    doc.add_argument("--no-launch", action="store_true", help="skip starting the browser")
    doc.add_argument("--no-network", action="store_true", help="skip the network check")
    doc.add_argument("--login-dry-run", action="store_true", help="log in up to the code request (sends a real code)")
    doc.add_argument("--json", action="store_true")

    sub.add_parser("show", help="print current settings (no secrets)")

    purge = sub.add_parser("purge", help="delete local data: browser profile, screenshots, code log, /applies snapshot")
    purge.add_argument("--history", action="store_true", help="also the list of sent receipts (duplicate protection)")
    purge.add_argument("--credentials", action="store_true", help="also the stored ID number and phone/email")
    purge.add_argument("--all", action="store_true", help="everything above plus the config file")
    purge.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    return parser


def purge_targets(history: bool, credentials: bool, everything: bool) -> list[Path]:
    from shikum_mcp.settings import credentials_path, profile_dir, screenshot_dir, state_dir

    st = state_dir()
    targets = [
        profile_dir(),
        screenshot_dir(),
        st / "otp_requests.json",
        st / "applies_snapshot.json",
        st / "inquiry_threads.json",
    ]
    if history or everything:
        targets.append(st / "submissions.json")
    if credentials or everything:
        targets.append(credentials_path())
    if everything:
        targets.append(config_path())
    return targets


def run_purge(args: argparse.Namespace, reader: Callable[[str], str] = input) -> int:
    targets = [p for p in purge_targets(args.history, args.credentials, args.all) if p.exists()]
    drop_keyring = (args.credentials or args.all) and keyring_available()
    if not targets and not drop_keyring:
        print("אין מה למחוק.")
        return 0
    print("יימחקו:")
    for p in targets:
        print(f"  {p}")
    if drop_keyring:
        print("  פרטי ההתחברות במחזיק הסיסמאות (keyring)")
    if not args.yes and not _yes(_ask("למחוק?", "no", ["yes", "no"], reader)):
        print("לא נמחק דבר.")
        return 1
    for p in targets:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
    if drop_keyring:
        from shikum_mcp.credentials import KEYRING_SERVICE, _keyring

        kr = _keyring()
        for key in ("id_number", "phone", "email", "method"):
            try:
                kr.delete_password(KEYRING_SERVICE, key)
            except Exception:
                pass
    print("נמחק.")
    return 0


def cli(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "init":
        return run_init(args)
    if args.command == "doctor":
        if args.login_dry_run:
            print("שים לב: בדיקת ההתחברות שולחת קוד אמיתי לנייד או למייל שלך. הקוד לא ישמש.", file=sys.stderr)
        checks = run_checks(launch=not args.no_launch, network=not args.no_network, login_dry_run=args.login_dry_run)
        if args.json:
            print(json.dumps(checks, ensure_ascii=False, indent=2))
        else:
            for c in checks:
                print(f"[{c['status']:5}] {c['check']}: {c['detail']}")
        return 1 if any(c["status"] == "fail" for c in checks) else 0
    if args.command == "purge":
        return run_purge(args)
    if args.command == "show":
        s = load_settings()
        shown = {"config_file": str(config_path()), "settings": s.public_dict(), "credentials": credentials_status()}
        warning = config_file_warning()
        if warning:
            shown["config_warning"] = warning
            print(f"warning: {warning}", file=sys.stderr)
        print(json.dumps(shown, ensure_ascii=False, indent=2))
        return 0
    return 2
