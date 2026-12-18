import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { dt, money, pct } from "../format";
import type { Totals } from "./Overview";
import { Async, Badge, Field, JsonView, Money, Page, Tabs, useAction, useApi, Person } from "../ui";

interface Pool { id: string; pool_ref: string; version: number; name: string; currency: string; total: string; idle: string; excluded: string; unassigned: string;
  driver: string; fallback: string | null; period_start: string; period_end: string; team: string | null; status: string;
  allocation: null | { method: string; distributable: string; allocated_total: string; unassigned: string; idle: string; excluded: string; measured_coverage: string; consumers: number; conserved: boolean; notes: string | null } }
interface Snap { id: string; name: string; cutoff: string; totals: Record<string, Totals>; digest: string; created_by: string; created_at: string; manifest: Record<string, unknown> }
interface Bridge { snapshot: string; view: string; original: Totals; latest: Totals; net_delta: string; reconciles: boolean | null;
  items: { economic_key: string; transaction: string; kind: string; basis: string | null; entry_type: string; delta: string; recorded_at: string; cause: string; reason: string | null; description: string | null }[] }
interface Exp { id: string; kind: string; status: string; params: Record<string, string>; sha256: string | null; row_count: number | null; redacted: boolean; expires_at: string | null; created_at: string }

export function Finance() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") || "close";
  return (
    <Page title="Costs and finance close" subtitle="Pools, rates, reconciliations and reproducible statements. Published statements are never edited.">
      <Tabs value={tab} onChange={(v) => { const p = new URLSearchParams(params); p.set("tab", v); setParams(p); }}
        tabs={[["close", "Statements & bridge"], ["pools", "Shared-cost pools"], ["rates", "Rate cards"], ["recon", "Reconciliation"], ["exports", "Exports"]]} />
      {tab === "close" && <Statements />}
      {tab === "pools" && <Pools />}
      {tab === "rates" && <Rates />}
      {tab === "recon" && <Recon />}
      {tab === "exports" && <Exports />}
    </Page>
  );
}

