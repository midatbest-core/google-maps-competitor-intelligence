import { useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Check, Copy, PenLine, X } from 'lucide-react';
import { getDrafts, getPostSources, regenerateContent, retryGeneration, startGeneration, type Draft, type GenerationRequest } from '../api';
import { useProject } from '../components/AppLayout';
import { EvidenceDialog } from '../components/Evidence';
import { Dialog, Empty, Field, Loaded, Notice, Page, Segmented, Status, type Tone } from '../components/ui';
import { useToast } from '../context/ToastContext';
import { plural, timeAgo } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';

const STATUS: Record<Draft['status'], [Tone, string]> = {
  QUEUED: ['busy', 'Waiting'], RUNNING: ['busy', 'Writing'], SUCCESS: ['good', 'Ready'],
  FAILED: ['bad', 'Failed'], REJECTED_DUPLICATE: ['warn', 'Too similar'],
};
const CONTEXT: Record<string, string> = {
  topic: 'Topic', keyword: 'Keyword', content_type: 'Kind of post', competitor_post: 'Competitor post', marketing_opportunity: 'Opportunity',
};
const waiting = (d: Draft) => d.status === 'QUEUED' || d.status === 'RUNNING';
const isIdea = (d: Draft) => d.source_context?.workflow_mode === 'MARKETING_OPPORTUNITIES';

interface Context { type: string; value: string; label: string; generationId?: string }

