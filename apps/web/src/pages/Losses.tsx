import { useState } from "react";
import { Link } from "react-router-dom";
import { useMetricQuery } from "../App";
import { api } from "../api";
import { useAuth } from "../auth";
import { LABELS, money, num } from "../format";
import { Async, Badge, Field, Money, Page, useAction, useApi, useFilterLink } from "../ui";

interface Category {
  category: { label: string; channel: string; task_type: string; rule: string }; key: string; cases: number; loss: string; loss_per_case: string;
  share_of_loss_pct: string | null; evidence_basis: Record<string, number>;
  possible_drivers: { flag: string; share_in_category: string; share_overall: string; lift: string | null }[];
  examples: { transaction: string; journey: string; loss: string; reason: string | null }[];
}
interface Investigation { id: string; title: string; category: string; owner_id: string | null; status: string; notes: { at: string; by: string; text: string }[]; follow_up_at: string | null }

export function Losses() {
  const { can, me } = useAuth();
  const [sort, setSort] = useState<"loss" | "cases" | "loss_per_case">("loss");
  const q = useMetricQuery();
  const r = useApi<{ view: string; total_loss: string; categories: Category[]; note: string }>(`/v1/losses?${q}`);
  const inv = useApi<{ items: Investigation[] }>("/v1/investigations");
  const link = useFilterLink();
  const [open, setOpen] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const { busy, run } = useAction();

  async function startInvestigation(c: Category) {
    const out = await run(() => api.post("/v1/investigations", { title: `${LABELS[c.category.label] ?? c.category.label} in ${c.category.channel} (${c.category.rule})`, category: c.key }), "Investigation opened");
    if (out) inv.reload();
  }
  async function addNote(i: Investigation, status?: string) {
    const out = await run(() => api.post(`/v1/investigations/${i.id}`, { text: note || undefined, status, owner_id: status === "monitoring" ? me?.user?.id : undefined }), status ? `Marked ${status}` : "Note added");
    if (out) { setNote(""); inv.reload(); }
  }

  return (
    <Page title="Loss investigation" subtitle="Where value is lost, ranked. Drivers are associations to investigate, not proven causes.">
      <Async r={r} what="loss categories" emptyText="Nothing matches these filters. Widen the date range or clear filters in the bar above." empty={(d) => d.categories.length === 0}>
        {(d) => {
          const cats = [...d.categories].sort((a, b) => sort === "cases" ? b.cases - a.cases : Number(b[sort]) - Number(a[sort]));
          const invByKey = new Map((inv.data?.items ?? []).map((i) => [i.category, i]));
          return (
            <>
              <p>Total loss ({d.view}): <Money v={d.total_loss} strong /> across {num(d.categories.reduce((s, c) => s + c.cases, 0))} cases. <span className="muted small">{d.note}</span></p>
              <div className="toolbar" role="group" aria-label="Rank by">
                <span className="muted small">Rank by</span>
                {([["loss", "Absolute loss"], ["cases", "Volume"], ["loss_per_case", "Loss per case"]] as const).map(([k, l]) =>
                  <button key={k} aria-pressed={sort === k} className={sort === k ? "primary" : ""} onClick={() => setSort(k)}>{l}</button>)}
              </div>
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Category</th><th className="r">Cases</th><th className="r">Loss</th><th className="r">Per case</th><th className="r">Share</th><th>Evidence</th><th>Possible drivers (lift vs all)</th><th>Follow-up</th></tr></thead>
                <tbody>{cats.map((c) => {
                  const i = invByKey.get(c.key);
                  return [
                    <tr key={c.key}>
                      <td><button className="link" aria-expanded={open === c.key} onClick={() => setOpen(open === c.key ? null : c.key)}>
                        {LABELS[c.category.label] ?? c.category.label} · {c.category.channel}</button><div className="muted small">{c.category.task_type} · rule {c.category.rule}</div></td>
                      <td className="r num"><Link to={link("/transactions", { label: c.category.label, channel: c.category.channel })}>{num(c.cases)}</Link></td>
                      <td className="r"><Money v={c.loss} /></td><td className="r"><Money v={c.loss_per_case} /></td><td className="r num">{c.share_of_loss_pct ?? "—"}%</td>
                      <td className="small">{Object.entries(c.evidence_basis).map(([k, v]) => `${k} ${v}`).join(", ")}</td>
                      <td className="small">{c.possible_drivers.slice(0, 3).map((x) => `${x.flag} ×${x.lift ?? "?"}`).join(", ") || "—"}</td>
                      <td>{i ? <Badge tone={i.status === "closed" ? "good" : "info"}>{i.status}</Badge> : can("investigations.manage") ?
                        <button className="small" disabled={busy} onClick={() => void startInvestigation(c)}>Investigate</button> : "—"}</td>
                    </tr>,
                    open === c.key && <tr key={c.key + "-x"} className="expand"><td colSpan={8}>
                      <div className="grid2">
                        <div>
                          <h3>Largest example cases</h3>
                          <ul className="plain">{c.examples.map((e) => <li key={e.transaction}><Link to={link(`/transactions/${encodeURIComponent(e.transaction)}`)}>{e.transaction}</Link> {money(e.loss)} <span className="muted small">{e.reason}</span></li>)}</ul>
                          <h3>Drivers</h3>
                          <table className="table compact"><thead><tr><th>Flag</th><th className="r">In category</th><th className="r">Overall</th><th className="r">Lift</th></tr></thead>
                            <tbody>{c.possible_drivers.map((x) => <tr key={x.flag}><td>{x.flag}</td><td className="r num">{x.share_in_category}%</td><td className="r num">{x.share_overall}%</td><td className="r num">{x.lift ?? "—"}</td></tr>)}</tbody></table>
                        </div>
                        <div>
                          <h3>Investigation</h3>
                          {!i ? <p className="muted">Not under investigation.</p> : <>
                            <p className="small">{i.title} · status <strong>{i.status}</strong>{i.owner_id && ` · owner ${i.owner_id}`}</p>
                            <ul className="plain small">{i.notes.map((n, k) => <li key={k}><span className="muted">{n.at.slice(0, 16)} {n.by}:</span> {n.text}</li>)}</ul>
                            {can("investigations.manage") && <>
                              <Field label="Add a note">{(fid) => <textarea id={fid} rows={2} value={note} onChange={(e) => setNote(e.target.value)} />}</Field>
                              <div className="actions">
                                <button disabled={busy || !note.trim()} onClick={() => void addNote(i)}>Add note</button>
                                <button disabled={busy} onClick={() => void addNote(i, "monitoring")}>Take ownership (monitoring)</button>
                                <button disabled={busy} onClick={() => void addNote(i, "closed")}>Close</button>
                              </div>
                            </>}
                          </>}
                        </div>
                      </div>
                    </td></tr>,
                  ];
                })}</tbody>
              </table></div>
            </>
          );
        }}
      </Async>
    </Page>
  );
}
