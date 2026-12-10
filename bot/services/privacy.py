"""Privacy guardrails and AIUB student ID validation.

Ensures student IDs, grades, personal schedules, and portal credentials
are never sent to external AI APIs (Google Gemini).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Matches ASCII hyphen, en-dash, or em-dash with optional whitespace (e.g. 22-46001-1 or 22 - 46001 - 1)
AIUB_STUDENT_ID_RE = re.compile(r"\b(\d{2})\s*[-–—]\s*(\d{5})\s*[-–—]\s*([1-3])\b")

_STUDENT_EMAIL_RE = re.compile(r"(?i)\b[a-z0-9._%+-]+@student\.aiub\.edu\b")

_CREDENTIAL_PATTERNS = [
    re.compile(r"(?i)\b(password|passwd|pwd|passcode)\s*[:=]\s*\S+"),
    re.compile(r"(?i)\b(asp\.net_sessionid|session_?id|auth_?token|bearer\s+[a-z0-9._-]+|cookie\s*[:=])"),
    re.compile(r"(?i)portal\.aiub\.edu.*(password|cookie|token|login)"),
]

_ACADEMIC_RECORD_PATTERNS = [
    re.compile(r"(?i)\b(cgpa|sgpa|gpa)\s*[:=]\s*[0-4](?:\.\d{1,2})?"),
    re.compile(r"(?i)\b(grade\s+report|academic\s+transcript|my\s+grades?\s*[:=]|earned\s+credits?\s*[:=])"),
    re.compile(r"(?i)\bmy\s+(class\s+)?(schedule|routine)\s*[:=]"),
]


@dataclass(frozen=True)
class PrivacyCheckResult:
    allowed: bool
    reason: str | None = None


def normalize_student_id(raw_id: str) -> str | None:
    """Validate and normalize an AIUB student ID (format: XX-XXXXX-X)."""
    cleaned = raw_id.strip()
    match = re.fullmatch(r"(\d{2})\s*[-–—]\s*(\d{5})\s*[-–—]\s*([1-3])", cleaned)
    if not match:
        return None
    return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"


def extract_student_ids(text: str) -> list[str]:
    """Extract normalized AIUB student IDs from arbitrary text."""
    return [f"{m.group(1)}-{m.group(2)}-{m.group(3)}" for m in AIUB_STUDENT_ID_RE.finditer(text)]


def check_ai_prompt_privacy(text: str) -> PrivacyCheckResult:
    """Reject prompts containing student IDs, student emails, grades, personal schedules, or credentials."""
    if not text:
        return PrivacyCheckResult(allowed=True)

    if AIUB_STUDENT_ID_RE.search(text) or _STUDENT_EMAIL_RE.search(text):
        return PrivacyCheckResult(
            allowed=False,
            reason=(
                "Your message appears to include an AIUB Student ID (`XX-XXXXX-X`) or student email address. "
                "For your privacy, student identifiers are never sent to Gemini. "
                "Please remove them and try again."
            ),
        )

    for pattern in _CREDENTIAL_PATTERNS:
        if pattern.search(text):
            return PrivacyCheckResult(
                allowed=False,
                reason=(
                    "Your message appears to include a password, session cookie, or portal credential. "
                    "Never share AIUB Portal credentials with the bot or any AI service."
                ),
            )

    for pattern in _ACADEMIC_RECORD_PATTERNS:
        if pattern.search(text):
            return PrivacyCheckResult(
                allowed=False,
                reason=(
                    "Your message appears to include personal grades, CGPA, or a personal class schedule. "
                    "Academic records are kept local and are never sent to Gemini. "
                    "Use `/grades` or `/schedule` for your private records, or ask a general academic question without personal data."
                ),
            )

    return PrivacyCheckResult(allowed=True)
