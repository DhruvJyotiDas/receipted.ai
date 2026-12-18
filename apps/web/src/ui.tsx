import { Component, createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { ApiError, api, currentWorkspace } from "./api";
import { LABELS, ago, money } from "./format";

// ------------------------------------------------------------------ data hooks
export interface Loaded<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  stale: boolean;
  refreshedAt: string | null;
  reload: () => void;
}

export function useApi<T>(path: string | null): Loaded<T> {
  const [state, set] = useState<{ data: T | null; error: ApiError | null; loading: boolean; refreshedAt: string | null }>(
    { data: null, error: null, loading: !!path, refreshedAt: null });
  const [tick, setTick] = useState(0);
  const current = useRef(path);
  useEffect(() => {
    current.current = path;
    if (!path) return;
    let cancelled = false;
    set((s) => ({ ...s, loading: true }));
    api.get<T>(path).then(
      (data) => !cancelled && set({ data, error: null, loading: false, refreshedAt: new Date().toISOString() }),
      (error: ApiError) => !cancelled && set((s) => ({ ...s, error, loading: false })),
    );
    return () => {
      cancelled = true;
    };
  }, [path, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, stale: !!state.data && !!state.error, reload };
}

// ------------------------------------------------------------------ change signal
// Any successful action announces that workspace data changed, so always-visible summaries (topbar counters) can
// refresh without a page reload.
const CHANGED = "troi:changed";
export function notifyChanged() {
  window.dispatchEvent(new Event(CHANGED));
}
export function useOnChanged(fn: () => void) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const h = () => ref.current();
    window.addEventListener(CHANGED, h);
    return () => window.removeEventListener(CHANGED, h);
  }, []);
}

// ------------------------------------------------------------------ people
// Member display names, fetched once per workspace. Ids that are not members (system actors) show as "system".
const peopleCache = new Map<string, Promise<Record<string, string>>>();
export function usePeople(): Record<string, string> {
  const ws = currentWorkspace() ?? "";
  const [names, setNames] = useState<Record<string, string>>({});
  useEffect(() => {
    let cancelled = false;
    let p = peopleCache.get(ws);
    if (!p) {
      p = api.get<{ items: { id: string; name: string }[] }>("/v1/people")
        .then((r) => Object.fromEntries(r.items.map((i) => [i.id, i.name])))
        .catch(() => { peopleCache.delete(ws); return {}; });
      peopleCache.set(ws, p);
    }
    void p.then((n) => { if (!cancelled) setNames(n); });
    return () => { cancelled = true; };
  }, [ws]);
  return names;
}

export function Person({ id, me, fallback = "—" }: { id: string | null | undefined; me?: string | null; fallback?: string }) {
  const names = usePeople();
  if (!id) return <>{fallback}</>;
  if (me && id === me) return <>me</>;
  if (names[id]) return <span title={id}>{names[id]}</span>;
  if (id.startsWith("key_")) return <span title={id}>API key</span>;
  if (id.startsWith("usr_")) return <span title={id}>former member</span>;
  return <span title={id}>system</span>;
}

