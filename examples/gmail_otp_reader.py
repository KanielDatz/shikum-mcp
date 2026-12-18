"""Optional example: read the portal login code from Gmail (read-only), for otp_mode=agent_email.

NOT part of the shikum-mcp server and not installed with it. shikum-mcp never holds mailbox
access; this script is for people who want their own agent to fetch the code. Run it only on
the account holder's machine, with their consent.

What it does, and nothing else:
- read-only Gmail scope (gmail.readonly)
- looks only at mail from shemesh_preprod@mod.gov.il whose subject starts with the code subject
- takes only the single newest such message received after --after (the code_requested_at
  value returned by ensure_shikum_session)
- prints only the 4-8 digit code; never prints, forwards or saves the message
- waits up to --timeout seconds (default 120), then exits with status 2

Setup (once):
    pip install google-api-python-client google-auth-oauthlib
    # Create an OAuth "Desktop app" client in Google Cloud Console, download credentials.json
    python examples/gmail_otp_reader.py --after 2026-12-19T10:00:00+00:00 --client-secrets credentials.json

The OAuth token is cached in ~/.config/shikum-mcp/gmail_token.json (mode 0600). Delete it to
revoke local access; revoke fully at https://myaccount.google.com/permissions.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

SENDER = "shemesh_preprod@mod.gov.il"
SUBJECT_PREFIX = "אגף שיקום - קוד אימות לצורך התחברות לאזור האישי"
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
TOKEN = Path.home() / ".config" / "shikum-mcp" / "gmail_token.json"


def _service(client_secrets: str):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES) if TOKEN.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            creds = InstalledAppFlow.from_client_secrets_file(client_secrets, SCOPES).run_local_server(port=0)
        TOKEN.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(TOKEN.parent, 0o700)
        fd = os.open(str(TOKEN), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(creds.to_json())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def newest_code(svc, after_epoch: float) -> str | None:
    query = f"from:{SENDER} newer_than:1d"
    resp = svc.users().messages().list(userId="me", q=query, maxResults=1).execute()
    ids = [m["id"] for m in resp.get("messages", [])]
    if not ids:
        return None
    msg = svc.users().messages().get(
        userId="me", id=ids[0], format="metadata", metadataHeaders=["Subject", "From"]
    ).execute()
    if int(msg.get("internalDate", "0")) / 1000 < after_epoch:
        return None  # newest one is older than the request: the new code has not arrived yet
    headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
    if SENDER not in headers.get("from", "") or not headers.get("subject", "").startswith(SUBJECT_PREFIX):
        return None
    # The code is in the snippet; the full body is never fetched.
    match = re.search(r"(?<!\d)(\d{4,8})(?!\d)", msg.get("snippet", ""))
    return match.group(1) if match else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--after", required=True, help="code_requested_at from ensure_shikum_session (ISO time)")
    ap.add_argument("--client-secrets", default="credentials.json")
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()
    after = datetime.fromisoformat(args.after).timestamp() - 5  # small clock skew allowance
    svc = _service(args.client_secrets)
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        code = newest_code(svc, after)
        if code:
            print(code)
            return 0
        time.sleep(5)
    print("no code email arrived in time; tell the account holder", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
