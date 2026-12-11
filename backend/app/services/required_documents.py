"""Per-scheme required documents and deterministic gap analysis."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timezone
from typing import Any

from app.services.document_verifier import _parse_date

DOC_TYPE_LABELS = {
    "aadhaar": "Aadhaar card",
    "income_certificate": "Income certificate",
    "caste_certificate": "Caste certificate",
    "bank_passbook": "Bank passbook",
    "photo": "Passport-size photo",
}

# Extracted-field names that hold the date a document was issued.
ISSUE_DATE_FIELDS = ("issue_date", "issued_on", "issued_date", "date_of_issue")

OK_VERIFICATION = {"verified", "preliminary_match"}


def get_required_documents(supabase, scheme_id: str) -> list[dict[str, Any]]:
    """Return the required-document rows configured for one scheme."""
    response = supabase.table("scheme_required_documents").select(
        "doc_type,is_mandatory,accepted_formats,max_age_months,notes"
    ).eq("scheme_id", scheme_id).execute()
    rows = response.data or []
    # Mandatory documents first, then alphabetical, so the UI order is stable.
    return sorted(rows, key=lambda row: (not row.get("is_mandatory", True), row.get("doc_type", "")))


def build_document_gap(supabase, user_id: str, scheme_id: str) -> dict[str, Any]:
    """Gap analysis of the user's uploaded documents against one scheme's requirements."""
    from app.utils.ocr_compat import fetch_ocr_results_by_document_ids, normalize_document_row

    documents = supabase.table("documents").select(
        "*"
    ).eq("user_id", user_id).order("uploaded_at", desc=True).execute().data or []
    verifications = fetch_ocr_results_by_document_ids(
        supabase, [doc["id"] for doc in documents], {doc["id"]: doc for doc in documents}
    )
    documents = [normalize_document_row(doc, verifications.get(doc["id"])) for doc in documents]
    return analyse_document_gap(get_required_documents(supabase, scheme_id), documents)


def _valid_through(issued: date, months: int) -> date:
    year, month = divmod(issued.year * 12 + issued.month - 1 + months, 12)
    month += 1
    return date(year, month, min(issued.day, monthrange(year, month)[1]))


def _document_issue_date(document: dict[str, Any]) -> date | None:
    fields = document.get("extracted_fields") or (document.get("verification") or {}).get("extracted_fields") or {}
    for key in ISSUE_DATE_FIELDS:
        parsed = _parse_date(fields.get(key))
        if parsed:
            return parsed
    return None


def _doc_category(document: dict[str, Any]) -> str | None:
    return document.get("doc_type") or document.get("document_category")


def _doc_verification(document: dict[str, Any]) -> str | None:
    return (document.get("verification") or {}).get("verification_status") or document.get("verification_status")


def _candidate_status(doc, max_age, today):
    fields = doc.get("extracted_fields") or (doc.get("verification") or {}).get("extracted_fields") or {}
    expiry = _parse_date(fields.get("valid_till"))
    issued = _document_issue_date(doc)
    if ((doc.get("verification") or {}).get("authenticity") or {}).get("signal") == "mismatch":
        return "needs_review", "A document authenticity check requires review."
    if doc.get("status") in {"uploaded", "processing", "pending"}:
        return "processing", "Document is still being read."
    if expiry and expiry < today:
        return "expired", f"Document expired on {expiry.isoformat()}."
    if max_age and issued and today > _valid_through(issued, int(max_age)):
        return "expired", f"This scheme expects a document no older than {max_age} months."
    if max_age and (not issued or issued > today):
        return "needs_review", "A valid issue date is required for this scheme."
    if (_doc_category(doc) == "photo" and doc.get("status") == "completed"
            and doc.get("file_type") in {"image/jpeg", "image/png"}
            and _doc_verification(doc) == "needs_review"):
        return "manual_photo", "Photograph attached for visual review. Identity has not been checked."
    if doc.get("status") == "completed" and _doc_verification(doc) in OK_VERIFICATION:
        return "ready", "Passed the preliminary AidFlow check."
    return "needs_review", doc.get("validation_summary") or "The preliminary check did not pass."


def analyse_document_gap(
    requirements: list[dict[str, Any]],
    documents: list[dict[str, Any]],
    today: date | None = None,
) -> dict[str, Any]:
    """Compare required documents with the user's documents.

    Each requirement gets one status:
      missing      - no document of that type
      processing   - uploaded but OCR has not finished
      needs_review - uploaded, but the preliminary check did not pass
      expired      - older than the scheme's maximum document age
      ready        - uploaded and passed the preliminary check
    """
    today = today or datetime.now(timezone.utc).date()
    by_type: dict[str, list[dict[str, Any]]] = {}
    for document in documents:
        category = _doc_category(document)
        if category:
            by_type.setdefault(category, []).append(document)

    items: list[dict[str, Any]] = []
    for requirement in requirements:
        doc_type = requirement["doc_type"]
        max_age = requirement.get("max_age_months")
        best = None
        status = "missing"
        reason = f"No {DOC_TYPE_LABELS.get(doc_type, doc_type)} uploaded yet."
        for candidate in by_type.get(doc_type, []):
            candidate_status, candidate_reason = _candidate_status(candidate, max_age, today)
            if best is None or candidate_status in {"ready", "manual_photo"}:
                best, status, reason = candidate, candidate_status, candidate_reason
            if status in {"ready", "manual_photo"}:
                break
        items.append({
            "doc_type": doc_type,
            "label": DOC_TYPE_LABELS.get(doc_type, doc_type.replace("_", " ").title()),
            "is_mandatory": bool(requirement.get("is_mandatory", True)),
            "accepted_formats": requirement.get("accepted_formats") or [],
            "max_age_months": max_age,
            "notes": requirement.get("notes"),
            "status": status,
            "reason": reason,
            "document_id": best.get("id") if best else None,
        })

    mandatory = [item for item in items if item["is_mandatory"]]
    ready_mandatory = [item for item in mandatory if item["status"] in {"ready", "manual_photo"}]
    blocking = [item for item in mandatory if item["status"] not in {"ready", "manual_photo"}]
    completeness = round(len(ready_mandatory) / len(mandatory) * 100) if mandatory else 100
    return {
        "requirements": items,
        "completeness_percent": completeness,
        "complete": not blocking,
        "blocking": [item["label"] for item in blocking],
        "configured": bool(requirements),
    }
