import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { useAuth } from "../auth";
import { ago, dt, num } from "../format";
import { Async, Badge, ErrorState, Field, JsonView, Page, Tabs, useAction, useApi } from "../ui";

interface Source { id: string; name: string; kind: string; description: string | null; status: string; max_trust: string; healthy: boolean; stale: boolean; health_note: string | null;
  last_event_at: string | null; lag_seconds: number | null; verification: string | null; connector: string | null; default_task_type: string | null; events: number }
interface Mapping { fields: Record<string, string>; constants?: Record<string, string>; value_maps: Record<string, Record<string, string>>; timezone: string | null; time_format: string | null }
interface Preview { columns: string[]; rows: number; valid: number; invalid: number; suggested_mapping: Mapping | null;
  sample: { row: number; status: string; code?: string; field?: string | null; message?: string; envelope?: unknown }[] }
interface ImportJob { id: string; source: string; filename: string; format: string; status: string; total_rows: number | null; processed: number; accepted: number; duplicate: number;
  conflict: number; rejected: number; errors: { row: number; message: string }[]; has_rejected_file: boolean; expected_count: number | null; created_at: string; finished_at: string | null; dry_run: boolean }

const TARGETS = ["id", "type", "time", "correlation.journey", "correlation.transaction", "actor.type", "actor.ref", "actor.role", "channel", "team", "evidence.trust", "evidence.final",
  "data.text", "data.amount", "data.currency", "data.status", "objects.refund", "objects.refund.creates", "objects.refund.asserts"];

export function Sources() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") || "import";
  return (
    <Page title="Sources and imports" subtitle="Bring evidence in from files, webhooks and connectors. Every row gets a receipt; nothing leaves this system.">
      <Tabs value={tab} onChange={(v) => setParams({ tab: v })} tabs={[["import", "Import a file"], ["sources", "Sources & health"], ["history", "Import history"], ["connectors", "Connectors"], ["workspace", "New workspace"]]} />
      {tab === "import" && <ImportWizard />}
      {tab === "sources" && <SourceList />}
      {tab === "history" && <History />}
      {tab === "connectors" && <Connectors />}
      {tab === "workspace" && <NewWorkspace />}
    </Page>
  );
}

