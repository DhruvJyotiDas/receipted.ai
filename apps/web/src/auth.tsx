import { createContext, useCallback, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, setSession, setUnauthorizedHandler } from "./api";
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
      if (m.workspace) setSession(sessionStorage.getItem("troi.csrf"), m.workspace.id);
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
    setSession(sessionStorage.getItem("troi.csrf"), ws);
    await refresh();
  }, [refresh]);

  if (!checked) return <div className="state" role="status">Loading…</div>;
  if (!me) return <Login onDone={refresh} />;
  const can = (perm: string) => me.permissions.includes(perm);
  return <Ctx.Provider key={me.workspace?.id} value={{ me, can, logout, switchTo, refresh }}><div key={me.workspace?.id} style={{ display: "contents" }}>{children}</div></Ctx.Provider>;
}

function Login({ onDone }: { onDone: () => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [hints, setHints] = useState<{ demo: boolean; hosted: boolean } | null>(null);
  useEffect(() => { api.get<{ demo: boolean; hosted: boolean }>("/v1/auth/hints").then(setHints, () => setHints(null)); }, []);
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
      <form onSubmit={submit} aria-labelledby="login-title">
        <h1 id="login-title">Transaction ROI</h1>
        <p className="muted">Sign in to your workspace.</p>
        <label htmlFor="email">Email</label>
        <input id="email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
        <label htmlFor="password">Password</label>
        <input id="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        {error && <div className="field-error" role="alert">{error}</div>}
        <button className="primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        {hints?.demo && (hints.hosted
          ? <p className="hint">Demo: sign in as a demo user such as <code>analyst@demo.local</code> with the password you were given. All data here is synthetic.</p>
          : <p className="hint">Local demo: users such as <code>analyst@demo.local</code>; the password is in <code>var/demo-credentials.txt</code>. All demo data is synthetic.</p>)}
      </form>
    </main>
  );
}
