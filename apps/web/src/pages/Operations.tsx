import { useSearchParams } from "react-router-dom";
import { useMetricQuery } from "../App";
import { LABELS, num } from "../format";
import { Async, Bars, Money, Page, Tabs, useApi } from "../ui";

interface Group {
  group: string; transactions: number; evaluated: number; labels: Record<string, number>; success_rate_pct: string | null; loop_rate_pct: string | null;
  recovered_loops: number; recovered_errors: number; handoff_rate_pct: string | null; active_minutes_per_transaction: string | null;
  handling_cost: string; cost_unknown: number; cost_per_success: string | null; case_mix: Record<string, number>; channel_mix: Record<string, number>;
}

export function Operations() {
  const [params, setParams] = useSearchParams();
  const by = params.get("by") || "release";
  const q = useMetricQuery({ by });
  const r = useApi<{ by: string; groups: Group[]; note: string }>(`/v1/operations?${q}`);
  const setBy = (v: string) => { const p = new URLSearchParams(params); p.set("by", v); setParams(p); };
  return (
    <Page title="AI and human operations" subtitle="Compare releases, channels, teams and task types. No individual employee rankings.">
      <Tabs value={by} onChange={setBy} tabs={[["release", "Model / release"], ["channel", "Channel"], ["team", "Team"], ["task_type", "Task type"], ["week", "Week"]]} />
      <Async r={r} what="operations" emptyText="Nothing matches these filters. Widen the date range or clear filters in the bar above." empty={(d) => d.groups.length === 0}>
        {(d) => (
          <>
            <p className="banner info small">{d.note}</p>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>{by}</th><th className="r">Transactions</th><th className="r">Success</th><th className="r">Loops</th><th className="r">Recovered loops / errors</th>
                <th className="r">Handoffs</th><th className="r">Active min / tx</th><th className="r">Cost</th><th className="r">Cost / success</th><th>Outcomes</th><th>Case mix</th></tr></thead>
              <tbody>{d.groups.map((g) => <tr key={g.group}>
                <th scope="row">{g.group}</th><td className="r num">{num(g.transactions)}</td><td className="r num">{g.success_rate_pct ?? "—"}%</td>
                <td className="r num">{g.loop_rate_pct ?? "—"}%</td><td className="r num">{g.recovered_loops} / {g.recovered_errors}</td>
                <td className="r num">{g.handoff_rate_pct ?? "—"}%</td><td className="r num">{g.active_minutes_per_transaction ?? "—"}</td>
                <td className="r"><Money v={g.handling_cost} />{g.cost_unknown > 0 && <div className="muted small">{g.cost_unknown} unknown</div>}</td>
                <td className="r"><Money v={g.cost_per_success} /></td>
                <td className="small" style={{ minWidth: "16rem" }}>{Object.entries(g.labels).map(([k, v]) => `${LABELS[k] ?? k} ${v}`).join(", ")}</td>
                <td className="small" style={{ minWidth: "10rem" }}>{Object.entries(g.case_mix).map(([k, v]) => `${k} ${v}`).join(", ")}</td>
              </tr>)}</tbody>
            </table></div>
            <div className="grid2">
              <Bars title={`Success rate by ${by} (%)`} kind="pct" rows={d.groups.map((g) => ({ label: g.group, value: g.success_rate_pct }))} />
              <Bars title={`Loop rate by ${by} (%)`} kind="pct" rows={d.groups.map((g) => ({ label: g.group, value: g.loop_rate_pct }))} />
            </div>
          </>
        )}
      </Async>
    </Page>
  );
}
