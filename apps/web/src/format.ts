// Display formatting only. All arithmetic happens on the server; these helpers never compute ROI.

export function money(value: string | null | undefined, currency = "USD", opts: { sign?: boolean } = {}): string {
  if (value === null || value === undefined || value === "") return "—";
  const negative = value.startsWith("-");
  const abs = negative ? value.slice(1) : value;
  const [int, frac = ""] = abs.split(".");
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const cents = (frac + "00").slice(0, 2);
  const symbol = currency === "USD" ? "$" : currency === "EUR" ? "€" : currency === "GBP" ? "£" : currency === "INR" ? "₹" : currency + " ";
  const body = `${symbol}${grouped}.${cents}`;
  if (negative) return `−${body}`;
  return opts.sign && value !== "0" && value !== "0.00" ? `+${body}` : body;
}

export function pct(value: string | null | undefined, opts: { sign?: boolean } = {}): string {
  if (value === null || value === undefined || value === "") return "—";
  const negative = value.startsWith("-");
  const abs = negative ? value.slice(1) : value;
  return `${negative ? "−" : opts.sign && Number(abs) !== 0 ? "+" : ""}${abs}%`;
}

export function num(value: number | string | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return Number(value).toLocaleString("en-US");
}

/** Workspace timezone, set at sign-in, so every page shows times on the same clock. */
let defaultTz: string | undefined;
export function setDefaultTimezone(tz: string | undefined): void { defaultTz = tz || undefined; }

export function dt(value: string | null | undefined, tz?: string): string {
  if (!value) return "—";
  const d = new Date(value);
  return d.toLocaleString("en-GB", { timeZone: tz ?? defaultTz, year: "numeric", month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function day(value: string | null | undefined, tz?: string): string {
  if (!value) return "—";
  return new Date(value).toLocaleDateString("en-GB", { timeZone: tz ?? defaultTz, year: "numeric", month: "short", day: "2-digit" });
}

export function ago(value: string | null | undefined): string {
  if (!value) return "never";
  const s = (Date.now() - new Date(value).getTime()) / 1000;
  if (s < 60) return `${Math.max(0, Math.round(s))}s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

export const LABELS: Record<string, string> = {
  success: "Success",
  wrong: "Wrong",
  errored: "Errored",
  looped: "Looped",
  no_answer: "No answer",
  pending: "Pending",
};

export const BASIS_HELP: Record<string, string> = {
  observed: "Observed: only costs and losses recorded by authoritative or reported evidence.",
  modelled: "Modelled: observed plus signed-off estimates (e.g. value of a correctly closed case).",
  scenario: "Scenario: modelled plus assumed penalties you can change in the Scenario lab.",
};
