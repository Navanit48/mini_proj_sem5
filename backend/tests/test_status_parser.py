import pytest

from app.services.status_parser import parse_status_message


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Your application has been approved and the amount will be credited.", "approved"),
        ("We regret to inform you that your application is rejected.", "rejected"),
        ("Your application has not been approved.", "rejected"),
        ("The application cannot be processed because you are not eligible.", "rejected"),
        ("Please resubmit your income certificate. Additional documents are required.", "query_raised"),
        ("Your application is under verification at the district office.", "under_government_review"),
        ("Application received successfully. Thank you for applying.", "submitted_to_government"),
    ],
)
def test_detects_status_wording(text, expected):
    assert parse_status_message(text)["status"] == expected


def test_negative_outcome_beats_positive_word():
    # "not approved" contains "approved" but must be read as a rejection.
    assert parse_status_message("Application was not approved")["status"] == "rejected"


def test_extracts_application_code_and_ack_number():
    result = parse_status_message(
        "Dear applicant, application AF2026A1B2C3 is under review. Acknowledgement No: PMK/2026/778899",
        subject="Status update",
    )
    assert result["application_code"] == "AF2026A1B2C3"
    assert result["acknowledgement_number"] == "PMK/2026/778899"
    assert result["status"] == "under_government_review"
    assert result["confidence"] == "high"


def test_ack_number_ignores_words_without_digits():
    result = parse_status_message("Your application status is approved")
    assert result["acknowledgement_number"] is None
    assert result["confidence"] == "low"


def test_unrecognised_message_has_no_status():
    result = parse_status_message("Newsletter: new schemes launched this month")
    assert result["status"] is None
    assert result["confidence"] == "none"
