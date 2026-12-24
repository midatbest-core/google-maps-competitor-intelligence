import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { FileText, SearchX } from 'lucide-react';
import { analyzeRemainingPosts, getAnalytics, getProjectCompetitors, getProjectPosts, getSimilarPosts, type Analytics, type Post } from '../api';
import { useProject } from '../components/AppLayout';
import { Quote } from '../components/Evidence';
import { Dialog, Empty, Field, Loaded, Notice, Page } from '../components/ui';
import { useToast } from '../context/ToastContext';
import { formatDate, plural, safeUrl } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';

export function Pager({ page, pages, onChange }: { page: number; pages: number; onChange: (page: number) => void }) {
  if (pages <= 1) return null;
  return (
    <nav className="row" aria-label="Pages">
      <button className="btn small" disabled={page <= 1} onClick={() => onChange(page - 1)}>Newer</button>
      <span className="muted">Page {page} of {pages}</span>
      <button className="btn small" disabled={page >= pages} onClick={() => onChange(page + 1)}>Older</button>
    </nav>
  );
}

/** An image without words has nothing to analyse, so it is not waiting for anything. */
const toAnalyse = (c: Analytics['coverage']) => c.posts - c.posts_analyzed - c.posts_image_only;

export default function Posts() {
  const { projectId, summary } = useProject();
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState(params.get('search') ?? '');
  const [open, setOpen] = useState<Post | null>(null);
  const [queued, setQueued] = useState(false);
  const { showToast } = useToast();

  const value = (name: string) => params.get(name) || undefined;
  const set = (changes: Record<string, string>) => setParams(old => {
    const next = new URLSearchParams(old);
    if (!('page' in changes)) next.delete('page');
    for (const [k, v] of Object.entries(changes)) if (v) next.set(k, v); else next.delete(k);
    return next;
  }, { replace: true });

  // The address holds the filters, so a view can be shared and survives a reload.
  useEffect(() => {
    if (text === (params.get('search') ?? '')) return;
    const timer = window.setTimeout(() => set({ search: text }), 300);
    return () => window.clearTimeout(timer);
  });

  const page = Math.max(1, Number(params.get('page')) || 1);
  const posts = useLoad(
    () => getProjectPosts(projectId, { page, page_size: 20, search: value('search'), competitor_id: value('business'), topic: value('topic') }),
    `${projectId}?${params}`,
  );
  const businesses = useLoad(() => getProjectCompetitors(projectId), projectId);
  const analytics = useLoad(() => getAnalytics(projectId), projectId, data => (queued && toAnalyse(data.coverage) > 0 ? 5000 : null));
  const coverage = analytics.data?.coverage;
  const waiting = coverage ? toAnalyse(coverage) : 0;

  const analyse = async () => {
    try {
      const { data } = await analyzeRemainingPosts(projectId);
      showToast(data.queued ? `${plural(data.queued, 'post')} will be analysed` : 'These posts have no text to analyse', 'info');
      setQueued(data.queued > 0);
      await analytics.reload();
    } catch (err) {
      showToast(errorText(err), 'error');
    }
  };

  if (!summary.post_count) {
    return <Page title="Posts"><Empty icon={FileText} title="No posts yet" action={<Link className="btn primary" to="../scraping">Go to collection</Link>}>Collect the updates of your competitors to read them here.</Empty></Page>;
  }

  const filtered = !!(value('search') || value('business') || value('topic'));
  return (
    <Page title="Posts" about="Every collected update, with what it is about.">
      {waiting > 0 && (
        <Notice title={`${plural(waiting, 'post')} not analysed yet`} action={<button className="btn small" disabled={queued} onClick={analyse}>{queued ? 'Analysing…' : 'Analyse now'}</button>}>
          Comparisons leave them out. New posts are analysed by themselves within a few minutes.
        </Notice>
      )}
      <div className="form-grid">
        <Field label="Search"><input type="search" value={text} onChange={e => setText(e.target.value)} placeholder="Words in the post" /></Field>
        <Field label="Business">
          <select value={value('business') ?? ''} onChange={e => set({ business: e.target.value })}>
            <option value="">All businesses</option>
            {businesses.data?.map(c => <option key={c.business_id} value={c.business_id}>{c.business?.business_name}</option>)}
          </select>
        </Field>
        <Field label="Topic">
          <select value={value('topic') ?? ''} onChange={e => set({ topic: e.target.value })}>
            <option value="">All topics</option>
            {analytics.data?.topics.map(t => <option key={t.topic} value={t.topic}>{t.topic} ({t.count})</option>)}
          </select>
        </Field>
      </div>
      <Loaded from={posts} rows={6}>{list => list.items.length === 0 ? (
        <Empty icon={SearchX} title="No post matches" action={filtered && <button className="btn" onClick={() => { setText(''); setParams({}, { replace: true }); }}>Clear filters</button>} />
      ) : <>
        <div>
          <p className="muted">{plural(list.total, 'post')}</p>
          {list.items.map(post => {
            const image = safeUrl(post.media[0]?.media_url);
            return (
              <article className="post" key={post.id}>
                <div className="row"><h2>{post.business.business_name}</h2><span className="muted">{formatDate(post.published_date, post.published_precision)}</span></div>
                <p className="prose">{post.text_content || 'Image only, without text.'}</p>
                <div className="row">
                  {post.analysis?.topic && <span className="tag">{post.analysis.topic}</span>}
                  {post.analysis?.offer_or_promotion && !/^(none|no offer|n\/a)$/i.test(post.analysis.offer_or_promotion) && <span className="tag">Offer: {post.analysis.offer_or_promotion}</span>}
                  <button className="btn small" onClick={() => setOpen(post)}>Details</button>
                </div>
                {image && <img src={image} alt="" loading="lazy" referrerPolicy="no-referrer" width={104} height={104} onError={e => { e.currentTarget.hidden = true; }} />}
              </article>
            );
          })}
        </div>
        <Pager page={list.page} pages={list.pages} onChange={n => { set({ page: String(n) }); window.scrollTo(0, 0); }} />
      </>}</Loaded>
      {open && <PostDialog key={open.id} projectId={projectId} post={open} onClose={() => setOpen(null)} />}
    </Page>
  );
}

