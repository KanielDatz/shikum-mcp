"""Verified live route map, universalRequest taxonomy, and GovForms catalog.

Sourced from read-only structural recon of shikum.mod.gov.il & myshikum.mod.gov.il
(React + Material-UI, Azure AD B2C login on login.myshikum.mod.gov.il).
Contains ZERO personal or medical data.
"""

from __future__ import annotations

from typing import Any

PUBLIC_SITE_URL = "https://shikum.mod.gov.il"
PERSONAL_AREA_URL = "https://myshikum.mod.gov.il/"
LOGIN_HOST = "login.myshikum.mod.gov.il"
ALLOWED_PORTAL_HOSTS: tuple[str, ...] = (
    "myshikum.mod.gov.il",
    "shikum.mod.gov.il",
    "login.myshikum.mod.gov.il",
)

TECH_STACK: dict[str, Any] = {
    "personal_area_framework": "React + Material-UI (MUI)",
    "public_site_framework": "Next.js (SSR)",
    "uses_iframes": False,
    "uses_shadow_dom": False,
    "auth_provider": "Azure AD B2C (b2c_1a_pa_signin, OAuth2 Auth Code + PKCE)",
    "login_host": LOGIN_HOST,
    "request_note_max_length": 500,
    "mui_caveats": [
        "Accordion headers reuse duplicate id='panel1a-header' across items — always select by visible text, never by id.",
        "Update-personal-details (/requests/update-personal-details/8/18) is a single page with 3 collapsible sections and enforces a no-op validation guard if nothing changed.",
    ],
}

PUBLIC_RIGHTS_URLS: dict[str, str] = {
    "home": "https://shikum.mod.gov.il/",
    "all_operations_sitemap": "https://shikum.mod.gov.il/operations",
    "rights_overview": "https://shikum.mod.gov.il/rights",
    "recognition_and_medical_boards": "https://shikum.mod.gov.il/recognition",
    "medical_and_mental_treatment": "https://shikum.mod.gov.il/medical",
    "payments_and_financial_aid": "https://shikum.mod.gov.il/payments",
    "housing": "https://shikum.mod.gov.il/housing",
    "employment_and_studies": "https://shikum.mod.gov.il/rehabilitation",
    "transportation_and_vehicle": "https://shikum.mod.gov.il/transportation",
    "family_and_children": "https://shikum.mod.gov.il/family",
    "swords_of_iron_injured_info": "https://shikum.mod.gov.il/about/harvot-barzel",
    "therapeutic_groups": "https://shikum.mod.gov.il/groups",
}

