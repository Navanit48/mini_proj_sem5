"""Gmail connection is an optional authorization separate from Supabase sign-in."""
import logging
from datetime import timedelta
from uuid import UUID

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from cryptography.fernet import InvalidToken
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from postgrest.exceptions import APIError

from app.config import get_settings
from app.dependencies import get_current_user
from app.runtime import enforce_limit
from app.services.gmail_client import Google, GoogleFailure, begin, configured, digest, seal, unseal
from app.services.gmail_parser import Finding
from app.services.gmail_sources import catalog, sources
from app.services.gmail_worker import ingest, now, run_one
from app.services.status_parser import APPLICATION_CODE_RE
from app.utils.supabase_client import get_supabase_client

class GmailRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def masked(request):
            try:
                return await handler(request)
            except (HTTPException, RequestValidationError):
                raise
            except Exception:
                logging.getLogger(__name__).warning("Gmail operation unavailable")
                raise HTTPException(503, "Gmail storage or configuration is unavailable.") from None
        return masked


class CallbackLogFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            host, method, path, version, status = record.args
            if str(path).startswith("/api/v1/gmail/callback?"):
                record.args = host, method, "/api/v1/gmail/callback", version, status
        return True


logging.getLogger("uvicorn.access").addFilter(CallbackLogFilter())
# httpx info logs include query parameters in PostgREST and Gmail searches.
logging.getLogger("httpx").setLevel(logging.WARNING)
router = APIRouter(route_class=GmailRoute)
COOKIE = "aidflow_gmail_flow"
PATH = "/api/v1/gmail"


def provider():
    with httpx.Client(timeout=12) as http:
        yield Google(http, get_settings())


def ready(settings):
    if not configured(settings):
        raise HTTPException(503, "Gmail OAuth is not configured on this backend.")


def binding(request):
    parts = request.cookies.get(COOKIE, "").split(".")
    if len(parts) != 2 or not all(32 <= len(p) <= 100 for p in parts):
        raise HTTPException(400, "Gmail authorization expired. Connect again.")
    return parts


