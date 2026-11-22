"""Tests for worker runner shared ranker session and progress parity."""
import pytest
from worker.runner import process_claim
from tests.web.test_api_worker import setup, workspace, upload, prepare_approved, submit_candidate_job


def test_assess_shared_session(tmp_path):
    store, client, headers = setup(tmp_path)
    ws = workspace(client, headers)
    approved, _ = prepare_approved(store, client, headers, ws)
    cv1 = upload(client, headers, ws, 'cv', 'Candidate1.txt', 'Experienced Python developer with SQL knowledge.')
    cv2 = upload(client, headers, ws, 'cv', 'Candidate2.txt', 'Senior Python engineer with database administration.')

    job = submit_candidate_job(client, headers, ws, approved, [cv1, cv2], 'shared-session-test')
    claim = store.claim_job('test-worker')
    assert claim and claim[0] == job['id']

    created_rankers = []

    def tracking_ranker_factory(settings, **kwargs):
        from cv_ranker.pipeline import CVRanker
        ranker = CVRanker(settings, **kwargs)
        created_rankers.append(ranker)
        return ranker

    process_claim(store, claim[0], 'test-worker', claim[1], ranker_factory=tracking_ranker_factory)

    # In a multi-candidate batch, ranker must be instantiated once for the batch,
    # NOT once per candidate!
    assert len(created_rankers) == 1, f"Expected 1 ranker instance for batch, got {len(created_rankers)}"
    assert store.job(ws, job['id'])['state'] in ('completed', 'completed_with_errors')
