# תדריך פיתוח (Antigravity Brief): שרת MCP מקומי + סקיל לאתר אגף השיקום (`shikum-mcp`)

## 1. מטרת הפרויקט
בניית שרת **MCP מקומי (`stdio`)** בקוד פתוח עבור אתר אגף השיקום של משרד הביטחון (`shikum.mod.gov.il`), ורישום הסקיל `shikum-assistant` (נמצא בתיקייה `shikum-assistant/SKILL.md`) לשימוש ב-Antigravity, Claude Code ו-NanoClaw.

המערכת תאפשר:
1. **שליחת קבלות להחזרי הוצאות** — קריאת קבלה (PDF/תמונה), מילוי אוטומטי של טופס ההחזר באזור האישי וצירוף הקובץ (טיוטה בלבד).
2. **שליחת פניות לאגף השיקום** — ניסוח פנייה מסודרת ומילוי טופס הפנייה באזור האישי (טיוטה בלבד).
3. **שלב ב' — מיצוי זכויות ללא חשיפת מידע רפואי רגיש (PHI)** — חיפוש ושאילתות על מאגר הזכויות הפומבי של האגף בצורה אנונימית ובטוחה.

> **הבהרה קבועה (חובה ב-README ובפלט הראשוני של השרת):** פרויקט קהילתי עצמאי בקוד פתוח. אינו קשור, אינו מופעל ואינו מאושר על ידי משרד הביטחון או אגף השיקום.

---

## 2. עקרונות אבטחה ופרטיות (Non-Negotiable)
1. **Local-First בלבד:** השרת רץ 100% מקומית (`stdio`). אין שום שרת מרוחק, טלמטריה או שמירת קבלות בענן.
2. **אפס שמירת סיסמאות / פרטי הזדהות:** ההזדהות לאזור האישי (SMS / הזדהות לאומית) מתבצעת **תמיד ידנית על ידי המשתמש (Human-in-the-Loop)** בתוך חלון דפדפן גלוי (`headless=False`) עם פרופיל מקומי (`persistent_context`).
3. **איסור שליחה אוטומטית (Draft-Only + Explicit Approval):** אף כלי לא לוחץ על כפתור "שלח" הסופי באופן אוטומטי. ה-MCP ממלא את הטופס, מעלה את הקובץ, מחזיר סיכום + צילום מסך של הטופס הממולא, וממתין שהמשתמש יבדוק ויאשר/ילחץ ידנית.
4. **הגנה על מידע רפואי רגיש (PHI/PII):**
   - מודול Redaction מקומי (Regex + כללים) שממסך ת"ז, מספרי תיק, טלפונים ושמות רופאים לפני החזרת טקסט למודל.
   - בשלב מיצוי הזכויות: לעולם לא לבקש מהמשתמש אבחנות רפואיות או היסטוריה רפואית. העבודה תהיה מבוססת על מאגר הידע הפומבי של האגף ושאלות רוחב לא-מזהות.

---

## 3. ארכיטקטורה וסטאק טכני
- **שפה:** Python 3.11+
- **מסגרת MCP:** `mcp` (`FastMCP`) עם `stdio` transport.
- **אוטומציית דפדפן:** `playwright` (Chromium) במצב `launch_persistent_context` (תיקיית `.browser_profile/` מוחרגת ב-`.gitignore`).
- **חילוץ נתונים מקבלות (`parse_receipt`):**
  - `pypdf` / `pdfplumber` עבור PDF טקסטואלי.
  - תמיכה ב-OCR מקומי (או חיבור ל-Ollama מקומי עם מודל Vision) עבור תמונות/קבצי PDF סרוקים — ללא שליחת הקובץ ל-API חיצוני.
- **מיצוי זכויות (שלב ב'):** סקריפט סריקה למאגר דפי הזכויות הפומבי של `shikum.mod.gov.il` -> שמירה מקומית ב-SQLite FTS5 לחיפוש מהיר ללא תלות חיצונית.

---

## 4. כלים (MCP Tools) למימוש
1. `ensure_shikum_session()` — פתיחת האזור האישי בחלון Playwright גלוי, זיהוי התחברות או המתנה להזדהות SMS ידנית.
2. `parse_receipt(file_path: str)` — קריאת קבלה מקומית והחזרת JSON מובנה (`vendor`, `date`, `amount`, `currency`, `receipt_number`, `suggested_category`, `raw_text_redacted`).
3. `prepare_reimbursement_draft(file_path: str, category: str, amount: float, date: str, notes: str = "")` — מילוי טופס החזר הוצאות, צירוף קובץ, עצירה לפני שליחה ושמירת צילום מסך לווידוא.
4. `prepare_inquiry_draft(subject: str, category: str, body: str, attachment_paths: list[str] = [])` — מילוי טופס פנייה לאגף השיקום ועצירה לפני שליחה.
5. `search_public_rights(query: str, category: str | None = None)` — חיפוש במאגר הפומבי המקומי של דפי הזכויות.

---

## 5. משימות ביצוע ל-Antigravity
1. הקם את פרויקט `shikum-mcp` (עם `pyproject.toml`, `.gitignore` קשיח, `README.md` וטסטים).
2. ממש את `receipt_parser.py` + שכבת Redaction + בדיקות יחידה.
3. ממש את `browser.py` (Playwright persistent context) ו-`selectors.py` (עם מצב inspect/record למיפוי סלקטורים מהיר).
4. ממש את שרת `FastMCP` (`server.py`) עם כל הכלים והעצירה המובנית לפני שליחה.
5. העתק ורשום את הסקיל `shikum-assistant/` בנתיבי הסקילים המתאימים (`.agent/skills/shikum-assistant/` ו/או `~/.claude/skills/shikum-assistant/`).
