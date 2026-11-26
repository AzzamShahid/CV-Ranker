import {useEffect,useMemo,useRef,useState} from 'react';
import type {MouseEvent} from 'react';
import {client,downloadFileThroughBlob} from '../api/client';
import type {JDRow,Job,JobUsage,RunSettings,WeightInput} from '../api/client';
import {
  createEditableRow,
  editableToCanonical,
  hasRowValidationErrors,
  moveRow,
  removeRow,
  rowsToEditable,
  updateRowField,
  updateRowYearText,
} from '../api/jdRows';
import type {EditableJDRow} from '../api/jdRows';
import {consumeSequence,isTerminalJob,newerSnapshot,nextReconnectMs} from '../api/observation';
import {startDistinctIntent,submitOnce} from '../api/submissionIntent';
import {useWorkspace} from '../app';
import {ActionLink,Blank,Button,FormField,Message,Panel,Status} from '../components/ui';
import {CandidateDetailView,useRankings} from './Results';
import {Feedback,useAction} from './Workflow';
import {workspacePath} from '../router';
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  ArrowUpIcon,
  ArrowDownIcon,
  ArrowRightIcon,
  PlusIcon,
  PlayIcon,
  RefreshIcon,
  DownloadIcon,
  ChartBarIcon,
  CloseIcon,
  SearchIcon,
  DocumentIcon,
  CheckIcon,
  CheckCircleIcon,
  AlertTriangleIcon,
} from '../components/icons';

function defaultRunSettings(provider:string):RunSettings{
  return {provider:provider==='openrouter'?'openrouter':'ollama',use_llm:true,unified:true,yake_top_k:40};
}

function cleanReqTitle(id: string, name: string): string {
  const pattern = new RegExp(`^${id}[:\\s-]*`, 'i');
  return name.replace(pattern, '').trim();
}

