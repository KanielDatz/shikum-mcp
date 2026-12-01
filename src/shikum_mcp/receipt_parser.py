"""Local receipt parser with PII/PHI redaction.

Supports:
- Text-based PDFs via pdfplumber / pypdf (100% local)
- Plain text receipts (.txt) for testing or pre-extracted text
- Image / scanned PDF receipts via local Tesseract OCR (pytesseract) or
  an explicitly configured local Ollama Vision model (strictly localhost-only).

Never sends receipt files or text to any external cloud API.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from shikum_mcp.redaction import redact_text


@dataclass
class ParsedReceipt:
    """Structured receipt fields with redacted raw text."""

    file_path: str
    vendor: str | None
    date: str | None
    amount: float | None
    currency: str
    receipt_number: str | None
    suggested_category: str
    raw_text_redacted: str
    extraction_method: str
    redaction_counts: dict[str, int]
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_CATEGORY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "תרופות וציוד רפואי",
        (
            "בית מרקחת",
            "סופר-פארם",
            "סופר פארם",
            "בי פארם",
            "be pharm",
            "super-pharm",
            "תרופה",
            "תרופות",
            "מרשם",
            "קנאביס",
            "פארם",
            "אורטופדי",
            "מדרסים",
            "משקפיים",
            "אופטיקה",
            "שמיעה",
        ),
    ),
    (
        "טיפולים רפואיים ופיזיותרפיה",
        (
            "פיזיותרפיה",
            "הידרותרפיה",
            "פסיכולוג",
            "פסיכותרפיה",
            "טיפול",
            "מרפאה",
            "קליניקה",
            "רופא",
            "עיסוי רפואי",
            "ריפוי בעיסוק",
            "דיקור",
            "שיקום",
        ),
    ),
    (
        "נסיעות ותחבורה לטיפולים",
        (
            "מונית",
            "gettaxi",
            "gett",
            "yango",
            "רכבת ישראל",
            "אגד",
            "דן",
            "רב-קו",
            "חניון",
            "חניה",
            "פנגו",
            "סלופארק",
            "דלק",
            "תחבורה",
        ),
    ),
    (
        "הבראה וחמי מרפא",
        (
            "מלון",
            "הבראה",
            "חמי מרפא",
            "ים המלח",
            "ספא",
            "אשת טורס",
            "השטיח המעופף",
            "אירוח",
        ),
    ),
    (
        "לימודים והשכלה",
        (
            "אוניברסיטה",
            "מכללה",
            "שכר לימוד",
            "קורס",
            "ספרים",
            "לימודים",
            "אקדמי",
        ),
    ),
]


def suggest_category(text: str) -> str:
    """Suggest a rehabilitation reimbursement category based on local keyword matching."""
    lower = text.lower()
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(kw in lower for kw in keywords):
            return category
    return "הוצאה אחרת / כללי"


def _parse_date(text: str) -> str | None:
    """Extract and normalize a receipt date to YYYY-MM-DD."""
    # Prefer labeled dates first
    labeled = re.search(
        r"(?:תאריך|date)\s*[:\-]?\s*(\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4}|\d{4}[./\-]\d{1,2}[./\-]\d{1,2})",
        text,
        re.IGNORECASE,
    )
    candidates: list[str] = []
    if labeled:
        candidates.append(labeled.group(1))

    candidates.extend(
        re.findall(
            r"\b(?:\d{4}[./\-]\d{1,2}[./\-]\d{1,2}|\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4})\b",
            text,
        )
    )

    for raw in candidates:
        norm = raw.replace(".", "/").replace("-", "/")
        parts = norm.split("/")
        if len(parts) != 3:
            continue
        try:
            if len(parts[0]) == 4:
                year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
            else:
                day, month, year = int(parts[0]), int(parts[1]), int(parts[2])
                if year < 100:
                    year += 2000
            dt = datetime(year, month, day)
            if 2000 <= dt.year <= 2100:
                return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_amount_and_currency(text: str) -> tuple[float | None, str]:
    """Extract the total payable amount and currency from Hebrew/English receipt text."""
    currency = "ILS"
    if "USD" in text.upper() or "$" in text:
        if "₪" not in text and 'ש"ח' not in text and "ILS" not in text.upper():
            currency = "USD"
    elif "EUR" in text.upper() or "€" in text:
        if "₪" not in text and 'ש"ח' not in text and "ILS" not in text.upper():
            currency = "EUR"

    # High-priority total labels (Hebrew & English)
    total_patterns = [
        r'(?:סה"כ\s*לתשלום|סה״כ\s*לתשלום|סך\s*הכל\s*לתשלום|סה"כ|סה״כ|לתשלום|סכום\s*לתשלום|total\s*due|grand\s*total|total)\s*[:\-]?\s*(?:₪|ש"ח|ש״ח|ILS|NIS|\$|€)?\s*([\d,]+(?:\.\d{1,2})?)',
        r'([\d,]+(?:\.\d{1,2})?)\s*(?:₪|ש"ח|ש״ח|ILS|NIS)\s*(?:סה"כ|סה״כ|לתשלום)',
    ]
    for pat in total_patterns:
        matches = re.findall(pat, text, re.IGNORECASE)
        if matches:
            values = []
            for m in matches:
                try:
                    values.append(float(m.replace(",", "")))
                except ValueError:
                    continue
            if values:
                return max(values), currency

    # Fallback: largest currency-tagged number
    currency_nums = re.findall(
        r'(?:₪|ש"ח|ש״ח|ILS|NIS|\$|€)\s*([\d,]+(?:\.\d{1,2})?)|([\d,]+(?:\.\d{1,2})?)\s*(?:₪|ש"ח|ש״ח|ILS|NIS)',
        text,
        re.IGNORECASE,
    )
    vals: list[float] = []
    for a, b in currency_nums:
        num = a or b
        try:
            vals.append(float(num.replace(",", "")))
        except ValueError:
            continue
    if vals:
        return max(vals), currency

    return None, currency


def _parse_receipt_number(text: str) -> str | None:
    """Extract receipt / tax invoice number."""
    patterns = [
        r"(?:חשבונית\s*מס\s*/?\s*קבלה|חשבונית\s*מס|קבלה\s*מס(?:פר|\'|\.)?|מס(?:פר|\'|\.)?\s*קבלה|מס(?:פר|\'|\.)?\s*חשבונית|אסמכתא|receipt\s*(?:no|num|number|#)?|invoice\s*(?:no|num|number|#)?)\s*[:\-#]?\s*([A-Za-z0-9\-/]{3,20})",
    ]
    for pat in patterns:
        match = re.search(pat, text, re.IGNORECASE)
        if match:
            candidate = match.group(1).strip()
            if any(ch.isdigit() for ch in candidate):
                return candidate
    return None


def _parse_vendor(redacted_text: str) -> str | None:
    """Extract likely vendor/business name from the top lines of redacted receipt text."""
    skip_re = re.compile(
        r"^(?:חשבונית|קבלה|תאריך|ע\.?מ\.?|ח\.?פ\.?|עוסק|מספר|מקור|העתק|טלפון|\[REDACTED|date|receipt|invoice|tax)",
        re.IGNORECASE,
    )
    lines = [ln.strip() for ln in redacted_text.splitlines() if ln.strip()]
    for line in lines[:8]:
        if len(line) < 2 or len(line) > 80:
            continue
        if skip_re.search(line):
            continue
        if re.fullmatch(r"[\d\s\-./:]+", line):
            continue
        return line
    return lines[0][:80] if lines else None


def _extract_text_from_pdf(path: Path) -> tuple[str, str]:
    """Extract text from a PDF using pdfplumber or pypdf (100% local)."""
    try:
        import pdfplumber  # type: ignore

        chunks: list[str] = []
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                txt = page.extract_text() or ""
                if txt.strip():
                    chunks.append(txt)
        text = "\n".join(chunks).strip()
        if text:
            return text, "pdfplumber"
    except ImportError:
        pass

    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        chunks = [(page.extract_text() or "") for page in reader.pages]
        text = "\n".join(c for c in chunks if c.strip()).strip()
        if text:
            return text, "pypdf"
    except ImportError:
        pass

    return "", "pdf_no_text"


def _extract_text_with_tesseract(path: Path) -> tuple[str, str]:
    """Extract text from an image or scanned PDF via local Tesseract OCR."""
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore
    except ImportError:
        return "", "ocr_unavailable"

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            from pdf2image import convert_from_path  # type: ignore

            images = convert_from_path(str(path))
            texts = [
                pytesseract.image_to_string(img, lang="heb+eng")
                for img in images
            ]
            return "\n".join(texts).strip(), "tesseract_pdf"
        except Exception:
            return "", "ocr_pdf_failed"

    img = Image.open(path)
    text = pytesseract.image_to_string(img, lang="heb+eng").strip()
    return text, "tesseract_image"


def _extract_text_with_local_ollama(path: Path) -> tuple[str, str]:
    """Optional local-only Ollama Vision fallback when SHIKUM_OLLAMA_VISION_MODEL is set.

    Strictly enforces localhost URLs so no receipt image can ever leave the user's machine.
    """
    model = os.environ.get("SHIKUM_OLLAMA_VISION_MODEL", "").strip()
    if not model:
        return "", "ollama_not_configured"

    base_url = os.environ.get("SHIKUM_OLLAMA_URL", "http://127.0.0.1:11434").strip()
    parsed = urllib.parse.urlparse(base_url)
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(
            "Security violation: SHIKUM_OLLAMA_URL must point to localhost / 127.0.0.1 only."
        )

    img_b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    payload = json.dumps(
        {
            "model": model,
            "prompt": (
                "Extract all visible text from this receipt accurately (Hebrew and English). "
                "Return plain text only."
            ),
            "images": [img_b64],
            "stream": False,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return str(data.get("response", "")).strip(), f"ollama_local:{model}"


def parse_receipt_text(raw_text: str, file_path: str = "<memory>", extraction_method: str = "text") -> ParsedReceipt:
    """Parse structured receipt data from raw text and always redact PII/PHI before returning."""
    warnings: list[str] = []
    redaction = redact_text(raw_text)
    safe_text = redaction.redacted_text

    date_val = _parse_date(safe_text)
    amount_val, currency = _parse_amount_and_currency(safe_text)
    receipt_no = _parse_receipt_number(safe_text)
    vendor = _parse_vendor(safe_text)
    category = suggest_category(safe_text)

    if amount_val is None:
        warnings.append("לא זוהה סכום ודאי בקבלה — נא לאמת ידנית לפני מילוי הטיוטה.")
    if date_val is None:
        warnings.append("לא זוהה תאריך ודאי בקבלה — נא לאמת ידנית לפני מילוי הטיוטה.")

    return ParsedReceipt(
        file_path=file_path,
        vendor=vendor,
        date=date_val,
        amount=amount_val,
        currency=currency,
        receipt_number=receipt_no,
        suggested_category=category,
        raw_text_redacted=safe_text,
        extraction_method=extraction_method,
        redaction_counts=redaction.counts,
        warnings=warnings,
    )


def parse_receipt(file_path: str) -> ParsedReceipt:
    """Read a local receipt file (PDF, image, or text) and return redacted structured data."""
    path = Path(file_path).expanduser().resolve()
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Receipt file not found: {path}")

    suffix = path.suffix.lower()
    raw_text = ""
    method = "unknown"
    warnings: list[str] = []

    if suffix in {".txt", ".md"}:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
        method = "plain_text"
    elif suffix == ".pdf":
        raw_text, method = _extract_text_from_pdf(path)
        if not raw_text:
            raw_text, ocr_method = _extract_text_with_tesseract(path)
            if raw_text:
                method = ocr_method
            else:
                warnings.append(
                    "קובץ ה-PDF נראה סרוק ללא שכבת טקסט ולא נמצא OCR מקומי פעיל. "
                    "התקינו תוסף ocr (`pip install -e .[ocr]` + tesseract-ocr-heb) או הזינו שדות ידנית."
                )
    elif suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}:
        raw_text, method = _extract_text_with_tesseract(path)
        if not raw_text:
            ollama_text, ollama_method = _extract_text_with_local_ollama(path)
            if ollama_text:
                raw_text, method = ollama_text, ollama_method
            else:
                warnings.append(
                    "לא נמצא מנוע OCR מקומי זמין לתמונה. התקינו `pip install -e .[ocr]` "
                    "או הגדירו מודל Vision מקומי ב-Ollama (`SHIKUM_OLLAMA_VISION_MODEL`)."
                )
    else:
        raise ValueError(
            f"Unsupported receipt file type '{suffix}'. Supported: .pdf, .png, .jpg, .jpeg, .webp, .txt"
        )

    parsed = parse_receipt_text(raw_text, file_path=str(path), extraction_method=method)
    parsed.warnings = warnings + parsed.warnings
    return parsed
