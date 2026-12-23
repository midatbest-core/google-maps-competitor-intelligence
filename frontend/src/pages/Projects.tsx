import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { FolderPlus, Plus } from 'lucide-react';
import { createProject, getProjects } from '../api';
import AppLayout from '../components/AppLayout';
import { Dialog, Empty, Field, Loaded, Notice, Page } from '../components/ui';
import { errorText, useLoad } from '../lib/useLoad';

export default function Projects({ create = false }: { create?: boolean }) {
  const projects = useLoad(getProjects, 'projects');
  const navigate = useNavigate();
  const add = <Link className="btn primary" to="/projects/new"><Plus size={16} aria-hidden />New project</Link>;
  return (
    <AppLayout>
      <Page title="Projects" about="One project compares one business of yours with its local competitors." actions={add}>
        <Loaded from={projects}>{items => items.length ? (
          <div className="project-list">
            {items.map(p => (
              <Link key={p.id} to={`/projects/${p.id}`}>
                <h2>{p.name}</h2>
                <p>{p.description || 'No description'}</p>
              </Link>
            ))}
          </div>
        ) : (
          <Empty icon={FolderPlus} title="No projects yet" action={add}>
            Create a project, find your competitors on Google Maps, and see what they post about.
          </Empty>
        )}</Loaded>
      </Page>
      {create && <NewProject onClose={() => navigate('/dashboard')} />}
    </AppLayout>
  );
}

function NewProject({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const navigate = useNavigate();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const { data } = await createProject({ name: name.trim(), description: description.trim() || undefined });
      navigate(`/projects/${data.id}/competitors/find`, { replace: true });
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };

  return (
    <Dialog title="New project" onClose={onClose} footer={<>
      <button className="btn" type="button" onClick={onClose}>Cancel</button>
      <button className="btn primary" form="new-project" disabled={busy || !name.trim()}>{busy ? 'Creating…' : 'Create and find competitors'}</button>
    </>}>
      <form id="new-project" className="stack" onSubmit={submit}>
        {error && <Notice tone="bad">{error}</Notice>}
        <Field label="Name">
          <input value={name} onChange={e => setName(e.target.value)} placeholder="Bakery in Pune" maxLength={255} required autoFocus />
        </Field>
        <Field label="About your business (optional)" hint="Used when drafting content. Only write what is true: services, specialities, who you serve.">
          <textarea value={description} onChange={e => setDescription(e.target.value)} maxLength={1000} />
        </Field>
      </form>
    </Dialog>
  );
}
