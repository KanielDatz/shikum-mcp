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


def test_parse_hebrew_vat_subtotal_and_thousands_separator():
    raw = (
        "מכון פיזיותרפיה מתקדם בע\"מ\n"
        "חשבונית מס קבלה: 77412\n"
        "תאריך: 12/11/2026\n"
        'סכום לפני מע"מ: 1,068.38 ₪\n'
        'מע"מ (17%): 181.62 ₪\n'
        'סה"כ כולל מע"מ: 1,250.00 ₪\n'
        'סה"כ לתשלום: 1,250.00 ₪\n'
    )
    parsed = parse_receipt_text(raw)
    assert parsed.amount == 1250.0
    assert parsed.currency == "ILS"
    assert parsed.date == "2026-11-12"
    assert parsed.suggested_category == "טיפולים רפואיים ופיזיותרפיה"


def test_parse_avoids_confusing_vat_or_pre_discount_with_total():
    raw = (
        "אופטיקה ושמיעה רפואית\n"
        "קבלה מספר: 33219\n"
        "תאריך: 05/08/2026\n"
        'סה"כ לפני הנחה: 1,500.00 ₪\n'
        "הנחה: 250.00 ₪\n"
        'סה"כ לפני מע"מ: 1,068.38 ₪\n'
        'סה"כ מע"מ 17%: 181.62 ₪\n'
        "לתשלום: 1,250.00 ₪\n"
    )
    parsed = parse_receipt_text(raw)
    assert parsed.amount == 1250.0
    assert parsed.currency == "ILS"


def test_parse_english_subtotal_vat_and_total():
    raw = (
        "Be Pharm Central Clinic\n"
        "Invoice No: INV-2026-991\n"
        "Date: 15/09/2026\n"
        "Subtotal: 1,068.38 ILS\n"
        "VAT 17%: 181.62 ILS\n"
        "Total: 1,250.00 ILS\n"
    )
    parsed = parse_receipt_text(raw)
    assert parsed.amount == 1250.0
    assert parsed.currency == "ILS"
    assert parsed.receipt_number == "INV-2026-991"
    assert parsed.date == "2026-09-15"


def _build_minimal_pdf(lines: list[str]) -> bytes:
    """Create a valid minimal PDF 1.4 byte stream containing the given ASCII text lines."""
    def _escape_pdf_str(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream_ops = ["BT", "/F1 12 Tf", "50 750 Td", "16 TL"]
    for idx, line in enumerate(lines):
        escaped = _escape_pdf_str(line)
        stream_ops.append(f"({escaped}) Tj" if idx == 0 else f"T* ({escaped}) Tj")
    stream_ops.append("ET")
    stream_bytes = "\n".join(stream_ops).encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(buf)


def test_parse_real_minimal_pdf_end_to_end(tmp_path: Path):
    pdf_bytes = _build_minimal_pdf(
        [
            "Super-Pharm Tel Aviv Branch",
            "Invoice No: INV-88421",
            "Date: 15/10/2026",
            "ID No: 123456782",
            "Dr. Avi Cohen",
            "Phone: 052-7654321",
            "Subtotal: 1,068.38 ILS",
            "VAT 17%: 181.62 ILS",
            "Total Due: 1,250.00 ILS",
        ]
    )
    pdf_path = tmp_path / "clinic_receipt.pdf"
    pdf_path.write_bytes(pdf_bytes)

    parsed = parse_receipt(str(pdf_path))

    assert parsed.extraction_method in {"pdfplumber", "pypdf"}
    assert parsed.vendor == "Super-Pharm Tel Aviv Branch"
    assert parsed.receipt_number == "INV-88421"
    assert parsed.date == "2026-10-15"
    assert parsed.amount == 1250.0
    assert parsed.currency == "ILS"
    assert parsed.suggested_category == "תרופות וציוד רפואי"

    # PII/PHI strictly redacted from extracted PDF text
    assert "123456782" not in parsed.raw_text_redacted
    assert "Avi Cohen" not in parsed.raw_text_redacted
    assert "052-7654321" not in parsed.raw_text_redacted
    assert parsed.redaction_counts.get("israeli_id", 0) >= 1
    assert parsed.redaction_counts.get("doctor_name", 0) >= 1
    assert parsed.redaction_counts.get("phone", 0) >= 1
