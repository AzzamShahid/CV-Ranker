"""Evidence standards derived from the *frozen JD*, independent of occupation.

This module does not match candidate skills or infer synonyms. Its sole task
is to prevent an assessor from silently adding a professional-use threshold
to an ordinary named-skill criterion. Typed work, duration, qualification and
explicitly qualified skill requirements retain their original conditions.
"""

from __future__ import annotations

import re

from .schemas import ValidatedRequirement
from .text_utils import normalize_whitespace


_EXPLICIT_SCOPE = re.compile(
    r"\b(?:\d+(?:\.\d+)?\s*\+?\s*(?:years?|yrs?)|at\s+least|minimum|"
    r"professional\s+(?:work|experience|practice)|work\s+history|"
    r"hands[ -]on\s+experience|proven\s+(?:track\s+record|experience)|"
    r"production\s+(?:deployment|experience|use)|"
    r"commercial\s+(?:deployment|experience|use)|"
    r"experience\s+(?:with|in|using)|demonstrated\s+in\s+professional)\b",
    re.I,
)

_ACKNOWLEDGES_SKILL_EVIDENCE = re.compile(
    r"\b(?:used|uses|using|built|trained|implemented|developed|applied|created|"
    r"learned|learning|studied|studying|completed|participated\s+in|"
    r"lists?|listed|mentions?|mentioned|stated?|coursework|thesis|academic|"
    r"university|college|personal\s+projects?|projects?|research|pilots?|"
    r"skills?\s+(?:section|list)|experience\s+with)\b",
    re.I,
)

_REJECTS_COMMERCIAL_EMPLOYMENT = re.compile(
    r"\b(?:lack(?:s|ed|ing)?|no|not|never|without|missing|fails?\s+to|"
    r"does(?:n['’]?t|\s+not)|did(?:n['’]?t|\s+not))\s+[^.!?]{0,80}"
    r"\b(?:commercial|paid|full[ -]time|corporate|enterprise|production[ -]grade|"
    r"production|deployment|deployed|"
    r"professional\s+(?:employment|workplace|work|experience|role|setting|job)|"
    r"work\s+history|employment\s+history)\b",
    re.I,
)

# Narrowed work-application objection: only fires when skill evidence is acknowledged
# AND rejected solely for lacking commercial/paid/full-time employment.
_WORK_APPLICATION_OBJECTION = _REJECTS_COMMERCIAL_EMPLOYMENT


def ordinary_named_skill(req: ValidatedRequirement) -> bool:
    """True only for a bare single skill with no JD-stated work/depth condition.

    The requirement type alone is insufficient: inaccurate typing cannot
    cancel explicit constraints still present in the frozen JD quotation.
    """
    if req.constraint.kind != "skill" or req.constraint.operator != "single":
        return False
    name = normalize_whitespace(req.name).strip(" .;:").casefold()
    source = normalize_whitespace(req.jd_evidence).strip(" .;:").casefold()
    return bool(name and name == source and not _EXPLICIT_SCOPE.search(source))


def unstated_work_objection(req: ValidatedRequirement, reason: str) -> bool:
    """Identify an added work-history criterion, never an absent skill itself.

    This is a *reason-validity* warning, not proof that any CV meets the skill.
    Rejecting the reason cannot automatically produce Found.
    """
    if not ordinary_named_skill(req) or not reason:
        return False
    # A statement that the extra threshold is NOT required is compliant.
    if re.search(r"\b(?:professional|production|commercial)\s+"
                 r"(?:experience|use|deployment)\s+(?:is|was)\s+not\s+required\b",
                 reason, re.I):
        return False
    return bool(_ACKNOWLEDGES_SKILL_EVIDENCE.search(reason)
                and _REJECTS_COMMERCIAL_EMPLOYMENT.search(reason))
