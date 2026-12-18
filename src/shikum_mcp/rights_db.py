"""Local SQLite FTS5 public rights knowledge base (Zero-PHI).

Two sources, both public:
1. A curated baseline of eligibility summaries (`SEED_PUBLIC_RIGHTS`).
2. The full public shikum.mod.gov.il site, crawled by `site_crawler` into the bundled
   `data/site_corpus.jsonl.gz` and indexed per page section, so answers can quote the
   exact paragraph and link back to the official page.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import threading
import urllib.request
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from shikum_mcp.site_crawler import DEFAULT_CORPUS_PATH, SitePage, load_corpus


@dataclass(frozen=True)
class PublicRightEntry:
    slug: str
    title: str
    category: str
    summary: str
    eligibility_criteria: str
    required_documents: str
    official_url: str


# Curated public baseline with verified shikum.mod.gov.il URLs (general public info only, zero PHI)
SEED_PUBLIC_RIGHTS: tuple[PublicRightEntry, ...] = (
    PublicRightEntry(
        slug="convalescence-hotels",
        title="ימי הבראה וחמי מרפא במלונות",
        category="הבראה",
        summary=(
            "זכאות לימי הבראה במלונות מוסדרים בישראל דרך חברות התיירות הזכייניות "
            "(כגון אשת טורס והשטיח המעופף), בהתאם למכסת הימים השנתית הכללית באגף השיקום."
        ),
        eligibility_criteria=(
            "נקבע בהתאם לטווח אחוזי הנכות המוכרים ולכללי ההבראה הפומביים של אגף השיקום "
            "(כולל אפשרויות מימוש שנתיות ומלווה במקרים מוגדרים). יש לוודא יתרת ימים באזור האישי "
            "(https://myshikum.mod.gov.il/treatment)."
        ),
        required_documents="הזמנה דרך חברת התיירות הזכיינית לפי יתרת הימים המעודכנת באזור האישי.",
        official_url="https://shikum.mod.gov.il/medical",
    ),
    PublicRightEntry(
        slug="hot-springs-treatments",
        title="חמי מרפא (במלון ומחוץ למלון)",
        category="הבראה",
        summary=(
            "זכאות לטיפולי חמי מרפא במלונות ים המלח, טבריה ואתרים מוסדרים או לכניסות יומיות "
            "לחמי מרפא מחוץ למלון, בהתאם לכללי הזכאות הפומביים."
        ),
        eligibility_criteria=(
            "מיועד לזכאים שעומדים בקריטריונים הפומביים לחמי מרפא לפי טווח אחוזי נכות וסוג "
            "ההכרה הכללי. קיימת אפשרות למימוש כלינה במלון או כטיפולי יום מחוץ למלון."
        ),
        required_documents="בדיקת זכאות באזור האישי (https://myshikum.mod.gov.il/treatment), הפניה/אישור שנתי והזמנה מול הזכיין.",
        official_url="https://shikum.mod.gov.il/medical",
    ),
    PublicRightEntry(
        slug="psoriasis-asthma-convalescence",
        title="הבראה לזכאי פסוריאזיס ואסתמה",
        category="הבראה",
        summary=(
            "מסלולי הבראה ייעודיים באזורי אקלים מותאמים (כגון ים המלח או אזורים ייעודיים אחרים) "
            "המפורסמים בהנחיות הפומביות של אגף השיקום."
        ),
        eligibility_criteria=(
            "נקבע לפי הקריטריונים הכלליים והפומביים המפורסמים באתר אגף השיקום בהתאם לסוג "
            "הזכאות המוכרת והמלצות גורמי הרפואה המוסמכים באגף."
        ),
        required_documents="אישור זכאות תקף באזור האישי והזמנה מוסדרת דרך חברת התיירות הזכיינית.",
        official_url="https://shikum.mod.gov.il/medical",
    ),
    PublicRightEntry(
        slug="medical-reimbursements",
        title="החזר הוצאות רפואיות ותרופות",
        category="החזרי הוצאות",
        summary=(
            "הגשת קבלות להחזר הוצאות עבור תרופות מרשם, טיפולים מאושרים, בדיקות והוצאות "
            "רפואיות מוכרות דרך האזור האישי (https://myshikum.mod.gov.il/reimbursements)."
        ),
        eligibility_criteria=(
            "מותנה בהפניה, מרשם או אישור מוקדם בהתאם לסוג ההוצאה וכללי ההחזר הפומביים של האגף."
        ),
        required_documents=(
            "חשבונית מס / קבלה מקורית הכוללת תאריך, סכום ופירוט השירות או התרופה; "
            "מרשם או המלצת רופא במידת הצורך."
        ),
        official_url="https://shikum.mod.gov.il/payments",
    ),
    PublicRightEntry(
        slug="mental-health-psychotherapy",
        title="טיפולים נפשיים, פסיכותרפיה ותמיכה רגשית",
        category="טיפולים נפשיים",
        summary=(
            "מימון והנגשה של טיפולים נפשיים, פסיכותרפיה, טיפול פרטני, קבוצתי או משפחתי "
            "וסיוע נפשי דרך מערך המטפלים המוכר של אגף השיקום או בהחזר."
        ),
        eligibility_criteria=(
            "פתוח לזכאים בהתאם לכללי הסיוע הנפשי הפומביים של האגף, מסלולי טיפול מוכרים "
            "ותיאום מול הגורם המטפל או עובד/ת השיקום במחוז."
        ),
        required_documents="פנייה באזור האישי או למחוז השיקום, אישור מסגרת טיפול וקבלות במקרה של החזר.",
        official_url="https://shikum.mod.gov.il/medical",
    ),
    PublicRightEntry(
        slug="physiotherapy-hydrotherapy-complementary",
        title="פיזיותרפיה, הידרותרפיה וטיפולים משלימים",
        category="טיפולים רפואיים",
        summary=(
            "זכאות לטיפולי פיזיותרפיה, הידרותרפיה, ריפוי בעיסוק וטיפולי רפואה משלימה "
            "(כגון דיקור או עיסוי רפואי מוכר) בהתאם למסגרות המאושרות."
        ),
        eligibility_criteria=(
            "נקבע לפי כללי הטיפול השיקומי הפומביים, מכסות טיפולים שנתיות ואישור/הפניה מהגורם "
            "הרפואי המוסמך באגף השיקום."
        ),
        required_documents="הפניה רפואית או אישור התחייבות מהאזור האישי; קבלות ואישור נוכחות להחזרים.",
        official_url="https://shikum.mod.gov.il/medical",
    ),
    PublicRightEntry(
        slug="medical-equipment-orthopedics",
        title="ציוד רפואי, אורתופדיה, מדרסים, שמיעה ואופטיקה",
        category="ציוד רפואי",
        summary=(
            "אספקה או השתתפות במימון ציוד רפואי, עזרים אורתופדיים, מדרסים, נעליים אורתופדיות, "
            "מכשירי שמיעה, משקפיים ועזרי אופטיקה. קיים גם מסלול 'החזר מהיר: ציוד רפואי' באזור האישי "
            "(https://myshikum.mod.gov.il/refunds/medical-equipment)."
        ),
        eligibility_criteria=(
            "מותנה בזכאות פומבית לפי סוג הפגיעה המוכרת, תקופות החלפה קבועות ורכישה דרך ספקים "
            "מוסדרים או באישור מוקדם להחזר."
        ),
        required_documents="הפניה/אישור ציוד מהמחוז, הצעת מחיר במידת הצורך וחשבונית מס/קבלה מפורטת.",
        official_url="https://shikum.mod.gov.il/medical",
    ),
    PublicRightEntry(
        slug="dental-treatments",
        title="טיפולי שיניים",
        category="טיפולי שיניים",
        summary=(
            "זכאות לטיפולי שיניים משמרים או שיקומיים דרך מרפאות הסדר או במסלול השתתפות "
            "והחזר בהתאם לכללי אגף השיקום."
        ),
        eligibility_criteria=(
            "נקבע לפי ההכרה הרלוונטית והכללים הפומביים של האגף לטיפולי שיניים ולתעריפי ההשתתפות."
        ),
        required_documents="תוכנית טיפול לאישור מוקדם, הפניה למרפאת הסדר או חשבונית מפורטת להחזר.",
        official_url="https://shikum.mod.gov.il/medical",
    ),
    PublicRightEntry(
        slug="higher-education",
        title="לימודים אקדמיים והשכלה גבוהה",
        category="לימודים",
        summary=(
            "סיוע במימון שכר לימוד לתואר ראשון או מסלולים אקדמיים מוכרים, דמי מחיה בלימודים, "
            "שיעורי עזר, אבחונים וציוד לימודי."
        ),
        eligibility_criteria=(
            "זכאות כללית לשיקום אקדמי נקבעת לפי אחוזי נכות מוכרים (לרוב החל מ-20% לזכאות "
            "מלאה או מסלולים ייעודיים) ובאישור תוכנית שיקום מול עובד/ת השיקום במחוז."
        ),
        required_documents=(
            "אישור קבלה למוסד לימודים מוכר, מערכת שעות, שובר שכר לימוד ואישור תוכנית לימודים."
        ),
        official_url="https://shikum.mod.gov.il/rehabilitation",
    ),
    PublicRightEntry(
        slug="vocational-training",
        title="הכשרה מקצועית והסבה תעסוקתית",
        category="הכשרה מקצועית",
        summary=(
            "מימון קורסי הכשרה מקצועית, תעודות מקצוע, לימודי הנדסאים והסבה תעסוקתית במוסדות "
            "מוכרים, לצד ליווי ואבחון תעסוקתי."
        ),
        eligibility_criteria=(
            "מיועד לזכאי שיקום מקצועי בהתאם לטווח אחוזי הנכות, בחינת התאמה תעסוקתית ואישור "
            "עובד/ת השיקום במחוז לפני תחילת הקורס."
        ),
        required_documents="סילבוס והצעת מחיר ממוסד הלימודים, אישור הכרה בקורס ופנייה לאישור מוקדם.",
        official_url="https://shikum.mod.gov.il/rehabilitation",
    ),
    PublicRightEntry(
        slug="employment-rehabilitation",
        title="שיקום תעסוקתי והקמת עסק עצמאי",
        category="תעסוקה",
        summary=(
            "ליווי תעסוקתי אישי, אבחון כישורים, השמה בעבודה, מענקים/הלוואות והכוונה עסקית "
            "להקמת או פיתוח עסק עצמאי."
        ),
        eligibility_criteria=(
            "זמין לזכאים בהתאם לכללי השיקום התעסוקתי הפומביים, טווח אחוזי נכות ובתיאום עם "
            "עובד/ת השיקום ויועץ תעסוקה במחוז."
        ),
        required_documents="קורות חיים, תוכנית עסקית לבקשות עסק עצמאי, אישורי פתיחת תיק ופנייה באזור האישי.",
        official_url="https://shikum.mod.gov.il/rehabilitation",
    ),
    PublicRightEntry(
        slug="rent-assistance",
        title="סיוע בשכר דירה",
        category="דיור",
        summary=(
            "השתתפות חודשית בשכר דירה לזכאים שאין בבעלותם דירה, בהתאם לטווח אחוזי הנכות, "
            "מצב משפחתי ותנאי הזכאות הפומביים. הגשת הבקשה מתבצעת בטופס GovForms ייעודי "
            "(https://govforms.gov.il/mw/forms/rent@Mod.gov.il)."
        ),
        eligibility_criteria=(
            "נקבע לפי כללי אגף השיקום לסיוע בשכירות (חסרי דירה או מקרים מוגדרים), גובה "
            "הסיוע התקופתי ואישור תקף באזור האישי."
        ),
        required_documents="חוזה שכירות תקף וחתום, הצהרת חסר דירה / אישור זכויות וטופס GovForms להשתתפות בשכר דירה.",
        official_url="https://shikum.mod.gov.il/housing",
    ),
    PublicRightEntry(
        slug="housing-and-rent",
        title="סיוע ברכישת דירה, משכנתא והתאמת דיור",
        category="דיור",
        summary=(
            "מענקים, הלוואות משכנתא מסובסדות, פטורים מאגרות והשתתפות בהתאמת דיור ונגישות "
            "לצרכים פיזיים (טופס התאמת דירה ב-GovForms: https://govforms.gov.il/mw/forms/adjustment@Mod.gov.il)."
        ),
        eligibility_criteria=(
            "נקבע לפי טווח אחוזי נכות מוכרים, מצב מגורים (דירה ראשונה/החלפת דירה/התאמות "
            "נגישות) וכללי הדיור הפומביים של אגף השיקום."
        ),
        required_documents=(
            "הסכם רכישה, נסח טאבו / אישור זכויות, הצעות מחיר להתאמת דיור וטפסי בקשה מתאימים."
        ),
        official_url="https://shikum.mod.gov.il/housing",
    ),
    PublicRightEntry(
        slug="medical-vehicle-mobility",
        title="רכב רפואי, הלוואה עומדת ואחזקת רכב",
        category="רכב וניידות",
        summary=(
            "זכאות לרכב רפואי, הלוואה עומדת לרכישה או החלפת רכב, אבזור מיוחד, ביטוחים "
            "והשתתפות בהוצאות אחזקת רכב רפואי. בקשות לרכב ראשון/החלפה מוגשות דרך GovForms "
            "(medcar@Mod.gov.il / medcarchange@Mod.gov.il)."
        ),
        eligibility_criteria=(
            "נקבע לפי סף אחוזי הנכות, סוגי פגיעות המזכים ברכב רפואי ומועדי ההחלפה המפורסמים "
            "בכללי אגף השיקום."
        ),
        required_documents="רישיון נהיגה תקף, מסמכי רכישה/בעלות, אישורי ביטוח וטופס GovForms לרכב רפואי.",
        official_url="https://shikum.mod.gov.il/transportation",
    ),
    PublicRightEntry(
        slug="travel-reimbursement-treatments",
        title="דמי ניידות, נסיעות וחניה לטיפולים",
        category="נסיעות",
        summary=(
            "דמי ניידות תקופתיים והחזר הוצאות נסיעה בתחבורה ציבורית, מוניות (באישור) או "
            "חניה בעת הגעה לטיפולים רפואיים מוכרים וועדות."
        ),
        eligibility_criteria=(
            "מותנה בהגעה לטיפול מאושר, לזימון רשמי לוועדה או לעמידה בתנאי דמי הניידות "
            "הפומביים ובהתאם לתעריפי ההחזר."
        ),
        required_documents="קבלות נסיעה/מונית/חניה ואישור ביקור בטיפול או הזמנה רשמית לוועדה.",
        official_url="https://shikum.mod.gov.il/transportation",
    ),
    PublicRightEntry(
        slug="living-allowances-general",
        title='תגמולי מחיה כלליים (תט"ר, תג"מ, נצרך — מידע פומבי בלבד)',
        category="תגמולים ומענקים",
        summary=(
            'מידע פומבי כללי על תגמולי מחיה באגף השיקום, לרבות תגמול טיפול רפואי (תט"ר), '
            'תגמול מחוסר פרנסה / פרישה מוקדמת (תג"מ) ותגמול נצרך (טופס GovForms: '
            "https://govforms.gov.il/mw/forms/living@Mod.gov.il)."
        ),
        eligibility_criteria=(
            "הזכאות לכל תגמול מחיה נקבעת באופן פרטני לפי חוק הנכים, אחוזי נכות מוכרים, "
            "כושר השתכרות וסטטוס תעסוקתי/רפואי. לבדיקה אישית יש לפנות לאזור האישי או למחוז."
        ),
        required_documents="טופס בקשה רשמי (GovForms / אזור אישי), תלושי שכר/אישורי הכנסה ואישורים נלווים.",
        official_url="https://shikum.mod.gov.il/payments",
    ),
    PublicRightEntry(
        slug="annual-grants-household-clothing",
        title="מענקים שנתיים (ציוד ביתי, הבראה, ביגוד והוצאות שונות)",
        category="תגמולים ומענקים",
        summary=(
            "מענקים שנתיים ותקופתיים המועברים אוטומטית או לפי בקשה, כגון מענק ציוד ביתי, "
            "דמי הבראה, מענק ביגוד, נעליים, משקפיים ומענקי חימום/קירור."
        ),
        eligibility_criteria=(
            "נקבע לפי טווח אחוזי נכות מוכרים וסוג הזכאות הפומבי. חלק מהמענקים משולמים במועדים "
            "קבועים לאורך השנה וחלקם דורשים הגשת בקשה באזור האישי."
        ),
        required_documents="עדכון פרטי חשבון בנק באזור האישי ובקשה/קבלות רק במענקים שאינם אוטומטיים.",
        official_url="https://shikum.mod.gov.il/payments",
    ),
    PublicRightEntry(
        slug="daycare-kindergarten-reimbursement",
        title="החזר מעון, צהרון, קייטנה ופנימייה לילדים",
        category="משפחה וליווי",
        summary=(
            "השתתפות והחזר הוצאות עבור מעון יום, צהרון, קייטנה או פנימייה (מופיע תחת "
            "'תגמולים והטבות' -> 'החזר מעון/צהרון/קייטנה/פנימייה' באזור האישי)."
        ),
        eligibility_criteria=(
            "נקבע לפי כללי הזכאות למשפחה וילדים באגף השיקום. דרישת קדם חשובה: הילד/ה "
            "חייבים להיות רשומים תחילה בפרופיל האישי (באמצעות 'עדכון פרטים אישיים' -> 'הוספת ילד או ילדה' "
            "בכתובת https://myshikum.mod.gov.il/requests/update-personal-details/8/18) כדי למנוע דחיית הבקשה."
        ),
        required_documents="רישום הילד/ה בפרטים האישיים באזור האישי + קבלות תשלום ממוסד המעון/צהרון/קייטנה.",
        official_url="https://shikum.mod.gov.il/family",
    ),
    PublicRightEntry(
        slug="family-parents-children-support",
        title="סיוע וליווי לבני משפחה, הורים וילדים",
        category="משפחה וליווי",
        summary=(
            "תוכניות ליווי רגשי, קבוצות תמיכה, הדרכת הורים, סיוע לבני/בנות זוג וילדים "
            "והשתתפות בפעילויות רווחה וחונכות למשפחה."
        ),
        eligibility_criteria=(
            "פתוח לבני משפחה של זכאים בהתאם למסלולי התמיכה המשפחתית הפומביים ותיאום מול "
            "עובד/ת השיקום או מרכזי התמיכה המחוזיים."
        ),
        required_documents="פנייה באזור האישי או תיאום מול עובד/ת השיקום במחוז ואישור השתתפות במידת הצורך.",
        official_url="https://shikum.mod.gov.il/family",
    ),
    PublicRightEntry(
        slug="rehabilitation-clubs-sports",
        title="קבוצות טיפוליות, מועדוני שיקום, בית הלוחם וספורט בקהילה",
        category="רווחה וקהילה",
        summary=(
            "השתתפות בקבוצות טיפוליות, פעילויות ספורט שיקומי, מועדונים חברתיים, מסגרות בית הלוחם "
            "וסדנאות שיקום בקהילה לשמירה על בריאות, כושר ומעורבות חברתית."
        ),
        eligibility_criteria=(
            "זמין לזכאים בהתאם לכללי החברות, השתתפות האגף בדמי פעילות ותוכניות הרווחה הפומביות."
        ),
        required_documents="תעודת זכאי / אישור זכאות מהאזור האישי וטופס הרשמה למסגרת הרלוונטית.",
        official_url="https://shikum.mod.gov.il/groups",
    ),
    PublicRightEntry(
        slug="nursing-daily-assistance",
        title="סיוע בעזרת הזולת וליווי יומיומי (מידע פומבי כללי)",
        category="רווחה וקהילה",
        summary=(
            "סיוע בליווי יומיומי, עזרת הזולת והעסקת מלווה לתפקוד עצמאי בבית ובקהילה "
            "(טפסי GovForms ייעודיים: nursing@Mod.gov.il / nursingpay@Mod.gov.il)."
        ),
        eligibility_criteria=(
            "נקבע בהתאם לטווח אחוזי הנכות, רמת התפקוד הנדרשת ואישור הגורמים המקצועיים במחוז "
            "השיקום. מידע פרטני מתעדכן באזור האישי."
        ),
        required_documents="טופס GovForms למלווה/העסקה עצמאית או פנייה לעובד/ת השיקום ואישורי העסקה.",
        official_url="https://shikum.mod.gov.il/rights",
    ),
)


def default_db_path() -> Path:
    custom = os.environ.get("SHIKUM_RIGHTS_DB", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (Path.cwd() / "data" / "public_rights.db").resolve()


_HEB_PREFIXES = "בהוכלמש"


# Question words that match almost every page; dropped unless the query has nothing else.
_STOPWORDS = {
    # Hebrew
    "איך", "מה", "מתי", "למה", "האם", "מי", "איפה", "כמה", "יש", "אין", "לי", "לך", "לו", "לה",
    "לנו", "אני", "אתה", "את", "הוא", "היא", "של", "על", "עם", "אל", "גם", "רק", "כל", "זה", "זאת",
    "מגיע", "מגיעה", "מגיעים", "אפשר", "רוצה", "צריך", "צריכה", "מקבלים", "לקבל", "מקבל", "עזרה",
    "קיבלתי", "שלי", "או", "אם", "כי", "לא", "כן", "הרבה", "משהו", "בבקשה",
    # English
    "the", "a", "an", "i", "my", "me", "is", "are", "can", "what", "how", "do", "does", "get",
    "for", "to", "of", "and", "or", "in", "on", "with", "help", "lost", "need", "want", "please",
}


def _query_tokens(query: str) -> list[str]:
    clean_q = re.sub(r"[^\w\u0590-\u05FF\s]", " ", query).strip()
    tokens = [t for t in clean_q.split() if len(t) >= 2]
    content = [t for t in tokens if t.lower() not in _STOPWORDS]
    return content or tokens


def _fts_expression(tokens: list[str]) -> str:
    """OR of prefix terms, adding the form without a Hebrew one-letter prefix (להבראה -> הבראה)."""
    terms: list[str] = []
    for t in tokens:
        terms.append(f'"{t}"*')
        if len(t) >= 4 and t[0] in _HEB_PREFIXES:
            terms.append(f'"{t[1:]}"*')
    return " OR ".join(dict.fromkeys(terms))


class RightsKnowledgeBase:
    """Local SQLite FTS5 store for public Shikum eligibility information."""

    def __init__(
        self, db_path: Path | None = None, corpus_path: Path | None = None, embedder: Any = None
    ) -> None:
        self.db_path = db_path or default_db_path()
        self.corpus_path = corpus_path or DEFAULT_CORPUS_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._vector_index: Any = None
        self._embedder_override: Any = embedder
        self._build_thread: threading.Thread | None = None
        self._build_lock = threading.Lock()
        self._build_error = ""
        self._init_db()
        self._init_site_index()

    # ---------------- full-site corpus ----------------

    def _corpus_signature(self) -> str:
        if not self.corpus_path.exists():
            return ""
        h = hashlib.sha256()
        h.update(self.corpus_path.read_bytes())
        return h.hexdigest()

    def _init_site_index(self) -> None:
        with self._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS kb_meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS site_pages (
                    id INTEGER PRIMARY KEY,
                    url TEXT UNIQUE NOT NULL,
                    path TEXT NOT NULL,
                    section TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    lastmod TEXT NOT NULL,
                    crawled_at TEXT NOT NULL,
                    links_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS site_sections (
                    id INTEGER PRIMARY KEY,
                    page_id INTEGER NOT NULL,
                    ord INTEGER NOT NULL,
                    heading TEXT NOT NULL,
                    text TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS site_fts USING fts5(
                    title, heading, text, category,
                    section_id UNINDEXED,
                    tokenize='unicode61'
                )
                """
            )
            sig = self._corpus_signature()
            row = conn.execute("SELECT value FROM kb_meta WHERE key='corpus_signature'").fetchone()
            if row is not None and row[0] == sig:
                return
            pages = load_corpus(self.corpus_path) if sig else []
            self._load_site_pages(conn, pages)
            conn.execute(
                "INSERT INTO kb_meta(key, value) VALUES('corpus_signature', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (sig,),
            )

    @staticmethod
    def _load_site_pages(conn: sqlite3.Connection, pages: list[SitePage]) -> None:
        conn.execute("DELETE FROM site_fts")
        conn.execute("DELETE FROM site_sections")
        conn.execute("DELETE FROM site_pages")
        seen: set[str] = set()
        for p in pages:
            if p.url in seen:
                continue
            seen.add(p.url)
            cur = conn.execute(
                """
                INSERT INTO site_pages(url, path, section, category, title, description, lastmod, crawled_at, links_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p.url, p.path, p.section, p.category, p.title, p.description,
                    p.lastmod, p.crawled_at, json.dumps(p.links, ensure_ascii=False),
                ),
            )
            page_id = cur.lastrowid
            for i, sec in enumerate(p.sections):
                scur = conn.execute(
                    "INSERT INTO site_sections(page_id, ord, heading, text) VALUES (?, ?, ?, ?)",
                    (page_id, i, sec.heading, sec.text),
                )
                conn.execute(
                    "INSERT INTO site_fts(title, heading, text, category, section_id) VALUES (?, ?, ?, ?, ?)",
                    (p.title, sec.heading, sec.text, p.category, scur.lastrowid),
                )

    def site_stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            pages = conn.execute("SELECT COUNT(*) FROM site_pages").fetchone()[0]
            sections = conn.execute("SELECT COUNT(*) FROM site_sections").fetchone()[0]
            crawled = conn.execute("SELECT MAX(crawled_at) FROM site_pages").fetchone()[0]
            by_cat = {
                str(r[0]): int(r[1])
                for r in conn.execute(
                    "SELECT category, COUNT(*) FROM site_pages GROUP BY category ORDER BY category"
                ).fetchall()
            }
        return {"pages": pages, "sections": sections, "crawled_at": crawled, "pages_by_category": by_cat}

    # ---------------- retrieval (keyword + optional embeddings) ----------------

    def _keyword_hits(self, query: str, category: str | None, n: int) -> list[tuple[int, str]]:
        """(section_id, snippet) ranked by weighted bm25."""
        tokens = _query_tokens(query)
        if not tokens:
            return []
        sql = """
            SELECT s.id AS sid,
                   snippet(site_fts, 2, '«', '»', ' … ', 40) AS snippet,
                   bm25(site_fts, 6.0, 4.0, 1.0, 1.0)
                     -- bm25 is negative: scaling toward 0 ranks news/groups/hotels lower
                     * CASE WHEN p.section IN ('updates', 'groups', 'hotels') THEN 0.6 ELSE 1.0 END
                     -- numeric root pages (/1433) repeat the /rights guides: prefer the guide
                     * CASE WHEN p.section GLOB '[0-9]*' THEN 0.9 ELSE 1.0 END AS rank
            FROM site_fts
            JOIN site_sections s ON s.id = site_fts.section_id
            JOIN site_pages p ON p.id = s.page_id
            WHERE site_fts MATCH ?
        """
        params: list[Any] = [_fts_expression(tokens)]
        if category:
            sql += " AND (p.category LIKE ? OR p.section = ?)"
            params += [f"%{category}%", category]
        sql += " ORDER BY rank LIMIT ?"
        params.append(n)
        with self._connect() as conn:
            return [(int(r["sid"]), r["snippet"]) for r in conn.execute(sql, params).fetchall()]

    def _vectors(self) -> Any:
        if self._vector_index is None:
            from shikum_mcp.rag import VectorIndex

            self._vector_index = VectorIndex(self._connect, self._corpus_signature())
        return self._vector_index

    def _embedder(self) -> Any:
        """Loads the model (downloads it on first use): call only off the request path or when ready."""
        if self._embedder_override is not None:
            return self._embedder_override
        from shikum_mcp.rag import default_embedder

        return default_embedder()

    def _model_name(self) -> str | None:
        if self._embedder_override is not None:
            return str(self._embedder_override.name)
        from shikum_mcp.rag import semantic_model_name

        return semantic_model_name()

    def semantic_status(self) -> str:
        """ready | building | not_built | failed | unavailable (rag extra missing or disabled)."""
        if self._build_thread is not None and self._build_thread.is_alive():
            return "building"
        if self._build_error:
            return "failed"
        name = self._model_name()
        if name is None:
            return "unavailable"
        try:
            return "ready" if self._vectors().is_built(name) else "not_built"
        except Exception:
            return "unavailable"

    def build_vectors(self, log: Any = None, force: bool = False) -> int:
        name = self._model_name()
        if name is None:
            return 0
        vi = self._vectors()
        with self._build_lock:
            if not force and vi.is_built(name):
                return 0
            emb = self._embedder()
            if emb is None:
                raise RuntimeError("embedding model could not be loaded")
            return vi.build(emb, log=log)

    def start_background_build(self) -> str:
        """Embed the corpus in a background thread so tool calls never block on it."""
        status = self.semantic_status()
        if status != "not_built":
            return status

        def run() -> None:
            try:
                self.build_vectors()
            except Exception as exc:  # model download blocked, out of disk, ...
                self._build_error = f"{type(exc).__name__}: {exc}"

        self._build_thread = threading.Thread(target=run, name="shikum-embed", daemon=True)
        self._build_thread.start()
        return "building"

    def _semantic_hits(self, query: str, n: int) -> list[tuple[int, str]]:
        if self.semantic_status() != "ready":
            return []
        try:
            emb = self._embedder()
            return [(sid, passage) for sid, _score, passage in self._vectors().search(emb, query, n)]
        except Exception:
            return []

    def search_site(
        self, query: str, category: str | None = None, limit: int = 8, mode: str = "hybrid"
    ) -> list[dict[str, Any]]:
        """Search the crawled site per section; returns text + official URL.

        mode: "hybrid" (keyword + meaning, fused), "keyword", or "semantic".
        Falls back to keyword when embeddings are not available.
        """
        from shikum_mcp.rag import rrf_merge

        pool = limit * 6
        kw = self._keyword_hits(query, category, pool) if mode != "semantic" else []
        sem = self._semantic_hits(query, pool) if mode != "keyword" else []
        snippets: dict[int, str] = {}
        for sid, snip in kw:
            snippets.setdefault(sid, snip)
        matched_by: dict[int, set[str]] = {}
        for sid, _ in kw:
            matched_by.setdefault(sid, set()).add("keyword")
        for sid, _ in sem:
            matched_by.setdefault(sid, set()).add("meaning")
        ranked = [sid for sid, _ in rrf_merge([[s for s, _ in kw], [s for s, _ in sem]])]
        if not ranked:
            return []

        marks = ",".join("?" * len(ranked))
        with self._connect() as conn:
            rows = {
                int(r["sid"]): r
                for r in conn.execute(
                    f"""
                    SELECT s.id AS sid, s.heading, s.text, p.title, p.url, p.category, p.section,
                           p.lastmod, p.crawled_at
                    FROM site_sections s JOIN site_pages p ON p.id = s.page_id
                    WHERE s.id IN ({marks})
                    """,
                    ranked,
                ).fetchall()
            }
        if sem:
            # Re-apply the soft penalties to the fused list (keyword ranking already has them)
            def weight(sid: int) -> float:
                sec = rows[sid]["section"] if sid in rows else ""
                return 0.6 if sec in ("updates", "groups", "hotels") else 1.0

            pos = {sid: i for i, sid in enumerate(ranked)}
            ranked.sort(key=lambda sid: pos[sid] / weight(sid))

        out: list[dict[str, Any]] = []
        per_page: dict[str, int] = {}
        seen_text: set[str] = set()
        for sid in ranked:
            r = rows.get(sid)
            if r is None:
                continue
            if category and category not in r["category"] and r["section"] != category:
                continue
            # The site repeats identical sections across pages: show each paragraph once
            key = re.sub(r"\s+", " ", r["text"])[:400]
            if key in seen_text:
                continue
            seen_text.add(key)
            # At most 2 sections per page so one long page does not crowd out the rest
            if per_page.get(r["url"], 0) >= 2:
                continue
            per_page[r["url"]] = per_page.get(r["url"], 0) + 1
            text = r["text"]
            out.append(
                {
                    "page_title": r["title"],
                    "section": r["heading"],
                    "snippet": snippets.get(sid) or text[:240],
                    "text": text if len(text) <= 1500 else text[:1500] + " …",
                    "official_url": r["url"],
                    "category": r["category"],
                    "page_updated": r["lastmod"],
                    "crawled_at": r["crawled_at"],
                    "matched_by": sorted(matched_by.get(sid, set())),
                }
            )
            if len(out) >= limit:
                break
        return out

    def retrieve(self, question: str, k: int = 6, category: str | None = None) -> dict[str, Any]:
        """RAG-ready answer context: numbered passages to cite as [n], plus their sources."""
        from shikum_mcp.rag import format_context

        status = self.semantic_status()
        if status == "not_built":
            status = self.start_background_build()
        out_status = status
        if status == "failed":
            out_status = f"failed: {self._build_error}"
        hits = self.search_site(question, category=category, limit=k)
        return {
            "question": question,
            "retrieval": "hybrid" if status == "ready" else "keyword",
            "semantic_index": out_status,
            "context": format_context(hits),
            "sources": [
                {
                    "n": i,
                    "title": h["page_title"],
                    "section": h["section"],
                    "url": h["official_url"],
                    "page_updated": h["page_updated"],
                }
                for i, h in enumerate(hits, 1)
            ],
            "hits": hits,
        }

    def get_page(self, ref: str) -> dict[str, Any] | None:
        """Full page by URL, path, or (partial) title."""
        ref = ref.strip()
        with self._connect() as conn:
            row = None
            if ref.startswith("http"):
                row = conn.execute("SELECT * FROM site_pages WHERE url = ?", (ref,)).fetchone()
            if row is None and ref.startswith("/"):
                row = conn.execute("SELECT * FROM site_pages WHERE path = ?", (ref.rstrip("/") or "/",)).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM site_pages WHERE title = ? OR title LIKE ? ORDER BY length(title) LIMIT 1",
                    (ref, f"%{ref}%"),
                ).fetchone()
            if row is None:
                return None
            sections = conn.execute(
                "SELECT heading, text FROM site_sections WHERE page_id = ? ORDER BY ord", (row["id"],)
            ).fetchall()
        return {
            "title": row["title"],
            "official_url": row["url"],
            "category": row["category"],
            "description": row["description"],
            "page_updated": row["lastmod"],
            "crawled_at": row["crawled_at"],
            "sections": [{"heading": s["heading"], "text": s["text"]} for s in sections],
            "external_links": json.loads(row["links_json"]),
        }

    def list_pages(self, category: str | None = None, limit: int = 200) -> list[dict[str, str]]:
        sql = "SELECT title, url, category, description FROM site_pages"
        params: list[Any] = []
        if category:
            sql += " WHERE category LIKE ? OR section = ? OR path LIKE ?"
            params += [f"%{category}%", category, f"/{category}%"]
        sql += " ORDER BY path LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rights (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    eligibility_criteria TEXT NOT NULL,
                    required_documents TEXT NOT NULL,
                    official_url TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS rights_fts USING fts5(
                    title,
                    category,
                    summary,
                    eligibility_criteria,
                    required_documents,
                    content='rights',
                    content_rowid='id',
                    tokenize='unicode61'
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rights_ai AFTER INSERT ON rights BEGIN
                    INSERT INTO rights_fts(rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES (new.id, new.title, new.category, new.summary, new.eligibility_criteria, new.required_documents);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rights_ad AFTER DELETE ON rights BEGIN
                    INSERT INTO rights_fts(rights_fts, rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES ('delete', old.id, old.title, old.category, old.summary, old.eligibility_criteria, old.required_documents);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rights_au AFTER UPDATE ON rights BEGIN
                    INSERT INTO rights_fts(rights_fts, rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES ('delete', old.id, old.title, old.category, old.summary, old.eligibility_criteria, old.required_documents);
                    INSERT INTO rights_fts(rowid, title, category, summary, eligibility_criteria, required_documents)
                    VALUES (new.id, new.title, new.category, new.summary, new.eligibility_criteria, new.required_documents);
                END;
                """
            )

            # Idempotent upgrade: seed missing slugs AND upgrade old placeholder /benefits/ URLs
            # without ever deleting or overwriting custom user-synced slugs.
            existing = {
                row[0]: row[1]
                for row in conn.execute("SELECT slug, official_url FROM rights").fetchall()
            }
            to_upsert = [
                e
                for e in SEED_PUBLIC_RIGHTS
                if e.slug not in existing or "/benefits/" in existing[e.slug] or "/services/" in existing[e.slug]
            ]
            if to_upsert:
                self.upsert_entries(to_upsert, conn=conn)

    def upsert_entries(
        self,
        entries: tuple[PublicRightEntry, ...] | list[PublicRightEntry],
        conn: sqlite3.Connection | None = None,
    ) -> int:
        own = conn is None
        c = conn or self._connect()
        try:
            for e in entries:
                c.execute(
                    """
                    INSERT INTO rights (slug, title, category, summary, eligibility_criteria, required_documents, official_url)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        title=excluded.title,
                        category=excluded.category,
                        summary=excluded.summary,
                        eligibility_criteria=excluded.eligibility_criteria,
                        required_documents=excluded.required_documents,
                        official_url=excluded.official_url
                    """,
                    (
                        e.slug,
                        e.title,
                        e.category,
                        e.summary,
                        e.eligibility_criteria,
                        e.required_documents,
                        e.official_url,
                    ),
                )
            if own:
                c.commit()
            return len(entries)
        finally:
            if own:
                c.close()

    def list_categories(self) -> list[str]:
        """Return sorted distinct public rights categories currently stored in the DB."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT category FROM rights ORDER BY category ASC"
            ).fetchall()
            return [str(r[0]) for r in rows]

    def category_counts(self) -> dict[str, int]:
        """Return a mapping of category name to number of public rights entries."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT category, COUNT(*) AS cnt FROM rights GROUP BY category ORDER BY category ASC"
            ).fetchall()
            return {str(r["category"]): int(r["cnt"]) for r in rows}

    def search(
        self, query: str, category: str | None = None, limit: int = 8
    ) -> list[dict[str, Any]]:
        """Search the local public rights SQLite FTS5 database."""
        clean_q = re.sub(r"[^\w\u0590-\u05FF\s]", " ", query).strip()
        tokens = [t for t in clean_q.split() if len(t) >= 2]

        with self._connect() as conn:
            rows: list[sqlite3.Row] = []
            if tokens:
                fts_expr = " OR ".join(f'"{t}"*' for t in tokens)
                sql = """
                    SELECT r.slug, r.title, r.category, r.summary,
                           r.eligibility_criteria, r.required_documents, r.official_url
                    FROM rights_fts f
                    JOIN rights r ON r.id = f.rowid
                    WHERE rights_fts MATCH ?
                """
                params: list[Any] = [fts_expr]
                if category:
                    sql += " AND r.category LIKE ?"
                    params.append(f"%{category}%")
                sql += " ORDER BY bm25(rights_fts) LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()

            # Fallback substring search for Hebrew inflections / prefixes (e.g. להבראה -> הבראה)
            if not rows:
                like_clauses: list[str] = []
                params = []
                search_terms = tokens or ([clean_q] if clean_q else [])
                for term in search_terms:
                    # Strip common Hebrew single-letter prefixes (ב/ה/ו/כ/ל/מ/ש) for recall
                    stem = term[1:] if len(term) >= 4 and term[0] in "בהוכלמש" else term
                    like_clauses.append(
                        "(title LIKE ? OR category LIKE ? OR summary LIKE ? OR eligibility_criteria LIKE ? OR required_documents LIKE ?)"
                    )
                    pat = f"%{stem}%"
                    params.extend([pat, pat, pat, pat, pat])

                sql = """
                    SELECT slug, title, category, summary,
                           eligibility_criteria, required_documents, official_url
                    FROM rights
                """
                where_parts: list[str] = []
                if like_clauses:
                    where_parts.append("(" + " OR ".join(like_clauses) + ")")
                if category:
                    where_parts.append("category LIKE ?")
                    params.append(f"%{category}%")
                if where_parts:
                    sql += " WHERE " + " AND ".join(where_parts)
                sql += " LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()

            return [dict(r) for r in rows]


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self.title = ""
        self._in_title = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip = True
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip = False
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._in_title:
            self.title += text
        else:
            self.parts.append(text)


