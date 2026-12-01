from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.services.status_tracking_service import (
    apply_external_status,
    get_application_state,
    list_due_reminders,
    list_stuck_applications,
    record_nudge,
    resolve_application,
)
from tests.fake_supabase import FakeSupabase

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _app(status="ready_for_government_submission", **extra):
    base = {
        "id": "app-1", "user_id": "user-1", "scheme_id": "scheme-1", "status": status,
        "application_code": "AF2026AAAAAA", "acknowledgement_number": None,
        "updated_at": NOW.isoformat(), "last_nudged_at": None,
    }
    return {**base, **extra}


def _db(application=None, **extra_tables):
    rows = {
        "applications": [application or _app()],
        "application_events": [],
        "notifications": [],
        "schemes": [{"id": "scheme-1", "name": "PM Kisan", "application_url": "https://pmkisan.gov.in"}],
        "user_profiles": [{"user_id": "user-1", "full_name": "Asha Rao"}],
    }
    rows.update(extra_tables)
    return FakeSupabase(rows, emails={"user-1": "asha@example.com"})


def test_status_update_changes_application_timeline_and_notifies():
    db = _db()
    result = apply_external_status(
        db, "app-1", "submitted_to_government", user_id="user-1", acknowledgement_number="pmk778899", source="n8n"
    )
    application = db.rows["applications"][0]
    assert result["changed"] is True
    assert application["status"] == "submitted_to_government"
    assert application["acknowledgement_number"] == "pmk778899"
    assert application["external_submitted_at"]
    assert db.rows["application_events"][0]["source"] == "n8n"
    assert db.rows["application_events"][0]["progress"] == 80
    assert db.rows["notifications"][0]["metadata"]["status"] == "submitted_to_government"


def test_same_status_twice_does_not_duplicate_timeline():
    db = _db(_app("under_government_review"))
    result = apply_external_status(db, "app-1", "under_government_review", user_id="user-1")
    assert result["changed"] is False
    assert db.rows["application_events"] == []
    assert db.rows["notifications"] == []


def test_query_can_be_raised_more_than_once():
    db = _db(_app("under_government_review"))
    apply_external_status(db, "app-1", "query_raised", user_id="user-1")
    apply_external_status(db, "app-1", "under_government_review", user_id="user-1")
    apply_external_status(db, "app-1", "query_raised", user_id="user-1")
    assert [e["status"] for e in db.rows["application_events"]] == [
        "query_raised", "under_government_review", "query_raised",
    ]


def test_cannot_record_status_before_package_is_ready():
    db = _db(_app("ai_document_verification"))
    with pytest.raises(HTTPException) as raised:
        apply_external_status(db, "app-1", "approved", user_id="user-1")
    assert raised.value.status_code == 409


def test_final_decision_cannot_be_reversed():
    db = _db(_app("approved"))
    with pytest.raises(HTTPException) as raised:
        apply_external_status(db, "app-1", "rejected", user_id="user-1")
    assert raised.value.status_code == 409


def test_other_users_application_is_not_found():
    db = _db()
    with pytest.raises(HTTPException) as raised:
        apply_external_status(db, "app-1", "approved", user_id="someone-else")
    assert raised.value.status_code == 404


def test_unknown_status_is_rejected():
    with pytest.raises(HTTPException) as raised:
        apply_external_status(_db(), "app-1", "teleported", user_id="user-1")
    assert raised.value.status_code == 422


def test_resolve_by_code_ack_and_scheme_fallback():
    db = _db(_app("submitted_to_government", acknowledgement_number="ABC123456"))
    assert resolve_application(db, application_code="af2026aaaaaa")["id"] == "app-1"
    assert resolve_application(db, acknowledgement_number="abc123456")["id"] == "app-1"
    assert resolve_application(db, user_id="user-1", scheme_id="scheme-1")["id"] == "app-1"
    assert resolve_application(db, application_code="AF2026ZZZZZZ") is None


def test_stuck_applications_respect_stale_window_and_last_nudge():
    old = (NOW - timedelta(days=10)).isoformat()
    db = _db()
    db.rows["applications"] = [
        _app("under_government_review", id="stale", updated_at=old),
        _app("under_government_review", id="fresh", updated_at=NOW.isoformat()),
        _app("under_government_review", id="nudged", updated_at=old,
             last_nudged_at=(NOW - timedelta(days=2)).isoformat()),
        _app("approved", id="done", updated_at=old),
    ]
    stuck = list_stuck_applications(db, stale_days=7, now=NOW)
    assert [item["application_id"] for item in stuck] == ["stale"]
    assert stuck[0]["email"] == "asha@example.com"
    assert stuck[0]["days_since_update"] == 10
    assert "portal" in stuck[0]["suggested_action"]


def test_application_state_for_wait_chain():
    old = (NOW - timedelta(days=9)).isoformat()
    state = get_application_state(_db(_app("query_raised", updated_at=old)), "app-1", now=NOW)
    assert state["still_stuck"] is True
    state = get_application_state(_db(_app("approved", updated_at=old)), "app-1", now=NOW)
    assert state["still_stuck"] is False


def test_record_nudge_sets_timestamp_and_notification():
    db = _db(_app("query_raised"))
    record_nudge(db, "app-1")
    assert db.rows["applications"][0]["last_nudged_at"]
    assert db.rows["notifications"][0]["type"] == "reminder"
    assert "query" in db.rows["notifications"][0]["message"].lower()


def test_due_reminders_group_items_per_user():
    db = _db(
        checklists=[
            {"id": "cl-1", "user_id": "user-1", "scheme_id": "scheme-1", "status": "active"},
            {"id": "cl-done", "user_id": "user-1", "scheme_id": "scheme-1", "status": "completed"},
        ],
        checklist_items=[
            {"id": "i1", "checklist_id": "cl-1", "title": "Gather documents", "due_date": "2026-12-01", "is_completed": False},
            {"id": "i2", "checklist_id": "cl-1", "title": "Submit", "due_date": "2026-12-05", "is_completed": False},
            {"id": "i3", "checklist_id": "cl-1", "title": "Far away", "due_date": "2027-03-01", "is_completed": False},
            {"id": "i4", "checklist_id": "cl-1", "title": "Already done", "due_date": "2026-12-01", "is_completed": True},
            {"id": "i5", "checklist_id": "cl-done", "title": "Old list", "due_date": "2026-12-01", "is_completed": False},
        ],
    )
    reminders = list_due_reminders(db, days=7, today=date(2026, 11, 29))
    assert len(reminders) == 1
    reminder = reminders[0]
    assert reminder["email"] == "asha@example.com"
    assert reminder["items_count"] == 2
    assert [item["title"] for item in reminder["items"]] == ["Gather documents", "Submit"]
    assert reminder["items"][0]["days_left"] == 2
    assert reminder["items"][0]["scheme_name"] == "PM Kisan"


def test_users_without_email_are_skipped():
    db = _db(
        checklists=[{"id": "cl-1", "user_id": "user-1", "scheme_id": "scheme-1", "status": "active"}],
        checklist_items=[{"id": "i1", "checklist_id": "cl-1", "title": "x", "due_date": "2026-12-01", "is_completed": False}],
    )
    db.emails = {}
    assert list_due_reminders(db, days=7, today=date(2026, 11, 29)) == []
