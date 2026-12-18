import { createContext, useCallback, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, setSession, setUnauthorizedHandler } from "./api";
import { AUTOPLAY } from "./DemoPlayer";
import { setDefaultTimezone } from "./format";

export interface Workspace { id: string; slug: string; name: string; kind: string; industry: string | null; currency: string; timezone: string; roles?: string[] }
export interface Me {
  user: { id: string; name: string; email: string } | null;
  workspace: Workspace | null;
  roles: string[];
  permissions: string[];
  workspaces: Workspace[];
  demo_mode: boolean;
}

interface AuthState {
  me: Me | null;
  can: (perm: string) => boolean;
  logout: () => Promise<void>;
  switchTo: (ws: string) => Promise<void>;
  refresh: () => Promise<void>;
}

const Ctx = createContext<AuthState>(null as unknown as AuthState);
export const useAuth = () => useContext(Ctx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const m = await api.get<Me>("/v1/auth/me");
      setDefaultTimezone(m.workspace?.timezone);
      setMe(m);
      if (m.workspace) setSession(localStorage.getItem("troi.csrf"), m.workspace.id);
    } catch {
      setMe(null);
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => setMe(null));
    void refresh();
  }, [refresh]);

  const logout = useCallback(async () => {
    try {
      await api.post("/v1/auth/logout");
    } finally {
      setSession(null, null);
      setMe(null);
    }
  }, []);

  const switchTo = useCallback(async (ws: string) => {
    await api.post("/v1/auth/switch", { workspace: ws });
    setSession(localStorage.getItem("troi.csrf"), ws);
    await refresh();
  }, [refresh]);

  if (!checked) return <div className="state" role="status">Loading…</div>;
  if (!me) return <Login onDone={refresh} />;
  const can = (perm: string) => me.permissions.includes(perm);
  return <Ctx.Provider key={me.workspace?.id} value={{ me, can, logout, switchTo, refresh }}><div key={me.workspace?.id} style={{ display: "contents" }}>{children}</div></Ctx.Provider>;
}

interface Hints { demo: boolean; hosted: boolean; guest_roles: string[] }
export const TOUR_DONE = "receipted.tour.done";
export const TOUR_START = "receipted.tour.start";
const ROLE_LABEL: Record<string, string> = {
  reviewer: "Reviewer", policy_author: "Policy author", finance_approver: "Finance approver", auditor: "Auditor",
};

function Login({ onDone }: { onDone: () => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [hints, setHints] = useState<Hints | null>(null);
  const roles = hints?.demo ? hints.guest_roles : [];
  const allowAnalyst = roles.includes("analyst");
  const otherRoles = roles.filter((role) => role !== "analyst");
  useEffect(() => { api.get<Hints>("/v1/auth/hints").then(setHints, () => setHints(null)); }, []);
  async function guest(role: string, watch = false) {
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<{ csrf_token: string; workspace: Workspace }>("/v1/auth/demo", { role });
      setSession(r.csrf_token, r.workspace.id);
      if (watch) {
        sessionStorage.removeItem(TOUR_START);
        sessionStorage.setItem(AUTOPLAY, "1");
      } else {
        sessionStorage.removeItem(AUTOPLAY);
        if (!localStorage.getItem(TOUR_DONE)) sessionStorage.setItem(TOUR_START, "1");
      }
      await onDone();
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<{ csrf_token: string; workspace: Workspace }>("/v1/auth/login", { email, password });
      setSession(r.csrf_token, r.workspace.id);
      await onDone();
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="login">
      <div className="login-layout">
        <section className="login-intro" aria-labelledby="login-title">
          <div className="brand"><span className="brand-mark" aria-hidden="true" />Receipted</div>
          <h1 id="login-title">Know what each transaction was worth.</h1>
          <p>Connect outcomes to cost and follow the evidence behind every dollar.</p>
          <figure className="login-receipt">
            <figcaption>Example transaction <span>Refund request</span></figcaption>
            <dl>
              <dt>Outcome</dt><dd><span className="badge l-wrong">Wrong</span></dd>
              <dt>Handling cost</dt><dd>$1.20</dd>
              <dt>Outcome loss</dt><dd>$5.00</dd>
              <dt className="receipt-total">Net value</dt><dd className="receipt-total">−$6.20</dd>
            </dl>
          </figure>
        </section>
        <div className="login-access">
          {roles.length > 0 && (
            <section className="guest" aria-labelledby="guest-title">
              <h2 id="guest-title">Try the demo</h2>
              <p className="muted">Explore a workspace with synthetic data. No account needed.</p>
              {allowAnalyst && <>
                <button type="button" className="primary" disabled={busy} onClick={() => void guest("analyst", true)}><span aria-hidden="true">▶</span> Watch the demo</button>
                <button type="button" disabled={busy} onClick={() => void guest("analyst")}>Explore as an analyst</button>
              </>}
              {otherRoles.length > 0 && (
                <details className="guest-options">
                  <summary>Explore in another role</summary>
                  <div className="guest-roles">
                    {otherRoles.map((role) => (
                      <button type="button" key={role} disabled={busy} onClick={() => void guest(role)}>{ROLE_LABEL[role] ?? role}</button>
                    ))}
                  </div>
                </details>
              )}
            </section>
          )}
          {error && <div className="banner bad" role="alert">{error}</div>}
          <form onSubmit={submit} aria-labelledby="account-title">
            <h2 id="account-title">Sign in</h2>
            <label htmlFor="email">Email</label>
            <input id="email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
            <label htmlFor="password">Password</label>
            <input id="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            <button className={roles.length > 0 ? "" : "primary"} disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
            {hints?.demo && !hints.hosted &&
              <p className="hint">Local demo credentials are in <code>var/demo-credentials.txt</code>.</p>}
          </form>
        </div>
      </div>
    </main>
  );
}
