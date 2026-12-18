import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { LABELS, dt, money } from "../format";
import { Async, Badge, Field, JsonView, LabelBadge, Money, Page, Tabs, useAction, useApi, useFilterLink, Person } from "../ui";
import type { Explain } from "./Receipt";

interface Review {
  id: string; kind: string; status: string; reason: string; exposure: string | null; currency: string | null; assignee_id: string | null; created_by: string | null;
  detail: Record<string, unknown>; due_at: string | null; created_at: string; resolved_at: string | null; lock_version: number;
  transaction: { id: string; ref: string; label: string | null; state: string; channel: string; task_type: string } | null;
  decisions?: { id: string; reviewer_id: string; action: string; label: string | null; reason_code: string | null; comment: string; status: string; approved_by: string | null; created_at: string }[];
}
const OPEN = "open,assigned,deferred,evidence_requested,awaiting_second_approval";
const REASONS = ["evidence_contradicts_label", "processor_confirmed", "customer_confirmed", "rule_gap", "data_quality", "other"];

export function Reviews() {
  const [params, setParams] = useSearchParams();
  const { me, can } = useAuth();
  const status = params.get("status") || OPEN;
  const mine = params.get("assignee") === "me";
  const list = useApi<{ items: Review[]; total: number; open_by_kind: Record<string, number> }>(
    `/v1/reviews?status=${encodeURIComponent(status)}${mine ? "&assignee=me" : ""}&limit=100`);
  const sel = params.get("review");
  const set = (k: string, v: string | null) => { const p = new URLSearchParams(params); if (v) p.set(k, v); else p.delete(k); setParams(p); };
  return (
    <Page title="Review queue" subtitle="Ordered by economic exposure. Corrections above the threshold need a second approver.">
      <Tabs value={status === OPEN ? (mine ? "mine" : "open") : status} onChange={(v) => {
        const p = new URLSearchParams(params);
        p.delete("review");
        if (v === "mine") { p.set("assignee", "me"); p.delete("status"); } else { p.delete("assignee"); if (v === "open") p.delete("status"); else p.set("status", v); }
        setParams(p);
      }} tabs={[["open", "Open"], ["mine", "Assigned to me"], ["awaiting_second_approval", "Awaiting 2nd approval"], ["resolved,dismissed", "Closed"]]} />
      <div className="split wide-left">
        <Async r={list} what="reviews" empty={(d) => d.items.length === 0}>
          {(d) => (
            <div className="table-wrap"><table className="table">
              <caption className="sr-only">Reviews</caption>
              <thead><tr><th>Kind</th><th>Transaction</th><th>Current</th><th className="r">Exposure</th><th>Status</th><th>Assignee</th><th>Opened</th></tr></thead>
              <tbody>{d.items.map((r) => (
                <tr key={r.id} className={sel === r.id ? "sel" : ""}>
                  <td><button className="link" onClick={() => set("review", r.id)} aria-pressed={sel === r.id}>{r.kind}</button><div className="muted small">{r.reason.slice(0, 80)}</div></td>
                  <td>{r.transaction?.ref ?? "—"}<div className="muted small">{r.transaction?.channel}</div></td>
                  <td><LabelBadge label={r.transaction?.label} /></td>
                  <td className="r"><Money v={r.exposure} c={r.currency ?? "USD"} /></td>
                  <td><Badge tone={r.status === "awaiting_second_approval" ? "warn" : r.status === "resolved" ? "good" : "neutral"}>{r.status.replace(/_/g, " ")}</Badge></td>
                  <td className="small"><Person id={r.assignee_id} me={me?.user?.id} /></td>
                  <td className="small nowrap">{dt(r.created_at, me?.workspace?.timezone)}</td>
                </tr>))}</tbody>
            </table></div>
          )}
        </Async>
        {sel ? <ReviewDetail id={sel} canAct={can("review.act")} canApprove={can("review.approve")} onChange={list.reload} /> :
          <aside className="panel"><p className="muted">Select a review to see evidence, conflict and exposure.</p></aside>}
      </div>
    </Page>
  );
}

type Semantic = {
  model_run: string; method: string; model: string; status: string; suggested_label: string | null;
  reason_codes: string[]; evidence_ids: string[]; raw_score: string | null; calibrated: string | null; escalation: string;
};

