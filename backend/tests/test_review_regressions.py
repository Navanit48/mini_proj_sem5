from datetime import date

import pytest

from app.services.application_service import get_application, submit_application
from app.services.document_verifier import verify_extracted_document
from app.services.ocr_service import _sanitize_raw_text, ground_fields
from app.services.required_documents import analyse_document_gap
from app.services.status_parser import parse_status_message
from app.services.status_tracking_service import resolve_application
from app.utils.ocr_compat import normalize_ocr_result
from test_application_service import FakeSupabase


@pytest.mark.parametrize("kind,fields,profile", [
    ("photo", {}, {}),
    ("aadhaar", {"masked_id": "XXXX-XXXX-1234"}, {}),
    ("income_certificate", {"name": "Mira Demo"}, {"full_name": "Mira Demo"}),
    ("income_certificate", {"name": "Mira Demo", "annual_income": 100}, {}),
    ("bank_passbook", {"name": "Mira Demo"}, {"full_name": "Mira Demo"}),
])
def test_missing_comparison_cannot_verify(kind, fields, profile):
    assert verify_extracted_document(kind, fields, profile, 0.99)["verification_status"] == "needs_review"


def test_identifier_masking_on_other_document_types():
    assert _sanitize_raw_text("ID 1234 5678 9012", "bank_passbook") == "ID XXXX-XXXX-9012"


def test_extractor_discards_unsupported_model_fields():
    fields = ground_fields({"name": "Mira Demo", "annual_income": 900000}, "Income Certificate\nName: Mira Demo", "income_certificate")
    assert fields == {"name": "Mira Demo", "annual_income": None}


def test_native_text_does_not_report_a_measured_confidence():
    row = normalize_ocr_result({"confidence": 0}, {"warnings": ["Native PDF text extracted directly. OCR confidence is unavailable."]})
    assert row["confidence_score"] is None


def test_gap_prefers_current_document_and_rechecks_expiry():
    requirement = [{"doc_type": "income_certificate", "max_age_months": 12, "is_mandatory": True}]
    base = {"document_category": "income_certificate", "status": "completed", "verification_status": "verified"}
    valid = {**base, "id": "current", "extracted_fields": {"issue_date": "2026-11-01"}}
    docs = [{**base, "id": "unknown"}, {**valid, "id": "expired", "extracted_fields": {"valid_till": "2020-01-01"}}, valid]
    assert analyse_document_gap(requirement, docs, date(2026, 12, 1))["requirements"][0]["document_id"] == "current"
    assert not analyse_document_gap(requirement, docs[:1], date(2026, 12, 1))["complete"]


def test_unmatched_identifiers_cannot_fall_back_to_same_scheme():
    db = FakeSupabase("owner")
    db.rows["applications"] = [{"id": "one", "user_id": "owner", "scheme_id": "scheme", "application_code": "AF2026AAAAAA"}]
    assert resolve_application(db, user_id="owner", scheme_id="scheme", application_code="AF2026BBBBBB") is None
    db.rows["applications"].append({**db.rows["applications"][0], "id": "two"})
    assert resolve_application(db, user_id="owner", scheme_id="scheme") is None


def test_saved_attachment_fields_survive_reverification():
    db = FakeSupabase("owner")
    app = submit_application(db, "owner", "scheme-1", {}, ["doc-1"], "check-1")
    db.rows["ocr_results"][0]["extracted_fields"] = {"annual_income": 999}
    doc = get_application(db, "owner", app["id"])["documents"][0]
    assert doc["extracted_fields"]["annual_income"] == 180000


@pytest.mark.parametrize("text", ["If approved, funds will arrive.", "Congratulations on registration for our newsletter.", "Not yet approved.", "Documents accepted. Application under review.", "Application was not rejected."])
def test_conditional_or_promotional_messages_do_not_create_decisions(text):
    assert parse_status_message(text)["status"] not in {"approved", "rejected"}


def test_submission_rechecks_income_against_changed_snapshot():
    from fastapi import HTTPException
    db = FakeSupabase("owner")
    with pytest.raises(HTTPException) as exc:
        submit_application(db, "owner", "scheme-1", {"annual_income": 500}, ["doc-1"], "check-1")
    assert exc.value.status_code == 422
    assert not db.rows.get("applications")


def test_document_expires_the_day_after_calendar_month_limit():
    doc = {"document_category": "income_certificate", "verification_status": "verified",
           "status": "completed", "extracted_fields": {"issue_date": "2025-01-31"}}
    req = [{"doc_type": "income_certificate", "max_age_months": 1}]
    assert analyse_document_gap(req, [doc], date(2025, 2, 28))["complete"]
    assert analyse_document_gap(req, [doc], date(2025, 3, 1))["blocking"]


def test_poll_expires_interrupted_job_and_preserves_ownership():
    from app.routers.documents import _expire_interrupted_job
    from tests.fake_supabase import FakeSupabase as MemoryDatabase
    old = {"id": "doc", "user_id": "owner", "status": "processing", "verification_started_at": "2020-01-01T00:00:00Z"}
    other = {**old, "id": "other", "user_id": "second"}
    db = MemoryDatabase({"documents": [old, other]})
    assert _expire_interrupted_job(db, old)["status"] == "failed"
    assert other["status"] == "processing"


def test_legacy_exam_document_fails_aadhaar_requirement():
    from app.utils.ocr_compat import normalize_document_row, normalize_ocr_result

    doc = {"id": "demo", "file_name": "identity.pdf", "document_category": "aadhaar",
           "status": "completed", "verification_status": "preliminary_match"}
    result = normalize_ocr_result({"raw_text": "Examination centre · bring Aadhaar XXXX-XXXX-1234"}, doc)
    current = normalize_document_row(doc, result)
    assert result["verification_status"] == current["verification_status"] == "needs_review"
    gap = analyse_document_gap([{"doc_type": "aadhaar"}], [current])
    assert gap["requirements"][0]["status"] == "needs_review"
