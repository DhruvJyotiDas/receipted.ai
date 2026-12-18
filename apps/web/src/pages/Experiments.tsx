import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { dt, num } from "../format";
import { Async, Badge, Field, Money, Page, useAction, useApi, Person } from "../ui";

interface Exp { id: string; name: string; hypothesis: string; status: string; design: string; variants: string[]; maturity_days: number; decision: string | null;
  guardrails: { metric?: string; limit?: string }[]; linked_release: string | null; created_by: string; created_at: string }
interface Results {
  experiment: Exp; view: string; interpretation: string; immature_excluded: number;
  variants: { variant: string; assigned: number; mature: number; evaluated_journeys: number; complete_journeys: number; success_rate: string | null;
    cost_per_success: string | null; mean_net_per_journey: string | null; total_handling_cost: string; case_mix?: Record<string, number> }[];
  comparison: { variant: string; versus: string; difference: string | null; low?: string; high?: string; note?: string }[];
  guardrails: { metric: string | null; limit: string | null; status: string }[];
}
const DESIGN_HELP: Record<string, string> = {
  randomized: "Randomised: variants assigned by hash. Differences estimate an experimental effect.",
  observational: "Observational: variants recorded as they happened. Differences are descriptive and may reflect case mix.",
  repricing: "Hypothetical repricing: the same evidence valued under different assumptions. No live intervention.",
};

