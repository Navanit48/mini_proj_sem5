"""One lightweight polling thread per API process. PostgreSQL fences each account."""
import logging
import random
import re
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx

from app.config import get_settings
from app.services.application_service import EXTERNAL_STATUSES
from app.services.gmail_client import Google, GoogleFailure, configured, digest
from app.services.gmail_parser import Finding, extract, headers, receipt_time, sender_matches
from app.services.gmail_sources import sources
from app.utils.supabase_client import get_supabase_client

log = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc)


def pages(google, token, path, params, heartbeat):
    page = None
    visited = set()
    while True:
        heartbeat()
        data = google.get(token, path, {**params, **({"pageToken": page} if page else {})})
        yield data
        page = data.get("nextPageToken")
        if not page:
            return
        if page in visited:
            raise GoogleFailure("pagination_error")
        visited.add(page)


def ingest(db, conn, finding, *, review=None, application=None, create=False):
    progress, _, title = EXTERNAL_STATUSES.get(finding.status, (0, "", "Application email"))
    if finding.verification == "sandbox":
        title = "Sandbox · " + title
    return db.rpc("gmail_ingest", {
        "p_connection": conn["id"], "p_owner": conn["user_id"], "p_lease": conn.get("lease"),
        "p_finding": finding.model_dump(mode="json"), "p_progress": progress, "p_title": title,
        "p_review": review, "p_application": application, "p_create": create,
    }).execute().data


def mime_structure(depth=6):
    fields = "mimeType,filename,body/attachmentId"
    return fields + (",parts(" + mime_structure(depth - 1) + ")" if depth else "")


def inline_text_only(part):
    if part.get("filename") or part.get("body", {}).get("attachmentId"):
        return False
    if part.get("mimeType", "") in {"text/plain", "text/html"}:
        return True
    children = part.get("parts") or []
    return bool(children) and part.get("mimeType", "").startswith("multipart/") and all(
        inline_text_only(child) for child in children
    )


def internship_references(db, owner):
    # MeitY documents offer emails. Limit discovery to explicitly linked reference
    # numbers in the historically documented family. Only read matching subjects.
    result = set()
    start = 0
    while True:
        rows = db.table("applications").select("id,acknowledgement_number,schemes!inner(slug)").eq(
            "user_id", owner).eq("schemes.slug", "digital-india-internship").ilike(
            "acknowledgement_number", "IMEITY-%").order("id").range(start, start + 99).execute().data
        result.update(ref for row in rows if re.fullmatch(r"IMEITY-[0-9]{4}-[0-9]{3,8}",
                      ref := row["acknowledgement_number"].upper()))
        if len(rows) < 100:
            return sorted(result)
        start += len(rows)


def candidate_ids(db, google, conn, token, query, changed, heartbeat):
    for page in pages(google, token, "messages", {
        "q": query, "maxResults": 50, "fields": "nextPageToken,messages/id",
    }, heartbeat):
        ids = [item["id"] for item in page.get("messages", []) if changed is None or item["id"] in changed]
        if ids:
            done = {r["message_id"] for r in db.table("gmail_messages").select("message_id")
                    .eq("connection_id", conn["id"]).in_("message_id", ids).execute().data}
            yield from (mid for mid in ids if mid not in done)


def synchronize(db, google, conn, token, rules, heartbeat, watched=()):
    # Capture the checkpoint before listing. Deliveries during this scan are replayed safely.
    started = now()
    profile = google.get(token, "profile", {"fields": "emailAddress,historyId"})
    if profile["emailAddress"].lower() != conn["email"]:
        raise GoogleFailure("reconnect")
    checkpoint = profile["historyId"]
    changed = None
    previous = conn["history_id"]
    if conn.get("cursor_at") and datetime.fromisoformat(conn["cursor_at"]) < started - timedelta(days=1):
        previous = None  # Reconcile delayed search indexing once per day.
    if previous == checkpoint:
        return checkpoint, None
    if previous:
        changed = set()
        try:
            for data in pages(google, token, "history", {
                "startHistoryId": previous, "historyTypes": "messageAdded",
                "fields": "nextPageToken,history/messagesAdded/message/id", "maxResults": 500,
            }, heartbeat):
                changed.update(add["message"]["id"] for h in data.get("history", [])
                               for add in h.get("messagesAdded", []))
                if len(changed) > 5000:
                    changed = None
                    break
        except GoogleFailure as exc:
            if exc.kind != "missing":
                raise
            changed = None  # Expired Gmail history. Repeat only the bounded, targeted scan.
    if changed == set():
        return checkpoint, None
    for rule in rules:
        query = f'from:{rule.sender} subject:"{rule.subject}" after:{int((started-timedelta(days=30)).timestamp())} -in:sent -in:drafts'
        for mid in candidate_ids(db, google, conn, token, query, changed, heartbeat):
            heartbeat()
            try:
                meta = google.get(token, "messages/" + mid, {
                    "format": "metadata", "metadataHeaders": ["From", "Subject", "Received", "Authentication-Results"],
                    "fields": "id,internalDate,sizeEstimate,labelIds,payload/headers",
                })
                if set(meta.get("labelIds", [])) & {"SPAM", "TRASH", "SENT", "DRAFT"}:
                    continue
                payload = meta.get("payload", {})
                if headers(payload, "Subject") != [rule.subject]:
                    continue
                finding = extract(meta, rule)
                if sender_matches(payload, rule) and finding.verification != "unverified" and 0 < (meta.get("sizeEstimate") or 0) <= 100_000:
                    structure = google.get(token, "messages/" + mid, {
                        "format": "full", "fields": "payload(" + mime_structure() + ")",
                    })
                    if inline_text_only(structure["payload"]):
                        full = google.get(token, "messages/" + mid, {"format": "full", "fields": "id,internalDate,payload"})
                        finding = extract(full, rule)
                    else:
                        finding.evidence = "Attachment or unsupported MIME structure. Review in Gmail."
            except GoogleFailure as exc:
                if exc.kind == "missing":  # Removed between list and get.
                    continue
                raise
            if ingest(db, conn, finding) == "lease_lost":
                raise GoogleFailure("lease_lost")
    for start in range(0, len(watched), 10):
        refs = watched[start:start + 10]
        terms = " ".join('subject:"' + ref + '"' for ref in refs)
        query = f'subject:internship {{{terms}}} newer_than:30d -in:sent -in:drafts'
        for mid in candidate_ids(db, google, conn, token, query, changed, heartbeat):
            heartbeat()
            try:
                meta = google.get(token, "messages/" + mid, {"format": "metadata", "metadataHeaders": "Subject",
                    "fields": "id,internalDate,labelIds,payload/headers"})
            except GoogleFailure as exc:
                if exc.kind == "missing":
                    continue
                raise
            if set(meta.get("labelIds", [])) & {"SPAM", "TRASH", "SENT", "DRAFT"}:
                continue
            subject = " ".join(headers(meta.get("payload", {}), "Subject")).upper()
            exact = [ref for ref in refs if re.search(r"(?<![A-Z0-9/-])" + re.escape(ref) + r"(?![A-Z0-9/-])", subject)]
            if not exact or "INTERNSHIP" not in subject:
                continue
            finding = Finding(message_id=mid, received_at=receipt_time(meta),
                              sender="unverified", scheme="digital-india-internship",
                              reference=exact[0] if len(exact) == 1 else None,
                              evidence="Linked internship reference in subject. Check the original email and official tracker.")
            if ingest(db, conn, finding) == "lease_lost":
                raise GoogleFailure("lease_lost")
    return checkpoint, started if changed is None else None


