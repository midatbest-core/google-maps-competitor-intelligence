import { useState } from 'react';
import { Link } from 'react-router-dom';
import { analyzeOwnReviews, getProjectReviews, getReviewAnalysis, type ReviewAnalysis } from '../api';
import { useProject } from '../components/AppLayout';
import { Loaded, Notice, Page } from '../components/ui';
import { formatDate, plural, timeAgo } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';
import { Pager } from './Posts';

export default function Reviews() {
  const { projectId, summary } = useProject();
  const analysis = useLoad(() => getReviewAnalysis(projectId), projectId);
  const [page, setPage] = useState(1);
  const reviews = useLoad(() => getProjectReviews(projectId, { page, page_size: 20 }), `${projectId}${page}`);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const analyse = async () => {
    setBusy(true);
    setError('');
    try {
      await analyzeOwnReviews(projectId);
      await analysis.reload();
    } catch (err) {
      setError(errorText(err));
    }
    setBusy(false);
  };

  return (
    <Page title="Reviews" about="What customers say. Google shares at most five reviews per business, so read this as examples, not as a full picture.">
      <section className="panel">
        <header>
          <div><h2>Your business</h2><p>Themes in the reviews Google shares, each with the number of reviews behind it.</p></div>
          {summary.project.own_business_id && <button className="btn" disabled={busy} onClick={analyse}>{busy ? 'Reading reviews…' : analysis.data ? 'Read again' : 'Read my reviews'}</button>}
        </header>
        {error && <Notice tone="bad">{error}</Notice>}
        {!summary.project.own_business_id
          ? <Notice tone="warn" title="Your own business is not marked" action={<Link className="btn small" to="../competitors">Choose it</Link>} />
          // "No analysis yet" is an answer too, so it is wrapped to tell it from "still loading".
          : <Loaded from={{ ...analysis, data: analysis.loading && !analysis.data ? null : analysis.error ? null : { value: analysis.data } }} rows={3}>
              {({ value }) => value ? <Analysis a={value} /> : <p className="muted">Not read yet. This asks Google for the reviews and has them sorted by AI.</p>}
            </Loaded>}
      </section>

      <section className="panel">
        <header><div><h2>Collected reviews</h2><p>Reviews of the businesses you follow.</p></div></header>
        <Loaded from={reviews} rows={3}>{list => list.items.length ? <>
          <div className="stack">
            {list.items.map(r => (
              <blockquote key={r.id}>
                <p>{r.text || 'A rating without words.'}</p>
                <footer><span><strong>{r.business_name}</strong> · {r.rating ? `${r.rating} of 5 stars` : 'No rating'} · {r.author_name ?? 'Anonymous'} · {r.published_at ? formatDate(r.published_at) : r.relative_time_description ?? 'Date unknown'}</span></footer>
              </blockquote>
            ))}
          </div>
          <Pager page={list.page} pages={list.pages} onChange={setPage} />
        </> : <p className="muted">None. Collecting reviews of competitors is off by default, because Google charges for it and limits how reviews may be stored. The administrator can switch it on.</p>}</Loaded>
      </section>
    </Page>
  );
}

function Analysis({ a }: { a: ReviewAnalysis }) {
  const themes = (title: string, items?: string[] | null) => (
    <div className="stack" style={{ gap: 6 }}>
      <h3>{title}</h3>
      {items?.length ? (
        <ul className="bullets">{items.map(t => {
          const n = a.evidence?.themes[t]?.length;
          return <li key={t}>{t}{n && <span className="muted"> ({plural(n, 'review')})</span>}</li>;
        })}</ul>
      ) : <p className="muted">Nothing found.</p>}
    </div>
  );
  const share = (n?: number | null) => (n == null ? '–' : `${Math.round(n)}%`);
  return <>
    <dl className="facts">
      <div><dt>Google rating</dt><dd>{a.average_rating?.toFixed(1) ?? '–'}</dd></div>
      <div><dt>Reviews read</dt><dd>{a.reviews_analyzed_count}{a.evidence?.total_on_google ? ` of ${a.evidence.total_on_google.toLocaleString()}` : ''}</dd></div>
      <div><dt>Positive, 4 to 5 stars</dt><dd>{share(a.positive_percentage)}</dd></div>
      <div><dt>Negative, 1 to 2 stars</dt><dd>{share(a.negative_percentage)}</dd></div>
    </dl>
    <div className="two">
      {themes('Praised', a.praise_themes)}
      {themes('Criticised', a.complaint_themes)}
      {themes('What customers want', a.customer_needs)}
      {themes('Suggestions by AI', a.recommended_actions)}
    </div>
    <p className="muted">Read {timeAgo(a.analyzed_at)}.</p>
  </>;
}
