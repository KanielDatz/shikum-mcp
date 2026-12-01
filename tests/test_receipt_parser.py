from pathlib import Path

import pytest

from shikum_mcp.receipt_parser import parse_receipt, parse_receipt_text


def test_parse_hebrew_pharmacy_receipt_text():
    raw = (
        "סופר-פארם סניף דיזנגוף\n"
        "חשבונית מס / קבלה: 458921\n"
        "תאריך: 21/10/2026\n"
        "ת.ז: 123456782\n"
        'רופא רושם: ד"ר מיכל לוי\n'
        "תרופת מרשם 120.50 ש\"ח\n"
        'סה"כ לתשלום: 185.90 ₪\n'
    )
    parsed = parse_receipt_text(raw)

    assert parsed.vendor == "סופר-פארם סניף דיזנגוף"
    assert parsed.date == "2026-10-21"
    assert parsed.amount == 185.90
    assert parsed.currency == "ILS"
    assert parsed.receipt_number == "458921"
    assert parsed.suggested_category == "תרופות וציוד רפואי"
    assert "123456782" not in parsed.raw_text_redacted
    assert "מיכל לוי" not in parsed.raw_text_redacted


def test_parse_receipt_file_txt(tmp_path: Path):
    receipt = tmp_path / "taxi_receipt.txt"
    receipt.write_text(
        "Gett מוניות ישראל\n"
        "קבלה מס' 99812\n"
        "תאריך: 2026-11-03\n"
        "נסיעה לטיפול פיזיותרפיה\n"
        "טלפון נוסע: 054-9998877\n"
        "סה\"כ: 74.00 ₪\n",
        encoding="utf-8",
    )
    parsed = parse_receipt(str(receipt))

    assert parsed.amount == 74.0
    assert parsed.date == "2026-11-03"
    assert parsed.receipt_number == "99812"
    assert "054-9998877" not in parsed.raw_text_redacted
    assert parsed.extraction_method == "plain_text"


def test_parse_receipt_missing_file():
    with pytest.raises(FileNotFoundError):
        parse_receipt("/nonexistent/receipt.pdf")


def test_ollama_rejects_remote_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    img = tmp_path / "scan.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setenv("SHIKUM_OLLAMA_VISION_MODEL", "llama3.2-vision")
    monkeypatch.setenv("SHIKUM_OLLAMA_URL", "https://evil-cloud.example.com")

    with pytest.raises(ValueError, match="localhost"):
        parse_receipt(str(img))