def run_one(db, google, settings, owner=None, stop=None):
    lease = str(uuid4())
    rows = db.rpc("gmail_claim", {"p_lease": lease, "p_owner": owner}).execute().data
    if not rows:
        return False
    conn = dict(rows[0])
    def save(values):
        return db.table("gmail_connections").update(values).eq("id", conn["id"]).eq("lease", lease).execute().data

    def heartbeat():
        if stop is not None and stop.is_set():
            raise GoogleFailure("interrupted")
        if not save({"lease_until": (now() + timedelta(seconds=120)).isoformat()}):
            raise GoogleFailure("lease_lost")

    try:
        heartbeat()
        rules = sources(settings)
        watched = internship_references(db, conn["user_id"])
        if not rules and not watched:
            raise GoogleFailure("no_sources")
        fingerprint = digest("|".join([*(rule.model_dump_json() for rule in rules), *watched]))
        if conn.get("rules_hash") != fingerprint:
            conn["history_id"] = None
        for attempt in range(2):
            token, rotated = google.access(conn["credential"], force=bool(attempt))
            if rotated:
                if not save({"credential": rotated}):
                    raise GoogleFailure("lease_lost")
                conn["credential"] = rotated
            try:
                checkpoint, started = synchronize(db, google, conn, token, rules, heartbeat, watched)
                break
            except GoogleFailure as exc:
                if exc.kind != "unauthorized" or attempt:
                    raise
        for row in db.rpc("gmail_pending", {"p_connection": conn["id"], "p_lease": lease}).execute().data:
            heartbeat()
            ingest(db, conn, Finding.model_validate(row["finding"]), review=row["id"])
        db.table("gmail_messages").delete().eq("connection_id", conn["id"]).lt(
            "recorded_at", (now() - timedelta(days=35)).isoformat()).execute()
        db.table("gmail_oauth_states").delete().lt("expires_at", now().isoformat()).execute()
        delay = max(30, settings.GMAIL_SYNC_INTERVAL_SECONDS)
        values = {"rules_hash": fingerprint, "history_id": checkpoint, "health": "healthy",
                  "last_success": now().isoformat(), "failures": 0}
        if started:
            values["cursor_at"] = started.isoformat()
    except Exception as exc:
        kind = exc.kind if isinstance(exc, GoogleFailure) else "sync_error"
        if kind == "lease_lost":
            return True
        failures = min(conn["failures"] + 1, 12)
        delay = max(getattr(exc, "retry_after", 0), min(3600, 15 * 2 ** failures) + random.randint(0, 10))
        if kind == "no_sources":
            failures, delay = 0, max(30, settings.GMAIL_SYNC_INTERVAL_SECONDS)
        values = {"health": kind, "failures": failures}
        log.warning("Gmail sync deferred (%s)", kind)
    save({**values, "next_run": (now() + timedelta(seconds=delay)).isoformat(), "lease": None, "lease_until": None})
    return True


def worker(stop):
    settings = get_settings()
    if not configured(settings):
        log.warning("Gmail worker needs OAuth configuration")
        return
    with httpx.Client(timeout=12) as http:
        google = Google(http, settings)
        while not stop.is_set():
            try:
                if run_one(get_supabase_client(), google, settings, stop=stop):
                    continue
            except Exception:
                log.warning("Gmail worker database unavailable")
            stop.wait(5)


def start_worker(settings):
    stop = threading.Event()
    thread = threading.Thread(target=worker, args=(stop,), name="gmail-sync", daemon=True)
    if settings.GMAIL_SYNC_ENABLED:
        thread.start()
    return stop, thread

