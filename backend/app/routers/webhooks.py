"""
AidFlow AI - Webhooks Router
Endpoints for n8n to communicate with the backend.

Every endpoint requires the shared secret in the `x-n8n-secret` header.
"""

import hmac
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status, Header, Query
from pydantic import BaseModel, Field
from app.config import get_settings
from app.services.application_service import EXTERNAL_STATUSES
from app.services.status_parser import parse_status_message
from app.services.status_tracking_service import (
    apply_external_status,
    get_application_state,
    list_due_reminders,
    list_stuck_applications,
    record_nudge,
    resolve_application,
)
from app.utils.supabase_client import get_supabase_client, safe_data

router = APIRouter()


def verify_n8n_webhook(x_n8n_secret: str = Header(None)):
    """Verify the webhook secret from n8n."""
    settings = get_settings()
    if (
        not settings.N8N_WEBHOOK_SECRET
        or not x_n8n_secret
        or not hmac.compare_digest(x_n8n_secret, settings.N8N_WEBHOOK_SECRET)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook secret",
        )
    return True


# ─── Reminders ──────────────────────────────────────────────────────────────

@router.get("/n8n/due-reminders")
async def n8n_due_reminders(
    days: int = Query(7, ge=1, le=60),
    authorized: bool = Depends(verify_n8n_webhook),
):
    """Users with unfinished checklist items due soon, ready for the reminder email."""
    reminders = list_due_reminders(get_supabase_client(), days=days)
    return {"reminders": reminders, "total": len(reminders)}


class ReminderWebhookPayload(BaseModel):
    user_id: str
    items_count: int


@router.post("/n8n/reminder-sent")
async def n8n_reminder_sent(
    payload: ReminderWebhookPayload,
    authorized: bool = Depends(verify_n8n_webhook),
):
    """Callback from n8n after a reminder email is sent."""
    supabase = get_supabase_client()

    supabase.table("notifications").insert({
        "user_id": payload.user_id,
        "type": "reminder",
        "title": "Upcoming Deadlines Reminder",
        "message": f"We sent you an email reminder about {payload.items_count} upcoming checklist items.",
        "is_read": False,
    }).execute()

    return {"status": "success"}


# ─── Status updates ─────────────────────────────────────────────────────────

class StatusUpdatePayload(BaseModel):
    event_id: str | None = Field(default=None, min_length=1, max_length=300)
    occurred_at: datetime | None = None
    user_id: str
    scheme_id: str
    new_status: str
    application_code: str | None = None
    acknowledgement_number: str | None = None
    note: str | None = Field(default=None, max_length=300)


@router.post("/n8n/status-update")
async def n8n_status_update(
    payload: StatusUpdatePayload,
    authorized: bool = Depends(verify_n8n_webhook),
):
    """Callback from n8n when an external application status changes.

    Known statuses update the application and its timeline. Unknown wording still creates
    a notification so nothing is silently dropped.
    """
    supabase = get_supabase_client()
    applied = False
    application_id = None
    reason = None

    if payload.new_status in EXTERNAL_STATUSES:
        application = resolve_application(
            supabase,
            application_code=payload.application_code,
            acknowledgement_number=payload.acknowledgement_number,
            user_id=payload.user_id,
            scheme_id=payload.scheme_id,
        )
        if not application or application["user_id"] != payload.user_id:
            reason = "No matching application for this user"
        else:
            try:
                result = apply_external_status(
                    supabase,
                    application["id"],
                    payload.new_status,
                    user_id=payload.user_id,
                    acknowledgement_number=payload.acknowledgement_number,
                    note=payload.note,
                    source="n8n",
                    event_key=payload.event_id,
                    occurred_at=payload.occurred_at,
                )
                applied, application_id = True, result["application_id"]
            except HTTPException as error:
                # n8n should not retry a transition that can never succeed.
                reason = str(error.detail)

    if not applied and payload.new_status not in EXTERNAL_STATUSES:
        scheme_response = supabase.table("schemes").select("name").eq("id", payload.scheme_id).maybe_single().execute()
        scheme_data = safe_data(scheme_response)
        scheme_name = scheme_data["name"] if scheme_data else "a scheme"
        supabase.table("notifications").insert({
            "user_id": payload.user_id,
            "type": "status_update",
            "title": "Unapplied status message",
            "message": f"Incoming message for {scheme_name} requires review. No status change was recorded.",
            "metadata": {"scheme_id": payload.scheme_id, "status": payload.new_status},
            "is_read": False,
        }).execute()

    return {"status": "success", "applied": applied, "application_id": application_id, "reason": reason}


