import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { dt, num } from "../format";
import { Async, Badge, ErrorState, Field, JsonView, Page, Tabs, useAction, useApi } from "../ui";

export function Admin() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") || "alerts";
  const tabs: [string, string][] = [["alerts", "Alert inbox"]];
  if (can("admin.members")) tabs.push(["members", "Members & roles"]);
  if (can("admin.keys")) tabs.push(["keys", "API keys"]);
  tabs.push(["settings", "Retention & budgets"], ["usage", "Usage"]);
  if (can("audit.view")) tabs.push(["audit", "Audit trail"]);
  if (can("admin.settings")) tabs.push(["jobs", "Jobs"]);
  return (
    <Page title="Administration" subtitle="Members, credentials, retention, usage, audit and alerts for this workspace.">
      <Tabs value={tab} onChange={(v) => setParams({ tab: v })} tabs={tabs} />
      {tab === "alerts" && <Alerts />}
      {tab === "members" && <Members />}
      {tab === "keys" && <Keys />}
      {tab === "settings" && <Settings />}
      {tab === "usage" && <Usage />}
      {tab === "audit" && <Audit />}
      {tab === "jobs" && <Jobs />}
    </Page>
  );
}

function Alerts() {
  const { can } = useAuth();
  const [status, setStatus] = useState("open,acknowledged");
  const r = useApi<{ items: { id: string; severity: string; title: string; detail: Record<string, unknown>; status: string; owner_id: string | null; created_at: string; acknowledged_at: string | null; resolved_at: string | null }[];
    rules: { id: string; name: string; kind: string; params: Record<string, unknown>; enabled: boolean }[]; delivery: string }>(`/v1/alerts?status=${status}`);
  const { busy, run } = useAction();
  async function act(id: string, action: string) {
    const out = await run(() => api.post(`/v1/alerts/${id}`, { action }), `Alert ${action}d`);
    if (out) r.reload();
  }
  async function toggle(id: string, enabled: boolean) {
    const out = await run(() => api.put(`/v1/alerts/rules/${id}`, { enabled }), enabled ? "Rule enabled" : "Rule disabled");
    if (out) r.reload();
  }
  return (
    <Async r={r} what="alerts">
      {(d) => <>
        <div className="toolbar"><label>Show <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="open,acknowledged">open and acknowledged</option><option value="resolved">resolved</option></select></label>
          <span className="muted small">{d.delivery}</span></div>
        {d.items.length === 0 ? <p className="muted">No alerts.</p> : <table className="table">
          <thead><tr><th>Severity</th><th>Alert</th><th>Status</th><th>Owner</th><th>Raised</th><th /></tr></thead>
          <tbody>{d.items.map((a) => <tr key={a.id}><td><Badge tone={a.severity === "high" ? "bad" : a.severity === "medium" ? "warn" : "neutral"}>{a.severity === "high" ? "▲▲" : "▲"} {a.severity}</Badge></td>
            <td>{a.title}<details><summary className="small">detail</summary><JsonView value={a.detail} /></details></td><td>{a.status}</td><td className="small">{a.owner_id ?? "—"}</td>
            <td className="small nowrap">{dt(a.created_at)}</td>
            <td className="actions">{a.status === "open" && <button className="small" disabled={busy} onClick={() => void act(a.id, "acknowledge")}>Acknowledge (own)</button>}
              {a.status !== "resolved" && <button className="small" disabled={busy} onClick={() => void act(a.id, "resolve")}>Resolve</button>}
              {a.status === "resolved" && <button className="small" disabled={busy} onClick={() => void act(a.id, "reopen")}>Reopen</button>}</td></tr>)}</tbody></table>}
        <h2>Alert rules</h2>
        <table className="table compact"><thead><tr><th>Rule</th><th>Kind</th><th>Parameters</th><th>Enabled</th></tr></thead>
          <tbody>{d.rules.map((x) => <tr key={x.id}><td>{x.name}</td><td>{x.kind}</td><td className="small"><code>{JSON.stringify(x.params)}</code></td>
            <td><input type="checkbox" aria-label={`Enable ${x.name}`} checked={x.enabled} disabled={!can("alerts.manage") || busy} onChange={(e) => void toggle(x.id, e.target.checked)} /></td></tr>)}</tbody></table>
      </>}
    </Async>
  );
}

