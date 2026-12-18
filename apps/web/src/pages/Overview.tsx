import { Link } from "react-router-dom";
import { useMetricQuery } from "../App";
import { useAuth } from "../auth";
import { BASIS_HELP, LABELS, money, num, pct } from "../format";
import { Async, Bars, Money, Page, Stat, useApi, useFilterLink } from "../ui";

export interface Totals {
  currency: string; count: number; evaluated: number; pending: number; costed: number; valued: number;
  coverage_pct: string | null; handling_cost_known: string; cost_parts: Record<string, string>; benefit_known: string;
  loss_known: string; known_cost_plus_loss: string; net: string | null; roi_pct: string | null; roi_reason: string | null;
  complete_case: { count: number; handling_cost: string; net: string; roi_pct: string | null; excluded_known_cost: string };
  successful_objectives: number; cost_per_successful_objective: string | null; cost_per_successful_objective_reason: string | null;
  incomplete_reasons: Record<string, number>; error?: string; message?: string;
}
type Group = Totals & { group: Record<string, string | null> };
interface OverviewData {
  views: Record<string, Totals>; view: string; by_label: Group[]; by_channel: Group[]; by_confidence: Group[]; by_week: Group[];
  sources: { name: string; healthy: boolean; stale: boolean; last_event_at: string | null; verification: string }[];
  reconciliation: { unassigned_pool_amount: string; idle_pool_amount: string; open_differences: string };
  health: { open_reviews: number; unlinked_events: number; jobs_in_flight: number; last_evaluated_at: string | null; open_alerts: number };
  currency: string; timezone: string;
}

function TotalsLine({ t, view }: { t: Totals; view: string }) {
  if (t.error) return <div className="banner bad" role="alert">{t.message}</div>;
  const subset = t.net === null && t.complete_case.count > 0 ? t.complete_case : null;
  const net = subset ? subset.net : t.net;
  const roi = subset ? subset.roi_pct : t.roi_pct;
  return (
    <section className="overview-summary" aria-label="Transaction economics">
      <div className="economy">
        <div className="economy-head">
          <h2>{subset ? "Complete-case results" : "Transaction economics"}</h2>
          <span className="overview-basis" title={BASIS_HELP[view]}>{view}</span>
        </div>
        <div className="economy-values">
          <Stat label="Net value" value={<Money v={net} c={t.currency} sign />} />
          <Stat label="Return on investment" value={<span className="num">{pct(roi, { sign: true })}</span>} />
        </div>
        {subset ? (
          <p>Includes {num(subset.count)} of {num(t.count)} transactions. The remaining transactions have {money(subset.excluded_known_cost, t.currency)} in known costs.</p>
        ) : (
          <p>{t.roi_reason ?? `${money(t.benefit_known, t.currency)} benefit − ${money(t.loss_known, t.currency)} loss − ${money(t.handling_cost_known, t.currency)} handling cost`}</p>
        )}
      </div>
      <div className="overview-stats">
        <Stat label="Coverage" value={<span className="num">{t.coverage_pct === null ? "—" : `${t.coverage_pct}%`}</span>}
          note={<>
            {t.coverage_pct !== null && <meter min={0} max={100} value={Number(t.coverage_pct)} aria-label="Valuation coverage" />}
            {num(t.valued)} of {num(t.count)} valued · {num(t.pending)} pending
          </>} />
        <Stat label="Handling cost (known)" value={<Money v={t.handling_cost_known} c={t.currency} />}
          note={Object.entries(t.cost_parts).map(([k, v]) => `${k} ${money(v, t.currency)}`).join(" · ") || "No costs recorded"} />
        <Stat label="Cost per verified success" value={<Money v={t.cost_per_successful_objective} c={t.currency} />}
          note={t.cost_per_successful_objective_reason ?? `${num(t.successful_objectives)} successful journeys`} />
      </div>
    </section>
  );
}

