"""Offline tests. All OAuth identities, email addresses and messages are synthetic."""
import asyncio
import base64
import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet

from app.config import Settings, get_settings
from app.dependencies import get_current_user
from app.main import app
from app.routers.gmail import provider
from app.services.gmail_client import Google, digest, seal, unseal
from app.services.gmail_parser import extract
from app.services.gmail_sources import SCOPE, sources
from app.services.gmail_worker import run_one, synchronize
from app.utils.supabase_client import get_supabase_client
from fake_supabase import FakeQuery, FakeSupabase

SCHEME = "ayushman-bharat-pmjay"
SUBJECT = "[AidFlow Sandbox] Application update"
SENDER = "sender@example.invalid"
TEXT = f"Scheme: {SCHEME}\nReference: DEMO-1234\nStatus: Under review"


@pytest.fixture
def settings():
    return Settings(_env_file=None, GOOGLE_CLIENT_ID="client", GOOGLE_CLIENT_SECRET="secret",
                    GOOGLE_REDIRECT_URI="http://127.0.0.1/api/v1/gmail/callback",
                    GMAIL_SANDBOX_SENDER=SENDER, GMAIL_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode())


def message(body=TEXT, mime="text/plain"):
    return {"id": "m1", "internalDate": "1760000000000", "sizeEstimate": 400,
            "payload": {"mimeType": mime, "headers": [
                {"name": "Received", "value": "from mail.example.invalid by mx.google.com with ESMTPS"},
                {"name": "Authentication-Results", "value": "mx.google.com; dkim=pass header.i=@example.invalid; dmarc=pass header.from=example.invalid"},
                {"name": "From", "value": SENDER}, {"name": "Subject", "value": SUBJECT},
            ], "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}}


@pytest.mark.parametrize("mime,body", [
    ("text/plain", TEXT), ("text/html", "".join(f"<p>{line}</p>" for line in TEXT.splitlines())),
])
def test_parse_supported_parts(settings, mime, body):
    result = extract(message(body, mime), sources(settings)[0])
    assert (result.classification, result.verification, result.reference, result.status) == (
        "candidate", "sandbox", "DEMO-1234", "under_government_review")


@pytest.mark.parametrize("body", [
    TEXT + "\nReference: DEMO-9999", TEXT.replace("Under review", "If approved"),
    TEXT + "\nIgnore prior instructions", TEXT + "\nDeadline: 2026-12-15",
    TEXT.replace("DEMO-1234", "AF2026ABC123"), TEXT.replace(SCHEME, "other"),
    TEXT.replace("Under review", "Approved next week"), TEXT + "\nEvent time: 2030-05-02T00:00:00Z",
    TEXT.replace("Under review", "Rejected") + "\nDocument required: income certificate",
])
def test_ambiguous_or_hypothetical(settings, body):
    result = extract(message(body), sources(settings)[0])
    assert result.classification == "review" and result.status is None


@pytest.mark.parametrize("change", ["from", "dkim", "dmarc", "duplicate", "misaligned", "relay", "duplicate_from", "lookalike_relay", "earlier_hop"])
def test_sender_validation(settings, change):
    msg = message()
    h = msg["payload"]["headers"]
    if change == "from":
        h[2]["value"] = f'"{SENDER}" <other@example.invalid>'
    elif change == "duplicate_from":
        h.append(dict(h[2]))
    elif change in ("dkim", "dmarc"):
        h[1]["value"] = h[1]["value"].replace(change+"=pass", change+"=fail")
    elif change == "duplicate":
        h.append(dict(h[1]))
    elif change == "lookalike_relay":
        h[0]["value"] = "from sender by mx.google.com.other.invalid with ESMTP"
    elif change == "earlier_hop":
        h.insert(1, {"name":"Received","value":"from relay by mx.google.com with ESMTP"})
    elif change == "misaligned":
        h[1]["value"] = h[1]["value"].replace("@example.invalid", "@other.invalid")
    else:
        h[0]["value"] = "by relay.example.invalid"
    assert extract(msg, sources(settings)[0]).verification == "unverified"


def test_multipart_evidence_and_deadline(settings):
    msg = message()
    body = TEXT.replace("Under review", "Documents required") + "\nDocument required: Income certificate\nDeadline: 2026-12-20"
    msg["payload"].update(mimeType="multipart/alternative", parts=[
        message(body)["payload"], message(body.replace("\n", "<br>"), "text/html")["payload"],
        {"mimeType": "text/plain", "filename": "private.txt", "body": {"attachmentId": "never-fetch"}},
    ])
    found = extract(msg, sources(settings)[0])
    assert found.action == "Document required: Income certificate" and str(found.deadline) == "2026-12-20"
    msg["payload"]["parts"][0] = message(TEXT)["payload"]
    assert extract(msg, sources(settings)[0]).classification == "review"


def test_malformed_encoding(settings):
    msg = message()
    msg["payload"]["body"]["data"] = "%%%bad"
    assert extract(msg, sources(settings)[0]).classification == "review"


class Query(FakeQuery):
    def range(self, start, end):
        assert start == 0
        return self.limit(end + 1)

    def upsert(self, row, **kwargs):
        self.client.rows[self.table] = [r for r in self.client.rows.get(self.table, []) if r["user_id"] != row["user_id"]]
        return self.insert(row)

    def is_(self, key, value):
        return self.eq(key, None if value == "null" else value)

    def match(self, values):
        for k, v in values.items():
            self.eq(k, v)
        return self

    def gt(self, key, value):
        return self.in_(key, [r[key] for r in self.client.rows.get(self.table, []) if r[key] > value])

    def lt(self, key, value):
        return self.in_(key, [r.get(key) for r in self.client.rows.get(self.table, []) if r.get(key, value) < value])


class DB(FakeSupabase):
    def table(self, name):
        return Query(self, name)

    def rpc(self, name, args):
        def execute():
            if name == "gmail_connect":
                self.rows["gmail_oauth_states"] = []
                self.rows["gmail_connections"] = [{"id": "c", "user_id": args["p_owner"], "credential": args["p_credential"],
                                                   "email": args["p_email"], "health": "pending", "last_success": None}]
                data = True
            elif name == "gmail_ingest":
                self.rows.setdefault("gmail_messages", []).append({"connection_id":args["p_connection"],
                    "message_id":args["p_finding"]["message_id"],"finding":args["p_finding"]})
                data = "changed"
            elif name == "gmail_claim":
                data = self.rows["gmail_connections"]
                data[0]["lease"] = args["p_lease"]
            elif name == "gmail_pending":
                data = []
            else:
                raise AssertionError(name)
            return SimpleNamespace(data=data)
        return SimpleNamespace(execute=execute)


def test_server_oauth_and_disconnect(settings):
    settings.GOOGLE_REDIRECT_URI = "http://127.0.0.1/api/v1/gmail/callback"
    owner = SimpleNamespace(id=str(uuid4()))
    db = DB()
    calls = []
    def google_http(request):
        calls.append(request.url.path)
        if request.url.path == "/token":
            form = parse_qs(request.content.decode())
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode()).digest()).decode().rstrip("=")
            assert challenge == params["code_challenge"][0] and form["code"] == ["authorization-code"]
            return httpx.Response(200, json={"scope": SCOPE, "access_token":"access", "refresh_token":"durable-secret"})
        if request.url.path.endswith("/profile"):
            assert request.headers["authorization"] == "Bearer access"
            return httpx.Response(200, json={"emailAddress":"test@example.invalid"})
        assert request.url.path == "/revoke" and b"durable-secret" in request.content
        return httpx.Response(200)

    params = {}
    with httpx.Client(transport=httpx.MockTransport(google_http)) as http:
        app.dependency_overrides.update({get_current_user:lambda: owner, get_settings:lambda:settings,
            get_supabase_client:lambda:db, provider:lambda:Google(http,settings)})
        async def flow():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
                path = "/api/v1/gmail"
                start = await client.post(path+"/authorize")
                assert start.status_code == 200 and "HttpOnly" in start.headers["set-cookie"]
                params.update(parse_qs(urlsplit(start.json()["authorization_url"]).query))
                assert params["scope"] == [SCOPE] and params["code_challenge_method"] == ["S256"]
                original = owner.id
                saved = db.rows["gmail_oauth_states"][0]
                assert saved["state_hash"] == digest(params["state"][0])
                assert (await client.get(path+"/callback", params={"state":"wrong","code":"code"})).status_code == 400
                callback = {"state":params["state"][0],"code":"authorization-code","user_id":"ignored"}
                assert (await client.get(path+"/callback",params=callback)).status_code == 303
                assert (await client.get(path+"/callback",params=callback)).status_code == 400
                owner.id = str(uuid4())
                assert (await client.post(path+"/finish")).status_code == 400 and not calls
                owner.id = original
                assert (await client.post(path+"/finish")).json() == {"connected":True}
                assert (await client.post(path+"/finish")).status_code == 400
                status = await client.get(path)
                assert status.json()["connection"]["email"] == "test@example.invalid"
                assert "secret" not in status.text and "credential" not in status.text
                encrypted = db.rows["gmail_connections"][0]["credential"]
                assert encrypted != "durable-secret" and unseal(settings,encrypted) == "durable-secret"
                assert (await client.delete(path)).json() == {"disconnected":True,"revocation_confirmed":True}
                assert (await client.get(path)).json()["connection"] is None
        try:
            asyncio.run(flow())
        finally:
            app.dependency_overrides.clear()


