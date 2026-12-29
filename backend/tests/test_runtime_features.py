import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import runtime
from app.assets import BuildAssets


class RuntimeTests(unittest.TestCase):
    def test_private_routes_and_throttling(self):
        app = FastAPI()
        app.add_middleware(runtime.ApiTelemetry)

        @app.get("/api/v1/private/{identifier}")
        async def endpoint(identifier: str):
            await runtime.enforce_limit("test", 1)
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
