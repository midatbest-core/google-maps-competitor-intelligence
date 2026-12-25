import { useEffect, useState } from 'react';
import { Link, NavLink, Navigate, Outlet, useLocation, useOutletContext, useParams } from 'react-router-dom';
import { ChartColumn, FileText, FolderOpen, Gauge, LogOut, MapPin, Menu, MessageSquareQuote, PenLine, RefreshCw, ScrollText, Users } from 'lucide-react';
import { getProjectSummary, type ProjectSummary } from '../api';
import { useAuth } from '../context/AuthContext';
import { useLoad } from '../lib/useLoad';
import { Loaded } from './ui';

const SECTIONS = [
  { to: '', label: 'Overview', icon: Gauge },
  { to: 'competitors', label: 'Competitors', icon: Users },
  { to: 'scraping', label: 'Collection', icon: RefreshCw },
  { to: 'posts', label: 'Posts', icon: FileText },
  { to: 'reviews', label: 'Reviews', icon: MessageSquareQuote },
  { to: 'strategy', label: 'Compare', icon: ChartColumn },
  { to: 'intelligence', label: 'Reports', icon: ScrollText },
  { to: 'generate', label: 'Content', icon: PenLine },
];

export interface ProjectContext {
  projectId: string;
  summary: ProjectSummary;
  reload: () => Promise<void>;
}

export const useProject = () => useOutletContext<ProjectContext>();

/** Loads the project once for all of its pages. */
export function ProjectFrame() {
  const { projectId = '' } = useParams();
  const project = useLoad(() => getProjectSummary(projectId), projectId);
  return (
    <AppLayout projectId={projectId} projectName={project.data?.project.name}>
      {project.data
        ? <Outlet context={{ projectId, summary: project.data, reload: project.reload } satisfies ProjectContext} />
        : <div className="page"><Loaded from={project}>{() => null}</Loaded></div>}
    </AppLayout>
  );
}

export default function AppLayout({ children, projectId, projectName }: { children: React.ReactNode; projectId?: string; projectName?: string }) {
  const { pathname } = useLocation();
  const { user, logout } = useAuth();
  const [menuPath, setMenuPath] = useState<string | null>(null);
  // Going to another page closes the menu.
  const open = menuPath === pathname;

  const current = SECTIONS.find(s => s.to && pathname.startsWith(`/projects/${projectId}/${s.to}`))?.label ?? (projectId ? 'Overview' : 'Projects');
  useEffect(() => {
    document.title = [current, projectName, 'MapsIntel'].filter(Boolean).join(' · ');
    window.scrollTo(0, 0);
  }, [current, projectName, pathname]);

  useEffect(() => {
    if (!open) return;
    const close = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenuPath(null); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [open]);

  if (!localStorage.getItem('token')) return <Navigate to="/login" replace />;

  return (
    <div className="app">
      <a className="skip" href="#main">Skip to content</a>
      <div className="topline">
        <button className="btn icon ghost" onClick={() => setMenuPath(open ? null : pathname)} aria-label="Menu" aria-expanded={open}><Menu size={20} /></button>
        <Link to="/dashboard" className="brand"><MapPin size={18} aria-hidden />{projectName ?? 'MapsIntel'}</Link>
      </div>
      {open && <button className="scrim" aria-label="Close menu" onClick={() => setMenuPath(null)} />}
      <aside className={`side ${open ? 'open' : ''}`}>
        <Link to="/dashboard" className="brand"><MapPin size={20} aria-hidden />MapsIntel</Link>
        <nav aria-label="Main">
          <NavLink to="/dashboard"><FolderOpen size={18} aria-hidden />Projects</NavLink>
          {projectId && <>
            <div className="side-project">{projectName ?? 'Project'}</div>
            {SECTIONS.map(({ to, label, icon: Icon }) => (
              <NavLink key={to} to={`/projects/${projectId}${to && `/${to}`}`} end={!to}><Icon size={18} aria-hidden />{label}</NavLink>
            ))}
          </>}
        </nav>
        <div className="side-user">
          <span title={user?.email}>{user?.email}</span>
          <button className="btn icon ghost" onClick={logout} aria-label="Sign out" title="Sign out"><LogOut size={16} /></button>
        </div>
      </aside>
      <main id="main" tabIndex={-1}>{children}</main>
    </div>
  );
}
