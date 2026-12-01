"""Per-scheme required documents and deterministic gap analysis."""

from __future__ import annotations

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
ISSUE_DATE_FIELDS = ("issue_date", "issued_on", "date_of_issue")

OK_VERIFICATION = {"verified", "preliminary_match"}
BAD_VERIFICATION = {"mismatch", "unreadable"}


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
    from app.utils.ocr_compat import fetch_ocr_results_by_document_ids

    documents = supabase.table("documents").select(
        "id,doc_type,document_category,status,verification_status,validation_summary,uploaded_at"
    ).eq("user_id", user_id).order("uploaded_at", desc=True).execute().data or []
    verifications = fetch_ocr_results_by_document_ids(
        supabase, [doc["id"] for doc in documents], {doc["id"]: doc for doc in documents}
    )
    for document in documents:
        document["verification"] = verifications.get(document["id"])
    return analyse_document_gap(get_required_documents(supabase, scheme_id), documents)


def _months_between(earlier: date, later: date) -> int:
    return (later.year - earlier.year) * 12 + (later.month - earlier.month) - (1 if later.day < earlier.day else 0)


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
    return document.get("verification_status") or (document.get("verification") or {}).get("verification_status")


def _rank(document: dict[str, Any]) -> int:
    """Prefer documents that are processed and verified when several share a type."""
    verification = _doc_verification(document)
    if verification in OK_VERIFICATION:
        return 3
    if document.get("status") == "completed" and verification not in BAD_VERIFICATION:
        return 2
    return 1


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
        candidates = sorted(by_type.get(doc_type, []), key=_rank, reverse=True)
        best = candidates[0] if candidates else None
        status = "missing"
        reason = f"No {DOC_TYPE_LABELS.get(doc_type, doc_type)} uploaded yet."
        max_age = requirement.get("max_age_months")

        if best:
            verification = _doc_verification(best)
            issue_date = _document_issue_date(best)
            if best.get("status") in {"uploaded", "processing", "pending"}:
                status, reason = "processing", "Document is still being read."
            elif max_age and issue_date and _months_between(issue_date, today) > int(max_age):
                status = "expired"
                reason = f"Issued {issue_date.isoformat()}; this scheme expects a document no older than {max_age} months."
            elif verification in OK_VERIFICATION:
                status, reason = "ready", "Passed the preliminary AidFlow check."
            else:
                status = "needs_review"
                reason = (best.get("validation_summary") or "The preliminary check did not pass. Review or re-upload.")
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
    ready_mandatory = [item for item in mandatory if item["status"] == "ready"]
    blocking = [item for item in mandatory if item["status"] != "ready"]
    completeness = round(len(ready_mandatory) / len(mandatory) * 100) if mandatory else 100
    return {
        "requirements": items,
        "completeness_percent": completeness,
        "complete": not blocking,
        "blocking": [item["label"] for item in blocking],
        "configured": bool(requirements),
    }
