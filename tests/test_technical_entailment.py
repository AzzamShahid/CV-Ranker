"""Tests for technical domain entailment, standard acronyms, and transferable preservation."""
import pytest
from cv_ranker.assessor import (
    _literal_initialism,
    _literal_initialism_guard,
    _technical_entailment_guard,
)
from cv_ranker.documents import extract_text
from cv_ranker.schemas import (
    EvidenceCitation,
    RequirementAssessment,
    RequirementConstraint,
    ValidatedRequirement,
)
from cv_ranker.segments import ResumeSegment, segment_resume
from cv_ranker.technical_entailment import get_technical_entailment_terms
from cv_ranker.unified import UnifiedItem, _final_unified_row


def make_req(rid: str, name: str, kind: str = "skill") -> ValidatedRequirement:
    return ValidatedRequirement(
        requirement_id=rid,
        name=name,
        jd_evidence=name,
        priority="required",
        constraint=RequirementConstraint(kind=kind, operator="single"),
    )


def test_standard_acronym_extraction():
    assert _literal_initialism(make_req("R1", "Machine Learning")) == "ML"
    assert _literal_initialism(make_req("R2", "Deep Learning")) == "DL"
    assert _literal_initialism(make_req("R3", "Natural Language Processing")) == "NLP"
    assert _literal_initialism(make_req("R4", "Artificial Intelligence")) == "AI"
    assert _literal_initialism(make_req("R5", "Computer Vision")) == "CV"


def test_technical_entailment_terms():
    ml_terms = get_technical_entailment_terms("Machine Learning")
    assert "scikit-learn" in ml_terms
    assert "pytorch" in ml_terms
    assert "xgboost" in ml_terms

    dl_terms = get_technical_entailment_terms("Deep Learning")
    assert "pytorch" in dl_terms
    assert "transformers" in dl_terms
    assert "neural networks" in dl_terms


def test_sara_cv_ml_and_dl_evaluation():
    text = extract_text("sample_data/applied_ai_documents/pdf/03_sara_functional_transfer.pdf")
    segments = segment_resume(text)
    original = {s.segment_id: s for s in segments}

    req_ml = make_req("R004", "Machine Learning")
    init_ml = _literal_initialism_guard(req_ml, segments)
    assert init_ml is not None
    assert init_ml.status == "matched"
    assert "S022" in init_ml.evidence_ids

    req_dl = make_req("R005", "Deep Learning")
    ent_dl = _technical_entailment_guard(req_dl, segments)
    assert ent_dl is not None
    assert ent_dl.status == "matched"
    assert any(sid in ["S005", "S023", "S035"] for sid in ent_dl.evidence_ids)

    # Test final unified row recovery from simulated LLM false negative
    dummy_row_ml = RequirementAssessment(
        requirement_id="R004",
        status="not_matched",
        reason="The candidate's experience includes NLP, ML, and LLM systems, but does not explicitly mention 'Machine Learning'.",
    )
    dummy_proposal_ml = UnifiedItem(
        requirement_id="R004",
        decision="not_found",
        evidence_ids=[],
        reason="While related, it is not a direct match.",
    )
    res_ml = _final_unified_row(dummy_row_ml, dummy_proposal_ml, req_ml, original)
    assert res_ml.unified_status == "Found"
    assert res_ml.evidence_ids

    dummy_row_dl = RequirementAssessment(
        requirement_id="R005",
        status="not_matched",
        reason="The candidate's experience includes NLP, ML, and LLM systems, but does not explicitly mention 'Deep Learning'.",
    )
    dummy_proposal_dl = UnifiedItem(
        requirement_id="R005",
        decision="not_found",
        evidence_ids=[],
        reason="While related technologies are present, direct evidence is missing.",
    )
    res_dl = _final_unified_row(dummy_row_dl, dummy_proposal_dl, req_dl, original)
    assert res_dl.unified_status == "Found"
    assert res_dl.evidence_ids


def test_negated_entailment_does_not_match():
    req_dl = make_req("R005", "Deep Learning")
    seg = ResumeSegment("S100", "experience", "Never used PyTorch or neural networks in any project.")
    ent = _technical_entailment_guard(req_dl, [seg])
    assert ent is None or ent.status != "matched"
