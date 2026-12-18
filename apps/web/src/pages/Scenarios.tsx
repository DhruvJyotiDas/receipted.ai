import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { useAuth } from "../auth";
import { LABELS, dt, money, pct } from "../format";
import type { Totals } from "./Overview";
import { Async, Badge, ErrorState, Field, LabelBadge, Money, Page, useAction, useApi, useFilterLink, Person } from "../ui";

interface EffectDef { id: string; label: string; kind: string; basis: string; scope: string; amount: string; description?: string }
interface Result {
  overrides: unknown; journeys: number; truncated: boolean; transactions: number; baseline: Record<string, Totals>; scenario: Record<string, Totals>;
  changes: { transaction: string; label_before: string | null; label_after: string | null; net_before: string | null; net_after: string | null; delta: string | null }[];
  changed_transactions: number; warnings: string[]; computed_at: string; writes: string; original_effect_amounts: Record<string, string>; scenario_id?: string;
}

/** Scenario lab: change assumed penalties / modelled values over stored evidence. Results come from the server engine. */
export function Scenarios() {
  const { me, can } = useAuth();
  const [params] = useSearchParams();
  const pilot = me?.workspace?.kind === "pilot";
  const [journey, setJourney] = useState(params.get("journey") ?? (pilot ? "j_17" : ""));
  const tasks = useApi<{ groups: { group: string; transactions: number }[] }>("/v1/operations?by=task_type");
  const [taskTypeSel, setTaskType] = useState("");
  const taskType = taskTypeSel || tasks.data?.groups.slice().sort((a, b) => b.transactions - a.transactions)[0]?.group || "";
  const policy = useApi<{ policy: { effects?: EffectDef[] } }>(taskType ? `/v1/policies/effective?task_type=${encodeURIComponent(taskType)}` : null);
  const effects = useMemo(() => (policy.data?.policy.effects ?? []).filter((e) => e.basis !== "observed"), [policy.data]);
  const [values, setValues] = useState<Record<string, string>>({});
  const [disabled, setDisabled] = useState<Record<string, boolean>>({});
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [name, setName] = useState("");
  const { busy, run } = useAction();
  const saved = useApi<{ items: { id: string; name: string; overrides: { overrides: unknown; journey: string | null }; result: { scenario: Record<string, Totals>; baseline: Record<string, Totals>; changed_transactions: number }; created_by: string; created_at: string }[] }>("/v1/scenarios");
  const link = useFilterLink();
  const friction = effects.find((e) => e.id === "friction_loop");
  const penalty = values.friction_loop ?? friction?.amount ?? "1.00";

  useEffect(() => {
    if (effects.length && Object.keys(values).length === 0) setValues(Object.fromEntries(effects.map((e) => [e.id, e.amount])));
  }, [effects, values]);

  function overrides() {
    const out: Record<string, { amount?: string; disabled?: boolean }> = {};
    for (const e of effects) {
      if (disabled[e.id]) out[e.id] = { disabled: true };
      else if (values[e.id] !== undefined && values[e.id] !== e.amount) out[e.id] = { amount: values[e.id] };
    }
    return { effects: out };
  }

  async function execute(save = false, override?: Record<string, string>) {
    setError(null);
    const ov = override ? { effects: Object.fromEntries(Object.entries(override).map(([k, v]) => [k, { amount: v }])) } : overrides();
    try {
      const r = await api.post<Result>("/v1/scenarios:run", { overrides: ov, journey: journey || null, task_type: taskType || null, save, name: save ? name : undefined });
      setResult(r);
      if (save) saved.reload();
    } catch (e) {
      setError(e as ApiError);
    }
  }

  const view = "scenario";
  return (
    <Page title="Scenario lab" subtitle="Change assumptions and see what would change. Scenarios never modify the ledger or published statements.">
      {!can("scenarios.manage") && <div className="banner info">🔒 Your role can view saved scenarios but not run new ones.</div>}
      <div className="split">
        <section className="panel">
          <h2>Assumptions</h2>
          <div className="row">
            <Field label="Journey (blank = all in scope)">{(fid) => <input id={fid} value={journey} onChange={(e) => setJourney(e.target.value)} placeholder="j_17" />}</Field>
            <Field label="Task type">{(fid) => <select id={fid} value={taskType} onChange={(e) => { setTaskType(e.target.value); setValues({}); }}>{tasks.data?.groups.map((g) => <option key={g.group} value={g.group}>{g.group} ({g.transactions})</option>)}</select>}</Field>
          </div>
          {policy.error && <ErrorState error={policy.error} />}
          {friction && (
            <div className="slider">
              <label htmlFor="pen">Loop friction penalty per looped transaction: <strong className="num">{money(penalty)}</strong> <span className="muted small">(policy {money(friction.amount)})</span></label>
              <input id="pen" type="range" min="0" max="10" step="0.5" value={Number(penalty)} disabled={!can("scenarios.manage")}
                onChange={(e) => setValues({ ...values, friction_loop: Number(e.target.value).toFixed(2) })} onPointerUp={() => void execute()} onKeyUp={() => void execute()}
                aria-valuetext={money(penalty)} />
              <div className="actions wrap">
                {["0.50", "1.00", "10.00"].map((v) => <button key={v} className="small" disabled={!can("scenarios.manage")} onClick={() => { setValues({ ...values, friction_loop: v }); void execute(false, { ...values, friction_loop: v }); }}>{money(v)}</button>)}
                <span className="muted small">Sensitivity examples from the pilot</span>
              </div>
            </div>
          )}
          <table className="table compact">
            <caption>Modelled and scenario value effects (observed effects come from evidence and cannot be changed)</caption>
            <thead><tr><th>Effect</th><th>Applies to</th><th>Basis</th><th className="r">Policy</th><th>Scenario amount</th><th>Off</th></tr></thead>
            <tbody>{effects.map((e) => <tr key={e.id}>
              <td><code>{e.id}</code><div className="muted small">{e.kind}{e.description ? ` · ${e.description}` : ""}</div></td><td>{LABELS[e.label] ?? e.label} · {e.scope}</td><td>{e.basis}</td>
              <td className="r num">{money(e.amount)}</td>
              <td><input aria-label={`Scenario amount for ${e.id}`} inputMode="decimal" className="num narrow" value={values[e.id] ?? e.amount} disabled={!can("scenarios.manage") || disabled[e.id]}
                onChange={(ev) => setValues({ ...values, [e.id]: ev.target.value })} pattern="^\d+(\.\d{1,2})?$" /></td>
              <td><input type="checkbox" aria-label={`Disable ${e.id}`} checked={!!disabled[e.id]} disabled={!can("scenarios.manage")} onChange={(ev) => setDisabled({ ...disabled, [e.id]: ev.target.checked })} /></td>
            </tr>)}</tbody>
          </table>
          <div className="actions">
            <button className="primary" disabled={busy || !can("scenarios.manage")} onClick={() => void execute()}>Run scenario</button>
            <button disabled={!can("scenarios.manage")} onClick={() => { setValues(Object.fromEntries(effects.map((e) => [e.id, e.amount]))); setDisabled({}); setResult(null); }}>Reset to policy</button>
          </div>
          {can("scenarios.manage") && result && (
            <div className="row">
              <Field label="Save as">{(fid) => <input id={fid} value={name} onChange={(e) => setName(e.target.value)} placeholder="Loop penalty $10" />}</Field>
              <button disabled={busy || name.trim().length < 3} onClick={() => void run(() => execute(true), "Scenario saved")}>Save scenario</button>
            </div>
          )}
        </section>
        <section className="panel" aria-live="polite">
          <h2>Old vs new</h2>
          {error && <ErrorState error={error} />}
          {!result && !error && <p className="muted">Run a scenario to compare totals.</p>}
          {result && (
            <>
              <p className="small muted">{result.journeys} journeys, {result.transactions} transactions · {result.writes} · computed {dt(result.computed_at, me?.workspace?.timezone)}</p>
              {result.truncated && <div className="banner warn">Scope truncated to the first journeys; narrow the filters for a complete result.</div>}
              {result.warnings.map((w) => <div key={w} className="banner warn small">{w}</div>)}
              <table className="table compact">
                <thead><tr><th>Basis</th><th className="r">Net (current)</th><th className="r">Net (scenario)</th><th className="r">ROI (current)</th><th className="r">ROI (scenario)</th></tr></thead>
                <tbody>{(["observed", "modelled", "scenario"] as const).map((v) => <tr key={v} className={v === view ? "sel" : ""}><th scope="row">{v}</th>
                  <td className="r"><Money v={result.baseline[v].net} sign /></td><td className="r"><Money v={result.scenario[v].net} sign strong /></td>
                  <td className="r num">{result.baseline[v].roi_pct === null ? <span className="muted small">{result.baseline[v].roi_reason}</span> : pct(result.baseline[v].roi_pct, { sign: true })}</td>
                  <td className="r num"><strong>{result.scenario[v].roi_pct === null ? <span className="muted small">{result.scenario[v].roi_reason}</span> : pct(result.scenario[v].roi_pct, { sign: true })}</strong></td></tr>)}</tbody>
              </table>
              <h3>Affected cases ({result.changed_transactions})</h3>
              {result.changes.length === 0 ? <p className="muted">No transaction changes.</p> : (
                <div className="table-wrap"><table className="table compact">
                  <thead><tr><th>Transaction</th><th>Outcome</th><th className="r">Net before</th><th className="r">Net after</th><th className="r">Δ</th></tr></thead>
                  <tbody>{result.changes.map((c) => <tr key={c.transaction}><td><Link to={link(`/transactions/${encodeURIComponent(c.transaction)}`)}>{c.transaction}</Link></td>
                    <td>{c.label_before === c.label_after ? <LabelBadge label={c.label_after} /> : <><LabelBadge label={c.label_before} /> → <LabelBadge label={c.label_after} /></>}</td>
                    <td className="r"><Money v={c.net_before} sign /></td><td className="r"><Money v={c.net_after} sign /></td><td className="r"><Money v={c.delta} sign /></td></tr>)}</tbody>
                </table></div>
              )}
            </>
          )}
        </section>
      </div>
      <h2>Saved scenarios</h2>
      <Async r={saved} what="saved scenarios" empty={(d) => d.items.length === 0}>
        {(d) => <table className="table compact"><thead><tr><th>Name</th><th>Scope</th><th className="r">Net (baseline)</th><th className="r">Net (scenario)</th><th className="r">Changed</th><th>By</th></tr></thead>
          <tbody>{d.items.map((s) => <tr key={s.id}><td>{s.name} <Badge tone="info">analysis only</Badge></td><td className="small">{s.overrides.journey ?? "all"}</td>
            <td className="r"><Money v={s.result.baseline.scenario.net} sign /></td><td className="r"><Money v={s.result.scenario.scenario.net} sign /></td>
            <td className="r num">{s.result.changed_transactions}</td><td className="small"><Person id={s.created_by} /> {dt(s.created_at)}</td></tr>)}</tbody></table>}
      </Async>
    </Page>
  );
}
