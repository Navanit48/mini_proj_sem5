import zlib

import cv2
import numpy as np
import pytest

from app.services.authenticity import (
    check_authenticity,
    check_pdf_signature,
    decode_qr_payloads,
    parse_aadhaar_qr,
)

# Kept short: OpenCV's QR decoder fails on some larger synthetic codes made by its own encoder.
AADHAAR_XML = '<PrintLetterBarcodeData uid="123412341234" name="Asha Rao" gender="F" dob="10-05-1995"/>'


def _qr_png(text: str, size: int = 500) -> bytes:
    encoder = cv2.QRCodeEncoder.create()
    qr = encoder.encode(text)
    # Scale by a whole number so every QR module stays a crisp square of pixels.
    scale = max(1, size // qr.shape[0])
    qr = cv2.resize(qr, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    qr = cv2.copyMakeBorder(qr, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    ok, encoded = cv2.imencode(".png", qr)
    assert ok
    return encoded.tobytes()


def _secure_qr_payload(name: str, dob: str, gender: str = "F") -> str:
    fields = [b"3", b"4321202611291200000", name.encode(), dob.encode(), gender.encode(), b"D/O Rao", b"Patna"]
    compressor = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    compressed = compressor.compress(b"\xff".join(fields)) + compressor.flush()
    return str(int.from_bytes(compressed, "big"))


def test_parses_aadhaar_xml_qr():
    parsed = parse_aadhaar_qr(AADHAAR_XML)
    assert parsed["name"] == "Asha Rao"
    assert parsed["dob"] == "10-05-1995"
    assert parsed["format"] == "aadhaar_xml"


def test_parses_aadhaar_secure_qr():
    parsed = parse_aadhaar_qr(_secure_qr_payload("Asha Rao", "10-05-1995"))
    assert parsed == {"name": "Asha Rao", "dob": "10-05-1995", "gender": "F", "format": "aadhaar_secure_qr"}


def test_non_aadhaar_text_is_not_parsed():
    assert parse_aadhaar_qr("https://example.com/certificate/123") is None
    assert parse_aadhaar_qr("12345") is None
    assert parse_aadhaar_qr("<xml>broken") is None


def test_qr_image_round_trip():
    image = cv2.imdecode(np.frombuffer(_qr_png("hello aidflow"), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decode_qr_payloads(image) == ["hello aidflow"]
    assert decode_qr_payloads(None) == []


def test_matching_qr_gives_consistent_signal():
    result = check_authenticity(
        _qr_png(AADHAAR_XML), "image/png", "aadhaar", {"name": "ASHA RAO", "dob": "10/05/1995"}
    )
    assert result["signal"] == "consistent"
    assert result["qr"]["format"] == "aadhaar_xml"


def test_tampered_name_gives_mismatch_signal():
    result = check_authenticity(
        _qr_png(AADHAAR_XML), "image/png", "aadhaar", {"name": "Ravi Kumar", "dob": "10/05/1995"}
    )
    assert result["signal"] == "mismatch"
    assert any("differs" in detail for detail in result["details"])


def test_tampered_dob_gives_mismatch_signal():
    result = check_authenticity(
        _qr_png(AADHAAR_XML), "image/png", "aadhaar", {"name": "Asha Rao", "dob": "11/05/1995"}
    )
    assert result["signal"] == "mismatch"


def test_secure_qr_notes_signature_not_verified():
    result = check_authenticity(
        _qr_png(_secure_qr_payload("Asha Rao", "10-05-1995"), size=700),
        "image/png", "aadhaar", {"name": "Asha Rao", "dob": "10/05/1995"},
    )
    assert result["signal"] == "consistent"
    assert any("not verified" in detail for detail in result["details"])


def test_image_without_qr_is_not_verified_rather_than_failed():
    blank = np.full((300, 300, 3), 255, dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", blank)
    assert ok
    result = check_authenticity(encoded.tobytes(), "image/png", "aadhaar", {"name": "Asha Rao"})
    assert result["signal"] == "not_verified"
    assert result["qr"]["status"] == "not_found"


def test_unrecognised_qr_is_not_compared():
    result = check_authenticity(
        _qr_png("https://example.com/x"), "image/png", "income_certificate", {"name": "Asha Rao"}
    )
    assert result["signal"] == "not_verified"
    assert result["qr"]["status"] == "not_comparable"


def test_garbage_pdf_does_not_raise():
    pytest.importorskip("pyhanko")
    result = check_pdf_signature(b"%PDF-1.4 not really a pdf")
    assert result["status"] in {"not_checked", "unsigned"}
