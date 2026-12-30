"""Image preprocessing and PaddleOCR text extraction service."""

from __future__ import annotations

import io
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from typing import Any

import cv2
import numpy as np

from app.config import get_settings
from app.services.checklist_service import mark_matching_checklist_tasks_complete
from app.services.document_verifier import _parse_date, verify_extracted_document
from app.services.groq_extractor import extract_document_fields_with_groq, regex_extract_fields
from app.services.document_verification import DOCUMENT_TYPES, _keyword_present, check_aadhaar_category
from app.utils.ocr_compat import save_ocr_verification
from app.utils.image_limits import validate_raster
from app.utils.storage import download_file
from app.utils.supabase_client import get_supabase_client, safe_data

logger = logging.getLogger(__name__)
_ocr_engine = None
# Limit the working raster before deskew and native inference on small containers.
_MAX_OCR_EDGE = 1200


class OCRProcessingError(RuntimeError):
    """Raised when document loading or OCR execution fails."""


def get_ocr_engine():
    """Return the singleton PaddleOCR instance, supporting both 2.x and 3.x."""
    global _ocr_engine
    if _ocr_engine is None:
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import PaddleOCR

        settings = get_settings()
        try:
            _ocr_engine = PaddleOCR(
                use_angle_cls=True,
                lang=settings.PADDLE_LANG,
                use_gpu=settings.PADDLE_USE_GPU,
                show_log=False,
            )
        except (ValueError, TypeError):
            # Bound native CPU threads and avoid the default predictor crash on arm64.
            cpu_options = {} if settings.PADDLE_USE_GPU else {
                "device": "cpu", "cpu_threads": 1, "enable_mkldnn": False,
            }
            _ocr_engine = PaddleOCR(
                lang=settings.PADDLE_LANG,
                ocr_version="PP-OCRv4",
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                **cpu_options,
            )
    return _ocr_engine


def _read_ocr_output(result: Any) -> tuple[str, float]:
    lines: list[str] = []
    confidences: list[float] = []
    for page in result or []:
        if hasattr(page, "get") or isinstance(page, dict):
            rec_texts = page.get("rec_texts") or []
            rec_scores = page.get("rec_scores") or []
            for idx, text in enumerate(rec_texts):
                if text:
                    lines.append(str(text))
                    if idx < len(rec_scores):
                        try:
                            confidences.append(float(rec_scores[idx]))
                        except (TypeError, ValueError):
                            pass
            continue
        if not isinstance(page, (list, tuple)):
            continue
        for line in page:
            try:
                text, confidence = line[1][0], float(line[1][1])
            except (IndexError, TypeError, ValueError):
                continue
            if text:
                lines.append(str(text))
                confidences.append(confidence)
    avg_confidence = sum(confidences) / len(confidences) if confidences else 0.0
    return "\n".join(lines), round(avg_confidence, 4)