function ReviewDetail({ id, canAct, canApprove, onChange }: { id: string; canAct: boolean; canApprove: boolean; onChange: () => void }) {
  const { me } = useAuth();
  const r = useApi<Review>(`/v1/reviews/${id}`);
  const tx = r.data?.transaction?.ref;
  const ex = useApi<Explain>(tx ? `/v1/transactions/${encodeURIComponent(tx)}/explain` : null);
  const link = useFilterLink();
  const [label, setLabel] = useState("");
  const [reason, setReason] = useState(REASONS[0]);
  const [comment, setComment] = useState("");
  const { busy, run } = useAction();

  async function act(action: string, extra: Record<string, unknown> = {}) {
    const out = await run(() => api.post<{ status: string }>(`/v1/reviews/${id}/decisions`, {
      action, comment, lock_version: r.data?.lock_version, ...extra }), `Review ${action.replace("_", " ")} recorded`);
    if (out) { setComment(""); r.reload(); ex.reload(); onChange(); }
  }
  async function approve(ok: boolean) {
    const out = await run(() => api.post(`/v1/reviews/${id}/approval`, { approve: ok, comment }), ok ? "Correction approved and applied" : "Correction rejected");
    if (out) { r.reload(); ex.reload(); onChange(); }
  }
  async function rerunModel() {
    const out = await run(() => api.post(`/v1/reviews/${id}/semantic`, {}), "Model review queued; refresh in a moment");
    if (out) r.reload();
  }
  async function revoke(adj: string) {
    const out = await run(() => api.post(`/v1/corrections/${adj}/revoke`, { reason: comment || "revoked by approver" }), "Correction revoked; transaction re-evaluated");
    if (out) { ex.reload(); onChange(); }
  }

  return (
    <aside className="panel review-detail" aria-label="Review detail">
      <Async r={r} what="review">
        {(v) => {
          const closed = v.status === "resolved" || v.status === "dismissed";
          const proposed = (v.detail?.proposed_label as string | undefined) ?? "";
          return (
            <>
              <h2>{v.kind} · <Badge>{v.status.replace(/_/g, " ")}</Badge></h2>
              <p>{v.reason}</p>
              <dl className="kv small">
                <dt>Exposure</dt><dd>{money(v.exposure, v.currency ?? "USD")}</dd>
                <dt>Transaction</dt><dd>{tx ? <Link to={link(`/transactions/${encodeURIComponent(tx)}`)}>{tx}</Link> : "—"}</dd>
                <dt>Opened by</dt><dd><Person id={v.created_by} fallback="system" /></dd>
                {proposed && <><dt>Proposed outcome</dt><dd>{LABELS[proposed] ?? proposed}</dd></>}
              </dl>
              {(() => {
                const sem = v.detail?.semantic as Semantic | undefined;
                if (v.kind === "audit") return <p className="hint">Random audit: no model suggestion is shown, so the sample stays blind.</p>;
                return (
                  <div className="act-box">
                    <h3>Model suggestion <Badge>advisory</Badge></h3>
                    {!sem ? <p className="small">No model review yet.</p> : <>
                      <p className="small">
                        {sem.suggested_label ? <>Suggests <LabelBadge label={sem.suggested_label} /> ({sem.reason_codes.join(", ").replace(/_/g, " ")})</> : <>No suggestion ({sem.status})</>}
                        {" · "}{sem.method} <code>{sem.model}</code>
                      </p>
                      <p className="small">Raw score {sem.raw_score ?? "—"} · calibrated confidence {sem.calibrated ?? "not calibrated"} · {sem.escalation}</p>
                      {sem.evidence_ids.length > 0 && <p className="small">Cited evidence: {sem.evidence_ids.map((e) => <code key={e}>{e} </code>)}</p>}
                    </>}
                    <p className="hint">Suggestions never change a label or the ledger. You decide; each run is stored for replay.</p>
                    {canAct && !closed && <button className="link small" disabled={busy} onClick={() => void rerunModel()}>Re-run model review</button>}
                  </div>
                );
              })()}
              {ex.data && <>
                <h3>Conflict</h3>
                <p className="small">Engine says <LabelBadge label={ex.data.decision?.label} />{ex.data.decision?.chosen_rule ? <> via rule <code>{ex.data.decision.chosen_rule}</code></> : null}: {ex.data.decision?.reason}</p>
                <details><summary>Evidence ({ex.data.timeline.filter((e) => e.transaction_ref === tx).length} events on this transaction)</summary>
                  <ul className="plain small">{ex.data.timeline.filter((e) => e.transaction_ref === tx).map((e) => <li key={e.id}><code>{e.type}</code> {e.source} {typeof e.data.text === "string" && `“${e.data.text}”`}</li>)}</ul>
                </details>
                {ex.data.corrections.length > 0 && <>
                  <h3>Correction history</h3>
                  <ul className="plain small">{ex.data.corrections.map((c) => <li key={c.id}>
                    <Badge tone={c.active ? "good" : "neutral"}>{c.active ? "active" : "revoked"}</Badge> → {LABELS[c.label] ?? c.label} by <Person id={c.decided_by} />{c.approved_by && <> (2nd: <Person id={c.approved_by} />)</>} — {c.reason}
                    {c.active && canApprove && <button className="link small" disabled={busy} onClick={() => void revoke(c.id)}> Revoke</button>}</li>)}</ul>
                </>}
              </>}
              {v.decisions && v.decisions.length > 0 && <details><summary>Review log ({v.decisions.length})</summary>
                <ul className="plain small">{v.decisions.map((d) => <li key={d.id}>{dt(d.created_at)} {d.reviewer_id}: {d.action}{d.label && ` → ${d.label}`} {d.comment}</li>)}</ul></details>}
              {!closed && canAct && v.status !== "awaiting_second_approval" && (
                <div className="act-box">
                  <h3>Decide</h3>
                  <Field label="Comment">{(fid) => <textarea id={fid} rows={2} value={comment} onChange={(e) => setComment(e.target.value)} />}</Field>
                  <div className="actions wrap">
                    <button disabled={busy} onClick={() => void act("assign", { assignee_id: me?.user?.id })}>Assign to me</button>
                    <button disabled={busy} onClick={() => void act("defer", { due_at: new Date(Date.now() + 2 * 86400e3).toISOString() })}>Defer 2 days</button>
                    <button disabled={busy} onClick={() => void act("request_evidence")}>Request evidence</button>
                    <button disabled={busy || !comment.trim()} onClick={() => void act("dismiss")} title="Needs a comment">Dismiss</button>
                    <button disabled={busy} onClick={() => void act("confirm")}>Confirm current label</button>
                  </div>
                  <div className="row">
                    <Field label="Correct outcome to">{(fid) => <select id={fid} value={label || proposed} onChange={(e) => setLabel(e.target.value)}>
                      <option value="">—</option>{["success", "wrong", "errored", "looped", "no_answer"].map((l) => <option key={l} value={l}>{LABELS[l]}</option>)}</select>}</Field>
                    <Field label="Reason code">{(fid) => <select id={fid} value={reason} onChange={(e) => setReason(e.target.value)}>{REASONS.map((x) => <option key={x}>{x}</option>)}</select>}</Field>
                  </div>
                  <button className="primary" disabled={busy || !(label || proposed)} onClick={() => void act("adjudicate", { label: label || proposed, reason_code: reason })}>Apply correction</button>
                  <p className="hint">Corrections add reversal and replacement postings. Published statements are never edited; they show the change in their bridge.</p>
                </div>
              )}
              {v.status === "awaiting_second_approval" && (canApprove ? (
                <div className="act-box">
                  <h3>Second approval</h3>
                  <p className="small">Proposed by {v.decisions?.slice(-1)[0]?.reviewer_id}: → <strong>{v.decisions?.slice(-1)[0]?.label}</strong>. You cannot approve your own proposal.</p>
                  <Field label="Comment">{(fid) => <textarea id={fid} rows={2} value={comment} onChange={(e) => setComment(e.target.value)} />}</Field>
                  <div className="actions"><button className="primary" disabled={busy} onClick={() => void approve(true)}>Approve</button><button disabled={busy} onClick={() => void approve(false)}>Reject</button></div>
                </div>) : <p className="banner info small">Waiting for a second approver.</p>)}
              {!canAct && !closed && <p className="banner info small">🔒 Your role can view reviews but not decide them.</p>}
              <details><summary>Raw detail</summary><JsonView value={v.detail} /></details>
            </>
          );
        }}
      </Async>
    </aside>
  );
}
