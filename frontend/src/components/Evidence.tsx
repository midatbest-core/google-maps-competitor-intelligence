import { ExternalLink } from 'lucide-react';
import { getProjectPost, type Post } from '../api';
import { formatDate, safeUrl } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Dialog, Loaded } from './ui';

export function Quote({ business, text, date, url, extra }: { business: string; text?: string | null; date: string; url?: string | null; extra?: string }) {
  return (
    <blockquote>
      <p>{text || 'This post has no text.'}</p>
      <footer>
        <span><strong>{business}</strong> · {date}{extra && ` · ${extra}`}</span>
        {safeUrl(url) && <a href={safeUrl(url)} target="_blank" rel="noreferrer">Open on Google <ExternalLink size={12} aria-hidden /></a>}
      </footer>
    </blockquote>
  );
}

/** The collected posts behind a statement. */
export function EvidenceDialog({ projectId, title, ids, onClose }: { projectId: string; title: string; ids: string[]; onClose: () => void }) {
  const posts = useLoad<Post[]>(
    async () => ({ data: (await Promise.all(ids.map(id => getProjectPost(projectId, id)))).map(answer => answer.data) }),
    ids.join(),
  );
  return (
    <Dialog title={title} onClose={onClose}>
      <Loaded from={posts}>{items => (
        <div className="stack">
          {items.map(p => (
            <Quote key={p.id} business={p.business.business_name} text={p.text_content} date={formatDate(p.published_date, p.published_precision)} url={p.source_url} />
          ))}
        </div>
      )}</Loaded>
    </Dialog>
  );
}
