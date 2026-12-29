"""Build and track AidFlow application packages without contacting government systems."""

from __future__ import annotations

import secrets
from uuid import uuid4
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from app.schemas.user import UserProfileUpdate
from app.services.document_verifier import verify_extracted_document
from app.services.required_documents import analyse_document_gap, get_required_documents
from app.utils.ocr_compat import fetch_ocr_results_by_document_ids, normalize_document_row
from app.utils.supabase_client import safe_data

PROFILE_FIELDS = (
    "full_name", "date_of_birth", "gender", "state", "district", "occupation",
    "category", "annual_income", "land_holding_acres", "is_bpl", "is_disabled",
)

INTERNAL_STAGES = {
    "submitted": ("under_review", 25, "AidFlow is checking the saved application package."),
    "under_review": ("ai_document_verification", 55, "AidFlow is reviewing the attached documents using preliminary OCR checks."),
}


# Statuses that come from outside AidFlow after the user submits through the official channel.
# value: (progress, timeline description, notification title)
EXTERNAL_STATUSES: dict[str, tuple[int, str, str]] = {
    "submitted_to_government": (
        80,
        "Submitted through the official channel. Keep the acknowledgement number safe.",
        "Application submitted",
    ),
    "under_government_review": (
        88,
        "The department is reviewing your application.",
        "Application under review",
    ),
    "query_raised": (
        90,
        "The department raised a query or asked for more documents. Respond before the deadline.",
        "Action needed: query raised",
    ),
    "approved": (100, "Your application was approved.", "Application approved"),
    "rejected": (100, "Your application was rejected. Check the reason on the official portal.", "Application rejected"),
}
TERMINAL_STATUSES = {"approved", "rejected"}
# An external update is only accepted once the package is ready or already submitted.
EXTERNAL_ENTRY_STATUSES = {"ready_for_government_submission", *EXTERNAL_STATUSES}
STUCK_STATUSES = {"ready_for_government_submission", "submitted_to_government", "under_government_review", "query_raised"}


def _load_profile(supabase, user_id: str) -> dict[str, Any]:
    response = supabase.table("user_profiles").select(",".join(PROFILE_FIELDS)).eq(
        "user_id", user_id
    ).maybe_single().execute()
    data = safe_data(response)
    if not data:
        raise HTTPException(status_code=404, detail="User profile not found")
    return data


def _load_scheme(supabase, scheme_id: str) -> dict[str, Any]:
    response = supabase.table("schemes").select(
        "id,name,ministry,category,description,benefits_summary,eligibility_summary,application_url"
    ).eq("id", scheme_id).eq("is_active", True).maybe_single().execute()
    data = safe_data(response)
    if not data:
        raise HTTPException(status_code=404, detail="Active scheme not found")
    return data


def _load_eligibility(supabase, user_id: str, scheme_id: str, check_id: str | None = None) -> dict[str, Any]:
    if check_id:
        check_response = supabase.table("eligibility_checks").select(
            "id,checked_at,submitted_profile"
        ).eq("id", check_id).eq("user_id", user_id).maybe_single().execute()
        check = safe_data(check_response)
        if not check:
            raise HTTPException(status_code=404, detail="Eligibility check not found")
    else:
        checks_response = supabase.table("eligibility_checks").select(
            "id,checked_at,submitted_profile"
        ).eq("user_id", user_id).order("checked_at", desc=True).limit(10).execute()
        check = next(iter(checks_response.data or []), None)

    if not check:
        return {}
    result_response = supabase.table("eligibility_results").select(
        "scheme_id,match_percentage,matched_rules,failed_rules"
    ).eq("check_id", check["id"]).eq("scheme_id", scheme_id).maybe_single().execute()
    result = safe_data(result_response)
    if not result:
        if check_id:
            raise HTTPException(status_code=400, detail="The selected eligibility check has no result for this scheme")
        return {}
    percentage = float(result.get("match_percentage") or 0)
    status = "Eligible" if percentage >= 70 else "Partially Eligible" if percentage >= 40 else "Not Eligible"
    return {
        "check_id": check["id"],
        "checked_at": check.get("checked_at"),
        "status": status,
        "match_percentage": percentage,
        "matched_rules": result.get("matched_rules") or [],
        "failed_rules": result.get("failed_rules") or [],
        "notice": "AidFlow rule-based guidance only; this is not an official eligibility decision.",
    }


