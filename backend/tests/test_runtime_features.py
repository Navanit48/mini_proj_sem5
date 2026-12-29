import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import APIRouter, FastAPI, Response
from fastapi.testclient import TestClient

from app import runtime
from app.assets import BuildAssets
from app.config import Settings
from app.main import create_app
from app.routers.gmail import cookie
from app.routers.schemes import create_scheme, update_scheme
from app.schemas.scheme import SchemeCreate, SchemeUpdate


class RuntimeTests(unittest.TestCase):
    def test_auth_validation_does_not_echo_submitted_values(self):
        client = TestClient(create_app())
        for path, payload in [
            ("login", {"password": "privateValue"}),
            ("register", {"email": "test@example.com", "password": "privateValue"}),
            ("refresh", {"refresh_token": ["privateValue"]}),
        ]:
            result = client.post("/api/v1/auth/" + path, json=payload)
            self.assertEqual(result.status_code, 422)
            self.assertNotIn("privateValue", result.text)
            self.assertIn("loc", result.json()["detail"][0])

    def test_included_routes_log_full_template(self):
        app = FastAPI()
        router = APIRouter()

        @router.get("/{scheme_id}")
        def detail(scheme_id: str):
            return {}

        app.include_router(router, prefix="/api/v1/schemes")
        app.add_middleware(runtime.ApiTelemetry)
        with TestClient(app) as client, self.assertLogs("uvicorn.error", "INFO") as events:
            self.assertEqual(client.get("/api/v1/schemes/privateID").status_code, 200)
        self.assertIn("/api/v1/schemes/{scheme_id}", str(events.output))
        self.assertNotIn("privateID", str(events.output))

    def test_scheme_deadlines_are_json_and_writes_invalidate(self):
        table = MagicMock()
        with patch("app.routers.schemes.get_supabase_client") as db, \
                patch("app.routers.schemes.catalogue") as cache:
            db.return_value.table.return_value = table
            create_scheme(SchemeCreate(name="Local", description="", ministry="", category="",
                                       benefits_summary="", eligibility_summary="", deadline="2027-01-01"))
            self.assertEqual(table.insert.call_args.args[0]["deadline"], "2027-01-01")
            update_scheme("id", SchemeUpdate(deadline="2027-02-02"))
            table.update.assert_called_once_with({"deadline": "2027-02-02"})
            self.assertEqual(cache.call_count, 2)
            cache.assert_called_with("invalidate")

    def test_https_oauth_binding_cookie(self):
        response = Response()
        cookie(response, Settings(_env_file=None, GOOGLE_REDIRECT_URI="https://test.invalid/callback"),
               "local", 60)
        for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/api/v1/gmail", "Max-Age=60"):
            self.assertIn(flag, response.headers["set-cookie"])
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_private_routes_and_throttling(self):
        app = FastAPI()
        app.add_middleware(runtime.ApiTelemetry)

        @app.get("/api/v1/private/{identifier}")
        def endpoint(identifier: str):
            runtime.enforce_limit("test", 1)
            return {"ok": True}

        with patch.dict(os.environ, REDIS_URL=""), patch.object(runtime, "_windows", runtime.OrderedDict()), \
                patch.object(runtime, "_latencies", runtime.deque()), TestClient(app) as client:
            with self.assertLogs("uvicorn.error", "INFO") as events:
                result = client.get("/api/v1/private/privateID?token=privateToken")
                self.assertEqual(result.status_code, 200)
                self.assertIn("no-store", result.headers["cache-control"])
                self.assertEqual(client.get("/api/v1/private/privateID").status_code, 429)
            self.assertNotIn("privateToken", str(events.output))
            self.assertNotIn("privateID", str(events.output))
            self.assertEqual(runtime.latency()["samples"], 2)

    def test_cache_outage_opens_breaker(self):
        with patch.dict(os.environ, REDIS_URL="unused"), patch.object(runtime, "_retry_at", 0), \
                patch.object(runtime, "redis_client", side_effect=OSError) as connect:
            self.assertIsNone(runtime.catalogue("read", 1, 6))
            self.assertIsNone(runtime.catalogue("read", 1, 6))
            connect.assert_called_once()

    def test_static_negotiation(self):
        with tempfile.TemporaryDirectory() as root:
            assets = Path(root) / "assets"
            assets.mkdir()
            (assets / "site.js").write_text("plain")
            (assets / "site.js.br").write_bytes(b"compressed")
            app = FastAPI()
            app.mount("/", BuildAssets(directory=root))
            with TestClient(app) as client:
                for encoding, expected in [("gzip, br", "br"), ("br;q=0", None)]:
                    res = client.head("/assets/site.js", headers={"Accept-Encoding": encoding})
                    self.assertEqual(res.status_code, 200)
                    self.assertEqual(res.headers.get("content-encoding"), expected)
                    self.assertIn("Accept-Encoding", res.headers["vary"])
