"""Schema-compatibility helpers for reading and writing OCR verification results."""

from __future__ import annotations

from typing import Any

from app.services.document_verification import check_aadhaar_category

from app.utils.supabase_client import safe_data

DOCUMENT_VERIFICATION_FIELDS = (
    "verification_status",
    "validation_summary",
    "mismatches",
    "warnings",
)


def is_missing_column_error(error: Exception) -> bool:
    """Return True when PostgREST reports a missing column/table or stale schema cache."""
    text = str(error)
    return (
        "PGRST204" in text
        or "PGRST205" in text
        or "42703" in text
        or "42P01" in text
        or "does not exist" in text
        or "schema cache" in text
    )


def normalize_document_row(
    doc: dict[str, Any],
    verification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ensure document rows expose both 007 verification fields and legacy fields."""
    normalized = dict(doc)
    doc_type = normalized.get("doc_type") or normalized.get("document_category")
    normalized["doc_type"] = doc_type
    normalized["document_category"] = normalized.get("document_category") or doc_type
    normalized["extracted_fields"] = (
        normalized.get("extracted_fields")
        or (verification.get("extracted_fields") if verification else None)
        or {}
    )
    normalized["mismatch_details"] = (
        normalized.get("mismatch_details")
        if normalized.get("mismatch_details") is not None
        else ((verification.get("mismatches") if verification else None) or [])
    )
    if normalized.get("ocr_confidence") is None and verification:
        conf = verification.get("confidence_score")
        if conf is not None:
            normalized["ocr_confidence"] = round(float(conf) / 100.0, 4) if float(conf) > 1 else float(conf)
    if not normalized.get("verification_status"):
        normalized["verification_status"] = (
            (verification.get("verification_status") if verification else None) or "pending"
        )
    if normalized.get("raw_text") is None and verification and verification.get("raw_text"):
        normalized["raw_text"] = verification.get("raw_text")
    if normalized["verification_status"] in {"verified", "preliminary_match"}:
        check_aadhaar_category(normalized, doc_type, normalized.get("raw_text") or "")
    normalized["verification"] = verification
    return normalized


def normalize_ocr_result(
    row: dict[str, Any] | None,
    doc: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Normalize legacy and migrated ocr_results rows into the API response shape."""
    if not row:
        return None
    normalized = dict(row)
    confidence = normalized.get("confidence_score")
    if confidence is None:
        confidence = normalized.get("confidence")
    normalized["confidence_score"] = float(confidence or 0.0)
    normalized["extracted_fields"] = normalized.get("extracted_fields") or {}

    for field in DOCUMENT_VERIFICATION_FIELDS:
        if normalized.get(field) is None and doc and doc.get(field) is not None:
            normalized[field] = doc.get(field)

    if normalized.get("mismatches") is None:
        normalized["mismatches"] = []
    if normalized.get("warnings") is None:
        normalized["warnings"] = []
    if any("Native PDF text extracted directly" in str(item) for item in normalized["warnings"]):
        normalized["confidence_score"] = None
    if doc:
        check_aadhaar_category(normalized, doc.get("doc_type") or doc.get("document_category"),
                               normalized.get("raw_text") or doc.get("raw_text") or "")
    return normalized


def fetch_ocr_results_by_document_ids(
    supabase,
    document_ids: list[str],
    docs_by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Batch-fetch and normalize ocr_results rows keyed by document_id."""
    if not document_ids:
        return {}
    response = supabase.table("ocr_results").select("*").in_(
        "document_id", document_ids
    ).execute()
    results: dict[str, dict[str, Any]] = {}
    for row in response.data or []:
        doc_id = row.get("document_id")
        if doc_id:
            normalized = normalize_ocr_result(row, (docs_by_id or {}).get(doc_id))
            if normalized is not None:
                results[doc_id] = normalized
    return results


def fetch_ocr_result_for_document(
    supabase,
    document_id: str,
    doc: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Fetch and normalize a single ocr_results row by document_id."""
    response = supabase.table("ocr_results").select("*").eq(
        "document_id", document_id
    ).maybe_single().execute()
    return normalize_ocr_result(safe_data(response), doc)


def _is_constraint_error(error: Exception) -> bool:
    text = str(error)
    return "23514" in text or "check constraint" in text


def _is_on_conflict_error(error: Exception) -> bool:
    text = str(error)
    return "42P10" in text or "no unique or exclusion constraint" in text


def _save_ocr_row(supabase, document_id: str, payload: dict[str, Any]) -> None:
    """Upsert ocr_results by document_id, falling back to select+update/insert if no UNIQUE constraint."""
    try:
        supabase.table("ocr_results").upsert(
            payload, on_conflict="document_id"
        ).execute()
    except Exception as error:
        if not _is_on_conflict_error(error):
            raise
        existing = supabase.table("ocr_results").select("id").eq(
            "document_id", document_id
        ).limit(1).execute()
        if existing.data:
            supabase.table("ocr_results").update(payload).eq(
                "document_id", document_id
            ).execute()
        else:
            supabase.table("ocr_results").insert(payload).execute()


def _legacy_verification_status(value: Any) -> str:
    if value in ("preliminary_match", "needs_review", "unreadable"):
        return str(value)
    if value == "verified":
        return "preliminary_match"
    return "needs_review"


def save_ocr_verification(
    supabase,
    document_id: str,
    user_id: str,
    doc_status: str,
    payload: dict[str, Any],
) -> None:
    """Persist OCR verification to ocr_results and documents across schema versions."""
    full_ocr_payload = {
        "document_id": document_id,
        "raw_text": payload.get("raw_text") or "",
        "extracted_fields": payload.get("extracted_fields") or {},
        "confidence_score": payload.get("confidence_score", 0),
        "detected_document_type": payload.get("detected_document_type"),
        "document_type_confidence": payload.get("document_type_confidence", 0),
        "verification_status": payload.get("verification_status"),
        "validation_summary": payload.get("validation_summary"),
        "mismatches": payload.get("mismatches") or [],
        "warnings": payload.get("warnings") or [],
        "processed_at": payload.get("processed_at"),
    }
    doc_update: dict[str, Any] = {
        "status": doc_status,
        "raw_text": payload.get("raw_text"),
        "extracted_fields": payload.get("extracted_fields") or {},
        "ocr_confidence": payload.get("ocr_confidence"),
        "verification_status": payload.get("verification_status"),
        "mismatch_details": payload.get("mismatches") or [],
        "verified_at": payload.get("verified_at"),
    }

    try:
        _save_ocr_row(supabase, document_id, full_ocr_payload)
    except Exception as error:
        if _is_constraint_error(error):
            mapped_ocr = {
                **full_ocr_payload,
                "verification_status": _legacy_verification_status(
                    full_ocr_payload.get("verification_status")
                ),
            }
            try:
                _save_ocr_row(supabase, document_id, mapped_ocr)
            except Exception as inner_error:
                if not is_missing_column_error(inner_error):
                    raise
                legacy_ocr_payload = {
                    "document_id": document_id,
                    "raw_text": payload.get("raw_text") or "",
                    "extracted_fields": payload.get("extracted_fields") or {},
                    "confidence": payload.get("confidence_score", 0),
                    "processed_at": payload.get("processed_at"),
                }
                _save_ocr_row(supabase, document_id, legacy_ocr_payload)
        elif not is_missing_column_error(error):
            raise
        else:
            legacy_ocr_payload = {
                "document_id": document_id,
                "raw_text": payload.get("raw_text") or "",
                "extracted_fields": payload.get("extracted_fields") or {},
                "confidence": payload.get("confidence_score", 0),
                "processed_at": payload.get("processed_at"),
            }
            _save_ocr_row(supabase, document_id, legacy_ocr_payload)
            for field in DOCUMENT_VERIFICATION_FIELDS:
                if field in payload:
                    doc_update[field] = payload[field]

    try:
        supabase.table("documents").update(doc_update).eq(
            "id", document_id
        ).eq("user_id", user_id).execute()
    except Exception as error:
        if not is_missing_column_error(error) and not _is_constraint_error(error):
            raise
        legacy_doc_update: dict[str, Any] = {"status": doc_status}
        for field in DOCUMENT_VERIFICATION_FIELDS:
            if field in payload:
                legacy_doc_update[field] = (
                    _legacy_verification_status(payload[field])
                    if field == "verification_status"
                    else payload[field]
                )
        try:
            supabase.table("documents").update(legacy_doc_update).eq(
                "id", document_id
            ).eq("user_id", user_id).execute()
        except Exception as inner_error:
            if not is_missing_column_error(inner_error) and not _is_constraint_error(inner_error):
                raise
            supabase.table("documents").update({"status": doc_status}).eq(
                "id", document_id
            ).eq("user_id", user_id).execute()
