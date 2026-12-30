import asyncio
import io
import os
import threading
import unittest
from unittest.mock import patch

import httpx
from PIL import Image
from fastapi import BackgroundTasks, FastAPI, Request

from app.runtime import DocumentAdmission


class DocumentAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_busy_until_background_finishes(self):
        app = FastAPI()
        app.add_middleware(DocumentAdmission)
        started, finish = asyncio.Event(), asyncio.Event()

        async def process():
            started.set()
            await finish.wait()

        @app.post("/api/v1/documents/{doc}/verify", status_code=202)
        async def verify(background: BackgroundTasks):
            background.add_task(process)

        @app.post("/api/v1/documents/upload")
        async def upload(request: Request):
            return len(await request.body())

        @app.get("/health")
        async def health():
            return {}

        async def unread_body():
            raise AssertionError("Busy upload read the body")
            yield b""

        transport = httpx.ASGITransport(app=app)
        with patch.dict(os.environ, OCR_QUEUE_URL=""):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                base = "/api/v1/documents/"
                first = asyncio.create_task(client.post(base + "a/verify"))
                try:
                    await asyncio.wait_for(started.wait(), 2)
                    for path in ("upload", "b/verify"):
                        response = await client.post(base + path, content=unread_body())
                        self.assertEqual(response.status_code, 429)
                        self.assertEqual(response.headers["retry-after"], "5")
                    self.assertEqual((await client.get("/health")).status_code, 200)
                    with patch.dict(os.environ, OCR_QUEUE_URL="configured"):
                        self.assertEqual((await client.post(base + "upload")).status_code, 200)
                finally:
                    finish.set()
                    self.assertEqual((await first).status_code, 202)
                self.assertEqual((await client.post(base + "upload")).status_code, 200)


class DocumentLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from types import SimpleNamespace
        from app.dependencies import get_current_user
        from app.main import create_app
        from fake_supabase import FakeQuery, FakeSupabase

        image = io.BytesIO()
        Image.new("RGB", (16, 16), "white").save(image, "PNG")
        self.png = image.getvalue()
        original_insert = FakeQuery.insert

        def insert(query, payload):
            if query.table == "documents":
                payload = {**payload, "uploaded_at": "2026-01-01T00:00:00Z"}
            return original_insert(query, payload)

        self.enterContext(patch.object(FakeQuery, "insert", insert))

        self.db = FakeSupabase({"documents": [
            {"id": "a", "user_id": "owner", "file_type": "image/png", "file_name": "a.png",
             "uploaded_at": "2026-01-01T00:00:00Z",
             "doc_type": "income_certificate", "status": "uploaded", "storage_path": "owner/a.png"}
        ]})
        self.enterContext(patch.dict(os.environ, OCR_QUEUE_URL="", REDIS_URL=""))
        self.enterContext(patch("app.routers.documents.get_supabase_client", return_value=self.db))
        catalogue = self.enterContext(patch("app.routers.schemes.get_supabase_client"))
        query = catalogue.return_value.table.return_value
        query.select.return_value = query.eq.return_value = query.range.return_value = query.order.return_value = query
        query.execute.return_value = SimpleNamespace(data=[], count=0)
        self.enterContext(patch("app.routers.documents.get_signed_url", return_value=""))
        self.enterContext(patch("app.services.ocr_service.get_supabase_client", return_value=self.db))
        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="owner")
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test/api/v1/",
        )
        self.addAsyncCleanup(self.client.aclose)

    def upload(self):
        return self.client.post("documents/upload", data={"doc_type": "income_certificate"},
                                files={"file": ("test.png", self.png, "image/png")})

    async def assert_busy(self):
        responses = await asyncio.wait_for(asyncio.gather(
            self.upload(), self.client.post("documents/a/verify"),
            self.client.get("http://test/health"), self.client.get("documents"),
            self.client.get("schemes?category=test"),
        ), 2)
        self.assertEqual([r.status_code for r in responses], [429, 429, 200, 200, 200])
        for response in responses[:2]:
            self.assertEqual(response.headers["retry-after"], "5")
            self.assertIn("no-store", response.headers["cache-control"])

    async def test_simultaneous_uploads_and_verification(self):
        entered, finish = threading.Event(), threading.Event()

        def store(*args):
            entered.set()
            self.assertTrue(finish.wait(5))
            return "owner/test.png"

        with patch("app.routers.documents.upload_file", side_effect=store) as upload:
            first = asyncio.create_task(self.upload())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                await self.assert_busy()
                upload.assert_called_once()
                self.assertEqual(self.db.rows["documents"][0]["status"], "uploaded")
            finally:
                finish.set()
                self.assertEqual((await first).status_code, 201)
            self.assertEqual((await self.upload()).status_code, 201)

    async def test_download_inference_save_and_authenticity_are_exclusive(self):
        stages = []
        for target, result in [
            ("services.ocr_service.download_file", self.png),
            ("routers.documents.extract_in_worker", ("Annual Income: 120000", 0.95)),
            ("services.ocr_service.save_ocr_verification", None),
            ("services.ocr_service._run_authenticity_check", {}),
        ]:
            entered, finish = threading.Event(), threading.Event()
            stages.append((entered, finish))

            def block(*args, entered=entered, finish=finish, result=result, **kwargs):
                entered.set()
                self.assertTrue(finish.wait(5))
                return result

            self.enterContext(patch("app." + target, side_effect=block))
        self.enterContext(patch("app.services.ocr_service.extract_document_fields_with_groq", return_value={}))
        first = asyncio.create_task(self.client.post("documents/a/verify"))
        try:
            for entered, finish in stages:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                await self.assert_busy()
                finish.set()
        finally:
            for _, finish in stages:
                finish.set()
            self.assertEqual((await first).status_code, 202)
        self.assertEqual((await self.client.post("documents/missing/verify")).status_code, 404)

    async def test_cancellation_waits_for_running_thread(self):
        entered, finish = threading.Event(), threading.Event()

        def work(*args):
            entered.set()
            finish.wait(5)

        with patch("app.routers.documents.process_document_ocr", new=work):
            first = asyncio.create_task(self.client.post("documents/a/verify"))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                await self.assert_busy()
            finally:
                finish.set()
            async with asyncio.timeout(2):
                while (response := await self.client.post("documents/missing/verify")).status_code == 429:
                    await asyncio.sleep(0.01)
                self.assertEqual(response.status_code, 404)

    async def test_failure_and_timeout_release(self):
        from subprocess import TimeoutExpired
        with patch("app.routers.documents.upload_file", side_effect=OSError):
            self.assertEqual((await self.upload()).status_code, 500)
        with patch("app.services.ocr_service.download_file", return_value=self.png), \
                patch("app.routers.documents.extract_in_worker", side_effect=TimeoutExpired("ocr", 150)), \
                patch("app.services.ocr_service.save_ocr_verification") as save:
            self.assertEqual((await self.client.post("documents/a/verify")).status_code, 202)
            self.assertEqual(save.call_args.args[3], "failed")
        self.assertEqual((await self.client.post("documents/missing/verify")).status_code, 404)

    async def test_stalled_upload_releases(self):
        async def stalled():
            await asyncio.sleep(5)
            yield b"data"

        with patch.object(DocumentAdmission, "upload_timeout", 0.02):
            response = await self.client.post("documents/upload", content=stalled(),
                                              headers={"content-type": "multipart/form-data; boundary=x"})
        self.assertEqual(response.status_code, 408)
        self.assertEqual((await self.client.post("documents/missing/verify")).status_code, 404)
