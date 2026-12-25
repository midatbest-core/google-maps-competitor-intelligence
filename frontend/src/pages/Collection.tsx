import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Play, RefreshCw, Square, Trash2 } from 'lucide-react';
import { ACTIVE_RUN, cancelScrapeRun, deleteScrapeRun, getScrapeRun, getScrapeRuns, getWorker, resumeScrapeRun, startScrape, type ScrapeRun, type ScrapeRunCompetitor } from '../api';
import { useProject } from '../components/AppLayout';
import { Confirm, Empty, Loaded, Notice, Page, Status, type Tone } from '../components/ui';
import { useToast } from '../context/ToastContext';
import { plural, timeAgo } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';

const RUN: Record<string, [Tone, string]> = {
  QUEUED: ['busy', 'Waiting to start'],
  RUNNING: ['busy', 'Collecting'],
  RETRYING: ['busy', 'Continuing after an interruption'],
  PAUSED_MANUAL_INTERVENTION: ['paused', 'Paused by Google'],
  PARTIAL_SUCCESS: ['warn', 'Finished with gaps'],
  SUCCESS: ['good', 'Finished'],
  FAILED: ['bad', 'Failed'],
  CANCELLED: ['idle', 'Cancelled'],
};

const BUSINESS: Record<string, [Tone, string]> = {
  PENDING: ['idle', 'Not reached yet'],
  RUNNING: ['busy', 'Reading posts'],
  SUCCESS: ['good', 'Collected'],
  PARTIAL_SUCCESS: ['warn', 'Partly collected'],
  NO_DATA: ['idle', 'Has no posts'],
  NOT_CHECKED: ['warn', 'Could not check'],
  VERIFICATION_REQUIRED: ['paused', 'Blocked by Google'],
  ERROR: ['bad', 'Not collected'],
  FAILED: ['bad', 'Not collected'],
  CANCELLED: ['idle', 'Cancelled'],
};

/** What a reason means, and what can be done about it. */
const REASONS: Record<string, string> = {
  PARTIAL: 'Some posts could not be read.',
  CAPTCHA: 'Google asked to confirm that a person is visiting. Resume later.',
  CONSENT_REQUIRED: 'Google showed its consent page instead of the business.',
  LIMITED_VIEW: 'Google shows visitors who are not signed in one post at most, and showed none here. The business may still post.',
  RATE_LIMITED: 'Google is receiving too many requests. Resume in an hour or later.',
  PAGE_UNAVAILABLE: 'The page of this business could not be opened. It may have been removed.',
  NOT_A_PLACE: 'The link does not lead to a single business. Remove it and add the right link.',
  LAYOUT_CHANGED: 'Google changed its page, so posts can no longer be read reliably.',
  TIMEOUT: 'The page took too long to answer.',
  NETWORK: 'The connection failed.',
  INVALID_LINK: 'There is no usable Google Maps link for this business.',
  POSTS_OFF: 'Post collection is switched off on this server.',
  INTERNAL: 'A fault on our side. Please report it if it happens again.',
};

