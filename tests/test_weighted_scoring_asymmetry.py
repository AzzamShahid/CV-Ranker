"""Unit tests for Pass 3 scoring weight asymmetry, no double-counting, and 100.00 normalization."""
import pytest
from cv_ranker.schemas import (
    CandidateResult, RankingReport, RequirementAssessment,
    RequirementConstraint, ValidatedRequirement,
)
from cv_ranker.weighted_scoring import (
    ScoreWeights, allocation_bucket, even_requirement_shares,
    requirement_bucket, weighted_candidate, weighted_leaderboard,
)


def make_req(rid: str, priority: str = "required", kind: str = "skill", minimum_years: float | None = None) -> ValidatedRequirement:
    return ValidatedRequirement(
        requirement_id=rid,
        name=f"Requirement {rid}",
        priority=priority,
        jd_evidence=f"Evidence for {rid}",
        constraint=RequirementConstraint(kind=kind, minimum_years=minimum_years),
    )


def make_candidate(name: str, requirements: list[ValidatedRequirement], found_ids: set[str]) -> CandidateResult:
    return CandidateResult(
        candidate_name=name,
        candidate_source=f"uploaded://{name}.txt",
        primary_score=100.0,
        evaluation_mode="llm_assessed",
        assessments=[
            RequirementAssessment(
                requirement_id=r.requirement_id,
                status="matched" if r.requirement_id in found_ids else "not_matched",
                unified_status="Found" if r.requirement_id in found_ids else "Not Found",
                assessment_state="verified",
                reason=f"Assessment result for {r.requirement_id}",
            )
            for r in requirements
        ],
    )


def make_report(requirements: list[ValidatedRequirement], candidates: list[CandidateResult]) -> RankingReport:
    return RankingReport(
        job_description_source="doc_test_jd",
        original_jd_text="Approved Job Description",
        jd_validation_mode="llm_validated",
        yake_candidates=[],
        requirements=requirements,
        candidates=candidates,
    )


def test_required_skill_weight_strictly_ge_2_5x_preferred_skill_weight():
    """Invariant 3: Per-item weight of a Required skill is strictly >= 2.5x the per-item weight of a Preferred skill."""
    # Standard mixed JD: 4 required skills, 3 preferred skills
    reqs = [
        make_req("R001", priority="required", kind="experience", minimum_years=3.0),
        make_req("R002", priority="required", kind="education"),
        make_req("R003", priority="required", kind="skill"),
        make_req("R004", priority="required", kind="skill"),
        make_req("R005", priority="required", kind="skill"),
        make_req("R006", priority="required", kind="skill"),
        make_req("P001", priority="preferred", kind="skill"),
        make_req("P002", priority="preferred", kind="skill"),
        make_req("P003", priority="preferred", kind="skill"),
    ]
    shares = even_requirement_shares(reqs)
    req_skill_share = shares["R003"]
    pref_skill_share = shares["P001"]

    ratio = req_skill_share / pref_skill_share
    assert ratio >= 2.5, f"Expected ratio >= 2.5, got {ratio:.4f}"
    assert ratio <= 3.0, f"Expected ratio <= 3.0, got {ratio:.4f}"
    assert pytest.approx(ratio, rel=1e-5) == 2.75

    # Check total JD shares sum to exactly 100.0%
    jd_req_ids = [r.requirement_id for r in reqs if allocation_bucket(r) == "jd"]
    total_jd_shares = sum(shares[rid] for rid in jd_req_ids)
    assert pytest.approx(total_jd_shares, rel=1e-5) == 100.0


