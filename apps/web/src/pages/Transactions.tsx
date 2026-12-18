import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, qs } from "../api";
import { useAuth } from "../auth";
import { dt, num } from "../format";
import { Async, LabelBadge, Money, Page, useAction, useApi, useFilterLink } from "../ui";

interface Tx {
  id: string; ref: string; journey: string; task_type: string; channel: string | null; team: string | null; started_at: string;
  label: string | null; state: string; release: string | null; confidence: string | null; flags: string[];
  handling_cost: string | null; currency: string | null; net_scenario: string | null; net_modelled: string | null; net_observed: string | null;
  pending_reason: string | null;
}
const COLS: [string, string][] = [["started_at", "Started"], ["external_ref", "Transaction"], ["channel", "Channel"], ["label", "Outcome"]];

export function Transactions() {
  const [params, setParams] = useSearchParams();
  const { me, can } = useAuth();
  const view = params.get("view") || "scenario";
  const [q, setQ] = useState(params.get("q") ?? "");
  const link = useFilterLink();
  const { busy, run } = useAction();
  // "outcome" is accepted as another name for the label filter (people and other pages say "outcome").
  useEffect(() => {
    const o = params.get("outcome");
    if (o === null) return;
    const p = new URLSearchParams(params);
    p.delete("outcome");
    if (!p.get("label") && o) p.set("label", o);
    setParams(p, { replace: true });
  }, [params, setParams]);
  const query = qs({
    q: params.get("q"), channel: params.get("channel"), team: params.get("team"), label: params.get("label"),
    state: params.get("state"), task_type: params.get("task_type"), journey: params.get("journey"), release: params.get("release"),
    date_from: params.get("date_from") ? params.get("date_from") + "T00:00:00Z" : null,
    date_to: params.get("date_to") ? params.get("date_to") + "T00:00:00Z" : null,
    sort: params.get("sort") || "started_at", order: params.get("order") || "desc", cursor: params.get("cursor"), limit: 50,
  });
  const r = useApi<{ items: Tx[]; total: number; next_cursor: string | null }>(`/v1/transactions${query}`);
  const set = (k: string, v: string | null) => {
    const p = new URLSearchParams(params);
    if (v) p.set(k, v); else p.delete(k);
    if (k !== "cursor") p.delete("cursor");
    setParams(p);
  };
  const sort = params.get("sort") || "started_at";
  const order = params.get("order") || "desc";
  const tz = me?.workspace?.timezone;

  async function exportCsv() {
    const p: Record<string, string> = { view };
    for (const k of ["channel", "team", "journey", "task_type", "release", "label", "state"]) {
      const v = params.get(k);
      if (v) p[k] = v;
    }
    const e = await run(() => api.post<{ id: string }>("/v1/exports", { kind: "transactions", params: p }),
      "Export queued. It appears under Costs & close → Exports when ready (usually seconds).");
    return e;
  }

  return (
    <Page title="Transactions" subtitle="Every business request handled by a person, an AI agent or both, with its outcome and economics."
      actions={can("exports.create") && <button onClick={() => void exportCsv()} disabled={busy}>Export CSV (redacted)</button>}>
      <form className="toolbar" role="search" onSubmit={(e) => { e.preventDefault(); set("q", q); }}>
        <label className="sr-only" htmlFor="txq">Search by transaction or journey reference</label>
        <input id="txq" placeholder="Search transaction or journey ref" value={q} onChange={(e) => setQ(e.target.value)} />
        <button>Search</button>
        <label>Outcome <select value={params.get("label") ?? ""} onChange={(e) => set("label", e.target.value)}>
          <option value="">all</option>{["success", "wrong", "errored", "looped", "no_answer", "pending"].map((l) => <option key={l}>{l}</option>)}
        </select></label>
        <label>State <select value={params.get("state") ?? ""} onChange={(e) => set("state", e.target.value)}>
          <option value="">all</option>{["final", "open", "waiting", "disputed", "adjusted"].map((l) => <option key={l}>{l}</option>)}
        </select></label>
      </form>
      <Async r={r} what="transactions" emptyText="Nothing matches these filters. Widen the date range or clear filters in the bar above." empty={(d) => d.items.length === 0}>
        {(d) => (
          <>
            <p className="muted small">{num(d.total)} transactions · net shown on the <strong>{view}</strong> basis</p>
            <div className="table-wrap">
              <table className="table">
                <thead><tr>
                  {COLS.map(([k, label]) => (
                    <th key={k} aria-sort={sort === k ? (order === "asc" ? "ascending" : "descending") : "none"}>
                      <button className="sort" onClick={() => { const p = new URLSearchParams(params); p.set("sort", k); p.set("order", sort === k && order === "desc" ? "asc" : "desc"); p.delete("cursor"); setParams(p); }}>
                        {label} {sort === k ? (order === "asc" ? "▲" : "▼") : ""}
                      </button>
                    </th>))}
                  <th>Journey</th><th>Team</th><th>Basis</th><th className="r">Handling cost</th><th className="r">Net ({view})</th><th>Flags</th>
                </tr></thead>
                <tbody>
                  {d.items.map((t) => {
                    const net = view === "observed" ? t.net_observed : view === "modelled" ? t.net_modelled : t.net_scenario;
                    return (
                      <tr key={t.id}>
                        <td className="nowrap small">{dt(t.started_at, tz)}</td>
                        <td><Link to={link(`/transactions/${encodeURIComponent(t.ref)}`)}>{t.ref}</Link></td>
                        <td>{t.channel}</td>
                        <td><LabelBadge label={t.label} /> {t.state !== "final" && <span className="muted small">{t.state}</span>}</td>
                        <td><Link to={link(`/journeys/${encodeURIComponent(t.journey)}`)}>{t.journey}</Link></td>
                        <td>{t.team}</td>
                        <td className="small">{t.confidence}</td>
                        <td className="r"><Money v={t.handling_cost} c={t.currency ?? "USD"} /></td>
                        <td className="r">{net === null ? <span className="muted small" title={t.pending_reason ?? "incomplete"}>incomplete</span> : <Money v={net} sign />}</td>
                        <td className="small">{t.flags.join(", ")}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="pager">
              {params.get("cursor") && <button onClick={() => set("cursor", null)}>First page</button>}
              {d.next_cursor && <button onClick={() => set("cursor", d.next_cursor)}>Next page →</button>}
            </div>
          </>
        )}
      </Async>
    </Page>
  );
}
