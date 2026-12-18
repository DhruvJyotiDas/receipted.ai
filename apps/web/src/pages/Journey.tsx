import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useAuth } from "../auth";
import { dt, money } from "../format";
import type { Totals } from "./Overview";
import { Async, LabelBadge, Money, Page, Tabs, useApi, useFilterLink } from "../ui";

interface Node { id: string; ref: string; order: number; channel: string; team: string | null; actor_types: string[]; label: string | null; state: string;
  started_at: string; ended_at: string | null; end_reason: string | null; flags: string[]; handling_cost: string | null;
  valuations: Record<string, { net: string | null; benefit: string; loss: string }> | null }
interface JourneyData {
  journey: { id: string; ref: string; status: string; opened_at: string; origin_channel: string | null; evidence_revision: number; evaluated_revision: number; last_evaluated_at: string | null };
  transactions: Node[]; edges: { from: string; to: string; kind: string }[]; journey_level_events: number;
  ownership: { economic_key: string; owner: string | null; active_amount: string; revision: number }[];
  totals: Record<string, Totals>;
}

const ACTOR_ICON: Record<string, string> = { ai: "◆ AI", human: "● Human", system: "■ System", customer: "○ Customer" };

export function Journey() {
  const { id = "" } = useParams();
  const { me } = useAuth();
  const link = useFilterLink();
  const [mode, setMode] = useState("flow");
  const r = useApi<JourneyData>(`/v1/journeys/${encodeURIComponent(id)}`);
  const tz = me?.workspace?.timezone;
  return (
    <Async r={r} what="journey">
      {(d) => (
        <Page title={`Journey ${d.journey.ref}`}
          subtitle={<>Opened {dt(d.journey.opened_at, tz)} · {d.transactions.length} attempts · status {d.journey.status} · evaluated revision {d.journey.evaluated_revision} of {d.journey.evidence_revision}</>}>
          <table className="table compact views">
            <caption>Journey totals. Each amount belongs to exactly one transaction (see ownership below).</caption>
            <thead><tr><th>Basis</th><th className="r">Cost</th><th className="r">Benefit</th><th className="r">Loss</th><th className="r">Net</th><th className="r">ROI</th></tr></thead>
            <tbody>{(["observed", "modelled", "scenario"] as const).map((v) => {
              const t = d.totals[v];
              return <tr key={v}><th scope="row">{v}</th><td className="r"><Money v={t.handling_cost_known} /></td><td className="r"><Money v={t.benefit_known} /></td>
                <td className="r"><Money v={t.loss_known} /></td><td className="r"><Money v={t.net} sign strong /></td><td className="r num">{t.roi_pct === null ? <span className="muted small">{t.roi_reason}</span> : `${t.roi_pct}%`}</td></tr>;
            })}</tbody>
          </table>
          <Tabs value={mode} onChange={setMode} tabs={[["flow", "Flow"], ["table", "Table"], ["ownership", `Amount ownership (${d.ownership.length})`]]} />
          {mode === "flow" && (
            <ol className="flow" aria-label="Attempts in order">
              {d.transactions.map((n, i) => {
                const edge = d.edges[i];
                return (
                  <li key={n.id}>
                    <Link className={`node l-${n.label ?? "pending"}`} to={link(`/transactions/${encodeURIComponent(n.ref)}`)}>
                      <div className="node-head"><strong>{n.channel}</strong> <LabelBadge label={n.label} /></div>
                      <div className="small">{n.actor_types.map((a) => ACTOR_ICON[a] ?? a).join(" + ")}{n.team && ` · ${n.team}`}</div>
                      <div className="small muted">{n.ref}</div>
                      <div className="node-money"><span className="muted small">cost</span> <Money v={n.handling_cost} /> <span className="muted small">net</span> <Money v={n.valuations?.scenario?.net ?? null} sign /></div>
                      {n.flags.length > 0 && <div className="small">{n.flags.join(", ")}</div>}
                    </Link>
                    {edge && <div className={`edge e-${edge.kind}`} aria-label={edge.kind === "transfer" ? "transferred to" : "then"}>{edge.kind === "transfer" ? "⇢ transfer" : "→ next"}</div>}
                  </li>
                );
              })}
            </ol>
          )}
          {mode === "table" && (
            <table className="table">
              <thead><tr><th>#</th><th>Transaction</th><th>Channel</th><th>Actors</th><th>Outcome</th><th>Started</th><th>Ended</th><th>How it ended</th><th className="r">Cost</th><th className="r">Net (scenario)</th></tr></thead>
              <tbody>{d.transactions.map((n) => <tr key={n.id}>
                <td className="num">{n.order + 1}</td><td><Link to={link(`/transactions/${encodeURIComponent(n.ref)}`)}>{n.ref}</Link></td><td>{n.channel}</td>
                <td className="small">{n.actor_types.join(", ")}</td><td><LabelBadge label={n.label} /></td><td className="small nowrap">{dt(n.started_at, tz)}</td>
                <td className="small nowrap">{dt(n.ended_at, tz)}</td><td>{n.end_reason ?? "—"}</td><td className="r"><Money v={n.handling_cost} /></td>
                <td className="r"><Money v={n.valuations?.scenario?.net ?? null} sign /></td></tr>)}</tbody>
            </table>
          )}
          {mode === "ownership" && (
            <table className="table compact">
              <caption>Active ledger amounts by economic key and owning transaction. A shared closure benefit is counted once per journey.</caption>
              <thead><tr><th>Economic key</th><th>Owner</th><th className="r">Revision</th><th className="r">Active amount</th></tr></thead>
              <tbody>{d.ownership.map((o) => <tr key={o.economic_key}><td className="small"><code>{o.economic_key}</code></td><td>{o.owner}</td>
                <td className="r num">{o.revision}</td><td className="r">{money(o.active_amount)}</td></tr>)}</tbody>
            </table>
          )}
          {d.journey_level_events > 0 && <p className="muted small">{d.journey_level_events} journey-level events (not attached to one transaction).</p>}
        </Page>
      )}
    </Async>
  );
}
