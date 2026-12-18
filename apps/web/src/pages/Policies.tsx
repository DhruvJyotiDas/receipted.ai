import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { useAuth } from "../auth";
import { dt, money } from "../format";
import { Async, Badge, Confirm, ErrorState, Field, JsonView, Money, Page, Tabs, useAction, useApi, Person } from "../ui";

interface Release { id: string; policy_id: string; version: string; kind: string; scope: Record<string, string>; status: string; digest: string; valid_from: string | null; valid_to: string | null;
  author_id: string; change_reason: string; monetary: boolean; approved_by: string | null; approved_at: string | null; fixtures_result: Report | null; impact: unknown;
  based_on: string | null; rollback_of: string | null; lock_version: number; created_at: string; document?: Record<string, unknown>; history?: Release[] }
function nextMinor(versions: string[]): string {
  const parsed = versions.map((v) => v.split(".").map((x) => parseInt(x, 10))).filter((p) => p.length === 3 && p.every(Number.isFinite));
  if (!parsed.length) return "";
  const [maj, min] = parsed.sort((a, b) => b[0] - a[0] || b[1] - a[1] || b[2] - a[2])[0];
  return `${maj}.${min + 1}.0`;
}
interface Report { valid: boolean; diagnostics: { path: string; message: string; severity: string }[]; warnings: string[];
  fixtures: { pack: string; name: string; passed: boolean; failures: string[] }[]; changes: { path: string; change: string; old?: unknown; new?: unknown }[]; monetary: boolean; current_release: string | null }
interface Effect { id: string; label: string; kind: string; basis: string; scope: string; amount?: string; [k: string]: unknown }

const STATUS_TONE: Record<string, "good" | "warn" | "neutral" | "bad" | "info"> = { active: "good", pending_approval: "warn", approved: "info", draft: "neutral", rejected: "bad", superseded: "neutral", scheduled: "info" };

export function Policies() {
  const [params, setParams] = useSearchParams();
  const list = useApi<{ items: Release[] }>("/v1/policies");
  const sel = params.get("release");
  const grouped = useMemo(() => {
    const g = new Map<string, Release[]>();
    for (const r of list.data?.items ?? []) g.set(r.policy_id, [...(g.get(r.policy_id) ?? []), r]);
    return [...g.entries()];
  }, [list.data]);
  return (
    <Page title="Policy studio" subtitle="Rules that decide outcomes and value. Monetary changes need an approver other than the author.">
      <div className="split wide-right">
        <section className="panel">
          <h2>Policies</h2>
          <Async r={list} what="policies" empty={(d) => d.items.length === 0}>
            {() => <ul className="plain selectable">{grouped.map(([pid, rels]) => <li key={pid}>
              <strong className="small">{pid}</strong>
              <ul className="plain">{rels.map((r) => <li key={r.id}><button className={`link${sel === r.id ? " strong" : ""}`} aria-pressed={sel === r.id} onClick={() => setParams({ release: r.id })}>v{r.version}</button>{" "}
                <Badge tone={STATUS_TONE[r.status] ?? "neutral"}>{r.status.replace("_", " ")}</Badge> {r.monetary && <span className="muted small">$</span>}</li>)}</ul></li>)}</ul>}
          </Async>
        </section>
        <section className="panel">{sel ? <Editor id={sel} onChange={list.reload} onSelect={(id) => setParams({ release: id })} /> : <p className="muted">Select a release to view, edit a draft or create a new version.</p>}</section>
      </div>
    </Page>
  );
}

