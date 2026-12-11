from datetime import date
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.dependencies import get_current_user
from app.main import app
from test_application_service import FakeSupabase

SECRET = "test-secret"


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


class StatusLoopAPITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user_id = str(uuid4())
        self.supabase = FakeSupabase(self.user_id)
        self.supabase.rows["ocr_results"][0]["extracted_fields"]["issue_date"] = date.today().isoformat()
        self.supabase.rows["scheme_required_documents"] = [
            {"scheme_id": "scheme-1", "doc_type": "income_certificate", "is_mandatory": True, "max_age_months": 12},
            {"scheme_id": "scheme-1", "doc_type": "aadhaar", "is_mandatory": True},
        ]
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.user_id)
        self.patches = [
            patch("app.routers.applications.get_supabase_client", return_value=self.supabase),
            patch("app.routers.webhooks.get_supabase_client", return_value=self.supabase),
            patch("app.routers.webhooks.get_settings", return_value=SimpleNamespace(N8N_WEBHOOK_SECRET=SECRET)),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        app.dependency_overrides.clear()

    async def _submit(self, client):
        self.supabase.rows["documents"].append({
            **self.supabase.rows["documents"][0], "id": "doc-2", "document_category": "aadhaar",
        })
        self.supabase.rows["ocr_results"].append({
            "raw_text": "Aadhaar Card\nName: Asha Rao\nXXXX-XXXX-1234",
            "document_id": "doc-2", "verification_status": "verified", "extracted_fields": {"name": "Asha Rao"},
        })
        response = await client.post(
            "/api/v1/applications",
            json={"scheme_id": "scheme-1", "document_ids": ["doc-1", "doc-2"], "eligibility_check_id": "check-1"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    async def test_preview_reports_document_gap(self):
        async with _client() as client:
            preview = await client.post("/api/v1/applications/preview", json={"scheme_id": "scheme-1"})
        gap = preview.json()["document_gap"]
        self.assertTrue(gap["configured"])
        by_type = {item["doc_type"]: item["status"] for item in gap["requirements"]}
        self.assertEqual(by_type["income_certificate"], "ready")
        self.assertEqual(by_type["aadhaar"], "missing")
        self.assertEqual(gap["blocking"], ["Aadhaar card"])

    async def test_submission_rejects_missing_mandatory_document(self):
        async with _client() as client:
            response = await client.post("/api/v1/applications", json={"scheme_id": "scheme-1", "document_ids": ["doc-1"]})
        self.assertEqual(response.status_code, 422)
        self.assertIn("Aadhaar card", response.json()["detail"])
        self.assertFalse(self.supabase.rows.get("applications"))

    async def test_user_records_status_end_to_end(self):
        async with _client() as client:
            application = await self._submit(client)
            url = f"/api/v1/applications/{application['id']}/external-status"

            submitted = await client.post(url, json={"status": "submitted_to_government", "acknowledgement_number": "PMK778899"})
            self.assertEqual(submitted.status_code, 200, submitted.text)
            self.assertEqual(submitted.json()["status"], "submitted_to_government")
            self.assertEqual(submitted.json()["acknowledgement_number"], "PMK778899")
            self.assertEqual(submitted.json()["progress"], 80)

            approved = await client.post(url, json={"status": "approved"})
            body = approved.json()
            self.assertEqual(body["status"], "approved")
            self.assertEqual(body["progress"], 100)
            self.assertEqual(body["timeline"][-1]["source"], "user")
            self.assertEqual(body["external_stages"], [])

            reversed_ = await client.post(url, json={"status": "rejected"})
            self.assertEqual(reversed_.status_code, 409)

            bad = await client.post(url, json={"status": "teleported"})
            self.assertEqual(bad.status_code, 422)

    async def test_webhooks_require_the_secret(self):
        async with _client() as client:
            for method, path in [("get", "/api/v1/webhooks/n8n/due-reminders"), ("get", "/api/v1/webhooks/n8n/stuck-applications")]:
                response = await getattr(client, method)(path)
                self.assertEqual(response.status_code, 401)
                wrong = await getattr(client, method)(path, headers={"x-n8n-secret": "nope"})
                self.assertEqual(wrong.status_code, 401)
            parse = await client.post("/api/v1/webhooks/n8n/parse-status", json={"text": "approved"})
            self.assertEqual(parse.status_code, 401)

    async def test_parse_status_updates_application_from_email_text(self):
        headers = {"x-n8n-secret": SECRET}
        async with _client() as client:
            application = await self._submit(client)
            code = application["application_code"]

            response = await client.post(
                "/api/v1/webhooks/n8n/parse-status",
                headers=headers,
                json={
                    "subject": "Application update",
                    "text": f"Application {code} is under verification. Acknowledgement No: PMK/2026/778899",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertTrue(result["applied"], result)
            self.assertEqual(result["status"], "under_government_review")

            detail = (await client.get(f"/api/v1/applications/{application['id']}")).json()
            self.assertEqual(detail["status"], "under_government_review")
            self.assertEqual(detail["acknowledgement_number"], "PMK/2026/778899")
            self.assertEqual(detail["timeline"][-1]["source"], "n8n")

            # The department's next email can be matched by acknowledgement number alone.
            second = await client.post(
                "/api/v1/webhooks/n8n/parse-status",
                headers=headers,
                json={"text": "Reference number PMK/2026/778899: your application has been approved."},
            )
            self.assertTrue(second.json()["applied"], second.json())
            detail = (await client.get(f"/api/v1/applications/{application['id']}")).json()
            self.assertEqual(detail["status"], "approved")

    async def test_parse_status_ignores_unrelated_or_unmatched_messages(self):
        headers = {"x-n8n-secret": SECRET}
        async with _client() as client:
            await self._submit(client)
            newsletter = await client.post(
                "/api/v1/webhooks/n8n/parse-status", headers=headers, json={"text": "New schemes launched this month"}
            )
            self.assertFalse(newsletter.json()["applied"])
            self.assertEqual(newsletter.json()["reason"], "No status wording recognised")

            unknown = await client.post(
                "/api/v1/webhooks/n8n/parse-status",
                headers=headers,
                json={"text": "Application AF2026FFFFFF has been approved"},
            )
            self.assertFalse(unknown.json()["applied"])
            self.assertEqual(unknown.json()["reason"], "No matching application found")

    async def test_status_update_webhook_updates_application_and_keeps_legacy_notification(self):
        headers = {"x-n8n-secret": SECRET}
        async with _client() as client:
            application = await self._submit(client)
            response = await client.post(
                "/api/v1/webhooks/n8n/status-update",
                headers=headers,
                json={
                    "user_id": self.user_id,
                    "scheme_id": "scheme-1",
                    "new_status": "query_raised",
                    "application_code": application["application_code"],
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["applied"])
            detail = (await client.get(f"/api/v1/applications/{application['id']}")).json()
            self.assertEqual(detail["status"], "query_raised")

            legacy = await client.post(
                "/api/v1/webhooks/n8n/status-update",
                headers=headers,
                json={"user_id": self.user_id, "scheme_id": "scheme-1", "new_status": "Sanction letter issued"},
            )
            self.assertEqual(legacy.status_code, 200)
            self.assertFalse(legacy.json()["applied"])
            notifications = self.supabase.rows["notifications"]
            self.assertEqual(notifications[-1]["metadata"]["status"], "Sanction letter issued")


if __name__ == "__main__":
    unittest.main()
