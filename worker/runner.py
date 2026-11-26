"""Dedicated OS worker for durable jobs. Never execute in a FastAPI handler."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from contextlib import contextmanager
from time import sleep
import time
import math
import json
import os
import socket
import signal
import sys
import traceback
import uuid

from backend.storage import Store, Conflict, NotFound, uid, now
from backend import engine_service


class StopRequested(RuntimeError): pass


@contextmanager
def lease_pulse(store: Store, job_id: str, worker_id: str, fence: int):
    stop=Event();lost=Event()
    def pulse():
        while not stop.wait(8):
            try:
                if not store.heartbeat(job_id,worker_id,fence,lease_seconds=35):
                    lost.set(); return
            except Exception:
                lost.set();return
    thread=Thread(target=pulse,daemon=True)
    thread.start()
    try:
        yield lost
    finally:
        stop.set();thread.join(timeout=10)


def _is_cancelled(store: Store, job_id: str):
    return bool(store.get_job_record(job_id)['cancel_requested'])


def _safe_error(exc: Exception):
    # Exclude potential provider bodies / local paths / applicant text.
    kind=type(exc).__name__
    if isinstance(exc,StopRequested):return 'cancelled','Cancelled at an assessment checkpoint'
    if isinstance(exc,Conflict):return 'worker_lease_lost','A newer worker owns this operation'
    if kind in ('DocumentError','ValidationError','ValueError'):
        return 'input_invalid','Input or approved revision failed validation; review the source document'
    try:
        from cv_ranker.llm import OpenRouterHTTPError
        if isinstance(exc,OpenRouterHTTPError):
            if exc.status_code == 429:
                return 'provider_rate_limit','Provider returned HTTP 429; retry after the declared cooldown'
            if exc.status_code in (401,403):
                return 'provider_authentication','Cloud credentials or permissions need correction'
            if exc.status_code in (503,502,504):
                return 'provider_unavailable','Provider is currently unavailable'
    except ImportError:
        pass
    return 'engine_processing_error','Processing did not complete; review technical diagnostics before Resume'


def process_claim(store: Store, job_id: str, worker_id: str, fence: int,
                  *, ranker_factory=None):
    record=store.get_job_record(job_id)
    request=json.loads(record['request_json'])
    ws=record['workspace_id']
    if not store.heartbeat(job_id,worker_id,fence,35):raise Conflict('Worker ownership lost before start')
    try:
        with lease_pulse(store,job_id,worker_id,fence) as lost:
            def checkpoint(message='', *, allow_cancel=True):
                if lost.is_set():raise Conflict('Worker lease lost')
                if allow_cancel and _is_cancelled(store,job_id):raise StopRequested('Cooperative cancel')
                if message:store.progress(job_id,worker_id,fence,message)
            if record['kind']=='jd_extract':
                jd_path=store.document_path(ws,request['document_id'])
                checkpoint('Extracting JD criteria')
                draft=engine_service.evaluate_jd(jd_path,request['settings'],progress=checkpoint,ranker_factory=ranker_factory)
                checkpoint('Validating JD criteria')
                store.commit_extracted_jd(job_id,worker_id,fence,
                                          request['document_id'],draft.model_dump(mode='json'))
                return
            if record['kind']!='assess':raise ValueError('Unsupported job')
            approval=store.approval(ws,request['approved_revision_id'])
            approved=approval['body']
            jd_doc=store.draft(ws,approval['draft_id'])['document_id']
            jd_path=store.document_path(ws,jd_doc)
            from datetime import date
            from backend.storage import fingerprint
            context=request.get('assessment_context')
            if not isinstance(context,dict) or not context.get('as_of_date'):
                raise ValueError('Legacy job lacks a frozen assessment date; start a new assessment')
            if (context.get('approved_revision_id') != request['approved_revision_id'] or
                context.get('candidate_source_ids') != request['candidate_ids'] or
                context.get('settings_sha256') != fingerprint(request['settings'])):
                raise ValueError('Frozen assessment context does not match the saved job')
            frozen_date=date.fromisoformat(context['as_of_date'])
            from cv_ranker.schemas import RankingReport, CandidateResult
            from cv_ranker.scoring import assign_ranks
            from cv_ranker.documents import extract_text, DocumentError
            from cv_ranker.build_info import BUILD_ID
            from cv_ranker.eligibility import jd_source_sha256
            draft=engine_service.approved_draft(approved)
            existing={r['document_id']:r for r in store.committed_candidates(job_id)}
            prior=store.report(ws,job_id)
            if prior:
                current=RankingReport.model_validate(prior)
                if current.assessment_as_of_date != frozen_date.isoformat():
                    raise ValueError('Historical report has no compatible frozen assessment date; start a fresh run')
            else:
                text=extract_text(jd_path)
                current=RankingReport(
                   job_description_source=jd_doc,original_jd_text=text,
                   jd_validation_mode=draft.jd_validation_mode,
                   yake_candidates=draft.yake_candidates,requirements=draft.requirements,
                   jd_review_approved=True,jd_review_edited=draft.edited,
                   candidates=[],warnings=draft.warnings,jd_diagnostics=draft.diagnostics,
                   assessment_as_of_date=frozen_date.isoformat(),
                   jd_sha256=jd_source_sha256(text))
            committed_by_pos={r['position']:r for r in existing.values()}
            ranker=engine_service.create_ranker(
                request['settings'],
                semantic_dir=store.root/'semantic',
                progress=checkpoint,
                ranker_factory=ranker_factory)
            from concurrent.futures import ThreadPoolExecutor, as_completed
            env_concurrency = os.getenv("WORKER_CANDIDATE_CONCURRENCY") or os.getenv("TEXTILEHR_WORKER_CONCURRENCY")
            if env_concurrency:
                default_concurrency = int(env_concurrency)
            elif 'PYTEST_CURRENT_TEST' in os.environ:
                default_concurrency = 1
            else:
                default_concurrency = 3
            max_concurrency = max(1, min(8, int(
                os.getenv("WORKER_CANDIDATE_CONCURRENCY") or
                os.getenv("TEXTILEHR_WORKER_CONCURRENCY") or
                request.get('settings', {}).get('max_concurrency', default_concurrency)
            )))

            def eval_one_candidate(position: int, doc_id: str):
                checkpoint(f'Evaluating candidate {position + 1} of {len(request["candidate_ids"])}')
                # A completed item is immutable and not re-dispatched on Resume.
                previous = existing.get(doc_id)
                previous_candidate = None
                source_key = None
                if previous:
                    previous_candidate = CandidateResult.model_validate_json(previous['result_json'])
                    if previous_candidate.primary_score is not None and all(
                          a.assessment_state != 'unverified' for a in previous_candidate.assessments):
                        return position, doc_id, None, previous_candidate, [], None, {}
                    # We cannot replace a previous uncertain delivery with a
                    # new billable operation unless the per-operation ledger
                    # and original resume source key authorize it.
                    source_key = json.loads(previous['source_ledger_json']).get('source_key') if previous['source_ledger_json'].startswith('{') else None
                doc = None
                response = None
                max_retries = 3
                for attempt in range(max_retries):
                    try:
                        # Clear any transient circuit breaker on the shared LLM client
                        if getattr(ranker, 'llm', None) is not None and getattr(ranker.llm, 'disabled_reason', None):
                            ranker.llm.disabled_reason = None

                        doc = store.document(ws, doc_id)
                        cv_path = store.document_path(ws, doc_id)
                        resume_source = (current.model_copy(update={'candidates': [previous_candidate]})
                                       if previous_candidate is not None else None)
                        response, candidate, segments, key, metrics = engine_service.evaluate_candidate(
                            jd_path, cv_path, approved, request['settings'],
                            ranker=ranker, progress=checkpoint,
                            resume_report=resume_source,
                            resume_candidate=previous_candidate, resume_key=source_key,
                            semantic_dir=store.root / 'semantic',
                            assessment_as_of_date=frozen_date)

                        # Check for rate limit failure to back off non-blocking in this thread
                        is_throttled = any(
                            a.current_decision and a.current_decision.failure and
                            a.current_decision.failure.code in ('provider_rate_limit', 'rate_limit', 'http_5xx')
                            for a in candidate.assessments
                        ) or any('429' in e or 'rate limit' in e.lower() for e in candidate.errors)

                        if is_throttled and attempt < max_retries - 1:
                            delay = metrics.get('provider_retry_after_seconds')
                            if delay is None and getattr(ranker, 'llm', None) is not None:
                                delay = getattr(ranker.llm, 'last_retry_after_seconds', None)
                            import random
                            jitter = random.uniform(0.1, 1.0)
                            wait_s = (float(delay) + jitter) if (isinstance(delay, (int, float)) and delay > 0) else (3.0 * (2 ** attempt) + jitter)
                            time.sleep(wait_s)
                            if getattr(ranker, 'llm', None) is not None:
                                ranker.llm.disabled_reason = None
                            continue

                        return position, doc_id, response, candidate, segments, key, metrics

                    except (StopRequested, Conflict):
                        raise
                    except (DocumentError, NotFound) as exc:
                        # An unreadable CV is an INPUT failure, never a candidate
                        # negative or an invented source. Commit it as incomplete
                        # and continue independent siblings in this batch.
                        is_scanned = "scanned" in str(exc).lower() or "image-only" in str(exc).lower()
                        candidate = CandidateResult(
                            candidate_name=(doc['filename'] if doc else 'Unavailable candidate source'),
                            candidate_source=doc_id, primary_score=None,
                            evaluation_mode='unreadable_scanned_pdf' if is_scanned else 'failed',
                            score_basis='Unreadable scanned PDF (OCR required)' if is_scanned else 'Document input unavailable',
                            errors=[str(exc) if is_scanned else 'Candidate source could not be fully read; reupload or repair the document before reassessment.'],
                        )
                        return position, doc_id, None, candidate, [], None, {}
                    except Exception as exc:
                        if getattr(ranker, 'llm', None) is not None:
                            ranker.llm.disabled_reason = None
                        is_transient = False
                        delay = None
                        try:
                            from cv_ranker.llm import OpenRouterHTTPError
                            if isinstance(exc, OpenRouterHTTPError) and (exc.status_code == 429 or exc.status_code >= 500):
                                is_transient = True
                                delay = exc.retry_after_seconds
                        except ImportError:
                            pass
                        err_str = str(exc).lower()
                        if any(w in err_str for w in ("429", "rate limit", "502", "503", "504", "529", "timeout", "timed out")):
                            is_transient = True
                        if is_transient and attempt < max_retries - 1:
                            import random
                            jitter = random.uniform(0.1, 1.0)
                            wait_s = (float(delay) + jitter) if (isinstance(delay, (int, float)) and delay > 0) else (3.0 * (2 ** attempt) + jitter)
                            time.sleep(wait_s)
                            continue
                        if attempt < max_retries - 1:
                            import random
                            time.sleep(3.0 * (2 ** attempt) + random.uniform(0.1, 0.5))
                            continue
                        # Final attempt failure: isolate fault cleanly so sibling candidates proceed
                        candidate = CandidateResult(
                            candidate_name=(doc['filename'] if doc else 'Unavailable candidate source'),
                            candidate_source=doc_id, primary_score=None,
                            evaluation_mode='failed',
                            score_basis='Candidate evaluation error',
                            errors=[f'Candidate evaluation error: {type(exc).__name__}: {str(exc)[:200]}'],
                        )
                        return position, doc_id, None, candidate, [], None, {}

            rate_limit_pause = None
            def commit_eval_result(position: int, doc_id: str, response, candidate, segments, key, metrics):
                nonlocal current, rate_limit_pause
                if response is not None:
                    if response.assessment_as_of_date != frozen_date.isoformat():
                        raise ValueError('Worker response has an inconsistent assessment date')
                    identities = ('approved_aliases_sha256', 'eligibility_policy_sha256')
                    if current.candidates and any(getattr(current, field) != getattr(response, field)
                                                  for field in identities):
                        raise ValueError('Eligibility or alias policy changed within the frozen batch')
                    current = current.model_copy(update={
                        'assessment_as_of_date': response.assessment_as_of_date,
                        'approved_aliases': response.approved_aliases,
                        'approved_aliases_sha256': response.approved_aliases_sha256,
                        'eligibility_policy_sha256': response.eligibility_policy_sha256,
                        'eligibility_policy_reviewed_by': response.eligibility_policy_reviewed_by,
                        'eligibility_gate_names': response.eligibility_gate_names,
                        'eligibility_gates': response.eligibility_gates,
                    })

                checkpoint('Committing candidate', allow_cancel=False)
                doc = store.document(ws, doc_id)
                candidate = candidate.model_copy(update={
                    'candidate_name': (doc['filename'] if doc else 'Unavailable candidate source'),
                    'candidate_source': doc_id, 'rank': None})
                committed_by_pos[position] = {
                    'result_json': candidate.model_dump_json(),
                    'source_ledger_json': json.dumps({'source_key': key, 'segments': segments})
                }
                ordered = [CandidateResult.model_validate_json(committed_by_pos[i]['result_json'])
                           for i in sorted(committed_by_pos)]
                current = current.model_copy(update={'candidates': assign_ranks(ordered)})
                store.commit_candidate(job_id, worker_id, fence, doc_id, position,
                                       candidate.model_dump(mode='json'),
                                       {'source_key': key, 'segments': segments}, current.model_dump(mode='json'),
                                       metrics=metrics)

                # Deliberately stop on 429. Restart/retry uses the original
                # engine's semantic ledger and pending decision contract.
                is_429 = any(a.current_decision and a.current_decision.failure and
                             a.current_decision.failure.code in ('provider_rate_limit', 'rate_limit')
                             for a in candidate.assessments) or any('429' in e or 'rate limit' in e.lower() for e in candidate.errors)
                if is_429:
                    delay = metrics.get('provider_retry_after_seconds')
                    if delay is None and getattr(ranker, 'llm', None) is not None:
                        delay = getattr(ranker.llm, 'last_retry_after_seconds', None)
                    delay_s = float(delay) if (isinstance(delay, (int, float)) and delay > 0) else 15.0
                    eligible = time.time() + delay_s
                    rate_limit_pause = eligible

            if max_concurrency > 1 and len(request['candidate_ids']) > 1:
                with ThreadPoolExecutor(max_workers=max_concurrency) as executor:
                    futures = [executor.submit(eval_one_candidate, pos, cid)
                               for pos, cid in enumerate(request['candidate_ids'])]
                    for fut in as_completed(futures):
                        try:
                            res = fut.result()
                            commit_eval_result(*res)
                            checkpoint('Candidate committed')
                        except StopRequested:
                            for f in futures:
                                f.cancel()
                            raise
            else:
                for position, doc_id in enumerate(request['candidate_ids']):
                    checkpoint('Checking cancel status')
                    res = eval_one_candidate(position, doc_id)
                    commit_eval_result(*res)
                    checkpoint('Candidate committed')
                    if rate_limit_pause is not None:
                        store.terminal(job_id, worker_id, fence, 'paused', 'provider_rate_limit',
                                       'Provider rate limited this run; retry when eligible', eligible_at=rate_limit_pause)
                        return

            if rate_limit_pause is not None:
                store.terminal(job_id, worker_id, fence, 'paused', 'provider_rate_limit',
                               'Provider rate limited this run; retry when eligible', eligible_at=rate_limit_pause)
                return

            checkpoint('Assessment candidate batch finished')

            # -----------------------------------------------------------------
            # Automated Background Focused Review Step:
            # Runs automatically on its own right after candidate assessment
            # to resolve any criteria with real uncertainties or validation error
            # notes (especially in education & experience).
            # -----------------------------------------------------------------
            checkpoint('Automated focused review: scanning pending criteria across candidates')
            for position, doc_id in enumerate(request['candidate_ids']):
                checkpoint('Checking cancel status')
                cand_data = committed_by_pos.get(position)
                if not cand_data:
                    continue
                cand = CandidateResult.model_validate_json(cand_data['result_json'])
                
                # Identify criteria that genuinely have errors or unverified/uncertain notes
                error_req_ids = set()
                for err in cand.errors:
                    parts = err.split()
                    if parts and parts[0].endswith(':') and parts[0][:-1].startswith('R'):
                        error_req_ids.add(parts[0][:-1])
                    for sub in ('[R', ' R'):
                        if sub in err:
                            import re
                            m = re.search(r'R\d{3}', err)
                            if m:
                                error_req_ids.add(m.group(0))
                
                pending_req_ids = []
                for a in cand.assessments:
                    rid = a.requirement_id
                    is_pending = False
                    if getattr(a, 'status', None) == 'uncertain' or getattr(a, 'unified_status', None) == 'Uncertain':
                        is_pending = True
                    elif getattr(a, 'assessment_state', None) == 'unverified':
                        is_pending = True
                    elif rid in error_req_ids:
                        is_pending = True
                    elif a.current_decision and getattr(a.current_decision, 'failure', None):
                        is_pending = True
                    
                    if is_pending and rid not in pending_req_ids:
                        pending_req_ids.append(rid)
                        
                if not pending_req_ids:
                    continue
                    
                checkpoint(f'Auto focused review: evaluating {len(pending_req_ids)} pending criteria for {cand.candidate_name}')
                
                ledger_data = json.loads(cand_data['source_ledger_json'])
                segments = ledger_data.get('segments', [])
                source_key = ledger_data.get('source_key')
                
                reviewed_outcomes = []
                for req_id in pending_req_ids:
                    checkpoint(f'Auto focused review: {cand.candidate_name} ({req_id})')
                    try:
                        outcome = engine_service.focused_review_candidate(
                            report_body=current.model_dump(mode='json'),
                            candidate_doc_id=doc_id,
                            requirement_id=req_id,
                            ledger=segments,
                            job_settings=request['settings'],
                            ranker_factory=lambda *a, **kw: ranker,
                            as_of_date=frozen_date.isoformat(),
                        )
                        current = RankingReport.model_validate(outcome['updated_report'])
                        cand = CandidateResult.model_validate(outcome['updated_candidate'])
                        reviewed_outcomes.append((req_id, outcome))
                        
                        review_id = uid()
                        with store.tx() as db:
                            db.execute(
                                '''INSERT INTO focused_reviews VALUES(?,?,?,?,?,?,?,?,?,?)''',
                                (
                                    review_id, ws, job_id, doc_id, req_id,
                                    outcome['prior_verdict'], outcome['new_verdict'], outcome['explanation'],
                                    json.dumps(outcome['citations']), now()
                                )
                            )
                    except Exception as exc:
                        checkpoint(f'Auto focused review note for {doc_id} {req_id}: {str(exc)[:100]}')
                
                # Batch commit candidate ONCE after all its pending criteria are evaluated
                if reviewed_outcomes:
                    committed_by_pos[position] = {
                        'result_json': cand.model_dump_json(),
                        'source_ledger_json': cand_data['source_ledger_json'],
                    }
                    store.commit_candidate(
                        job_id, worker_id, fence, doc_id, position,
                        cand.model_dump(mode='json'),
                        {'source_key': source_key, 'segments': segments},
                        current.model_dump(mode='json'),
                    )
                    job_rec = store.get_job_record(job_id)
                    with store.tx() as db:
                        for req_id, outcome in reviewed_outcomes:
                            store._event(db, job_id, 'focused_review_completed', {
                                'candidate_id': doc_id,
                                'requirement_id': req_id,
                                'verdict': outcome['new_verdict'],
                                'result_revision': job_rec['result_revision'],
                            })

            # Re-rank candidates after automated focused reviews
            ordered = [CandidateResult.model_validate_json(committed_by_pos[i]['result_json'])
                       for i in sorted(committed_by_pos)]
            current = current.model_copy(update={'candidates': assign_ranks(ordered)})

            # The durable candidate commits and the final job state are one
            # DB-backed sequence; the event is written in that transaction.
            all_rows=store.committed_candidates(job_id)
            def _has_unverified_defects(cand: CandidateResult) -> bool:
                if cand.primary_score is None or getattr(cand, "evaluation_mode", None) == 'failed':
                    return True
                for a in getattr(cand, "assessments", []):
                    if getattr(a, "assessment_state", None) == "unverified":
                        return True
                    dec = getattr(a, "current_decision", None)
                    if dec and getattr(dec, "processing_state", None) != "completed":
                        return True
                return False

            incomplete=any(_has_unverified_defects(CandidateResult.model_validate_json(row['result_json']))
                           for row in all_rows)
            if len(all_rows)<len(request['candidate_ids']):
                raise RuntimeError('Some candidate slots have no completed operation')
            store.set_result(job_id,worker_id,fence,current.model_dump(mode='json'),
               state='completed_with_errors' if incomplete else 'completed')
    except StopRequested:
        store.terminal(job_id,worker_id,fence,'cancelled','cancelled',
                       'Stopped at the next safe checkpoint; committed results retained')
    except Conflict:
        # Stale worker must not mutate the newer owner or pretend it committed.
        raise
    except Exception as exc:
        code,message=_safe_error(exc)
        try:store.terminal(job_id,worker_id,fence,'paused',code,message)
        except Conflict: pass


def worker_loop(store: Store | None = None, idle_seconds: float=1.0, *, once: bool=False,
                reconcile_interval: float=5.0):
    store=store or Store()
    owner=f'{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}'
    done=Event()
    def stop(*_):done.set()
    try:signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
    except ValueError:pass
    store.reap_stale()
    next_scan=time.monotonic()+max(0.1,min(reconcile_interval,60.0))
    while not done.is_set():
        if time.monotonic() >= next_scan:
            try:
                store.reap_stale()
            except Exception:
                # Transient SQLite contention cannot permanently disable
                # reconciliation; the next monotonic interval retries.
                pass
            next_scan=time.monotonic()+max(0.1,min(reconcile_interval,60.0))
        claimed=store.claim_job(owner)
        if claimed is None:
            if once:break
            done.wait(idle_seconds)
            continue
        job_id,fence=claimed
        try:process_claim(store,job_id,owner,fence)
        except Conflict:pass
        if once:break


if __name__=='__main__':worker_loop()
