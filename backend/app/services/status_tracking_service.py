"""Post-submission status tracking, deadline reminders, and stuck-application nudges.

AidFlow does not talk to government systems. Status changes come from the user or from
n8n workflows that read the department's own emails or messages.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException

from app.services.application_service import (
    EXTERNAL_ENTRY_STATUSES,
    EXTERNAL_STATUSES,
    STUCK_STATUSES,
    TERMINAL_STATUSES,
)
from app.utils.supabase_client import safe_data


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ─── Recording an external status ───────────────────────────────────────────

def apply_external_status(
    supabase,
    application_id: str,
    new_status: str,
    *,
    user_id: str | None = None,
    acknowledgement_number: str | None = None,
    note: str | None = None,
    source: str = "user",
) -> dict[str, Any]:
    """Record a government-side status on an application and add a timeline event.

    Raises HTTPException(404) when the application is not found (or not owned by user_id),
    422 for an unknown status and 409 when the transition is not allowed.
    """
    if new_status not in EXTERNAL_STATUSES:
        raise HTTPException(status_code=422, detail=f"Unknown status '{new_status}'")

    query = supabase.table("applications").select(
        "id,user_id,scheme_id,status,application_code,acknowledgement_number"
    ).eq("id", application_id)
    if user_id:
        query = query.eq("user_id", user_id)
    application = safe_data(query.maybe_single().execute())
    if not application:
        raise HTTPException(status_code=404, detail="Application not found")

    current = application["status"]
    if current not in EXTERNAL_ENTRY_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="Finish AidFlow's package checks before recording a government status.",
        )
    if current in TERMINAL_STATUSES and new_status != current:
        raise HTTPException(status_code=409, detail="This application already has a final decision.")

    progress, default_description, notification_title = EXTERNAL_STATUSES[new_status]
    description = default_description
    if note and note.strip():
        description = f"{default_description} Note: {note.strip()[:300]}"
    ack = (acknowledgement_number or "").strip()[:40] or None
    now_iso = _now().isoformat()

    update: dict[str, Any] = {
        "status": new_status,
        "updated_at": now_iso,
        "external_status_updated_at": now_iso,
    }
    if ack:
        update["acknowledgement_number"] = ack
    if new_status == "submitted_to_government" and current != new_status:
        update["external_submitted_at"] = now_iso

    changed = current != new_status
    if changed or ack:
        updated = supabase.table("applications").update(update).eq("id", application_id).execute()
        if not updated.data:
            raise HTTPException(status_code=409, detail="Application changed while updating. Please retry.")

    if changed:
        supabase.table("application_events").insert({
            "application_id": application_id,
            "status": new_status,
            "description": description,
            "progress": progress,
            "source": source if source in {"aidflow", "user", "n8n"} else "user",
        }).execute()
        supabase.table("notifications").insert({
            "user_id": application["user_id"],
            "type": "status_update",
            "title": notification_title,
            "message": f"{application.get('application_code', 'Your application')}: {description}",
            "metadata": {
                "application_id": application_id,
                "status": new_status,
                "source": source,
            },
            "is_read": False,
        }).execute()

    return {
        "application_id": application_id,
        "application_code": application.get("application_code"),
        "previous_status": current,
        "status": new_status,
        "changed": changed,
        "acknowledgement_number": ack or application.get("acknowledgement_number"),
    }


def resolve_application(
    supabase,
    *,
    application_code: str | None = None,
    acknowledgement_number: str | None = None,
    user_id: str | None = None,
    scheme_id: str | None = None,
) -> dict[str, Any] | None:
    """Find the application a message refers to. Most specific identifier wins."""
    columns = "id,user_id,scheme_id,status,application_code,acknowledgement_number"
    if application_code:
        query = supabase.table("applications").select(columns).eq("application_code", application_code.upper())
        if user_id:
            query = query.eq("user_id", user_id)
        found = safe_data(query.maybe_single().execute())
        if found:
            return found
    if acknowledgement_number:
        query = supabase.table("applications").select(columns).eq(
            "acknowledgement_number", acknowledgement_number.upper()
        )
        if user_id:
            query = query.eq("user_id", user_id)
        found = safe_data(query.maybe_single().execute())
        if found:
            return found
    if user_id and scheme_id:
        response = supabase.table("applications").select(columns).eq("user_id", user_id).eq(
            "scheme_id", scheme_id
        ).order("submitted_at", desc=True).limit(1).execute()
        rows = response.data or []
        if rows:
            return rows[0]
    return None


# ─── Reminders and nudges for n8n ───────────────────────────────────────────

def _user_contact(supabase, user_id: str) -> dict[str, Any]:
    """Return {email, full_name}. Email comes from Supabase Auth; failures return None."""
    email = None
    try:
        auth_user = supabase.auth.admin.get_user_by_id(user_id)
        email = getattr(getattr(auth_user, "user", None), "email", None)
    except Exception:
        email = None
    profile = safe_data(
        supabase.table("user_profiles").select("full_name").eq("user_id", user_id).maybe_single().execute()
    ) or {}
    return {"email": email, "full_name": profile.get("full_name")}


def list_due_reminders(supabase, days: int = 7, today: date | None = None) -> list[dict[str, Any]]:
    """Unfinished checklist items due within `days` (or overdue), grouped per user."""
    today = today or _now().date()
    end = (today + timedelta(days=days)).isoformat()
    items = supabase.table("checklist_items").select(
        "id,checklist_id,title,due_date"
    ).eq("is_completed", False).lte("due_date", end).limit(500).execute().data or []
    items = [item for item in items if item.get("due_date")]
    if not items:
        return []

    checklist_ids = sorted({item["checklist_id"] for item in items})
    checklists = {
        row["id"]: row
        for row in (supabase.table("checklists").select("id,user_id,scheme_id,status").in_(
            "id", checklist_ids
        ).execute().data or [])
        if row.get("status", "active") == "active"
    }
    scheme_ids = sorted({row["scheme_id"] for row in checklists.values() if row.get("scheme_id")})
    schemes = {
        row["id"]: row.get("name", "Scheme")
        for row in (supabase.table("schemes").select("id,name").in_("id", scheme_ids).execute().data or [])
    } if scheme_ids else {}

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in sorted(items, key=lambda row: str(row["due_date"])):
        checklist = checklists.get(item["checklist_id"])
        if not checklist:
            continue
        due = date.fromisoformat(str(item["due_date"])[:10])
        grouped.setdefault(checklist["user_id"], []).append({
            "title": item["title"],
            "due_date": due.isoformat(),
            "days_left": (due - today).days,
            "scheme_name": schemes.get(checklist.get("scheme_id"), "Scheme"),
        })

    reminders = []
    for user_id, user_items in grouped.items():
        contact = _user_contact(supabase, user_id)
        if not contact["email"]:
            continue
        reminders.append({
            "user_id": user_id,
            "email": contact["email"],
            "full_name": contact["full_name"],
            "items_count": len(user_items),
            "items": user_items,
        })
    return reminders


def list_stuck_applications(
    supabase,
    stale_days: int = 7,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Applications with no update for `stale_days` that have not been nudged since then."""
    now = now or _now()
    cutoff = now - timedelta(days=stale_days)
    rows = supabase.table("applications").select(
        "id,user_id,scheme_id,status,application_code,acknowledgement_number,updated_at,last_nudged_at"
    ).in_("status", sorted(STUCK_STATUSES)).lte("updated_at", cutoff.isoformat()).limit(200).execute().data or []

    scheme_ids = sorted({row["scheme_id"] for row in rows})
    schemes = {
        row["id"]: row
        for row in (supabase.table("schemes").select("id,name,application_url").in_(
            "id", scheme_ids
        ).execute().data or [])
    } if scheme_ids else {}

    stuck = []
    for row in rows:
        updated = _parse_timestamp(row.get("updated_at"))
        nudged = _parse_timestamp(row.get("last_nudged_at"))
        if not updated or updated > cutoff:
            continue
        if nudged and nudged > cutoff:
            continue
        contact = _user_contact(supabase, row["user_id"])
        if not contact["email"]:
            continue
        scheme = schemes.get(row["scheme_id"], {})
        status = row["status"]
        stuck.append({
            "application_id": row["id"],
            "application_code": row["application_code"],
            "user_id": row["user_id"],
            "email": contact["email"],
            "full_name": contact["full_name"],
            "scheme_name": scheme.get("name", "Scheme"),
            "application_url": scheme.get("application_url"),
            "status": status,
            "acknowledgement_number": row.get("acknowledgement_number"),
            "days_since_update": (now - updated).days,
            "suggested_action": _suggested_action(status),
        })
    return stuck


