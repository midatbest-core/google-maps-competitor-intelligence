import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Printer, ScrollText } from 'lucide-react';
import { createReport, getReports, type Evidence, type Report } from '../api';
import { useProject } from '../components/AppLayout';
import { Quote } from '../components/Evidence';
import { Empty, Loaded, Notice, Page } from '../components/ui';
import { formatDate, plural, timeAgo } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';

export default function Reports() {
  const { projectId, summary, reload } = useProject();
  const reports = useLoad(() => getReports(projectId), projectId);
  const [chosen, setChosen] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const create = async () => {
    setBusy(true);
    setError('');
    try {
      await createReport(projectId);
      setChosen('');
    } catch (err) {
      setError(errorText(err));
    }
    await Promise.all([reports.reload(), reload()]);
    setBusy(false);
  };

  const done = reports.data?.filter(r => r.status === 'COMPLETED') ?? [];
  const report = done.find(r => r.id === chosen) ?? done[0];
  const hasData = summary.post_count + summary.review_count > 0;
  const button = <button className="btn primary" disabled={busy || !hasData} onClick={create}>{busy ? 'Writing the report…' : 'Create a report'}</button>;

  return (
    <Page title="Reports" about="Written by AI from your collected data. Every statement points to a post or review, and statements that do not are removed." actions={<>
      {done.length > 1 && (
        <select aria-label="Report" style={{ width: 'auto' }} value={report?.id} onChange={e => setChosen(e.target.value)}>
          {done.map(r => <option key={r.id} value={r.id}>{formatDate(r.created_at)}, {new Date(r.created_at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}</option>)}
        </select>
      )}
      {report && <button className="btn" onClick={() => window.print()}><Printer size={15} aria-hidden />Print or save as PDF</button>}
      {button}
    </>}>
      {busy && <Notice>This takes up to a minute. Please keep this page open.</Notice>}
      {error && <Notice tone="bad" title="The report could not be written">{error}</Notice>}
      <Loaded from={reports} rows={6}>{() => report ? <ReportView report={report} /> : (
        <Empty icon={ScrollText} title="No report yet">
          {hasData ? 'A report sums up what competitors do, where they disappoint customers, and what you could do about it.' : 'Collect posts first. A report is only written from real data.'}
        </Empty>
      )}</Loaded>
    </Page>
  );
}

function Sources({ items }: { items?: Evidence[] }) {
  if (!items?.length) return <p className="muted">This older report did not record its sources.</p>;
  return (
    <details>
      <summary>{plural(items.length, 'source')}</summary>
      <div className="stack">
        {items.map((e, i) => (
          <Quote key={e.source_id ?? i} business={e.business_name ?? 'Unknown'} text={e.quote_or_summary} date={formatDate(e.date)} url={e.url}
            extra={e.source_type === 'review' ? `Review${e.rating ? `, ${e.rating} of 5 stars` : ''}` : 'Post'} />
        ))}
      </div>
    </details>
  );
}

function Section({ title, about, children, empty }: { title: string; about?: string; children: ReactNode[] | undefined; empty: string }) {
  return (
    <section>
      <div><h2>{title}</h2>{about && <p className="muted">{about}</p>}</div>
      {children?.length ? <div className="stack">{children}</div> : <p className="muted">{empty}</p>}
    </section>
  );
}

const Bullets = ({ title, items }: { title: string; items: string[] }) => items.length > 0 && (
  <div><h3>{title}</h3><ul className="bullets">{items.map(i => <li key={i}>{i}</li>)}</ul></div>
);

const PRIORITY = { HIGH: 'High priority', MEDIUM: 'Medium priority', LOW: 'Low priority' };

function ReportView({ report: r }: { report: Report }) {
  return (
    <article className="report">
      <p className="muted">
        Written {timeAgo(r.created_at)} from {plural(r.posts_analyzed, 'post')} and {plural(r.reviews_analyzed, 'review')} of {plural(r.competitors_analyzed, 'competitor')} and you.
      </p>
      {!!r.coverage?.warnings.length && <Notice tone="warn" title="What this report could not know"><ul>{r.coverage.warnings.map(w => <li key={w}>{w}</li>)}</ul></Notice>}

      <Section title="What you could do" empty="No recommendation had enough support in the data.">
        {r.actionable_recommendations?.map(a => (
          <div className="panel" key={a.title}>
            <header><h3>{a.title}</h3><span className="tag">{PRIORITY[a.priority] ?? a.priority}</span></header>
            <p>{a.description}</p>
            <p className="muted">{a.rationale}</p>
            <Sources items={a.supporting_evidence} />
          </div>
        ))}
      </Section>

      <Section title="Promises that customers contradict" about="Needs both a post and a review of the same competitor." empty="None found. This needs customer reviews of competitors.">
        {r.strategic_disconnects?.map((d, i) => (
          <div className="panel" key={i}>
            <h3>{d.competitor_name}</h3>
            <dl>
              <div><dt>They promise</dt><dd>{d.advertised_promise}</dd></div>
              <div><dt>Customers say</dt><dd>{d.customer_reality}</dd></div>
              <div><dt>What you could do</dt><dd>{d.recommended_action}</dd></div>
            </dl>
            <Sources items={d.supporting_evidence} />
          </div>
        ))}
      </Section>

      <Section title="Openings in the market" empty="None had enough support in the data.">
        {r.business_opportunities?.map((o, i) => (
          <div className="panel" key={i}><p>{typeof o === 'string' ? o : o.opportunity}</p><Sources items={typeof o === 'string' ? undefined : o.supporting_evidence} /></div>
        ))}
      </Section>

      <Section title="Competitors" empty="No statement about a competitor had enough support in the data.">
        {r.competitor_insights?.map(c => (
          <div className="panel" key={c.competitor_name}>
            <header><div><h3>{c.competitor_name}</h3><p>{c.positioning}</p></div></header>
            <div className="two">
              <Bullets title="Strengths" items={c.strengths} />
              <Bullets title="Weaknesses" items={c.weaknesses} />
              <Bullets title="How they market themselves" items={c.marketing_patterns} />
              <Bullets title="Complaints in reviews" items={c.recurring_complaints} />
            </div>
            {c.customer_sentiment && <p className="muted">{c.customer_sentiment}</p>}
            <Sources items={c.supporting_evidence} />
          </div>
        ))}
      </Section>

      <Section title="Ideas for your posts" empty="No idea had enough support in the data.">
        {r.content_ideas?.map(idea => (
          <div className="panel" key={idea.title}>
            <header><div><h3>{idea.title}</h3><p>{idea.angle}</p></div>
              <Link className="btn small no-print" to={`../generate?${new URLSearchParams({ topic: idea.title.slice(0, 255) })}`}>Write this post</Link></header>
            <p>{idea.evidence_backed_reason}</p>
            <Sources items={idea.supporting_evidence} />
          </div>
        ))}
      </Section>
    </article>
  );
}
