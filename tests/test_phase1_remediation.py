"""Test suite for Phase 1 remediation: Security, PII, Knockouts, and Human Oversight."""
import json
import pytest
from pathlib import Path

from backend.auth import AuthProvider, AuthUser
from backend.storage import Store
from cv_ranker.redaction import redact_resume_text
from cv_ranker.segments import segment_resume
from cv_ranker.schemas import (
    RankingReport, CandidateResult, ValidatedRequirement, RequirementAssessment
)
from cv_ranker.weighted_scoring import (
    ScoreWeights, weighted_leaderboard, candidate_knockout_tier
)


def test_modular_auth_provider():
    auth = AuthProvider()
    assert auth.mode == "local"
    # Local mode returns admin operator without config
    user = auth.authenticate(None)
    assert user.user_id == "local_operator"
    assert user.is_admin is True

    # Trusted proxy verification
    assert auth.is_proxy_trusted("127.0.0.1") is True
    assert auth.is_proxy_trusted("::1") is True
    assert auth.is_proxy_trusted("8.8.8.8") is False


def test_workspace_ownership_isolation(tmp_path):
    store = Store(tmp_path / "data")
    # Create workspace with owner A
    ws_a = store.create_workspace("Team Alpha WS", owner_id="user_alpha")
    assert ws_a["owner_id"] == "user_alpha"

    # User Alpha can access
    loaded_a = store.workspace(ws_a["id"], owner_id="user_alpha")
    assert loaded_a["id"] == ws_a["id"]

    # User Beta cannot access (IDOR blocked)
    from backend.storage import NotFound
    with pytest.raises(NotFound):
        store.workspace(ws_a["id"], owner_id="user_beta")

    # User Beta cannot delete User Alpha's workspace
    with pytest.raises(NotFound):
        store.delete_workspace(ws_a["id"], owner_id="user_beta")

    # User Alpha can delete their own workspace
    res = store.delete_workspace(ws_a["id"], owner_id="user_alpha")
    assert res["deleted"] == ws_a["id"]


def test_targeted_deterministic_pii_redaction():
    cv_sample = """JOHNATHAN DOE, Engr.
Senior QA Lead · High Speed Machinery Specialist
New York, USA | +1 555 123 4567 | john.doe@example.com | License: PE-98765
Professional Summary
Seasoned engineering lead with 8 years of experience managing Toyota JAT810 and Picanol OmniPlus looms.
Education
B.Sc. Mechanical Engineering
2012 – 2016
State University | PEC Accredited
Experience
Senior Quality Engineer
Jan 2018 – Present
Acme Textiles Ltd.
• Managed ASTM D5430 4-point fabric inspection and ASTM D5034 breaking strength testing."""

    redacted = redact_resume_text(cv_sample)

    # 1. Name is redacted
    assert "JOHNATHAN DOE" not in redacted
    assert "[CANDIDATE_NAME]" in redacted

    # 2. Contact details are redacted
    assert "john.doe@example.com" not in redacted
    assert "[EMAIL_REDACTED]" in redacted
    assert "+1 555 123 4567" not in redacted
    assert "[PHONE_REDACTED]" in redacted

    # 3. Graduation year in education is redacted to eliminate age bias
    assert "2012 – 2016" not in redacted
    assert "[GRADUATION_YEAR]" in redacted

    # 4. Domain entities, license ID, and work history dates are PRESERVED
    assert "PE-98765" in redacted
    assert "Toyota JAT810" in redacted
    assert "Picanol OmniPlus" in redacted
    assert "ASTM D5430" in redacted
    assert "ASTM D5034" in redacted
    assert "Jan 2018 – Present" in redacted
    assert "Acme Textiles Ltd." in redacted


def test_segment_resume_includes_redaction():
    text = "Jane Smith\njane.smith@corp.com\nExperience\nSoftware Dev\n2020 - 2023\nBuilt Python APIs."
    segs = segment_resume(text, redact=True)
    seg_texts = " ".join(s.text for s in segs)
    assert "Jane Smith" not in seg_texts
    assert "jane.smith@corp.com" not in seg_texts
    assert "[CANDIDATE_NAME]" in seg_texts
    assert "[EMAIL_REDACTED]" in seg_texts
    assert "Python APIs" in seg_texts


def test_tiered_knockout_gating():
    reqs = [
        ValidatedRequirement(requirement_id="R1", name="Statutory License", priority="required", jd_evidence="Must hold License"),
        ValidatedRequirement(requirement_id="R2", name="Python Tooling", priority="preferred", jd_evidence="Python preferred"),
    ]

    # Qualified candidate: met license and python
    cand_eligible = CandidateResult(
        candidate_name="Eligible Engineer",
        candidate_source="eligible.pdf",
        assessments=[
            RequirementAssessment(requirement_id="R1", assessment_state="verified", status="matched", unified_status="Found"),
            RequirementAssessment(requirement_id="R2", assessment_state="verified", status="matched", unified_status="Found"),
        ]
    )

    # Missing knockout candidate: no license, but knows Python
    cand_ineligible = CandidateResult(
        candidate_name="Ineligible Applicant",
        candidate_source="ineligible.pdf",
        assessments=[
            RequirementAssessment(requirement_id="R1", assessment_state="verified", status="not_matched", unified_status="Not Found"),
            RequirementAssessment(requirement_id="R2", assessment_state="verified", status="matched", unified_status="Found"),
        ]
    )

    tier_e, label_e, missing_e = candidate_knockout_tier(
        RankingReport(requirements=reqs, candidates=[cand_eligible], job_description_source="jd", jd_validation_mode="live", yake_candidates=[]),
        cand_eligible
    )
    assert tier_e == 1
    assert "Tier 1" in label_e
    assert missing_e == []

    tier_i, label_i, missing_i = candidate_knockout_tier(
        RankingReport(requirements=reqs, candidates=[cand_ineligible], job_description_source="jd", jd_validation_mode="live", yake_candidates=[]),
        cand_ineligible
    )
    assert tier_i == 3
    assert "Tier 3" in label_i
    assert "Statutory License" in missing_i

    # Leaderboard ordering: Eligible must rank #1 even if Ineligible input first
    report = RankingReport(
        requirements=reqs,
        candidates=[cand_ineligible, cand_eligible],
        job_description_source="jd",
        jd_validation_mode="live",
        yake_candidates=[]
    )
    weights = ScoreWeights(experience=0, education=0, jd=100)
    leaderboard = weighted_leaderboard(report, weights)

    assert leaderboard[0]["candidate"] == "Eligible Engineer"
    assert leaderboard[0]["rank"] == 1
    assert leaderboard[0]["tier"] == 1

    assert leaderboard[1]["candidate"] == "Ineligible Applicant"
    assert leaderboard[1]["tier"] == 3
    assert "Statutory License" in leaderboard[1]["missing_knockouts"]