const ROLE_HELP: Record<string, string> = { org_admin: "admin", integrator: "sources, imports, keys", analyst: "analysis, scenarios, exports", reviewer: "review queue",
  policy_author: "drafts policies", finance_approver: "approves money changes, publishes statements", auditor: "read-only with audit trail" };

function Members() {
  const { me } = useAuth();
  const r = useApi<{ items: { id: string; user_id: string; name: string; email: string; roles: string[]; disabled: boolean }[]; roles: string[] }>("/v1/admin/members");
  const { busy, run } = useAction();
  const [f, setF] = useState({ email: "", display_name: "", roles: ["analyst"], initial_password: "" });
  async function update(id: string, roles: string[], disabled: boolean) {
    const out = await run(() => api.put(`/v1/admin/members/${id}`, { roles, disabled }), "Member updated");
    if (out) r.reload();
  }
  async function add() {
    const out = await run(() => api.post("/v1/admin/members", { ...f, initial_password: f.initial_password || null }), "Member added (no email is sent; share the initial password securely)");
    if (out) { setF({ email: "", display_name: "", roles: ["analyst"], initial_password: "" }); r.reload(); }
  }
  return (
    <Async r={r} what="members">
      {(d) => <>
        <div className="table-wrap"><table className="table">
          <thead><tr><th>Member</th>{d.roles.map((x) => <th key={x} className="c" title={ROLE_HELP[x]}>{x.replace("_", " ")}</th>)}<th>Disabled</th></tr></thead>
          <tbody>{d.items.map((m) => <tr key={m.id}><td>{m.name}{m.user_id === me?.user?.id && " (you)"}<div className="muted small">{m.email}</div></td>
            {d.roles.map((x) => <td key={x} className="c"><input type="checkbox" aria-label={`${x} for ${m.name}`} checked={m.roles.includes(x)} disabled={busy}
              onChange={(e) => void update(m.id, e.target.checked ? [...m.roles, x] : m.roles.filter((y) => y !== x), m.disabled)} /></td>)}
            <td className="c"><input type="checkbox" aria-label={`Disable ${m.name}`} checked={m.disabled} disabled={busy || m.user_id === me?.user?.id} onChange={(e) => void update(m.id, m.roles, e.target.checked)} /></td></tr>)}</tbody>
        </table></div>
        <p className="hint">Separation of duties: authors cannot approve their own monetary changes, whatever roles they hold.</p>
        <details className="panel"><summary>Add a member</summary>
          <div className="form-grid">
            <Field label="Email">{(fid) => <input id={fid} type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />}</Field>
            <Field label="Display name">{(fid) => <input id={fid} value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} />}</Field>
            <Field label="Initial password (new users only, ≥10 chars)">{(fid) => <input id={fid} type="password" autoComplete="new-password" value={f.initial_password} onChange={(e) => setF({ ...f, initial_password: e.target.value })} />}</Field>
            <Field label="Role">{(fid) => <select id={fid} value={f.roles[0]} onChange={(e) => setF({ ...f, roles: [e.target.value] })}>{d.roles.map((x) => <option key={x}>{x}</option>)}</select>}</Field>
          </div>
          <button className="primary" disabled={busy || !f.email} onClick={() => void add()}>Add member</button>
        </details>
      </>}
    </Async>
  );
}