def _deskew_gray(gray: np.ndarray) -> np.ndarray:
    """Correct small skew angles based on foreground text orientation."""
    inverted = cv2.bitwise_not(gray)
    _, thresh = cv2.threshold(inverted, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(thresh > 0))
    if len(coords) < 50:
        return gray

    angle = cv2.minAreaRect(coords)[-1]
    if angle < -45:
        angle = -(90 + angle)
    elif angle > 45:
        angle = 90 - angle
    else:
        angle = -angle

    # Ignore negligible jitter or extreme 90-degree rotations.
    if abs(angle) < 0.5 or abs(angle) > 20.0:
        return gray

    height, width = gray.shape[:2]
    center = (width // 2, height // 2)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    return cv2.warpAffine(
        gray,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def preprocess_image_bytes(image_bytes: bytes) -> bytes:
    """Apply grayscale, denoise, deskew, and adaptive thresholding via OpenCV."""
    buffer = np.frombuffer(image_bytes, dtype=np.uint8)
    gray = cv2.imdecode(buffer, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return image_bytes

    if max(gray.shape) > _MAX_OCR_EDGE:
        scale = _MAX_OCR_EDGE / max(gray.shape)
        gray = cv2.resize(gray, (max(1, round(gray.shape[1] * scale)),
                                 max(1, round(gray.shape[0] * scale))), interpolation=cv2.INTER_AREA)
    denoised = cv2.fastNlMeansDenoising(gray, None, h=10, templateWindowSize=7, searchWindowSize=21)
    deskewed = _deskew_gray(denoised)
    thresholded = cv2.adaptiveThreshold(
        deskewed,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )
    bgr_output = cv2.cvtColor(thresholded, cv2.COLOR_GRAY2BGR)
    ok, encoded = cv2.imencode(".png", bgr_output)
    if not ok:
        raise OCRProcessingError("Failed to encode preprocessed image")
    return encoded.tobytes()


def _run_paddle_on_image_bytes(engine: Any, image_bytes: bytes) -> tuple[str, float]:
    processed_bytes = preprocess_image_bytes(image_bytes)
    suffix = ".png" if processed_bytes != image_bytes else ".jpg"
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
            temp_file.write(processed_bytes)
            temp_path = temp_file.name
        try:
            raw_result = engine.ocr(temp_path, cls=True)
        except TypeError:
            raw_result = engine.predict(temp_path) if hasattr(engine, "predict") else engine.ocr(temp_path)
        return _read_ocr_output(raw_result)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


def extract_text_from_document(
    file_bytes: bytes,
    file_type: str,
    max_pdf_pages: int | None = 1,
) -> tuple[str, float | None]:
    """Load image (or first PDF page), preprocess with OpenCV, and run PaddleOCR."""
    if not file_bytes:
        raise OCRProcessingError("Document payload is empty")

    try:
        if file_type == "application/pdf":
            import pypdfium2 as pdfium

            pdf = pdfium.PdfDocument(file_bytes)
            total_pages = len(pdf)
            if total_pages == 0:
                raise OCRProcessingError("PDF contained no renderable pages")

            pages_to_read = (
                range(min(max_pdf_pages, total_pages))
                if max_pdf_pages
                else range(total_pages)
            )
            page_texts: list[str] = []
            page_confidences: list[float] = []
            engine = None
            for page_idx in pages_to_read:
                page = pdf[page_idx]
                native_text = ""
                if hasattr(page, "get_textpage"):
                    try:
                        text_page = page.get_textpage()
                        native_text = (text_page.get_text_range() or "").strip()
                    except Exception:
                        native_text = ""
                if len(native_text) >= 20:
                    page_texts.append(native_text)
                    # Native text has no OCR confidence measurement.
                    continue

                if engine is None:
                    engine = get_ocr_engine()
                scale = min(200 / 72, _MAX_OCR_EDGE / max(page.get_size()))
                bitmap = page.render(scale=scale)
                pil_image = bitmap.to_pil()
                buf = io.BytesIO()
                pil_image.save(buf, format="JPEG")
                page_text, page_conf = _run_paddle_on_image_bytes(engine, buf.getvalue())
                if page_text:
                    page_texts.append(page_text)
                    page_confidences.append(page_conf)
            avg_conf = sum(page_confidences) / len(page_confidences) if page_confidences else None
            return "\n".join(page_texts), round(avg_conf, 4) if avg_conf is not None else None

        engine = get_ocr_engine()
        return _run_paddle_on_image_bytes(engine, file_bytes)
    except OCRProcessingError:
        raise
    except Exception as exc:
        logger.error("OCR extraction failed for type=%s (%s)", file_type, type(exc).__name__)
        raise OCRProcessingError(f"OCR extraction failed: {type(exc).__name__}") from exc


def _extract_text_from_file(file_bytes: bytes, file_type: str) -> tuple[str, float | None]:
    """Backward-compatible helper used by tests across all PDF pages."""
    return extract_text_from_document(file_bytes, file_type, max_pdf_pages=None)


def _sanitize_raw_text(raw_text: str, doc_type: str) -> str:
    """Mask any 12-digit Aadhaar numbers so only the last 4 digits are ever persisted."""
    if not raw_text:
        return ""
    mask = lambda match: f"XXXX-XXXX-{match.group(1)}"
    same_line = re.sub(r"(?<!\d)\d{4}[ \t-]?\d{4}[ \t-]?(\d{4})(?!\d)", mask, raw_text)
    return re.sub(r"(?<!\d)\d{4}[\s-]+\d{4}[\s-]+(\d{4})(?!\d)", mask, same_line)



def ground_fields(fields: dict, text: str, doc_type: str) -> dict:
    """Keep provider values supported by printed text or the local labeled extractor."""
    local = regex_extract_fields(text, doc_type)
    normalized = " ".join(text.casefold().replace(",", "").split())
    grounded = {}
    for field, value in fields.items():
        supported = local.get(field)
        if value is None:
            grounded[field] = supported
            continue
        literal = str(value).casefold()
        if isinstance(value, float) and value.is_integer():
            literal = str(int(value))
        present = bool(re.search(r"(?<!\w)" + re.escape(literal) + r"(?!\w)", normalized))
        if field in {"dob", "issue_date", "valid_till", "issued_date"} and _parse_date(value):
            present = present or _parse_date(value) == _parse_date(supported)
        grounded[field] = value if present or value == supported else supported
    return grounded


def _run_authenticity_check(
    supabase,
    document_id: str,
    file_bytes: bytes,
    file_type: str,
    doc_type: str,
    extracted_fields: dict[str, Any],
) -> dict[str, Any]:
    """Best-effort Level-2 check. Never fails the OCR pipeline."""
    try:
        from app.services.authenticity import check_authenticity

        authenticity = check_authenticity(file_bytes, file_type, doc_type, extracted_fields)
    except Exception as exc:
        logger.warning("Authenticity check skipped (%s)", type(exc).__name__)
        return {}
    try:
        supabase.table("ocr_results").update({"authenticity": authenticity}).eq(
            "document_id", document_id
        ).execute()
    except Exception as exc:
        # Column is added by the 20261129 migration; older databases keep working without it.
        logger.warning("Could not save authenticity (%s)", type(exc).__name__)
    return authenticity


def process_document_ocr(
    document_id: str,
    user_id: str,
    storage_path: str,
    file_type: str,
    declared_type: str,
    started: str | None = None,
    extractor=None,
) -> None:
    """Run download -> OCR -> Groq extraction -> verification -> DB save -> checklist sync."""
    supabase = get_supabase_client()
    now_iso = datetime.now(timezone.utc).isoformat()
    def owns_job():
        if started is None:
            return True
        return bool(supabase.table("documents").select("id").eq("id", document_id).eq(
            "user_id", user_id
        ).eq("status", "processing").eq("verification_started_at", started).execute().data)

    try:
        file_bytes = download_file(storage_path)
        if len(file_bytes) > get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024:
            raise OCRProcessingError("Stored file exceeds the upload limit")
        if file_type in {"image/jpeg", "image/png"}:
            validate_raster(file_bytes, file_type)
        read_document = extractor or extract_text_from_document
        ocr_text, ocr_confidence = read_document(
            file_bytes, file_type, max_pdf_pages=1
        )
        sanitized_raw_text = _sanitize_raw_text(ocr_text, declared_type)
        extracted_fields = extract_document_fields_with_groq(sanitized_raw_text, declared_type)
        extracted_fields = ground_fields(extracted_fields, sanitized_raw_text, declared_type)

        profile_response = supabase.table("user_profiles").select(
            "full_name,date_of_birth,gender,state,district,category,annual_income,land_holding_acres"
        ).eq("user_id", user_id).maybe_single().execute()
        profile = safe_data(profile_response) or {}
        verification = verify_extracted_document(
            declared_type,
            extracted_fields,
            profile,
            ocr_confidence,
        )

        if ocr_confidence is None:
            verification["warnings"].append("Native PDF text extracted directly. OCR confidence is unavailable.")
            verification["ocr_confidence"] = None
        detected = [kind for kind, spec in DOCUMENT_TYPES.items() if any(
            _keyword_present(sanitized_raw_text.casefold(), word) for word in spec.get("keywords", ())
        )]
        verification["detected_document_type"] = detected[0] if len(detected) == 1 else None
        if detected and declared_type not in detected:
            verification.update(verification_status="needs_review", validation_summary="Printed document type differs from the selected category.")
            verification["warnings"].append("Check the selected document category.")
        check_aadhaar_category(verification, declared_type, sanitized_raw_text)
        if not owns_job():
            return
        verified_at = now_iso if verification["verification_status"] == "verified" else None
        save_ocr_verification(
            supabase,
            document_id,
            user_id,
            "completed",
            {
                "raw_text": sanitized_raw_text,
                "extracted_fields": extracted_fields,
                "ocr_confidence": verification["ocr_confidence"],
                "confidence_score": verification["confidence_score"],
                "detected_document_type": verification["detected_document_type"],
                "document_type_confidence": verification["document_type_confidence"],
                "verification_status": verification["verification_status"],
                "validation_summary": verification["validation_summary"],
                "mismatches": verification["mismatch_details"],
                "warnings": verification["warnings"],
                "processed_at": now_iso,
                "verified_at": verified_at,
            },
        )

        authenticity = _run_authenticity_check(
            supabase, document_id, file_bytes, file_type, declared_type, extracted_fields
        )

        if verification["verification_status"] == "verified" and authenticity.get("signal") != "mismatch":
            try:
                mark_matching_checklist_tasks_complete(supabase, user_id, declared_type)
            except Exception:
                logger.error("Could not update matching checklist tasks")
    except Exception as exc:
        logger.error(
            "Document verification failed (%s)",
            type(exc).__name__,
        )
        try:
            if not owns_job():
                return
            save_ocr_verification(
                supabase,
                document_id,
                user_id,
                "failed",
                {
                    "raw_text": None,
                    "extracted_fields": {},
                    "ocr_confidence": 0.0,
                    "confidence_score": 0,
                    "detected_document_type": declared_type,
                    "document_type_confidence": 0,
                    "verification_status": "needs_review",
                    "validation_summary": "Verification could not be completed. Review the file or re-upload a clearer scan.",
                    "mismatches": [],
                    "warnings": ["OCR processing failed; no document details were confirmed."],
                    "processed_at": now_iso,
                    "verified_at": None,
                },
            )
        except Exception:
            logger.error("Could not save failure state")

    try:
        from app.services.application_service import refresh_applications_for_document

        refresh_applications_for_document(supabase, user_id, document_id)
    except Exception:
        logger.error("Could not refresh application status")

