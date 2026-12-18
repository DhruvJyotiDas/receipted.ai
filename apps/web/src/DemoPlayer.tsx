import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

/**
 * A self-playing walkthrough: an animated cursor moves to real elements of the product and clicks them, with a caption
 * for each step. It only navigates, filters, opens and expands things; it never submits, approves or edits anything,
 * so watching it changes no data.
 */

type Find = () => Element | null | undefined;
type Action = "click" | "point" | { select: string };
interface Step {
  caption: string;
  target?: Find;
  route?: string;
  act?: Action;
  dwell?: number;
}

export const AUTOPLAY = "receipted.autoplay";

const q = (sel: string): Find => () => document.querySelector(sel);
const byText = (sel: string, re: RegExp): Find => () => [...document.querySelectorAll(sel)].find((e) => re.test(e.textContent?.trim() ?? ""));
const nav = (path: string): Find => () => [...document.querySelectorAll<HTMLAnchorElement>(".rail a")]
  .find((a) => new URL(a.href).pathname === path);

const STEPS: Step[] = [
  { target: q(".page-head h1"), act: "point", caption: "This is Receipted. It follows every customer request, whether a person, an AI agent or both handled it, and proves what it cost and what it was worth." },
  { target: q(".page .stat"), act: "point", caption: "The bottom line for this workspace: net value, ROI and cost per verified success. Every figure is computed from evidence on the server ledger." },
  { target: byText(".basis label", /^Observed/), caption: "Observed counts only what the evidence proves. Let's switch to it…" },
  { target: byText(".basis label", /^Modelled/), caption: "Modelled adds signed-off estimates, such as the value of a correctly closed case." },
  { target: byText(".basis label", /^Scenario/), caption: "Scenario adds assumptions you control. Comparing the three shows how much each number depends on assumptions." },
  { route: "/transactions", caption: "Now the transactions behind those numbers." },
  { target: () => byText(".page label", /^Outcome/)()?.querySelector("select"), act: { select: "wrong" }, caption: "Every request gets a verdict: success, wrong, looped, no answer… Let's filter to the ones that went wrong." },
  { target: q('.page table a[href^="/transactions/"]'), caption: "Open one to see its receipt.", dwell: 1800 },
  { target: q(".receipt-head"), act: "point", caption: "The receipt: the outcome, the exact rule that decided it, how strong the evidence is, and which policy version applied." },
  { target: q(".reason"), act: "point", caption: "Why, in plain words. No black box: the decision cites the evidence it used." },
  { target: byText('[role="tab"], .tabs button', /^Evidence timeline/), caption: "The evidence timeline lists every event from every system, in order." },
  { target: q(".timeline .tl-item"), caption: "Click any event to open the original source record…" },
  { target: q(".panel.source"), act: "point", caption: "…with its source, timestamps, trust level and the import receipt that proves where it came from." },
  { target: byText('[role="tab"], .tabs button', /^Ledger/), caption: "The ledger: costs, benefits and losses as append-only postings. Corrections add entries; nothing is edited in place." },
  { route: "/losses", caption: "Where is money being lost?" },
  { target: q(".page table tbody tr td button.link"), caption: "Losses are ranked by money at stake. Expand one to see possible drivers. They are leads to investigate, not proven causes.", dwell: 3500 },
  { route: "/operations", caption: "AI and human operations compares AI releases, channels and teams on the same footing.", dwell: 3500 },
  { route: "/reviews", caption: "When evidence conflicts or the stakes are high, a person decides. Here is the review queue." },
  { target: q(".page table tbody button.link"), caption: "Cases are ordered by money at risk. Open one…" },
  { target: q(".review-detail h2"), act: "point", caption: "…to see the conflicting evidence and the exposure. Large corrections need a second approver.", dwell: 3500 },
  { route: "/finance", caption: "Costs and finance close uses cost pools and rates to turn time and usage into money. Published statements are never edited.", dwell: 3500 },
  { route: "/scenarios", caption: "The scenario lab shows how changing a rate or assumption would affect the totals without touching the real ledger.", dwell: 3500 },
  { route: "/experiments", caption: "Experiments compare ways of working, such as two AI releases, by net value per journey.", dwell: 3500 },
  { route: "/policies", caption: "The rules that decide outcomes and value are versioned policies." },
  { target: q(".selectable button.link"), caption: "Open a release to see its rules. A monetary change needs an approver who did not write it.", dwell: 3500 },
  { route: "/sources", caption: "Evidence comes in from files, webhooks and connectors, and every row gets a receipt.", dwell: 3500 },
  { route: "/", caption: "Explore on your own, or switch workspaces at the top to see insurance, clinic, freight and advisory examples.", dwell: 6000 },
];

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function chooseOption(el: Element, value: string) {
  const select = el as HTMLSelectElement;
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")?.set?.call(select, value);
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

export function useAutoplay() {
  const [playing, setPlaying] = useState(() => sessionStorage.getItem(AUTOPLAY) === "1");
  const play = () => { sessionStorage.setItem(AUTOPLAY, "1"); setPlaying(true); };
  const stop = useCallback(() => { sessionStorage.removeItem(AUTOPLAY); setPlaying(false); }, []);
  return { playing, play, stop };
}

export function DemoPlayer({ onStop }: { onStop: () => void }) {
  const navigate = useNavigate();
  const [i, setI] = useState(0);
  const [caption, setCaption] = useState("Starting the demo…");
  const [pos, setPos] = useState({ x: window.innerWidth / 2, y: window.innerHeight / 2 });
  const [ring, setRing] = useState<DOMRect | null>(null);
  const [clicking, setClicking] = useState(false);
  const [paused, setPaused] = useState(false);
  const pausedRef = useRef(false);
  pausedRef.current = paused;

  // BrowserRouter can return a new navigate function on each route change.
  const navRef = useRef(navigate);
  navRef.current = navigate;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onStop(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onStop]);

  useEffect(() => {
    let cancelled = false;
    const hold = async (ms: number) => {
      while (!cancelled && (ms > 0 || pausedRef.current)) {
        const tick = ms > 0 ? Math.min(100, ms) : 100;
        const start = performance.now();
        await sleep(tick);
        if (!pausedRef.current) ms -= performance.now() - start;
      }
      return !cancelled;
    };
    const waitFor = async (find: Find, ms: number) => {
      for (let elapsed = 0; elapsed <= ms; elapsed += 150) {
        if (!(await hold(elapsed ? 150 : 0))) return null;
        const el = find();
        if (el instanceof HTMLElement && el.offsetParent !== null) return el;
      }
      return null;
    };
    const act = async (el: HTMLElement, how: Action) => {
      if (!(await hold(0)) || !el.isConnected) return;
      const still = reduced();
      el.scrollIntoView({ block: "center", behavior: still ? "auto" : "smooth" });
      if (!(await hold(still ? 50 : 450)) || !el.isConnected) return;
      const r = el.getBoundingClientRect();
      setRing(r);
      setPos({ x: r.left + Math.min(r.width / 2, 60), y: r.top + Math.min(r.height / 2, 18) });
      if (!(await hold(still ? 300 : 1100)) || how === "point") return;
      setClicking(true);
      if (!(await hold(180))) return;
      if (el.isConnected) {
        if (typeof how === "object") chooseOption(el, how.select);
        else el.click();
      }
      if (await hold(220)) setClicking(false);
    };
    void (async () => {
      navRef.current("/");
      await hold(150);
      for (let n = 0; n < STEPS.length && !cancelled; n++) {
        const step = STEPS[n];
        setI(n);
        setCaption(step.caption);
        setRing(null);
        const rail = document.querySelector(".rail");
        if (step.route && rail && getComputedStyle(rail).display === "none") {
          const menu = document.querySelector<HTMLButtonElement>(".topbar .menu");
          if (menu) await act(menu, "click");
        }
        const find = step.route ? nav(step.route) : step.target;
        const el = find ? await waitFor(find, step.route ? 1200 : 4500) : null;
        if (cancelled) return;
        if (el) await act(el, step.act ?? "click");
        else if (step.route) navRef.current(step.route);
        await hold(step.dwell ?? Math.max(2600, step.caption.length * 38));
      }
      if (!cancelled) onStop();
    })();
    return () => { cancelled = true; };
  }, [onStop]);

  return (
    <>
      {ring && <div className="demo-ring" aria-hidden="true"
        style={{ left: ring.left - 6, top: ring.top - 6, width: ring.width + 12, height: ring.height + 12 }} />}
      <div className={`demo-cursor${clicking ? " clicking" : ""}`} aria-hidden="true" style={{ transform: `translate(${pos.x}px, ${pos.y}px)` }}>
        <svg width="26" height="30" viewBox="0 0 26 30"><path d="M2 2 L2 24 L8 18.5 L12.5 28 L16.5 26.2 L12 17 L20 17 Z" fill="#111827" stroke="#fff" strokeWidth="2" strokeLinejoin="round" /></svg>
        <span className="demo-click" />
      </div>
      <aside className="demo-bar" aria-label="Demo playback">
        <div role="status" aria-atomic="true">
          <span className="demo-step small">Demo · {i + 1} of {STEPS.length}</span>
          <p>{caption}</p>
        </div>
        <div className="demo-progress" aria-hidden="true"><span style={{ width: `${((i + 1) / STEPS.length) * 100}%` }} /></div>
        <div className="demo-actions">
          <button onClick={() => setPaused(!paused)}>{paused ? "Resume" : "Pause"}</button>
          <button className="primary" onClick={onStop}>Stop and explore</button>
        </div>
      </aside>
    </>
  );
}
