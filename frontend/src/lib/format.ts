const DAY = 86_400_000;

export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

export function formatDate(value?: string | null, precision?: string | null): string {
  if (!value) return 'Date unknown';
  const date = new Date(value);
  if (precision === 'year') return `${date.getFullYear()}`;
  if (precision === 'month') return `about ${date.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })}`;
  const text = date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
  return precision === 'week' ? `around ${text}` : text;
}

export function timeAgo(value?: string | null): string {
  if (!value) return 'never';
  const date = new Date(value);
  const today = new Date();
  const days = Math.round((new Date(today.toDateString()).getTime() - new Date(date.toDateString()).getTime()) / DAY);
  if (days <= 0) return `today at ${date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}`;
  return days === 1 ? 'yesterday' : days < 30 ? `${days} days ago` : formatDate(value);
}

/** Only web addresses become links. Collected data must not smuggle in anything else. */
export const safeUrl = (url?: string | null) => (url && /^https?:\/\//i.test(url) ? url : undefined);

export function downloadCsv(name: string, rows: (string | number | null)[][]) {
  const cell = (value: string | number | null) => {
    let text = value === null ? '' : String(value);
    // Spreadsheets run cells that start like a formula.
    if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
    return `"${text.replace(/"/g, '""')}"`;
  };
  const blob = new Blob(['\ufeff' + rows.map(r => r.map(cell).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}