# Verified in-app React routes on https://myshikum.mod.gov.il
PERSONAL_AREA_ROUTES: dict[str, dict[str, str]] = {
    "payments_and_benefits": {
        "פירוט התשלומים שלך": "https://myshikum.mod.gov.il/payments&deductions",
        "בקשה להחזר הוצאות": "https://myshikum.mod.gov.il/reimbursements",
        "צפייה בתלושי התגמולים": "https://myshikum.mod.gov.il/paychecks",
        "צפייה בטפסי 106": "https://myshikum.mod.gov.il/paychecks/1",
    },
    "quick_reimbursement_wizards": {
        "החזר מהיר: ציוד רפואי (העלאת חשבונית OCR)": "https://myshikum.mod.gov.il/refunds/medical-equipment",
    },
    "medical_referrals": {
        "בקשת התחייבות חדשה": "https://myshikum.mod.gov.il/self-service-referrals",
        "איתור ספקי שירות": "https://myshikum.mod.gov.il/suppliers",
        "צפייה בכל ההתחייבויות שלך": "https://myshikum.mod.gov.il/medical-referrals",
        "חיפוש רופאים": "https://myshikum.mod.gov.il/suppliers/medical",
        "חיפוש מטפלים לטיפול נפשי": "https://myshikum.mod.gov.il/suppliers/therapy",
        "חיפוש טיפול פרא רפואי": "https://myshikum.mod.gov.il/suppliers/paramedical",
        "חיפוש ציוד רפואי": "https://myshikum.mod.gov.il/suppliers/medicalEquipment",
    },
    "inquiries_and_status": {
        "פנייה לאגף השיקום (בורר נושאים)": "https://myshikum.mod.gov.il/universalRequest",
        "פנייה לאגף השיקום (תצוגה מורחבת)": "https://myshikum.mod.gov.il/universalRequest/3",
        "מצב הטיפול בפניות שלך": "https://myshikum.mod.gov.il/applies",
        "הצוות האישי שלך": "https://myshikum.mod.gov.il/personal-team",
        "מצב הטיפול בבקשה להכרה": "https://myshikum.mod.gov.il/recognitionStatus",
        "פנייה לקצין התגמולים": "https://myshikum.mod.gov.il/universalRequest/1/10",
        "פנייה בנושא ועדה רפואית": "https://myshikum.mod.gov.il/universalRequest/2/1",
    },
    "personal_details": {
        "צפייה בפרטים האישיים": "https://myshikum.mod.gov.il/personal-details",
        "תעודת נכה דיגיטלית": "https://myshikum.mod.gov.il/disabled-veteran",
        "עדכון פרטים אישיים / כתובת / משפחה / הוספת ילד": "https://myshikum.mod.gov.il/requests/update-personal-details/8/18",
        "עדכון פרטי חשבון בנק": "https://myshikum.mod.gov.il/requests/update-bank-details/8/19",
    },
    "treatment_and_meds": {
        "הזכאות שלך והזמנות (הבראה)": "https://myshikum.mod.gov.il/treatment",
        "הזמנת תרופות קבועות": "https://myshikum.mod.gov.il/medicine",
        "בקשת מרשם חדש": "https://myshikum.mod.gov.il/universalRequest/1/6/94",
        "היסטוריית תרופות / דוח ניפוק": "https://myshikum.mod.gov.il/medicine/MedicationHistory",
    },
    "rights_and_docs": {
        "מצפן הזכויות": "https://myshikum.mod.gov.il/compass-rights",
        "הורדת אישורים": "https://myshikum.mod.gov.il/disability-confirmations",
        "זכאות לציוד ארוך טווח": "https://myshikum.mod.gov.il/longterm-equipment",
    },
}

# External forms outside the myshikum React app — MUST be handled as external links,
# NOT filled with the React portal selector strategy.
EXTERNAL_ACTION_ROUTES: dict[str, str] = {
    "בקשה לרכב רפואי ראשון": "https://govforms.gov.il/mw/forms/medcar@Mod.gov.il",
    "החלפת רכב רפואי": "https://govforms.gov.il/mw/forms/medcarchange@Mod.gov.il",
    "בקשה לתגמול מחייה": "https://govforms.gov.il/mw/forms/living@Mod.gov.il",
    "מלווה לסיוע בתפקוד היומיומי": "https://govforms.gov.il/mw/forms/nursing@Mod.gov.il",
    "העסקה עצמאית של מלווה": "https://govforms.gov.il/mw/forms/nursingpay@Mod.gov.il",
    "בקשה להתאמת דירה": "https://govforms.gov.il/mw/forms/adjustment@Mod.gov.il",
    "בקשה להשתתפות בשכר דירה": "https://govforms.gov.il/mw/forms/rent@Mod.gov.il",
    "שינוי מועד הוועדה": "https://govforms.gov.il/mw/forms/datechange@Mod.gov.il",
    "בקשת דיון ללא נוכחות": "https://govforms.gov.il/mw/forms/AbsenceCommittee@Mod.gov.il",
    "בקשת ועדה בשל החמרת מצב": "https://govforms.gov.il/mw/forms/medcommittee@Mod.gov.il",
    "בקשת ועדה לנכות מוסבת (תקנה 9)": "https://govforms.gov.il/mw/forms/musevet@Mod.gov.il",
    "ערעור לוועדה רפואית עליונה": "https://govforms.gov.il/mw/forms/appeal@Mod.gov.il",
    'בקשה להנפקת תעודת נכה צה"ל': "https://govforms.gov.il/mw/forms/shikumid@Mod.gov.il",
    "זימון תור למחוז": "https://myvisit.com/#!/home/signin/",
    "טופס דיגיטלי להכרה בנכות": "https://recognition.mod.gov.il/",
}

