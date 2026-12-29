import unittest
from unittest.mock import MagicMock

from app.services.application_service import list_applications


class ApplicationReads(unittest.TestCase):
    def test_batch_and_ownership(self):
        db = MagicMock()
        query = db.table.return_value
        for method in ("select", "eq", "order", "limit"):
            getattr(query, method).return_value = query
        query.execute.return_value.data = [
            dict(id=str(i), status="approved", schemes={"name": f"Scheme {i}"},
                 application_documents=[{"document_snapshot": {"file_name": "demo.pdf"}}],
                 application_events=[dict(status="approved", progress=100, gmail_details={"message_id":"hidden"})])
            for i in range(20)
        ]
        result = list_applications(db, "owner")
        db.table.assert_called_once_with("applications")
        query.eq.assert_called_once_with("user_id", "owner")
        query.execute.assert_called_once()
        self.assertEqual(result[-1]["scheme_name"], "Scheme 19")
        self.assertEqual(result[0]["progress"], 100)
        self.assertNotIn("hidden", str(result))
