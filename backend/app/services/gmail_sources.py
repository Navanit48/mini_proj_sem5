"""Only operator-reviewed formats are eligible for automatic tracking."""
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.application_service import EXTERNAL_STATUSES

PORTALS = {
    "pradhan-mantri-awas-yojana": "https://pmaymis.gov.in/Track_Application_Status.aspx",
    "pm-kisan-samman-nidhi": "https://pmkisan.gov.in/BeneficiaryStatus_New.aspx",
    "ayushman-bharat-pmjay": "https://beneficiary.nha.gov.in",
    "sukanya-samriddhi-yojana": "https://www.nsiindia.gov.in",
    "national-food-security-act": "https://nfsa.gov.in",
    "post-matric-scholarship-sc": "https://scholarships.gov.in",
    "mgnrega": "https://nrega.nic.in",
    "stand-up-india": "https://www.standupmitra.in",
    "pm-fasal-bima-yojana": "https://pmfby.gov.in",
    "ujjwala-yojana-2": "https://www.pmuy.gov.in",
    "digital-india-internship": "https://intern.meity.gov.in/track-application",
    "atal-pension-yojana": "https://www.npscra.nsdl.co.in",
}
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SANDBOX_TERMS = {
    "Application received": "submitted_to_government",
    "Under review": "under_government_review",
    "Documents required": "query_raised",
    "Correction required": "query_raised",
    "Approved": "approved",
    "Rejected": "rejected",
}


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    scheme: str
    sender: str = Field(pattern=r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", max_length=254)
    subject: str = Field(pattern=r"^[a-zA-Z0-9 \[\]-]+$", min_length=5, max_length=100)
    reference_pattern: str
    terms: dict[str, str]
    body_template: str | None = Field(default=None, max_length=4000)
    evidence_url: str = Field(pattern=r"^https://")
    kind: Literal["verified", "sandbox"] = "verified"

    @field_validator("scheme")
    @classmethod
    def seeded(cls, value):
        if value not in PORTALS:
            raise ValueError("Unknown scheme slug")
        return value

    @field_validator("terms")
    @classmethod
    def supported_status(cls, value):
        if not value or not set(value.values()) <= EXTERNAL_STATUSES.keys():
            raise ValueError("Unrecognized status mapping")
        return value

    @field_validator("body_template")
    @classmethod
    def reviewed_template(cls, value):
        if value is None:
            return value
        fields = re.findall(r"\{([a-z_]+)\}", value)
        supported = {"reference", "status", "document", "correction", "reason", "deadline", "event_time"}
        if (not {"reference", "status"} <= set(fields) or not set(fields) <= supported
                or len(set(fields)) != len(fields)):
            raise ValueError("Reviewed templates need one reference and one status field")
        return value

    @field_validator("reference_pattern")
    @classmethod
    def valid_pattern(cls, value):
        re.compile(value)
        return value


def sources(settings):
    rows = []
    if settings.GMAIL_SOURCE_REGISTRY:
        for row in json.loads(Path(settings.GMAIL_SOURCE_REGISTRY).read_text()):
            rows.append(Source.model_validate({**row, "kind": "verified"}))
    if settings.GMAIL_SANDBOX_SENDER:
        rows.append(Source(
            scheme=settings.GMAIL_SANDBOX_SCHEME, sender=settings.GMAIL_SANDBOX_SENDER.strip().lower(),
            subject="[AidFlow Sandbox] Application update", reference_pattern=r"DEMO-[A-Z0-9-]{4,32}",
            terms=SANDBOX_TERMS, evidence_url="https://developers.google.com/workspace/gmail/api", kind="sandbox",
        ))
    if len({(row.sender, row.subject) for row in rows}) != len(rows):
        raise ValueError("Each source needs a distinct sender and subject")
    return rows


def catalog(rules):
    catalog_rows = []
    for scheme, portal in PORTALS.items():
        verified = next((rule for rule in rules if rule.scheme == scheme and rule.kind == "verified"), None)
        channel = {
            "digital-india-internship": "Offer email documented. Linked IMEITY references can surface matching subjects for review. Sender and decision format unverified.",
            "post-matric-scholarship-sc": "NSP documents SMS and portal updates. Email format unverified.",
        }.get(scheme, "Application status email unverified.")
        catalog_rows.append({"scheme": scheme, "portal": portal,
                             "channel": channel if not verified else "Operator-verified email format",
                             "sender": verified.sender if verified else None,
                             "reference_format": verified.reference_pattern if verified else None,
                             "terminology": list(verified.terms) if verified else [],
                             "evidence_url": verified.evidence_url if verified else None})
    return catalog_rows

