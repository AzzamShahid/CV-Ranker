"""Pass 1 Contract Invariant Tests.

Verifies:
1. Invariant A: Narrowed _WORK_APPLICATION_OBJECTION and _enforce_frozen_skill_scope
2. Invariant B: Multi-role tenure validation for relevant vs unrelated roles
3. Invariant C: Degree transferability & statutory license enforcement
4. Invariant D: Prompt synchronization and acronym support
"""

import pytest
from cv_ranker.criteria_scope import (
    ordinary_named_skill,
    unstated_work_objection,
)
from cv_ranker.experience_validation import (
    apply_experience_checks,
    check_experience,
)
from cv_ranker.qualification_validation import (
    apply_qualification_checks,
    check_qualification,
    _accepted_degree_field,
)
from cv_ranker.schemas import (
    EvidenceCitation,
    RequirementAssessment,
    RequirementConstraint,
    ValidatedRequirement,
)
from cv_ranker.segments import ResumeSegment
from cv_ranker.unified import (
    _enforce_frozen_skill_scope,
)


def test_invariant_a1_ordinary_negative_does_not_trigger_objection():
    """Case 1: 'The candidate has no project or work experience with Google Cloud'
    MUST remain Not Found (does NOT trigger objection).
    """
    req = ValidatedRequirement(
        requirement_id="R001",
        name="Google Cloud",
        priority="required",
        jd_evidence="Google Cloud",
        constraint=RequirementConstraint(
            kind="skill",
            operator="single",
        ),
    )
    reason = "The candidate has no project or work experience with Google Cloud"
    
    # 1. unstated_work_objection must NOT trigger
    assert unstated_work_objection(req, reason) is False

    # 2. _enforce_frozen_skill_scope leaves it as verified Not Found
    row = RequirementAssessment(
        requirement_id="R001",
        status="not_matched",
        unified_status="Not Found",
        assessment_state="verified",
        evidence_ids=[],
        evidence_segments=[],
        reason=reason,
    )
    result = _enforce_frozen_skill_scope(req, row, {}, independently_reviewed=False)
    assert result.assessment_state == "verified"
    assert result.unified_status == "Not Found"


def test_invariant_a2_acknowledged_skill_lacking_commercial_employment():
    """Case 2: 'Candidate used NLP in university thesis projects but lacks commercial employment experience'
    MUST trigger single re-evaluation, not silent unverified.
    """
    req = ValidatedRequirement(
        requirement_id="R002",
        name="NLP",
        priority="required",
        jd_evidence="NLP",
        constraint=RequirementConstraint(
            kind="skill",
            operator="single",
        ),
    )
    reason = "Candidate used NLP in university thesis projects but lacks commercial employment experience"

    # 1. unstated_work_objection MUST trigger
    assert unstated_work_objection(req, reason) is True

    # 2. On first evaluation, it schedules re-evaluation (pending)
    orig_seg = ResumeSegment(
        segment_id="S01",
        section="projects",
        text="Used NLP in university thesis projects to train language models.",
    )
    row = RequirementAssessment(
        requirement_id="R002",
        status="not_matched",
        unified_status="Not Found",
        assessment_state="verified",
        evidence_ids=["S01"],
        evidence_segments=[EvidenceCitation(segment_id="S01", section="projects", text=orig_seg.text)],
        reason=reason,
    )
    first_result = _enforce_frozen_skill_scope(req, row, {"S01": orig_seg}, independently_reviewed=False)
    assert first_result.assessment_state == "unverified"
    assert first_result.current_decision is not None
    assert first_result.current_decision.processing_state == "pending"

    # 3. After single re-evaluation (independently_reviewed=True), it completes with verified decision
    second_result = _enforce_frozen_skill_scope(req, row, {"S01": orig_seg}, independently_reviewed=True)
    assert second_result.assessment_state == "verified"
    assert second_result.current_decision is not None
    assert second_result.current_decision.processing_state == "completed"