export function CockpitPage(){
  const {workspaceId,data,settings,refresh}=useWorkspace();
  const action=useAction();

  // Active Job resolution: running/queued assessment job first, else latest assessment job
  const runningJob = data.jobs.find(j => j.kind === 'assess' && (j.state === 'running' || j.state === 'queued'));
  const runningJDJob = data.jobs.find(j => j.kind === 'jd_extract' && (j.state === 'running' || j.state === 'queued'));
  const latestAssessJob = data.jobs.find(j => j.kind === 'assess');
  const defaultJobId = runningJob?.id ?? runningJDJob?.id ?? latestAssessJob?.id ?? null;
  const [selectedJobId, setSelectedJobId] = useState<string | null>(defaultJobId);
  const activeJobId = selectedJobId ?? defaultJobId;

  // Active Job State & Live Observation
  const [observedJob, setObservedJob] = useState<Job | null>(null);
  const [observationOnline, setObservationOnline] = useState(true);
  const [obsEpoch, setObsEpoch] = useState(0);

  // Leaderboard & Filter State
  const [candidateFilter, setCandidateFilter] = useState('');
  const [page, setPage] = useState(0);
  const rankings = useRankings(activeJobId ?? undefined, page * 50, candidateFilter);
  const rankingsRefreshRef = useRef(rankings.refresh);
  rankingsRefreshRef.current = rankings.refresh;

  // Candidate Inspection State & Accordion
  const [selectedCandidateId, setSelectedCandidateId] = useState<string | null>(null);
  const [rankingExplainedOpen, setRankingExplainedOpen] = useState(false);
  const [editingApproved, setEditingApproved] = useState(false);

  // Dual-mode JD Input State
  const [jdInputMode, setJdInputMode] = useState<'text' | 'upload'>('text');
  const [typedJDText, setTypedJDText] = useState('');
  const jdCharCount = typedJDText.length;
  const jdWordCount = typedJDText.trim() ? typedJDText.trim().split(/\s+/).length : 0;
  const jdValidLength = jdCharCount >= 50;

  const handleViewWhyAndDetails = (candidateId: string) => {
    if (selectedCandidateId === candidateId) {
      setSelectedCandidateId(null);
      return;
    }
    setSelectedCandidateId(candidateId);
    setRankingExplainedOpen(true);
    setTimeout(() => {
      const el = document.getElementById('candidate-detail-section') || document.getElementById('ranking-explained-section');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 50);
  };
  const detailSectionRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (selectedCandidateId && detailSectionRef.current) {
      detailSectionRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [selectedCandidateId]);

  // Staged Documents State
  const jds = data.documents.filter(file => file.kind === 'jd');
  const cvs = data.documents.filter(d => d.kind === 'cv');
  const [selectedJDId, setSelectedJDId] = useState('');
  const activeJDId = selectedJDId || (jds.length ? jds[0].id : '');

  // Layout & Stepper toggles
  const [controlsOpen, setControlsOpen] = useState(() => !defaultJobId || !data.approved);
  const [activeSection, setActiveSection] = useState<'intake'|'jd'|'weights'|'run'>(() => {
    if (!data.approved && !data.draft) return 'intake';
    if (!data.approved) return 'jd';
    if (cvs.length === 0) return 'intake';
    return 'run';
  });

  // Modals / Overlays
  const [usage, setUsage] = useState<JobUsage | null>(null);
  const [showUsage, setShowUsage] = useState(false);
  const [exportBusy, setExportBusy] = useState(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);

  const [provider, setProvider] = useState<RunSettings['provider']>(settings.configured_provider === 'openrouter' ? 'openrouter' : 'ollama');
  const [llm, setLLM] = useState(true);
  const [yake, setYake] = useState(settings.yake_top_k_default);
  const [draftRows, setDraftRows] = useState<EditableJDRow[]>([]);
  const [editingDraftId, setEditingDraftId] = useState<string | null>(null);
  const [jdDirty, setJdDirty] = useState(false);
  const [expandedCriteria, setExpandedCriteria] = useState<Record<string, boolean>>({});

  // Weights State
  const currentWeights = data.weights;
  const [weightDraft, setWeightDraft] = useState<WeightInput | null>(null);

  // Initialize weights draft
  useEffect(() => {
    if (currentWeights) {
      setWeightDraft({
        experience: currentWeights.body.experience,
        education: currentWeights.body.education,
        jd: currentWeights.body.jd,
        split_jd: currentWeights.body.split_jd,
        jd_allocation: currentWeights.body.jd_allocation,
        jd_required_share: currentWeights.body.jd_required_share ?? 80,
        requirement_shares_percent_of_category: { ...currentWeights.body.requirement_shares_percent_of_category }
      });
    }
  }, [currentWeights]);

  // Keep activeJobId synced when new jobs arrive
  useEffect(() => {
    if (!selectedJobId && defaultJobId) {
      setSelectedJobId(defaultJobId);
    }
  }, [defaultJobId, selectedJobId]);

  // Load JD Draft rows with stable row identity
  useEffect(() => {
    const serverDraft = data.draft;
    if (!serverDraft) return;
    if (jdDirty && editingDraftId && editingDraftId !== serverDraft.id) return;
    let live = true;
    void client.getDraft(workspaceId, serverDraft.id).then(result => {
      if (!live) return;
      setDraftRows(rowsToEditable(result.rows ?? []));
      setEditingDraftId(serverDraft.id);
      setJdDirty(false);
    }).catch(() => { /* Draft read error fallback */ });
    return () => { live = false; };
  }, [workspaceId, data.draft, editingDraftId, jdDirty]);

  // Live Observation of Active Job via SSE & Polling
  useEffect(() => {
    if (!activeJobId) {
      setObservedJob(null);
      return;
    }
    let mounted = true;
    let stream: EventSource | null = null;
    let poller: number | null = null;
    let reconnect: number | null = null;
    let refreshTimer: number | null = null;
    let errors = 0;
    let healthy = false;
    let stopped = false;
    let lastSeq = 0;

    const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/jobs/${encodeURIComponent(activeJobId)}/events`;

    const clean = () => {
      if (stream) { stream.close(); stream = null; }
      if (poller !== null) { window.clearInterval(poller); poller = null; }
      if (reconnect !== null) { window.clearTimeout(reconnect); reconnect = null; }
      if (refreshTimer !== null) { window.clearTimeout(refreshTimer); refreshTimer = null; }
    };

    const fetchAuthoritative = async () => {
      if (!mounted || stopped) return;
      try {
        const j = await client.getJob(workspaceId, activeJobId);
        if (mounted) {
          setObservedJob(prev => newerSnapshot(prev, j));
          void rankingsRefreshRef.current();
          if (typeof j.state === 'string' && isTerminalJob(j.state)) {
            void refresh();
          }
        }
      } catch {
        /* Polling network blip handled by reconnection backoff */
      }
    };

    const scheduleRefresh = () => {
      if (refreshTimer !== null) return;
      refreshTimer = window.setTimeout(() => {
        refreshTimer = null;
        void fetchAuthoritative();
      }, 150);
    };

    const connect = () => {
      if (!mounted || stopped) return;
      if (stream) { stream.close(); stream = null; }
      stream = new EventSource(endpoint, { withCredentials: true });
      stream.onopen = () => {
        if (!mounted) return;
        healthy = true; errors = 0; setObservationOnline(true);
      };
      const update = (e: Event) => {
        if (!mounted || stopped) return;
        const msg = e as MessageEvent<string>;
        if (msg.type === 'snapshot') {
          try {
            const rec = JSON.parse(msg.data) as { id?: string; sequence?: number; state?: string };
            if (rec && rec.id === activeJobId && typeof rec.sequence === 'number' && rec.sequence >= lastSeq) {
              lastSeq = rec.sequence;
              scheduleRefresh();
              if (typeof rec.state === 'string' && isTerminalJob(rec.state)) {
                stopped = true; void fetchAuthoritative(); void refresh(); clean();
              }
            }
          } catch { scheduleRefresh(); }
          return;
        }
        if (msg.type === 'replay_expired') { scheduleRefresh(); return; }
        const seq = Number(msg.lastEventId);
        const newer = consumeSequence(lastSeq, seq);
        if (newer === null) return;
        lastSeq = newer;
        scheduleRefresh();
        if (['completed', 'completed_with_errors', 'failed', 'cancelled'].includes(msg.type)) {
          void fetchAuthoritative();
          void refresh();
          stopped = true; clean();
        }
      };

      for (const name of ['snapshot', 'queued', 'running', 'progress', 'candidate_committed',
        'paused', 'completed', 'completed_with_errors', 'failed', 'cancelled']) {
        stream.addEventListener(name, update);
      }
      stream.onerror = () => {
        if (!mounted || stopped) return;
        healthy = false; setObservationOnline(false); errors++;
        if (stream) { stream.close(); stream = null; }
        if (reconnect !== null) window.clearTimeout(reconnect);
        reconnect = window.setTimeout(() => { reconnect = null; connect(); }, nextReconnectMs(errors));
      };
    };

    void fetchAuthoritative();
    connect();

    poller = window.setInterval(() => {
      if (mounted && !healthy && !stopped) void fetchAuthoritative();
    }, 10000);

    return () => { mounted = false; stopped = true; clean(); };
  }, [workspaceId, activeJobId, obsEpoch]);

  // Periodic workspace data refresh while extraction or assessment jobs are active
  useEffect(() => {
    if (!runningJDJob && !runningJob) return;
    const interval = window.setInterval(() => {
      void refresh();
    }, 2500);
    return () => window.clearInterval(interval);
  }, [Boolean(runningJDJob), Boolean(runningJob), refresh]);

  // Keyboard shortcut: Escape closes candidate drawer
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSelectedCandidateId(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Document Upload handlers
  const handleFileUpload = async (kind: 'cv' | 'jd', files: FileList | null) => {
    if (!files?.length) return;
    await action.run(async () => {
      let count = 0;
      for (const f of Array.from(files)) {
        await client.upload(workspaceId, kind, f);
        count++;
      }
      await refresh();
      action.setNotice(`${count} ${kind.toUpperCase()} document(s) uploaded successfully.`);
    });
  };

  // JD Actions
  const modifyJDField = (key: string, field: keyof JDRow, val: string) => {
    setJdDirty(true);
    setDraftRows(r => updateRowField(r, key, field, val));
  };
  const modifyJDYears = (key: string, text: string) => {
    setJdDirty(true);
    setDraftRows(r => updateRowYearText(r, key, text));
  };
  const removeJDCriterion = (key: string) => {
    setJdDirty(true);
    setDraftRows(r => removeRow(r, key));
  };
  const moveJDCriterion = (from: number, to: number) => {
    setJdDirty(true);
    setDraftRows(r => moveRow(r, from, to));
  };
  const addJDCriterion = () => {
    setJdDirty(true);
    const newRow = createEditableRow({
      ID: '',
      Requirement: '',
      Priority: 'required',
      Type: 'skill',
      'JD source': ''
    });
    setDraftRows(r => [...r, newRow]);
    setExpandedCriteria(prev => ({ ...prev, [newRow._clientKey]: true }));
  };

  const handleSaveTypedJD = (andExtract = true) => void action.run(async () => {
    if (typedJDText.length < 50) {
      throw new Error('Job description text must be at least 50 characters long.');
    }
    const file = new File([new Blob([typedJDText.trim()], { type: 'text/plain;charset=utf-8' })], 'manual_job_description.txt');
    const uploaded = await client.upload(workspaceId, 'jd', file);
    await refresh();
    if (uploaded && uploaded.id) {
      setSelectedJDId(uploaded.id);
    }
    action.setNotice('Job description text saved as manual_job_description.txt.');
    if (andExtract) {
      const docId = uploaded?.id || activeJDId;
      if (docId) {
        const req = { document_id: docId, provider, use_llm: llm, unified: false, yake_top_k: yake };
        const job = await submitOnce(workspaceId, 'jd_extract', req,
          k => client.getSubmission(workspaceId, k),
          k => client.startJD(workspaceId, docId, req, k)
        );
        setSelectedJobId(job.id);
        setObsEpoch(v => v + 1);
        await refresh();
        setActiveSection('jd');
        action.setNotice('Job description saved and criteria extraction started in worker.');
      }
    }
  });

  const handleExtractJD = () => void action.run(async () => {
    if (!activeJDId) throw new Error('Select a JD document first.');
    const req = { document_id: activeJDId, provider, use_llm: llm, unified: false, yake_top_k: yake };
    startDistinctIntent(workspaceId, 'jd_extract');
    const job = await submitOnce(workspaceId, 'jd_extract', req,
      k => client.getSubmission(workspaceId, k),
      k => client.startJD(workspaceId, activeJDId, req, k)
    );
    setSelectedJobId(job.id);
    setObsEpoch(v => v + 1);
    await refresh();
    setActiveSection('jd');
    action.setNotice('JD extraction job started in worker. Criteria review view opened.');
  });

  const handleSaveJD = (approve: boolean) => void action.run(async () => {
    if (!data.draft || !editingDraftId) throw new Error('Extract a JD first.');
    if (hasRowValidationErrors(draftRows)) {
      throw new Error('Please resolve highlighted experience year validation errors before saving.');
    }
    const rows = editableToCanonical(draftRows);
    if (approve) {
      if (jdDirty && data.approved?.draft_id === data.draft.id) {
        throw new Error('This JD is already approved. Save a new draft revision before re-approving.');
      }
      await client.approveJD(workspaceId, editingDraftId, data.draft.revision, rows);
      setJdDirty(false);
      await refresh();
      setActiveSection('weights');
      action.setNotice(`JD revision ${data.draft.revision} approved & frozen. Advancing to weight allocation.`);
    } else {
      await client.reviseJD(workspaceId, editingDraftId, data.draft.revision, rows);
      setJdDirty(false);
      await refresh();
      action.setNotice('New JD draft revision saved.');
    }
  });

  // Weights Actions & Per-Requirement Allocations
  const approvedRequirements = data.approved?.body.requirements ?? [];
  const byCategory = useMemo(() => {
    const map = { experience: [] as typeof approvedRequirements, education: [] as typeof approvedRequirements, jd: [] as typeof approvedRequirements };
    for (const r of approvedRequirements) {
      const rawKind = ((r as { kind?: string; type?: string }).kind ?? (r as { kind?: string; type?: string }).type ?? '').toLowerCase();
      if (rawKind === 'experience') map.experience.push(r);
      else if (rawKind === 'education') map.education.push(r);
      else map.jd.push(r);
    }
    return map;
  }, [approvedRequirements]);

  const calcPotential = (cat: 'experience' | 'education' | 'jd', share: number) => {
    if (!weightDraft) return 0;
    const catWeight = weightDraft[cat];
    const totalCat = weightDraft.experience + weightDraft.education + weightDraft.jd;
    if (totalCat <= 0) return 0;
    return (100.0 * catWeight / totalCat) * (share / 100.0);
  };

  const handleRebalanceReq = async (reqId: string, val: number) => {
    if (!weightDraft) return;
    try {
      const shares = await client.rebalance(workspaceId, reqId, val, weightDraft.requirement_shares_percent_of_category);
      setWeightDraft(w => w ? ({ ...w, requirement_shares_percent_of_category: shares }) : null);
    } catch {
      // Revert if API rebalance fails
    }
  };

  const totalWeight = weightDraft ? weightDraft.experience + weightDraft.education + weightDraft.jd : 100;
  const handleSaveWeights = () => void action.run(async () => {
    if (!currentWeights || !weightDraft) return;
    if (totalWeight !== 100) throw new Error('Total category weight must equal 100%.');
    await client.saveWeights(workspaceId, currentWeights.revision, weightDraft);
    await refresh();
    void rankings.refresh(true);
    setActiveSection('run');
    action.setNotice('Weights revision updated. Advancing to launch assessment.');
  });

  const handleEvenWeights = () => void action.run(async () => {
    const shares = await client.rebalance(workspaceId);
    if (weightDraft) {
      setWeightDraft(w => w ? ({ ...w, requirement_shares_percent_of_category: shares }) : null);
    }
  });

  // Assessment Dispatcher
  const [assessmentConfig, setAssessmentConfig] = useState<RunSettings>(() => defaultRunSettings(settings.configured_provider));
  const handleStartAssessment = () => void action.run(async () => {
    let approvedId = data.approved?.id;
    if (!approvedId) {
      if (jdInputMode === 'text' && typedJDText.trim().length >= 50) {
        action.setNotice('Uploading typed job description and extracting criteria in worker…');
        const file = new File([new Blob([typedJDText.trim()], { type: 'text/plain;charset=utf-8' })], 'manual_job_description.txt');
        const uploaded = await client.upload(workspaceId, 'jd', file);
        const extractReq = { document_id: uploaded.id, provider, use_llm: llm, unified: false, yake_top_k: yake };
        const intentKey = 'jd-extract-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8);
        const extractJob = await client.startJD(workspaceId, uploaded.id, extractReq, intentKey);
        setSelectedJobId(extractJob.id);
        let jobSnap = extractJob;
        while (!isTerminalJob(jobSnap.state)) {
          await new Promise(r => setTimeout(r, 1200));
          jobSnap = await client.getJob(workspaceId, extractJob.id);
        }
        if (jobSnap.state !== 'completed') {
          throw new Error(`JD criteria extraction failed: ${jobSnap.error_message || jobSnap.state}`);
        }
        const jdState = await client.getJD(workspaceId);
        if (!jdState.draft) throw new Error('No criteria draft produced from job description');
        const draftDetail = await client.getDraft(workspaceId, jdState.draft.id);
        const approvedRev = await client.approveJD(workspaceId, draftDetail.id, draftDetail.revision, draftDetail.rows || []);
        approvedId = approvedRev.id;
        await refresh();
      } else {
        throw new Error('Approve the JD before starting an assessment.');
      }
    }
    if (!cvs.length) throw new Error('Upload at least one candidate CV.');
    const candIds = cvs.map(c => c.id);
    const req = { candidate_ids: candIds, approved_revision_id: approvedId, ...assessmentConfig };
    startDistinctIntent(workspaceId, 'assess');
    const job = await submitOnce(workspaceId, 'assess', req,
      k => client.getSubmission(workspaceId, k),
      k => client.startAssessment(workspaceId, candIds, approvedId!, assessmentConfig, k)
    );
    setSelectedJobId(job.id);
    setObsEpoch(v => v + 1);
    await refresh();
    action.setNotice(`Candidate assessment job #${job.id.slice(0, 8)} submitted to Python worker.`);
  });

  // Export Revision ZIP
  const handleExport = async () => {
    if (!observedJob || !data.weights || exportBusy) return;
    setExportBusy(true);
    setExportNotice(null);
    try {
      const latest = await client.getJob(workspaceId, observedJob.id);
      if (latest.result_revision !== rankings.resultRevision || data.weights.revision !== rankings.weightRevision) {
        throw new Error('Result or weight revision changed. Refresh rankings before export.');
      }
      const exp = await client.export(workspaceId, observedJob.id, latest.result_revision, data.weights.revision);
      await downloadFileThroughBlob(`/api/v1/workspaces/${workspaceId}/exports/${exp.id}/download`, `Reliance_Weaving_Mills_Assessment_${exp.id.slice(0, 8)}.zip`);
      setExportNotice('Export archive generated and downloaded.');
    } catch (e: unknown) {
      action.run(async () => { throw e instanceof Error ? e : new Error('Export failed'); });
    } finally {
      setExportBusy(false);
    }
  };

  // Usage & Shadow Loaders
  const loadUsage = async () => {
    if (!activeJobId) return;
    try {
      const u = await client.getJobUsage(workspaceId, activeJobId);
      setUsage(u);
      setShowUsage(true);
    } catch (e: unknown) {
      action.run(async () => { throw e instanceof Error ? e : new Error('Usage metrics unavailable'); });
    }
  };

  // Job Controls: Cancel / Resume
  const handleCancelJob = () => void action.run(async () => {
    if (!activeJobId) return;
    await client.controlJob(workspaceId, activeJobId, 'cancel');
    setObsEpoch(v => v + 1);
    action.setNotice('Cancellation requested for active worker job.');
  });
  const handleResumeJob = () => void action.run(async () => {
    if (!activeJobId) return;
    await client.controlJob(workspaceId, activeJobId, 'resume');
    setObsEpoch(v => v + 1);
    action.setNotice('Job resumed with saved checkpoints preserved.');
  });

  const activeJob = observedJob ?? data.jobs.find(j => j.id === activeJobId) ?? null;
  const needsReviewCount = rankings.rows.filter(r => r.provisional || (r as any).unverified_count > 0).length;
  const hasNeedsReview = activeJob?.kind === 'assess' && activeJob.state === 'completed' && needsReviewCount > 0;
  const canResume = (activeJob && (activeJob.state === 'paused' || activeJob.state === 'failed' || activeJob.state === 'cancelled')) || hasNeedsReview;

  return (
    <div className="cockpit-root">
      {/* 1. TOP STATUS & PROGRESS BANNER */}
      {activeJob ? (
        <div className="run-status-strip" role="region" aria-label="Active assessment run">
          <div className="run-status-main">
            <div className="run-status-badge">
              {hasNeedsReview ? (
                <span className="badge warning" style={{ display: 'inline-flex', alignItems: 'center', gap: 5, padding: '3px 8px', borderRadius: 6, fontWeight: 600 }} title="One or more criteria could not be strictly verified">
                  <AlertTriangleIcon size={12} />
                  Completed · {needsReviewCount} Need Review
                </span>
              ) : activeJob.state === 'completed' ? (
                <span className="status-dot completed" title="Job completed successfully">
                  <CheckIcon size={12} style={{ strokeWidth: 3 }} />
                </span>
              ) : activeJob.state === 'running' ? (
                <span className="status-dot running icon-pulse" title="Job actively processing in worker" />
              ) : (
                <span className="status-dot queued" title={`Job ${activeJob.state}`} />
              )}
              <strong>{activeJob.kind === 'assess' ? 'Candidate Assessment' : 'JD Extraction'}</strong>
              <span className="mono small text-muted">#{activeJob.id.slice(0, 8)}</span>
              {!hasNeedsReview ? <Status value={activeJob.state} /> : null}
              {!observationOnline ? <span className="badge warning small">Stream reconnecting...</span> : null}
            </div>

            <div className="run-progress-group">
              <div className="run-progress-track">
                <div
                  className="run-progress-bar"
                  style={{
                    width: `${activeJob.total > 0 ? Math.round((activeJob.progress / activeJob.total) * 100) : activeJob.state === 'completed' ? 100 : 0}%`
                  }}
                />
              </div>

              <span className="small text-muted run-progress-text">
                {activeJob.kind === 'jd_extract'
                  ? (activeJob.state === 'completed' ? 'Extraction complete' : 'Extracting criteria in worker…')
                  : `${activeJob.progress} of ${activeJob.total} candidates (${activeJob.total > 0 ? Math.round((activeJob.progress / activeJob.total) * 100) : 0}%)`}
              </span>
            </div>
          </div>

          <div className="run-status-actions">
            {['queued', 'running'].includes(activeJob.state) ? (
              <Button size="small" kind="danger" disabled={action.busy} onClick={handleCancelJob}>
                Cancel Run
              </Button>
            ) : null}
            {canResume ? (
              <Button size="small" kind="primary" disabled={action.busy} onClick={handleResumeJob}>
                {hasNeedsReview ? 'Retry Unverified' : 'Resume Work'}
              </Button>
            ) : null}
            {data.jobs.length > 1 ? (
              <select
                aria-label="Select active job"
                className="run-switcher-select small"
                value={activeJob.id}
                onChange={e => { setSelectedJobId(e.target.value); setObsEpoch(v => v + 1); }}
              >
                {data.jobs.map(j => (
                  <option key={j.id} value={j.id}>
                    {j.kind === 'assess' ? 'Assessment' : 'JD'} #{j.id.slice(0, 8)} ({j.state} · {j.progress}/{j.total})
                  </option>
                ))}
              </select>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Global Action Feedback */}
      <Feedback error={action.error} notice={action.notice} />
      {exportNotice ? <Message kind="success">{exportNotice}</Message> : null}
      {activeJob?.kind === 'assess' && (rankings.rows.some(r => r.provisional) || hasNeedsReview) ? (
        <div className="callout warning" style={{ marginTop: 12, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, padding: '10px 14px', borderRadius: 'var(--radius)', border: '1px solid var(--warning)', background: 'rgba(234, 179, 8, 0.08)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <AlertTriangleIcon size={16} />
            <span>
              <strong>Completed · {needsReviewCount || 1} Candidate(s) Need Review:</strong> One or more criteria could not be strictly verified and used fallback provisional floor scoring.
            </span>
          </div>
          <Button size="small" kind="primary" disabled={action.busy} onClick={handleResumeJob}>
            Retry Unverified
          </Button>
        </div>
      ) : null}

      {/* 2. TOP GUIDED 4-STEP CONFIGURATION PIPELINE */}
      <div className="pipeline-stepper-panel" role="region" aria-label="Assessment Pipeline Configuration">
        <div className="pipeline-header">
          <div className="pipeline-header-info">
            <h2 className="pipeline-header-title">Assessment Configuration Pipeline</h2>
            <div className="pipeline-header-status">
              <button
                type="button"
                className={`status-pill clickable ${jds.length ? 'done' : 'pending'}`}
                onClick={() => { setActiveSection('intake'); setControlsOpen(true); }}
                title="Click to navigate to Step 1: Document Intake"
              >
                {jds.length ? `✓ 1. ${jds.length} JD Uploaded` : '1. Intake Needed'}
              </button>
              <button
                type="button"
                className={`status-pill clickable ${data.approved ? 'done' : data.draft ? 'warning' : 'pending'}`}
                onClick={() => { setActiveSection('jd'); setControlsOpen(true); }}
                title="Click to navigate to Step 2: JD Criteria Review"
              >
                {data.approved ? `✓ 2. Criteria Approved (Rev ${data.approved.revision})` : data.draft ? '2. Review Draft Criteria' : runningJDJob ? '2. Extracting Criteria…' : '2. Criteria Pending'}
              </button>
              <button
                type="button"
                className={`status-pill clickable ${!data.approved ? 'pending' : totalWeight === 100 ? 'done' : 'warning'}`}
                onClick={() => { setActiveSection('weights'); setControlsOpen(true); }}
                title="Click to navigate to Step 3: Scoring Weights"
              >
                {!data.approved ? '3. Weights Pending' : totalWeight === 100 ? `✓ 3. Weights Set (${totalWeight}%)` : `3. Weights ${totalWeight}% (Need 100%)`}
              </button>
              <button
                type="button"
                className={`status-pill clickable ${!data.approved || cvs.length === 0 ? 'pending' : runningJob ? 'warning' : 'done'}`}
                onClick={() => { setActiveSection('run'); setControlsOpen(true); }}
                title="Click to navigate to Step 4: Launch Assessment"
              >
                {!data.approved ? '4. Assessment Locked' : runningJob ? `4. Running (#${runningJob.id.slice(0, 8)})` : cvs.length ? `✓ 4. ${cvs.length} CVs Staged` : '4. Upload CVs'}
              </button>
            </div>
          </div>
          <div className="pipeline-header-actions">
            <Button
              size="small"
              kind="subtle"
              onClick={() => setControlsOpen(v => !v)}
              aria-expanded={controlsOpen}
            >
              {controlsOpen ? (
                <><ChevronUpIcon size={14} style={{ marginRight: 6 }} />Collapse Pipeline</>
              ) : (
                <><ChevronDownIcon size={14} style={{ marginRight: 6 }} />Configure Pipeline</>
              )}
            </Button>
          </div>
        </div>

        {controlsOpen ? (
          <div className="pipeline-body">
            {/* STEPPER NAVIGATION TABS */}
            <div className="pipeline-steps-nav">
              <button
                type="button"
                className={`pipeline-step-tab ${activeSection === 'intake' ? 'active' : ''}`}
                onClick={() => setActiveSection('intake')}
              >
                <span className="step-badge">1</span>
                <span className="step-title">Intake & Extraction</span>
                <span className="step-sub">{jds.length} JD · {cvs.length} CVs</span>
              </button>
              <button
                type="button"
                className={`pipeline-step-tab ${activeSection === 'jd' ? 'active' : ''}`}
                onClick={() => setActiveSection('jd')}
              >
                <span className="step-badge">2</span>
                <span className="step-title">JD Criteria Review</span>
                <span className="step-sub">{data.approved ? `Approved (Rev ${data.approved.revision})` : data.draft ? `Draft Rev ${data.draft.revision}` : runningJDJob ? 'Extracting in Worker…' : 'Pending Intake'}</span>
              </button>
              <button
                type="button"
                className={`pipeline-step-tab ${activeSection === 'weights' ? 'active' : ''}`}
                onClick={() => setActiveSection('weights')}
              >
                <span className="step-badge">3</span>
                <span className="step-title">Scoring Weights</span>
                <span className="step-sub">{data.approved ? `Sum: ${totalWeight}%` : 'Approve JD First'}</span>
              </button>
              <button
                type="button"
                className={`pipeline-step-tab ${activeSection === 'run' ? 'active' : ''}`}
                onClick={() => setActiveSection('run')}
              >
                <span className="step-badge">4</span>
                <span className="step-title">Launch Assessment</span>
                <span className="step-sub">{runningJob ? 'Assessment Running' : data.approved && cvs.length ? 'Ready to Run' : 'Needs Setup'}</span>
              </button>
            </div>

            {/* STEP 1: INTAKE & EXTRACTION */}
            {activeSection === 'intake' ? (
              <div className="pipeline-step-view">
                <div className="grid cols2">
                  <Panel>
                    <div className="card-header">
                      <h3>Job Description</h3>
                      <Status value={jds.length ? `${jds.length} Available` : 'Missing'} />
                    </div>

                    {/* DUAL-MODE SEGMENTED TOGGLE */}
                    <div className="segmented-control" style={{ marginBottom: 10 }}>
                      <button
                        type="button"
                        className={`segmented-btn ${jdInputMode === 'text' ? 'active' : ''}`}
                        onClick={() => setJdInputMode('text')}
                      >
                        <DocumentIcon size={14} style={{ marginRight: 6 }} />
                        Type / Paste JD
                      </button>
                      <button
                        type="button"
                        className={`segmented-btn ${jdInputMode === 'upload' ? 'active' : ''}`}
                        onClick={() => setJdInputMode('upload')}
                      >
                        <PlusIcon size={14} style={{ marginRight: 6 }} />
                        Upload JD File
                      </button>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14, flexWrap: 'wrap', gap: 6 }}>
                      <span className="badge small primary" id="active-jd-source-badge">
                        Active Source: {jdInputMode === 'text' ? 'Typed Text' : 'Uploaded File'}
                      </span>
                      {typedJDText.trim().length > 0 && jdInputMode === 'upload' ? (
                        <span className="small text-muted" id="preserved-draft-indicator">
                          Draft preserved: {jdWordCount} words
                        </span>
                      ) : null}
                    </div>

                    {jdInputMode === 'text' ? (
                      <div className="manual-jd-editor">
                        <FormField id="manual-jd-textarea" label="Job Description Text">
                          <textarea
                            id="manual-jd-textarea"
                            rows={8}
                            className="text-input"
                            style={{ width: '100%', minHeight: 180, resize: 'vertical', fontFamily: 'inherit', fontSize: 13, lineHeight: 1.5, boxSizing: 'border-box' }}
                            placeholder={"Paste or type full employer job description here...\n\nExample:\nJob Title: Senior Weaving Quality Assurance Specialist\nRequired Qualifications:\n- Minimum 4 years continuous QA experience in modern textile weaving mill or greige fabric manufacturing\n- Operational mastery of ASTM D5430 4-point defect grading system\n- Hands-on experience with high-speed Air-Jet looms (Toyota JAT, Picanol OmniPlus)\nPreferred:\n- ISO 9001:2015 internal auditor certification\n- B.Sc Textile Engineering"}
                            value={typedJDText}
                            onChange={e => setTypedJDText(e.target.value)}
                          />
                        </FormField>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 8, flexWrap: 'wrap', gap: 8 }}>
                          <span className={`small ${jdCharCount > 0 && !jdValidLength ? 'text-danger' : 'text-muted'}`} id="jd-counter-label">
                            {jdWordCount} words · {jdCharCount} characters
                            {jdCharCount > 0 && !jdValidLength ? ' (Minimum 50 characters required to extract criteria)' : ''}
                          </span>
                          <div className="row" style={{ gap: 8 }}>
                            <Button
                              size="small"
                              disabled={!jdValidLength || action.busy || Boolean(runningJDJob)}
                              onClick={() => handleSaveTypedJD(false)}
                            >
                              Save JD Text
                            </Button>
                            <Button
                              size="small"
                              kind="primary"
                              disabled={!jdValidLength || action.busy || Boolean(runningJDJob)}
                              onClick={() => handleSaveTypedJD(true)}
                            >
                              <PlayIcon size={13} style={{ marginRight: 6 }} />
                              {runningJDJob ? 'Extracting in worker…' : 'Save & Extract Criteria'}
                            </Button>
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div className="jd-upload-mode">
                        {jds.length ? (
                          <FormField id="dock-jd-select" label="Active Job Description">
                            <select
                              id="dock-jd-select"
                              value={activeJDId}
                              onChange={e => setSelectedJDId(e.target.value)}
                            >
                              {jds.map(d => <option key={d.id} value={d.id}>{d.filename}</option>)}
                            </select>
                          </FormField>
                        ) : (
                          <p className="small text-muted">Upload an employer job description file (.docx, .pdf, .txt) to extract evaluation criteria.</p>
                        )}
                        <div className="row wrap" style={{ marginTop: 12, gap: 10 }}>
                          <label className="file-upload-btn btn small">
                            <PlusIcon size={14} style={{ marginRight: 6 }} />Upload New JD (.docx, .pdf, .txt)
                            <input
                              type="file"
                              accept=".docx,.pdf,.txt,.md"
                              style={{ display: 'none' }}
                              onChange={e => { void handleFileUpload('jd', e.target.files); e.target.value = ''; }}
                            />
                          </label>
                          <Button
                            size="small"
                            kind="primary"
                            disabled={!activeJDId || action.busy || Boolean(runningJDJob)}
                            onClick={handleExtractJD}
                          >
                            <PlayIcon size={13} style={{ marginRight: 6 }} />{runningJDJob ? 'Extraction in progress in worker…' : 'Extract Criteria with Worker'}
                          </Button>
                        </div>
                      </div>
                    )}

                    {jds.length > 0 && jdInputMode === 'text' ? (
                      <div style={{ marginTop: 14, paddingTop: 10, borderTop: '1px solid var(--border-soft)' }}>
                        <FormField id="dock-jd-select-existing" label="Or select from previously saved JDs">
                          <select
                            id="dock-jd-select-existing"
                            value={activeJDId}
                            onChange={e => setSelectedJDId(e.target.value)}
                          >
                            {jds.map(d => <option key={d.id} value={d.id}>{d.filename}</option>)}
                          </select>
                        </FormField>
                      </div>
                    ) : null}
                  </Panel>

                  <Panel>
                    <div className="card-header">
                      <h3>Candidate CVs</h3>
                      <Status value={`${cvs.length} Staged`} />
                    </div>
                    <p className="small text-muted">
                      {cvs.length ? `${cvs.length} candidate CV file(s) uploaded and ready for evaluation.` : 'Upload applicant CVs (.docx, .pdf, .txt) to evaluate.'}
                    </p>
                    <label className="file-upload-btn btn small primary" style={{ marginTop: 12 }}>
                      <PlusIcon size={14} style={{ marginRight: 6 }} />Upload Candidate CVs (Batch)
                      <input
                        id="dock-upload-cv"
                        type="file"
                        multiple
                        accept=".docx,.pdf,.txt,.md"
                        style={{ display: 'none' }}
                        onChange={e => { void handleFileUpload('cv', e.target.files); e.target.value = ''; }}
                      />
                    </label>
                    <div style={{ marginTop: 12 }}>
                      <ActionLink to={workspacePath(workspaceId, 'uploads')}>
                        Manage & download raw files <ArrowRightIcon size={13} style={{ marginLeft: 4, display: 'inline-block', verticalAlign: 'middle' }} />
                      </ActionLink>
                    </div>
                  </Panel>
                </div>
              </div>
            ) : null}

            {/* STEP 2: JD CRITERIA & ROW-IDENTITY EDITOR */}
            {activeSection === 'jd' ? (
              <div className="pipeline-step-view">
                {data.approved && !editingApproved ? (
                  <div>
                    <div className="jd-approved-hero">
                      <div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ color: 'var(--brand-green)' }}><CheckCircleIcon size={20} /></span>
                          <strong style={{ fontSize: 16 }}>Approved Job Description · Revision {data.approved.revision} (Frozen)</strong>
                        </div>
                        <p className="small text-muted" style={{ margin: '4px 0 0 28px' }}>
                          {data.approved.body.requirements.length} employer requirements certified and locked for Protocol 58 scoring. Existing jobs retain this revision.
                        </p>
                      </div>
                      <div className="row wrap" style={{ gap: 8 }}>
                        <Button size="small" onClick={() => setEditingApproved(true)}>
                          Edit New Revision
                        </Button>
                        <Button size="small" kind="primary" disabled={!activeJDId || action.busy || Boolean(runningJDJob)} onClick={handleExtractJD}>
                          <PlayIcon size={13} style={{ marginRight: 6 }} />{runningJDJob ? 'Extracting in worker…' : 'Re-extract JD with Worker'}
                        </Button>
                      </div>
                    </div>

                    <div className="jd-approved-tag-grid">
                      {approvedRequirements.map((req, idx) => (
                        <div key={req.requirement_id || idx} className="jd-approved-tag-card">
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                            <span className="mono small font-bold" style={{ color: 'var(--brand-green)' }}>{req.requirement_id || `REQ-${idx + 1}`}</span>
                            <Status value={req.priority} />
                          </div>
                          <strong style={{ fontSize: 13, lineHeight: 1.4 }}>{cleanReqTitle(req.requirement_id, req.name)}</strong>
                          <span className="small text-muted" style={{ textTransform: 'capitalize' }}>Type: {(req as { kind?: string; type?: string }).kind || (req as { kind?: string; type?: string }).type || 'skill'}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="card-header">
                      <div>
                        <strong>Extracted Criteria</strong>
                        <span className="small text-muted block">
                          {data.approved ? `Approved Rev ${data.approved.revision} · Frozen` : data.draft ? `Draft Rev ${data.draft.revision}` : 'No JD Extracted'}
                        </span>
                      </div>
                      <div className="row" style={{ gap: 6 }}>
                        {data.approved ? (
                          <Button size="small" onClick={() => setEditingApproved(false)}>
                            Cancel & View Approved JD
                          </Button>
                        ) : null}
                        {data.draft ? (
                          <>
                            <Button size="small" disabled={action.busy || draftRows.length === 0} onClick={() => handleSaveJD(false)}>
                              Save Draft
                            </Button>
                            <Button size="small" kind="primary" disabled={action.busy || draftRows.length === 0} onClick={() => handleSaveJD(true)}>
                              Approve JD & Next
                            </Button>
                          </>
                        ) : null}
                      </div>
                    </div>

                {runningJDJob ? (
                  <Panel style={{ textAlign: 'center', padding: '36px 20px' }}>
                    <div className="icon-pulse" style={{ display: 'inline-flex', padding: 12, borderRadius: '50%', background: 'var(--accent-soft)', marginBottom: 14 }}>
                      <PlayIcon size={24} style={{ color: 'var(--brand-green)' }} />
                    </div>
                    <h3 style={{ marginBottom: 6 }}>JD Criteria Extraction in Progress</h3>
                    <p className="text-secondary" style={{ maxWidth: 540, margin: '0 auto 16px', fontSize: 13.5, lineHeight: 1.5 }}>
                      Python worker is actively extracting employer obligations, classifying requirement priorities, and anchoring exact source quotations. The criteria review editor will open automatically upon completion.
                    </p>
                    <div className="status-pill warning" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '5px 12px' }}>
                      <span className="mono">Job #{runningJDJob.id.slice(0, 8)}</span> · <span style={{ textTransform: 'capitalize' }}>{runningJDJob.state}</span>
                    </div>
                  </Panel>
                ) : !data.draft ? (
                  <Panel>
                    <Blank title="JD Not Extracted" description="Select an uploaded JD in Step 1 and extract criteria in worker." />
                    <div className="grid cols2" style={{ marginTop: 12 }}>
                      <FormField id="dock-extract-prov" label="Extraction Provider">
                        <select
                          id="dock-extract-prov"
                          value={provider}
                          onChange={e => setProvider(e.target.value as RunSettings['provider'])}
                        >
                          <option value="ollama">Ollama (Local)</option>
                          <option value="openrouter">OpenRouter (Cloud)</option>
                        </select>
                      </FormField>
                      <FormField id="dock-extract-yake" label="YAKE Keyword Threshold">
                        <input
                          id="dock-extract-yake"
                          type="number"
                          min={1}
                          max={150}
                          value={yake}
                          onChange={e => setYake(Number(e.target.value))}
                        />
                      </FormField>
                    </div>
                    <label className="row" style={{ marginTop: 8 }}>
                      <input
                        type="checkbox"
                        checked={llm}
                        onChange={e => setLLM(e.target.checked)}
                      />
                      <span>Enable AI-guided extraction</span>
                    </label>
                    <Button kind="primary" style={{ marginTop: 12, width: '100%' }} disabled={!activeJDId || action.busy || Boolean(runningJDJob)} onClick={handleExtractJD}>
                      {runningJDJob ? 'Extraction in progress in worker…' : 'Extract JD with Worker'}
                    </Button>
                  </Panel>
                ) : (
                  <div className="criteria-list">
                    {draftRows.map((row, idx) => {
                      const isExpanded = expandedCriteria[row._clientKey] ?? false;
                      return (
                        <div className="criteria-item-card" key={row._clientKey}>
                          <div
                            className="criteria-item-header"
                            onClick={() => setExpandedCriteria(prev => ({ ...prev, [row._clientKey]: !isExpanded }))}
                            role="button"
                            tabIndex={0}
                            onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') setExpandedCriteria(prev => ({ ...prev, [row._clientKey]: !isExpanded })); }}
                          >
                            <div className="criteria-meta">
                              <span className="mono small font-bold">{row.ID || `REQ-${idx + 1}`}</span>
                              <Status value={row.Priority} />
                              <span className="badge small">{row.Type}</span>
                            </div>
                            <span className="criteria-toggle-glyph">
                              {isExpanded ? <ChevronUpIcon size={12} /> : <ChevronDownIcon size={12} />}
                            </span>
                          </div>

                          <p className="criteria-preview-text">
                            {row.Requirement || 'Empty requirement text...'}
                          </p>

                          {isExpanded ? (
                            <div className="criteria-expand-body">
                              <FormField id={`crit-req-${row._clientKey}`} label="Requirement Description">
                                <textarea
                                  id={`crit-req-${row._clientKey}`}
                                  rows={2}
                                  value={row.Requirement}
                                  onChange={e => modifyJDField(row._clientKey, 'Requirement', e.target.value)}
                                />
                              </FormField>

                              <div className="grid cols2" style={{ marginTop: 8 }}>
                                <FormField id={`crit-prio-${row._clientKey}`} label="Priority">
                                  <select
                                    id={`crit-prio-${row._clientKey}`}
                                    value={row.Priority}
                                    onChange={e => modifyJDField(row._clientKey, 'Priority', e.target.value)}
                                  >
                                    <option value="required">Required</option>
                                    <option value="preferred">Preferred</option>
                                    <option value="unknown">Unknown</option>
                                  </select>
                                </FormField>

                                <FormField id={`crit-type-${row._clientKey}`} label="Criterion Type">
                                  <select
                                    id={`crit-type-${row._clientKey}`}
                                    value={row.Type}
                                    onChange={e => modifyJDField(row._clientKey, 'Type', e.target.value)}
                                  >
                                    {['skill', 'experience', 'education', 'certification', 'license', 'responsibility', 'eligibility', 'other'].map(t => (
                                      <option key={t} value={t}>{t}</option>
                                    ))}
                                  </select>
                                </FormField>
                              </div>

                              <FormField id={`crit-years-${row._clientKey}`} label="Minimum Experience (Years; blank = engine derived)">
                                <input
                                  id={`crit-years-${row._clientKey}`}
                                  inputMode="decimal"
                                  value={row.yearText}
                                  onChange={e => modifyJDYears(row._clientKey, e.target.value)}
                                />
                              </FormField>
                              {row.yearError ? (
                                <p className="small text-danger" style={{ color: 'var(--danger)', marginTop: 2 }}>{row.yearError}</p>
                              ) : null}

                              <FormField id={`crit-src-${row._clientKey}`} label="Exact Employer JD Quotation">
                                <textarea
                                  id={`crit-src-${row._clientKey}`}
                                  rows={2}
                                  value={row['JD source']}
                                  onChange={e => modifyJDField(row._clientKey, 'JD source', e.target.value)}
                                />
                              </FormField>

                              <div className="toolbar" style={{ marginTop: 8 }}>
                                <Button size="small" disabled={idx === 0} onClick={() => moveJDCriterion(idx, idx - 1)}>
                                  <ArrowUpIcon size={13} style={{ marginRight: 4 }} />Up
                                </Button>
                                <Button size="small" disabled={idx === draftRows.length - 1} onClick={() => moveJDCriterion(idx, idx + 1)}>
                                  <ArrowDownIcon size={13} style={{ marginRight: 4 }} />Down
                                </Button>
                                <Button size="small" kind="danger" disabled={draftRows.length <= 1} onClick={() => removeJDCriterion(row._clientKey)}>
                                  Delete
                                </Button>
                              </div>
                            </div>
                          ) : null}
                        </div>
                      );
                    })}

                    <Button size="small" style={{ marginTop: 10, width: '100%' }} onClick={addJDCriterion}>
                      <PlusIcon size={14} style={{ marginRight: 6 }} />Add Source-Backed Criterion
                    </Button>
                  </div>
                )}
                  </>
                )}
              </div>
            ) : null}

            {/* STEP 3: WEIGHT ALLOCATION (ZERO-CALL RECALCULATION) */}
            {activeSection === 'weights' ? (
              <div className="pipeline-step-view">
                <div className="card-header">
                  <strong>Weight Allocation</strong>
                  <Status value={`Total: ${totalWeight}%`} />
                </div>
                <p className="small text-muted">
                  Modifying weights recalculates leaderboards instantly with zero model calls.
                </p>

                {weightDraft ? (
                  <Panel style={{ marginTop: 10 }}>
                    <FormField id="weight-exp" label={`Experience Weight: ${weightDraft.experience}%`}>
                      <input
                        id="weight-exp"
                        type="range"
                        min={0}
                        max={100}
                        value={weightDraft.experience}
                        onChange={e => setWeightDraft(w => w ? ({ ...w, experience: Number(e.target.value) }) : null)}
                      />
                    </FormField>

                    <FormField id="weight-edu" label={`Education Weight: ${weightDraft.education}%`}>
                      <input
                        id="weight-edu"
                        type="range"
                        min={0}
                        max={100}
                        value={weightDraft.education}
                        onChange={e => setWeightDraft(w => w ? ({ ...w, education: Number(e.target.value) }) : null)}
                      />
                    </FormField>

                    <FormField id="weight-jd" label={`Other JD Criteria Weight: ${weightDraft.jd}%`}>
                      <input
                        id="weight-jd"
                        type="range"
                        min={0}
                        max={100}
                        value={weightDraft.jd}
                        onChange={e => setWeightDraft(w => w ? ({ ...w, jd: Number(e.target.value) }) : null)}
                      />
                    </FormField>

                    <div className="toolbar" style={{ marginTop: 12 }}>
                      <Button size="small" onClick={handleEvenWeights}>
                        Reset Equal Shares
                      </Button>
                      <Button
                        size="small"
                        kind="primary"
                        disabled={action.busy || totalWeight !== 100}
                        onClick={handleSaveWeights}
                      >
                        Save & Recalculate
                      </Button>
                    </div>
                    {totalWeight !== 100 ? (
                      <p className="small text-danger" style={{ color: 'var(--danger)', marginTop: 6 }}>
                        Category weights must sum to 100% (currently {totalWeight}%).
                      </p>
                    ) : null}

                    {approvedRequirements.length > 0 ? (
                      <details className="individual-allocations-accordion" style={{ marginTop: 20, borderTop: '1px solid var(--border-soft)', paddingTop: 14 }}>
                        <summary style={{ cursor: 'pointer', fontWeight: 600, fontSize: 13.5, color: 'var(--accent)', display: 'flex', alignItems: 'center', gap: 6 }}>
                          <ChevronDownIcon size={14} />
                          Edit individual JD allocations ({approvedRequirements.length} Criteria)
                        </summary>
                        <p className="small text-muted" style={{ marginTop: 8, marginBottom: 14 }}>
                          Fine-tune individual requirement influence within each category. Adjusting one share rebalances peers in that category automatically.
                        </p>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                          {(['experience', 'education', 'jd'] as const).map(cat => {
                            const entries = byCategory[cat];
                            if (!entries.length) return null;
                            const catLabel = cat === 'jd' ? 'Other JD Criteria' : cat.charAt(0).toUpperCase() + cat.slice(1);
                            return (
                              <div key={cat} style={{ background: 'var(--bg-soft)', padding: '12px 14px', borderRadius: 10 }}>
                                <div style={{ fontSize: 12, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.05em', color: 'var(--text-muted)', marginBottom: 8 }}>
                                  {catLabel} · {entries.length} requirement(s) · {weightDraft[cat]}% Category Weight
                                </div>
                                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                                  {entries.map((req: typeof approvedRequirements[number]) => {
                                    const defaultShare = Number((100.0 / entries.length).toFixed(2));
                                    const currentShare = weightDraft.requirement_shares_percent_of_category?.[req.requirement_id] ?? defaultShare;
                                    const potential = calcPotential(cat, currentShare);
                                    return (
                                      <div
                                        key={req.requirement_id}
                                        style={{
                                          display: 'flex',
                                          alignItems: 'center',
                                          justifyContent: 'space-between',
                                          gap: 12,
                                          padding: '10px 12px',
                                          background: 'var(--surface)',
                                          borderRadius: 8,
                                          border: '1px solid var(--border-soft)'
                                        }}
                                      >
                                        <div style={{ flex: 1, minWidth: 0 }}>
                                          <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)', lineHeight: 1.4 }}>
                                            <span className="mono" style={{ color: 'var(--text-muted)', marginRight: 6 }}>{req.requirement_id}</span>
                                            <span>{cleanReqTitle(req.requirement_id, req.name)}</span>
                                            <span className="badge small" style={{ marginLeft: 8 }}>
                                              {req.priority.charAt(0).toUpperCase() + req.priority.slice(1)}
                                            </span>
                                          </div>
                                          <div className="mono" style={{ fontSize: 11.5, color: 'var(--accent)', marginTop: 3 }}>
                                            Possible overall score: {potential.toFixed(2)} / 100 points
                                          </div>
                                        </div>

                                        <div className="stepper-group">
                                          <button
                                            type="button"
                                            className="stepper-btn"
                                            disabled={action.busy || entries.length === 1}
                                            onClick={() => {
                                              const nextVal = Math.max(0, Math.round((currentShare - 1) * 100) / 100);
                                              void handleRebalanceReq(req.requirement_id, nextVal);
                                            }}
                                            aria-label="Decrease share"
                                          >
                                            −
                                          </button>
                                          <input
                                            type="number"
                                            className="stepper-input mono"
                                            min={0}
                                            max={100}
                                            step={0.01}
                                            value={Number(currentShare.toFixed(2))}
                                            onChange={e => {
                                              const val = Number(e.target.value);
                                              setWeightDraft(w => w ? ({
                                                ...w,
                                                requirement_shares_percent_of_category: {
                                                  ...w.requirement_shares_percent_of_category,
                                                  [req.requirement_id]: val,
                                                },
                                              }) : null);
                                            }}
                                            onBlur={e => {
                                              const val = Number(e.target.value);
                                              if (Number.isFinite(val)) {
                                                void handleRebalanceReq(req.requirement_id, val);
                                              }
                                            }}
                                          />
                                          <button
                                            type="button"
                                            className="stepper-btn"
                                            disabled={action.busy || entries.length === 1}
                                            onClick={() => {
                                              const nextVal = Math.min(100, Math.round((currentShare + 1) * 100) / 100);
                                              void handleRebalanceReq(req.requirement_id, nextVal);
                                            }}
                                            aria-label="Increase share"
                                          >
                                            +
                                          </button>
                                        </div>
                                      </div>
                                    );
                                  })}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </details>
                    ) : null}
                  </Panel>
                ) : (
                  <Blank title="Weights Unavailable" description="Approve a JD first in Step 2 to configure scoring weights." />
                )}
              </div>
            ) : null}

            {/* STEP 4: LAUNCH ASSESSMENT */}
            {activeSection === 'run' ? (
              <div className="pipeline-step-view">
                <Panel>
                  <div className="card-header">
                    <strong>Launch Candidate Assessment</strong>
                    <Status value={data.approved ? 'Ready' : 'JD Unapproved'} />
                  </div>
                  <div className="grid cols2" style={{ marginTop: 12 }}>
                    <FormField id="dock-run-provider" label="Execution Provider">
                      <select
                        id="dock-run-provider"
                        value={assessmentConfig.provider}
                        onChange={e => setAssessmentConfig(v => ({ ...v, provider: e.target.value as RunSettings['provider'] }))}
                      >
                        <option value="ollama">Local Ollama ({settings.ollama_model})</option>
                        <option value="openrouter">Cloud OpenRouter ({settings.openrouter_model})</option>
                      </select>
                    </FormField>

                    <div>
                      <label className="field-label" style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 6 }}>
                        Assessment Mode
                      </label>
                      <div style={{ display: 'flex', alignItems: 'center', height: 42 }}>
                        <span className="badge small primary">
                          AI Unified Assessment (Protocol 58)
                        </span>
                      </div>
                    </div>
                  </div>

                  <div style={{ marginTop: 16 }}>
                    <Button
                      kind="primary"
                      style={{ width: '100%' }}
                      disabled={(!data.approved && !(jdInputMode === 'text' && jdValidLength)) || cvs.length === 0 || action.busy || Boolean(runningJob)}
                      onClick={handleStartAssessment}
                    >
                      <PlayIcon size={14} style={{ marginRight: 6 }} />{runningJob ? `Assessment #${runningJob.id.slice(0, 8)} in progress…` : activeJob ? `Start New Assessment (${cvs.length} Staged CVs)` : `Start Assessment (${cvs.length} Staged CVs)`}
                    </Button>
                    {runningJob ? (
                      <p className="small text-muted" style={{ textAlign: 'center', marginTop: 8 }}>
                        An assessment job is currently executing in the background worker. Results will populate automatically upon completion.
                      </p>
                    ) : null}
                  </div>
                </Panel>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* 3. CENTER CANVAS: CANDIDATE RANKINGS & LEADERBOARD */}
      <main className="cockpit-main-canvas" id="cockpit-leaderboard-anchor" aria-label="Candidate Rankings Canvas">
        {/* STATS SUMMARY BAR (3 EQUAL CARDS) */}
        <div className="cockpit-stats-bar">
          <div className="cockpit-stat-item">
            <span className="stat-label">Processed run total</span>
            <span className="stat-number">{rankings.total}</span>
            <span className="stat-sub">{candidateFilter ? 'Matching search query' : 'All evaluated in run'}</span>
          </div>
          <div className="cockpit-stat-item">
            <span className="stat-label">Official scores</span>
            <span className="stat-number">{rankings.officialCount}</span>
            <span className="stat-sub">Completed evaluations</span>
          </div>
          <div className="cockpit-stat-item">
            <span className="stat-label">Unfinished</span>
            <span className="stat-number">{rankings.unfinishedCount}</span>
            <span className="stat-sub">In-flight or pending</span>
          </div>
        </div>

        {/* SEARCH & CONTROLS TOOLBAR */}
        <div className="cockpit-table-toolbar">
          <div className="search-field-container" style={{ position: 'relative' }}>
            <SearchIcon size={15} style={{ position: 'absolute', left: 12, top: 13, color: 'var(--text-muted)', pointerEvents: 'none' }} />
            <input
              id="cockpit-candidate-search"
              type="text"
              placeholder="Search candidate filename or name..."
              value={candidateFilter}
              onChange={e => { setCandidateFilter(e.target.value); setPage(0); }}
              className="search-input"
              style={{ paddingLeft: 36 }}
            />
          </div>

          <div className="toolbar-actions">
            <Button size="small" onClick={() => { setPage(0); rankings.resetPin(); void rankings.refresh(true); }}>
              <RefreshIcon size={14} style={{ marginRight: 6 }} />Refresh Rankings
            </Button>
            <Button size="small" kind="primary" disabled={exportBusy || rankings.total === 0} onClick={() => void handleExport()}>
              <DownloadIcon size={14} style={{ marginRight: 6 }} />Export Archive (ZIP)
            </Button>
            <Button size="small" onClick={() => void loadUsage()}>
              <ChartBarIcon size={14} style={{ marginRight: 6 }} />Usage & Costs
            </Button>
          </div>
        </div>

        {/* REVISION CONFLICT BANNER */}
        {rankings.error ? (
          <Panel className="error-panel" style={{ marginBottom: 12 }}>
            <Message kind="warn"><strong>Revision notice:</strong> {rankings.error.message}</Message>
            <Button size="small" kind="primary" style={{ marginTop: 8 }} onClick={() => { setPage(0); rankings.resetPin(); void rankings.refresh(true); }}>
              Reload Latest Revision
            </Button>
          </Panel>
        ) : null}

        {/* RANKINGS LEADERBOARD TABLE */}
        <Panel className="table-panel">

          {rankings.rows.length ? (
            <>
              <div className="table-scroller desktop-table-scroller">
                <table className="cockpit-table">
                  <thead>
                    <tr>
                      <th scope="col" style={{ width: 64 }}>Rank</th>
                      <th scope="col">Candidate Name</th>
                      <th scope="col" style={{ width: 140 }}>Score</th>
                      <th scope="col" style={{ width: 90 }}>Required</th>
                      <th scope="col" style={{ width: 90 }}>Preferred</th>
                      <th scope="col" style={{ width: 110 }}>State</th>
                      <th scope="col" style={{ width: 150 }}>Details & Why</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rankings.rows.map(row => {
                      const isSelected = selectedCandidateId === row.candidate_id;
                      const scoreVal = row.weighted_score !== null ? row.weighted_score : null;
                      return (
                        <tr
                          key={row.candidate_id}
                          className={`cockpit-table-row ${isSelected ? 'row-selected' : ''}`}
                          onClick={() => setSelectedCandidateId(row.candidate_id)}
                        >
                          <td className="mono font-bold">
                            {row.rank !== null ? `#${row.rank}` : '—'}
                          </td>
                          <td>
                            <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
                              <strong>{row.candidate}</strong>
                              {row.evaluation_mode === 'unreadable_scanned_pdf' ? (
                                <span className="badge danger small" style={{ fontSize: 10, padding: '1px 5px' }}>
                                  Unreadable Scanned PDF
                                </span>
                              ) : null}
                            </div>
                            <span className="mono small text-muted block">{row.candidate_id.slice(0, 10)}</span>
                          </td>
                          <td>
                            {row.evaluation_mode === 'unreadable_scanned_pdf' ? (
                              <span className="badge danger small">OCR Required</span>
                            ) : scoreVal !== null ? (
                              <div className="score-meter-wrap">
                                <span className="score-text mono font-bold">{scoreVal.toFixed(1)}%</span>
                                <div className="mini-progress-bar">
                                  <div className="mini-progress-fill" style={{ width: `${Math.min(100, Math.max(0, scoreVal))}%` }} />
                                </div>
                              </div>
                            ) : (
                              <span className="badge warning">Not ready</span>
                            )}
                          </td>
                          <td className="mono">{row.required}</td>
                          <td className="mono">{row.preferred}</td>
                          <td><Status value={row.score_status} /></td>
                          <td>
                            <Button
                              size="small"
                              kind={isSelected ? 'primary' : 'subtle'}
                              onClick={(e: MouseEvent<HTMLButtonElement>) => {
                                e.stopPropagation();
                                handleViewWhyAndDetails(row.candidate_id);
                              }}
                              title={`Inspect evidence & ranking rationale for ${row.candidate}`}
                            >
                              <DocumentIcon size={13} style={{ marginRight: 5 }} />
                              {isSelected ? 'Hide Details' : 'Why & Details'}
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <div className="mobile-candidate-list">
                {rankings.rows.map(row => {
                  const isSelected = selectedCandidateId === row.candidate_id;
                  const scoreVal = row.weighted_score !== null ? row.weighted_score : null;
                  return (
                    <div
                      key={row.candidate_id}
                      className={`mobile-candidate-card ${isSelected ? 'row-selected' : ''}`}
                      onClick={() => setSelectedCandidateId(row.candidate_id)}
                    >
                      <div className="mobile-candidate-card-header">
                        <div className="mobile-candidate-rank">
                          {row.rank !== null ? `#${row.rank}` : '—'}
                        </div>
                        <div className="mobile-candidate-name-col">
                          <strong>{row.candidate}</strong>
                          <span className="mono small text-muted block">{row.candidate_id.slice(0, 10)}</span>
                        </div>
                        <div className="mobile-candidate-score-col">
                          {row.evaluation_mode === 'unreadable_scanned_pdf' ? (
                            <span className="badge danger small">OCR Required</span>
                          ) : scoreVal !== null ? (
                            <span className="score-text mono font-bold">{scoreVal.toFixed(1)}%</span>
                          ) : (
                            <span className="badge warning small">Pending</span>
                          )}
                        </div>
                      </div>
                      <div className="mobile-candidate-meta">
                        <span>Req: {row.required}</span>
                        <span>Pref: {row.preferred}</span>
                        <Status value={row.score_status} />
                      </div>
                      <div className="mobile-candidate-actions">
                        <Button
                          size="small"
                          kind={isSelected ? 'primary' : 'subtle'}
                          onClick={(e: MouseEvent<HTMLButtonElement>) => {
                            e.stopPropagation();
                            handleViewWhyAndDetails(row.candidate_id);
                          }}
                        >
                          <DocumentIcon size={13} style={{ marginRight: 5 }} />
                          {isSelected ? 'Hide Details' : 'Why & Details'}
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          ) : (
            <Blank
              title="No Candidate Rankings"
              description={candidateFilter ? 'No candidates match your search filter.' : 'Launch an assessment run to view candidate rankings.'}
            />
          )}

          {/* PAGINATION */}
          <div className="cockpit-pagination">
            <span className="small text-muted">
              Showing {rankings.rows.length ? page * 50 + 1 : 0}–{Math.min((page + 1) * 50, rankings.total)} of {rankings.total} matching candidates
            </span>
            <div className="pagination-buttons">
              <Button size="small" disabled={page === 0} onClick={() => setPage(v => Math.max(0, v - 1))}>
                <ChevronLeftIcon size={13} style={{ marginRight: 4 }} />Previous
              </Button>
              <Button size="small" disabled={(page + 1) * 50 >= rankings.total} onClick={() => setPage(v => v + 1)}>
                Next<ChevronRightIcon size={13} style={{ marginLeft: 4 }} />
              </Button>
            </div>
          </div>
        </Panel>

        {/* 3.5 WHY CANDIDATES RANKED THIS WAY (Collapsible Accordion) */}
        {rankings.rows.length > 0 ? (
          <div className="why-accordion-container" id="ranking-explained-section" style={{ marginTop: 20 }}>
            <div
              className="why-accordion-header"
              onClick={() => setRankingExplainedOpen(v => !v)}
              role="button"
              tabIndex={0}
              onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') setRankingExplainedOpen(v => !v); }}
            >
              <div>
                <div className="section-eyebrow" style={{ fontSize: 11, fontWeight: 700, color: 'var(--brand-green)', letterSpacing: '0.06em' }}>
                  RANKING EXPLAINED
                </div>
                <h3 style={{ margin: '3px 0 0', fontSize: 16 }}>
                  Why candidates ranked this way ({rankings.rows.length} candidates)
                </h3>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span className="small text-muted">{rankingExplainedOpen ? 'Click to collapse' : 'Click to expand'}</span>
                <Button size="small" kind="subtle" onClick={(e: MouseEvent<HTMLButtonElement>) => { e.stopPropagation(); setRankingExplainedOpen(v => !v); }}>
                  {rankingExplainedOpen ? <ChevronUpIcon size={14} /> : <ChevronDownIcon size={14} />}
                  <span style={{ marginLeft: 4 }}>{rankingExplainedOpen ? 'Collapse' : 'Expand'}</span>
                </Button>
              </div>
            </div>

            {rankingExplainedOpen ? (
              <div className="ranking-explanations-list" style={{ padding: '16px 20px' }}>
                {rankings.rows.map(row => {
                  const isSelected = selectedCandidateId === row.candidate_id;
                  const scoreStr = row.weighted_score !== null ? `${row.weighted_score.toFixed(2)}%` : 'Provisional';
                  return (
                    <div
                      key={row.candidate_id}
                      className={`ranking-explanation-card ${isSelected ? 'selected' : ''}`}
                      onClick={() => handleViewWhyAndDetails(row.candidate_id)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          handleViewWhyAndDetails(row.candidate_id);
                        }
                      }}
                    >
                      <div className="explanation-rank-badge mono">
                        #{row.rank !== null ? row.rank : '—'}
                      </div>
                      <div className="explanation-card-content">
                        <div className="explanation-card-header">
                          <span className="explanation-candidate-name">{row.candidate}</span>
                          {row.evaluation_mode === 'unreadable_scanned_pdf' ? (
                            <span className="badge danger small">OCR Required</span>
                          ) : (
                            <span className="explanation-candidate-score mono">{scoreStr}</span>
                          )}
                        </div>
                        <p className="explanation-card-body">
                          {row.evaluation_mode === 'unreadable_scanned_pdf'
                            ? 'Unreadable Scanned PDF · No extractable digital text layer found in document. Candidate isolated from scoring to avoid false negative evaluation. Transcribe with OCR before running assessment.'
                            : row.placement_reason ||
                              (row.rank === 1
                                ? `Top-ranked at ${scoreStr} because the current JD weights favor the candidate's verified matches. This is the highest verified weighted total.`
                                : `Rank #${row.rank ?? '—'} at ${scoreStr}. The position reflects verified evidence contributions.`)}
                        </p>
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* 4. CANDIDATE FULL DETAIL & WHY SECTION (MOUNTED BELOW THE TABLE) */}
        {selectedCandidateId && activeJobId ? (
          <section
            className="candidate-detail-mount-section"
            ref={detailSectionRef}
            id="candidate-detail-section"
            aria-label="Candidate Scorecard and Evidence"
          >
            <CandidateDetailView
              workspaceId={workspaceId}
              jobId={activeJobId}
              candidateId={selectedCandidateId}
              onClose={() => setSelectedCandidateId(null)}
              onBackToLeaderboard={() => {
                const el = document.getElementById('cockpit-leaderboard-anchor');
                if (el) el.scrollIntoView({ behavior: 'smooth' });
              }}
              onFocusedReviewComplete={() => void rankings.refresh()}
            />
          </section>
        ) : null}
      </main>

      {/* MODAL 1: PROVIDER USAGE & COSTS */}
      {showUsage && usage ? (
        <div className="modal-backdrop" onClick={() => setShowUsage(false)}>
          <div className="modal-dialog" onClick={e => e.stopPropagation()}>
            <Panel>
              <div className="card-header">
                <h2>Provider Usage & Cost Metrics</h2>
                <Button size="small" onClick={() => setShowUsage(false)}>
                  <CloseIcon size={14} style={{ marginRight: 4 }} />Close
                </Button>
              </div>
              <p className="small">Job: <span className="mono">{usage.job_id}</span> · Provider: <strong>{usage.provider}</strong> · Model: <strong>{usage.model}</strong></p>
              <div className="grid cols3" style={{ marginTop: 14, marginBottom: 14 }}>
                <div><small>Logical Model Calls</small><p className="font-bold">{usage.logical_model_calls}</p></div>
                <div><small>Actual HTTP Attempts</small><p className="font-bold">{usage.actual_model_request_attempts}</p></div>
                <div><small>Prompt Reuses</small><p className="font-bold">{usage.reused_prompt_calls}</p></div>
              </div>
              <p><strong>Token Usage:</strong> {usage.token_usage.total_tokens !== null && usage.token_usage.total_tokens !== undefined ? `Prompt: ${usage.token_usage.prompt_tokens} · Completion: ${usage.token_usage.completion_tokens} · Total: ${usage.token_usage.total_tokens}` : 'Preserved as unknown'}</p>
              <p><strong>Cost Label:</strong> {usage.cost_label}</p>
            </Panel>
          </div>
        </div>
      ) : null}
    </div>
  );
}