export function Experiments() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const list = useApi<{ items: Exp[] }>("/v1/experiments");
  const sel = params.get("exp") ?? list.data?.items[0]?.id ?? null;
  const view = params.get("view") || "scenario";
  const res = useApi<Results>(sel ? `/v1/experiments/${sel}/results?view=${view}` : null);
  const { busy, run } = useAction();
  const [form, setForm] = useState({ name: "", hypothesis: "", design: "randomized", variants: "control,treatment", maturity_days: "7" });
  const [journeys, setJourneys] = useState("");
  const [decision, setDecision] = useState("");

  async function create() {
    const out = await run(() => api.post<Exp>("/v1/experiments", { ...form, variants: form.variants.split(",").map((s) => s.trim()).filter(Boolean), maturity_days: Number(form.maturity_days) }),
      "Experiment drafted. It does not change any live system; record assignments from your own rollout.");
    if (out) { list.reload(); setParams({ exp: out.id }); }
  }
  async function status(s: string) {
    const out = await run(() => api.post(`/v1/experiments/${sel}/status`, { status: s, decision: decision || undefined }), `Experiment ${s}`);
    if (out) { list.reload(); res.reload(); }
  }
  async function assign() {
    const refs = journeys.split(/[\s,]+/).filter(Boolean);
    const out = await run(() => api.post<{ assignments: unknown[] }>(`/v1/experiments/${sel}/assignments`, { journeys: refs }), `${refs.length} journeys recorded`);
    if (out) { setJourneys(""); res.reload(); }
  }

  return (
    <Page title="Experiments" subtitle="Record cohorts and assignments, then compare net value per eligible journey with uncertainty. Nothing here runs a live intervention.">
      <div className="split wide-right">
        <section className="panel">
          <h2>Experiments</h2>
          <Async r={list} what="experiments" empty={(d) => d.items.length === 0}>
            {(d) => <ul className="plain selectable">{d.items.map((e) => <li key={e.id}>
              <button className={`link${sel === e.id ? " strong" : ""}`} aria-pressed={sel === e.id} onClick={() => setParams({ exp: e.id })}>{e.name}</button>
              <div className="small"><Badge>{e.design}</Badge> <Badge tone={e.status === "decided" ? "good" : "neutral"}>{e.status}</Badge></div></li>)}</ul>}
          </Async>
          {can("experiments.manage") && <details><summary>New experiment</summary>
            <Field label="Name">{(fid) => <input id={fid} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />}</Field>
            <Field label="Hypothesis">{(fid) => <textarea id={fid} rows={2} value={form.hypothesis} onChange={(e) => setForm({ ...form, hypothesis: e.target.value })} />}</Field>
            <Field label="Design" hint={DESIGN_HELP[form.design]}>{(fid) => <select id={fid} value={form.design} onChange={(e) => setForm({ ...form, design: e.target.value })}>
              <option value="randomized">randomized</option><option value="observational">observational</option><option value="repricing">repricing</option></select>}</Field>
            <Field label="Variants (comma separated, first is control)">{(fid) => <input id={fid} value={form.variants} onChange={(e) => setForm({ ...form, variants: e.target.value })} />}</Field>
            <Field label="Follow-up maturity (days)">{(fid) => <input id={fid} type="number" min={0} max={365} value={form.maturity_days} onChange={(e) => setForm({ ...form, maturity_days: e.target.value })} />}</Field>
            <button className="primary" disabled={busy || form.name.length < 3} onClick={() => void create()}>Create draft</button>
          </details>}
        </section>
        <section className="panel">
          {!sel ? <p className="muted">Create or select an experiment.</p> : (
            <Async r={res} what="results">
              {(r) => (
                <>
                  <h2>{r.experiment.name}</h2>
                  <p className="small">{r.experiment.hypothesis}</p>
                  <p className="banner info small">{DESIGN_HELP[r.experiment.design]} {r.interpretation}</p>
                  <div className="table-wrap"><table className="table">
                    <caption>Per variant ({r.view} basis). Immature journeys excluded: {r.immature_excluded}.</caption>
                    <thead><tr><th>Variant</th><th className="r">Assigned</th><th className="r">Mature</th><th className="r">Complete</th><th className="r">Success</th><th className="r">Cost / success</th><th className="r">Mean net / journey</th><th className="r">Handling cost</th></tr></thead>
                    <tbody>{r.variants.map((v) => <tr key={v.variant}><th scope="row">{v.variant}</th><td className="r num">{num(v.assigned)}</td><td className="r num">{num(v.mature)}</td>
                      <td className="r num">{num(v.complete_journeys)}</td><td className="r num">{v.success_rate ?? "—"}%</td><td className="r"><Money v={v.cost_per_success} /></td>
                      <td className="r"><Money v={v.mean_net_per_journey} sign /></td><td className="r"><Money v={v.total_handling_cost} /></td></tr>)}</tbody>
                  </table></div>
                  <h3>Difference in mean net per journey (95% interval, Welch)</h3>
                  <ul className="plain">{r.comparison.map((c) => <li key={c.variant}>
                    <strong>{c.variant}</strong> vs {c.versus}: {c.difference === null ? <span className="muted">{c.note}</span> : <>
                      <Money v={c.difference} sign strong /> <span className="muted">[{c.low} … {c.high}]</span>
                      {c.low && c.high && Number(c.low) <= 0 && Number(c.high) >= 0 && <Badge tone="warn">interval includes zero</Badge>}</>}</li>)}</ul>
                  <h3>Guardrails</h3>
                  {r.guardrails.length === 0 ? <p className="muted small">None recorded.</p> : <ul className="plain small">{r.guardrails.map((g, i) => <li key={i}>{g.metric ?? "?"} ≤ {g.limit ?? "?"}: {g.status}</li>)}</ul>}
                  {r.experiment.decision && <p><strong>Decision:</strong> {r.experiment.decision}</p>}
                  {can("experiments.manage") && r.experiment.status !== "decided" && <div className="act-box">
                    {["draft", "running"].includes(r.experiment.status) && <>
                      <Field label="Record assignments: journey references" hint={r.experiment.design === "randomized" ? "Variants are assigned by a stable hash of the journey." : "Variants are recorded from your rollout records."}>{(fid) =>
                        <textarea id={fid} rows={2} value={journeys} onChange={(e) => setJourneys(e.target.value)} placeholder="j_1, j_2, j_3" />}</Field>
                      <button disabled={busy || !journeys.trim()} onClick={() => void assign()}>Record</button>
                    </>}
                    <div className="actions wrap">
                      {r.experiment.status === "draft" && <button disabled={busy} onClick={() => void status("running")}>Mark running</button>}
                      {r.experiment.status !== "analysing" && <button disabled={busy} onClick={() => void status("analysing")}>Start analysis</button>}
                    </div>
                    <Field label="Decision and rationale">{(fid) => <textarea id={fid} rows={2} value={decision} onChange={(e) => setDecision(e.target.value)} />}</Field>
                    <button className="primary" disabled={busy || !decision.trim()} onClick={() => void status("decided")}>Record decision</button>
                  </div>}
                  <p className="muted small">Created by <Person id={list.data?.items.find((e) => e.id === r.experiment.id)?.created_by} /> {dt(list.data?.items.find((e) => e.id === r.experiment.id)?.created_at)}</p>
                </>
              )}
            </Async>
          )}
        </section>
      </div>
    </Page>
  );
}
