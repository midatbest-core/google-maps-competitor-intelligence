import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { ExternalLink, Link2, Search, Trash2, Users } from 'lucide-react';
import { addDirectCompetitor, deleteProjectCompetitor, getProjectCompetitors, updateProject, type Competitor } from '../api';
import { useProject } from '../components/AppLayout';
import { Confirm, Dialog, Empty, Field, Loaded, Notice, Page } from '../components/ui';
import { useToast } from '../context/ToastContext';
import { safeUrl } from '../lib/format';
import { errorText, useLoad } from '../lib/useLoad';

export default function Competitors() {
  const { projectId, summary, reload } = useProject();
  const roster = useLoad(() => getProjectCompetitors(projectId), projectId);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<Competitor | null>(null);
  const [saving, setSaving] = useState(false);
  const { showToast } = useToast();
  const ownId = summary.project.own_business_id;

  const refresh = () => Promise.all([roster.reload(), reload()]);

  const setOwn = async (businessId: string | null) => {
    setSaving(true);
    try {
      await updateProject(projectId, { own_business_id: businessId });
      await refresh();
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    setSaving(false);
  };

  const remove = async () => {
    try {
      await deleteProjectCompetitor(projectId, removing!.id);
      await refresh();
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    setRemoving(null);
  };

  const find = <Link className="btn primary" to="find"><Search size={16} aria-hidden />Find competitors</Link>;
  return (
    <Page title="Competitors" about="The businesses this project follows. Mark your own, so the others can be compared with it." actions={<>
      <button className="btn" onClick={() => setAdding(true)}><Link2 size={16} aria-hidden />Add by link</button>
      {find}
    </>}>
      <Loaded from={roster}>{items => items.length === 0 ? (
        <Empty icon={Users} title="No businesses yet" action={find}>Search around your location, or add a business by its Google Maps link.</Empty>
      ) : <>
        {!ownId && <Notice tone="warn" title="Your own business is not marked">Choose it below. If it is missing, add it by its Google Maps link first.</Notice>}
        <section className="panel">
          <table className="cards">
            <thead><tr><th>Business</th><th>Category</th><th>Google rating</th><th className="num">Actions</th></tr></thead>
            <tbody>
              {items.map(c => {
                const b = c.business;
                const own = c.business_id === ownId;
                return (
                  <tr key={c.id}>
                    <th scope="row">
                      {b?.business_name ?? 'Unknown business'}{own && <span className="tag">You</span>}
                      <small>{b?.address}</small>
                      {!safeUrl(b?.google_maps_url) && <small>No Google Maps link, so its posts cannot be collected.</small>}
                    </th>
                    <td data-label="Category">{b?.category ?? 'Unknown'}</td>
                    <td data-label="Google rating">{b?.rating ? `${b.rating.toFixed(1)} (${(b.review_count ?? 0).toLocaleString()} reviews)` : 'Not known'}</td>
                    <td>
                      <div className="row" style={{ justifyContent: 'flex-end' }}>
                        <button className="btn small" disabled={saving} onClick={() => setOwn(own ? null : c.business_id)}>{own ? 'Not my business' : 'This is mine'}</button>
                        {safeUrl(b?.google_maps_url) && (
                          <a className="btn small icon" href={safeUrl(b?.google_maps_url)} target="_blank" rel="noreferrer" aria-label={`Open ${b?.business_name} on Google Maps`} title="Open on Google Maps"><ExternalLink size={15} /></a>
                        )}
                        <button className="btn small icon" onClick={() => setRemoving(c)} aria-label={`Remove ${b?.business_name}`} title="Remove"><Trash2 size={15} /></button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
      </>}</Loaded>

      {adding && <AddByLink projectId={projectId} onClose={() => setAdding(false)} onAdded={refresh} />}
      {removing && (
        <Confirm title={`Remove ${removing.business?.business_name ?? 'this business'}?`} action="Remove" onConfirm={remove} onClose={() => setRemoving(null)}>
          Its posts disappear from this project. If you add it again, they come back.
        </Confirm>
      )}
    </Page>
  );
}

function AddByLink({ projectId, onClose, onAdded }: { projectId: string; onClose: () => void; onAdded: () => Promise<unknown> }) {
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await addDirectCompetitor(projectId, { business_name: name.trim(), source_url: url.trim() });
      await onAdded();
      onClose();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };
  return (
    <Dialog title="Add a business by link" onClose={onClose} footer={<button className="btn primary" form="add-link" disabled={busy}>{busy ? 'Adding…' : 'Add business'}</button>}>
      <form id="add-link" className="stack" onSubmit={submit}>
        {error && <Notice tone="bad">{error}</Notice>}
        <Field label="Business name"><input value={name} onChange={e => setName(e.target.value)} required maxLength={255} autoFocus /></Field>
        <Field label="Google Maps link" hint="Open the business on Google Maps, choose Share, and copy the link.">
          <input type="url" value={url} onChange={e => setUrl(e.target.value)} placeholder="https://maps.app.goo.gl/…" required />
        </Field>
      </form>
    </Dialog>
  );
}