export default function Collection() {
  const { projectId, summary, reload } = useProject();
  const { showToast } = useToast();
  const runs = useLoad(() => getScrapeRuns(projectId), projectId);
  const worker = useLoad(getWorker, 'worker', () => 30_000);
  const [chosen, setChosen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<ScrapeRun | null>(null);
  const runId = chosen ?? runs.data?.[0]?.id;

  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await work();
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    // Also after a failure: the run may have changed in the meantime.
    await Promise.all([runs.reload(), reload()]);
    setBusy(false);
  };

  const active = runs.data?.some(r => ACTIVE_RUN.includes(r.status));
  const start = (
    <button className="btn primary" disabled={busy || active || !summary.competitor_count} onClick={() => act(async () => { await startScrape(projectId); setChosen(null); })}>
      <RefreshCw size={16} aria-hidden />{active ? 'Collection is running' : 'Collect posts now'}
    </button>
  );

  return (
    <Page title="Collection" about="Reads the public Google Maps updates of your competitors, one business at a time. Posts already known are not stored twice." actions={start}>
      {!summary.competitor_count && (
        <Notice tone="warn" title="There is no business to collect" action={<Link className="btn small" to="../competitors/find">Find competitors</Link>}>Follow at least one business first.</Notice>
      )}
      {worker.data?.worker === 'not running' && (
        <Notice tone="warn" title="The background worker is not running">Collections, analysis and drafts wait until it is back. Start it on the server.</Notice>
      )}
      <Loaded from={runs}>{items => items.length === 0 ? (
        <Empty icon={RefreshCw} title="Nothing collected yet">
          A collection takes about half a minute per business. You can leave this page while it runs.
        </Empty>
      ) : <>
        {runId && <RunDetails key={runId} runId={runId} busy={busy} onAct={act} onChanged={() => Promise.all([runs.reload(), reload()])} />}
        <section className="panel">
          <header><h2>Earlier collections</h2></header>
          <table className="cards">
            <thead><tr><th>Collection</th><th>Result</th><th className="num">Businesses</th><th className="num">Actions</th></tr></thead>
            <tbody>
              {items.map(r => {
                const [tone, label] = RUN[r.status] ?? ['idle', r.status];
                return (
                  <tr key={r.id}>
                    <th scope="row">Number {r.run_number ?? '–'}<small>{r.start_time ? timeAgo(r.start_time) : 'Not started'}</small></th>
                    <td><Status tone={tone}>{label}</Status></td>
                    <td className="num" data-label="Businesses collected">{r.competitors_succeeded} of {r.total_competitors ?? r.competitors_attempted}</td>
                    <td><div className="row" style={{ justifyContent: 'flex-end' }}>
                      {r.id !== runId && <button className="btn small" onClick={() => { setChosen(r.id); window.scrollTo(0, 0); }}>Show</button>}
                      {!ACTIVE_RUN.includes(r.status) && <button className="btn small icon" aria-label={`Delete collection ${r.run_number}`} title="Delete" onClick={() => setDeleting(r)}><Trash2 size={15} /></button>}
                    </div></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
      </>}</Loaded>
      {deleting && (
        <Confirm title={`Delete collection ${deleting.run_number ?? ''}?`} action="Delete" onClose={() => setDeleting(null)}
          onConfirm={async () => { await act(() => deleteScrapeRun(projectId, deleting.id)); setChosen(null); setDeleting(null); }}>
          Only the record of this collection is deleted. The posts it found are kept.
        </Confirm>
      )}
    </Page>
  );
}

function RunDetails({ runId, busy, onAct, onChanged }: { runId: string; busy: boolean; onAct: (work: () => Promise<unknown>) => Promise<void>; onChanged: () => void }) {
  const run = useLoad(() => getScrapeRun(runId), runId, r => (ACTIVE_RUN.includes(r.status) ? 2500 : null));
  const status = run.data?.status;
  const previous = useRef(status);
  useEffect(() => {
    // Counts elsewhere on the page change when a run ends.
    if (previous.current && status && previous.current !== status) onChanged();
    previous.current = status;
  });

  const act = (work: () => Promise<unknown>) => onAct(async () => { await work(); await run.reload(); });

  return (
    <Loaded from={run} rows={5}>{r => {
      const [tone, label] = RUN[r.status] ?? ['idle', r.status];
      const active = ACTIVE_RUN.includes(r.status);
      const total = r.total_competitors ?? r.competitors_attempted;
      const done = r.competitors_completed ?? 0;
      const rows = r.competitor_runs ?? [];
      const left = rows.some(c => ['PENDING', 'NOT_CHECKED', 'VERIFICATION_REQUIRED', 'ERROR', 'FAILED', 'CANCELLED'].includes(c.status));
      const added = rows.reduce((sum, c) => sum + c.new_posts, 0);
      return (
        <section className="panel" aria-live="polite">
          <header>
            <div>
              <h2>Collection {r.run_number ?? ''}</h2>
              <p>{r.start_time ? `Started ${timeAgo(r.start_time)}. ` : ''}{plural(added, 'new post')}{active ? ' so far' : ''}.</p>
            </div>
            <Status tone={tone}>{label}</Status>
          </header>
          {active && total > 0 && (
            <div className="stack" style={{ gap: 6 }}>
              <div className="meter" role="progressbar" aria-valuenow={done} aria-valuemin={0} aria-valuemax={total} aria-label="Businesses finished"><i style={{ transform: `scaleX(${done / total})` }} /></div>
              <p className="muted">
                {done} of {total} finished{r.currently_processing_name && `, now reading ${r.currently_processing_name}`}
                {r.estimated_remaining_formatted && `. About ${r.estimated_remaining_formatted} left`}.
              </p>
            </div>
          )}
          {r.status === 'PAUSED_MANUAL_INTERVENTION' && (
            <Notice tone="warn" title="Google stopped answering">Everything collected so far is kept. Wait a while and resume. Collecting less often makes this less likely.</Notice>
          )}
          <div className="row">
            {active && <button className="btn" disabled={busy} onClick={() => act(() => cancelScrapeRun(runId))}><Square size={14} aria-hidden />Cancel</button>}
            {!active && r.status !== 'SUCCESS' && left && (
              <button className="btn" disabled={busy} onClick={() => act(() => resumeScrapeRun(runId))}><Play size={14} aria-hidden />Resume with the unfinished businesses</button>
            )}
          </div>
          <table className="cards">
            <thead><tr><th>Business</th><th>Result</th><th className="num">New</th><th className="num">Already known</th></tr></thead>
            <tbody>{rows.map(c => <BusinessRow key={c.id} row={c} />)}</tbody>
          </table>
        </section>
      );
    }}</Loaded>
  );
}

function BusinessRow({ row }: { row: ScrapeRunCompetitor }) {
  // One visible post is a good result, but never the whole picture.
  const glimpse = row.status === 'SUCCESS' && row.reason_code === 'LIMITED_VIEW';
  const [tone, label] = glimpse ? ['warn', 'Latest visible post only'] as [Tone, string] : BUSINESS[row.status] ?? ['idle', row.status];
  const reason = glimpse ? 'Google hides older posts from visitors who are not signed in.' : row.reason_code && row.reason_code !== 'NO_POSTS' ? REASONS[row.reason_code] ?? row.error_message : null;
  const read = ['SUCCESS', 'PARTIAL_SUCCESS', 'NO_DATA'].includes(row.status);
  return (
    <tr>
      <th scope="row">{row.business?.business_name ?? 'Unknown business'}</th>
      <td>
        <Status tone={tone}>{label}</Status>
        {reason && <small>{reason}</small>}
        {row.posts_failed > 0 && <small>{plural(row.posts_failed, 'post')} could not be read.</small>}
        {row.new_reviews > 0 && <small>{plural(row.new_reviews, 'new review')}</small>}
        {row.review_error && <small>Reviews: {row.review_error}</small>}
      </td>
      <td className="num" data-label="New">{read ? row.new_posts : '–'}</td>
      <td className="num" data-label="Already known">{read ? row.duplicates_skipped : '–'}</td>
    </tr>
  );
}