def test_invariant_b1_two_relevant_roles_recent_cited_only():
    """Case 1: Two relevant roles (2 yrs Senior Dev + 2 yrs Software Dev, JD asks 3+ yrs)
    with bullets cited only from the recent role -> MUST pass (matched, 48 months).
    """
    req = ValidatedRequirement(
        requirement_id="R010",
        name="Software Development Experience",
        priority="required",
        jd_evidence="At least 3 years of software development experience required",
        constraint=RequirementConstraint(
            kind="experience",
            operator="single",
            subject="Software Development",
            minimum_years=3.0,
            experience_mode="tenure",
        ),
    )
    cv_text = (
        "Experience\n"
        "Senior Software Developer | Tech Corp | Jan 2022 - Jan 2024\n"
        "- Built high-performance backend microservices in Python and Go.\n"
        "Software Developer | Startup Inc | Jan 2020 - Jan 2022\n"
        "- Developed web applications and REST APIs using Python and Django.\n"
    )
    from cv_ranker.segments import segment_resume
    segments = segment_resume(cv_text)
    
    # LLM cited bullets ONLY from the recent role (Senior Dev)
    recent_duty_id = next(s.segment_id for s in segments if "microservices" in s.text)
    row = RequirementAssessment(
        requirement_id="R010",
        status="matched",
        unified_status="Found",
        assessment_state="verified",
        evidence_ids=[recent_duty_id],
        evidence_segments=[EvidenceCitation(segment_id=recent_duty_id, section="experience", text="Built high-performance...")],
        reason="The candidate has 4 years of software development experience.",
    )
    final, warnings, changed = apply_experience_checks(
        requirements=[req],
        assessments=[row],
        resume_text=cv_text,
    )
    assert len(final) == 1
    assert final[0].status == "matched"
    assert final[0].unified_status == "Found"
    # Ensure dated headings for both relevant roles are accounted for
    assert any("Senior Software Developer" in s.text for s in final[0].evidence_segments)
    assert any("Software Developer | Startup Inc" in s.text for s in final[0].evidence_segments)


def test_invariant_b2_mixed_roles_does_not_count_retail_cashier():
    """Case 2: Mixed roles (2 yrs Software Dev + 2 yrs Retail Cashier, JD asks 3+ yrs Software Dev)
    -> MUST NOT count the Retail Cashier role toward engineering tenure.
    """
    req = ValidatedRequirement(
        requirement_id="R011",
        name="Software Development Experience",
        priority="required",
        jd_evidence="At least 3 years of software development experience required",
        constraint=RequirementConstraint(
            kind="experience",
            operator="single",
            subject="Software Development",
            minimum_years=3.0,
            experience_mode="tenure",
        ),
    )
    cv_text = (
        "Experience\n"
        "Software Developer | Tech Corp | Jan 2022 - Jan 2024\n"
        "- Developed backend web applications in Python\n"
        "Retail Cashier | Supermarket Inc | Jan 2020 - Jan 2022\n"
        "- Operated cash register and assisted customers at checkout\n"
    )
    from cv_ranker.segments import segment_resume
    segments = segment_resume(cv_text)

    dev_duty_id = next(s.segment_id for s in segments if "Developed backend" in s.text)
    row = RequirementAssessment(
        requirement_id="R011",
        status="matched",
        unified_status="Found",
        assessment_state="verified",
        evidence_ids=[dev_duty_id],
        evidence_segments=[EvidenceCitation(segment_id=dev_duty_id, section="experience", text="Developed backend web applications in Python")],
        reason="Candidate has 4 years total work history.",
    )
    final, warnings, changed = apply_experience_checks(
        requirements=[req],
        assessments=[row],
        resume_text=cv_text,
    )
    assert len(final) == 1
    # Cashier cannot be counted toward software dev tenure -> 24 mos < 36 mos minimum
    assert final[0].status != "matched"
    assert final[0].status in {"uncertain", "not_matched"}