export function Overview() {
  const { me } = useAuth();
  const q = useMetricQuery();
  const r = useApi<OverviewData>(`/v1/overview?${q}`);
  const link = useFilterLink();
  return (
    <Page title="Overview" subtitle={<>Outcomes, costs, and return for {me?.workspace?.name ?? "this workspace"}.</>}
      actions={<>
        <button onClick={r.reload} disabled={r.loading}>{r.loading ? "Refreshing…" : "Refresh"}</button>
        <Link className="action-link" to={link("/transactions")}>View transactions <span aria-hidden="true">→</span></Link>
      </>}>
      <Async r={r} what="overview" emptyText="Nothing matches these filters. Widen the date range or clear filters in the bar above." empty={(d) => d.views.scenario.count === 0}>
        {(d) => {
          const view = d.view;
          const t = d.views[view];
          return (
            <>
              <TotalsLine t={t} view={view} />
              <h2 className="overview-heading">Performance breakdown</h2>
              <div className="grid2">
                <Bars title={`Net value by outcome (${view})`} currency={d.currency} rows={d.by_label.map((g) => ({
                  label: LABELS[g.group.label ?? "pending"] ?? String(g.group.label), value: g.net ?? (g.complete_case.count > 0 ? g.complete_case.net : null),
                  note: g.net === null ? `${num(g.complete_case.count)} complete cases` : `${num(g.count)} cases`,
                  to: link("/transactions", { label: g.group.label ?? "pending" }) }))} />
                <Bars title="Handling cost by channel" currency={d.currency} rows={d.by_channel.map((g) => ({
                  label: g.group.channel ?? "unknown", value: g.handling_cost_known, note: `${num(g.count)}`,
                  to: link("/transactions", { channel: g.group.channel ?? "" }) }))} />
                <Bars title="Evidence mix (transactions by confidence basis)" kind="count" rows={d.by_confidence.map((g) => ({
                  label: g.group.confidence ?? "none", value: String(g.count) }))} />
                <Bars title={`Net value by week (${view})`} currency={d.currency} rows={d.by_week.map((g) => ({
                  label: g.group.week ?? "?", value: g.net ?? (g.complete_case.count > 0 ? g.complete_case.net : null),
                  note: g.net === null ? `${num(g.complete_case.count)} complete cases` : undefined }))} />
              </div>
              <section className="panel overview-comparison" aria-labelledby="basis-comparison">
                <h2 id="basis-comparison">Evidence basis comparison</h2>
                <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="basis-comparison">
                  <table className="table compact views">
                    <caption className="sr-only">The same transactions under each evidence basis</caption>
                    <thead><tr><th>Basis</th><th className="r">Cost</th><th className="r">Benefit</th><th className="r">Loss</th><th className="r">Net</th><th className="r">ROI</th><th>Note</th></tr></thead>
                    <tbody>{(["observed", "modelled", "scenario"] as const).map((v) => {
                      const x = d.views[v];
                      return <tr key={v} className={v === view ? "sel" : ""}><th scope="row">{v}</th><td className="r"><Money v={x.handling_cost_known} c={x.currency} /></td>
                        <td className="r"><Money v={x.benefit_known} c={x.currency} /></td><td className="r"><Money v={x.loss_known} c={x.currency} /></td>
                        <td className="r"><Money v={x.net} c={x.currency} sign /></td><td className="r num">{pct(x.roi_pct, { sign: true })}</td>
                        <td className="muted small">{x.roi_reason ?? ""}</td></tr>;
                    })}</tbody>
                  </table>
                </div>
              </section>
              <div className="grid2">
                <section className="panel">
                  <h2>Reconciliation and pools</h2>
                  <dl className="kv">
                    <dt>Unassigned pool residual</dt><dd><Money v={d.reconciliation.unassigned_pool_amount} c={d.currency} /></dd>
                    <dt>Idle capacity (not allocated)</dt><dd><Money v={d.reconciliation.idle_pool_amount} c={d.currency} /></dd>
                    <dt>Open invoice differences</dt><dd><Money v={d.reconciliation.open_differences} c={d.currency} /></dd>
                  </dl>
                  <a href={link("/finance")} className="small">Open costs & close →</a>
                </section>
                <section className="panel">
                  <h2>Sources</h2>
                  <table className="table compact"><thead><tr><th>Source</th><th>Status</th><th>Verification</th></tr></thead>
                    <tbody>{d.sources.map((s) => <tr key={s.name}><td>{s.name}</td>
                      <td>{s.healthy ? <span className="ok-text">● healthy</span> : <span className="warn-text">▲ {s.stale ? "stale" : "unhealthy"}</span>}</td>
                      <td className="small">{s.verification}</td></tr>)}</tbody></table>
                </section>
              </div>
            </>
          );
        }}
      </Async>
    </Page>
  );
}
