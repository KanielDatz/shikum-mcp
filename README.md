# `shikum-mcp` — שרת MCP מקומי + סקיל לאתר אגף השיקום

> **הבהרה קבועה:** פרויקט קהילתי עצמאי בקוד פתוח. אינו קשור, אינו מופעל ואינו מאושר על ידי משרד הביטחון או אגף השיקום.

שרת **MCP מקומי (`stdio`)** בקוד פתוח מבוסס Python (`MCPServer` / `FastMCP`) + סקיל [`shikum-assistant`](./shikum-assistant/SKILL.md) הממופה מול המערכת החיה של האזור האישי (**React + Material-UI** בכתובת `myshikum.mod.gov.il`, הזדהות **Azure AD B2C** ב-`login.myshikum.mod.gov.il`) ומאגר הזכויות הפומבי (`shikum.mod.gov.il`).

## עקרונות אבטחה ופרטיות (Non-Negotiable)
1. **Local-First בלבד (`stdio`):** רץ 100% מקומית. אין שרת מרוחק, אין טלמטריה ואין העלאת קבלות לענן.
2. **אפס שמירת סיסמאות, תעודות זהות או קודי SMS OTP:**
   - ההתחברות ל-`login.myshikum.mod.gov.il` (ת"ז + קוד חד פעמי ב-SMS) מתבצעת **תמיד ידנית** בחלון Chromium גלוי (`headless=False`) עם פרופיל מקומי (`.browser_profile/`, מוחרג ב-`.gitignore`). הודות ל-`offline_access` של MSAL, הסשן נשמר בפרופיל המקומי בין הרצות.
   - **כלל ברזל:** שום כלי אינו ממלא אוטומטית מספר תעודת זהות (`תעודת זהות` / `identityNumber`) בשום שדה — כולל לא בהתחברות ולא בטופס הוספת ילד או בן/בת זוג.
3. **טיוטות בלבד (Draft-Only):** אף כלי אינו לוחץ אוטומטית על `"שליחת הבקשה"`, `"שלח"`, `"אישור"` או `"המשך"`. השרת ממלא את הטיוטה (כולל שמירה על מגבלת 500 תווים של `#request-note`), מצרף קבצים, שומר צילום מסך מקומי לווידוא ועוצר כדי שהמשתמש יאשר וישלח ידנית.
4. **הגנה על מידע רפואי רגיש (Zero-PHI + Redaction):**
   - שכבת מיסוך מקומית ([`redaction.py`](./src/shikum_mcp/redaction.py)) מסתירה ת"ז, מספרי תיק, טלפונים, כתובות מייל ושמות רופאים לפני החזרת טקסט למודל.
   - מאגר הזכויות הפומבי (SQLite FTS5) מכיל **21 רשומות פומביות** עם קישורים מאומתים ל-`shikum.mod.gov.il` ללא PHI.
5. **הפרדת טפסי GovForms ומערכות חיצוניות:**
   - פעולות המפנות לטפסי `govforms.gov.il`, `myvisit.com` ו-`recognition.mod.gov.il` מזוהות דרך `lookup_portal_action` ומוצגות כקישורים רשמיים ישירים במקום לנסות למלא אותן כטופסי React.

## כלים (13 MCP Tools)
| כלי | מצב | תיאור |
|---|---|---|
| `ensure_shikum_session` | Human-in-the-Loop | פתיחת `myshikum.mod.gov.il` בחלון Chromium גלוי, זיהוי התחברות קיימת או המתנה להזדהות ידנית ב-`login.myshikum.mod.gov.il`. |
| `parse_receipt` | מקומי (Offline) | קריאה מקומית של קבלה (PDF / תמונה / טקסט), הפרדת מע"מ/סכומי ביניים + מיסוך PII/PHI. |
| `prepare_reimbursement_draft` | Draft-Only | מילוי טיוטת החזר ב-`/reimbursements`, בחירת נושא/תת-נושא, מילוי `#request-note` (עד 500 תווים), שבב סוג קובץ וצירוף קבלה — עצירה לפני `שליחת הבקשה`. |
| `prepare_quick_medical_equipment_refund` | Draft-Only | העלאת חשבונית בודדת לאשף `/refunds/medical-equipment` (`input#medical-equipment-upload`) שבו האתר מבצע OCR בצד שרת — עצירה לפני המשך. |
| `prepare_inquiry_draft` | Draft-Only | מילוי טיוטת פנייה ב-`/universalRequest/3` (נושא, תת-נושא, `#request-note` וצירוף קבצים) — עצירה לפני `שליחת הבקשה`. |
| `prepare_add_child_draft` | Draft-Only + No-ID | פתיחת `/requests/update-personal-details/8/18`, מילוי שם/תאריך לידה/מין בלבד והשארת שדה `תעודת זהות` ריק להזנה ידנית. |
| `check_daycare_eligibility_prereq` | Read-Only (Zero-PHI) | בדיקה יזומה לפני הגשת `החזר מעון/צהרון/קייטנה/פנימייה` האם רשומים ילדים בפרופיל (בוליאני/כמות בלבד, ללא שמות/ת"ז). |
| `check_inquiry_updates` | Read-Only | סריקת `/applies`, מיסוך PII, השוואה ל-`.shikum_state/applies_snapshot.json` ודיווח על פניות חדשות או שינויי סטטוס בלבד. |
| `list_request_taxonomy` | מקומי (Offline) | חיפוש וצפייה בכל 13 הנושאים ו-~110 תתי-הנושאים של `/universalRequest/3` וקטגוריות ההחזר. |
| `lookup_portal_action` | מקומי (Offline) | ניתוב פעולה לכתובת המדויקת ב-`myshikum.mod.gov.il` או לזיהוי טופס חיצוני (`govforms.gov.il` / `myvisit.com` / `recognition.mod.gov.il`). |
| `search_public_rights` | מקומי (Offline) | חיפוש SQLite FTS5 במאגר 21 רשומות הזכויות הפומביות עם קישורים מאומתים ל-`shikum.mod.gov.il`. |
| `list_public_rights_categories` | מקומי (Offline) | הצגת כל קטגוריות הזכויות הפומביות וספירת רשומות במאגר המקומי. |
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

## הרצת בדיקות
```bash
pytest -v
```