function Statements() {
  const { me, can } = useAuth();
  const [params] = useSearchParams();
  const view = params.get("view") || "scenario";
  const list = useApi<{ items: Snap[] }>("/v1/finance/statements");
  const [sel, setSel] = useState<string | null>(null);
  const [name, setName] = useState("");
  const { busy, run } = useAction();
  const current = sel ?? list.data?.items[0]?.id ?? null;
  const bridge = useApi<Bridge>(current ? `/v1/finance/statements/${current}/bridge?view=${view}` : null);
  const [repro, setRepro] = useState<{ matches: boolean; cutoff: string } | null>(null);
  const demoPilot = !!me?.demo_mode && me.workspace?.kind === "pilot";
  const reversal = useApi<{ delivered: boolean }>(demoPilot ? "/v1/demo/reversal" : null);

  async function publish() {
    const out = await run(() => api.post<Snap>("/v1/finance/statements", { name, filters: {} }), "Statement published");
    if (out) { setName(""); list.reload(); setSel(out.id); }
  }
  async function reproduce(id: string) {
    const out = await run(() => api.get<{ matches: boolean; cutoff: string }>(`/v1/finance/statements/${id}/reproduce`));
    if (out) setRepro(out);
  }
  async function deliverReversal() {
    const out = await run(() => api.post<{ accepted: number }>("/v1/demo/deliver-reversal"), "Late processor reversal delivered; re-evaluation queued");
    reversal.reload();
    if (out) [1500, 4000].forEach((ms) => setTimeout(() => { bridge.reload(); list.reload(); }, ms));
  }
  async function exportStatement(id: string) {
    await run(() => api.post("/v1/exports", { kind: "statement", params: { snapshot_id: id, view } }), "Redacted statement export queued (see Exports)");
  }

  return (
    <div className="split wide-right">
      <section className="panel">
        <h2>Statements</h2>
        {can("statements.publish") && (
          <form className="row" onSubmit={(e) => { e.preventDefault(); void publish(); }}>
            <Field label="New statement name">{(fid) => <input id={fid} value={name} onChange={(e) => setName(e.target.value)} placeholder="December 2026 close" />}</Field>
            <button className="primary" disabled={busy || name.trim().length < 3}>Publish now</button>
          </form>
        )}
        {demoPilot && (reversal.data?.delivered
          ? <div className="banner info small">Demo: the late processor reversal has been delivered. Select the published
              statement to see the change in its bridge; the statement itself is unchanged.</div>
          : <div className="banner info small">Demo: the processor reverses the $40 refund after the statement was published.
              {can("ingest") ? <button disabled={busy || reversal.loading || !reversal.data} onClick={() => void deliverReversal()}>Deliver late reversal</button>
                : <span className="muted"> An admin or integrator delivers it (it arrives as source evidence).</span>}</div>
        )}
        <Async r={list} what="statements" empty={(d) => d.items.length === 0}>
          {(d) => <ul className="plain selectable">{d.items.map((s) => (
            <li key={s.id}><button className={`link${current === s.id ? " strong" : ""}`} aria-pressed={current === s.id} onClick={() => { setSel(s.id); setRepro(null); }}>{s.name}</button>
              <div className="muted small">cutoff {dt(s.cutoff, me?.workspace?.timezone)} · by <Person id={s.created_by} me={me?.user?.id} /> · <code>{s.digest.slice(0, 12)}</code></div></li>))}</ul>}
        </Async>
      </section>
      <section className="panel">
        {!current ? <p className="muted">Publish a statement to compare it with later corrections.</p> : (
          <Async r={bridge} what="bridge">
            {(b) => (
              <>
                <h2>Original vs revised ({b.view})</h2>
                <div className="actions">
                  <button disabled={busy} onClick={() => void reproduce(b.snapshot)}>Reproduce original</button>
                  {can("exports.create") && <button disabled={busy} onClick={() => void exportStatement(b.snapshot)}>Export redacted CSV</button>}
                  {repro && <span role="status">{repro.matches ? <Badge tone="good">✓ reproduced exactly as of {repro.cutoff.slice(0, 19)}</Badge> : <Badge tone="bad">✕ does not reproduce</Badge>}</span>}
                </div>
                <table className="table compact">
                  <thead><tr><th /><th className="r">Handling cost</th><th className="r">Benefit</th><th className="r">Loss</th><th className="r">Net</th><th className="r">ROI</th></tr></thead>
                  <tbody>
                    <tr><th scope="row">Original (published)</th><td className="r"><Money v={b.original.handling_cost_known} /></td><td className="r"><Money v={b.original.benefit_known} /></td>
                      <td className="r"><Money v={b.original.loss_known} /></td><td className="r"><Money v={b.original.net} sign strong /></td><td className="r num">{pct(b.original.roi_pct, { sign: true })}</td></tr>
                    <tr><th scope="row">Revised (latest)</th><td className="r"><Money v={b.latest.handling_cost_known} /></td><td className="r"><Money v={b.latest.benefit_known} /></td>
                      <td className="r"><Money v={b.latest.loss_known} /></td><td className="r"><Money v={b.latest.net} sign strong /></td><td className="r num">{pct(b.latest.roi_pct, { sign: true })}</td></tr>
                  </tbody>
                </table>
                <p>Net change <Money v={b.net_delta} sign strong /> from {b.items.length} later postings. {b.reconciles === null ? "" : b.reconciles ? <Badge tone="good">✓ original + bridge = revised</Badge> : <Badge tone="bad">✕ bridge does not reconcile</Badge>}</p>
                {b.items.length === 0 ? <p className="muted">No corrections since this statement.</p> : (
                  <div className="table-wrap"><table className="table compact">
                    <caption>Corrections bridge</caption>
                    <thead><tr><th>Recorded</th><th>Transaction</th><th>Entry</th><th>Economic key</th><th>Cause</th><th className="r">Δ net</th></tr></thead>
                    <tbody>{b.items.map((i, k) => <tr key={k}><td className="small nowrap">{dt(i.recorded_at, me?.workspace?.timezone)}</td>
                      <td><Link to={`/transactions/${encodeURIComponent(i.transaction)}`}>{i.transaction}</Link></td><td>{i.entry_type}</td>
                      <td className="small"><code>{i.economic_key}</code></td><td className="small">{i.cause}{i.reason && ` — ${i.reason}`}</td>
                      <td className="r"><Money v={i.kind === "cost" || i.kind === "loss" ? (i.delta.startsWith("-") ? i.delta.slice(1) : "-" + i.delta) : i.delta} sign /></td></tr>)}</tbody>
                  </table></div>
                )}
              </>
            )}
          </Async>
        )}
      </section>
    </div>
  );
}

