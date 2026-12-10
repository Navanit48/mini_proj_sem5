"""Parse one reviewed, line-oriented format. Never execute or render message HTML."""
import base64
import re
from datetime import date, datetime, timedelta, timezone
from email.message import Message
from email.utils import getaddresses
from html.parser import HTMLParser
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.schemas.application import ExternalStatus
from app.services.gmail_sources import Source
from app.services.status_parser import APPLICATION_CODE_RE


class Finding(BaseModel):
    message_id: str = Field(min_length=1, max_length=128)
    received_at: AwareDatetime | None = None
    scheme: str
    sender: str
    verification: Literal["unverified", "sandbox", "verified"] = "unverified"
    classification: Literal["review", "candidate"] = "review"
    evidence: str = "Sender or content could not be verified"
    reference: str | None = None
    status: ExternalStatus | None = None
    occurred_at: AwareDatetime | None = None
    reason: str | None = None
    action: str | None = None
    deadline: date | None = None


def headers(payload, name):
    return [str(h.get("value", "")).strip() for h in payload.get("headers", [])
            if h.get("name", "").lower() == name.lower()]


def sender_matches(payload, source):
    values = headers(payload, "From")
    addresses = getaddresses(values)
    return len(values) == len(addresses) == 1 and addresses[0][1].lower() == source.sender


def authenticated(payload, source):
    # Use the receiver's trace block. Duplicate Authentication-Results claiming
    # mx.google.com, or results below another relay, have ambiguous provenance.
    results = headers(payload, "Authentication-Results")
    google = [r for r in results if re.match(r"^mx\.google\.com\s*;", r, re.I)]
    if len(google) != 1 or not sender_matches(payload, source):
        return False
    ingress = None
    for h in payload.get("headers", []):
        name = h.get("name", "").lower()
        if name == "received":
            trace = h["value"].strip()
            if ingress is not None:
                return False  # Reached an earlier hop without receiver-authenticated evidence.
            if re.match(r"from\s", trace, re.I):
                if not re.search(r"\bby\s+mx\.google\.com(?=[\s;]|$)", trace, re.I):
                    return False
                ingress = trace
        if name == "authentication-results" and h["value"].strip() == google[0]:
            break
    if ingress is None:
        return False
    domain = re.escape(source.sender.split("@")[1])
    clauses = [re.sub(r"\([^()]*\)", "", c.strip().lower()) for c in google[0].split(";")[1:]]
    def aligned(method, identifier):
        methods = [c for c in clauses if c.startswith(method + "=")]
        return any(re.match(method + r"=pass\b", c) and re.search(identifier + domain + r"(?=\s|$)", c)
                   for c in methods)
    return aligned("dmarc", r"\bheader\.from=") and (
        aligned("dkim", r"\bheader\.d=") or aligned("dkim", r"\bheader\.i=[^\s@]*@")
    )


class TextHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "blockquote", "iframe", "form"} or any(
            name in {"hidden", "style"} for name, _ in attrs
        ):
            raise ValueError("Unsupported formatted or quoted content")
        if tag in {"p", "div", "br", "tr", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"p", "div", "tr", "li"}:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def text_parts(part, depth=0):
    if depth > 10:
        raise ValueError("MIME nesting")
    if part.get("filename") or part.get("body", {}).get("attachmentId"):
        return []
    kind = part.get("mimeType", "")
    if kind.startswith("multipart/"):
        return [s for child in part.get("parts", []) for s in text_parts(child, depth + 1)]
    if kind not in {"text/plain", "text/html"}:
        return []
    data = part.get("body", {}).get("data", "")
    if len(data) > 90000:
        raise ValueError("Message too large")
    raw = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True)
    descriptor = Message()
    descriptor["content-type"] = next(iter(headers(part, "Content-Type")), kind)
    text = raw.decode(descriptor.get_content_charset() or "utf-8")
    if kind == "text/html":
        parser = TextHTML()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    return [text]


