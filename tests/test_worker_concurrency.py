"""Unit tests for worker concurrency, non-blocking backoff, and candidate failure isolation."""
import os
import threading
import time
import pytest
from unittest.mock import patch

from backend.engine_service import evaluate_candidate
from worker.runner import process_claim
from tests.web.test_api_worker import setup, workspace, upload, prepare_approved, submit_candidate_job


def test_bounded_concurrency_cap_honored(tmp_path, monkeypatch):
    """Test 1: Bounded concurrency executes multiple candidates concurrently without exceeding the configured concurrency cap."""
    monkeypatch.setenv("WORKER_CANDIDATE_CONCURRENCY", "2")
    store, client, headers = setup(tmp_path)
    ws = workspace(client, headers)
    approved, _ = prepare_approved(store, client, headers, ws)

    cv_ids = [
        upload(client, headers, ws, "cv", f"Cand_{i}.txt", f"Candidate {i} with Python programming experience.")
        for i in range(4)
    ]

    active_concurrent = 0
    max_observed_concurrent = 0
    lock = threading.Lock()

    orig_evaluate = evaluate_candidate

    def instrumented_evaluate(*args, **kwargs):
        nonlocal active_concurrent, max_observed_concurrent
        with lock:
            active_concurrent += 1
            if active_concurrent > max_observed_concurrent:
                max_observed_concurrent = active_concurrent
        time.sleep(0.05)
        try:
            return orig_evaluate(*args, **kwargs)
        finally:
            with lock:
                active_concurrent -= 1

    job = submit_candidate_job(client, headers, ws, approved, cv_ids, "concurrency-cap-test")
    claim = store.claim_job("test-worker")
    assert claim and claim[0] == job["id"]

    with patch("backend.engine_service.evaluate_candidate", side_effect=instrumented_evaluate):
        process_claim(store, claim[0], "test-worker", claim[1])

    # Assert that concurrency cap of 2 was never exceeded
    assert max_observed_concurrent <= 2, f"Observed concurrency {max_observed_concurrent} exceeded cap of 2"
    assert max_observed_concurrent >= 1
    job_state = store.job(ws, job["id"])
    assert job_state["state"] in ("completed", "completed_with_errors")


def test_simulated_429_triggers_backoff_and_succeeds_on_retry(tmp_path, monkeypatch):
    """Test 2: Simulated 429 rate limit triggers non-blocking exponential backoff and succeeds on retry while siblings continue."""
    monkeypatch.setenv("WORKER_CANDIDATE_CONCURRENCY", "2")
    store, client, headers = setup(tmp_path)
    ws = workspace(client, headers)
    approved, _ = prepare_approved(store, client, headers, ws)

    cv1 = upload(client, headers, ws, "cv", "Cand_429.txt", "Candidate 1 with Python.")
    cv2 = upload(client, headers, ws, "cv", "Cand_Normal.txt", "Candidate 2 with Python.")

    from cv_ranker.llm import OpenRouterHTTPError

    attempts_cv1 = 0
    orig_evaluate = evaluate_candidate
    target_path = store.document_path(ws, cv1)

    def rate_limited_evaluate(jd_path, cv_path, *args, **kwargs):
        nonlocal attempts_cv1
        if cv_path == target_path:
            attempts_cv1 += 1
            if attempts_cv1 == 1:
                # Simulate initial 429 rate limit error
                raise OpenRouterHTTPError(429, retry_after_seconds=0.05)
        return orig_evaluate(jd_path, cv_path, *args, **kwargs)

    job = submit_candidate_job(client, headers, ws, approved, [cv1, cv2], "rate-limit-retry-test")
    claim = store.claim_job("test-worker")
    assert claim and claim[0] == job["id"]

    with patch("backend.engine_service.evaluate_candidate", side_effect=rate_limited_evaluate):
        process_claim(store, claim[0], "test-worker", claim[1])

    assert attempts_cv1 >= 2, f"Expected retry on 429, but only attempted {attempts_cv1} times"
    job_state = store.job(ws, job["id"])
    assert job_state["state"] in ("completed", "completed_with_errors")
    report = store.report(ws, job["id"])
    assert len(report["candidates"]) == 2


def test_single_candidate_failure_isolates_cleanly(tmp_path, monkeypatch):
    """Test 3: A single candidate failure isolates cleanly without failing sibling candidates."""
    monkeypatch.setenv("WORKER_CANDIDATE_CONCURRENCY", "2")
    store, client, headers = setup(tmp_path)
    ws = workspace(client, headers)
    approved, _ = prepare_approved(store, client, headers, ws)

    cv_good1 = upload(client, headers, ws, "cv", "Good_1.txt", "Professional Summary: Senior Software Engineer with 5 years experience in Python and database management.")
    cv_bad = upload(client, headers, ws, "cv", "Bad_Cand.txt", "Professional Summary: Senior Software Engineer with 5 years experience in Python and database management.")
    cv_good2 = upload(client, headers, ws, "cv", "Good_2.txt", "Professional Summary: Senior Software Engineer with 5 years experience in Python and database management.")

    orig_evaluate = evaluate_candidate
    bad_path = store.document_path(ws, cv_bad)

    def failing_evaluate(jd_path, cv_path, *args, **kwargs):
        if cv_path == bad_path:
            raise RuntimeError("Corrupt PDF stream or external API fatal error")
        return orig_evaluate(jd_path, cv_path, *args, **kwargs)

    job = submit_candidate_job(client, headers, ws, approved, [cv_good1, cv_bad, cv_good2], "isolation-test")
    claim = store.claim_job("test-worker")
    assert claim and claim[0] == job["id"]

    with patch("backend.engine_service.evaluate_candidate", side_effect=failing_evaluate):
        process_claim(store, claim[0], "test-worker", claim[1])

    # Sibling candidates should succeed and job should finish (as completed_with_errors or completed)
    job_state = store.job(ws, job["id"])
    assert job_state["state"] in ("completed", "completed_with_errors")
    report = store.report(ws, job["id"])
    assert len(report["candidates"]) == 3
    bad_cand_record = next(c for c in report["candidates"] if c["candidate_source"] == cv_bad)
    assert bad_cand_record["evaluation_mode"] == "failed"
    assert any("Candidate evaluation error" in e for e in bad_cand_record.get("errors", []))

    # The good candidates are intact
    good_cand_records = [c for c in report["candidates"] if c["candidate_source"] in (cv_good1, cv_good2)]
    assert len(good_cand_records) == 2
    for gc in good_cand_records:
        assert gc["evaluation_mode"] != "failed"