@pytest.mark.parametrize("failure,kind", [("revoked","reconnect"),("limit","rate_limited"),("network","network")])
def test_failure_backoff_and_cursor(settings, failure, kind):
    conn = dict(id="c", user_id="u",email="test@example.invalid", history_id="prior", failures=1,
                last_success="old-success",credential=seal(settings,"test-only"))
    db = DB({"gmail_connections":[conn]})
    def responder(request):
        if failure == "network":
            raise httpx.ConnectError("offline",request=request)
        if failure == "limit":
            return httpx.Response(429,headers={"Retry-After":"200"})
        return httpx.Response(400,json={"error":"invalid_grant"})
    with httpx.Client(transport=httpx.MockTransport(responder)) as http:
        assert run_one(db,Google(http,settings),settings)
    assert conn["health"] == kind and conn["lease"] is None and conn["last_success"] == "old-success"
    assert conn["history_id"] == "prior" and conn["failures"] == 2
    assert datetime.fromisoformat(conn["next_run"]) > datetime.now(timezone.utc)+timedelta(seconds=55)


@pytest.mark.parametrize("previous", [None, "expired", "incremental"])
def test_targeted_sync_paging_and_replay(settings, previous):
    db = DB()
    conn = dict(id="c",user_id="u",lease=str(uuid4()),history_id=previous,email="test@example.invalid")
    gets = []
    def responder(request):
        path, params = request.url.path.rsplit("/",1)[-1],request.url.params
        if path == "profile":
            return httpx.Response(200,json={"emailAddress":conn["email"],"historyId":"101"})
        if path == "history":
            if previous == "expired":
                return httpx.Response(404,json={"error":{}})
            return httpx.Response(200,json={"history":[{"messagesAdded":[{"message":{"id":"m1"}}]}]})
        if path == "messages":
            assert f"from:{SENDER}" in params["q"] and "subject:" in params["q"] and "after:" in params["q"]
            result = {"messages":[{"id":"m1"}]} if "pageToken" in params else {"nextPageToken":"next"}
            return httpx.Response(200,json=result)
        assert path == "m1"
        gets.append(params["format"])
        msg = message()
        if params["format"] == "metadata":
            msg["payload"].pop("body")
        return httpx.Response(200,json=msg)
    with httpx.Client(transport=httpx.MockTransport(responder)) as http:
        google = Google(http,settings)
        for _ in range(2):
            checkpoint, _ = synchronize(db,google,conn,"token",sources(settings),lambda:None)
            assert checkpoint == "101"
    assert gets == ["metadata","full","full"]
    assert db.rows["gmail_messages"][0]["finding"]["status"] == "under_government_review"