REIMBURSEMENT_ENTRY_CATEGORIES: tuple[str, ...] = (
    "תרופות, ציוד ואביזרי עזר וטיפול רפואי",
    "טיפול נפשי עבורך ועבור המשפחה",
    "רכב ונסיעות",
    "לימודים",
)

REIMBURSEMENT_MEDICAL_SUBCATEGORIES: tuple[str, ...] = (
    "ציוד ואביזרי עזר",
    "החזר מהיר: ציוד רפואי",
    "טיפול רפואי (מכונים, מרפאות, מעבדות)",
    "תרופה ברכישה עצמית",
    "קנאביס רפואי",
)

# Full 13-topic / ~110-subtopic taxonomy from /universalRequest/3
UNIVERSAL_REQUEST_TAXONOMY: dict[str, tuple[str, ...]] = {
    "טיפול רפואי ובדיקות": (
        "הפניות לטיפול רפואי",
        "החזר כספי על טיפול רפואי",
        "טיפולי שיניים",
        "הבראה וחמי מרפא",
        "ליווי סיעודי",
        "נסיעה באמבולנס או מונית",
        "החזר נסיעות לטיפול רפואי",
    ),
    "טיפול נפשי": (
        "בקשת שיחה עם העובדת הסוציאלית",
        "התאמת טיפול נפשי (פסיכותרפיה)",
        "טיפול פסיכיאטרי",
        'החזר הוצאות טיפול נפשי לנכי צה"ל',
        "החזר הוצאות לטיפול נפשי (לפצועי 'חרבות ברזל')",
        "החזר הוצאות טיפול נפשי למשפחה",
        "כלבי שירות",
        "בית מאזן ובית בטוח",
    ),
    "ציוד רפואי": (
        "החזר כספי על ציוד רפואי",
        "ציוד אורטופדי",
        "נעליים ומדרסים",
        "מכשירי שמיעה וסוללות",
        "ציוד מתכלה",
        "משקפיים ועדשות",
        "כיסא גלגלים ואביזרים",
        "ציוד סוכרת",
        "מיטות ומזרנים",
        "ציוד נשימתי",
        "סיוע אחר בנושא ציוד רפואי",
    ),
    "החזר הוצאות": (
        "החזר קנאביס רפואי",
        "החזר הוצאות לטיפול נפשי (לפצועי 'חרבות ברזל')",
        "החזר הוצאות טיפול נפשי למשפחה",
        'החזר הוצאות טיפול נפשי לנכי צה"ל',
        "החזר כספי על טיפול רפואי",
        "החזר כספי על ציוד רפואי",
        "החזר הוצאות רפואה משלימה (טיפול אלטרנטיבי)",
        "החזר נסיעות לטיפול רפואי",
        "החזר נסיעות לטיפול פסיכולוגי ולצרכי שיקום",
        "החזר נסיעות ללימודים",
        "החזר תרופות ברכישה עצמית",
        "החזר הוצאות לימודים",
    ),
    "רכב": (
        "רכב רפואי ראשון",
        "החלפת רכב רפואי",
        "ביטוח רכב",
        "התאמת רכב ואביזרי נהיגה",
        "רכב שיקומי",
        "רכב מדינה",
        "שיעורי נהיגה",
        "נהג/נהגת מלווה",
        "סיוע אחר בנושא רכב",
    ),
    "תגמולים והטבות": (
        'תגמול ימי מחלה (תט"ר)',
        'תשלומי מחייה מיוחדים (תג"מ/נצרך ועוד)',
        "החזר מעון/צהרון/קייטנה/פנימייה",
        "חרבות ברזל - הצהרה לקבלת תשלום דמי מחלה",
        "כיסוי חובות",
        "תלוש תגמולים",
        "הוצאות אשפוז - חרבות ברזל",
        "הלנה לבני משפחה - חרבות ברזל",
        "טופס 106",
        "תגמולים והטבות אחרות",
    ),
    "שיקום ותעסוקה": (
        "בקשת שיחה עם העובדת הסוציאלית",
        "לימודים",
        "סיוע בחיפוש והשמה בעבודה",
        "קבוצות טיפוליות",
        "כלבי שירות",
        'חונכות לנכי צה"ל',
        "חונכות לילדים",
        "תכנית טרום שיקום",
        "מסגרות שיקומיות",
        "דיור מוגן/הוסטל",
        "סיוע אחר בנושא שיקומי",
    ),
    "הכרה בנכות וועדות רפואיות": (
        "בקשה חדשה להכרה בפגיעה נוספת",
        "הכרה בחבלה",
        "הכרה במחלה",
        "הכרה בפגיעה נפשית",
        "ועדה בתחום אחוזי נכות זמניים",
        "החמרת מצב רפואי",
        "ועדה עליונה (ערעור על ועדה מחוזית)",
        "תקנה 9 (נכות מוסבת לנכות מוכרת)",
        "צילום תיק כאשר קיים הליך בוועדה",
        "פנייה אחרת בנושא ועדות רפואיות",
    ),
    "דיור ומגורים": (
        "שכר דירה",
        "שיפוץ והתאמת דירה",
        "רכישה דירה למגורים",
        "סיוע אחר בנושא דיור",
    ),
    "מרשמים ותרופות": (
        "מרשם חדש",
        "מרשם קבוע",
        "משלוח ואספקת תרופות",
        "רישיון לקנאביס רפואי",
        "החזר קנאביס רפואי",
        "החזר תרופות ברכישה עצמית",
    ),
    "לימודים": (
        "החזר הוצאות לימודים",
        "מימון לימודי השכלה גבוהה לילדים",
        "תכנית לימודים",
        "ציוד לימודים",
        'חונכות לנכי צה"ל',
        "תכנית טרום שיקום",
        "החזר נסיעות ללימודים",
    ),
    "עדכון פרטים אישיים": (
        "עדכון פרטי התקשרות (טלפון ודואר אלקטרוני)",
        "עדכון כתובת",
        "עדכון חשבון בנק",
        "עדכון מצב משפחתי",
        "שינוי פרטים אישיים אחרים",
    ),
    "אישורים ותעודות": (
        'תעודת נכה צה"ל',
        "אישור להנחה בארנונה",
        "אישור נכות כללי",
        "אישור נכות מפורט",
        'אישור החזר הוצאות עבור טיפול רפואי בחו"ל',
        "אישור להנחה במס רכישה",
        "אישור רישום משכנתה",
        "אישור פטור מתשלום דמי הסכמה",
        "אישורים רשמיים ותעודות אחרות",
    ),
}

