import pytest
from cv_ranker.text_utils import classify_requirement_tone
from cv_ranker.schemas import ValidatedRequirement
from cv_ranker.assessor import _direct_source_guard, segment_resume
from cv_ranker.unified import _has_affirmative_action


def make_req(name: str, kind: str = "skill", priority: str = "required") -> ValidatedRequirement:
    return ValidatedRequirement(
        requirement_id=f"R_{name[:6]}",
        name=name,
        priority=priority,
        jd_evidence=name,
    )


def test_learning_only_and_tutorial_tone_is_not_positive():
    assert classify_requirement_tone(
        "Currently learning machine learning, deep learning, LangChain and NLP",
        "Machine Learning",
        "machine learning",
    ) == "uncertain"
    assert classify_requirement_tone(
        "currently taking introductory ML, PyTorch and LangChain courses",
        "Machine Learning",
        "ML",
    ) == "uncertain"
    assert classify_requirement_tone(
        "currently taking introductory ML, PyTorch and LangChain courses",
        "TensorFlow or PyTorch",
        "PyTorch",
    ) == "uncertain"
    assert classify_requirement_tone(
        "Following PyTorch tutorial notebooks; model not deployed or independently evaluated.",
        "TensorFlow or PyTorch",
        "PyTorch",
    ) == "negated"


def test_coordinated_denial_and_non_implementation_is_negated():
    denial_text = (
        "Did not implement professional NLP, deep-learning models, LangChain agents or "
        "production AI applications."
    )
    assert classify_requirement_tone(denial_text, "Deep Learning", "deep-learning") == "negated"
    assert classify_requirement_tone(denial_text, "Natural Language Processing (NLP)", "NLP") == "negated"
    assert classify_requirement_tone(denial_text, "LangChain", "LangChain") == "negated"
    assert classify_requirement_tone(denial_text, "AI application development", "production AI applications") == "negated"


def test_planned_not_yet_implemented_is_negated():
    planned_text = "Planned LLM integration, not yet implemented."
    assert classify_requirement_tone(planned_text, "LLM integrations", "LLM") == "negated"
    not_eval_text = "model not deployed or independently evaluated."
    assert classify_requirement_tone(not_eval_text, "Model evaluation", "evaluated") == "negated"


def test_affirmative_action_rejects_aspirational_and_planned_clauses():
    assert not _has_affirmative_action(
        "Interested in transitioning to applied AI and currently taking introductory ML, PyTorch and LangChain courses."
    )
    assert not _has_affirmative_action("Student chatbot: Planned LLM integration, not yet implemented.")
    assert not _has_affirmative_action(
        "Coursework sentiment analysis: Following PyTorch tutorial notebooks; model not deployed or independently evaluated."
    )
    assert _has_affirmative_action(
        "Built HTML and JavaScript front ends and maintained Node.js API integrations for web features."
    )
    assert _has_affirmative_action(
        "Configured Firebase authentication in a staging website and wrote Python scripts for file conversion."
    )


def test_zain_direct_source_guard_produces_no_false_positive_skill_matches():
    zain_cv = """
    Junior application developer with 1 year 9 months of professional general web development.
    Interested in transitioning to applied AI and currently taking introductory ML, PyTorch and LangChain courses.
    - JavaScript, HTML/CSS, Node.js basics, Firebase Auth
    - Python for scripting and university assignments
    - Currently learning machine learning, deep learning, LangChain and NLP
    - Built HTML and JavaScript front ends and maintained Node.js API integrations for web features.
    - Configured Firebase authentication in a staging website and wrote Python scripts for file conversion.
    - Did not implement professional NLP, deep-learning models, LangChain agents or production AI applications.
    - Coursework sentiment analysis: Following PyTorch tutorial notebooks; model not deployed or independently evaluated.
    - Student chatbot: Planned LLM integration, not yet implemented.
    - Currently learning Google Cloud, LangGraph and medical imaging concepts
    """
    segments = segment_resume(zain_cv)

    # Validated skills that Zain does NOT have must NOT be 'matched'
    skills_to_reject = [
        "Machine Learning",
        "Deep Learning",
        "TensorFlow or PyTorch",
        "Natural Language Processing (NLP)",
        "LLM integrations",
        "LangChain",
        "Model evaluation",
        "AI application development",
    ]
    for skill in skills_to_reject:
        res = _direct_source_guard(make_req(skill), zain_cv, segments)
        assert res.status in {"not_matched", "uncertain"}, f"Expected non-match for {skill}, got {res.status}"

    # Genuine skills must still match
    res_py = _direct_source_guard(make_req("Python"), zain_cv, segments)
    assert res_py.status == "matched"
