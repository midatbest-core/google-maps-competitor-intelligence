import type { ReactNode } from 'react';
import type { Analytics, Comparison } from '../api';
import { formatDate, plural } from '../lib/format';

export const Legend = ({ average = true }) => (
  <div className="legend"><span><i className="rival" />{average ? 'Competitors, on average' : 'Competitors'}</span><span><i className="own" />Your business</span></div>
);

const CONFIDENCE = { strong: 'Strong evidence', moderate: 'Some evidence', weak: 'Weak evidence' };

/** Share of posts per subject: competitors against the own business. */
export function ShareBars({ items, onEvidence, action }: {
  items: (Comparison & { label: string })[];
  onEvidence: (title: string, ids: string[]) => void;
  action?: (label: string) => ReactNode;
}) {
  return (
    <ul className="shares">
      {items.map(item => (
        <li key={item.label}>
          <div className="share-text">
            <strong>{item.label}</strong>
            <span title={item.competitor_names.join(', ')}>
              {item.competitor_count} of {plural(item.competitors_compared, 'competitor')} · {CONFIDENCE[item.confidence]}
            </span>
          </div>
          {item.share_reliable ? <div className="share-bars" title={`Competitors: ${plural(item.competitor_frequency, 'post')}. You: ${plural(item.project_frequency, 'post')}.`}>
            <div><i className="rival" style={{ width: `${item.competitor_share}%` }} /><b>{Math.round(item.competitor_share)}%</b></div>
            <div>
              {item.own_share === null
                ? <em>None of your posts are analysed</em>
                : <><i className="own" style={{ width: `${item.own_share}%` }} /><b>{Math.round(item.own_share)}%</b></>}
            </div>
          </div> : <p className="share-counts">{plural(item.competitor_frequency, 'competitor post')}, {item.own_share === null ? 'none of yours analysed' : `${item.project_frequency} of yours`}</p>}
          <div className="row no-print">
            <button className="btn small" onClick={() => onEvidence(item.label, item.evidence_post_ids)}>See posts</button>
            {action?.(item.label)}
          </div>
        </li>
      ))}
    </ul>
  );
}

/** One small chart per business on a shared scale, so rhythms can be compared. */
export function ActivityChart({ analytics }: { analytics: Analytics }) {
  const { periods, unit, too_vague } = analytics.timeline;
  const businesses = analytics.publishing_patterns.posts_per_competitor;
  const top = Math.max(1, ...periods.flatMap(p => Object.values(p.counts)));
  if (!periods.length) return <p className="muted">No posts with a known date in this period.</p>;
  return (
    <>
      <div className="scroll-x">
        <table className="activity">
          <thead><tr><th>Business</th><th>Posts per {unit} (tallest bar: {top})</th><th className="num">Per week</th><th className="num">Last post</th></tr></thead>
          <tbody>
            {businesses.map(b => (
              <tr key={b.business_id}>
                <th scope="row">{b.business_name}{b.is_own && <span className="tag">You</span>}{b.partial && <small>{b.count ? 'Only some posts seen' : 'Could not be checked'}</small>}</th>
                <td>
                  <div className="columns" style={{ maxWidth: periods.length * 28 }} role="img" aria-label={`${plural(b.count, 'post')} in this period`}>
                    {periods.map(p => {
                      const n = p.counts[b.business_id] ?? 0;
                      const when = unit === 'week' ? `Week of ${formatDate(p.start)}` : formatDate(p.start, 'month').replace('about ', '');
                      return (
                        <span key={p.start} data-tip={`${when}: ${plural(n, 'post')}`}>
                          <i className={b.is_own ? 'own' : 'rival'} style={{ height: `${(n / top) * 100}%` }} />
                        </span>
                      );
                    })}
                  </div>
                </td>
                <td className="num">{b.posts_per_week ?? '–'}</td>
                <td className="num">{b.days_since_last_post === null ? '–' : b.days_since_last_post === 0 ? 'today' : `${b.days_since_last_post} d ago`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {too_vague > 0 && <p className="muted">{plural(too_vague, 'post')} left out, because Google shows only a rough date.</p>}
    </>
  );
}

/** Topic shares of every business side by side. Darker means a larger share; the number is always written. */
export function TopicMatrix({ matrix }: { matrix: Analytics['matrix'] }) {
  return (
    <div className="scroll-x">
      <table className="matrix">
        <thead><tr><th>Business</th>{matrix.topics.map(t => <th key={t}>{t}</th>)}<th className="num">Posts</th></tr></thead>
        <tbody>
          {matrix.rows.map(row => (
            <tr key={row.business_id}>
              <th scope="row">{row.business_name}{row.is_own && <span className="tag">You</span>}</th>
              {row.shares.map((share, i) => !matrix.share_reliable ? (
                <td key={matrix.topics[i]}>{share === null ? '–' : `${row.counts[i]} of ${row.analyzed}`}</td>
              ) : (
                <td key={matrix.topics[i]} style={share ? { background: `color-mix(in oklab, var(--heat) ${12 + share * 0.6}%, transparent)` } : undefined}>
                  {share === null ? '–' : `${Math.round(share)}%`}
                </td>
              ))}
              <td className="num">{row.analyzed}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