DAYCARE_GOTCHA_KEYWORDS: tuple[str, ...] = (
    "מעון",
    "צהרון",
    "קייטנה",
    "פנימייה",
    "פנימיה",
    "גן ילדים",
    "daycare",
    "kindergarten",
)

DAYCARE_GOTCHA_WARNING = (
    "שים לב (דרישת קדם ידועה): בקשה ל'החזר מעון/צהרון/קייטנה/פנימייה' (תחת 'תגמולים והטבות') "
    "דורשת שהילד/ה יהיו רשומים מראש בפרטים האישיים (דרך 'עדכון פרטים אישיים' -> 'הוספת ילד או ילדה' "
    "בכתובת https://myshikum.mod.gov.il/requests/update-personal-details/8/18). "
    "מומלץ להריץ קודם check_daycare_eligibility_prereq() לפני הגשת הבקשה כדי למנוע דחייה."
)


def mentions_daycare_gotcha(text: str) -> bool:
    low = text.lower()
    return any(kw in low for kw in DAYCARE_GOTCHA_KEYWORDS)


def search_taxonomy(topic: str | None = None, query: str | None = None) -> dict[str, Any]:
    """Browse or search the verified universalRequest 13-topic / ~110-subtopic taxonomy."""
    results: dict[str, list[str]] = {}
    q = (query or "").strip().lower()
    t_filter = (topic or "").strip().lower()

    for topic_name, subtopics in UNIVERSAL_REQUEST_TAXONOMY.items():
        if t_filter and t_filter not in topic_name.lower():
            continue
        if q:
            topic_matches = q in topic_name.lower()
            matching_subs = [s for s in subtopics if q in s.lower()]
            if topic_matches:
                results[topic_name] = list(subtopics)
            elif matching_subs:
                results[topic_name] = matching_subs
        else:
            results[topic_name] = list(subtopics)

    warnings: list[str] = []
    combined_check = f"{topic or ''} {query or ''} {' '.join(sum(results.values(), []))}"
    if (query or topic) and mentions_daycare_gotcha(combined_check):
        warnings.append(DAYCARE_GOTCHA_WARNING)

    return {
        "reimbursement_entry_categories": list(REIMBURSEMENT_ENTRY_CATEGORIES),
        "reimbursement_medical_subcategories": list(REIMBURSEMENT_MEDICAL_SUBCATEGORIES),
        "matched_topics_count": len(results),
        "matched_subtopics_count": sum(len(v) for v in results.values()),
        "topics": results,
        "warnings": warnings,
    }


