from shikum_mcp.redaction import is_valid_israeli_id, redact_text


def test_israeli_id_checksum():
    # Well-known valid Israeli ID checksum examples (synthetic test values)
    assert is_valid_israeli_id("123456782") is True
    assert is_valid_israeli_id("000000018") is True
    assert is_valid_israeli_id("123456789") is False
    assert is_valid_israeli_id("000000000") is False


def test_redact_hebrew_pii_and_phi():
    sample = (
        "מרפאת פיזיותרפיה תל אביב\n"
        'ת"ז: 123456782\n'
        "מספר תיק: SH-987654\n"
        'רופא מטפל: ד"ר דוד כהן\n'
        "טלפון: 052-1234567\n"
        "מייל: patient@example.com\n"
        "תאריך: 14/05/2026\n"
        'סה"כ לתשלום: 350.00 ש"ח\n'
    )
    result = redact_text(sample)
    redacted = result.redacted_text

    assert "123456782" not in redacted
    assert "SH-987654" not in redacted
    assert "דוד כהן" not in redacted
    assert "052-1234567" not in redacted
    assert "patient@example.com" not in redacted

    # Receipt essentials must remain intact
    assert "350.00" in redacted
    assert "14/05/2026" in redacted
    assert "מרפאת פיזיותרפיה תל אביב" in redacted
    assert result.total_redactions >= 5


def test_redact_unlabeled_valid_israeli_id_keeps_non_id_numbers():
    text = "מזהה 123456782 וגם מספר הזמנה 123456789"
    res = redact_text(text)
    assert "123456782" not in res.redacted_text
    assert "[REDACTED_ID]" in res.redacted_text
    # 123456789 fails checksum so it is not falsely treated as an ID
    assert "123456789" in res.redacted_text


def test_redact_hebrew_quotes_gershayim_and_07x_phone():
    sample = (
        'ת"ז: 01234-5678\n'
        "ת״ז: 123456782\n"
        "תיק נכה: NK-5544\n"
        "רופאה: ד״ר שרה לוי\n"
        "תאריך: 02/03/2026\n"
        "טלפון מרפאה: 077-1234567\n"
        'סה"כ לתשלום: 1,250.00 ₪\n'
    )
    res = redact_text(sample)
    redacted = res.redacted_text

    assert "01234-5678" not in redacted
    assert "123456782" not in redacted
    assert "NK-5544" not in redacted
    assert "שרה לוי" not in redacted
    assert "077-1234567" not in redacted

    # Ensure redaction never crosses newlines or removes receipt essentials
    assert "תאריך: 02/03/2026" in redacted
    assert "1,250.00" in redacted
    assert res.counts["israeli_id"] == 2
    assert res.counts["case_number"] == 1
    assert res.counts["doctor_name"] == 1
    assert res.counts["phone"] == 1