def test_total_possible_weight_sums_to_100_across_jd_shapes():
    """Invariant 1: Total possible weight sums to 100.00 (+/- 0.01) with standard, zero-preferred, zero-education, and zero-experience JDs."""
    weights = ScoreWeights()

    # Shape 1: Standard full JD (Experience + Education + Required JD + Preferred JD)
    std_reqs = [
        make_req("EXP", priority="required", kind="experience", minimum_years=3.0),
        make_req("EDU", priority="required", kind="education"),
        make_req("REQ1", priority="required", kind="skill"),
        make_req("REQ2", priority="required", kind="skill"),
        make_req("PREF1", priority="preferred", kind="skill"),
        make_req("PREF2", priority="preferred", kind="skill"),
    ]
    all_found = {r.requirement_id for r in std_reqs}
    cand_std = make_candidate("Perfect Standard", std_reqs, all_found)
    rep_std = make_report(std_reqs, [cand_std])
    res_std = weighted_candidate(rep_std, cand_std, weights)
    assert res_std["score"] == pytest.approx(100.00, abs=0.01)
    total_possible_std = sum(c["possible_points"] for c in res_std["requirement_contributions"])
    assert total_possible_std == pytest.approx(100.00, abs=0.01)

    # Shape 2: Zero-preferred JD (Only Required skills)
    zero_pref_reqs = [
        make_req("EXP", priority="required", kind="experience", minimum_years=3.0),
        make_req("EDU", priority="required", kind="education"),
        make_req("REQ1", priority="required", kind="skill"),
        make_req("REQ2", priority="required", kind="skill"),
    ]
    cand_zp = make_candidate("Zero Pref", zero_pref_reqs, {r.requirement_id for r in zero_pref_reqs})
    rep_zp = make_report(zero_pref_reqs, [cand_zp])
    res_zp = weighted_candidate(rep_zp, cand_zp, weights)
    assert res_zp["score"] == pytest.approx(100.00, abs=0.01)
    total_possible_zp = sum(c["possible_points"] for c in res_zp["requirement_contributions"])
    assert total_possible_zp == pytest.approx(100.00, abs=0.01)

    # Shape 3: Zero-education JD (No Education criteria, points renormalize across Exp + JD)
    zero_edu_reqs = [
        make_req("EXP", priority="required", kind="experience", minimum_years=3.0),
        make_req("REQ1", priority="required", kind="skill"),
        make_req("REQ2", priority="required", kind="skill"),
        make_req("PREF1", priority="preferred", kind="skill"),
    ]
    cand_ze = make_candidate("Zero Edu", zero_edu_reqs, {r.requirement_id for r in zero_edu_reqs})
    rep_ze = make_report(zero_edu_reqs, [cand_ze])
    res_ze = weighted_candidate(rep_ze, cand_ze, weights)
    assert res_ze["score"] == pytest.approx(100.00, abs=0.01)
    total_possible_ze = sum(c["possible_points"] for c in res_ze["requirement_contributions"])
    assert total_possible_ze == pytest.approx(100.00, abs=0.01)

    # Shape 4: Zero-experience JD (No Experience criteria, points renormalize across Edu + JD)
    zero_exp_reqs = [
        make_req("EDU", priority="required", kind="education"),
        make_req("REQ1", priority="required", kind="skill"),
        make_req("PREF1", priority="preferred", kind="skill"),
    ]
    cand_zx = make_candidate("Zero Exp", zero_exp_reqs, {r.requirement_id for r in zero_exp_reqs})
    rep_zx = make_report(zero_exp_reqs, [cand_zx])
    res_zx = weighted_candidate(rep_zx, cand_zx, weights)
    assert res_zx["score"] == pytest.approx(100.00, abs=0.01)
    total_possible_zx = sum(c["possible_points"] for c in res_zx["requirement_contributions"])
    assert total_possible_zx == pytest.approx(100.00, abs=0.01)


def test_experience_and_education_criteria_scored_in_exactly_one_bucket_no_double_counting():
    """Invariant 2: Experience and Education criteria are scored in exactly one bucket (no double-counting)."""
    reqs = [
        make_req("R001", priority="required", kind="experience", minimum_years=3.0),
        make_req("R002", priority="required", kind="education"),
        make_req("R003", priority="required", kind="skill"),
        make_req("P001", priority="preferred", kind="skill"),
    ]

    # Verify allocation buckets
    assert allocation_bucket(reqs[0]) == "experience"
    assert allocation_bucket(reqs[1]) == "education"
    assert allocation_bucket(reqs[2]) == "jd"
    assert allocation_bucket(reqs[3]) == "jd"

    # Candidate with only R001 (Experience) and R002 (Education)
    cand_exp_edu = make_candidate("Tenure and Degree Only", reqs, {"R001", "R002"})
    rep = make_report(reqs, [cand_exp_edu])
    weights = ScoreWeights(experience=10, education=10, jd=80)
    res = weighted_candidate(rep, cand_exp_edu, weights)

    contributions = {c["requirement_id"]: c for c in res["requirement_contributions"]}

    # R001 must only earn points in experience bucket (10.0 points)
    assert contributions["R001"]["category"] == "experience"
    assert contributions["R001"]["possible_points"] == pytest.approx(10.0, abs=0.001)
    assert contributions["R001"]["earned_points"] == pytest.approx(10.0, abs=0.001)

    # R002 must only earn points in education bucket (10.0 points)
    assert contributions["R002"]["category"] == "education"
    assert contributions["R002"]["possible_points"] == pytest.approx(10.0, abs=0.001)
    assert contributions["R002"]["earned_points"] == pytest.approx(10.0, abs=0.001)

    # Neither R001 nor R002 appears in the JD category
    jd_contrib_ids = [c["requirement_id"] for c in res["requirement_contributions"] if c["category"] == "jd"]
    assert "R001" not in jd_contrib_ids
    assert "R002" not in jd_contrib_ids

    # Candidate only earns exactly 20.0 points (10 + 10), zero points from JD pool
    assert res["score"] == 20.0
