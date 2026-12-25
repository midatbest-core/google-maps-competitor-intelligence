import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, ExternalLink, LocateFixed, Search, SearchX } from 'lucide-react';
import {
  bulkRejectCandidates, bulkSelectCandidates, getDiscoveryCandidates, getDiscoveryRuns, resumeDiscovery, startDiscovery, unselectCandidate,
  type DiscoveryCandidate, type DiscoveryRun,
} from '../api';
import { useProject } from '../components/AppLayout';
import { Empty, Field, Loaded, Notice, Page, Segmented, Skeleton, Status } from '../components/ui';
import { useToast } from '../context/ToastContext';
import { plural, safeUrl } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';

type Filter = 'new' | 'added' | 'hidden';
const FILTERS: Record<Filter, DiscoveryCandidate['status'][]> = {
  new: ['NEW'], added: ['SELECTED', 'ALREADY_COMPETITOR', 'OWN_BUSINESS'], hidden: ['REJECTED'],
};
const running = (run?: DiscoveryRun) => run?.status === 'QUEUED' || run?.status === 'RUNNING';

export default function Discovery() {
  const { projectId, reload } = useProject();
  const { showToast } = useToast();
  const runs = useLoad(() => getDiscoveryRuns(projectId), projectId, items => (running(items[0]) ? 2000 : null));
  const run = runs.data?.[0];
  const found = useLoad(() => getDiscoveryCandidates(projectId), `${projectId}${run?.id}${run?.status}`);
  const [filter, setFilter] = useState<Filter>('new');
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  const act = async (work: () => Promise<unknown>, message?: string) => {
    setBusy(true);
    try {
      await work();
      setPicked(new Set());
      await Promise.all([found.reload(), reload()]);
      if (message) showToast(message, 'success');
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    setBusy(false);
  };

  const all = found.data ?? [];
  const shown = all
    .filter(c => FILTERS[filter].includes(c.status))
    .sort((a, b) => (b.relevance_score ?? 0) - (a.relevance_score ?? 0));
  const toggle = (id: string) => setPicked(old => {
    const next = new Set(old);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  const count = (f: Filter) => all.filter(c => FILTERS[f].includes(c.status)).length;

  return (
    <Page
      title="Find competitors"
      about="Searches Google Maps through Google's official service. You choose which results to follow."
      actions={<Link className="btn" to=".." relative="path"><ArrowLeft size={16} aria-hidden />Competitors</Link>}
    >
      <SearchForm key={run?.id ?? 'first'} last={run} disabled={running(run)} onStarted={runs.reload} projectId={projectId} />
      <Loaded from={runs} rows={2}>{() => run ? <RunSummary run={run} onRetry={() => act(async () => { await resumeDiscovery(projectId, run.id); await runs.reload(); })} /> : null}</Loaded>

      {all.length > 0 && <>
        <Segmented label="Show" value={filter} onChange={f => { setFilter(f); setPicked(new Set()); }} options={[
          { value: 'new', label: `To review (${count('new')})` }, { value: 'added', label: `Following (${count('added')})` }, { value: 'hidden', label: `Hidden (${count('hidden')})` },
        ]} />
        {shown.length === 0 ? <p className="muted">{filter === 'new' ? 'You have been through every result.' : 'Nothing here.'}</p> : (
          <section className="panel">
            <table className="cards">
              <thead><tr>
                {filter === 'new' && <th><input type="checkbox" aria-label="Select all" checked={picked.size === shown.length} onChange={e => setPicked(new Set(e.target.checked ? shown.map(c => c.id) : []))} /></th>}
                <th>Business</th><th>Category</th><th>Google rating</th><th className="num">Distance</th>{filter !== 'new' && <th />}
              </tr></thead>
              <tbody>
                {shown.map(c => (
                  <tr key={c.id} className="pick">
                    {filter === 'new' && <td><input type="checkbox" aria-label={`Select ${c.business_name}`} checked={picked.has(c.id)} onChange={() => toggle(c.id)} /></td>}
                    <th scope="row">
                      {safeUrl(c.source_url) ? <a href={safeUrl(c.source_url)} target="_blank" rel="noreferrer">{c.business_name} <ExternalLink size={12} aria-label="(opens Google Maps)" /></a> : c.business_name}
                      {c.status === 'OWN_BUSINESS' && <span className="tag">You</span>}
                      <small>{c.address}</small>
                    </th>
                    <td data-label="Category">{c.category ?? 'Unknown'}</td>
                    <td data-label="Google rating">{c.rating ? `${c.rating.toFixed(1)} (${(c.review_count ?? 0).toLocaleString()})` : 'None'}</td>
                    <td className="num" data-label="Distance">{c.distance_km == null ? '–' : `${c.distance_km.toFixed(1)} km`}</td>
                    {filter !== 'new' && <td className="num">
                      {c.status !== 'OWN_BUSINESS' && c.status !== 'ALREADY_COMPETITOR' && (
                        <button className="btn small" disabled={busy} onClick={() => act(() => unselectCandidate(projectId, c.id))}>{c.status === 'REJECTED' ? 'Show again' : 'Stop following'}</button>
                      )}
                    </td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}
      </>}
      {found.loading && !found.data && run && <Skeleton />}
      {run?.status === 'SUCCESS' && found.data?.length === 0 && <Empty icon={SearchX} title="No businesses found">Try a more general word, or a larger distance.</Empty>}

      {picked.size > 0 && (
        <div className="bulkbar" role="region" aria-label="Selected businesses">
          <strong className="grow">{plural(picked.size, 'business', 'businesses')} selected</strong>
          <button className="btn small" disabled={busy} onClick={() => act(() => bulkRejectCandidates(projectId, [...picked]))}>Hide</button>
          <button className="btn small primary" disabled={busy} onClick={() => act(() => bulkSelectCandidates(projectId, [...picked]), 'Added to your competitors')}>Follow</button>
        </div>
      )}
    </Page>
  );
}

function SearchForm({ projectId, last, disabled, onStarted }: { projectId: string; last?: DiscoveryRun; disabled: boolean; onStarted: () => Promise<void> }) {
  const [query, setQuery] = useState(last?.query ?? '');
  const [location, setLocation] = useState(last?.location ?? '');
  const [position, setPosition] = useState<{ latitude: number; longitude: number } | null>(
    !last?.location && last?.latitude != null && last.longitude != null ? { latitude: last.latitude, longitude: last.longitude } : null,
  );
  const [radius, setRadius] = useState(last?.radius ?? 5);
  const [max, setMax] = useState(last?.max_results ?? 20);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!location.trim() && !position) return setError('Enter a place, or use your position.');
    setBusy(true);
    setError('');
    try {
      await startDiscovery(projectId, { query: query.trim(), radius, max_results: max, ...(position ?? { location: location.trim() }) });
      await onStarted();
    } catch (err) {
      if (mounted.current) setError(errorText(err));
    }
    if (mounted.current) setBusy(false);
  };

  const locate = () => {
    if (!navigator.geolocation) return setError('Your browser cannot tell your position. Enter a place instead.');
    navigator.geolocation.getCurrentPosition(
      p => { setPosition({ latitude: p.coords.latitude, longitude: p.coords.longitude }); setLocation(''); setError(''); },
      () => setError('Your position is not available. Enter a place instead.'),
      { timeout: 10_000 },
    );
  };

  return (
    <form className="panel" onSubmit={submit}>
      {error && <Notice tone="bad">{error}</Notice>}
      <div className="form-grid">
        <Field label="Type of business"><input value={query} onChange={e => setQuery(e.target.value)} placeholder="Bakery" required maxLength={500} /></Field>
        <div className="stack" style={{ gap: 6 }}>
          <Field label="Near"><input value={position ? 'Your position' : location} readOnly={!!position} onChange={e => setLocation(e.target.value)} onFocus={() => setPosition(null)} placeholder="Koregaon Park, Pune" maxLength={500} /></Field>
          <button type="button" className="btn small ghost" style={{ justifySelf: 'start' }} onClick={locate}><LocateFixed size={14} aria-hidden />Use my position</button>
        </div>
        <Field label={`Within ${radius} km`}><input type="range" min={1} max={50} value={radius} onChange={e => setRadius(+e.target.value)} /></Field>
        <Field label="Results" hint="Every 20 results are one paid request to Google.">
          <select value={max} onChange={e => setMax(+e.target.value)}>{[20, 40, 60].map(n => <option key={n} value={n}>Up to {n}</option>)}</select>
        </Field>
      </div>
      <button className="btn primary" style={{ justifySelf: 'start' }} disabled={busy || disabled}><Search size={16} aria-hidden />{busy || disabled ? 'Searching…' : 'Search'}</button>
    </form>
  );
}

function RunSummary({ run, onRetry }: { run: DiscoveryRun; onRetry: () => void }) {
  if (running(run)) return <Status tone="busy">Searching for “{run.query}”. This takes a few seconds.</Status>;
  if (run.status === 'FAILED') {
    return <Notice tone="bad" title="The search failed" action={<button className="btn small" onClick={onRetry}>Try again</button>}>{run.error_message}</Notice>;
  }
  const left = [
    run.duplicates_skipped && `${run.duplicates_skipped} already known`,
    run.outside_radius && `${run.outside_radius} too far away`,
    run.closed_skipped && `${run.closed_skipped} closed for good`,
  ].filter(Boolean);
  return (
    <p className="muted" role="status">
      “{run.query}” {run.location && `near ${run.location}`}: {plural(run.total_candidates, 'new business', 'new businesses')}.
      {left.length > 0 && ` Left out: ${left.join(', ')}.`}
      {run.more_available && ' Google has more results. Raise the number of results, or search a smaller area.'}
    </p>
  );
}
