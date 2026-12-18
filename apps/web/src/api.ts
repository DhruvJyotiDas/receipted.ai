// API client: same-origin cookie session, CSRF header on unsafe methods, workspace header, typed errors.

export class ApiError extends Error {
  status: number;
  code: string;
  detail: unknown;
  requestId?: string;
  constructor(status: number, code: string, message: string, detail?: unknown, requestId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.requestId = requestId;
  }
  get offline() {
    return this.status === 0;
  }
  get denied() {
    return this.status === 403;
  }
}

// The CSRF token is shared by every tab of this browser (like the session cookie); the workspace stays per tab.
let csrf: string | null = localStorage.getItem("troi.csrf") ?? sessionStorage.getItem("troi.csrf");  // older builds kept it per tab
if (csrf) localStorage.setItem("troi.csrf", csrf);
sessionStorage.removeItem("troi.csrf");
let workspace: string | null = sessionStorage.getItem("troi.workspace");
let onUnauthorized: (() => void) | null = null;

export function setSession(token: string | null, ws: string | null) {
  csrf = token;
  workspace = ws;
  if (token) localStorage.setItem("troi.csrf", token);
  else localStorage.removeItem("troi.csrf");
  if (ws) sessionStorage.setItem("troi.workspace", ws);
  else sessionStorage.removeItem("troi.workspace");
}

export function currentWorkspace() {
  return workspace;
}

export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

async function request<T>(method: string, path: string, body?: unknown, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { accept: "application/json" };
  if (workspace) headers["x-workspace"] = workspace;
  if (method !== "GET" && csrf) headers["x-csrf-token"] = csrf;
  let payload: BodyInit | undefined;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers["content-type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let res: Response;
  try {
    res = await fetch(path, { method, headers, body: payload, credentials: "same-origin", ...init });
  } catch {
    throw new ApiError(0, "offline", "Cannot reach the server. Check your connection; data shown may be stale.");
  }
  const rid = res.headers.get("x-request-id") ?? undefined;
  if (res.status === 401 && onUnauthorized && !path.endsWith("/auth/login")) onUnauthorized();
  const type = res.headers.get("content-type") ?? "";
  if (!res.ok) {
    let code = "http_" + res.status;
    let message = res.statusText || "Request failed";
    let detail: unknown;
    if (type.includes("json")) {
      const j = await res.json().catch(() => null);
      if (j?.error) ({ code, message, detail } = j.error);
    }
    throw new ApiError(res.status, code, message, detail, rid);
  }
  if (type.includes("json")) return (await res.json()) as T;
  return (await res.blob()) as unknown as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body ?? {}),
  upload: <T>(path: string, form: FormData) => request<T>("POST", path, form),
  async download(path: string, filename: string) {
    const blob = await request<Blob>("GET", path);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  },
};

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? "?" + s : "";
}
