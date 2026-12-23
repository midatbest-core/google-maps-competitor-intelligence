import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Pencil, Trash2 } from 'lucide-react';
import { ACTIVE_RUN, deleteProject, getAnalytics, getChanges, updateProject, type ProjectSummary } from '../api';
import { useProject } from '../components/AppLayout';
import { ActivityChart, Legend, ShareBars } from '../components/charts';
import { EvidenceDialog } from '../components/Evidence';
import { Confirm, Dialog, Field, Loaded, Notice, Page } from '../components/ui';
import { useToast } from '../context/ToastContext';
import { plural, timeAgo } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';

/** The one thing worth doing now. */
function nextStep(s: ProjectSummary, ownPosts: number) {
  if (!s.competitor_count) return { title: 'Find your competitors', text: 'Search Google Maps around your location and pick the businesses that matter.', to: 'competitors/find', label: 'Find competitors' };
  if (ACTIVE_RUN.includes(s.latest_scrape_status ?? '')) return { title: 'Collection is running', text: 'Posts appear here as they are collected. You can leave this page.', to: 'scraping', label: 'See progress' };
  if (s.latest_scrape_status === 'PAUSED_MANUAL_INTERVENTION') return { title: 'Collection is paused', text: 'Google stopped answering. What was collected so far is kept.', to: 'scraping', label: 'See what happened' };
  if (!s.project.own_business_id) return { title: 'Tell us which business is yours', text: 'Without it, competitors can only be compared with each other.', to: 'competitors', label: 'Choose your business' };
  if (!s.post_count) return { title: 'Collect posts', text: 'Read the public Google Maps updates of your competitors.', to: 'scraping', label: 'Go to collection' };
  if (!ownPosts) return { title: 'Your own posts are missing', text: 'Your business has no collected posts, so every topic looks like a gap.', to: 'scraping', label: 'Go to collection' };
  if (!s.intelligence_count) return { title: 'Create your first report', text: 'Recommendations that point to the posts and reviews behind them.', to: 'intelligence', label: 'Go to reports' };
  return null;
}