def lookup_portal_action(query: str) -> dict[str, Any]:
    """Resolve a user intent to in-app myshikum.mod.gov.il routes, taxonomy items, or external GovForms."""
    q = query.strip()
    tokens = [tok.lower() for tok in q.replace("/", " ").replace("-", " ").split() if len(tok) >= 2]
    if not tokens:
        tokens = [q.lower()] if q else []

    def _matches(label: str) -> bool:
        low = label.lower()
        if not tokens:
            return True
        for tok in tokens:
            stem = tok[1:] if len(tok) >= 4 and tok[0] in "בהוכלמש" else tok
            if tok in low or stem in low:
                return True
        return False

    in_app: list[dict[str, str]] = []
    for section, mapping in PERSONAL_AREA_ROUTES.items():
        for label, url in mapping.items():
            if _matches(label) or _matches(url):
                in_app.append(
                    {
                        "section": section,
                        "label": label,
                        "url": url,
                        "surface": "myshikum_react_app",
                    }
                )

    external: list[dict[str, str]] = []
    for label, url in EXTERNAL_ACTION_ROUTES.items():
        if _matches(label) or _matches(url):
            domain = "govforms.gov.il" if "govforms.gov.il" in url else (
                "myvisit.com" if "myvisit.com" in url else "recognition.mod.gov.il"
            )
            external.append(
                {
                    "label": label,
                    "url": url,
                    "surface": f"external_{domain}",
                    "note": (
                        "טופס/מערכת חיצונית מחוץ לאפליקציית האזור האישי (myshikum.mod.gov.il) — "
                        "יש לפתוח ישירות בדפדפן ולהשלים ידנית."
                    ),
                }
            )

    taxonomy_hits: list[dict[str, str]] = []
    for topic_name, subtopics in UNIVERSAL_REQUEST_TAXONOMY.items():
        for sub in subtopics:
            if _matches(sub) or _matches(topic_name):
                taxonomy_hits.append(
                    {
                        "topic": topic_name,
                        "subtopic": sub,
                        "entry_url": "https://myshikum.mod.gov.il/universalRequest/3",
                    }
                )

    warnings: list[str] = []
    if mentions_daycare_gotcha(q):
        warnings.append(DAYCARE_GOTCHA_WARNING)

    return {
        "query": query,
        "in_app_routes": in_app,
        "external_routes": external,
        "universal_request_matches": taxonomy_hits[:20],
        "warnings": warnings,
    }