// ------------------------------------------------------------------ toasts
type Toast = { id: number; kind: "success" | "error" | "info"; text: string };
const ToastCtx = createContext<(kind: Toast["kind"], text: string) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastHost({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const push = useCallback((kind: Toast["kind"], text: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "error" ? 9000 : 5000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast toast-${t.kind}`}>
            <span aria-hidden>{t.kind === "success" ? "✓" : t.kind === "error" ? "!" : "i"}</span> {t.text}
            <button className="link" onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))} aria-label="Dismiss">×</button>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

/** Run a mutation with busy state, toast feedback and typed errors. */
export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async <T,>(fn: () => Promise<T>, success?: string): Promise<T | undefined> => {
    setBusy(true);
    try {
      const out = await fn();
      if (success) toast("success", success);
      notifyChanged();
      return out;
    } catch (e) {
      const err = e as ApiError;
      toast("error", err.denied ? `Permission denied: ${err.message}` : err.message || "Something went wrong");
      return undefined;
    } finally {
      setBusy(false);
    }
  }, [toast]);
  return { busy, run };
}

// ------------------------------------------------------------------ states
export function Loading({ what = "data" }: { what?: string }) {
  return <div className="state" role="status" aria-live="polite"><span className="spinner" aria-hidden /> Loading {what}…</div>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="state empty"><strong>{title}</strong>{children && <div className="muted">{children}</div>}</div>;
}

export function ErrorState({ error, onRetry }: { error: ApiError; onRetry?: () => void }) {
  if (error.denied)
    return (
      <div className="state denied" role="alert">
        <strong>🔒 You don't have access to this.</strong>
        <div className="muted">{error.message}. Ask a workspace admin for the role that grants it.</div>
      </div>
    );
  return (
    <div className="state error" role="alert">
      <strong>{error.offline ? "Offline" : "Could not load"}</strong>
      <div>{error.message}</div>
      {error.requestId && <div className="muted small">Request ID {error.requestId}</div>}
      {onRetry && <button onClick={onRetry}>Retry</button>}
    </div>
  );
}

/** Standard wrapper: loading → error/denied → empty → content; shows a stale banner if a refresh failed. */
export function Async<T>({ r, what, children, empty, emptyText }: { r: Loaded<T>; what?: string; children: (d: T) => ReactNode; empty?: (d: T) => boolean; emptyText?: ReactNode }) {
  if (r.loading && !r.data) return <Loading what={what} />;
  if (r.error && !r.data) return <ErrorState error={r.error} onRetry={r.reload} />;
  if (!r.data) return null;
  if (empty?.(r.data)) return <Empty title={`No ${what ?? "data"} yet`}>{emptyText ?? "Nothing recorded yet."}</Empty>;
  return (
    <>
      {r.stale && (
        <div className="banner warn" role="alert">
          Showing data from {ago(r.refreshedAt)}; the latest refresh failed ({r.error?.message}). <button className="link" onClick={r.reload}>Retry</button>
        </div>
      )}
      {children(r.data)}
    </>
  );
}

// ------------------------------------------------------------------ bits
export function Page({ title, subtitle, actions, children }: { title: string; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => {
    document.title = `${title} · Transaction ROI`;
  }, [title]);
  return (
    <section className="page" aria-labelledby="page-title">
      <header className="page-head">
        <div>
          <h1 id="page-title" tabIndex={-1}>{title}</h1>
          {subtitle && <p className="muted">{subtitle}</p>}
        </div>
        {actions && <div className="actions">{actions}</div>}
      </header>
      {children}
    </section>
  );
}

const LABEL_ICON: Record<string, string> = { success: "●", wrong: "✕", errored: "▲", looped: "↻", no_answer: "○", pending: "◌" };

export function LabelBadge({ label }: { label: string | null | undefined }) {
  const l = label || "pending";
  return <span className={`badge l-${l}`}><span aria-hidden>{LABEL_ICON[l] ?? "•"}</span> {LABELS[l] ?? l}</span>;
}

export function Badge({ tone = "neutral", children }: { tone?: "neutral" | "good" | "bad" | "warn" | "info"; children: ReactNode }) {
  return <span className={`badge t-${tone}`}>{children}</span>;
}

export function Money({ v, c = "USD", sign, strong }: { v: string | null | undefined; c?: string; sign?: boolean; strong?: boolean }) {
  const neg = !!v && v.startsWith("-");
  const cls = `num${neg ? " neg" : ""}${strong ? " strong" : ""}`;
  return <span className={cls}>{money(v, c, { sign })}</span>;
}

export function Stat({ label, value, note, to, help }: { label: string; value: ReactNode; note?: ReactNode; to?: string; help?: string }) {
  const body = (
    <>
      <div className="stat-label">{label}{help && <span className="help" title={help} aria-label={help}> ⓘ</span>}</div>
      <div className="stat-value">{value}</div>
      {note && <div className="stat-note">{note}</div>}
    </>
  );
  return to ? <Link className="stat" to={to}>{body}</Link> : <div className="stat">{body}</div>;
}

export function Field({ label, children, hint, error }: { label: string; children: (id: string) => ReactNode; hint?: string; error?: string }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children(id)}
      {hint && <div className="hint">{hint}</div>}
      {error && <div className="field-error" role="alert">{error}</div>}
    </div>
  );
}

export function Tabs({ tabs, value, onChange }: { tabs: [string, string][]; value: string; onChange: (v: string) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([k, label]) => (
        <button key={k} role="tab" aria-selected={value === k} className={value === k ? "active" : ""} onClick={() => onChange(k)}>
          {label}
        </button>
      ))}
    </div>
  );
}

export function JsonView({ value }: { value: unknown }) {
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
}

/** Horizontal bars with a visually hidden data table for screen readers (and a toggle to show it). */
export function Bars({ title, rows, currency = "USD", kind = "money" }: {
  title: string; rows: { label: string; value: string | null; to?: string; note?: string }[]; currency?: string; kind?: "money" | "count" | "pct";
}) {
  const [asTable, setAsTable] = useState(false);
  const values = rows.map((r) => Math.abs(Number(r.value ?? 0)));
  const max = Math.max(1, ...values);
  const fmt = (v: string | null) => (kind === "money" ? money(v, currency) : kind === "pct" ? (v === null ? "—" : `${v}%`) : v ?? "—");
  return (
    <figure className="bars">
      <figcaption>
        <span>{title}</span>
        <button className="link small" onClick={() => setAsTable(!asTable)} aria-pressed={asTable}>{asTable ? "Show chart" : "Show table"}</button>
      </figcaption>
      {asTable ? (
        <table className="table compact"><thead><tr><th>Group</th><th className="r">Value</th></tr></thead>
          <tbody>{rows.map((r) => <tr key={r.label}><td>{r.label}</td><td className="r num">{fmt(r.value)}</td></tr>)}</tbody></table>
      ) : (
        <ul role="list" aria-label={title}>
          {rows.map((r) => {
            const v = Number(r.value ?? 0);
            const w = (Math.abs(v) / max) * 100;
            const inner = (
              <>
                <span className="bar-label">{r.label}</span>
                <span className="bar-track" aria-hidden><span className={`bar-fill${v < 0 ? " neg" : ""}`} style={{ width: `${w}%` }} /></span>
                <span className="bar-value num">{fmt(r.value)}{r.note && <span className="muted small"> {r.note}</span>}</span>
              </>
            );
            return <li key={r.label}>{r.to ? <Link to={r.to} className="bar-row">{inner}</Link> : <div className="bar-row">{inner}</div>}</li>;
          })}
        </ul>
      )}
    </figure>
  );
}

/** Keep global filters (from the URL) when navigating. */
export function useFilterLink() {
  const [params] = useSearchParams();
  return useCallback((path: string, extra: Record<string, string> = {}) => {
    const keep = new URLSearchParams();
    for (const k of ["date_from", "date_to", "channel", "team", "journey", "task_type", "release", "view", "currency"]) {
      const v = params.get(k);
      if (v) keep.set(k, v);
    }
    for (const [k, v] of Object.entries(extra)) keep.set(k, v);
    const s = keep.toString();
    return s ? `${path}${path.includes("?") ? "&" : "?"}${s}` : path;
  }, [params]);
}

export function useFocusTitleOnNavigate() {
  const loc = useLocation();
  useEffect(() => {
    document.getElementById("page-title")?.focus({ preventScroll: false });
  }, [loc.pathname]);
}

export function Confirm({ open, title, children, onConfirm, onCancel, confirmLabel = "Confirm", busy }: {
  open: boolean; title: string; children: ReactNode; onConfirm: () => void; onCancel: () => void; confirmLabel?: string; busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} onCancel={(e) => { e.preventDefault(); onCancel(); }} aria-labelledby="dlg-title">
      <h2 id="dlg-title">{title}</h2>
      <div className="dialog-body">{children}</div>
      <div className="actions">
        <button onClick={onCancel}>Cancel</button>
        <button className="primary" onClick={onConfirm} disabled={busy}>{busy ? "Working…" : confirmLabel}</button>
      </div>
    </dialog>
  );
}

/** Contains render failures to one page instead of blanking the app. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error)
      return (
        <div className="state error" role="alert">
          <strong>This view failed to render.</strong>
          <div className="small">{this.state.error.message}</div>
          <button onClick={() => this.setState({ error: null })}>Try again</button>
        </div>
      );
    return this.props.children;
  }
}