def cookie(response, settings, value="", age=0):
    response.set_cookie(COOKIE, value, max_age=age, path=PATH, httponly=True,
                        secure=settings.GOOGLE_REDIRECT_URI.lower().startswith("https:"), samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"


def connection(db, owner, columns):
    rows = db.table("gmail_connections").select(columns).eq("user_id", owner).limit(1).execute().data
    return rows[0] if rows else None


@router.get("")
def status(user=Depends(get_current_user), db=Depends(get_supabase_client), settings=Depends(get_settings)):
    rules = sources(settings)
    available = configured(settings)
    result = {"configured": available, "automatic": settings.GMAIL_SYNC_ENABLED and available,
              "interval_seconds": max(30, settings.GMAIL_SYNC_INTERVAL_SECONDS), "sources": catalog(rules),
              "sandbox_scheme": next((r.scheme for r in rules if r.kind == "sandbox"), None),
              "connection": None, "reviews": []}
    try:
        conn = connection(db, user.id, "id,email,health,last_success")
    except APIError as exc:
        if not available and exc.code in {"PGRST205", "42P01"}:
            return result
        raise HTTPException(503, "Gmail connection storage is unavailable.") from None
    if conn:
        result["connection"] = {k: conn[k] for k in ("email", "health", "last_success")}
        rows = db.table("gmail_messages").select("id,disposition,finding").eq(
            "connection_id", conn["id"]).in_("disposition", ["suggestion", "review", "unmatched"]).order("id").limit(50).execute().data
        result["reviews"] = [{**{k: row["finding"].get(k) for k in ("scheme", "reference", "status", "evidence", "verification", "received_at")},
                              "id": row["id"], "disposition": row["disposition"]} for row in rows]
    return result


@router.post("/authorize")
def authorize(response: Response, user=Depends(get_current_user), db=Depends(get_supabase_client), settings=Depends(get_settings)):
    ready(settings)
    enforce_limit(f"gmail-authorize:{user.id}", 10)
    db.table("gmail_oauth_states").delete().lt("expires_at", now().isoformat()).execute()
    state, nonce, verifier, url = begin(settings)
    db.table("gmail_oauth_states").upsert({
        "user_id": user.id, "state_hash": digest(state), "binding_hash": digest(nonce),
        "verifier": seal(settings, verifier), "code_cipher": None, "expires_at": (now()+timedelta(minutes=10)).isoformat(),
    }, on_conflict="user_id").execute()
    cookie(response, settings, state + "." + nonce, 600)
    return {"authorization_url": url}


@router.get("/callback")
def callback(request: Request, state: str = "", code: str = "", error: str = "",
             db=Depends(get_supabase_client), settings=Depends(get_settings)):
    ready(settings)
    saved, nonce = binding(request)
    if state != saved or not state:
        raise HTTPException(400, "Invalid Gmail authorization state.")
    match = {"state_hash": digest(saved), "binding_hash": digest(nonce)}
    if error or not 0 < len(code) <= 4096:
        db.table("gmail_oauth_states").delete().match(match).execute()
        response = RedirectResponse(settings.GMAIL_FRONTEND_ORIGIN.rstrip("/") + "/applications?gmail=denied", 303)
        cookie(response, settings)
        return response
    rows = db.table("gmail_oauth_states").update({"code_cipher": seal(settings, code)}).match(match).is_(
        "code_cipher", "null").gt("expires_at", now().isoformat()).execute().data
    if not rows:
        raise HTTPException(400, "Gmail authorization expired or was already used.")
    response = RedirectResponse(settings.GMAIL_FRONTEND_ORIGIN.rstrip("/") + "/applications?gmail=finish", 303)
    response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    return response


@router.post("/finish")
def finish(request: Request, response: Response, user=Depends(get_current_user),
           db=Depends(get_supabase_client), settings=Depends(get_settings), google=Depends(provider)):
    ready(settings)
    state, nonce = binding(request)
    rows = db.table("gmail_oauth_states").select("verifier,code_cipher").match({
        "user_id": user.id, "state_hash": digest(state), "binding_hash": digest(nonce),
    }).gt("expires_at", now().isoformat()).limit(1).execute().data
    if not rows or not rows[0]["code_cipher"]:
        raise HTTPException(400, "Return to the AidFlow account that started this connection.")
    try:
        tokens = google.exchange(unseal(settings, rows[0]["code_cipher"]), unseal(settings, rows[0]["verifier"]))
        profile = google.get(tokens["access_token"], "profile", {"fields": "emailAddress"})
        ok = db.rpc("gmail_connect", {"p_owner": user.id, "p_state": digest(state),
                    "p_email": profile["emailAddress"], "p_credential": seal(settings, tokens["refresh_token"])}).execute().data
    except GoogleFailure:
        raise HTTPException(400, "Google authorization could not be completed. Connect again.") from None
    except APIError as exc:
        if exc.code != "23505":
            raise HTTPException(503, "Could not save the connection. Connect again.") from None
        ok = False
    if not ok:
        raise HTTPException(409, "Connection unavailable. Disconnect the existing mailbox before changing accounts.")
    cookie(response, settings)
    return {"connected": True}


@router.delete("")
def disconnect(response: Response, user=Depends(get_current_user), db=Depends(get_supabase_client),
               settings=Depends(get_settings), google=Depends(provider)):
    db.table("gmail_oauth_states").delete().eq("user_id", user.id).execute()
    removed = db.table("gmail_connections").delete().eq("user_id", user.id).execute().data
    revoked = False
    if removed:
        try:
            revoked = google.revoke(unseal(settings, removed[0]["credential"]))
        except (ValueError, InvalidToken):
            pass
    cookie(response, settings)
    return {"disconnected": True, "revocation_confirmed": revoked}


def manual(owner):
    settings = get_settings()
    with httpx.Client(timeout=12) as http:
        run_one(get_supabase_client(), Google(http, settings), settings, owner=owner)


@router.post("/sync", status_code=202)
def sync(background: BackgroundTasks, user=Depends(get_current_user), db=Depends(get_supabase_client), settings=Depends(get_settings)):
    ready(settings)
    enforce_limit(f"gmail-sync:{user.id}", 5)
    conn = connection(db, user.id, "id,health")
    if not conn or conn["health"] == "reconnect":
        raise HTTPException(409, "Connect Gmail first.")
    # Preserve backoff and any active lease. The worker and recovery button use the same claim.
    db.table("gmail_connections").update({"next_run": now().isoformat()}).eq("id", conn["id"]).eq(
        "failures", 0).execute()
    background.add_task(manual, user.id)
    return {"queued": True}


class Reference(BaseModel):
    reference: str = Field(pattern=r"^[A-Za-z0-9/-]{4,40}$")

    @field_validator("reference")
    @classmethod
    def official_reference(cls, value):
        if APPLICATION_CODE_RE.fullmatch(value.upper()):
            raise ValueError("Enter the official reference from your receipt")
        return value.upper()


@router.put("/references/{application_id}")
def link(application_id: UUID, body: Reference, user=Depends(get_current_user), db=Depends(get_supabase_client)):
    if not db.rpc("gmail_link", {"p_owner": user.id, "p_application": str(application_id),
                                 "p_reference": body.reference.upper()}).execute().data:
        raise HTTPException(409, "Reference unavailable or already linked.")
    return {"linked": True}


class Association(BaseModel):
    application_id: UUID | None = None
    create: bool = False


@router.post("/reviews/{review_id}")
def confirm(review_id: UUID, body: Association, user=Depends(get_current_user), db=Depends(get_supabase_client)):
    conn = connection(db, user.id, "id,user_id")
    if not conn or bool(body.application_id) == body.create:
        raise HTTPException(400, "Choose an application or create an external tracking record.")
    rows = db.table("gmail_messages").select("finding").match({
        "connection_id": conn["id"], "id": str(review_id), "disposition": "suggestion",
    }).limit(1).execute().data
    if not rows:
        raise HTTPException(404, "Suggestion unavailable.")
    outcome = ingest(db, conn, Finding.model_validate(rows[0]["finding"]), review=str(review_id),
                     application=str(body.application_id) if body.application_id else None, create=body.create)
    if outcome not in {"changed", "duplicate"}:
        raise HTTPException(409, "Cannot associate this message with that application.")
    return {"result": outcome}


@router.delete("/reviews/{review_id}")
def dismiss(review_id: UUID, user=Depends(get_current_user), db=Depends(get_supabase_client)):
    conn = connection(db, user.id, "id")
    if not conn or not db.table("gmail_messages").update({"finding": {}, "disposition": "dismissed"}).match({
        "connection_id": conn["id"], "id": str(review_id),
    }).in_("disposition", ["review", "suggestion"]).execute().data:
        raise HTTPException(404, "Review item unavailable.")
    return {"dismissed": True}



@router.delete("/history")
def forget(user=Depends(get_current_user), db=Depends(get_supabase_client)):
    if not db.rpc("gmail_forget", {"p_owner": user.id}).execute().data:
        raise HTTPException(409, "Disconnect Gmail before removing tracking history.")
    return {"removed": True}