function Pools() {
  const { can } = useAuth();
  const r = useApi<{ items: Pool[] }>("/v1/finance/pools");
  const { busy, run } = useAction();
  const [form, setForm] = useState({ pool_ref: "", name: "", total: "", idle: "0", driver: "active_seconds", period_start: "", period_end: "", team: "" });
  async function allocate(id: string) {
    const out = await run(() => api.post(`/v1/finance/pools/${id}/allocate`), "Allocation run complete");
    if (out) r.reload();
  }
  async function create() {
    const out = await run(() => api.post("/v1/finance/pools", { ...form, currency: "USD", team: form.team || null,
      period_start: form.period_start + "T00:00:00Z", period_end: form.period_end + "T00:00:00Z" }), "Pool recorded; allocation queued");
    if (out) r.reload();
  }
  return (
    <>
      <Async r={r} what="pools" empty={(d) => d.items.length === 0}>
        {(d) => (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>Pool</th><th>Period</th><th>Driver</th><th className="r">Total</th><th className="r">Allocated</th><th className="r">Idle</th><th className="r">Unassigned</th><th className="r">Measured</th><th>Status</th><th /></tr></thead>
            <tbody>{d.items.map((p) => <tr key={p.id} className={p.status !== "active" ? "muted" : ""}>
              <td>{p.name}<div className="muted small">{p.pool_ref} v{p.version}{p.team && ` · ${p.team}`}</div></td>
              <td className="small nowrap">{p.period_start.slice(0, 10)} → {p.period_end.slice(0, 10)}</td><td className="small">{p.driver}</td>
              <td className="r"><Money v={p.total} c={p.currency} /></td><td className="r"><Money v={p.allocation?.allocated_total} /></td>
              <td className="r"><Money v={p.allocation?.idle ?? p.idle} /></td><td className="r"><Money v={p.allocation?.unassigned ?? p.unassigned} /></td>
              <td className="r num">{p.allocation ? `${p.allocation.measured_coverage}%` : "—"}</td>
              <td>{p.status}{p.allocation && (p.allocation.conserved ? <span className="ok-text small"> ✓ conserved</span> : <span className="warn-text small"> ▲ not conserved</span>)}</td>
              <td>{p.status === "active" && can("finance.manage") && <button className="small" disabled={busy} onClick={() => void allocate(p.id)}>Re-allocate</button>}</td>
            </tr>)}</tbody>
          </table></div>
        )}
      </Async>
      {can("finance.manage") && (
        <details className="panel"><summary>Record a pool or a corrected version</summary>
          <p className="hint">Recording a pool with an existing reference supersedes it and re-evaluates affected journeys. Idle capacity and unassigned residuals stay visible; they are never spread silently.</p>
          <div className="form-grid">
            {(["pool_ref", "name", "total", "idle", "team"] as const).map((k) => <Field key={k} label={k.replace("_", " ")}>{(fid) => <input id={fid} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} inputMode={k === "total" || k === "idle" ? "decimal" : undefined} />}</Field>)}
            <Field label="driver">{(fid) => <select id={fid} value={form.driver} onChange={(e) => setForm({ ...form, driver: e.target.value })}><option>active_seconds</option><option>transactions</option></select>}</Field>
            <Field label="period start">{(fid) => <input id={fid} type="date" value={form.period_start} onChange={(e) => setForm({ ...form, period_start: e.target.value })} />}</Field>
            <Field label="period end">{(fid) => <input id={fid} type="date" value={form.period_end} onChange={(e) => setForm({ ...form, period_end: e.target.value })} />}</Field>
          </div>
          <button className="primary" disabled={busy || !form.pool_ref || !form.total || !form.period_start || !form.period_end} onClick={() => void create()}>Record pool</button>
        </details>
      )}
    </>
  );
}

