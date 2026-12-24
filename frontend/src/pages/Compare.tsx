import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ChartColumn, Download } from 'lucide-react';
import { getAnalytics, type Analytics, type Comparison } from '../api';
import { useProject } from '../components/AppLayout';
import { ActivityChart, Legend, ShareBars, TopicMatrix } from '../components/charts';
import { EvidenceDialog } from '../components/Evidence';
import { Empty, Loaded, Notice, Page, Segmented } from '../components/ui';
import { downloadCsv, plural, timeAgo } from '../lib/format';
import { useLoad } from '../lib/useLoad';

type Subject = 'topic' | 'keyword' | 'content_type' | 'offer' | 'cta';
type Item = Comparison & { label: string };

const SUBJECTS: Record<Subject, { label: string; about: string; items: (a: Analytics) => Item[] }> = {
  topic: { label: 'Topics', about: 'Topics competitors post about more than you.', items: a => a.detailed_topic_gaps.map(g => ({ ...g, label: g.topic })) },
  keyword: { label: 'Keywords', about: 'Words competitors use more than you.', items: a => a.detailed_keyword_gaps.map(g => ({ ...g, label: g.keyword })) },
  content_type: { label: 'Kinds of post', about: 'Kinds of post competitors use more than you.', items: a => a.detailed_content_type_gaps.map(g => ({ ...g, label: g.content_type })) },
  offer: { label: 'Offers', about: 'Offers mentioned in posts, yours included.', items: a => a.offers },
  cta: { label: 'Calls to action', about: 'What posts ask readers to do, yours included.', items: a => a.calls_to_action },
};
const PERIODS = [{ value: '30', label: '30 days' }, { value: '90', label: '90 days' }, { value: '365', label: '1 year' }, { value: 'all', label: 'All' }];

export default function Compare() {
  const { projectId, summary } = useProject();
  const [params, setParams] = useSearchParams();
  const period = PERIODS.some(p => p.value === params.get('days')) ? params.get('days')! : '90';
  const subject = (params.get('by') && params.get('by')! in SUBJECTS ? params.get('by') : 'topic') as Subject;
  const analytics = useLoad(() => getAnalytics(projectId, period === 'all' ? undefined : +period), `${projectId}${period}`);
  const [evidence, setEvidence] = useState<{ title: string; ids: string[] } | null>(null);
  const [all, setAll] = useState(false);
  const change = (name: string, value: string) => { setAll(false); setParams(old => { old.set(name, value); return old; }, { replace: true }); };

  const save = (a: Analytics) => downloadCsv(`comparison-${period === 'all' ? 'all' : `${period}-days`}.csv`, [
    ['Subject', 'Name', 'Competitors using it', 'Competitors compared', 'Competitor share %', 'Your share %', 'Difference in points', 'Competitor posts', 'Your posts', 'Evidence'],
    ...Object.values(SUBJECTS).flatMap(s => s.items(a).map(i => [
      s.label, i.label, i.competitor_count, i.competitors_compared, ...(i.share_reliable ? [i.competitor_share, i.own_share, i.gap_score] : [null, null, null]), i.competitor_frequency, i.project_frequency, i.confidence,
    ])),
  ]);

  if (!summary.post_count) {
    return <Page title="Compare"><Empty icon={ChartColumn} title="Nothing to compare yet" action={<Link className="btn primary" to="../scraping">Go to collection</Link>}>Collect posts first. Comparisons are made from what businesses really published.</Empty></Page>;
  }

  return (
    <Page title="Compare" about="What each business posts about, compared so that one that posts a lot does not hide the others." actions={<>
      <Segmented label="Period" options={PERIODS} value={period} onChange={v => change('days', v)} />
      <button className="btn" disabled={!analytics.data} onClick={() => save(analytics.data!)}><Download size={15} aria-hidden />CSV</button>
    </>}>
      <Loaded from={analytics} rows={6}>{a => {
        const { label, about, items } = SUBJECTS[subject];
        const list = items(a);
        return <>
          <p className="muted">
            {plural(a.coverage.posts_analyzed, 'analysed post')} from {plural(a.coverage.competitors_with_posts, 'competitor')} and you ({a.coverage.own_posts_analyzed} of them yours). Last collected {timeAgo(a.coverage.last_collected_at)}.
          </p>
          {a.coverage.warnings.length > 0 && <Notice tone="warn"><ul>{a.coverage.warnings.map(w => <li key={w}>{w}</li>)}</ul></Notice>}

          <section className="panel">
            <header><div><h2>{label}</h2><p>{about}</p></div>{list[0]?.share_reliable && <Legend />}</header>
            <Segmented label="Compare by" value={subject} onChange={v => change('by', v)} options={Object.entries(SUBJECTS).map(([value, s]) => ({ value: value as Subject, label: s.label }))} />
            {list.length ? <>
              <ShareBars
                items={all ? list : list.slice(0, 8)}
                onEvidence={(title, ids) => setEvidence({ title, ids })}
                action={['topic', 'keyword', 'content_type'].includes(subject)
                  ? name => <Link className="btn small" to={`../generate?${new URLSearchParams({ context_type: subject, context_value: name })}`}>Write about this</Link>
                  : undefined}
              />
              {list.length > 8 && !all && <button className="btn small" style={{ justifySelf: 'start' }} onClick={() => setAll(true)}>Show all {list.length}</button>}
            </> : <p className="muted">{a.coverage.posts_analyzed ? 'No differences found in this period.' : 'No analysed posts in this period. Choose a longer one.'}</p>}
          </section>

          {a.matrix.topics.length > 0 && (
            <section className="panel">
              <header><div><h2>Side by side</h2><p>{a.matrix.share_reliable ? "How much of each business's posts is about the most common topics." : 'How many analysed posts of each business are about the most common topics.'}</p></div></header>
              <TopicMatrix matrix={a.matrix} />
            </section>
          )}
          <section className="panel">
            <header><div><h2>Posting rhythm</h2><p>Every business on the same scale.</p></div><Legend average={false} /></header>
            <ActivityChart analytics={a} />
          </section>
        </>;
      }}</Loaded>
      {evidence && <EvidenceDialog projectId={projectId} {...evidence} onClose={() => setEvidence(null)} />}
    </Page>
  );
}
