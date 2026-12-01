"""Local PII / PHI redaction module.

Runs 100% locally with deterministic regex and checksum rules before any
extracted receipt text or log message is returned to an LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


def is_valid_israeli_id(digits: str) -> bool:
    """Validate a 9-digit Israeli ID number (תעודת זהות) using the Luhn-variant checksum."""
    clean = re.sub(r"\D", "", digits)
    if len(clean) < 5 or len(clean) > 9:
        return False
    padded = clean.zfill(9)
    if padded == "000000000":
        return False
    total = 0
    for idx, ch in enumerate(padded):
        val = int(ch) * (1 if idx % 2 == 0 else 2)
        if val > 9:
            val -= 9
        total += val
    return total % 10 == 0


@dataclass
class RedactionResult:
    """Result of local PII/PHI redaction."""

    redacted_text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_redactions(self) -> int:
        return sum(self.counts.values())


# Patterns ordered from most specific (labeled fields) to generic identifiers.
_LABELED_CASE_RE = re.compile(
    r"(?P<label>(?:מס(?:פר|'|\.|\"|״)?[ \t]*תיק(?:[ \t]*שיקום)?|תיק[ \t]*שיקום|תיק[ \t]*נכה|תיק[ \t]*מס(?:פר|'|\.|\"|״)?|case[ \t]*(?:no|num|number|#)?)[ \t]*[:\-]?[ \t]*)"
    r"(?P<val>[A-Za-z0-9\-/]{4,16})",
    re.IGNORECASE,
)

_LABELED_ID_RE = re.compile(
    r"(?P<label>(?:ת[\.\"״']?ז\.?|תעודת[ \t]*זהות|מספר[ \t]*זהות|מ[\.\"״']?ז\.?|ID(?:[ \t]*No\.?)?)[ \t]*[:\-]?[ \t]*)"
    r"(?P<val>\d[\d\-]{4,10}\d)",
    re.IGNORECASE,
)

_DOCTOR_NAME_RE = re.compile(
    r"(?P<title>(?:ד\"ר|ד״ר|ד׳ר|ד''ר|דר\.|פרופ['׳\"״]?|פרופסור|Dr\.?|Prof\.?)[ \t]+)"
    r"(?P<name>[א-תA-Za-z][א-תA-Za-z'\"״\-]{1,20}(?:[ \t]+[א-תA-Za-z][א-תA-Za-z'\"״\-]{1,20}){0,2})",
)

_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?972[\- ]?|0)(?:5\d|7\d|[23489])[\- ]?\d{3}[\- ]?\d{4}(?!\d)"
)

_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
)

_CREDIT_CARD_RE = re.compile(
    r"(?<!\d)(?:\d{4}[\- ]){3}\d{4}(?!\d)"
)

_STANDALONE_9DIGIT_RE = re.compile(r"(?<!\d)(\d{9})(?!\d)")


def redact_text(text: str) -> RedactionResult:
    """Redact Israeli PII/PHI fields locally from raw text.

    Masks:
    - Case / rehabilitation file numbers (`מספר תיק`)
    - Labeled Israeli ID numbers (`ת"ז`, `תעודת זהות`, `ID`)
    - Unlabeled 9-digit numbers that pass the Israeli ID checksum
    - Doctor / professor names (`ד"ר ...`, `פרופ' ...`, `Dr. ...`)
    - Israeli phone numbers (mobile & landline)
    - Email addresses
    - 16-digit credit card numbers
    """
    if not text:
        return RedactionResult(redacted_text="", counts={})

    counts: dict[str, int] = {}

    def _bump(kind: str) -> None:
        counts[kind] = counts.get(kind, 0) + 1

    out = text

    def _sub_labeled(pattern: re.Pattern[str], kind: str, token: str, src: str) -> str:
        def _repl(match: re.Match[str]) -> str:
            _bump(kind)
            return f"{match.group('label')}[REDACTED_{token}]"

        return pattern.sub(_repl, src)

    out = _sub_labeled(_LABELED_CASE_RE, "case_number", "CASE_NO", out)
    out = _sub_labeled(_LABELED_ID_RE, "israeli_id", "ID", out)

    def _repl_doctor(match: re.Match[str]) -> str:
        _bump("doctor_name")
        return f"{match.group('title')}[REDACTED_DOCTOR]"

    out = _DOCTOR_NAME_RE.sub(_repl_doctor, out)

    def _repl_cc(match: re.Match[str]) -> str:
        _bump("credit_card")
        return "[REDACTED_CARD]"

    out = _CREDIT_CARD_RE.sub(_repl_cc, out)

    def _repl_phone(match: re.Match[str]) -> str:
        _bump("phone")
        return "[REDACTED_PHONE]"

    out = _PHONE_RE.sub(_repl_phone, out)

    def _repl_email(match: re.Match[str]) -> str:
        _bump("email")
        return "[REDACTED_EMAIL]"

    out = _EMAIL_RE.sub(_repl_email, out)

    def _repl_standalone_id(match: re.Match[str]) -> str:
        digits = match.group(1)
        if is_valid_israeli_id(digits):
            _bump("israeli_id")
            return "[REDACTED_ID]"
        return digits

    out = _STANDALONE_9DIGIT_RE.sub(_repl_standalone_id, out)

    return RedactionResult(redacted_text=out, counts=counts)