export default function Content() {
  const { projectId, reload } = useProject();
  const { showToast } = useToast();
  const [params, setParams] = useSearchParams();
  const [limit, setLimit] = useState(20);
  const drafts = useLoad(() => getDrafts(projectId, limit), `${projectId}`, items => (items.some(waiting) ? 2500 : null));
  const sources = useLoad(() => getPostSources(projectId), projectId);

  const [mode, setMode] = useState<'post' | 'ideas'>('post');
  const type = params.get('context_type');
  const value = params.get('context_value') ?? '';
  const context: Context | null = type && value && type in CONTEXT ? {
    type, value, generationId: params.get('context_generation_id') ?? undefined,
    label: type === 'competitor_post' ? sources.data?.find(s => s.id === value)?.summary.slice(0, 90) ?? 'Selected post' : value,
  } : null;
  const [topic, setTopic] = useState(params.get('topic') ?? '');
  const [facts, setFacts] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [changing, setChanging] = useState<Draft | null>(null);
  const [evidence, setEvidence] = useState<string[] | null>(null);

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError('');
    try {
      await work();
      await Promise.all([drafts.reload(), reload()]);
      return true;
    } catch (err) {
      setError(errorText(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const request: GenerationRequest = mode === 'ideas'
      ? { generation_type: 'IDEA', workflow_mode: 'MARKETING_OPPORTUNITIES' }
      : {
          generation_type: 'FULL', workflow_mode: 'CREATE_CONTENT',
          topic: topic.trim() || undefined, campaign_context: facts.trim() || undefined,
          context_type: context?.type, context_value: context?.value, context_generation_id: context?.generationId,
        };
    void run(() => startGeneration(projectId, request));
  };

  const applyOpportunity = (d: Draft) => {
    setMode('post');
    setParams({ context_type: 'marketing_opportunity', context_value: d.topic || 'Opportunity', context_generation_id: d.id }, { replace: true });
    window.scrollTo(0, 0);
  };

  return (
    <Page title="Content" about="Drafts for your own Google updates, based on what your competitors do. Nothing is published for you.">
      <div className="studio">
        <form className="panel" onSubmit={submit}>
          <Segmented label="What to write" value={mode} onChange={setMode} options={[{ value: 'post', label: 'A post' }, { value: 'ideas', label: 'Ideas' }]} />
          {mode === 'ideas' ? <p className="muted">Suggests an opportunity from the gaps between you and your competitors. You can turn it into a post afterwards.</p> : <>
            {context ? (
              <div className="notice">
                <div className="grow"><strong>{CONTEXT[context.type]}</strong>{context.label}</div>
                <button type="button" className="btn small icon ghost" onClick={() => setParams({}, { replace: true })} aria-label="Start without this"><X size={15} /></button>
              </div>
            ) : (
              <Field label="Answer a competitor's post (optional)">
                <select value="" disabled={!sources.data?.length} onChange={e => setParams({ context_type: 'competitor_post', context_value: e.target.value }, { replace: true })}>
                  <option value="">{sources.data?.length ? 'Choose a post' : 'No posts collected yet'}</option>
                  {sources.data?.map(s => <option key={s.id} value={s.id}>{s.business_name}: {(s.summary || 'Post').slice(0, 80)}</option>)}
                </select>
              </Field>
            )}
            {context?.type !== 'topic' && <Field label="Topic (optional)"><input value={topic} onChange={e => setTopic(e.target.value)} maxLength={255} placeholder="Weekend brunch" /></Field>}
            <Field label="Facts and wishes" hint="Prices, dates and offers appear only if you write them here.">
              <textarea value={facts} onChange={e => setFacts(e.target.value)} maxLength={2000} placeholder="Brunch on Sundays from 9 to 1. Friendly tone." />
            </Field>
          </>}
          {error && <Notice tone="bad">{error}</Notice>}
          <button className="btn primary" disabled={busy}>{busy ? 'Sending…' : mode === 'ideas' ? 'Find an opportunity' : 'Write a draft'}</button>
        </form>

        <div className="stack">
          <Loaded from={drafts}>{items => items.length === 0 ? (
            <Empty icon={PenLine} title="No drafts yet">Choose what to write. A draft takes about ten seconds.</Empty>
          ) : <>
            {items.map(d => (
              <DraftCard key={d.id} draft={d} busy={busy}
                onChange={() => setChanging(d)}
                onRetry={() => run(() => retryGeneration(projectId, d.id))}
                onUse={() => applyOpportunity(d)}
                onEvidence={setEvidence}
                onCopyFailed={() => showToast('Copying is blocked by your browser. Select the text instead.', 'error')} />
            ))}
            {items.length === limit && limit < 100 && (
              <button className="btn" style={{ justifySelf: 'start' }} disabled={drafts.loading} onClick={() => { setLimit(100); window.setTimeout(drafts.reload); }}>Show older drafts</button>
            )}
          </>}</Loaded>
        </div>
      </div>
      {changing && <ChangeDialog busy={busy} onClose={() => setChanging(null)} onSubmit={async reason => {
        await run(() => regenerateContent(projectId, changing.id, reason));
        setChanging(null);
      }} />}
      {evidence && <EvidenceDialog projectId={projectId} title="Posts used for this draft" ids={evidence} onClose={() => setEvidence(null)} />}
    </Page>
  );
}

function DraftCard({ draft: d, busy, onChange, onRetry, onUse, onEvidence, onCopyFailed }: {
  draft: Draft; busy: boolean; onChange: () => void; onRetry: () => void; onUse: () => void; onEvidence: (ids: string[]) => void; onCopyFailed: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [tone, label] = STATUS[d.status];
  const text = (d.generation_type === 'IDEA' ? d.generated_idea : d.full_copy) ?? '';
  const info = d.source_context;
  const check = info?.check_before_publishing ?? [];
  const sources = info?.evidence?.post_ids ?? [];
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      onCopyFailed();
    }
  };
  return (
    <article className="panel draft">
      <header>
        <div><h2>{info?.title || d.topic || (isIdea(d) ? 'Opportunity' : 'Draft')}</h2><p>{isIdea(d) ? 'Opportunity' : 'Post'}, {timeAgo(d.created_at)}</p></div>
        <Status tone={tone}>{label}</Status>
      </header>
      {d.status === 'FAILED' && <Notice tone="bad" action={<button className="btn small" disabled={busy} onClick={onRetry}>Try again</button>}>{d.error_message || 'The draft could not be written.'}</Notice>}
      {d.status === 'REJECTED_DUPLICATE' && <Notice tone="warn" title="Almost the same as an earlier draft" action={<button className="btn small" disabled={busy} onClick={onChange}>Write it differently</button>} />}
      {d.status === 'SUCCESS' && <>
        <p className="prose">{text}</p>
        {(d.cta || d.image_concept) && (
          <table><tbody>
            {d.cta && <tr><th scope="row">Button or closing line</th><td>{d.cta}</td></tr>}
            {d.image_concept && <tr><th scope="row">Picture idea</th><td>{d.image_concept}</td></tr>}
          </tbody></table>
        )}
        {check.length > 0 && <Notice tone="warn" title="Check before you publish">The draft mentions things you did not tell us: {check.join(', ')}. Remove them unless they are true.</Notice>}
        {info?.too_long && <Notice tone="warn">Longer than the 1,500 characters Google allows ({text.length.toLocaleString()}). Shorten it first.</Notice>}
        {info?.rationale && <details><summary>Why this draft</summary><p className="muted">{info.rationale}</p></details>}
        <div className="row">
          <button className="btn small" onClick={copy}>{copied ? <Check size={14} aria-hidden /> : <Copy size={14} aria-hidden />}{copied ? 'Copied' : 'Copy text'}</button>
          {isIdea(d) ? <button className="btn small" onClick={onUse}>Turn into a post</button> : <button className="btn small" disabled={busy} onClick={onChange}>Change it</button>}
          {sources.length > 0 && <button className="btn small ghost" onClick={() => onEvidence(sources.slice(0, 10))}>Based on {plural(sources.length, 'post')}</button>}
        </div>
      </>}
    </article>
  );
}

function ChangeDialog({ busy, onClose, onSubmit }: { busy: boolean; onClose: () => void; onSubmit: (reason: string) => void }) {
  const [reason, setReason] = useState('');
  return (
    <Dialog title="Write it differently" onClose={onClose} footer={<button className="btn primary" form="change" disabled={busy}>{busy ? 'Sending…' : 'Write a new version'}</button>}>
      <form id="change" onSubmit={e => { e.preventDefault(); onSubmit(reason.trim()); }}>
        <Field label="What should be different? (optional)" hint="The current version is kept.">
          <textarea value={reason} onChange={e => setReason(e.target.value)} maxLength={1000} placeholder="Shorter, and mention that we open early." autoFocus />
        </Field>
      </form>
    </Dialog>
  );
}