def _suggested_action(status: str) -> str:
    return {
        "ready_for_government_submission": "Submit the package on the official portal and record the acknowledgement number in AidFlow.",
        "submitted_to_government": "Check the application status on the official portal using your acknowledgement number.",
        "under_government_review": "Check the portal for updates, or contact the department helpline if the delay continues.",
        "query_raised": "Respond to the department's query. Unanswered queries often lead to rejection.",
    }.get(status, "Open AidFlow to review the application.")


def get_application_state(supabase, application_id: str, stale_days: int = 7, now: datetime | None = None) -> dict[str, Any]:
    """Small state view used by the n8n Wait chain to decide on a second nudge."""
    now = now or _now()
    row = safe_data(supabase.table("applications").select(
        "id,status,updated_at,last_nudged_at"
    ).eq("id", application_id).maybe_single().execute())
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    updated = _parse_timestamp(row.get("updated_at")) or now
    days = (now - updated).days
    return {
        "application_id": application_id,
        "status": row["status"],
        "days_since_update": days,
        "still_stuck": row["status"] in STUCK_STATUSES and days >= stale_days,
    }


def record_nudge(supabase, application_id: str, channel: str = "email") -> dict[str, Any]:
    """Mark a nudge as sent and leave an in-app notification."""
    row = safe_data(supabase.table("applications").select(
        "id,user_id,application_code,status"
    ).eq("id", application_id).maybe_single().execute())
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    supabase.table("applications").update({
        "last_nudged_at": _now().isoformat(),
    }).eq("id", application_id).execute()
    supabase.table("notifications").insert({
        "user_id": row["user_id"],
        "type": "reminder",
        "title": "Application needs attention",
        "message": f"We sent you a {channel} nudge about {row['application_code']}. {_suggested_action(row['status'])}",
        "metadata": {"application_id": application_id, "channel": channel},
        "is_read": False,
    }).execute()
    return {"application_id": application_id, "status": row["status"]}
