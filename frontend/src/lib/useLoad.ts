import { useCallback, useEffect, useRef, useState } from 'react';

/** A readable message for anything a request can fail with. */
export function errorText(error: unknown, fallback = 'Something went wrong. Please try again.'): string {
  const failure = error as { response?: { data?: { detail?: unknown } }; request?: unknown };
  const detail = failure?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  // Validation errors arrive as a list.
  if (Array.isArray(detail)) {
    const messages = detail.map((d: { msg?: string }) => (d.msg ?? '').replace(/^Value error, /, '')).filter(Boolean);
    return messages.join('. ') || fallback;
  }
  if (!failure?.response && failure?.request) return 'The server cannot be reached. Check your connection and try again.';
  return fallback;
}

/**
 * Loads data and keeps it while reloading. Answers of an outdated request are ignored.
 * `pollMs` decides after each answer when to ask again, if at all.
 */
export function useLoad<T>(request: () => Promise<{ data: T }>, key: string, pollMs?: (data: T) => number | null) {
  const [state, setState] = useState<{ key: string; data: T | null; error: string | null; loading: boolean }>({
    key, data: null, error: null, loading: true,
  });
  const latest = useRef({ request, pollMs, call: 0 });
  useEffect(() => {
    latest.current.request = request;
    latest.current.pollMs = pollMs;
  });

  const reload = useCallback(async () => {
    const call = ++latest.current.call;
    setState(s => ({ key, data: s.key === key ? s.data : null, error: s.key === key ? s.error : null, loading: true }));
    try {
      const { data } = await latest.current.request();
      if (call === latest.current.call) setState({ key, data, error: null, loading: false });
    } catch (error) {
      if (call === latest.current.call) setState(s => ({ ...s, error: errorText(error), loading: false }));
    }
  }, [key]);

  useEffect(() => {
    const current = latest.current;
    void reload();
    return () => { current.call++; };
  }, [reload]);

  const { data, loading, error } = state;
  useEffect(() => {
    if (loading || data === null) return;
    const delay = latest.current.pollMs?.(data);
    if (!delay) return;
    // After a failed request, polling goes on slowly, so a short outage repairs itself.
    const timer = window.setTimeout(reload, error ? delay * 4 : delay);
    return () => window.clearTimeout(timer);
  }, [data, loading, error, reload]);

  return { data: state.key === key ? data : null, error: state.key === key ? error : null, loading, reload };
}