function PostDialog({ projectId, post, onClose }: { projectId: string; post: Post; onClose: () => void }) {
  const similar = useLoad(() => getSimilarPosts(projectId, post.id), post.id);
  const a = post.analysis;
  const facts = [
    ['Topic', a?.topic], ['Kind of post', a?.content_type], ['Asks readers to', a?.cta_type], ['Offer', a?.offer_or_promotion], ['Keywords', a?.keywords.join(', ')],
  ].filter(([, v]) => v && !/^(none|unknown|n\/a)$/i.test(v));
  return (
    <Dialog title={post.business.business_name} onClose={onClose}
      footer={<Link className="btn primary" to={`../generate?context_type=competitor_post&context_value=${post.id}`}>Write our own take</Link>}>
      <div className="stack" style={{ gap: 20 }}>
        <Quote business={post.business.business_name} text={post.text_content} date={formatDate(post.published_date, post.published_precision)} url={post.source_url} />
        {facts.length > 0 ? (
          <table><tbody>{facts.map(([k, v]) => <tr key={k}><th scope="row">{k}</th><td>{v}</td></tr>)}</tbody></table>
        ) : <p className="muted">{post.text_content ? 'This post has not been analysed yet.' : 'This post is image only, so its topic is unknown.'}</p>}
        <section className="stack">
          <h3>Similar posts</h3>
          <Loaded from={similar} rows={2}>{s => s.items.length ? <>
            {s.items.map(p => <Quote key={p.id} business={p.business_name} text={p.text_content} date={formatDate(p.published_date)} url={p.source_url} />)}
          </> : <p className="muted">{s.available ? 'There are no other posts to compare with.' : 'Not available for this post, because it was not prepared for similarity search.'}</p>}</Loaded>
        </section>
      </div>
    </Dialog>
  );
}