function Editor({ id, onChange, onSelect }: { id: string; onChange: () => void; onSelect: (id: string) => void }) {
  const { me, can } = useAuth();
  const r = useApi<Release>(`/v1/policies/releases/${id}`);
  const diff = useApi<{ against: Release | null; changes: Report["changes"]; monetary: boolean }>(`/v1/policies/releases/${id}/diff`);
  const [tab, setTab] = useState("form");
  const [text, setText] = useState("");
  const [format, setFormat] = useState<"json" | "yaml">("json");
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [reason, setReason] = useState("");
  const [comment, setComment] = useState("");
  const [sim, setSim] = useState<{ baseline: Record<string, { net: string | null }>; scenario: Record<string, { net: string | null }>; changed_transactions: number; journeys: number; changes: { transaction: string; label_before: string | null; label_after: string | null; delta: string | null }[] } | null>(null);
  const [confirm, setConfirm] = useState<null | "activate" | "backfill">(null);
  const [newVersion, setNewVersion] = useState("");
  const { busy, run } = useAction();
  const rel = r.data;
  const editable = rel?.status === "draft" && can("policy.author");
  const doc = rel?.document;

  useEffect(() => { if (doc) setText(JSON.stringify(doc, null, 2)); setReport(null); setSim(null); setError(null); }, [doc]);
  // Suggest the next minor version after the highest one this policy has ever had (not after the selected one).
  const suggested = rel ? nextMinor([rel.version, ...(rel.history ?? []).map((h) => h.version)]) : "";
  useEffect(() => { setNewVersion(suggested); }, [rel?.id, suggested]);

  function parsed(): Record<string, unknown> | null {
    if (format === "yaml") return null;
    try { return JSON.parse(text); } catch (e) { setError(new ApiError(400, "invalid_json", `JSON parse error: ${(e as Error).message}`)); return null; }
  }
  function body() {
    if (format === "yaml") return { text, format: "yaml" };
    const d = parsed();
    return d ? { document: d } : null;
  }
  async function validate() {
    setError(null);
    const b = body(); if (!b) return;
    try { setReport(await api.post<Report>("/v1/policies/validate", b)); } catch (e) { setError(e as ApiError); }
  }
  async function saveDraft() {
    const b = body(); if (!b) return;
    const out = await run(() => api.put<Release>(`/v1/policies/releases/${id}`, { ...b, lock_version: rel?.lock_version, change_reason: reason || undefined }), "Draft saved");
    if (out) { r.reload(); onChange(); }
  }
  async function newDraft() {
    const d = parsed(); if (!d) return;
    const out = await run(() => api.post<Release>("/v1/policies/releases", { document: { ...d, version: newVersion || d.version }, change_reason: reason, based_on: id }), "New draft created");
    if (out) { onChange(); onSelect(out.id); }
  }
  async function lifecycle(action: string, payload: Record<string, unknown> = {}, ok = "Done") {
    const out = await run(() => api.post(`/v1/policies/releases/${id}/${action}`, { lock_version: rel?.lock_version, comment, ...payload }), ok);
    if (out) { r.reload(); diff.reload(); onChange(); setConfirm(null); }
  }
  async function simulate() {
    setError(null);
    try { setSim(await api.post("/v1/policies/simulate", { release_id: id })); } catch (e) { setError(e as ApiError); }
  }
  async function rollback() {
    const out = await run(() => api.post<Release>(`/v1/policies/releases/${id}/rollback`, { new_version: newVersion, change_reason: reason || `rollback to ${rel?.version}` }), "Rollback drafted; it needs approval like any change");
    if (out) { onChange(); onSelect(out.id); }
  }

  const effects = (doc?.effects as Effect[] | undefined) ?? [];
  function setEffectAmount(eid: string, amount: string) {
    const d = parsed(); if (!d) return;
    d.effects = (d.effects as Effect[]).map((e) => (e.id === eid ? { ...e, amount } : e));
    setText(JSON.stringify(d, null, 2));
  }
  const live = useMemo(() => { try { return JSON.parse(text) as Record<string, unknown>; } catch { return null; } }, [text]);

  return (
    <Async r={r} what="release">
      {(v) => (
        <>
          <h2>{v.policy_id} v{v.version} <Badge tone={STATUS_TONE[v.status] ?? "neutral"}>{v.status.replace("_", " ")}</Badge></h2>
          <p className="small muted">{v.kind} · scope {Object.entries(v.scope ?? {}).map(([k, x]) => `${k}=${x}`).join(", ") || "all"} · author {v.author_id === me?.user?.id ? "you" : <Person id={v.author_id} />}
            {v.approved_by && <> · approved by <Person id={v.approved_by} /> {dt(v.approved_at)}</>} · valid {v.valid_from ? dt(v.valid_from) : "—"} → {v.valid_to ? dt(v.valid_to) : "open"} · <code>{v.digest.slice(0, 12)}</code></p>
          <p className="small"><strong>Change reason:</strong> {v.change_reason}</p>
          <Tabs value={tab} onChange={setTab} tabs={[["form", "Form"], ["source", "JSON / YAML"], ["diff", `Diff (${diff.data?.changes.length ?? "…"})`], ["history", "History"]]} />
          {tab === "form" && (
            <>
              {effects.length === 0 ? <p className="muted">This layer defines no value effects. Use the JSON/YAML tab for rules and thresholds.</p> : (
                <table className="table compact"><caption>Value effects (monetary)</caption>
                  <thead><tr><th>Effect</th><th>Outcome</th><th>Basis</th><th>Scope</th><th className="r">Amount</th></tr></thead>
                  <tbody>{((live?.effects as Effect[] | undefined) ?? effects).map((e) => <tr key={e.id}><td><code>{e.id}</code></td><td>{e.label}</td><td>{e.basis}</td><td>{e.scope}</td>
                    <td className="r">{editable || can("policy.author") ? <input aria-label={`Amount for ${e.id}`} className="num narrow" inputMode="decimal" value={e.amount ?? ""} onChange={(ev) => setEffectAmount(e.id, ev.target.value)} disabled={e.basis === "observed" || e.amount === undefined} />
                      : <Money v={e.amount ?? null} />}</td></tr>)}</tbody></table>
              )}
              {Array.isArray(live?.rules) && <details><summary>Rules ({(live!.rules as unknown[]).length})</summary><JsonView value={live!.rules} /></details>}
            </>
          )}
          {tab === "source" && (
            <>
              <div className="row">
                <label>Format <select value={format} onChange={(e) => setFormat(e.target.value as "json" | "yaml")}><option value="json">JSON</option><option value="yaml">YAML (paste)</option></select></label>
                {format === "yaml" && <span className="hint">YAML is parsed on the server with a safe loader.</span>}
              </div>
              <label className="sr-only" htmlFor="pol-src">Policy source</label>
              <textarea id="pol-src" className="mono code" rows={22} value={text} onChange={(e) => setText(e.target.value)} readOnly={!can("policy.author")} spellCheck={false} />
            </>
          )}
          {tab === "diff" && <Async r={diff} what="diff">{(d) => <>
            <p className="small">Against {d.against ? `v${d.against.version} (${d.against.status})` : "nothing (new policy)"}. {d.monetary ? <Badge tone="warn">monetary change: independent approval required</Badge> : <Badge>non-monetary</Badge>}</p>
            <table className="table compact"><thead><tr><th>Path</th><th>Change</th><th>Old</th><th>New</th></tr></thead>
              <tbody>{d.changes.map((c, i) => <tr key={i}><td className="small"><code>{c.path}</code></td><td>{c.change}</td><td className="small"><code>{JSON.stringify(c.old)}</code></td><td className="small"><code>{JSON.stringify(c.new)}</code></td></tr>)}</tbody></table></>}</Async>}
          {tab === "history" && <ul className="plain small">{v.history?.map((h) => <li key={h.id}><button className="link" onClick={() => onSelect(h.id)}>v{h.version}</button> {h.status} · {h.author_id} · {dt(h.created_at)} — {h.change_reason}</li>)}</ul>}

          {error && <ErrorState error={error} />}
          {report && (
            <div className={`banner ${report.valid ? "good" : "bad"}`} role="status">
              <strong>{report.valid ? "✓ Valid" : "✕ Not valid"}</strong> · {report.fixtures.filter((f) => f.passed).length}/{report.fixtures.length} fixtures pass · {report.changes.length} changes{report.monetary && " · monetary"}
              {report.diagnostics.length > 0 && <ul>{report.diagnostics.map((d, i) => <li key={i}><code>{d.path}</code>: {d.message}</li>)}</ul>}
              {report.fixtures.filter((f) => !f.passed).map((f) => <div key={f.name} className="small">Fixture {f.pack}/{f.name}: {f.failures.join("; ")}</div>)}
              {report.warnings.map((w) => <div key={w} className="small">{w}</div>)}
            </div>
          )}
          {sim && <div className="panel inset">
            <h3>Simulation over stored evidence (no writes)</h3>
            <p className="small">{sim.journeys} journeys · {sim.changed_transactions} transactions change. Net (scenario basis): <Money v={sim.baseline.scenario.net} sign /> → <Money v={sim.scenario.scenario.net} sign strong /></p>
            <ul className="plain small">{sim.changes.slice(0, 10).map((c) => <li key={c.transaction}>{c.transaction}: {c.label_before} → {c.label_after} ({money(c.delta, "USD", { sign: true })})</li>)}</ul>
          </div>}

          <div className="act-box">
            <Field label="Change reason / comment">{(fid) => <input id={fid} value={reason} onChange={(e) => { setReason(e.target.value); setComment(e.target.value); }} />}</Field>
            <div className="actions wrap">
              <button onClick={() => void validate()}>Validate + run fixtures</button>
              {can("scenarios.manage") && <button onClick={() => void simulate()}>Simulate on history</button>}
              {editable && <button disabled={busy} onClick={() => void saveDraft()}>Save draft</button>}
              {editable && <button className="primary" disabled={busy} onClick={() => void lifecycle("submit", {}, "Submitted for approval")}>Submit for approval</button>}
              {v.status === "pending_approval" && (v.author_id === me?.user?.id ? <span className="muted small">You authored this; another approver must review it.</span> : can("policy.approve") && <>
                <button className="primary" disabled={busy} onClick={() => void lifecycle("approve", {}, "Approved")}>Approve</button>
                <button disabled={busy || !comment} onClick={() => void lifecycle("reject", {}, "Rejected")}>Reject</button></>)}
              {v.status === "approved" && <>
                <button className="primary" disabled={busy} onClick={() => setConfirm("activate")}>Activate from now</button>
                <button disabled={busy} onClick={() => setConfirm("backfill")}>Activate with backfill…</button></>}
            </div>
            {can("policy.author") && <div className="row">
              <Field label="New version number">{(fid) => <input id={fid} value={newVersion} onChange={(e) => setNewVersion(e.target.value)} placeholder={suggested} />}</Field>
              <button disabled={busy || !newVersion || reason.length < 5} onClick={() => void newDraft()}>Save as new draft</button>
              {(v.status === "superseded" || v.status === "active") && <button disabled={busy || !newVersion} onClick={() => void rollback()}>Roll back to this content</button>}
            </div>}
          </div>
          <Confirm open={confirm !== null} title={confirm === "backfill" ? "Activate with backfill" : "Activate release"} busy={busy} onCancel={() => setConfirm(null)}
            onConfirm={() => void lifecycle("activate", confirm === "backfill" ? { backfill: true, valid_from: v.valid_from } : {}, "Activated")}>
            {confirm === "backfill" ? <p>Re-evaluates historical transactions from the release's valid-from date. Changes appear as ledger corrections; published statements keep their original totals and show the change in their bridge. The author cannot run the backfill.</p>
              : <p>The release applies to evidence from now on. The previous release is superseded and remains in history.</p>}
          </Confirm>
        </>
      )}
    </Async>
  );
}