function Keys() {
  const r = useApi<{ items: { id: string; name: string; prefix: string; scopes: string[]; source: string | null; created_at: string; expires_at: string | null; revoked_at: string | null; last_used_at: string | null }[] }>("/v1/admin/keys");
  const sources = useApi<{ items: { name: string }[] }>("/v1/sources");
  const { busy, run } = useAction();
  const [f, setF] = useState({ name: "", scopes: ["events:write"], source_name: "", expires_days: 90 });
  const [created, setCreated] = useState<{ key: string; prefix: string } | null>(null);
  async function create() {
    const out = await run(() => api.post<{ key: string; prefix: string }>("/v1/admin/keys", { ...f, source_name: f.source_name || null }), "Key created");
    if (out) { setCreated(out); r.reload(); }
  }
  async function revoke(id: string) {
    const out = await run(() => api.post(`/v1/admin/keys/${id}/revoke`), "Key revoked");
    if (out) r.reload();
  }
  return (
    <Async r={r} what="keys">
      {(d) => <>
        {created && <div className="banner warn" role="alert"><strong>Copy this key now; it is shown once.</strong><pre className="json">{created.key}</pre></div>}
        <table className="table"><thead><tr><th>Name</th><th>Prefix</th><th>Scopes</th><th>Bound source</th><th>Last used</th><th>Expires</th><th>Status</th><th /></tr></thead>
          <tbody>{d.items.map((k) => <tr key={k.id} className={k.revoked_at ? "muted" : ""}><td>{k.name}</td><td><code>{k.prefix}</code></td><td className="small">{k.scopes.join(", ")}</td>
            <td className="small">{k.source ?? "any"}</td><td className="small">{dt(k.last_used_at)}</td><td className="small">{dt(k.expires_at)}</td>
            <td>{k.revoked_at ? <Badge tone="bad">revoked</Badge> : <Badge tone="good">active</Badge>}</td>
            <td>{!k.revoked_at && <button className="small" disabled={busy} onClick={() => void revoke(k.id)}>Revoke</button>}</td></tr>)}</tbody></table>
        <div className="panel"><h2>Create a scoped key</h2>
          <div className="form-grid">
            <Field label="Name">{(fid) => <input id={fid} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />}</Field>
            <fieldset><legend>Scopes</legend>{["events:write", "imports:write", "read"].map((s) => <label key={s} className="inline">
              <input type="checkbox" checked={f.scopes.includes(s)} onChange={(e) => setF({ ...f, scopes: e.target.checked ? [...f.scopes, s] : f.scopes.filter((x) => x !== s) })} /> {s}</label>)}</fieldset>
            <Field label="Bind to source (recommended)">{(fid) => <select id={fid} value={f.source_name} onChange={(e) => setF({ ...f, source_name: e.target.value })}><option value="">any</option>{sources.data?.items.map((s) => <option key={s.name}>{s.name}</option>)}</select>}</Field>
            <Field label="Expires in (days)">{(fid) => <input id={fid} type="number" min={1} max={730} value={f.expires_days} onChange={(e) => setF({ ...f, expires_days: Number(e.target.value) })} />}</Field>
          </div>
          <button className="primary" disabled={busy || f.name.length < 2 || f.scopes.length === 0} onClick={() => void create()}>Create key</button></div>
      </>}
    </Async>
  );
}

function Settings() {
  const { can } = useAuth();
  const r = useApi<{ name: string; currency: string; timezone: string; settings: { retention_days?: Record<string, number>; model_budget_month?: string; entitlements?: Record<string, unknown>; second_approval_threshold?: string } }>("/v1/admin/settings");
  const { busy, run } = useAction();
  const [ret, setRet] = useState<Record<string, number> | null>(null);
  const [budget, setBudget] = useState<string | null>(null);
  const [judge, setJudge] = useState<boolean | null>(null);
  async function save() {
    const out = await run(() => api.put("/v1/admin/settings", { retention_days: ret ?? undefined, model_budget_month: budget ?? undefined, llm_judge_opt_in: judge ?? undefined }), "Settings saved");
    if (out) r.reload();
  }
  return (
    <Async r={r} what="settings">
      {(d) => {
        const retention = ret ?? d.settings.retention_days ?? { raw_events: 365, message_text: 90, exports: 30 };
        const llm = judge ?? Boolean(d.settings.entitlements?.llm_judge);
        return <section className="panel">
          <dl className="kv"><dt>Workspace</dt><dd>{d.name}</dd><dt>Currency</dt><dd>{d.currency}</dd><dt>Timezone</dt><dd>{d.timezone}</dd>
            <dt>Second-approval threshold</dt><dd>{d.settings.second_approval_threshold ?? "25.00"} {d.currency}</dd></dl>
          <h2>Retention (days, minimum 30)</h2>
          <div className="form-grid">{Object.entries(retention).map(([k, v]) => <Field key={k} label={k.replace("_", " ")}>{(fid) =>
            <input id={fid} type="number" min={30} value={v} disabled={!can("admin.settings")} onChange={(e) => setRet({ ...retention, [k]: Number(e.target.value) })} />}</Field>)}</div>
          <h2>Model budget and judge</h2>
          <Field label="Monthly model budget (USD, for optional LLM judge calls)">{(fid) => <input id={fid} inputMode="decimal" value={budget ?? d.settings.model_budget_month ?? "0.00"} disabled={!can("admin.settings")} onChange={(e) => setBudget(e.target.value)} />}</Field>
          <label className="inline"><input type="checkbox" checked={llm} disabled={!can("admin.settings")} onChange={(e) => setJudge(e.target.checked)} /> Allow LLM-judge evaluation (off by default; no provider is configured locally, so no data is sent anywhere)</label>
          {can("admin.settings") ? <div><button className="primary" disabled={busy} onClick={() => void save()}>Save settings</button></div> : <p className="muted small">🔒 Only admins can change settings.</p>}
        </section>;
      }}
    </Async>
  );
}