function ImportWizard() {
  const { can } = useAuth();
  const sources = useApi<{ items: Source[] }>("/v1/sources");
  const [file, setFile] = useState<File | null>(null);
  const [source, setSource] = useState("");
  const [format, setFormat] = useState("csv");
  const [mapping, setMapping] = useState<Mapping | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [job, setJob] = useState<ImportJob | null>(null);
  const [step, setStep] = useState(1);
  const [constTarget, setConstTarget] = useState("");
  const [constValue, setConstValue] = useState("");
  const { busy, run } = useAction();

  if (!can("imports.manage")) return <div className="state denied">🔒 Imports need the integrator or admin role.</div>;

  function form(withMapping: boolean) {
    const f = new FormData();
    f.set("file", file!);
    f.set("source", source);
    f.set("format", format);
    if (withMapping && mapping) f.set("mapping", JSON.stringify(mapping));
    return f;
  }
  async function doPreview(withMapping: boolean) {
    setError(null);
    try {
      const p = await api.upload<Preview>("/v1/imports:preview", form(withMapping));
      setPreview(p);
      if (!withMapping && p.suggested_mapping) setMapping(p.suggested_mapping);
      setStep(withMapping ? 3 : 2);
    } catch (e) { setError(e as ApiError); }
  }
  async function start(dry: boolean) {
    const f = form(true);
    f.set("dry_run", String(dry));
    if (preview) f.set("expected_count", String(preview.rows));
    const j = await run(() => api.upload<ImportJob>("/v1/imports", f), dry ? "Dry run queued" : "Import queued");
    if (j) { setJob(j); setStep(4); poll(j.id); }
  }
  function poll(id: string) {
    const t = setInterval(async () => {
      try {
        const j = await api.get<ImportJob>(`/v1/imports/${id}`);
        setJob(j);
        if (!["queued", "running"].includes(j.status)) clearInterval(t);
      } catch { clearInterval(t); }
    }, 1000);
  }

  return (
    <div className="wizard">
      <ol className="steps" aria-label="Import steps">{["Choose file", "Map fields", "Preview failures", "Import & receipts"].map((s, i) =>
        <li key={s} className={step === i + 1 ? "on" : step > i + 1 ? "done" : ""} aria-current={step === i + 1 ? "step" : undefined}>{i + 1}. {s}</li>)}</ol>
      {error && <ErrorState error={error} />}
      <section className="panel">
        <div className="row">
          <Field label="Source">{(fid) => <select id={fid} value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">Choose…</option>{sources.data?.items.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}</select>}</Field>
          <Field label="Format">{(fid) => <select id={fid} value={format} onChange={(e) => setFormat(e.target.value)}><option value="csv">CSV</option><option value="jsonl">JSONL (event envelopes)</option></select>}</Field>
          <Field label="File" hint="UTF-8. Up to the configured upload limit.">{(fid) => <input id={fid} type="file" accept=".csv,.jsonl,.json,.txt" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setStep(1); setPreview(null); setMapping(null); }} />}</Field>
          <button className="primary" disabled={!file || !source} onClick={() => void doPreview(false)}>Detect columns</button>
        </div>
      </section>
      {step >= 2 && format === "csv" && mapping && preview && (
        <section className="panel">
          <h2>Map columns to event fields</h2>
          <p className="hint">Only allow-listed targets are accepted. Values are never executed. Times without a zone need a timezone.</p>
          <table className="table compact"><thead><tr><th>Target</th><th>Column</th></tr></thead>
            <tbody>{TARGETS.map((t) => <tr key={t}><td><code>{t}</code></td><td>
              <select aria-label={`Column for ${t}`} value={mapping.fields[t] ?? ""} onChange={(e) => {
                const fields = { ...mapping.fields };
                if (e.target.value) fields[t] = e.target.value; else delete fields[t];
                setMapping({ ...mapping, fields });
              }}><option value="">—</option>{preview.columns.map((c) => <option key={c}>{c}</option>)}</select></td></tr>)}</tbody></table>
          <div className="row">
            <Field label="Timezone for naive times">{(fid) => <input id={fid} value={mapping.timezone ?? ""} placeholder="Asia/Kolkata" onChange={(e) => setMapping({ ...mapping, timezone: e.target.value || null })} />}</Field>
            <Field label="Time format (strftime)">{(fid) => <input id={fid} value={mapping.time_format ?? ""} placeholder="%d/%m/%Y %H:%M" onChange={(e) => setMapping({ ...mapping, time_format: e.target.value || null })} />}</Field>
          </div>
          <div className="row">
            <Field label="Constant target">{(fid) => <select id={fid} value={constTarget} onChange={(e) => setConstTarget(e.target.value)}><option value="">—</option>{TARGETS.map((t) => <option key={t}>{t}</option>)}</select>}</Field>
            <Field label="Constant value">{(fid) => <input id={fid} value={constValue} onChange={(e) => setConstValue(e.target.value)} placeholder="chat" />}</Field>
            <button disabled={!constTarget || !constValue} onClick={() => { setMapping({ ...mapping, constants: { ...(mapping.constants ?? {}), [constTarget]: constValue } }); setConstValue(""); }}>Add constant</button>
            {Object.entries(mapping.constants ?? {}).map(([k, v]) => <span key={k} className="chip">{k} = {v}</span>)}
          </div>
          <button className="primary" onClick={() => void doPreview(true)}>Preview with this mapping</button>
        </section>
      )}
      {step >= 2 && preview && (
        <section className="panel" aria-live="polite">
          <h2>Preview: {num(preview.rows)} rows · <span className="ok-text">{preview.valid} valid</span> · <span className={preview.invalid ? "warn-text" : ""}>{preview.invalid} invalid</span></h2>
          <div className="table-wrap"><table className="table compact"><thead><tr><th>Row</th><th>Status</th><th>Problem</th><th>Field</th></tr></thead>
            <tbody>{preview.sample.map((s) => <tr key={s.row}><td className="num">{s.row}</td><td>{s.status === "valid" ? <span className="ok-text">✓ valid</span> : <span className="warn-text">✕ invalid</span>}</td>
              <td className="small">{s.message ?? ""}{s.code && <span className="muted"> ({s.code})</span>}</td><td className="small">{s.field ?? ""}</td></tr>)}</tbody></table></div>
          {preview.invalid > 0 && <p className="hint">Repair: change the mapping above and preview again, or fix the file and re-upload. Invalid rows will be rejected with reasons you can download; valid rows still import.</p>}
          <div className="actions">
            <button disabled={busy} onClick={() => void start(true)}>Dry run</button>
            <button className="primary" disabled={busy || preview.valid === 0} onClick={() => void start(false)}>Import {preview.valid} valid rows</button>
          </div>
        </section>
      )}
      {job && <ImportStatus job={job} />}
    </div>
  );
}