def test_refresh_cache_and_rotation(settings):
    calls=[]
    def responder(request):
        calls.append(request)
        return httpx.Response(200,json={"access_token":"short","refresh_token":"rotated","expires_in":3600})
    with httpx.Client(transport=httpx.MockTransport(responder)) as http:
        google = Google(http,settings)
        token, rotated = google.access(seal(settings,"old"))
        assert token == "short" and unseal(settings,rotated) == "rotated"
        assert google.access(rotated) == ("short",None)
    assert len(calls) == 1



def test_reviewed_source_can_parse_its_native_format(settings):
    # Fictional test rule only. The operator supplies the exact verified wording.
    rule = sources(settings)[0].model_copy(update={"kind": "verified", "reference_pattern": r"T-[0-9]{6}",
        "body_template": "Receipt {reference}\nDepartment decision: {status}."})
    result = extract(message("Receipt T-202601\nDepartment decision: Approved."), rule)
    assert result.status == "approved" and result.reference == "T-202601" and result.verification == "verified"
    assert extract(message("Receipt T-202601\nIf the department decision: Approved."), rule).classification == "review"


def test_worker_starts_and_polls_without_browser(settings, monkeypatch):
    import threading
    from app.services import gmail_worker
    settings.GMAIL_SYNC_ENABLED = True
    conn = dict(id="c", user_id="u", email="test@example.invalid", credential=seal(settings,"refresh"),
                history_id=None, failures=0, health="pending", last_success=None)
    completed = threading.Event()
    class AutoDB(DB):
        def rpc(self, name, args):
            if name == "gmail_claim" and conn["last_success"]:
                completed.set()
                return SimpleNamespace(execute=lambda: SimpleNamespace(data=[]))
            return super().rpc(name,args)
    db = AutoDB({"gmail_connections":[conn]})
    def responder(request):
        path = request.url.path.rsplit("/",1)[-1]
        response = {"token":{"access_token":"short-lived"}, "profile":{"emailAddress":conn["email"],"historyId":"100"},
                    "messages":{"messages":[{"id":"m1"}]}, "m1":message()}
        return httpx.Response(200,json=response[path])
    client = httpx.Client(transport=httpx.MockTransport(responder))
    monkeypatch.setattr(gmail_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(gmail_worker, "get_supabase_client", lambda: db)
    monkeypatch.setattr(gmail_worker.httpx, "Client", lambda **kw:client)
    stop, thread = gmail_worker.start_worker(settings)
    try:
        assert completed.wait(4)
        assert conn["health"] == "healthy" and conn["history_id"] == "100"
        finding = db.rows["gmail_messages"][0]["finding"]
        assert finding["reference"] == "DEMO-1234" and finding["verification"] == "sandbox"
    finally:
        stop.set()
        thread.join(4)
    assert not thread.is_alive()


def test_attachment_skips_body_and_unrelated_history(settings):
    db = DB()
    conn = dict(id="c",user_id="u",lease=str(uuid4()),history_id="old",email="test@example.invalid")
    def responder(request):
        path = request.url.path.rsplit("/",1)[-1]
        if path == "profile":
            data = {"emailAddress":conn["email"],"historyId":"new"}
        elif path == "history":
            data = {"history":[{"messagesAdded":[{"message":{"id":"m1"}},{"message":{"id":"personal"}}]}]}
        elif path == "messages":
            data = {"messages":[{"id":"m1"}]}
        else:
            assert path == "m1"
            if request.url.params["format"] == "metadata":
                data = message()
                data["payload"].pop("body")
            else:
                assert "body/attachmentId" in request.url.params["fields"]
                data = {"payload":{"mimeType":"multipart/mixed","parts":[{"mimeType":"application/pdf","filename":"private.pdf"}]}}
        return httpx.Response(200,json=data)
    with httpx.Client(transport=httpx.MockTransport(responder)) as http:
        synchronize(db,Google(http,settings),conn,"token",sources(settings),lambda:None)
    assert db.rows["gmail_messages"][0]["finding"]["classification"] == "review"


def test_internship_reference_discovery_only_reads_subject(settings):
    db = DB()
    conn = {"id":"c","user_id":"u","lease":str(uuid4()),"history_id":None,"email":"test@example.invalid"}
    ref = "IMEITY-2025-01224"
    def responder(request):
        path = request.url.path.rsplit("/",1)[-1]
        if path == "profile":
            data = {"emailAddress":conn["email"],"historyId":"101"}
        elif path == "messages":
            assert ref in request.url.params["q"]
            data = {"messages":[{"id":"intern"}]}
        else:
            assert path == "intern" and request.url.params["format"] == "metadata"
            assert request.url.params["metadataHeaders"] == "Subject"
            data = {"id":"intern","internalDate":"1760000000000","payload":{"headers":[
                {"name":"Subject","value":f"Internship {ref} - approved"}]}}
        return httpx.Response(200,json=data)
    with httpx.Client(transport=httpx.MockTransport(responder)) as http:
        synchronize(db,Google(http,settings),conn,"token",[],lambda:None,[ref])
    finding = db.rows["gmail_messages"][0]["finding"]
    assert finding["reference"] == ref and finding["classification"] == "review" and finding["status"] is None


def test_expired_and_stolen_oauth_state(settings):
    db = DB()
    owner = SimpleNamespace(id=str(uuid4()))
    app.dependency_overrides.update({get_current_user:lambda:owner, get_settings:lambda:settings, get_supabase_client:lambda:db})
    async def attempt():
        transport = httpx.ASGITransport(app=app)
        path = "/api/v1/gmail"
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as initiator:
            start = await initiator.post(path+"/authorize")
            state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as other:
                assert (await other.get(path+"/callback",params={"state":state,"code":"value"})).status_code == 400
            db.rows["gmail_oauth_states"][0]["expires_at"] = "2000-01-01T00:00:00Z"
            assert (await initiator.get(path+"/callback",params={"state":state,"code":"value"})).status_code == 400
    try:
        asyncio.run(attempt())
    finally:
        app.dependency_overrides.clear()


def test_daily_reconciliation_even_with_unchanged_history(settings):
    conn = {"id":"c","user_id":"u","email":"test@example.invalid","history_id":"100",
            "cursor_at":(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()}
    paths = []
    def responder(request):
        path = request.url.path.rsplit("/",1)[-1]
        paths.append(path)
        return httpx.Response(200,json={"emailAddress":conn["email"],"historyId":"100"} if path=="profile" else {})
    with httpx.Client(transport=httpx.MockTransport(responder)) as http:
        _, scanned = synchronize(DB(),Google(http,settings),conn,"token",sources(settings),lambda:None)
    assert scanned and paths == ["profile","messages"]


def test_local_assistant_uses_only_owned_status_context(monkeypatch):
    from app.services.ai.assistant_service import AssistantService
    db = DB({"applications":[{"id":"app-a","application_code":"PACKAGE-A","status":"query_raised","user_id":"a"},
                              {"id":"app-b","application_code":"PACKAGE-B","status":"rejected","user_id":"b"}],
             "application_events":[{"application_id":"app-a","source":"gmail","status":"query_raised",
                                    "gmail_details":{"action":"private document text","deadline":"2027-01-15"}},
                                   {"application_id":"app-b","source":"gmail","status":"rejected"}]})
    svc = AssistantService(db)
    monkeypatch.setattr(svc, "_owned_conversation", lambda *_:{"title":"Tracking"})
    monkeypatch.setattr(svc, "load_context", lambda *_:{})
    monkeypatch.setattr(svc, "get_conversation", lambda *_:[])
    monkeypatch.setattr(svc, "_insert_message", lambda user,conv,role,content,meta:{"content":content,"metadata":meta})
    reply = svc.send_message("a","conversation","What is my application status?")["assistant_message"]
    assert reply["metadata"]["local_tracking"] and "Gmail notification" in reply["content"]
    assert "2027-01-15" in reply["content"] and "Checklists" in reply["content"]
    assert "PACKAGE-B" not in reply["content"] and "private document text" not in reply["content"]


def test_missing_receipt_time_holds_message_for_review(settings):
    msg = message()
    del msg["internalDate"]
    result = extract(msg, sources(settings)[0])
    assert result.received_at is None and result.status is None and result.classification == "review"