def _load_owned_documents(supabase, user_id: str, document_ids: list[str]) -> list[dict[str, Any]]:
    if not document_ids:
        return []
    response = supabase.table("documents").select(
        "*"
    ).eq("user_id", user_id).in_("id", document_ids).execute()
    documents = response.data or []
    if len({doc["id"] for doc in documents}) != len(set(document_ids)):
        raise HTTPException(status_code=400, detail="One or more selected documents are unavailable")
    return documents


def _verification_by_document(
    supabase,
    document_ids: list[str],
    docs_by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    return fetch_ocr_results_by_document_ids(supabase, document_ids, docs_by_id)


def create_application_preview(
    supabase, user_id: str, scheme_id: str, eligibility_check_id: str | None = None
) -> dict[str, Any]:
    profile = _load_profile(supabase, user_id)
    scheme = _load_scheme(supabase, scheme_id)
    eligibility = _load_eligibility(supabase, user_id, scheme_id, eligibility_check_id)
    documents_response = supabase.table("documents").select(
        "*"
    ).eq("user_id", user_id).order("uploaded_at", desc=True).execute()
    documents = documents_response.data or []
    docs_by_id = {doc["id"]: doc for doc in documents if doc.get("id")}
    verifications = _verification_by_document(supabase, list(docs_by_id.keys()), docs_by_id)
    documents = [normalize_document_row(doc, verifications.get(doc["id"])) for doc in documents]
    missing_profile_fields = [
        field for field in PROFILE_FIELDS
        if profile.get(field) is None or profile.get(field) == ""
    ]
    required_documents = get_required_documents(supabase, scheme_id)
    return {
        "scheme": scheme,
        "profile": profile,
        "eligibility": eligibility,
        "documents": documents,
        "document_gap": analyse_document_gap(required_documents, documents),
        "missing_profile_fields": missing_profile_fields,
        "notice": "This review creates an AidFlow application package. It does not submit information to a government portal.",
    }


def submit_application(
    supabase,
    user_id: str,
    scheme_id: str,
    profile_overrides: dict[str, Any],
    document_ids: list[str],
    eligibility_check_id: str | None,
    submission_id: str | None = None,
) -> dict[str, Any]:
    preview = create_application_preview(supabase, user_id, scheme_id, eligibility_check_id)
    try:
        validated_overrides = UserProfileUpdate.model_validate(profile_overrides).model_dump(
            mode="json", exclude_unset=True
        )
    except Exception as error:
        raise HTTPException(status_code=422, detail="Application profile contains invalid fields") from error
    profile_snapshot = {**preview["profile"], **validated_overrides}
    profile_snapshot = {field: profile_snapshot.get(field) for field in PROFILE_FIELDS}
    documents = _load_owned_documents(supabase, user_id, document_ids)
    docs_by_id = {doc["id"]: doc for doc in documents if doc.get("id")}
    verification = _verification_by_document(supabase, list(docs_by_id.keys()), docs_by_id)
    document_snapshots = []
    for document in documents:
        result = verification.get(document["id"], {})
        document = normalize_document_row(document, result)
        if (result.get("authenticity") or {}).get("signal") == "mismatch":
            raise HTTPException(status_code=422, detail="An attached document has conflicting authenticity evidence.")
        document_snapshots.append({
            "id": document["id"],
            "file_name": document["file_name"],
            "file_type": document["file_type"],
            "document_category": document.get("document_category"),
            "status": document["status"],
            "uploaded_at": document.get("uploaded_at"),
            "verification_status": result.get("verification_status") or document.get("verification_status"),
            "confidence_score": result.get("confidence_score"),
            "extracted_fields": result.get("extracted_fields") or {},
            "validation_summary": result.get("validation_summary"),
            "mismatches": result.get("mismatches") or [],
        })

    if not str(profile_snapshot.get("full_name") or "").strip() or not profile_snapshot.get("state"):
        raise HTTPException(status_code=422, detail="Complete the applicant name and state.")
    for doc in document_snapshots:
        if (doc["document_category"] == "photo" and doc["file_type"] in {"image/jpeg", "image/png"}
                and doc["status"] == "completed" and doc["verification_status"] == "needs_review"):
            continue
        if doc["status"] != "completed" or doc["verification_status"] not in {"verified", "preliminary_match"}:
            raise HTTPException(status_code=422, detail="Attach only documents that passed preliminary verification.")
        compared = verify_extracted_document(
            doc["document_category"], doc["extracted_fields"], profile_snapshot, None
        )
        if compared["mismatch_details"] or any(
            comparison["status"] == "missing_profile" for comparison in compared["field_results"].values()
        ):
            raise HTTPException(status_code=422, detail="Attached document conflicts with the application profile or has expired.")
    gap = analyse_document_gap(preview["document_gap"]["requirements"], document_snapshots)
    if gap["blocking"]:
        raise HTTPException(status_code=422, detail="Required documents: " + ", ".join(gap["blocking"]))

    eligibility = preview["eligibility"]
    application_code = f"AF{datetime.now(timezone.utc).year}{secrets.token_hex(3).upper()}"
    package_id = submission_id or str(uuid4())
    try:
        supabase.rpc("save_aidflow_package", {
            "p_id": package_id, "p_owner": user_id, "p_scheme": scheme_id,
            "p_check": eligibility.get("check_id"), "p_code": application_code,
            "p_profile": profile_snapshot, "p_eligibility": eligibility, "p_documents": document_snapshots,
        }).execute()
    except Exception as error:
        if getattr(error, "code", None) in {"23505", "P0002"}:
            raise HTTPException(status_code=409, detail="Conflicting submission. Reopen the application review.") from error
        raise
    return {"id": package_id}


def advance_application(supabase, application_id: str, user_id: str) -> bool:
    """Advance one AidFlow-owned workflow stage when its prerequisites are met."""
    app_response = supabase.table("applications").select(
        "id,user_id,status,scheme_id"
    ).eq("id", application_id).eq("user_id", user_id).maybe_single().execute()
    application = safe_data(app_response)
    if not application:
        return False
    status = application["status"]
    if status in INTERNAL_STAGES:
        next_status, progress, description = INTERNAL_STAGES[status]
    elif status == "ai_document_verification":
        links = supabase.table("application_documents").select(
            "document_snapshot"
        ).eq("application_id", application_id).execute()
        docs = [row["document_snapshot"] for row in links.data or []]
        next_status = "ready_for_government_submission"
        progress = 75
        description = (
            "AidFlow finished its preliminary document checks. Review any warnings and submit the package through the official scheme channel."
            if docs else
            "The AidFlow package is assembled. No documents were attached; confirm the scheme's official document requirements before external submission."
        )
        required = get_required_documents(supabase, application.get("scheme_id")) if application.get("scheme_id") else []
        if required:
            gap = analyse_document_gap(required, docs)
            if gap["blocking"]:
                description += " Still missing or unverified for this scheme: " + ", ".join(gap["blocking"]) + "."
            else:
                description += " All configured mandatory attachments are present. Photographs require visual review."
    else:
        return False

    updated = supabase.table("applications").update({
        "status": next_status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }).eq("id", application_id).eq("user_id", user_id).eq("status", status).execute()
    if not updated.data:
        return False
    existing_event = supabase.table("application_events").select("id").eq(
        "application_id", application_id
    ).eq("status", next_status).maybe_single().execute()
    if not safe_data(existing_event):
        supabase.table("application_events").insert({
            "application_id": application_id,
            "status": next_status,
            "description": description,
            "progress": progress,
        }).execute()
    return True


def progress_application_workflow(supabase, application_id: str, user_id: str) -> None:
    for _ in range(3):
        if not advance_application(supabase, application_id, user_id):
            break


def _serialize_application(supabase, application: dict[str, Any], user_id: str) -> dict[str, Any]:
    links_response = supabase.table("application_documents").select(
        "document_id,document_snapshot"
    ).eq("application_id", application["id"]).execute()
    links = links_response.data or []
    scheme_response = supabase.table("schemes").select("id,name,slug,application_url").eq(
        "id", application["scheme_id"]
    ).maybe_single().execute()
    scheme_data = safe_data(scheme_response)
    events_response = supabase.table("application_events").select(
        "*"
    ).eq("application_id", application["id"]).order("occurred_at").execute()
    return _format_application(application, links, scheme_data, events_response.data or [])


def _format_application(application, links, scheme_data, history):
    documents = []
    for link in links:
        snapshot = link.get("document_snapshot") or {}
        doc_id = link.get("document_id")
        documents.append({
            "id": doc_id or snapshot.get("id", "deleted-document"),
            "document_id": doc_id,
            "file_name": snapshot.get("file_name", "Document"),
            "document_category": snapshot.get("document_category"),
            "status": snapshot.get("status", "deleted"),
            "verification_status": snapshot.get("verification_status"),
            "confidence_score": snapshot.get("confidence_score"),
            "extracted_fields": snapshot.get("extracted_fields", {}),
            "uploaded_at": snapshot.get("uploaded_at"),
        })

    events = sorted(
        history,
        key=lambda event: (str(event.get("occurred_at") or ""), event.get("progress", 0)),
    )
    events = [{**{key: event.get(key) for key in ("status", "description", "progress", "occurred_at", "source")},
               "received_at": (event.get("gmail_details") or {}).get("received_at")} for event in events]
    progress = next((e["progress"] for e in reversed(events) if e["status"] == application["status"]), 0)
    return {
        **application,
        "scheme_slug": (scheme_data or {}).get("slug"),
        "application_url": (scheme_data or {}).get("application_url"),
        "scheme_name": (scheme_data or {}).get("name", "Scheme"),
        "progress": progress,
        "documents": documents,
        "timeline": events,
        "external_stages": _pending_external_stages(application["status"]),
    }


def _pending_external_stages(status: str) -> list[dict[str, Any]]:
    """Stages that have not happened yet, so the timeline shows what is still ahead."""
    reviewed = {"under_government_review", "query_raised", *TERMINAL_STATUSES}
    stages = []
    if status not in EXTERNAL_STATUSES:
        stages.append({
            "status": "not_started",
            "title": "Submit through the official channel",
            "description": "Submit the package on the scheme's official portal, then record the acknowledgement number here.",
            "occurred_at": None,
            "progress": 0,
        })
    if status not in reviewed:
        stages.append({
            "status": "not_started",
            "title": "Government review",
            "description": "Connected Gmail can track supported communications. Manual reporting is available as a fallback.",
            "occurred_at": None,
            "progress": 0,
        })
    if status not in TERMINAL_STATUSES:
        stages.append({
            "status": "not_started",
            "title": "Government decision (approved or rejected)",
            "description": "The decision is recorded from the department's own message. AidFlow never decides it.",
            "occurred_at": None,
            "progress": 0,
        })
    return stages


def list_applications(supabase, user_id: str, limit: int = 30, *, recent_activity: bool = False) -> list[dict[str, Any]]:
    # Keep the owner filter on the parent and let PostgREST embed its relations.
    fields = ("*,schemes(id,name,slug,application_url),"
              "application_documents(document_id,document_snapshot),"
              "application_events(status,description,progress,occurred_at,source,gmail_details)")

    def load():
        return (supabase.table("applications").select(fields).eq("user_id", user_id)
                .order("updated_at" if recent_activity else "submitted_at", desc=True)
                .limit(limit).execute().data or [])

    rows = load()
    pending = [row for row in rows if row["status"] in {*INTERNAL_STAGES, "ai_document_verification"}]
    for row in pending:
        progress_application_workflow(supabase, row["id"], user_id)
    if pending:
        rows = load()
    return [_format_application(row, row.pop("application_documents", None) or [],
                                row.pop("schemes", None), row.pop("application_events", None) or [])
            for row in rows]


def get_application(supabase, user_id: str, application_id: str) -> dict[str, Any]:
    progress_application_workflow(supabase, application_id, user_id)
    response = supabase.table("applications").select("*").eq(
        "id", application_id
    ).eq("user_id", user_id).maybe_single().execute()
    data = safe_data(response)
    if not data:
        raise HTTPException(status_code=404, detail="Application not found")
    return _serialize_application(supabase, data, user_id)


def refresh_applications_for_document(supabase, user_id: str, document_id: str) -> None:
    links = supabase.table("application_documents").select(
        "application_id"
    ).eq("document_id", document_id).execute()
    for link in links.data or []:
        progress_application_workflow(supabase, link["application_id"], user_id)