export default function Overview() {
  const { projectId, summary, reload } = useProject();
  const { project } = summary;
  const key = `${projectId}${summary.latest_scrape_status}${summary.post_count}`;
  const analytics = useLoad(() => getAnalytics(projectId, 90), key);
  const changes = useLoad(() => getChanges(projectId, 30), key);
  const [dialog, setDialog] = useState<'edit' | 'delete' | null>(null);
  const [evidence, setEvidence] = useState<{ title: string; ids: string[] } | null>(null);
  const { showToast } = useToast();
  const navigate = useNavigate();

  const own = analytics.data?.publishing_patterns.posts_per_competitor.find(b => b.is_own);
  const step = analytics.data || !summary.post_count ? nextStep(summary, own?.count ?? 0) : null;

  const remove = async () => {
    try {
      await deleteProject(projectId);
      showToast('Project deleted', 'success');
      navigate('/dashboard');
    } catch (err) {
      showToast(errorText(err), 'error');
      setDialog(null);
    }
  };

  return (
    <Page title={project.name} about={project.description} actions={<>
      <button className="btn" onClick={() => setDialog('edit')}><Pencil size={15} aria-hidden />Edit</button>
      <button className="btn icon" onClick={() => setDialog('delete')} aria-label="Delete project" title="Delete project"><Trash2 size={16} /></button>
    </>}>
      {step && (
        <div className="next">
          <div><h2>{step.title}</h2><p>{step.text}</p></div>
          <Link className="btn primary" to={`/projects/${projectId}/${step.to}`}>{step.label}</Link>
        </div>
      )}

      <dl className="facts">
        <div><dt>Businesses followed</dt><dd>{summary.competitor_count}</dd></div>
        <div><dt>Posts collected</dt><dd>{summary.post_count.toLocaleString()}</dd></div>
        <div><dt>Reviews collected</dt><dd>{summary.review_count.toLocaleString()}</dd></div>
        <div><dt>Last collection</dt><dd>{summary.latest_scrape_at ? timeAgo(summary.latest_scrape_at) : 'Never'}</dd></div>
      </dl>

      {summary.post_count > 0 && <Loaded from={analytics} rows={5}>{data => <>
        <section className="panel">
          <header><div><h2>Who posts how often</h2><p>The last 90 days.</p></div><Legend average={false} /></header>
          <ActivityChart analytics={data} />
        </section>

        <div className="two">
          <section className="panel">
            <header><div><h2>Changes at competitors</h2><p>The last 30 days against the 30 days before.</p></div></header>
            <Loaded from={changes} rows={3}>{c => c.topics.length ? (
              <table>
                <thead><tr><th>Topic</th><th className="num">Before</th><th className="num">Now</th><th className="num">Posts</th></tr></thead>
                <tbody>
                  {c.topics.slice(0, 5).map(t => (
                    <tr key={t.topic}>
                      <th scope="row">{t.topic}</th>
                      <td className="num">{Math.round(t.before_share)}%</td>
                      <td className="num">{Math.round(t.after_share)}%</td>
                      <td className="num"><button className="btn small" onClick={() => setEvidence({ title: t.topic, ids: t.evidence_post_ids })}>See posts</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="muted">
                {c.enough_data
                  ? 'No topic changed noticeably.'
                  : `Not enough posts to tell. A change needs at least five analysed posts in each period, and there are ${c.posts_before} before and ${c.posts_after} now.`}
              </p>
            )}</Loaded>
          </section>

          <section className="panel">
            <header><div><h2>Biggest differences to you</h2><p>What competitors post about more than you.</p></div></header>
            {data.detailed_topic_gaps.length
              ? <ShareBars items={data.detailed_topic_gaps.slice(0, 3).map(g => ({ ...g, label: g.topic }))} onEvidence={(title, ids) => setEvidence({ title, ids })} />
              : <p className="muted">{data.coverage.posts_analyzed ? 'Competitors post about nothing more than you do.' : 'No analysed posts in this period yet.'}</p>}
            <Link to={`/projects/${projectId}/strategy`}>See the whole comparison</Link>
          </section>
        </div>

        {data.coverage.warnings.length > 0 && (
          <Notice tone="warn" title={`Keep in mind (${plural(data.coverage.posts, 'post')} in this period)`}>
            <ul>{data.coverage.warnings.map(w => <li key={w}>{w}</li>)}</ul>
          </Notice>
        )}
      </>}</Loaded>}

      {dialog === 'edit' && <EditProject projectId={projectId} name={project.name} description={project.description ?? ''} onClose={() => setDialog(null)} onSaved={reload} />}
      {dialog === 'delete' && (
        <Confirm title="Delete this project?" action="Delete project" onConfirm={remove} onClose={() => setDialog(null)}>
          Its searches, collections, reports and drafts are deleted for good. Businesses and posts that other projects use are kept.
        </Confirm>
      )}
      {evidence && <EvidenceDialog projectId={projectId} {...evidence} onClose={() => setEvidence(null)} />}
    </Page>
  );
}

function EditProject({ projectId, onClose, onSaved, ...initial }: { projectId: string; name: string; description: string; onClose: () => void; onSaved: () => Promise<void> }) {
  const [name, setName] = useState(initial.name);
  const [description, setDescription] = useState(initial.description);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await updateProject(projectId, { name: name.trim(), description: description.trim() || null });
      await onSaved();
      onClose();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };
  return (
    <Dialog title="Edit project" onClose={onClose} footer={<button className="btn primary" form="edit-project" disabled={busy || !name.trim()}>{busy ? 'Saving…' : 'Save'}</button>}>
      <form id="edit-project" className="stack" onSubmit={save}>
        {error && <Notice tone="bad">{error}</Notice>}
        <Field label="Name"><input value={name} onChange={e => setName(e.target.value)} maxLength={255} required /></Field>
        <Field label="About your business" hint="Used when drafting content. Only write what is true.">
          <textarea value={description} onChange={e => setDescription(e.target.value)} maxLength={1000} />
        </Field>
      </form>
    </Dialog>
  );
}