def test_invariant_c_adjacent_degrees_and_statutory_licenses():
    """Invariant C:
    1. Adjacent degree with 'or related field' -> Found.
    2. Adjacent degree without 'or related field' -> Transferable.
    3. Statutory license -> strictly exact match only.
    """
    # 1. Degree with 'or related field'
    req_related = ValidatedRequirement(
        requirement_id="R020",
        name="Degree in Computer Science",
        priority="required",
        jd_evidence="Bachelor's degree in Computer Science or related field required",
        constraint=RequirementConstraint(
            kind="education",
            operator="single",
            degree_level="bachelor",
            field_of_study="Computer Science",
        ),
    )
    # 1. Degree with 'or related field' allows semantic model Found to be retained
    cv_text = (
        "Education\n"
        "Bachelor of Science in Software Engineering, Graduated 2022\n"
    )
    from cv_ranker.segments import segment_resume
    segments = segment_resume(cv_text)
    edu_id = segments[0].segment_id

    row_found = RequirementAssessment(
        requirement_id="R020",
        status="matched",
        unified_status="Found",
        assessment_state="verified",
        evidence_ids=[edu_id],
        evidence_segments=[EvidenceCitation(segment_id=edu_id, section="education", text=segments[0].text)],
        reason="Candidate holds BS in Software Engineering which is an accepted related field to Computer Science.",
    )
    final_related, _, _ = apply_qualification_checks(
        requirements=[req_related],
        assessments=[row_found],
        resume_text=cv_text,
    )
    assert final_related[0].unified_status == "Found"
    assert final_related[0].status == "matched"

    # 2. Degree without 'or related field'
    req_exact = ValidatedRequirement(
        requirement_id="R021",
        name="Degree in Computer Science",
        priority="required",
        jd_evidence="Bachelor's degree in Computer Science required",
        constraint=RequirementConstraint(
            kind="education",
            operator="single",
            degree_level="bachelor",
            field_of_study="Computer Science",
        ),
    )
    assert _accepted_degree_field(req_exact, "Software Engineering") is False

    cv_text = (
        "Education\n"
        "Bachelor of Science in Software Engineering, Graduated 2022\n"
    )
    from cv_ranker.segments import segment_resume
    segments = segment_resume(cv_text)
    edu_id = segments[0].segment_id

    row = RequirementAssessment(
        requirement_id="R021",
        status="not_matched",
        unified_status="Not Found",
        assessment_state="verified",
        evidence_ids=[edu_id],
        evidence_segments=[EvidenceCitation(segment_id=edu_id, section="education", text=segments[0].text)],
        reason="Candidate holds BS in Software Engineering which is related to Computer Science.",
    )
    final, notes, changed = apply_qualification_checks(
        requirements=[req_exact],
        assessments=[row],
        resume_text=cv_text,
    )
    assert len(final) == 1
    # Preserves Transferable for adjacent academic field
    assert final[0].unified_status == "Transferable"

    # 3. Statutory license: RN Nursing License must NOT match Pharmacy or other credential
    req_license = ValidatedRequirement(
        requirement_id="R030",
        name="Registered Nurse License",
        priority="required",
        jd_evidence="Must hold an active Registered Nurse (RN) license",
        constraint=RequirementConstraint(
            kind="license",
            operator="single",
        ),
    )
    nurse_check = check_qualification(req_license, "Certifications\nActive Pharmacy Technician License")
    assert nurse_check is not None
    assert nurse_check.outcome == "mismatch"