function Rates() {
  const { can, me } = useAuth();
  const r = useApi<{ items: { id: string; card_id: string; version: string; kind: string; currency: string; effective_from: string; scope: Record<string, unknown>; items: Record<string, Record<string, unknown>>; description: string | null; status: string; author_id: string; approved_by: string | null; masked: boolean; recorded_at: string }[] }>("/v1/rates");
  const { busy, run } = useAction();
  const [draft, setDraft] = useState("");
  async function approve(id: string) {
    const out = await run(() => api.post(`/v1/rates/${id}/approve`), "Rate card approved");
    if (out) r.reload();
  }
  async function submit() {
    let doc: unknown;
    try { doc = JSON.parse(draft); } catch { return void run(() => Promise.reject(new Error("Rate card must be valid JSON"))); }
    const out = await run(() => api.post("/v1/rates", { document: doc }), "Rate card drafted; another finance approver must approve it");
    if (out) { setDraft(""); r.reload(); }
  }
  return (
    <Async r={r} what="rate cards" empty={(d) => d.items.length === 0}>
      {(d) => (
        <>
          <table className="table">
            <thead><tr><th>Card</th><th>Kind</th><th>Version</th><th>Effective</th><th>Status</th><th>Author</th><th>Approved by</th><th /></tr></thead>
            <tbody>{d.items.map((x) => <tr key={x.id}><td>{x.card_id}{x.masked && <span className="muted small"> (labour rates hidden for your role)</span>}</td><td>{x.kind}</td><td>{x.version}</td><td className="small">{x.effective_from?.slice(0, 10)}</td>
              <td><Badge tone={x.status === "active" ? "good" : x.status === "pending_approval" ? "warn" : "neutral"}>{x.status}</Badge></td><td className="small"><Person id={x.author_id} /></td><td className="small"><Person id={x.approved_by} /></td>
              <td>{x.status === "pending_approval" && can("rates.manage") && (x.author_id === me?.user?.id ? <span className="muted small">your draft: needs another approver</span> :
                <button className="small" disabled={busy} onClick={() => void approve(x.id)}>Approve</button>)}
                <details><summary className="small">View</summary><JsonView value={{ card_id: x.card_id, version: x.version, kind: x.kind, currency: x.currency, effective_from: x.effective_from, scope: x.scope, items: x.items, description: x.description }} /></details></td></tr>)}</tbody>
          </table>
          {(can("rates.draft") || can("rates.manage")) && <details className="panel"><summary>Draft a new rate-card version (JSON)</summary>
            <Field label="Rate card document" hint="Copy an existing card from View, change rates and the version.">{(fid) => <textarea id={fid} rows={10} className="mono" value={draft} onChange={(e) => setDraft(e.target.value)} />}</Field>
            <button className="primary" disabled={busy || !draft.trim()} onClick={() => void submit()}>Submit for approval</button></details>}
        </>
      )}
    </Async>
  );
}

