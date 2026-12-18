import { useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation, useSearchParams } from "react-router-dom";
import { useAuth } from "./auth";
import { BASIS_HELP, ago } from "./format";
import { Admin } from "./pages/Admin";
import { Experiments } from "./pages/Experiments";
import { Finance } from "./pages/Finance";
import { Journey } from "./pages/Journey";
import { Losses } from "./pages/Losses";
import { Operations } from "./pages/Operations";
import { Overview } from "./pages/Overview";
import { Policies } from "./pages/Policies";
import { Receipt } from "./pages/Receipt";
import { Reviews } from "./pages/Reviews";
import { Scenarios } from "./pages/Scenarios";
import { Sources } from "./pages/Sources";
import { Transactions } from "./pages/Transactions";
import { DemoPlayer, useAutoplay } from "./DemoPlayer";
import { Tour, useTour } from "./Tour";
import { ErrorBoundary, useApi, useFilterLink, useFocusTitleOnNavigate, useOnChanged } from "./ui";

const NAV: [string, string, string?][] = [
  ["/", "Overview"],
  ["/transactions", "Transactions"],
  ["/losses", "Loss investigation"],
  ["/operations", "AI & human ops"],
  ["/reviews", "Review queue", "review.act"],
  ["/finance", "Costs & close"],
  ["/scenarios", "Scenario lab"],
  ["/experiments", "Experiments"],
  ["/policies", "Policy studio"],
  ["/sources", "Sources & imports"],
  ["/admin", "Administration"],
];

const FILTERS = ["date_from", "date_to", "channel", "team", "task_type", "release", "journey"] as const;

