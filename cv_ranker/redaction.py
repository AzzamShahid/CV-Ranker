"""Deterministic targeted PII redaction for candidate resumes.

Protects candidate privacy before external AI transmission without corrupting:
- Work history dates and employment tenure calculations
- Technical skills, machinery models, and domain entities
- Statutory credentials, certifications, and license identifiers
- Substring quote verification alignment
"""
from __future__ import annotations

import re


_EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,7}\b"
)

_PHONE_PATTERN = re.compile(
    r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,5}\b"
)

_URL_PATTERN = re.compile(
    r"(?:https?://|www\.)[^\s/$.?#].[^\s]*|"
    r"(?:linkedin\.com|github\.com)/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+"
)

_YEAR_RANGE_PATTERN = re.compile(
    r"\b(19\d{2}|20\d{2})\s*(?:[-–—to/]\s*(?:19\d{2}|20\d{2}|present))?\b",
    re.I
)

_HEADING_PATTERN = re.compile(
    r"^(?:professional\s+summary|summary|profile|education|academic\s+background|qualifications|"
    r"experience|work\s+history|employment|technical\s+skills|skills|projects|certifications|"
    r"licenses?|licensure|training|credentials?)\b",
    re.I
)

_EDU_HEADING = re.compile(
    r"^(?:education|academic\s+background|qualifications)\b", re.I
)

_OTHER_HEADING = re.compile(
    r"^(?:experience|work\s+history|employment|technical\s+skills|skills|projects|certifications|"
    r"licenses?|licensure|training|credentials?|summary)\b",
    re.I
)

_SENTENCE_OR_SKILL_WORDS = re.compile(
    r"\b(?:built|apis?|using|experienced?|expert|learning|currently|managing|managed|worked|working|"
    r"proficient|knowledge|skills?|responsibilities|responsible|no|not|with|and|in|at|for|from|to|by|"
    r"develop|developed|implement|implemented|tested|testing|support|supported)\b",
    re.I,
)

_TITLE_ONLY_PATTERN = re.compile(
    r"^(?:senior|junior|lead)?\s*(?:qa|quality|software|mechanical|textile|electrical|devops|backend|frontend)?\s*"
    r"(?:engineer|manager|developer|specialist|officer|lead|analyst|consultant|director)\b",
    re.I,
)


def _looks_like_candidate_name(s: str) -> bool:
    s = s.strip()
    if not s or len(s) > 50:
        return False
    if any(char in s for char in (";", "!", "?", "•", "*", "#", "·", "|", "@", "/", "\\")):
        return False
    if _SENTENCE_OR_SKILL_WORDS.search(s):
        return False
    if _TITLE_ONLY_PATTERN.match(s):
        return False
    cleaned = re.sub(r"(?i)\b(?:engr|dr|mr|ms|mrs|prof|jr|sr|iii|ii|phd|mba|pe)\.?", "", s).strip().rstrip(",").strip()
    if not cleaned or cleaned.endswith("."):
        return False
    words = [w for w in re.split(r"[\s,]+", cleaned) if w]
    if not (1 <= len(words) <= 5):
        return False
    caps = sum(1 for w in words if w[0].isupper() or w.isupper())
    return caps >= len(words) * 0.6


def redact_resume_text(text: str) -> str:
    """Redact personal identifiers deterministically while preserving work history and domain entities."""
    if not text:
        return ""

    lines = text.splitlines()
    redacted_lines: list[str] = []

    in_header = True
    in_education = False

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            redacted_lines.append(line)
            continue

        clean_heading = re.sub(r"^[#*•\s\d.-]+", "", stripped).strip()
        # Synchronize heading detection with segments.py
        from .segments import _heading
        detected_section = _heading(clean_heading) or _heading(stripped)
        if detected_section is not None or _HEADING_PATTERN.match(clean_heading):
            in_header = False

        if detected_section == "education" or _EDU_HEADING.match(clean_heading):
            in_education = True
        elif detected_section is not None or _OTHER_HEADING.match(clean_heading):
            in_education = False

        current_line = line

        # 1. Header candidate name masking (top 3 lines before first heading)
        if in_header and i < 4 and detected_section is None:
            if stripped.endswith(":"):
                in_header = False
            elif _looks_like_candidate_name(stripped):
                current_line = "[CANDIDATE_NAME]"

        # 2. Redact emails and URLs
        current_line = _EMAIL_PATTERN.sub("[EMAIL_REDACTED]", current_line)
        current_line = _URL_PATTERN.sub("[URL_REDACTED]", current_line)

        # 3. Redact phone numbers (ensure minimum 7 digits to avoid false-matching numbers)
        def _replace_phone(m: re.Match) -> str:
            num_digits = len(re.sub(r"\D", "", m.group(0)))
            if num_digits >= 7:
                return "[PHONE_REDACTED]"
            return m.group(0)

        current_line = _PHONE_PATTERN.sub(_replace_phone, current_line)

        # 4. In Education section only: redact graduation years to prevent demographic age bias
        if in_education:
            current_line = _YEAR_RANGE_PATTERN.sub("[GRADUATION_YEAR]", current_line)

        redacted_lines.append(current_line)

    return "\n".join(redacted_lines)
