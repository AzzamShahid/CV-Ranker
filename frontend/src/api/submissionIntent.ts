/** Durable, opaque local UI operation intent. No CV, JD, secrets or settings stored. */
export type IntentKind = 'jd_extract' | 'assess';
export type SubmissionIntent = {
  version: 1;
  workspace: string;
  kind: IntentKind;
  fingerprint: string;
  key: string;
  state: 'pending' | 'accepted';
  created: number;
  jobId?: string;
  isNew?: boolean;
};
const prefix = 'textilehr:submission-intent:v1:';
function locationFor(workspace:string,kind:IntentKind):string {return `${prefix}${workspace}:${kind}`;}
function epochFor(workspace:string,kind:IntentKind):string {return `${prefix}epoch:${workspace}:${kind}`;}
function jsonStable(value:unknown):string {
  if (Array.isArray(value)) return `[${value.map(jsonStable).join(',')}]`;
  if (value && typeof value === 'object') {
    const fields=Object.entries(value as Record<string,unknown>).sort(([a],[b])=>a<b?-1:a>b?1:0);
    return `{${fields.map(([key,item])=>`${JSON.stringify(key)}:${jsonStable(item)}`).join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}
async function sha256(value:string):Promise<string> {
  const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(value));
  return Array.from(new Uint8Array(hash),part=>part.toString(16).padStart(2,'0')).join('');
}
/** Intent creation is deterministic across tabs; concurrent same requests share one key. */
export async function submissionIntent(workspace:string,kind:IntentKind,payload:unknown):Promise<SubmissionIntent> {
  let epoch=localStorage.getItem(epochFor(workspace,kind));
  if (!epoch) {
    epoch=`${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    try { localStorage.setItem(epochFor(workspace,kind), epoch); } catch {}
  }
  const fingerprint=await sha256(jsonStable({workspace,kind,payload,epoch}));
  const path=locationFor(workspace,kind);
  const old=readPendingIntent(workspace,kind);
  if (old?.fingerprint===fingerprint)return old;
  const intent:SubmissionIntent={version:1,workspace,kind,fingerprint,key:`ui-${fingerprint}`,state:'pending',created:Date.now(),isNew:true};
  // Contains only a hashed request identity and opaque key, not filenames or CV data.
  try { localStorage.setItem(path,JSON.stringify(intent)); } catch {}
  return intent;
}
export function readPendingIntent(workspace:string,kind:IntentKind):SubmissionIntent|null {
  try {
    const raw=localStorage.getItem(locationFor(workspace,kind));
    if (!raw)return null;
    const value:unknown=JSON.parse(raw);
    if (!value||typeof value!=='object')return null;
    const row=value as Partial<SubmissionIntent>;
    if (row.version!==1||row.workspace!==workspace||row.kind!==kind||
       typeof row.key!=='string'||!/^ui-[a-f0-9]{64}$/.test(row.key)||
       typeof row.fingerprint!=='string'||row.fingerprint.length!==64||
       (row.state!=='pending'&&row.state!=='accepted'))return null;
    return row as SubmissionIntent;
  }catch{return null;}
}
export function markAccepted(intent:SubmissionIntent,jobId:string):void {
  const latest=readPendingIntent(intent.workspace,intent.kind);
  if (latest?.key!==intent.key)return; // A newer intent must not be overwritten.
  localStorage.setItem(locationFor(intent.workspace,intent.kind),JSON.stringify({...intent,state:'accepted',jobId}));
}
/** Explicitly opt in to a *new* job for identical inputs; no implicit key rotation. */
export function startDistinctIntent(workspace:string,kind:IntentKind):void {
  try {
    localStorage.setItem(epochFor(workspace,kind),`${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
    localStorage.removeItem(locationFor(workspace,kind));
  } catch {}
}

/** Resolve an accepted but unacknowledged submission *before* a new POST. */
export async function submitOnce<T extends {id:string}>(
  workspace:string, kind:IntentKind, payload:unknown,
  lookup:(key:string)=>Promise<T>, submit:(key:string)=>Promise<T>,
):Promise<T> {
  let intent=await submissionIntent(workspace,kind,payload);
  if (!intent.isNew) {
    try {
      const existing=await lookup(intent.key);
      const state=(existing as {state?:string})?.state;
      if (typeof state==='string' && (state==='completed'||state==='completed_with_errors'||state==='failed'||state==='cancelled')) {
        startDistinctIntent(workspace,kind);
        intent=await submissionIntent(workspace,kind,payload);
        const job=await submit(intent.key);
        markAccepted(intent,job.id);
        return job;
      }
      markAccepted(intent,existing.id);
      return existing;
    }catch(error:unknown) {
      // If the submission was tombstoned / deliberately deleted on the server,
      // advance to a new distinct intent epoch and submit a fresh job.
      const isConflict = Boolean(error && typeof error==='object' && (
        ('status' in error && (error as {status:unknown}).status===409) ||
        ('message' in error && typeof (error as {message:string}).message==='string' &&
          (error as {message:string}).message.includes('deliberately deleted'))
      ));
      if (isConflict) {
        startDistinctIntent(workspace,kind);
        intent=await submissionIntent(workspace,kind,payload);
        const job=await submit(intent.key);
        markAccepted(intent,job.id);
        return job;
      }
      // Only a definite HTTP 404 authorizes a new POST. A disconnected
      // lookup could mean the server already accepted the original request.
      const missing=Boolean(error && typeof error==='object' && 'status' in error &&
        (error as {status:unknown}).status===404);
      if (!missing)throw error;
    }
  }
  try {
    const job=await submit(intent.key);
    markAccepted(intent,job.id);
    return job;
  }catch(original:unknown) {
    const isConflict = Boolean(original && typeof original==='object' && (
      ('status' in original && (original as {status:unknown}).status===409) ||
      ('message' in original && typeof (original as {message:string}).message==='string' &&
        (original as {message:string}).message.includes('deliberately deleted'))
    ));
    if (isConflict) {
      startDistinctIntent(workspace,kind);
      const freshIntent=await submissionIntent(workspace,kind,payload);
      const job=await submit(freshIntent.key);
      markAccepted(freshIntent,job.id);
      return job;
    }
    // The POST response may have been lost after the DB transaction committed.
    // A read can recover the durable job without another assessment request.
    try {
      const job=await lookup(intent.key);
      markAccepted(intent,job.id);
      return job;
    }catch {throw original;}
  }
}