function Recon() {
  const { can } = useAuth();
  const r = useApi<{ items: { id: string; period: string; reference: string; source_total: string; ledger_total: string; difference: string; currency: string; status: string; detail: { explanation?: string | null; provider?: string | null } }[];
    pools: { pool: string; version: number; total: string; allocated: string | null; posted_to_ledger: string; unassigned: string; idle: string; status: string }[] }>("/v1/finance/reconciliations");
  const { busy, run } = useAction();
  const [f, setF] = useState({ reference: "", period: "2026-11", amount: "", provider: "" });
  async function submit() {
    const out = await run(() => api.post("/v1/finance/reconciliations", { ...f, currency: "USD", provider: f.provider || null }), "Invoice reconciled");
    if (out) r.reload();
  }
  return (
    <Async r={r} what="reconciliations">
      {(d) => (
        <>
          <h2>Invoice vs ledger</h2>
          {d.items.length === 0 ? <p className="muted">No invoices reconciled yet.</p> : (
            <table className="table"><thead><tr><th>Invoice</th><th>Period</th><th className="r">Invoice</th><th className="r">Ledger</th><th className="r">Difference</th><th>Status</th><th>Likely cause</th></tr></thead>
              <tbody>{d.items.map((x) => <tr key={x.id}><td>{x.reference}{x.detail.provider && <div className="muted small">{x.detail.provider}</div>}</td><td>{x.period}</td>
                <td className="r"><Money v={x.source_total} /></td><td className="r"><Money v={x.ledger_total} /></td><td className="r"><Money v={x.difference} sign /></td>
                <td>{x.status === "matched" ? <span className="ok-text">✓ matched</span> : <span className="warn-text">▲ {x.status}</span>}</td><td className="small">{x.detail.explanation ?? "—"}</td></tr>)}</tbody></table>
          )}
          {can("finance.manage") && <form className="row" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
            <Field label="Invoice reference">{(fid) => <input id={fid} value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} />}</Field>
            <Field label="Period (YYYY-MM)">{(fid) => <input id={fid} value={f.period} onChange={(e) => setF({ ...f, period: e.target.value })} />}</Field>
            <Field label="Amount (USD)">{(fid) => <input id={fid} inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} />}</Field>
            <Field label="Provider (optional)">{(fid) => <input id={fid} value={f.provider} onChange={(e) => setF({ ...f, provider: e.target.value })} placeholder="voicevendor" />}</Field>
            <button className="primary" disabled={busy || !f.reference || !f.amount}>Reconcile</button>
          </form>}
          <h2>Pools: allocated vs posted</h2>
          <table className="table compact"><thead><tr><th>Pool</th><th className="r">Total</th><th className="r">Allocated</th><th className="r">Posted to ledger</th><th className="r">Idle</th><th className="r">Unassigned</th><th>Status</th></tr></thead>
            <tbody>{d.pools.map((p) => <tr key={p.pool + p.version}><td>{p.pool} v{p.version}</td><td className="r"><Money v={p.total} /></td><td className="r"><Money v={p.allocated} /></td>
              <td className="r"><Money v={p.posted_to_ledger} /></td><td className="r"><Money v={p.idle} /></td><td className="r"><Money v={p.unassigned} /></td><td>{p.status}</td></tr>)}</tbody></table>
        </>
      )}
    </Async>
  );
}

export function Exports() {
  const r = useApi<{ items: Exp[] }>("/v1/exports");
  const { run } = useAction();
  return (
    <Async r={r} what="exports" empty={(d) => d.items.length === 0}>
      {(d) => (
        <>
          <button onClick={r.reload}>Refresh</button>
          <table className="table"><thead><tr><th>Created</th><th>Kind</th><th>Status</th><th className="r">Rows</th><th>SHA-256</th><th>Expires</th><th /></tr></thead>
            <tbody>{d.items.map((x) => <tr key={x.id}><td className="small nowrap">{dt(x.created_at)}</td><td>{x.kind}{x.redacted && <Badge tone="info">redacted</Badge>}</td><td>{x.status}</td>
              <td className="r num">{x.row_count ?? "—"}</td><td className="small"><code>{x.sha256?.slice(0, 16) ?? "—"}</code></td><td className="small">{dt(x.expires_at)}</td>
              <td>{x.status === "ready" && <button className="small" onClick={() => void run(() => api.download(`/v1/exports/${x.id}/download`, `${x.kind}-${x.id}.csv`))}>Download</button>}</td></tr>)}</tbody></table>
          <p className="hint">Exports exclude message text, rates you cannot see and personal identifiers. Spreadsheet formulas are neutralised. {money("0")} values are written as plain numbers.</p>
        </>
      )}
    </Async>
  );
}
