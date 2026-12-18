# `shikum-mcp` — שרת MCP מקומי + סקיל לאתר אגף השיקום

> **הבהרה קבועה:** פרויקט קהילתי עצמאי בקוד פתוח. אינו קשור, אינו מופעל ואינו מאושר על ידי משרד הביטחון או אגף השיקום.

שרת **MCP מקומי (`stdio`)** בקוד פתוח מבוסס Python (`MCPServer` / `FastMCP`) + סקיל [`shikum-assistant`](./shikum-assistant/SKILL.md) הממופה מול המערכת החיה של האזור האישי (**React + Material-UI** בכתובת `myshikum.mod.gov.il`, הזדהות **Azure AD B2C** ב-`login.myshikum.mod.gov.il`) ומאגר הזכויות הפומבי (`shikum.mod.gov.il`).

## עקרונות אבטחה ופרטיות (Non-Negotiable)
1. **Local-First בלבד (`stdio`):** רץ 100% מקומית. אין שרת מרוחק, אין טלמטריה ואין העלאת קבלות לענן.
2. **התחברות אוטומטית מקומית:**
   - ת"ז וטלפון/דוא"ל של בעל החשבון נקראים רק מהמחשב המקומי (משתני סביבה או `.shikum_credentials.json`, מוחרג ב-`.gitignore`) ומוקלדים **רק** ב-`login.myshikum.mod.gov.il`. הם לעולם לא מוחזרים למודל.
   - הקוד החד פעמי (SMS / דוא"ל) מועבר בכל התחברות דרך `submit_login_otp`. הודות ל-`offline_access` של MSAL, הסשן נשמר בפרופיל המקומי (`.browser_profile/`) כך שהתחברות נדרשת רק לעיתים.
   - טפסי הפורטל לעולם לא ממלאים ת"ז של בן/בת זוג או ילד/ה.
3. **שליחה אמיתית אחרי אישור:** כלי `submit_*` ממלאים את הטופס ומחזירים `awaiting_confirmation` וצילום מסך. רק קריאה חוזרת עם `confirm=True` לוחצת על `"שליחת הבקשה"`, ממתינה לאישור האתר ומחזירה מספר בקשה וצילום מסך. הם לא שולחים כאשר חסר שדה חובה, ולא שולחים שוב קבלה זהה (טביעת SHA-256 ב-`.shikum_state/submissions.json`) אלא עם `allow_duplicate=True`. `SHIKUM_AUTO_SUBMIT=0` מכבה שליחה לחלוטין. כלי `prepare_*` נשארים טיוטה בלבד.
4. **הגנה על מידע רפואי רגיש (Zero-PHI + Redaction):**
   - שכבת מיסוך מקומית ([`redaction.py`](./src/shikum_mcp/redaction.py)) מסתירה ת"ז, מספרי תיק, טלפונים, כתובות מייל ושמות רופאים לפני החזרת טקסט למודל.
   - מאגר הזכויות הפומבי (SQLite FTS5) מכיל את **כל האתר הפומבי `shikum.mod.gov.il`** (נאסף מה-sitemap, מאונדקס לפי פסקאות, כולל מדריכי זכויות לפי סוג פגיעה) ועוד 21 סיכומים ידניים. ללא מידע אישי.
5. **הפרדת טפסי GovForms ומערכות חיצוניות:**
   - פעולות המפנות לטפסי `govforms.gov.il`, `myvisit.com` ו-`recognition.mod.gov.il` מזוהות דרך `lookup_portal_action` ומוצגות כקישורים רשמיים ישירים במקום לנסות למלא אותן כטופסי React.

## כלים (20 MCP Tools)
| כלי | מצב | תיאור |
|---|---|---|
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
| `check_inquiry_updates` | Read-Only | סריקת `/applies`, מיסוך PII, השוואה ל-`.shikum_state/applies_snapshot.json` ודיווח על פניות חדשות או שינויי סטטוס בלבד. |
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

לתמיכה ב-OCR מקומי לתמונות וקבצי PDF סרוקים:
```bash
pip install -e ".[ocr]"
# ובמערכת ההפעלה (Ubuntu/Debian): sudo apt-get install tesseract-ocr tesseract-ocr-heb poppler-utils
```
לחלופין, ניתן להשתמש במודל Vision מקומי ב-Ollama בלבד (אך ורק על `localhost`):
```bash
export SHIKUM_OLLAMA_VISION_MODEL="llama3.2-vision"
```

## הגדרת התחברות ושליחה אוטומטית

משתני סביבה (או קובץ `.shikum_credentials.json` עם המפתחות `id_number`, `phone`, `email`, `method`):

| משתנה | תיאור |
|---|---|
| `SHIKUM_ID_NUMBER` | מספר ת"ז של בעל החשבון (נבדקת ספרת ביקורת). |
| `SHIKUM_LOGIN_PHONE` | טלפון נייד לקבלת הקוד. |
| `SHIKUM_LOGIN_EMAIL` | דוא"ל לקבלת הקוד (חלופה לטלפון). |
| `SHIKUM_LOGIN_METHOD` | `phone` או `email` (ברירת מחדל: phone אם הוגדר). |
| `SHIKUM_CREDENTIALS_FILE` | נתיב חלופי לקובץ הפרטים. |
| `SHIKUM_HEADLESS` | `1` להרצה ללא חלון (שרת/עוזר אישי). ברירת מחדל: חלון גלוי. |
| `SHIKUM_AUTO_SUBMIT` | `0` מכבה שליחה (כל `submit_*` נשאר טיוטה). |
| `SHIKUM_CHROMIUM_PATH` | נתיב ל-Chromium קיים (למשל `/usr/bin/chromium`) כאשר `playwright install chromium` חסום. |
| `SHIKUM_NO_SANDBOX` | `1` מוסיף `--no-sandbox` (נדרש בחלק מהקונטיינרים). |
| `SHIKUM_PROXY` | פרוקסי לדפדפן, למשל `http://user:pass@proxy:3128`. ללא ערך נקרא `HTTPS_PROXY`; שם משתמש וסיסמה מועברים בנפרד כי Chromium מתעלם מהם בכתובת. `none` מבטל. `NO_PROXY` מועבר כרשימת עקיפה. |
| `SHIKUM_IGNORE_HTTPS_ERRORS` | `1` כאשר הפרוקסי חותם מחדש את TLS. |

זרימה לעוזר אישי: העוזר מקבל קבלה ← `parse_receipt` ← `submit_reimbursement` (מילוי וצילום מסך) ← אישור בעל החשבון ← `submit_reimbursement(..., confirm=True)`. אם מוחזר `login_required` עם `otp_required`, העוזר מבקש מבעל החשבון את הקוד, קורא ל-`submit_login_otp` ומריץ שוב.

**מומלץ:** בהרצה הראשונה הפעל `prepare_reimbursement_draft` עם חלון גלוי כדי לוודא שהבחירות והסלקטורים נכונים, ורק אז עבור ל-`submit_reimbursement`.

### קונטיינר ללא גישה להורדת דפדפן (למשל NanoClaw)
```bash
export SHIKUM_HEADLESS=1 SHIKUM_NO_SANDBOX=1 SHIKUM_CHROMIUM_PATH=/usr/bin/chromium
# אם הפרוקסי דורש הזדהות: HTTPS_PROXY נקרא אוטומטית, או SHIKUM_PROXY=http://user:pass@host:port
# אם הפרוקסי חותם מחדש את TLS:
export SHIKUM_IGNORE_HTTPS_ERRORS=1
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
