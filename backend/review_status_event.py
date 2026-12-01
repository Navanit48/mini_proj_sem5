"""Send one labeled synthetic review event for a deliberately marked demo package."""

import argparse
import re
import uuid
from datetime import datetime, timezone

import httpx

from app.config import get_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("application_code")
    parser.add_argument("--n8n", action="store_true", help="Use the active local n8n workflow")
    parser.add_argument("--api-port", type=int, default=8000, help="Local FastAPI port (8012 for the audit instance)")
    args = parser.parse_args()
    code = args.application_code.strip().upper()
    if not re.fullmatch(r"AF\d{4}[0-9A-F]{6}", code):
        parser.error("Enter the AF code shown on your saved application.")
    event = {
        "subject": "[AidFlow sandbox]",
        "text": f"Application {code} is under verification.",
        "event_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "aidflow:sandbox:review:" + code)),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }
    if args.n8n:
        from getpass import getpass
        secret = getpass("n8n inbound header credential: ")
        url = "http://localhost:5678/webhook/aidflow-status-inbound"
        headers = {"x-aidflow-inbound": secret}
    else:
        url = f"http://127.0.0.1:{args.api_port}/api/v1/webhooks/n8n/parse-status"
        headers = {"x-n8n-secret": get_settings().N8N_WEBHOOK_SECRET}
    response = httpx.post(url, headers=headers, json=event, timeout=30)
    response.raise_for_status()
    print(response.json())


if __name__ == "__main__":
    main()
