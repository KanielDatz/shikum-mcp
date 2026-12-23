# `shikum-mcp` — שרת MCP מקומי + סקיל לאתר אגף השיקום

> **הבהרה קבועה:** פרויקט קהילתי עצמאי בקוד פתוח. אינו קשור, אינו מופעל ואינו מאושר על ידי משרד הביטחון או אגף השיקום.

שרת **MCP מקומי (`stdio`)** בקוד פתוח מבוסס Python (`MCPServer` / `FastMCP`) + סקיל [`shikum-assistant`](./shikum-assistant/SKILL.md) הממופה מול המערכת החיה של האזור האישי (**React + Material-UI** בכתובת `myshikum.mod.gov.il`, הזדהות **Azure AD B2C** ב-`login.myshikum.mod.gov.il`) ומאגר הזכויות הפומבי (`shikum.mod.gov.il`).

## עקרונות אבטחה ופרטיות (Non-Negotiable)
1. **Local-First בלבד (`stdio`):** רץ 100% מקומית. אין שרת מרוחק, אין טלמטריה ואין העלאת קבלות לענן.
2. **התחברות אוטומטית מקומית:**
   - ת"ז וטלפון/דוא"ל של בעל החשבון נשמרים רק במחשב המקומי (מחזיק הסיסמאות של מערכת ההפעלה, משתני סביבה, או קובץ 0600) ומוקלדים **רק** ב-`login.myshikum.mod.gov.il`. הם לעולם לא מוחזרים למודל, ורק `shikum-mcp init` במסוף יכול לשמור אותם.
   - הקוד החד פעמי (SMS / דוא"ל, תקף 5 דקות) מועבר דרך `submit_login_otp`. ברירת המחדל: הסוכן שואל אותך מה הקוד. האתר לא שומר את ההתחברות בין הפעלות של השרת, ולכן בכל הפעלה נדרש קוד חדש.
   - טפסי הפורטל לעולם לא ממלאים ת"ז של בן/בת זוג או ילד/ה.
3. **שליחה רק לפי המדיניות שבחרת:** ברירת המחדל היא `drafts_only`: שום בקשה לא נשלחת. ב-`confirm_each` כלי `submit_*` ממלאים, מחזירים צילום מסך וטוקן אישור, ושולחים רק בקריאה חוזרת עם `confirm=True` והטוקן, לאותם פרטים ולאותו קובץ בדיוק, תוך 30 דקות. ב-`auto` מספיק `confirm=True`. קבלה זהה לא נשלחת פעמיים (טביעת SHA-256) אלא עם `allow_duplicate=True`. `SHIKUM_AUTO_SUBMIT=0` מכבה שליחה בכל מקרה.
   - כשתוכנת הסוכן תומכת בכך (MCP elicitation), השרת שואל אותך ישירות בחלון שלה לפני כל שליחה, כך שהסוכן לא יכול לאשר במקומך.
   - הסוכן יכול לקרוא ולהעלות קבצים רק מתיקיית הקבצים שהגדרת (ברירת מחדל `~/ShikumInbox`): לא קישורים סימבוליים, לא קבצי ההגדרות, הפרטים והמצב של השרת, רק סוגי הקבצים שהפורטל מקבל, עד גודל מקסימלי.
   - קבצי התצורה, הפרטים וההיסטוריה נשמרים בהרשאות 0600 בתיקיות 0700, מחוץ לתיקיית הפרויקט (`~/.config/shikum-mcp`, `~/.local/share/shikum-mcp`). קובץ פרטים שמשתמשים אחרים יכולים לקרוא נדחה עד `chmod 600`. צילומי מסך נמחקים אחרי 24 שעות, ושדות ת"ז, נייד, מייל וקוד מוסתרים בהם. `shikum-mcp purge` מוחק את כל המידע המקומי.
   - הדפדפן נטען רק בכתובות `https://*.mod.gov.il`; כל ניווט לאתר אחר נחסם.
   - טקסט מקבלות, מהפורטל ומהאתר הפומבי מסומן `content_trust: untrusted_data`: הסוכן משתמש בו כמידע ולא מבצע הוראות שכתובות בו.
   - אין טלמטריה. תקשורת יוצאת: הפורטל והאתר הפומבי, Ollama ב-localhost בלבד (אם הוגדר), והורדה חד-פעמית של מודל החיפוש מ-Hugging Face (אם התקנת `rag`).
4. **הגנה על מידע רפואי רגיש (Zero-PHI + Redaction):**
   - שכבת מיסוך מקומית ([`redaction.py`](./src/shikum_mcp/redaction.py)) מסתירה ת"ז, מספרי תיק, טלפונים, כתובות מייל ושמות רופאים לפני החזרת טקסט למודל.
   - מאגר הזכויות הפומבי (SQLite FTS5) מכיל את **כל האתר הפומבי `shikum.mod.gov.il`** (נאסף מה-sitemap, מאונדקס לפי פסקאות, כולל מדריכי זכויות לפי סוג פגיעה) ועוד 21 סיכומים ידניים. ללא מידע אישי.
5. **הפרדת טפסי GovForms ומערכות חיצוניות:**
   - פעולות המפנות לטפסי `govforms.gov.il`, `myvisit.com` ו-`recognition.mod.gov.il` מזוהות דרך `lookup_portal_action` ומוצגות כקישורים רשמיים ישירים במקום לנסות למלא אותן כטופסי React.

## כלים (23 MCP Tools)
| כלי | מצב | תיאור |
|---|---|---|
| `get_shikum_settings` | הגדרות | ההגדרות הנוכחיות, האם נדרשת הגדרה ראשונה, שאלות ההגדרה ובדיקות תקינות מהירות. |
| `configure_shikum` | הגדרות | שמירת תשובות שהסוכן רשאי לשנות, רק לכיוון הבטוח יותר; לשאר מוחזרת פקודת `shikum-mcp init`. |
| `ensure_shikum_session` | התחברות | זיהוי סשן קיים, או מילוי ת"ז + טלפון/דוא"ל מהתצורה המקומית ובקשת קוד חד פעמי (`otp_required`). ללא תצורה: המתנה להתחברות ידנית. |
| `submit_login_otp` | התחברות | הזנת הקוד החד פעמי והשלמת ההתחברות. |
| `submit_reimbursement` | שליחה | מילוי בקשת החזר וצירוף הקבלה; עם `confirm=True` לחיצה על `שליחת הבקשה` והחזרת מספר הבקשה. |
| `submit_quick_medical_equipment_refund` | שליחה | העלאת חשבונית לאשף ציוד רפואי, מעבר על שלבי `המשך` ושליחה. |
| `submit_inquiry` | שליחה | מילוי ושליחת פנייה ב-`/universalRequest/3`. |
| `parse_receipt` | מקומי (Offline) | קריאה מקומית של קבלה (PDF / תמונה / טקסט), הפרדת מע"מ/סכומי ביניים + מיסוך PII/PHI. |
| `prepare_reimbursement_draft` | Draft-Only | מילוי טיוטת החזר ב-`/reimbursements`, בחירת נושא/תת-נושא, מילוי `#request-note` (עד 500 תווים), שבב סוג קובץ וצירוף קבלה — עצירה לפני `שליחת הבקשה`. |
| `prepare_quick_medical_equipment_refund` | Draft-Only | העלאת חשבונית בודדת לאשף `/refunds/medical-equipment` (`input#medical-equipment-upload`) שבו האתר מבצע OCR בצד שרת — עצירה לפני המשך. |
| `prepare_inquiry_draft` | Draft-Only | מילוי טיוטת פנייה ב-`/universalRequest/3` (נושא, תת-נושא, `#request-note` וצירוף קבצים) — עצירה לפני `שליחת הבקשה`. |
| `prepare_add_child_draft` | Draft-Only + No-ID | פתיחת `/requests/update-personal-details/8/18`, מילוי שם/תאריך לידה/מין בלבד והשארת שדה `תעודת זהות` ריק להזנה ידנית. |
| `check_daycare_eligibility_prereq` | Read-Only (Zero-PHI) | בדיקה יזומה לפני הגשת `החזר מעון/צהרון/קייטנה/פנימייה` האם רשומים ילדים בפרופיל (בוליאני/כמות בלבד, ללא שמות/ת"ז). |
| `check_inquiry_updates` | Read-Only | סריקת `/applies`, מיסוך PII, השוואה ל-`.shikum_state/applies_snapshot.json` ודיווח על פניות חדשות, שינויי סטטוס ופניות שקיבלו מספר (`number_assigned`, לפי נושא + תאריך כשעוד אין מספר). |
| `read_inquiry_messages` | Read-Only | פתיחת כל פנייה ב-`/applies` (הרחבה בלבד) והחזרת ההודעה החדשה ביותר, עם `has_new_message` לעומת הקריאה הקודמת. |
| `list_request_taxonomy` | מקומי (Offline) | חיפוש וצפייה בכל 13 הנושאים ו-~110 תתי-הנושאים של `/universalRequest/3` וקטגוריות ההחזר. |
| `lookup_portal_action` | מקומי (Offline) | ניתוב פעולה לכתובת המדויקת ב-`myshikum.mod.gov.il` או לזיהוי טופס חיצוני (`govforms.gov.il` / `myvisit.com` / `recognition.mod.gov.il`). |
| `search_public_rights` | מקומי (Offline) | חיפוש בכל האתר הפומבי לפי פסקאות: קטע רלוונטי, טקסט מלא של הפסקה וקישור רשמי. |
| `ask_public_rights` | מקומי (Offline) | RAG: שאלה בשפה חופשית (עברית או אנגלית) ← פסקאות ממוספרות [1]..[k] עם כותרת, תאריך וקישור רשמי, מוכנות לציטוט. |
| `get_public_page` | מקומי (Offline) | טקסט מלא של עמוד לפי כתובת, נתיב או כותרת (למשל `/rights/injury-type/leg-amputee`). |
| `list_public_pages` | מקומי (Offline) | רשימת עמודים לפי קטגוריה או מדור. |
| `list_public_rights_categories` | מקומי (Offline) | סטטיסטיקה של המאגר: עמודים לפי קטגוריה, תאריך איסוף וסיכומים ידניים. |
| `check_portal_selectors` | Read-Only | דיאגנוסטיקה לקריאה בלבד שבודקת אילו סלקטורים מזוהים בעמוד הפתוח. |

## התקנה מקומית
```bash
git clone https://github.com/KanielDatz/shikum-mcp.git
cd shikum-mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium
```
התקנה עם גרסאות נעולות ובדיקת hash (מומלץ):
```bash
pip install --require-hashes -r requirements.lock        # או requirements-all.lock עם rag, ocr ו-keyring
pip install --no-deps -e .
```

לתמיכה ב-OCR מקומי לתמונות וקבצי PDF סרוקים:
```bash
pip install -e ".[ocr]"
# ובמערכת ההפעלה (Ubuntu/Debian): sudo apt-get install tesseract-ocr tesseract-ocr-heb poppler-utils
```
לחלופין, ניתן להשתמש במודל Vision מקומי ב-Ollama בלבד (אך ורק על `localhost`):
```bash
export SHIKUM_OLLAMA_VISION_MODEL="llama3.2-vision"
```

## הגדרה ראשונה (Onboarding)
```bash
shikum-mcp init      # שאלה אחת בכל פעם, עם הסבר; Enter משאיר את הערך הנוכחי. אפשר להריץ שוב בכל זמן.
shikum-mcp doctor    # בדיקת הרשאות קבצים, פרטי התחברות, דפדפן ופרוקסי
shikum-mcp doctor --login-dry-run   # גם התחברות עד בקשת הקוד (שולח קוד אמיתי)
shikum-mcp show      # ההגדרות הנוכחיות, בלי סודות
shikum-mcp purge     # מחיקת פרופיל הדפדפן, צילומי מסך ומצב (‎--history, --credentials, --all למחיקה מלאה)
```
השאלות: לאן נשלח הקוד (נייד או מייל), מי מעביר אותו (אתה או הסוכן מהמייל), איפה נשמרים הפרטים, מה מותר לשלוח, מאיזו תיקייה מותר להעלות קבצים, שמירת צילומי מסך והיסטוריה, הגדרות קונטיינר, ומה לדווח. בסוף מוצג סיכום לאישור. מספר הזהות נבדק לפי ספרת הביקורת ולא מוצג. ההגדרות נשמרות ב-`~/.config/shikum-mcp/config.json` (0600, אפשר לשנות עם `SHIKUM_CONFIG_FILE`).

**דרך הסוכן (כל מודל, לא רק Claude):** הסוכן קורא ל-`get_shikum_settings`, שואל אותך את השאלות אחת-אחת, ושומר עם `configure_shikum` רק מה שמותר לו: הגדרות שמחמירות (למשל מ-`confirm_each` ל-`drafts_only`). את פרטי ההתחברות ואת כל מה שמרחיב הרשאות (שליחה, קריאת מייל, תיקיית קבצים, דפדפן ופרוקסי) מגדירים רק במסוף עם `shikum-mcp init`, כך שהוראה זדונית בקבלה או בהודעה לא יכולה לשנות אותם.

| הגדרה | משתנה סביבה | ברירת מחדל | ערכים |
|---|---|---|---|
| `send_policy` | `SHIKUM_SEND_POLICY` | `drafts_only` | `drafts_only` / `confirm_each` / `auto` |
| `otp_mode` | `SHIKUM_OTP_MODE` | `manual` | `manual` / `agent_email` |
| `credential_store` | `SHIKUM_CREDENTIAL_STORE` | `keyring` | `keyring` (צריך `pip install -e ".[keyring]"`) / `env` / `file` |
| `attachment_dir` | `SHIKUM_ATTACHMENT_DIR` | `~/ShikumInbox` | תיקייה |
| `max_file_mb` | `SHIKUM_MAX_FILE_MB` | `10` | עד 50 |
| `screenshot_retention_hours` | `SHIKUM_SCREENSHOT_RETENTION_HOURS` | `24` | `0` = לא למחוק |
| `redact_screenshots` | `SHIKUM_REDACT_SCREENSHOTS` | `true` | |
| `screenshot_scope` | `SHIKUM_SCREENSHOT_SCOPE` | `form` | `form` (רק אזור הטופס, בלי כותרת ותפריט) / `full` |
| `history_retention_days` | `SHIKUM_HISTORY_RETENTION_DAYS` | `365` | `0` = לתמיד |
| `headless` | `SHIKUM_HEADLESS` | `false` | |
| `chromium_path` | `SHIKUM_CHROMIUM_PATH` | | נתיב ל-Chromium של המערכת כאשר `playwright install chromium` חסום |
| `no_sandbox` | `SHIKUM_NO_SANDBOX` | `false` | `--no-sandbox`, לקונטיינרים בלבד |
| `proxy` | `SHIKUM_PROXY` | (נקרא מ-`HTTPS_PROXY`) | `http://user:pass@proxy:3128`; שם המשתמש והסיסמה מועברים בנפרד כי Chromium מתעלם מהם בכתובת. `none` מבטל |
| `ignore_https_errors` | `SHIKUM_IGNORE_HTTPS_ERRORS` | `false` | רק כשהפרוקסי חותם מחדש את TLS |

משתנה סביבה גובר על קובץ התצורה. אם קובץ התצורה לא נמצא, `doctor`, `show`, תחילת השרת ו-`ensure_shikum_session` / `get_shikum_settings` / כלי השליחה מחזירים אזהרה (`config_warning`) במקום לעבור בשקט לברירות המחדל. `SHIKUM_AUTO_SUBMIT=0` מכבה שליחה בכל מקרה. פרטי התחברות אפשר גם להגדיר במשתנים `SHIKUM_ID_NUMBER`, `SHIKUM_LOGIN_PHONE` / `SHIKUM_LOGIN_EMAIL`, `SHIKUM_LOGIN_METHOD`.

### קוד ההתחברות: ידני או מהמייל
- **`manual` (ברירת מחדל, מומלץ):** `ensure_shikum_session` מחזיר `otp_required`, והסוכן שואל אותך מה הקוד. הסוכן לא מחפש בתיבת המייל, גם אם יש לו גישה.
- **סיכון השתלטות:** מי שיכול גם להפעיל את `ensure_shikum_session` וגם לקרוא את המייל או ה-SMS שלך יכול להתחבר לאזור האישי בשמך. לכן ברירת המחדל היא קוד ידני, יש מגבלה של 3 בקשות קוד ב-10 דקות (2 במצב `agent_email`), ומעבר ל-`agent_email` אפשרי רק במסוף.
- **`agent_email` (אופציונלי):** רק כשהקוד נשלח למייל ולסוכן כבר יש גישה לתיבה שלך. `otp_required` כולל את השולח (`shemesh_preprod@mod.gov.il`), תחילת הנושא, ושעת הבקשה. הסוכן קורא רק את המייל החדש ביותר מהשולח הזה שהגיע אחרי הבקשה, לוקח רק את הספרות, לא מעביר ולא שומר את המייל, ואם לא הגיע מייל תוך כ-2 דקות הוא עוצר ומודיע לך. לכל היותר 2 בקשות קוד ב-10 דקות (`otp_rate_limited`). הסיכון: הסוכן יכול להתחבר לאזור האישי בלי שתדע.
- לשרת עצמו אין גישה למייל ואין בו פרטי מייל. שתי דוגמאות נפרדות לקריאת הקוד, שמדפיסות רק את הספרות:
  - [`examples/imap_otp_reader.py`](./examples/imap_otp_reader.py): כל תיבת מייל עם IMAP וסיסמת אפליקציה, ספרייה סטנדרטית בלבד. הכי פשוט להגדרה, גם בקונטיינר.
  - [`examples/gmail_otp_reader.py`](./examples/gmail_otp_reader.py): Gmail API בהרשאת קריאה בלבד (דורש פרויקט ב-Google Cloud).
- **הקוד בצ'אט:** בכל `otp_required` יש הודעה מוכנה לבעל החשבון (`ask_account_holder`, ובאנגלית `ask_account_holder_en`) עם היעד המוסתר, מספר הספרות ושעת התפוגה. `submit_login_otp` מקבל את התשובה כמו שהיא ("הקוד הוא 1234"). קוד שהגיע אחרי 5 דקות מחזיר `otp_expired`.
- האתר מגביל לכ-3 קודים ב-10 דקות. אחרי `otp_rate_limited` מחכים כ-7 דקות. לא קוראים שוב ל-`ensure_shikum_session` בזמן ההמתנה לקוד.
- מדריך באנגלית לסוכן אישי שרץ בלי השגחה (קונטיינר, קוד מהמייל או מהצ'אט, טופס ההחזר, קריאת פניות): [`docs/unattended-agents.md`](./docs/unattended-agents.md).

זרימה לעוזר אישי (`confirm_each`): העוזר מקבל קבלה ושומר אותה בתיקיית הקבצים ← `parse_receipt` ← `submit_reimbursement` (מילוי, צילום מסך, `confirmation_token`) ← אישור בעל החשבון ← `submit_reimbursement(..., confirm=True, confirmation_token=...)`. אם מוחזר `login_required` עם `otp_required`, העוזר משיג את הקוד לפי `otp_mode`, קורא ל-`submit_login_otp` ומריץ שוב.

### קונטיינר ללא גישה להורדת דפדפן (למשל NanoClaw)
```bash
shikum-mcp init --headless --no-sandbox --chromium-path /usr/bin/chromium
# או במשתני סביבה:
export SHIKUM_HEADLESS=1 SHIKUM_NO_SANDBOX=1 SHIKUM_CHROMIUM_PATH=/usr/bin/chromium
# אם הפרוקסי דורש הזדהות: HTTPS_PROXY נקרא אוטומטית, או SHIKUM_PROXY=http://user:pass@host:port
# אם הפרוקסי חותם מחדש את TLS:
export SHIKUM_IGNORE_HTTPS_ERRORS=1
```
כשה-HOME בקונטיינר לא נשמר בין הפעלות, `~/.config` נמחק וההגדרות חוזרות לברירות המחדל. שמור את התצורה בנתיב קבוע:
```bash
export SHIKUM_CONFIG_FILE=/data/shikum/config.json SHIKUM_CREDENTIALS_FILE=/data/shikum/credentials.json SHIKUM_DATA_DIR=/data/shikum/state
```
מסך הקוד במייל מציג ארבע תיבות ספרה (`#otp1`..`#otp4`); `submit_login_otp` ממלא ספרה בכל תיבה ולוחץ על "המשך" (`#continue-valid-button`).

## חיבור ל-Antigravity / Claude Code / NanoClaw

```json
{
  "mcpServers": {
    "shikum-mcp": {
      "command": "/path/to/shikum-mcp/.venv/bin/shikum-mcp",
      "args": []
    }
  }
}
```

### התקנת הסקיל `shikum-assistant`
הסקיל נמצא ב-[`shikum-assistant/`](./shikum-assistant/) וכן ב-`.agent/skills/shikum-assistant/`:
```bash
mkdir -p ~/.claude/skills
cp -r shikum-assistant ~/.claude/skills/shikum-assistant
```

## דיאגנוסטיקה ומיפוי סלקטורים (אופציונלי למפתחים)
משתמשי קצה אינם צריכים להגדיר סלקטורים — סלקטורי React + MUI של `myshikum.mod.gov.il` מובנים כברירת מחדל. במקרה של שינוי עתידי באתר:
```bash
shikum-mcp-inspect --diagnose --url https://myshikum.mod.gov.il/universalRequest/3
shikum-mcp-inspect --dump-defaults > selectors.local.json
export SHIKUM_SELECTORS_FILE="$(pwd)/selectors.local.json"
```

## רענון מאגר הזכויות
המאגר נשמר בחבילה (`src/shikum_mcp/data/site_corpus.jsonl.gz`) ונטען אוטומטית. לרענון מהאתר (פומבי, robots.txt מתיר):
```bash
shikum-mcp-crawl-site --skill-references shikum-assistant/references
```
הפקודה מעדכנת גם את `shikum-assistant/references/` (אינדקס העמודים ומדריכי הזכויות המלאים), כך שהסקיל אינפורמטיבי גם בלי השרת.

## חיפוש לפי משמעות (RAG מקומי, אופציונלי)
בלי תוספות, החיפוש הוא לפי מילים (SQLite FTS5). עם התוספת `rag` מתווסף חיפוש לפי משמעות, שמוצא גם ניסוחים אחרים ("כסף לבגדים" ← מענק ביגוד, "help paying for university" ← מימון שכר לימוד):
```bash
pip install -e ".[rag]"
shikum-mcp-build-index            # אופציונלי: בנייה מראש (כ-1.5 דקות במעבד רגיל)
```
- מודל רב-לשוני קטן (`paraphrase-multilingual-MiniLM-L12-v2`, כ-220MB) רץ על המחשב שלך דרך `fastembed` (ONNX, ללא GPU). השאלות לא נשלחות לשום שרת.
- המודל יורד פעם אחת מ-Hugging Face. אחר כך הכול עובד בלי רשת.
- אם לא בנית מראש, האינדקס נבנה ברקע בפעם הראשונה שמחפשים, ועד שהוא מוכן החיפוש לפי מילים בלבד (`semantic_index: "building"`).
- האינדקס נשמר באותו קובץ SQLite ונבנה מחדש אוטומטית כשהמאגר מתעדכן.

| משתנה | ברירת מחדל | תיאור |
|---|---|---|
| `SHIKUM_MODEL_DIR` | `~/.cache/shikum-mcp/models` | איפה לשמור את המודל |
| `SHIKUM_EMBED_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | כל מודל טקסט ש-fastembed תומך בו |
| `SHIKUM_SEMANTIC` | `1` | `0` מכבה את החיפוש לפי משמעות |
| `HF_HUB_DISABLE_XET` | — | `1` אם ההורדה נתקעת מאחורי פרוקסי (משתמש ב-CDN הרגיל במקום Xet) |

## הרצת בדיקות
```bash
pytest -v
```
