import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { LABELS, dt, money } from "../format";
import { Async, Badge, Confirm, Field, JsonView, LabelBadge, Money, Page, Tabs, useAction, useApi, useFilterLink, Person } from "../ui";

interface Ev { id: string; type: string; source: string; source_event_id: string; occurred_at: string; received_at: string; actor_type: string | null;
  actor_role: string | null; channel: string | null; trust: string; final: boolean; objects: Record<string, unknown>; data: Record<string, unknown>;
  trace_ref: string | null; evidence_uri: string | null; status: string; receipt_id: string | null; transaction_ref: string | null }
interface Cost { cost_type: string; description: string; amount: string; currency: string; quantity: string | null; unit: string | null; unit_price: string | null;
  provenance: string; rate_ref: string | null; evidence_ids: string[]; economic_key: string; explanatory: boolean; note: string | null }
interface Effect { key: string; effect_id: string; kind: string; basis: string; amount: string | null; currency: string; status: string; provenance: { source?: string; rationale?: string } | string;
  attribution: string | null; evidence_ids: string[]; note: string | null }
interface Valuation { handling_cost: string | null; benefit: string; loss: string; net: string | null; complete: boolean; reason: string | null }
export interface Explain {
  transaction: { id: string; ref: string; journey: string; journey_id: string; task_type: string; channel: string; team: string | null; started_at: string;
    ended_at: string | null; end_reason: string | null; actor_types: string[]; state: string; label: string | null; policy_release: string | null; policy_digest: string | null; release: string | null };
  decision: null | { revision: number; label: string | null; state: string; chosen_rule: string | null; matched_rules: string[]; flags: string[]; reason: string;
    evidence_ids: string[]; confidence_basis: string | null; method: string; pending_reason: string | null; policy_release: string | null; recorded_at: string;
    facts: Record<string, unknown>; fact_evidence: Record<string, string[]> };
  history: { revision: number; label: string | null; state: string; reason: string; recorded_at: string; method: string }[];
  costs: Cost[]; cost_by_type: Record<string, string>;
  allocation: { pool: string; pool_name: string | null; method: string; amount: string; weight: string | null; distributable: string; idle: string; unassigned: string; driver: string | null; total_weight: string }[];
  effects: Effect[]; valuations: Record<string, Valuation>; formula: Record<string, string>; timeline: Ev[];
  postings: { id: string; economic_key: string; revision: number; entry_type: string; kind: string; cost_type: string | null; basis: string | null; amount: string; currency: string; recorded_at: string; cause: string; reason: string | null; reverses: string | null }[];
  reviews: { id: string; kind: string; status: string; reason: string; created_at: string; resolved_at: string | null }[];
  corrections: { id: string; label: string; reason: string; decided_by: string; approved_by: string | null; active: boolean; created_at: string }[];
  traces: string[]; rates_masked: boolean;
}

