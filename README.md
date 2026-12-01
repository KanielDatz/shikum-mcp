# `shikum-mcp` — שרת MCP מקומי + סקיל לאתר אגף השיקום

> **הבהרה קבועה:** פרויקט קהילתי עצמאי בקוד פתוח. אינו קשור, אינו מופעל ואינו מאושר על ידי משרד הביטחון או אגף השיקום.

שרת **MCP מקומי (`stdio`)** בקוד פתוח מבוסס Python (`FastMCP`) + סקיל [`shikum-assistant`](./shikum-assistant/SKILL.md) לשימוש ב-**Antigravity**, **Claude Code** ו-**NanoClaw**.

## עקרונות אבטחה ופרטיות (Non-Negotiable)
1. **Local-First בלבד (`stdio`):** רץ 100% מקומית. אין שרת מרוחק, אין טלמטריה ואין העלאת קבלות לענן.
2. **אפס שמירת סיסמאות / קודי SMS:** ההזדהות לאזור האישי מתבצעת תמיד ידנית (Human-in-the-Loop) בחלון Chromium גלוי (`headless=False`) עם פרופיל מקומי (`.browser_profile/`, מוחרג ב-`.gitignore`).
3. **טיוטות בלבד (Draft-Only):** אף כלי אינו לוחץ אוטומטית על כפתור "שלח". השרת ממלא את הטופס, מצרף את הקבלה, שומר צילום מסך מקומי לווידוא ועוצר כדי שהמשתמש יאשר וישלח ידנית.
4. **הגנה על מידע רפואי רגיש (Zero-PHI + Redaction):**
   - שכבת מיסוך מקומית ([`redaction.py`](./src/shikum_mcp/redaction.py)) מסתירה ת"ז, מספרי תיק, טלפונים, כתובות מייל ושמות רופאים לפני החזרת טקסט למודל.
   - חיפוש זכויות (שלב ב') מתבצע מול מאגר SQLite FTS5 מקומי של מידע פומבי בלבד מ-`shikum.mod.gov.il`, ללא בקשת אבחנות רפואיות.

## כלים (MCP Tools)
| כלי | תיאור |
|---|---|
| `ensure_shikum_session` | פתיחת האזור האישי בחלון Playwright גלוי (`headless=False`), זיהוי התחברות קיימת או המתנה להזדהות SMS ידנית. |
| `parse_receipt` | קריאה מקומית של קבלה (PDF / תמונה / טקסט), חילוץ ספק, תאריך, סכום (כולל התמודדות עם שורות מע"מ, סכומי ביניים ומפרידי אלפים), מספר קבלה וקטגוריה + טקסט ממוסך (Redacted). |
| `prepare_reimbursement_draft` | מילוי טופס החזר הוצאות (כולל תמיכה ב-`<select>` ובתפריטי ARIA / Angular Material), צירוף קבלה, עצירה לפני שליחה ושמירת צילום מסך לווידוא. |
| `prepare_inquiry_draft` | מילוי טופס פנייה לאגף השיקום וצירוף קבצים, עצירה לפני שליחה עם צילום מסך. |
| `search_public_rights` | חיפוש מקומי (SQLite FTS5) במאגר הזכויות הפומבי של `shikum.mod.gov.il` (20 ערכי זכויות פומביים, ללא PHI) + רשימת הקטגוריות הזמינות. |
| `list_public_rights_categories` | הצגת כל קטגוריות הזכויות הפומביות ומספר הערכים בכל קטגוריה במאגר המקומי (ללא PHI). |
| `check_portal_selectors` | אבחון **לקריאה בלבד (Read-Only)** של הסלקטורים המוגדרים מול העמוד הפתוח בדפדפן, ללא שינוי שדות וללא שליחה. |

### מאגר הזכויות הפומבי המקומי (Zero-PHI)
מאגר ה-SQLite FTS5 המקומי כולל כברירת מחדל **20 ערכי זכויות פומביים** המכסים את הקטגוריות המרכזיות ב-`shikum.mod.gov.il`:
- **הבראה וחמי מרפא:** ימי הבראה במלונות, חמי מרפא (במלון ומחוץ למלון), הבראה לזכאי פסוריאזיס ואסתמה.
- **בריאות וטיפולים:** החזר הוצאות רפואיות ותרופות, טיפולים נפשיים ופסיכותרפיה, פיזיותרפיה/הידרותרפיה וטיפולים משלימים, ציוד רפואי/אורתופדיה/מדרסים/שמיעה ואופטיקה, טיפולי שיניים.
- **לימודים ותעסוקה:** לימודים אקדמיים והשכלה גבוהה, הכשרה מקצועית והסבה תעסוקתית, שיקום תעסוקתי והקמת עסק עצמאי.
- **דיור וניידות:** סיוע בשכר דירה, רכישת דירה/משכנתא והתאמת דיור, רכב רפואי/הלוואה עומדת ואחזקת רכב, דמי ניידות ונסיעות/חניה לטיפולים.
- **תגמולים, משפחה וקהילה:** תגמולי מחיה כלליים (תט"ר, תג"מ, נצרך — מידע פומבי בלבד), מענקים שנתיים (ציוד ביתי, הבראה, ביגוד), סיוע לבני משפחה/הורים/ילדים, מועדוני שיקום וספורט, ועזרת הזולת.

שדרוג המאגר המקומי הוא אידמפוטנטי — ערכי ברירת מחדל חדשים מתווספים אוטומטית מבלי למחוק עמודים פומביים שסונכרנו מקומית:
```bash
shikum-mcp-sync-rights --list-categories
```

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

הוסיפו את הגדרת השרת לקובץ קונפיגורציית ה-MCP שלכם:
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
הסקיל נמצא ב-[`shikum-assistant/`](./shikum-assistant/) וכן מוגדר ב-`.agent/skills/shikum-assistant/`:
```bash
# ל-Claude Code:
mkdir -p ~/.claude/skills
cp -r shikum-assistant ~/.claude/skills/shikum-assistant
```

## מיפוי, אבחון ועדכון סלקטורים (Inspector)
אם ממשק `shikum.mod.gov.il` משתנה, ניתן להריץ אבחון סלקטורים לקריאה בלבד או לפתוח את Playwright Inspector מקומית:
```bash
# אבחון סלקטורים לקריאה בלבד מול הפרופיל המקומי (ללא שינוי או שליחת טפסים):
shikum-mcp-inspect --diagnose --url https://shikum.mod.gov.il/personal-area/reimbursements

# פתיחת Playwright Inspector למיפוי ידני:
shikum-mcp-inspect

# הדפסת סלקטורי ברירת המחדל לקובץ עקיפה מקומי:
shikum-mcp-inspect --dump-defaults > selectors.local.json
export SHIKUM_SELECTORS_FILE="$(pwd)/selectors.local.json"
```

## הרצת בדיקות
```bash
pytest -v
```
