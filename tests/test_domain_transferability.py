from __future__ import annotations

import pytest
from cv_ranker.schemas import (
    EvidenceCitation,
    RequirementAssessment,
    RequirementConstraint,
    ValidatedRequirement,
)
from cv_ranker.segments import ResumeSegment, segment_resume
from cv_ranker.qualification_validation import (
    _disciplines_are_related,
    _line_claims,
    apply_qualification_checks,
    check_qualification,
)
from cv_ranker.experience_validation import (
    _contrasted_work_overlap,
    _model_describes_related_work,
    apply_experience_checks,
)
from cv_ranker.compound_validation import apply_compound_checks, evaluate_compound
from cv_ranker.evidence_bridge import _BRIDGE_COMPARISON, performed_functional_bridge


def test_disciplines_are_related_computing_and_adjacent():
    # Computing family
    assert _disciplines_are_related("Computer Science", "Software Engineering")
    assert _disciplines_are_related("Computer Science", "Information Technology")
    assert _disciplines_are_related("Computer Science", "Computer Engineering")
    assert _disciplines_are_related("Computer Science", "Data Science")
    assert _disciplines_are_related("Computer Science", "Statistics")
    assert _disciplines_are_related("Software Engineering", "Computer Science")
    assert _disciplines_are_related("Data Science", "Machine Learning")

    # Business family
    assert _disciplines_are_related("Business Administration", "Finance")
    assert _disciplines_are_related("Management", "Marketing")

    # Engineering family
    assert _disciplines_are_related("Electrical Engineering", "Electronic Engineering")

    # Negative / unrelated
    assert not _disciplines_are_related("Computer Science", "History")
    assert not _disciplines_are_related("Computer Science", "Fine Arts")
    assert not _disciplines_are_related("Accounting", "Nursing")


def test_line_claims_preserves_redacted_graduation_year():
    text = "Education\nBS Software Engineering | Tech University, 2021"
    segments = segment_resume(text)
    # Even if segments have redacted tokens
    lines = _line_claims(text, segments)
    assert any("Software Engineering" in line and seg.section == "education" for line, seg in lines)


def test_apply_qualification_checks_upgrades_related_domain_to_transferable():
    req = ValidatedRequirement(
        requirement_id="R002",
        name="Completed Bachelor's degree in Computer Science",
        priority="required",
        jd_evidence="Completed Bachelor's degree in Computer Science",
        constraint=RequirementConstraint(
            kind="education",
            operator="single",
            degree_level="bachelor",
            field_of_study="Computer Science",
        ),
    )
    cv_text = "Education\nBS Software Engineering | Metropolitan Institute, 2020\nKey coursework in algorithms."
    row = RequirementAssessment(
        requirement_id="R002",
        status="not_matched",
        unified_status="Not Found",
        assessment_state="verified",
        evidence=None,
        evidence_ids=[],
        evidence_segments=[],
        reason="Does not hold exact Computer Science degree.",
    )
    res, notes, changed = apply_qualification_checks(
        requirements=[req], assessments=[row], resume_text=cv_text
    )
    assert len(res) == 1
    assert res[0].status == "not_matched"  # 0 direct points!
    assert res[0].unified_status == "Transferable"  # Highlighted for HR review
    assert res[0].review_recommended is True
    assert "Software Engineering" in res[0].reason
    assert "related" in res[0].reason.lower()


def test_apply_qualification_checks_preserves_exact_match_as_found():
    req = ValidatedRequirement(
        requirement_id="R002",
        name="Completed Bachelor's degree in Computer Science",
        priority="required",
        jd_evidence="Completed Bachelor's degree in Computer Science",
        constraint=RequirementConstraint(
            kind="education",
            operator="single",
            degree_level="bachelor",
            field_of_study="Computer Science",
        ),
    )
    cv_text = "Education\nBachelor of Science in Computer Science | City College, 2019"
    row = RequirementAssessment(
        requirement_id="R002",
        status="not_matched",
        unified_status="Not Found",
        assessment_state="verified",
        evidence=None,
        evidence_ids=[],
        evidence_segments=[],
        reason="Initial review.",
    )
    res, notes, changed = apply_qualification_checks(
        requirements=[req], assessments=[row], resume_text=cv_text
    )
    assert len(res) == 1
    assert res[0].status == "matched"
    assert res[0].unified_status == "Found"


def test_experience_validation_contrasted_work_overlap_single_word_subject():
    req = ValidatedRequirement(
        requirement_id="R001",
        name="3+ years of DevOps experience",
        priority="required",
        jd_evidence="3+ years of DevOps experience",
        constraint=RequirementConstraint(
            kind="experience",
            operator="single",
            subject="DevOps",
            minimum_years=3.0,
        ),
    )
    row = RequirementAssessment(
        requirement_id="R001",
        status="not_matched",
        unified_status="Not Found",
        assessment_state="verified",
        evidence_ids=["S1"],
        evidence_segments=[
            EvidenceCitation(
                segment_id="S1",
                section="summary",
                text="Senior Infrastructure Engineer with 4 years managing cloud deployments, CI/CD, and DevOps pipelines.",
            )
        ],
        reason="Candidate worked in infrastructure and CI/CD rather than direct DevOps title.",
    )
    assert _contrasted_work_overlap(req, row) is True


def test_compound_validation_preserves_transferable_status():
    req = ValidatedRequirement(
        requirement_id="R003",
        name="Experience with Docker or Kubernetes",
        priority="required",
        jd_evidence="Experience with Docker or Kubernetes",
        constraint=RequirementConstraint(
            kind="skill",
            operator="any_of",
            options=["Docker", "Kubernetes"],
        ),
    )
    cv_text = "Experience\nManaged containerization using Containerd and Podman across production nodes."
    row = RequirementAssessment(
        requirement_id="R003",
        status="not_matched",
        unified_status="Transferable",
        assessment_state="verified",
        evidence="Managed containerization using Containerd and Podman",
        evidence_ids=["S10"],
        evidence_segments=[
            EvidenceCitation(
                segment_id="S10",
                section="experience",
                text="Managed containerization using Containerd and Podman across production nodes.",
            )
        ],
        reason="Candidate used alternative container engines (Containerd, Podman) with transferable skills.",
    )
    res, notes, changed = apply_compound_checks(
        requirements=[req], assessments=[row], resume_text=cv_text
    )
    assert len(res) == 1
    assert res[0].unified_status == "Transferable"
    assert res[0].review_recommended is True


def test_bridge_comparison_regex_matches_adjacent_tools():
    text1 = "Achieved similar functionality using FastAPI instead of Flask"
    text2 = "Built equivalent workflows with GCP Cloud Run transitioned from AWS"
    text3 = "Transferable stack experience with PostgreSQL and MySQL"
    assert _BRIDGE_COMPARISON.search(text1) is not None
    assert _BRIDGE_COMPARISON.search(text2) is not None
    assert _BRIDGE_COMPARISON.search(text3) is not None
