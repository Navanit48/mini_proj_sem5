from datetime import date

from app.services.required_documents import analyse_document_gap

REQUIREMENTS = [
    {"doc_type": "aadhaar", "is_mandatory": True},
    {"doc_type": "income_certificate", "is_mandatory": True, "max_age_months": 12},
    {"doc_type": "bank_passbook", "is_mandatory": True},
    {"doc_type": "photo", "is_mandatory": False},
]

TODAY = date(2026, 11, 29)


def _doc(doc_type, verification="preliminary_match", status="completed", fields=None, doc_id=None):
    return {
        "id": doc_id or f"doc-{doc_type}",
        "document_category": doc_type,
        "status": status,
        "verification_status": verification,
        "extracted_fields": fields or {},
    }


def _by_type(gap):
    return {item["doc_type"]: item for item in gap["requirements"]}


def test_everything_missing():
    gap = analyse_document_gap(REQUIREMENTS, [], today=TODAY)
    assert gap["completeness_percent"] == 0
    assert gap["complete"] is False
    assert set(gap["blocking"]) == {"Aadhaar card", "Income certificate", "Bank passbook"}
    assert all(item["status"] == "missing" for item in gap["requirements"])


def test_complete_when_all_mandatory_documents_ready():
    docs = [_doc("aadhaar"), _doc("income_certificate", fields={"issue_date": "2026-08-01"}), _doc("bank_passbook")]
    gap = analyse_document_gap(REQUIREMENTS, docs, today=TODAY)
    assert gap["complete"] is True
    assert gap["completeness_percent"] == 100
    assert _by_type(gap)["photo"]["status"] == "missing"  # optional, so it does not block


def test_mismatch_and_processing_are_flagged():
    docs = [
        _doc("aadhaar", verification="mismatch"),
        _doc("income_certificate", status="processing", verification=None),
        _doc("bank_passbook"),
    ]
    gap = analyse_document_gap(REQUIREMENTS, docs, today=TODAY)
    statuses = _by_type(gap)
    assert statuses["aadhaar"]["status"] == "needs_review"
    assert statuses["income_certificate"]["status"] == "processing"
    assert gap["completeness_percent"] == 33
    assert gap["complete"] is False


def test_old_income_certificate_is_expired():
    docs = [
        _doc("aadhaar"),
        _doc("income_certificate", fields={"issue_date": "2025-06-01"}),
        _doc("bank_passbook"),
    ]
    gap = analyse_document_gap(REQUIREMENTS, docs, today=TODAY)
    assert _by_type(gap)["income_certificate"]["status"] == "expired"
    assert "12 months" in _by_type(gap)["income_certificate"]["reason"]


def test_recent_income_certificate_is_accepted():
    docs = [_doc("income_certificate", fields={"issue_date": "2026-05-01"})]
    gap = analyse_document_gap(REQUIREMENTS, docs, today=TODAY)
    assert _by_type(gap)["income_certificate"]["status"] == "ready"


def test_verified_document_preferred_over_failed_duplicate():
    docs = [
        _doc("aadhaar", verification="mismatch", doc_id="bad"),
        _doc("aadhaar", verification="preliminary_match", doc_id="good"),
    ]
    gap = analyse_document_gap(REQUIREMENTS, docs, today=TODAY)
    assert _by_type(gap)["aadhaar"]["document_id"] == "good"
    assert _by_type(gap)["aadhaar"]["status"] == "ready"


def test_scheme_without_configured_requirements():
    gap = analyse_document_gap([], [_doc("aadhaar")], today=TODAY)
    assert gap["configured"] is False
    assert gap["complete"] is True