function Usage() {
  const r = useApi<{ unit: string; excludes: string[]; periods: { period: string; billable_transactions: number; by_channel: Record<string, number> }[]; subscription: Record<string, unknown>; collection_enabled: boolean; note: string }>("/v1/admin/usage");
  return (
    <Async r={r} what="usage">
      {(d) => <>
        <p className="banner info small">{d.note} Unit: {d.unit}. Excludes {d.excludes.join(", ")}.</p>
        <table className="table compact"><thead><tr><th>Period</th><th className="r">Billable transactions</th><th>By channel</th></tr></thead>
          <tbody>{d.periods.map((p) => <tr key={p.period}><td>{p.period}</td><td className="r num">{num(p.billable_transactions)}</td><td className="small">{Object.entries(p.by_channel).map(([k, v]) => `${k} ${v}`).join(", ")}</td></tr>)}</tbody></table>
        <p className="small">Payment collection: <strong>{d.collection_enabled ? "enabled" : "disabled"}</strong>.</p>
      </>}
    </Async>
  );
}

function Audit() {
  const [action, setAction] = useState("");
  const r = useApi<{ items: { id: string; at: string; actor: string; actor_kind: string; action: string; target_type: string; target_id: string; detail: unknown; request_id: string | null }[] }>(`/v1/admin/audit?limit=200${action ? `&action=${encodeURIComponent(action)}` : ""}`);
  return (
    <>
      <div className="toolbar"><label>Action prefix <input value={action} onChange={(e) => setAction(e.target.value)} placeholder="policy." /></label></div>
      <Async r={r} what="audit records" empty={(d) => d.items.length === 0}>
        {(d) => <div className="table-wrap"><table className="table compact"><caption>Append-only. Records cannot be edited or deleted by any role.</caption>
          <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
          <tbody>{d.items.map((a) => <tr key={a.id}><td className="small nowrap">{dt(a.at)}</td><td className="small">{a.actor} <span className="muted">({a.actor_kind})</span></td><td><code>{a.action}</code></td>
            <td className="small">{a.target_type} {a.target_id}</td><td className="small"><code>{JSON.stringify(a.detail).slice(0, 160)}</code></td></tr>)}</tbody></table></div>}
      </Async>
    </>
  );
}

function Jobs() {
  const r = useApi<{ depth: Record<string, number>; oldest_queued_seconds: number | null; items: { id: string; kind: string; status: string; attempts: number; last_error: string | null; updated_at: string }[] }>("/v1/admin/jobs");
  const { busy, run } = useAction();
  async function replay(id: string) {
    const out = await run(() => api.post(`/v1/admin/jobs/${id}/replay`), "Job re-queued");
    if (out) r.reload();
  }
  if (r.error?.denied) return <ErrorState error={r.error} />;
  return (
    <Async r={r} what="jobs">
      {(d) => <>
        <p>Queue depth: {Object.entries(d.depth).map(([k, v]) => `${k} ${v}`).join(" · ")} · oldest queued {d.oldest_queued_seconds === null ? "—" : `${Math.round(d.oldest_queued_seconds)} s`} <button className="small" onClick={r.reload}>Refresh</button></p>
        {d.items.length === 0 ? <p className="muted">No queued, running or dead-lettered jobs.</p> : <table className="table compact">
          <thead><tr><th>Job</th><th>Status</th><th className="r">Attempts</th><th>Last error</th><th>Updated</th><th /></tr></thead>
          <tbody>{d.items.map((j) => <tr key={j.id}><td>{j.kind}<div className="muted small">{j.id}</div></td><td>{j.status === "dead" ? <Badge tone="bad">dead letter</Badge> : j.status}</td>
            <td className="r num">{j.attempts}</td><td className="small">{j.last_error ?? ""}</td><td className="small">{dt(j.updated_at)}</td>
            <td>{j.status === "dead" && <button className="small" disabled={busy} onClick={() => void replay(j.id)}>Replay</button>}</td></tr>)}</tbody></table>}
      </>}
    </Async>
  );
}