export function Receipt() {
  const { id = "" } = useParams();
  const { me, can } = useAuth();
  const nav = useNavigate();
  const link = useFilterLink();
  const r = useApi<Explain>(`/v1/transactions/${encodeURIComponent(id)}/explain`);
  const [tab, setTab] = useState("receipt");
  const [source, setSource] = useState<Ev | null>(null);
  const [dispute, setDispute] = useState(false);
  const [reason, setReason] = useState("");
  const [proposed, setProposed] = useState("");
  const { busy, run } = useAction();
  const tz = me?.workspace?.timezone;

  async function submitDispute() {
    const out = await run(() => api.post<{ review_id: string }>(`/v1/transactions/${encodeURIComponent(id)}/disputes`,
      { reason, proposed_label: proposed || null }), "Dispute filed and sent to the review queue");
    if (out) {
      setDispute(false);
      setReason("");
      r.reload();
    }
  }

  return (
    <Async r={r} what="receipt">
      {(d) => {
        const t = d.transaction;
        const dec = d.decision;
        const ownEvents = new Set(dec?.evidence_ids ?? []);
        return (
          <Page title={`Transaction ${t.ref}`}
            subtitle={<>{t.task_type} · {t.channel} · {t.team ?? "no team"} · journey <Link to={link(`/journeys/${encodeURIComponent(t.journey)}`)}>{t.journey}</Link> · started {dt(t.started_at, tz)}</>}
            actions={<>
              <button onClick={() => nav(-1)}>← Back</button>
              {can("read") && <button onClick={() => setDispute(true)} disabled={t.state === "disputed"}>{t.state === "disputed" ? "Dispute open" : "Dispute this result"}</button>}
            </>}>
            <div className="receipt-head">
              <div><span className="muted small">Outcome</span><div><LabelBadge label={t.label} /> <span className="muted">{t.state}</span></div></div>
              <div><span className="muted small">Rule</span><div><code>{dec?.chosen_rule ?? "—"}</code></div></div>
              <div><span className="muted small">Evidence basis</span><div>{dec?.confidence_basis ?? "—"}</div></div>
              <div><span className="muted small">Policy</span><div className="small">{t.policy_release ?? "—"}</div></div>
              <div><span className="muted small">Release</span><div className="small">{t.release ?? "—"}</div></div>
            </div>
            {dec && <p className="reason"><strong>Why:</strong> {dec.reason}{dec.pending_reason && <> · <em>pending: {dec.pending_reason}</em></>}</p>}
            {d.reviews.some((x) => x.status !== "resolved" && x.status !== "dismissed") && (
              <div className="banner warn" role="status">An open review covers this transaction. <Link to="/reviews">Open the review queue</Link>.</div>
            )}
            <Tabs value={tab} onChange={setTab} tabs={[["receipt", "Receipt"], ["timeline", `Evidence timeline (${d.timeline.length})`], ["ledger", `Ledger (${d.postings.length})`], ["history", `History & corrections (${d.history.length})`]]} />

            {tab === "receipt" && (
              <div className="grid2">
                <section className="panel">
                  <h2>Value by evidence basis</h2>
                  <table className="table compact">
                    <thead><tr><th>Basis</th><th className="r">Cost</th><th className="r">Benefit</th><th className="r">Loss</th><th className="r">Net</th></tr></thead>
                    <tbody>{(["observed", "modelled", "scenario"] as const).map((v) => {
                      const x = d.valuations[v];
                      return x ? <tr key={v}><th scope="row">{v}</th><td className="r"><Money v={x.handling_cost} /></td><td className="r"><Money v={x.benefit} /></td>
                        <td className="r"><Money v={x.loss} /></td><td className="r">{x.net === null ? <span className="muted small">{x.reason}</span> : <Money v={x.net} sign strong />}</td></tr> : null;
                    })}</tbody>
                  </table>
                  <p className="muted small">Net = {d.formula.net_value}; handling cost = {d.formula.handling_cost}.</p>
                  <h3>Value effects</h3>
                  {d.effects.length === 0 ? <p className="muted">No value effects (no benefit or loss attributed).</p> : (
                    <table className="table compact"><thead><tr><th>Effect</th><th>Basis</th><th>Kind</th><th className="r">Amount</th><th>Source</th></tr></thead>
                      <tbody>{d.effects.map((e) => <tr key={e.key}><td>{e.effect_id}{e.note && <div className="muted small">{e.note}</div>}</td><td>{e.basis}</td><td>{e.kind}</td>
                        <td className="r">{e.amount === null || e.amount === undefined ? <span className="muted" title="No amount: the evidence for it is missing">—</span> : <Money v={e.kind === "loss" ? "-" + e.amount : e.amount} sign />}</td><td className="small">{typeof e.provenance === "string" ? e.provenance : e.provenance.source}{e.attribution && <> · {e.attribution}</>}{typeof e.provenance !== "string" && e.provenance.rationale && <div className="muted">{e.provenance.rationale}</div>}</td></tr>)}</tbody></table>
                  )}
                </section>
                <section className="panel">
                  <h2>Handling cost: quantities × rates</h2>
                  {d.rates_masked && <p className="banner info small">Labour rates are hidden for your role; amounts are shown.</p>}
                  <table className="table compact">
                    <thead><tr><th>Item</th><th className="r">Quantity</th><th className="r">Rate</th><th className="r">Amount</th></tr></thead>
                    <tbody>{d.costs.map((c) => (
                      <tr key={c.economic_key} className={c.explanatory ? "muted" : ""}>
                        <td>{c.description}<div className="muted small">{c.cost_type} · {c.provenance}{c.rate_ref && <> · {c.rate_ref}</>}{c.explanatory && " · explanatory, not added"}</div></td>
                        <td className="r num">{c.quantity ?? "—"} {c.unit ?? ""}</td>
                        <td className="r num">{c.unit_price === null ? "—" : c.unit_price === "masked" ? "🔒" : money(c.unit_price, c.currency).replace(/\.(\d\d)$/, ".$1")}</td>
                        <td className="r"><Money v={c.amount} c={c.currency} /></td>
                      </tr>))}
                    </tbody>
                    <tfoot><tr><th colSpan={3}>By type: {Object.entries(d.cost_by_type).map(([k, v]) => `${k} ${money(v)}`).join(" · ")}</th><td /></tr></tfoot>
                  </table>
                  {d.allocation.length > 0 && <>
                    <h3>Shared-cost allocation</h3>
                    {d.allocation.map((a) => (
                      <p key={a.pool} className="small">
                        Pool <strong>{a.pool_name ?? a.pool}</strong> ({a.method}{a.driver && `, driver ${a.driver}`}): distributable {money(a.distributable)}
                        {a.weight && <> × weight {a.weight} ÷ {a.total_weight}</>} = <strong>{money(a.amount)}</strong>. Idle {money(a.idle)}, unassigned {money(a.unassigned)} stay visible in the pool.
                      </p>))}
                  </>}
                  <h3>Triggered rules and facts</h3>
                  <p className="small">Matched: {dec?.matched_rules.join(", ") || "—"} · Flags: {dec?.flags.join(", ") || "none"}</p>
                  <details><summary>Facts used ({Object.keys(dec?.facts ?? {}).length})</summary><JsonView value={dec?.facts} /></details>
                  {d.traces.length > 0 && <p className="small">Linked traces: {d.traces.map((x) => <code key={x}>{x} </code>)}</p>}
                </section>
              </div>
            )}

            {tab === "timeline" && (
              <div className="split">
                <ol className="timeline" aria-label="Evidence timeline">
                  {d.timeline.map((e) => (
                    <li key={e.id} className={`${e.transaction_ref && e.transaction_ref !== t.ref ? "other" : ""}${ownEvents.has(e.id) ? " cited" : ""}`}>
                      <button className="tl-item" onClick={() => setSource(e)} aria-pressed={source?.id === e.id}>
                        <span className="tl-time num">{dt(e.occurred_at, tz)}</span>
                        <span className="tl-type"><code>{e.type}</code> {ownEvents.has(e.id) && <Badge tone="info">cited</Badge>} {e.trust !== "reported" && <Badge tone={e.trust === "authoritative" ? "good" : "neutral"}>{e.trust}</Badge>}</span>
                        <span className="tl-meta muted small">{e.source} · {e.actor_type ?? ""} {e.actor_role ?? ""} · {e.transaction_ref ?? "journey"}</span>
                        {typeof e.data.text === "string" && <span className="tl-text">“{e.data.text}”</span>}
                      </button>
                    </li>))}
                </ol>
                <aside className="panel source" aria-live="polite">
                  {source ? <>
                    <h2>Source record</h2>
                    <dl className="kv small">
                      <dt>Source</dt><dd>{source.source}</dd><dt>Source event ID</dt><dd><code>{source.source_event_id}</code></dd>
                      <dt>Occurred</dt><dd>{dt(source.occurred_at, tz)}</dd><dt>Received</dt><dd>{dt(source.received_at, tz)}</dd>
                      <dt>Trust</dt><dd>{source.trust}</dd><dt>Receipt</dt><dd><code>{source.receipt_id ?? "—"}</code></dd>
                      {source.trace_ref && <><dt>Trace</dt><dd><code>{source.trace_ref}</code></dd></>}
                      {source.evidence_uri && <><dt>Evidence</dt><dd><code>{source.evidence_uri}</code></dd></>}
                    </dl>
                    <h3>Objects</h3><JsonView value={source.objects} />
                    <h3>Data</h3><JsonView value={source.data} />
                  </> : <p className="muted">Select an event to open its source record.</p>}
                </aside>
              </div>
            )}

            {tab === "ledger" && (
              <div className="table-wrap"><table className="table compact">
                <caption>Append-only postings. Corrections add a reversal and a replacement; nothing is edited in place.</caption>
                <thead><tr><th>Recorded</th><th>Economic key</th><th>Rev</th><th>Entry</th><th>Kind</th><th>Basis</th><th className="r">Amount</th><th>Cause</th></tr></thead>
                <tbody>{d.postings.map((p) => <tr key={p.id} className={p.entry_type === "reversal" ? "rev" : ""}>
                  <td className="nowrap small">{dt(p.recorded_at, tz)}</td><td className="small"><code>{p.economic_key}</code></td><td className="num">{p.revision}</td>
                  <td>{p.entry_type}</td><td>{p.kind}{p.cost_type && ` · ${p.cost_type}`}</td><td>{p.basis ?? "—"}</td>
                  <td className="r"><Money v={p.amount} c={p.currency} sign /></td><td className="small">{p.cause}{p.reason && ` — ${p.reason}`}</td></tr>)}</tbody>
              </table></div>
            )}

            {tab === "history" && (
              <div className="grid2">
                <section className="panel">
                  <h2>Decision history</h2>
                  <ol className="history">{d.history.map((h) => <li key={h.revision}>
                    <span className="num">r{h.revision}</span> <LabelBadge label={h.label} /> <span className="muted small">{h.state} · {h.method} · {dt(h.recorded_at, tz)}</span>
                    <div className="small">{h.reason}</div></li>)}</ol>
                </section>
                <section className="panel">
                  <h2>Reviews and corrections</h2>
                  {d.reviews.length === 0 && d.corrections.length === 0 && <p className="muted">No disputes or corrections.</p>}
                  <ul className="plain">{d.reviews.map((x) => <li key={x.id}><Badge>{x.kind}</Badge> {x.status} — {x.reason} <span className="muted small">{dt(x.created_at, tz)}</span></li>)}</ul>
                  <ul className="plain">{d.corrections.map((x) => <li key={x.id}>
                    <Badge tone={x.active ? "good" : "neutral"}>{x.active ? "active" : "revoked"}</Badge> corrected to <strong>{LABELS[x.label] ?? x.label}</strong> — {x.reason}
                    <span className="muted small"> by <Person id={x.decided_by} />{x.approved_by && <>, approved by <Person id={x.approved_by} /></>}</span></li>)}</ul>
                </section>
              </div>
            )}

            <Confirm open={dispute} title="Dispute this result" confirmLabel="File dispute" busy={busy || reason.trim().length < 5}
              onCancel={() => setDispute(false)} onConfirm={() => void submitDispute()}>
              <p className="small">A reviewer other than you will decide. The current label stays until then and is marked disputed.</p>
              <Field label="What is wrong? (required)">{(fid) => <textarea id={fid} rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />}</Field>
              <Field label="Proposed outcome (optional)">{(fid) => (
                <select id={fid} value={proposed} onChange={(e) => setProposed(e.target.value)}>
                  <option value="">—</option>{["success", "wrong", "errored", "looped", "no_answer"].map((l) => <option key={l} value={l}>{LABELS[l]}</option>)}
                </select>)}</Field>
            </Confirm>
          </Page>
        );
      }}
    </Async>
  );
}