function ImportStatus({ job }: { job: ImportJob }) {
  const nav = useNavigate();
  const { run } = useAction();
  const done = !["queued", "running"].includes(job.status);
  return (
    <section className="panel" aria-live="polite">
      <h2>{job.filename} · <Badge tone={job.status === "completed" ? "good" : job.status === "partial" ? "warn" : job.status === "failed" ? "bad" : "info"}>{job.status}</Badge>{job.dry_run && <Badge>dry run</Badge>}</h2>
      {!done && <progress max={job.total_rows ?? 1} value={job.processed} aria-label="Import progress" />}
      <dl className="kv"><dt>Accepted</dt><dd className="num">{job.accepted}</dd><dt>Duplicates (idempotent)</dt><dd className="num">{job.duplicate}</dd>
        <dt>Conflicts</dt><dd className="num">{job.conflict}</dd><dt>Rejected</dt><dd className="num">{job.rejected}</dd>
        {job.expected_count !== null && <><dt>Expected rows</dt><dd className="num">{job.expected_count}</dd></>}</dl>
      {job.errors.length > 0 && <details><summary>First errors</summary><ul className="plain small">{job.errors.map((e, i) => <li key={i}>row {e.row}: {e.message}</li>)}</ul></details>}
      <div className="actions">
        {job.has_rejected_file && <button onClick={() => void run(() => api.download(`/v1/imports/${job.id}/rejected.csv`, `${job.id}-rejected.csv`))}>Download rejected rows</button>}
        {done && job.accepted > 0 && <button className="primary" onClick={() => nav("/transactions")}>See explained transactions →</button>}
      </div>
    </section>
  );
}

function SourceList() {
  const { can } = useAuth();
  const r = useApi<{ items: Source[] }>("/v1/sources");
  const { busy, run } = useAction();
  const [name, setName] = useState("");
  const [trust, setTrust] = useState("reported");
  async function create() {
    const out = await run(() => api.post("/v1/sources", { name, max_trust: trust }), "Source created");
    if (out) { setName(""); r.reload(); }
  }
  async function setStatus(s: Source, status: string) {
    const out = await run(() => api.post(`/v1/sources/${s.id}/status`, { status }), `Source ${status}`);
    if (out) r.reload();
  }
  return (
    <>
      <Async r={r} what="sources" empty={(d) => d.items.length === 0}>
        {(d) => <div className="table-wrap"><table className="table">
          <thead><tr><th>Source</th><th>Status</th><th>Health</th><th>Last event</th><th className="r">Events</th><th>Max trust</th><th>Connector</th><th>Verification</th><th /></tr></thead>
          <tbody>{d.items.map((s) => <tr key={s.id}><td>{s.name}<div className="muted small">{s.kind}{s.default_task_type && ` · ${s.default_task_type}`}</div></td><td>{s.status}</td>
            <td>{s.healthy ? <span className="ok-text">● healthy</span> : <span className="warn-text">▲ {s.stale ? "stale" : "unhealthy"}</span>}{s.health_note && <div className="small muted">{s.health_note}</div>}</td>
            <td className="small">{s.last_event_at ? <span title={dt(s.last_event_at)}>{ago(s.last_event_at)}</span> : "never"}</td><td className="r num">{num(s.events)}</td>
            <td>{s.max_trust}</td><td>{s.connector ?? "—"}</td><td className="small">{s.verification ?? "—"}</td>
            <td>{can("sources.manage") && (s.status === "active" ? <button className="small" disabled={busy} onClick={() => void setStatus(s, "paused")}>Pause</button> : <button className="small" disabled={busy} onClick={() => void setStatus(s, "active")}>Resume</button>)}</td></tr>)}</tbody>
        </table></div>}
      </Async>
      {can("sources.manage") && <form className="row panel" onSubmit={(e) => { e.preventDefault(); void create(); }}>
        <Field label="New source name">{(fid) => <input id={fid} value={name} onChange={(e) => setName(e.target.value)} placeholder="urn:example:helpdesk" />}</Field>
        <Field label="Maximum trust" hint="Authoritative = can settle facts (e.g. a payment processor).">{(fid) => <select id={fid} value={trust} onChange={(e) => setTrust(e.target.value)}><option>reported</option><option>authoritative</option><option>derived</option></select>}</Field>
        <button className="primary" disabled={busy || name.length < 3}>Add source</button>
      </form>}
    </>
  );
}

