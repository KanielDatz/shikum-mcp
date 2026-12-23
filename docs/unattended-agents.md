# Running shikum-mcp with an unattended personal assistant

Field notes from running shikum-mcp in a container, driven by a personal assistant agent
(for example NanoClaw). Nothing here is specific to one person. Selectors and wording may
change when the portal changes.

## 1. Container setup

The portal never keeps a login between browser launches, so every run needs a new one-time
code (valid 5 minutes).

If `HOME` is not kept between container restarts, `~/.config/shikum-mcp` disappears and every
setting falls back to its safe default (`send_policy=drafts_only`, `otp_mode=manual`). Keep
the files on a persistent volume:

```bash
export SHIKUM_CONFIG_FILE=/data/shikum/config.json
export SHIKUM_CREDENTIALS_FILE=/data/shikum/credentials.json
export SHIKUM_DATA_DIR=/data/shikum/state
export SHIKUM_HEADLESS=1 SHIKUM_NO_SANDBOX=1 SHIKUM_CHROMIUM_PATH=/usr/bin/chromium
shikum-mcp init        # once, at a terminal, with the variables above set
shikum-mcp doctor
```

When no config file is found, shikum-mcp now says so instead of falling back silently:

- `shikum-mcp doctor` reports `config_file` as `warn`, or `fail` when `SHIKUM_CONFIG_FILE` is
  set but the file is missing (usually a volume that was not mounted).
- `shikum-mcp show`, the server's start-up log, `get_shikum_settings`, `ensure_shikum_session`
  and the `submit_*` tools include `config_warning`.

## 2. The login code: three ways

`ensure_shikum_session` fills the ID and phone/email, asks the portal for a code and returns
`otp_required`. The agent then gets the code one of three ways and passes it to
`submit_login_otp`.

| Way | Setup | Who sees the mailbox |
|---|---|---|
| **Ask in chat** (default, `otp_mode=manual`) | nothing | nobody |
| **Agent's own mail tool** (`otp_mode=agent_email`) | `shikum-mcp init --login-method email --otp-mode agent_email` | the agent |
| **IMAP script** (`otp_mode=agent_email`) | as above, plus an app password (below) | the script only |

### Ask in chat

Every `otp_required` result carries a ready message:

- `ask_account_holder`: Hebrew, e.g. "אגף השיקום שלח קוד התחברות אל m***@example.com. שלח לי אותו כאן (4 ספרות, תקף עד 10:45)."
- `ask_account_holder_en`: the same in English.

The agent sends it and passes the reply to `submit_login_otp` as is: `"1234"`, `"12 34"` and
`"הקוד הוא 1234"` all work. A reply with no code, or with two candidates, is refused. A code
used after 5 minutes returns `otp_expired`; call `ensure_shikum_session` once for a new one.

### Agent's own mail tool

If the agent can already read the mailbox the code goes to (NanoClaw-style), set
`otp_mode=agent_email`. The result then has `email.from` (`shemesh_preprod@mod.gov.il`),
`email.subject_starts_with` and `email.received_after`. The agent reads only the newest
matching mail after `received_after`, takes only the digits, and never forwards or stores the
mail. If no mail arrives in about 2 minutes it falls back to `ask_account_holder`.

### IMAP script (easiest automatic setup)

[`examples/imap_otp_reader.py`](../examples/imap_otp_reader.py) needs only Python's standard
library and an app password (Gmail: Google Account > Security > 2-Step Verification > App
passwords; Outlook.com and Yahoo have the same).

```bash
export SHIKUM_IMAP_HOST=imap.gmail.com
export SHIKUM_IMAP_USER=you@gmail.com
export SHIKUM_IMAP_PASSWORD_FILE=/data/shikum/imap.pass   # chmod 600; or SHIKUM_IMAP_PASSWORD
python examples/imap_otp_reader.py --after "<code_requested_at from otp_required>"
# prints only the code, e.g. 4821; exit status 2 if nothing arrived in 120 s
```

It opens the mailbox read-only (the mail stays unread), looks only at the portal's sender and
subject, ignores mail older than the request, and prints only the digits. shikum-mcp itself
still holds no mailbox access. [`examples/gmail_otp_reader.py`](../examples/gmail_otp_reader.py)
does the same through the Gmail API if you prefer OAuth to an app password.

### Rate limit

The portal allows about 3 codes per 10 minutes; shikum-mcp stops at 3 (2 in `agent_email`
mode) and returns `otp_rate_limited` with `retry_after_seconds`. Wait about 7 minutes. Do not
call `ensure_shikum_session` again while waiting for a code, and do not re-run a whole script
just to retry one form step: the browser session stays logged in while the server runs.

## 3. Reimbursement form (`/reimbursements`)

- Step 1 is a picker of top-level topics; opening one shows sub-topic cards. `category` and
  `subcategory` must match the picker text exactly. Example for family mental-health treatment:
  - category: `טיפול נפשי עבורך ועבור המשפחה`
  - subcategory: `טיפול נפשי לבני משפחה` (leads to `/universalRequest/1/13/124`)
- A name that is not found now stops before anything is filled or attached, with status
  `category_not_found`, `subcategory_not_found` or `subcategory_required` (a topic whose form
  opens only after a sub-topic). `available_options` lists the cards seen on the page and
  `known_options` the offline list. Pick one and call again. Before trusting any draft, check
  that `missing_fields` is empty.
- The form has no amount or date fields. The tool writes them into `#request-note` as
  `סכום: ... | תאריך קבלה: ...`, followed by the notes (500 characters in all).
- Attachment chip `חשבונית מס / קבלה`, then the file.
- The success page URL ends with `/success` and shows no request number, so `request_number`
  is `null`. The number appears later under `/applies`: `check_inquiry_updates` lists it in
  `number_assigned`.
- Screenshots now cover only the form area (`screenshot_scope=form`, the default), without the
  header, side menu and footer. `screenshot_scope=full` brings back the whole page. Masking of
  ID, phone, email and code fields is the same either way.

## 4. Reading inquiries (`/applies`)

- `check_inquiry_updates`: status changes per inquiry. An inquiry with no request number yet is
  keyed by topic + sub-topic + date, and when it later gets a number it is reported under
  `number_assigned`, not as new.
- `read_inquiry_messages(request_number="", only_new=False, limit=20)`: expands each inquiry
  (each is an MUI accordion: `button.MuiAccordionSummary-root`, then the thread inside, oldest
  message last) and returns the newest message, `message_count` and `has_new_message`
  compared with the previous run. The first run reports everything as new (`first_run`).
  Messages are redacted and marked as untrusted data.
- The ministry emails "אגף שיקום - עדכון חדש" (no details, only a link) when something is
  posted. That mail is a good trigger to log in and run `read_inquiry_messages(only_new=True)`.

Splitting a thread into messages is a heuristic: a message starts at a line that begins with a
date (D.M.YYYY). `has_new_message` does not depend on it (it compares the whole thread).

## 5. Receipts from clinic software

Some clinics send a short link (for example `smartclinic.co.il/to/<id>`). shikum-mcp's browser
only opens `*.mod.gov.il`, so fetch the receipt outside it and save it in the attachment folder:

```bash
curl -L -o ~/ShikumInbox/receipt.pdf "https://smartclinic.co.il/to/<id>"   # follows the redirects to the PDF
pdftotext -layout ~/ShikumInbox/receipt.pdf -                              # amount, date, sessions covered
```

`parse_receipt` reads the same PDF locally and redacts it.