export function App() {
  const { me, logout, switchTo } = useAuth();
  const tour = useTour();
  const demo = useAutoplay();
  const [navOpen, setNavOpen] = useState(false);
  const loc = useLocation();
  const link = useFilterLink();
  useFocusTitleOnNavigate();
  useEffect(() => setNavOpen(false), [loc.pathname]);
  const health = useApi<{ health: { open_reviews: number; unlinked_events: number; jobs_in_flight: number; last_evaluated_at: string | null; open_alerts: number } }>(
    me?.workspace ? "/v1/overview?view=scenario" : null);
  const h = health.data?.health;
  // Keep the counters current: after any action here, when the tab regains focus, and every minute.
  useOnChanged(() => setTimeout(health.reload, 800));
  useEffect(() => {
    const t = setInterval(() => { if (document.visibilityState === "visible") health.reload(); }, 60_000);
    const vis = () => { if (document.visibilityState === "visible") health.reload(); };
    document.addEventListener("visibilitychange", vis);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", vis); };
  }, [health.reload]);
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true), off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); };
  }, []);

  return (
    <div className={`shell${navOpen ? " nav-open" : ""}`}>
      <a href="#main" className="skip">Skip to content</a>
      <header className="topbar">
        <button className="menu" aria-label="Toggle navigation" aria-expanded={navOpen} onClick={() => setNavOpen(!navOpen)}>☰</button>
        <span className="brand">Receipted</span>
        <label className="ws">
          <span className="sr-only">Workspace</span>
          <select value={me?.workspace?.id ?? ""} onChange={(e) => void switchTo(e.target.value)}>
            {me?.workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
        </label>
        {me?.workspace && me.workspace.kind !== "standard" && <span className="badge t-info">synthetic {me.workspace.kind}</span>}
        <span className="spacer" />
        <span className="health" aria-label="Data health">
          {!online && <span className="badge t-bad">offline</span>}
          {h && <>
            <span title="Last evaluation">evaluated {ago(h.last_evaluated_at)}</span>
            <NavLink to="/reviews">{h.open_reviews} reviews</NavLink>
            <span className={h.unlinked_events ? "warn-text" : ""}>{h.unlinked_events} unlinked</span>
            <span>{h.jobs_in_flight} jobs</span>
            <NavLink to="/admin?tab=alerts" className={h.open_alerts ? "warn-text" : ""}>{h.open_alerts} alerts</NavLink>
          </>}
        </span>
        <span className="who">{me?.user?.name} <span className="muted small">({me?.roles.join(", ")})</span></span>
        {me?.demo_mode && <button disabled={demo.playing} onClick={() => {
          if (tour.open) tour.close();
          demo.play();
        }}>▶ Watch demo</button>}
        <button onClick={() => { demo.stop(); tour.start(); }} aria-label="Start the guided tour">Tour</button>
        <button onClick={() => { demo.stop(); void logout(); }}>Sign out</button>
      </header>
      {tour.open && !demo.playing && <Tour onClose={tour.close} />}
      {me?.demo_mode && demo.playing && <DemoPlayer onStop={demo.stop} />}
      <nav className="rail" aria-label="Main">
        <ul>
          {NAV.map(([to, label]) => (
            <li key={to}><NavLink to={link(to)} end={to === "/"}>{label}</NavLink></li>
          ))}
        </ul>
        <p className="rail-foot muted small">Amounts are computed on the server ledger. Demo data is synthetic.</p>
      </nav>
      <main id="main" className="content">
        <FilterBar />
        <ErrorBoundary key={loc.pathname}>
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/transactions" element={<Transactions />} />
          <Route path="/transactions/:id" element={<Receipt />} />
          <Route path="/journeys/:id" element={<Journey />} />
          <Route path="/losses" element={<Losses />} />
          <Route path="/operations" element={<Operations />} />
          <Route path="/reviews" element={<Reviews />} />
          <Route path="/finance" element={<Finance />} />
          <Route path="/scenarios" element={<Scenarios />} />
          <Route path="/experiments" element={<Experiments />} />
          <Route path="/policies" element={<Policies />} />
          <Route path="/sources" element={<Sources />} />
          <Route path="/admin" element={<Admin />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </ErrorBoundary>
      </main>
    </div>
  );
}

function FilterBar() {
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(false);
  const view = params.get("view") || "scenario";
  const set = (k: string, v: string) => {
    const p = new URLSearchParams(params);
    if (v) p.set(k, v);
    else p.delete(k);
    p.delete("cursor");
    setParams(p);
  };
  const active = FILTERS.filter((k) => params.get(k));
  return (
    <div className="filterbar" role="search" aria-label="Report filters">
      <fieldset className="basis">
        <legend className="sr-only">Evidence basis</legend>
        {(["observed", "modelled", "scenario"] as const).map((v) => (
          <label key={v} title={BASIS_HELP[v]} className={view === v ? "on" : ""}>
            <input type="radio" name="basis" value={v} checked={view === v} onChange={() => set("view", v)} />
            {v[0].toUpperCase() + v.slice(1)}
          </label>
        ))}
      </fieldset>
      <button className="link" aria-expanded={open} onClick={() => setOpen(!open)}>
        Filters{active.length ? ` (${active.length})` : ""}
      </button>
      {active.map((k) => (
        <span key={k} className="chip">{k.replace("_", " ")}: {params.get(k)}
          <button className="link" aria-label={`Remove ${k} filter`} onClick={() => set(k, "")}>×</button>
        </span>
      ))}
      {open && (
        <div className="filter-grid">
          {FILTERS.map((k) => (
            <label key={k}>
              <span>{k.replace("_", " ")}</span>
              <input type={k.startsWith("date") ? "date" : "text"} defaultValue={(params.get(k) ?? "").slice(0, k.startsWith("date") ? 10 : 200)}
                onBlur={(e) => set(k, e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") set(k, (e.target as HTMLInputElement).value); }}
                placeholder={k === "channel" ? "chat,voice" : k === "release" ? "bot_refunds_v4" : ""} />
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

/** Common query for metric endpoints from the URL filters. */
export function useMetricQuery(extra: Record<string, string> = {}) {
  const [params] = useSearchParams();
  const p = new URLSearchParams();
  for (const k of [...FILTERS, "view"]) {
    const v = params.get(k);
    if (!v) continue;
    p.set(k, k.startsWith("date") && v.length === 10 ? `${v}T00:00:00` : v);
  }
  for (const [k, v] of Object.entries(extra)) p.set(k, v);
  return p.toString();
}