class ParseStatusPayload(BaseModel):
    event_id: str | None = Field(default=None, min_length=1, max_length=300)
    occurred_at: datetime | None = None
    text: str = Field(min_length=1, max_length=20000)
    subject: str | None = Field(default=None, max_length=500)
    user_id: str | None = None
    scheme_id: str | None = None


@router.post("/n8n/parse-status")
async def n8n_parse_status(
    payload: ParseStatusPayload,
    authorized: bool = Depends(verify_n8n_webhook),
):
    """Read a portal email or message, work out the status, and update the matching application.

    An AidFlow application code or an acknowledgement number in the text identifies the
    application. user_id + scheme_id can be supplied as a fallback.
    """
    parsed = parse_status_message(payload.text, payload.subject)
    result = {**parsed, "applied": False, "application_id": None, "reason": None}
    if not parsed["status"]:
        result["reason"] = "No status wording recognised"
        return result

    supabase = get_supabase_client()
    application = resolve_application(
        supabase,
        application_code=parsed["application_code"],
        acknowledgement_number=parsed["acknowledgement_number"],
        user_id=payload.user_id,
        scheme_id=payload.scheme_id,
    )
    if not application:
        result["reason"] = "No matching application found"
        return result

    sandbox = (payload.subject or "").strip() == "[AidFlow sandbox]"
    if sandbox and (parsed["status"] != "under_government_review" or
                    application.get("acknowledgement_number") != "DEMO-" + application["application_code"]):
        result["reason"] = "Sandbox events require the matching demo reference and under-review status."
        return result
    try:
        applied = apply_external_status(
            supabase,
            application["id"],
            parsed["status"],
            acknowledgement_number=parsed["acknowledgement_number"],
            note="Sandbox test event (synthetic status)" if sandbox else f"Detected from message: \"{parsed['matched_phrase']}\"",
            source="n8n",
            event_key=payload.event_id,
            occurred_at=payload.occurred_at,
        )
    except HTTPException as error:
        result["reason"] = str(error.detail)
        return result
    result.update(applied=True, application_id=applied["application_id"], changed=applied["changed"])
    return result


# ─── Stuck applications ─────────────────────────────────────────────────────

@router.get("/n8n/stuck-applications")
async def n8n_stuck_applications(
    stale_days: int = Query(7, ge=1, le=90),
    authorized: bool = Depends(verify_n8n_webhook),
):
    """Applications with no movement for `stale_days`, for the nudge workflow."""
    stuck = list_stuck_applications(get_supabase_client(), stale_days=stale_days)
    return {"applications": stuck, "total": len(stuck)}


@router.get("/n8n/applications/{application_id}/state")
async def n8n_application_state(
    application_id: str,
    stale_days: int = Query(7, ge=1, le=90),
    authorized: bool = Depends(verify_n8n_webhook),
):
    """Current status, used by the Wait chain before sending a second nudge."""
    return get_application_state(get_supabase_client(), application_id, stale_days=stale_days)


class NudgeSentPayload(BaseModel):
    application_id: str
    channel: str = Field(default="email", max_length=20)


@router.post("/n8n/nudge-sent")
async def n8n_nudge_sent(
    payload: NudgeSentPayload,
    authorized: bool = Depends(verify_n8n_webhook),
):
    """Callback from n8n after a nudge was sent."""
    record_nudge(get_supabase_client(), payload.application_id, payload.channel)
    return {"status": "success"}
