"""Level-2 authenticity signals for uploaded documents.

Two independent checks, both best-effort and clearly labelled as signals, not proof:

1. QR consistency: decode a QR code on the document and compare the identity fields in
   it (name, date of birth) with the OCR text fields. Aadhaar XML and Secure QR formats
   are recognised. The UIDAI digital signature in a Secure QR is NOT verified here because
   that needs UIDAI's public certificate.
2. PDF signature integrity: for signed PDFs, pyHanko checks that the document has not
   changed since it was signed. Trust in the signer's certificate is reported separately.

Level 3 (DigiLocker / API Setu source-of-truth) needs onboarding and is out of scope.
"""

from __future__ import annotations

import io
import logging
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from typing import Any

import cv2
import numpy as np
from rapidfuzz import fuzz

from app.services.document_verifier import NAME_MATCH_THRESHOLD, _normalize_text, _parse_date

logger = logging.getLogger(__name__)

SIGNALS = ("consistent", "mismatch", "not_verified")


# ─── QR decoding ────────────────────────────────────────────────────────────

def _image_from_bytes(file_bytes: bytes, file_type: str) -> np.ndarray | None:
    """Return a BGR image (first page for PDFs) or None."""
    try:
        if file_type == "application/pdf":
            import pypdfium2 as pdfium

            pdf = pdfium.PdfDocument(file_bytes)
            if len(pdf) == 0:
                return None
            page = pdf[0]
            scale = min(3, 2560 / max(page.get_size()))
            pil_image = page.render(scale=scale).to_pil().convert("RGB")
            return cv2.cvtColor(np.array(pil_image), cv2.COLOR_RGB2BGR)
        return cv2.imdecode(np.frombuffer(file_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception as exc:
        logger.warning("Could not load image for QR check (%s)", type(exc).__name__)
        return None


def decode_qr_payloads(image: np.ndarray | None) -> list[str]:
    """Decode every QR code found in the image, trying a few simple preprocessing passes."""
    if image is None:
        return []
    if max(image.shape[:2]) > 2560:
        scale = 2560 / max(image.shape[:2])
        image = cv2.resize(image, (max(1, round(image.shape[1] * scale)),
                                   max(1, round(image.shape[0] * scale))), interpolation=cv2.INTER_AREA)
    detector = cv2.QRCodeDetector()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    attempts = [image, gray, cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)]
    for candidate in attempts:
        try:
            ok, decoded, _points, _ = detector.detectAndDecodeMulti(candidate)
            payloads = [text for text in (decoded if ok else []) if text]
            if payloads:
                return payloads
            text, _pts, _ = detector.detectAndDecode(candidate)
            if text:
                return [text]
        except cv2.error:
            continue
    return []


def parse_aadhaar_qr(payload: str) -> dict[str, str] | None:
    """Parse an Aadhaar QR payload into name/dob/gender, or None when it is not Aadhaar."""
    text = (payload or "").strip()
    if len(text) > 8192 or "<!DOCTYPE" in text:
        return None
    if text.startswith("<") and "PrintLetterBarcodeData" in text:
        try:
            attrs = ET.fromstring(text).attrib
        except ET.ParseError:
            return None
        return {
            "name": attrs.get("name", ""),
            "dob": attrs.get("dob") or attrs.get("yob", ""),
            "gender": attrs.get("gender", ""),
            "format": "aadhaar_xml",
        }
    if text.isdigit() and len(text) > 100:
        try:
            raw = int(text).to_bytes((int(text).bit_length() + 7) // 8, "big")
            stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = stream.decompress(raw, 65536)
            if not stream.eof:
                return None
        except (ValueError, zlib.error, OverflowError):
            return None
        parts = data.split(b"\xff")
        if len(parts) < 5:
            return None
        decode = lambda part: part.decode("iso-8859-1", errors="ignore").strip()
        # Secure QR layout: indicator, reference id, name, date of birth, gender, ...
        return {
            "name": decode(parts[2]),
            "dob": decode(parts[3]),
            "gender": decode(parts[4]),
            "format": "aadhaar_secure_qr",
        }
    return None


def _compare_identity(qr: dict[str, str], fields: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (agreements, disagreements) between QR identity data and OCR fields."""
    agree: list[str] = []
    disagree: list[str] = []

    doc_name = fields.get("name") or fields.get("full_name")
    if qr.get("name") and doc_name:
        score = round(fuzz.token_sort_ratio(_normalize_text(qr["name"]), _normalize_text(doc_name)), 1)
        (agree if score >= NAME_MATCH_THRESHOLD else disagree).append(
            f"Name in QR matches the printed name ({score}% similarity)."
            if score >= NAME_MATCH_THRESHOLD
            else f"Name in QR ('{qr['name']}') differs from the printed name ('{doc_name}', {score}% similarity)."
        )

    qr_dob, doc_dob = _parse_date(qr.get("dob")), _parse_date(fields.get("dob"))
    if qr_dob and doc_dob:
        (agree if qr_dob == doc_dob else disagree).append(
            "Date of birth in QR matches the printed date."
            if qr_dob == doc_dob
            else f"Date of birth in QR ({qr_dob.isoformat()}) differs from the printed date ({doc_dob.isoformat()})."
        )
    elif qr.get("dob", "").isdigit() and len(qr["dob"]) == 4 and doc_dob:
        # Older XML QR codes may only carry the year of birth.
        (agree if int(qr["dob"]) == doc_dob.year else disagree).append(
            "Year of birth in QR matches the printed date."
            if int(qr["dob"]) == doc_dob.year
            else f"Year of birth in QR ({qr['dob']}) differs from the printed date ({doc_dob.year})."
        )
    return agree, disagree


def check_qr(file_bytes: bytes, file_type: str, doc_type: str, fields: dict[str, Any]) -> dict[str, Any]:
    payloads = decode_qr_payloads(_image_from_bytes(file_bytes, file_type))
    if not payloads:
        return {"status": "not_found", "details": ["No readable QR code found on the document."]}

    for payload in payloads:
        parsed = parse_aadhaar_qr(payload)
        if parsed:
            agree, disagree = _compare_identity(parsed, fields)
            details = agree + disagree
            if not details:
                return {
                    "status": "not_comparable",
                    "format": parsed["format"],
                    "details": ["QR decoded, but there were no printed fields to compare with it."],
                }
            if parsed["format"] == "aadhaar_secure_qr":
                details.append("UIDAI's digital signature inside the QR was not verified by AidFlow.")
            return {
                "status": "mismatch" if disagree else "consistent",
                "format": parsed["format"],
                "details": details,
            }

    # Any other QR: look for the printed name inside the QR text.
    doc_name = fields.get("name") or fields.get("full_name") or fields.get("account_holder")
    if doc_name:
        best = max(fuzz.partial_ratio(_normalize_text(doc_name), _normalize_text(p)) for p in payloads)
        if best >= 90:
            return {"status": "consistent", "format": "generic", "details": ["The printed name also appears in the QR text."]}
    return {
        "status": "not_comparable",
        "format": "generic",
        "details": ["A QR code was found but its format is not recognised, so it was not compared."],
    }


# ─── PDF signature integrity ────────────────────────────────────────────────

def check_pdf_signature(file_bytes: bytes) -> dict[str, Any]:
    try:
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.sign.validation import validate_pdf_signature
        from pyhanko.keys import load_certs_from_pemder
        from pyhanko_certvalidator import ValidationContext
        from app.config import get_settings
    except ImportError:
        return {"status": "not_checked", "details": ["pyHanko is not installed, so PDF signatures were not checked."]}

    try:
        reader = PdfFileReader(io.BytesIO(file_bytes))
        signatures = list(reader.embedded_signatures)
    except Exception as exc:
        logger.warning("PDF signature scan failed (%s)", type(exc).__name__)
        return {"status": "not_checked", "details": ["The PDF structure could not be scanned for signatures."]}

    if not signatures:
        return {"status": "unsigned", "details": ["The PDF carries no digital signature."]}

    results = []
    for signature in signatures:
        try:
            roots_file = get_settings().PDF_TRUST_ROOTS_FILE
            roots = list(load_certs_from_pemder([roots_file])) if roots_file else []
            context = ValidationContext(trust_roots=roots, allow_fetching=False)
            status = validate_pdf_signature(signature, signer_validation_context=context)
            signer = None
            try:
                signer = signature.signer_cert.subject.human_friendly
            except Exception:
                pass
            results.append({
                "intact": bool(status.intact and status.valid and getattr(status.coverage, "name", "") == "ENTIRE_FILE"),
                "trusted": bool(getattr(status, "trusted", False)),
                "signer": signer,
            })
        except Exception as exc:
            logger.warning("PDF signature validation failed (%s)", type(exc).__name__)
            return {"status": "not_checked", "details": ["The signature validator could not complete its checks."]}

    if all(item["intact"] for item in results):
        details = ["Digital signature is intact: the document has not changed since it was signed."]
        if not all(item["trusted"] for item in results):
            return {"status": "untrusted", "details": ["Signed bytes are intact. Certificate trust could not be established."]}
        return {"status": "valid", "signers": [r["signer"] for r in results if r["signer"]], "details": details}
    return {"status": "invalid", "details": ["A digital signature failed validation. The file may have been altered after signing."]}


# ─── Combined signal ────────────────────────────────────────────────────────

def check_authenticity(
    file_bytes: bytes,
    file_type: str,
    doc_type: str,
    extracted_fields: dict[str, Any] | None,
) -> dict[str, Any]:
    """Run both checks and combine them into one badge-ready signal."""
    fields = extracted_fields or {}
    qr = check_qr(file_bytes, file_type, doc_type, fields)
    signature = (
        check_pdf_signature(file_bytes) if file_type == "application/pdf"
        else {"status": "not_applicable", "details": []}
    )

    if qr["status"] == "mismatch" or signature["status"] == "invalid":
        signal = "mismatch"
    elif qr["status"] == "consistent" or signature["status"] == "valid":
        signal = "consistent"
    else:
        signal = "not_verified"

    return {
        "signal": signal,
        "qr": qr,
        "signature": signature,
        "details": qr["details"] + signature["details"],
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "notice": "Authenticity signals are preliminary and are not government verification.",
    }
