"""Deterministic parser for status emails and messages from scheme portals.

The parser only reads text. It never decides eligibility; it maps portal wording to one
of AidFlow's external application statuses so the status loop can be updated.
"""

from __future__ import annotations

import re
from typing import Any

APPLICATION_CODE_RE = re.compile(r"\bAF\d{4}[A-F0-9]{6}\b")

# "Acknowledgement No: ABC-123456", "Reference number 2026/12345", "Registration ID: PMK123456789"
ACK_RE = re.compile(
    r"(?:acknowledg(?:e)?ment|reference|registration|application|receipt|token|grievance)"
    r"\s*(?:no\.?|number|num|id|#)?\s*(?:is|:|-|=)?\s*"
    r"(?P<ack>(?=[A-Z0-9/\-]*\d)[A-Z0-9][A-Z0-9/\-]{5,29})",
    re.IGNORECASE,
)

# Order matters: the first matching group wins, so negative outcomes come first.
STATUS_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("rejected", (
        r"\bnot (?:been )?(?:approved|sanctioned|accepted|selected)\b",
        r"\b(?:cannot|can't|could not|unable to) be (?:approved|processed|accepted)\b",
        r"\b(?:rejected|declined|disapproved|denied|refused)\b",
        r"\bnot eligible\b",
        r"\bapplication (?:has been )?(?:closed|cancelled|canceled)\b",
    )),
    ("approved", (
        r"\b(?:application|claim|request|status)(?:\s+AF\d{4}[A-F0-9]{6})?"
        r"\s*(?::|=|has been|was|is now|is|has status)?\s*(?:approved|sanctioned|granted)\b",
        r"\bbenefit(?:s)? (?:has|have) been (?:released|transferred)\b",
    )),
    ("query_raised", (
        r"\b(?:query|queries|clarification|discrepanc(?:y|ies))\b",
        r"\b(?:additional|further|pending|missing) (?:documents?|information|details)\b",
        r"\bresubmit\b|\bre-submit\b|\bre-upload\b",
        r"\baction required\b|\bsent back\b|\bsent for correction\b",
    )),
    ("under_government_review", (
        r"\bunder (?:review|process|processing|verification|scrutiny|consideration)\b",
        r"\b(?:in|being) (?:process|progress|review|verified)\b",
        r"\bverification (?:is )?(?:in progress|pending|underway)\b",
        r"\bforwarded to\b|\bpending (?:with|at) (?:the )?(?:department|office|bank|district)\b",
    )),
    ("submitted_to_government", (
        r"\b(?:successfully )?(?:submitted|received|registered|lodged)\b",
        r"\backnowledg(?:e)?ment\b",
        r"\bthank you for (?:applying|registering)\b",
    )),
]

COMPILED_PATTERNS = [
    (status, [re.compile(pattern, re.IGNORECASE) for pattern in patterns])
    for status, patterns in STATUS_PATTERNS
]


def detect_status(text: str) -> tuple[str | None, str | None]:
    """Return (status, matched_phrase) for the strongest status wording in text."""
    if re.search(r"\b(if|once|when|may be|could be|not yet|awaiting|pending)\s+(?:your application is |it is |being )?(approved|rejected|sanctioned|accepted)\b", text, re.I):
        return None, None
    if re.search(r"\b(?:not|never) (?:been )?(?:rejected|declined|denied)\b", text, re.I):
        return None, None
    for status, patterns in COMPILED_PATTERNS:
        for pattern in patterns:
            match = pattern.search(text or "")
            if match:
                return status, match.group(0)
    return None, None


def parse_status_message(text: str, subject: str | None = None) -> dict[str, Any]:
    """Extract application code, acknowledgement number and status from a message."""
    combined = "\n".join(part for part in (subject, text) if part)
    code_match = APPLICATION_CODE_RE.search(combined.upper())
    status, phrase = detect_status(combined)

    if len(set(APPLICATION_CODE_RE.findall(combined.upper()))) > 1:
        status, phrase = None, None
    ack_number = None
    for match in ACK_RE.finditer(combined):
        candidate = match.group("ack").strip("-/").upper()
        # Skip the AidFlow code and plain words that happen to follow the keyword.
        if code_match and candidate == code_match.group(0):
            continue
        if sum(char.isdigit() for char in candidate) >= 4:
            ack_number = candidate
            break

    return {
        "application_code": code_match.group(0) if code_match else None,
        "acknowledgement_number": ack_number,
        "status": status,
        "matched_phrase": phrase,
        "confidence": "high" if status and (code_match or ack_number) else "low" if status else "none",
    }