def template_fields(text, source):
    # Operator-reviewed literal text and bounded placeholders. Scheme identity
    # comes from this source's unique sender, subject and complete message format.
    names = {"reference": "Reference", "status": "Status", "document": "Document required",
             "correction": "Correction required", "reason": "Rejection reason",
             "deadline": "Deadline", "event_time": "Event time"}
    patterns = {"reference": r"[A-Z0-9/-]{4,40}", "deadline": r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
                "status": "|".join(re.escape(term) for term in source.terms)}
    pieces = re.split(r"(\{[a-z_]+\})", source.body_template.strip())
    expression = ""
    for piece in pieces:
        if piece.startswith("{") and piece.endswith("}") and piece[1:-1] in names:
            field = piece[1:-1]
            expression += f"(?P<{field}>{patterns.get(field, '.{1,160}')})"
        else:
            expression += re.escape(piece)
    match = re.fullmatch(expression, text.strip().replace("\r\n", "\n"))
    if not match:
        raise ValueError("Unrecognized template")
    return {"Scheme": source.scheme, **{names[k]: v for k, v in match.groupdict().items()}}


def fields(text, source):
    if source.body_template:
        return template_fields(text, source)
    parsed = {}
    permitted = {"Scheme", "Reference", "Status", "Document required", "Correction required",
                 "Rejection reason", "Deadline", "Event time"}
    for line in text.splitlines():
        if not line.strip():
            continue
        label, sep, value = line.strip().partition(":")
        value = value.strip()
        if not sep or label not in permitted or label in parsed or not 0 < len(value) <= 200:
            raise ValueError("Unrecognized or repeated field")
        if any(ord(c) < 32 or ord(c) in range(0x202a, 0x202f) for c in value):
            raise ValueError("Invalid text")
        parsed[label] = value
    return parsed


def receipt_time(message):
    try:
        return datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return None


def extract(message, source: Source):
    received = receipt_time(message)
    result = Finding(message_id=message["id"], scheme=source.scheme,
                     received_at=received, sender=source.sender)
    if received is None:
        result.evidence = "Missing or invalid Gmail receipt timestamp"
        return result
    payload = message.get("payload") or {}
    if not sender_matches(payload, source):
        result.sender = "unverified"
    if not authenticated(payload, source) or headers(payload, "Subject") != [source.subject]:
        return result
    result.verification = source.kind
    try:
        alternatives = [fields(text, source) for text in text_parts(payload)]
        if not alternatives or any(f != alternatives[0] for f in alternatives):
            raise ValueError("Inconsistent MIME parts")
        f = alternatives[0]
        ref = f["Reference"]
        if (f["Scheme"] != source.scheme or not re.fullmatch(r"[A-Z0-9/-]{4,40}", ref)
                or not re.fullmatch(source.reference_pattern, ref) or APPLICATION_CODE_RE.fullmatch(ref)
                or ref.startswith("DEMO-") != (source.kind == "sandbox")):
            raise ValueError("Reference or scheme mismatch")
        status = source.terms[f["Status"]]
        when = datetime.fromisoformat(f["Event time"]) if "Event time" in f else received
        if not when.tzinfo or when > received + timedelta(minutes=5) or when > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("Invalid event time")
        action = [f"{k}: {f[k]}" for k in ("Document required", "Correction required") if k in f]
        if (action and status != "query_raised") or ("Deadline" in f and not action) or (
            "Rejection reason" in f and status != "rejected"
        ):
            raise ValueError("Contradictory fields")
        deadline = date.fromisoformat(f["Deadline"]) if "Deadline" in f else None
        return Finding.model_validate({**result.model_dump(), **dict(
            classification="candidate", evidence=f["Status"], reference=ref, status=status,
            occurred_at=when, action="\n".join(action) or None, deadline=deadline,
            reason=f.get("Rejection reason"),
        )})
    except (ValueError, KeyError, LookupError, TypeError, RecursionError):
        result.evidence = "Message did not match the reviewed application format"
        return result

