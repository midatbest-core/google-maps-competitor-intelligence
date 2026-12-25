import { useEffect, useRef, useState, type ReactNode } from 'react';
import { AlertTriangle, CheckCircle2, CircleDashed, Info, LoaderCircle, OctagonX, PauseCircle, X, type LucideIcon } from 'lucide-react';

export function Page({ title, about, actions, children }: { title: string; about?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>{title}</h1>
          {about && <p>{about}</p>}
        </div>
        {actions && <div className="row no-print">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

export type Tone = 'good' | 'warn' | 'bad' | 'busy' | 'idle' | 'paused';
const ICONS: Record<Tone, LucideIcon> = {
  good: CheckCircle2, warn: AlertTriangle, bad: OctagonX, busy: LoaderCircle, idle: CircleDashed, paused: PauseCircle,
};

export function Status({ tone, children }: { tone: Tone; children: ReactNode }) {
  const Icon = ICONS[tone];
  return <span className={`status ${tone}`}><Icon size={14} aria-hidden className={tone === 'busy' ? 'spin' : undefined} />{children}</span>;
}

export function Notice({ tone = 'info', title, children, action }: { tone?: 'info' | 'warn' | 'bad'; title?: string; children?: ReactNode; action?: ReactNode }) {
  const Icon = tone === 'bad' ? OctagonX : tone === 'warn' ? AlertTriangle : Info;
  return (
    <div className={`notice ${tone}`} role={tone === 'bad' ? 'alert' : undefined}>
      <Icon size={18} aria-hidden />
      <div className="grow">{title && <strong>{title}</strong>}{children}</div>
      {action}
    </div>
  );
}

export function Empty({ icon: Icon, title, children, action }: { icon: LucideIcon; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <Icon size={28} aria-hidden />
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function Skeleton({ rows = 4 }: { rows?: number }) {
  return <div className="skeleton" role="status" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <span key={i} />)}</div>;
}

/** Shows loading, failure with a way to retry, or the content. Old content stays visible while reloading. */
export function Loaded<T>({ from, rows, children }: {
  from: { data: T | null; error: string | null; loading: boolean; reload: () => void };
  rows?: number;
  children: (data: T) => ReactNode;
}) {
  const failure = from.error && (
    <Notice tone="bad" title="This could not be loaded" action={<button className="btn small" disabled={from.loading} onClick={from.reload}>Try again</button>}>
      {from.error}
    </Notice>
  );
  if (from.data === null) return failure || <Skeleton rows={rows} />;
  return <>{failure}{children(from.data)}</>;
}

export function Dialog({ title, onClose, children, footer }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog?.open) dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={e => { e.preventDefault(); onClose(); }}
      onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="dialog">
        <header>
          <h2>{title}</h2>
          <button type="button" className="btn icon ghost" onClick={onClose} aria-label="Close"><X size={18} /></button>
        </header>
        <div className="dialog-body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </div>
    </dialog>
  );
}

export function Confirm({ title, children, action, onConfirm, onClose }: {
  title: string; children: ReactNode; action: string; onConfirm: () => Promise<unknown>; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const confirm = async () => {
    setBusy(true);
    await onConfirm();
    setBusy(false);
  };
  return (
    <Dialog title={title} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Go back</button>
      <button className="btn danger" disabled={busy} onClick={confirm}>{busy ? 'Working…' : action}</button>
    </>}>
      <p>{children}</p>
    </Dialog>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>;
}

export function Segmented<T extends string>({ label, options, value, onChange }: {
  label: string; options: { value: T; label: string }[]; value: T; onChange: (value: T) => void;
}) {
  return (
    <div className="segmented no-print" role="group" aria-label={label}>
      {options.map(o => <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>)}
    </div>
  );
}