def sync_public_urls(urls: list[str], db_path: Path | None = None) -> int:
    """Fetch public shikum.mod.gov.il pages and index them into the local FTS5 database."""
    kb = RightsKnowledgeBase(db_path=db_path)
    entries: list[PublicRightEntry] = []
    for url in urls:
        if not url.startswith("https://shikum.mod.gov.il/"):
            raise ValueError(f"Only public shikum.mod.gov.il URLs are allowed: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "shikum-mcp-public-indexer/0.1"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        parser = _TextExtractor()
        parser.feed(html)
        slug = re.sub(r"[^a-zA-Z0-9\-]+", "-", url.replace("https://shikum.mod.gov.il/", "")).strip("-") or "home"
        body_text = " ".join(parser.parts)[:4000]
        entries.append(
            PublicRightEntry(
                slug=slug,
                title=parser.title or slug,
                category="מידע פומבי",
                summary=body_text[:600],
                eligibility_criteria=body_text[600:2000] or body_text[:600],
                required_documents="ראה פירוט מלא בעמוד הרשמי של אגף השיקום.",
                official_url=url,
            )
        )
    return kb.upsert_entries(entries)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="shikum-mcp-sync-rights",
        description="Initialize or sync the local SQLite FTS5 public rights database.",
    )
    parser.add_argument("--db", help="Path to SQLite database file.")
    parser.add_argument("--url", action="append", default=[], help="Public shikum.mod.gov.il URL to fetch & index.")
    parser.add_argument("--query", help="Run a test search query against the local DB.")
    parser.add_argument(
        "--list-categories",
        action="store_true",
        help="List all available public rights categories and entry counts.",
    )
    args = parser.parse_args(argv)

    db_path = Path(args.db).expanduser().resolve() if args.db else default_db_path()
    kb = RightsKnowledgeBase(db_path=db_path)
    if args.url:
        count = sync_public_urls(args.url, db_path=db_path)
        print(f"Indexed {count} public page(s) into {db_path}")
    if args.list_categories:
        print(json.dumps(kb.category_counts(), ensure_ascii=False, indent=2))
    if args.query:
        results = kb.search(args.query)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    elif not args.url and not args.list_categories:
        print(f"Local public rights DB ready at {db_path} ({len(kb.list_categories())} categories)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
