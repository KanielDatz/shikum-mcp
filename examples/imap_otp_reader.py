"""Optional example: read the portal login code from any mailbox over IMAP, for otp_mode=agent_email.

NOT part of the shikum-mcp server and not installed with it. shikum-mcp never holds mailbox
access; this script is for an agent (or a person) who wants the code fetched automatically.
Run it only on the account holder's machine or container, with their consent.

Easier to set up than the Gmail API example: no Google Cloud project, only Python's standard
library and an app password (Gmail, Outlook.com, Yahoo and most providers offer one).

What it does, and nothing else:
- logs in to the IMAP server read-only (EXAMINE, BODY.PEEK: the message stays unread)
- looks only at mail from shemesh_preprod@mod.gov.il whose subject starts with the code subject
- takes only the single newest such message received after --after (the code_requested_at
  value returned by ensure_shikum_session)
- prints only the 4-8 digit code; never prints, forwards or saves the message
- waits up to --timeout seconds (default 120), then exits with status 2

Setup (once):
    1. Turn on IMAP and create an app password for the mailbox the code is sent to
       (Gmail: Google Account > Security > 2-Step Verification > App passwords).
    2. Give the script the mailbox details, for example in the container's environment:
         SHIKUM_IMAP_HOST=imap.gmail.com
         SHIKUM_IMAP_USER=you@gmail.com
         SHIKUM_IMAP_PASSWORD=<app password>        # or --password-file /persistent/imap.pass (0600)
    3. Run `shikum-mcp init --otp-mode agent_email --login-method email`.

Use (the agent runs this after ensure_shikum_session returns otp_required):
    python examples/imap_otp_reader.py --after 2026-12-19T10:00:00+00:00
    # prints e.g. 1234; pass it to submit_login_otp
"""

from __future__ import annotations

import argparse
import email
import imaplib
import os
import re
import stat
import sys
import time
from datetime import datetime
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

SENDER = "shemesh_preprod@mod.gov.il"
SUBJECT_PREFIX = "אגף שיקום - קוד אימות לצורך התחברות לאזור האישי"
_CODE_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")


def _decoded(value: str | None) -> str:
    try:
        return str(make_header(decode_header(value or "")))
    except Exception:
        return value or ""


def _text_of(msg: Message) -> str:
    """Plain text of the message (HTML tags stripped when there is no text part)."""
    plain, html = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() != "text":
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        (html if part.get_content_subtype() == "html" else plain).append(text)
    if plain:
        return "\n".join(plain)
    return re.sub(r"<[^>]+>", " ", "\n".join(html))


def code_from_message(raw: bytes, after_epoch: float) -> str | None:
    """The code from one raw message, or None if it is not the portal's code mail after `after_epoch`."""
    msg = email.message_from_bytes(raw)
    if parseaddr(msg.get("From", ""))[1].lower() != SENDER:
        return None
    if not _decoded(msg.get("Subject")).strip().startswith(SUBJECT_PREFIX):
        return None
    try:
        sent = parsedate_to_datetime(msg.get("Date", "")).timestamp()
    except Exception:
        return None
    if sent < after_epoch:
        return None  # an older code; the new one has not arrived yet
    codes = _CODE_RE.findall(_text_of(msg))
    return codes[0] if codes else None


def _password(path: str | None) -> str:
    if path:
        p = Path(path).expanduser()
        if stat.S_IMODE(p.stat().st_mode) & 0o077:
            raise SystemExit(f"{p} can be read by other users: chmod 600 {p}")
        return p.read_text(encoding="utf-8").strip()
    value = os.environ.get("SHIKUM_IMAP_PASSWORD", "")
    if not value:
        raise SystemExit("set SHIKUM_IMAP_PASSWORD or pass --password-file")
    return value


def newest_code(conn: imaplib.IMAP4_SSL, after_epoch: float) -> str | None:
    since = datetime.fromtimestamp(after_epoch).strftime("%d-%b-%Y")
    typ, data = conn.search(None, "FROM", f'"{SENDER}"', "SINCE", since)
    if typ != "OK" or not data or not data[0]:
        return None
    newest = data[0].split()[-1]  # highest sequence number = newest in the mailbox
    typ, fetched = conn.fetch(newest, "(BODY.PEEK[])")
    if typ != "OK":
        return None
    for item in fetched:
        if isinstance(item, tuple) and len(item) > 1:
            return code_from_message(item[1], after_epoch)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--after", required=True, help="code_requested_at from ensure_shikum_session (ISO time)")
    ap.add_argument("--host", default=os.environ.get("SHIKUM_IMAP_HOST", "imap.gmail.com"))
    ap.add_argument("--user", default=os.environ.get("SHIKUM_IMAP_USER", ""))
    ap.add_argument("--password-file", default=os.environ.get("SHIKUM_IMAP_PASSWORD_FILE"))
    ap.add_argument("--folder", default=os.environ.get("SHIKUM_IMAP_FOLDER", "INBOX"))
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()
    if not args.user:
        raise SystemExit("set SHIKUM_IMAP_USER or pass --user")
    after = datetime.fromisoformat(args.after).timestamp() - 5  # small clock skew allowance
    deadline = time.time() + args.timeout
    with imaplib.IMAP4_SSL(args.host) as conn:
        conn.login(args.user, _password(args.password_file))
        while time.time() < deadline:
            conn.select(args.folder, readonly=True)  # EXAMINE: nothing is marked read or changed
            code = newest_code(conn, after)
            if code:
                print(code)
                return 0
            time.sleep(5)
    print("no code email arrived in time; ask the account holder for the code", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