def test_pass1_cs_degree_without_or_related_field_preserves_transferable_and_rejects_cna_for_rn():
    """Verify that 'Completed Bachelor's degree in Computer Science' (WITHOUT 'or related field')
    preserves Transferable (not overwritten to Not Found) for a BS in Software Engineering,
    while still strictly rejecting CNA for an RN license.
    """
    from cv_ranker.requirement_typing import classify_requirement

    # 1. CS degree WITHOUT 'or related field' vs BS in Software Engineering
    jd_cs = "Completed Bachelor's degree in Computer Science."
    req_cs = ValidatedRequirement(
        requirement_id="R050",
        name=jd_cs,
        jd_evidence=jd_cs,
        priority="required",
    )
    req_cs = req_cs.model_copy(update={"constraint": classify_requirement(req_cs, jd_cs)})
    assert req_cs.constraint.degree_level == "bachelor"
    assert req_cs.constraint.field_of_study == "Computer Science"

    cv_edu = "Education:\nBachelor of Science in Software Engineering (2018 - 2022)"
    cite_edu = EvidenceCitation(
        segment_id="S050",
        section="education",
        text="Bachelor of Science in Software Engineering (2018 - 2022)",
    )
    row_cs = RequirementAssessment(
        requirement_id="R050",
        status="uncertain",
        unified_status="Transferable",
        assessment_state="verified",
        evidence_ids=["S050"],
        evidence_segments=[cite_edu],
        reason="Candidate holds BS in Software Engineering which is adjacent to Computer Science.",
    )
    checked_cs, notes_cs, changed_cs = apply_qualification_checks(
        requirements=[req_cs],
        assessments=[row_cs],
        resume_text=cv_edu,
    )
    assert len(checked_cs) == 1
    # MUST preserve Transferable (not overwritten to Not Found)
    assert checked_cs[0].unified_status == "Transferable"
    assert checked_cs[0].status == "not_matched"

    # 2. Statutory license: Hold a valid Registered Nurse (RN) license vs CNA
    jd_rn = "Hold a valid Registered Nurse (RN) license."
    req_rn = ValidatedRequirement(
        requirement_id="R051",
        name=jd_rn,
        jd_evidence=jd_rn,
        priority="required",
    )
    req_rn = req_rn.model_copy(update={"constraint": classify_requirement(req_rn, jd_rn)})

    cv_cna = "Certifications:\nCertified Nursing Assistant (CNA) - Active"
    cite_cna = EvidenceCitation(
        segment_id="S051",
        section="certifications",
        text="Certified Nursing Assistant (CNA) - Active",
    )
    row_rn = RequirementAssessment(
        requirement_id="R051",
        status="uncertain",
        unified_status="Transferable",
        assessment_state="verified",
        evidence_ids=["S051"],
        evidence_segments=[cite_cna],
        reason="Candidate holds CNA which is in healthcare/nursing domain.",
    )
    checked_rn, notes_rn, changed_rn = apply_qualification_checks(
        requirements=[req_rn],
        assessments=[row_rn],
        resume_text=cv_cna,
    )
    assert len(checked_rn) == 1
    # Statutory license MUST NOT preserve Transferable for CNA; strictly overwritten to Not Found
    assert checked_rn[0].unified_status == "Not Found"
    assert checked_rn[0].status != "matched"


def test_pass1_enforce_frozen_skill_scope_full_reevaluation_loop():
    """Verify the full _enforce_frozen_skill_scope re-evaluation loop:
    1. independently_reviewed=False triggers a single re-ask (pending / unverified)
       when commercial employment was incorrectly demanded for a skill.
    2. Re-ask resolves cleanly to Found / verified / completed when the LLM
       confirms skill presence without commercial employment.
    """
    from cv_ranker.decision_contract import completed

    req = ValidatedRequirement(
        requirement_id="R060",
        name="NLP",
        priority="required",
        jd_evidence="NLP",
        constraint=RequirementConstraint(
            kind="skill",
            operator="single",
        ),
    )
    orig_seg = ResumeSegment(
        segment_id="S060",
        section="projects",
        text="Built NLP pipeline using transformers for text classification in thesis project.",
    )
    citation = EvidenceCitation(
        segment_id="S060",
        section="projects",
        text=orig_seg.text,
    )

    # Initial model evaluation: mistakenly rejected solely for lacking commercial/paid work
    initial_row = RequirementAssessment(
        requirement_id="R060",
        status="not_matched",
        unified_status="Not Found",
        assessment_state="verified",
        evidence_ids=["S060"],
        evidence_segments=[citation],
        reason="Candidate used NLP in university thesis projects but lacks commercial employment experience.",
    )

    # Step 1: independently_reviewed=False triggers single re-ask
    step1 = _enforce_frozen_skill_scope(
        req, initial_row, {"S060": orig_seg}, independently_reviewed=False
    )
    assert step1.assessment_state == "unverified"
    assert step1.unified_status is None
    assert step1.current_decision is not None
    assert step1.current_decision.processing_state == "pending"
    assert step1.review_recommended is True

    # Step 2: The model re-evaluates without commercial employment constraint
    # Model confirms skill presence
    re_eval_row = RequirementAssessment(
        requirement_id="R060",
        status="matched",
        unified_status="Found",
        assessment_state="verified",
        evidence_ids=["S060"],
        evidence_segments=[citation],
        current_decision=completed("Found", reason="Candidate demonstrated NLP skill in university thesis projects."),
        reason="Candidate demonstrated NLP skill in university thesis projects; commercial employment is not required.",
    )

    # Resolves cleanly with independently_reviewed=True
    step2 = _enforce_frozen_skill_scope(
        req, re_eval_row, {"S060": orig_seg}, independently_reviewed=True
    )
    assert step2.assessment_state == "verified"
    assert step2.status == "matched"
    assert step2.unified_status == "Found"
    assert step2.current_decision is not None
    assert step2.current_decision.processing_state == "completed"