function History() {
  const r = useApi<{ items: ImportJob[] }>("/v1/imports");
  return (
    <Async r={r} what="imports" empty={(d) => d.items.length === 0}>
      {(d) => <table className="table"><thead><tr><th>Created</th><th>File</th><th>Source</th><th>Status</th><th className="r">Accepted</th><th className="r">Dup</th><th className="r">Rejected</th></tr></thead>
        <tbody>{d.items.map((j) => <tr key={j.id}><td className="small nowrap">{dt(j.created_at)}</td><td>{j.filename}{j.dry_run && <Badge>dry run</Badge>}</td><td className="small">{j.source}</td>
          <td>{j.status}</td><td className="r num">{j.accepted}</td><td className="r num">{j.duplicate}</td><td className="r num">{j.rejected}</td></tr>)}</tbody></table>}
    </Async>
  );
}

function Connectors() {
  const { can } = useAuth();
  const r = useApi<{ items: { adapter: string; verification: string; mode: string; network: string }[] }>("/v1/connectors");
  const sources = useApi<{ items: Source[] }>("/v1/sources");
  const [adapter, setAdapter] = useState("");
  const [source, setSource] = useState("");
  const [secret, setSecret] = useState<Record<string, string> | null>(null);
  const { busy, run } = useAction();
  async function connect() {
    const out = await run(() => api.post<Record<string, string>>(`/v1/sources/${source}/connector`, { adapter }), "Connector attached");
    if (out) { setSecret(out); sources.reload(); }
  }
  return (
    <Async r={r} what="connectors">
      {(d) => <>
        <table className="table"><caption>Connector matrix. "fixture-tested" means verified against recorded sample payloads only, not a live vendor account.</caption>
          <thead><tr><th>Adapter</th><th>Mode</th><th>Verification</th><th>Network</th></tr></thead>
          <tbody>{d.items.map((c) => <tr key={c.adapter}><td>{c.adapter}</td><td>{c.mode}</td><td><Badge tone="info">{c.verification}</Badge></td><td className="small">{c.network}</td></tr>)}</tbody></table>
        {can("sources.manage") && <div className="panel">
          <h2>Attach a connector to a source</h2>
          <div className="row">
            <Field label="Source">{(fid) => <select id={fid} value={source} onChange={(e) => setSource(e.target.value)}><option value="">Choose…</option>{sources.data?.items.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>}</Field>
            <Field label="Adapter">{(fid) => <select id={fid} value={adapter} onChange={(e) => setAdapter(e.target.value)}><option value="">Choose…</option>{d.items.map((c) => <option key={c.adapter}>{c.adapter}</option>)}</select>}</Field>
            <button className="primary" disabled={busy || !source || !adapter} onClick={() => void connect()}>Attach and issue signing secret</button>
          </div>
          {secret && <div className="banner warn" role="alert"><strong>Copy this signing secret now; it is not shown again.</strong>
            <JsonView value={{ webhook_url: secret.webhook_url, signing_secret: secret.signing_secret, signature: secret.signature }} /></div>}
        </div>}
      </>}
    </Async>
  );
}

function NewWorkspace() {
  const { switchTo } = useAuth();
  const [f, setF] = useState({ name: "", slug: "", industry: "ecommerce", currency: "USD", timezone: "UTC" });
  const { busy, run } = useAction();
  async function create() {
    const out = await run(() => api.post<{ id: string }>("/v1/workspaces", f), "Workspace created. You are its admin.");
    if (out) await switchTo(out.id);
  }
  return (
    <section className="panel">
      <h2>Create a workspace</h2>
      <p className="hint">A new, empty workspace for your own data. To explore first, switch to a demo workspace from the top bar (synthetic data).</p>
      <div className="form-grid">
        <Field label="Name">{(fid) => <input id={fid} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value, slug: f.slug || e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 40) })} />}</Field>
        <Field label="Slug">{(fid) => <input id={fid} value={f.slug} onChange={(e) => setF({ ...f, slug: e.target.value })} />}</Field>
        <Field label="Industry">{(fid) => <select id={fid} value={f.industry} onChange={(e) => setF({ ...f, industry: e.target.value })}>{["ecommerce", "insurance", "healthcare", "supply-chain", "professional-services", "other"].map((x) => <option key={x}>{x}</option>)}</select>}</Field>
        <Field label="Reporting currency">{(fid) => <input id={fid} value={f.currency} maxLength={3} onChange={(e) => setF({ ...f, currency: e.target.value.toUpperCase() })} />}</Field>
        <Field label="Timezone">{(fid) => <input id={fid} value={f.timezone} onChange={(e) => setF({ ...f, timezone: e.target.value })} />}</Field>
      </div>
      <button className="primary" disabled={busy || f.name.length < 2 || f.slug.length < 3} onClick={() => void create()}>Create workspace</button>
    </section>
  );
}
