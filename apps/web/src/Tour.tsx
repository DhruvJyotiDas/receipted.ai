import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { TOUR_DONE, TOUR_START } from "./auth";

interface Step { to: string; title: string; body: string; try?: string }

/** A guided walk through the product for first-time visitors. It only navigates and explains; it changes no data. */
const STEPS: Step[] = [
  {
    to: "/", title: "Welcome to Receipted",
    body: "Receipted follows every customer request handled by people, AI agents or both, decides whether it really "
      + "succeeded, and works out what it cost and what it was worth. Every number is backed by evidence you can open. "
      + "Everything in this demo is synthetic.",
  },
  {
    to: "/", title: "Overview: the bottom line",
    body: "Net value, ROI, cost per verified success and coverage for this workspace. Observed counts only what the "
      + "evidence proves; Modelled and Scenario add stated assumptions, so you can see how much each number depends on them.",
    try: "Switch between Observed, Modelled and Scenario at the top, or click any figure to see the cases behind it.",
  },
  {
    to: "/transactions", title: "Transactions: every request, with a verdict",
    body: "Each row is one business request, such as a refund, a claim or a delivery exception, with its outcome "
      + "(success, wrong, abandoned, still pending…) and its cost.",
    try: "Click any transaction to open its receipt: the evidence timeline, the rule that decided the outcome and the cost breakdown.",
  },
  {
    to: "/losses", title: "Loss investigation",
    body: "Where value is being lost, ranked by money at stake. Drivers are shown as leads to investigate, not as proven causes.",
  },
  {
    to: "/operations", title: "AI and human operations",
    body: "Compare AI releases, channels, teams and task types on the same footing: cost, success and value per transaction. "
      + "No individual employee rankings.",
  },
  {
    to: "/reviews", title: "Review queue",
    body: "When the evidence conflicts or the stakes are high, a person decides. Cases are ordered by money at risk, and "
      + "large corrections need a second approver.",
    try: "Use 'Sign out', then 'Reviewer' on the sign-in page to act on reviews yourself.",
  },
  {
    to: "/finance", title: "Costs and finance close",
    body: "Cost pools and rates turn time and usage into money. Statements are published, reproducible and never edited: "
      + "later corrections show up as visible differences.",
  },
  {
    to: "/scenarios", title: "Scenario lab",
    body: "Ask \"what if\": change a rate, an assumption or a policy and see which totals would move. Scenarios never touch the real ledger.",
  },
  {
    to: "/experiments", title: "Experiments",
    body: "Compare two ways of working, such as a new AI release against the current one, by net value per journey, with uncertainty shown.",
  },
  {
    to: "/policies", title: "Policy studio",
    body: "The rules that decide outcomes and value are versioned policies. A change to money needs an approver who did not write it.",
  },
  {
    to: "/sources", title: "Sources and imports",
    body: "Evidence arrives from files, webhooks and connectors. Every row gets a receipt, so nothing is counted without a trace back to its source.",
  },
  {
    to: "/", title: "That's the tour",
    body: "Other demo workspaces cover insurance claims, clinic scheduling, freight exceptions and advisory work: switch between "
      + "them with the menu at the top. You can replay this tour any time with the 'Tour' button.",
  },
];

const TOUR_STEP = "receipted.tour.step";

/** The tour stays open across reloads in this tab until the visitor finishes or skips it. */
export function useTour() {
  const [open, setOpen] = useState(() => sessionStorage.getItem(TOUR_START) === "1");
  return {
    open,
    start: () => { sessionStorage.setItem(TOUR_START, "1"); sessionStorage.setItem(TOUR_STEP, "0"); setOpen(true); },
    close: () => {
      sessionStorage.removeItem(TOUR_START);
      sessionStorage.removeItem(TOUR_STEP);
      localStorage.setItem(TOUR_DONE, "1");
      setOpen(false);
    },
  };
}

export function Tour({ onClose }: { onClose: () => void }) {
  const [i, setI] = useState(() => Math.min(Number(sessionStorage.getItem(TOUR_STEP)) || 0, STEPS.length - 1));
  const navigate = useNavigate();
  const steps = STEPS;
  const step = steps[i];
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    sessionStorage.setItem(TOUR_STEP, String(i));
    navigate(step.to);
    heading.current?.focus();
  }, [i, step.to, navigate]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const last = i === steps.length - 1;
  return (
    <aside className="tour" role="dialog" aria-modal="false" aria-labelledby="tour-title">
      <div className="tour-head">
        <span className="small muted">Guided tour · {i + 1} of {steps.length}</span>
        <button className="link" onClick={onClose} aria-label="Close the tour">✕</button>
      </div>
      <h2 id="tour-title" tabIndex={-1} ref={heading}>{step.title}</h2>
      <p>{step.body}</p>
      {step.try && <p className="tour-try"><strong>Try it:</strong> {step.try}</p>}
      <div className="tour-progress" aria-hidden="true"><span style={{ width: `${((i + 1) / steps.length) * 100}%` }} /></div>
      <div className="tour-actions">
        <button onClick={() => setI(i - 1)} disabled={i === 0}>Back</button>
        <span className="spacer" />
        {!last && <button className="link" onClick={onClose}>Skip tour</button>}
        <button className="primary" onClick={() => (last ? onClose() : setI(i + 1))}>{last ? "Start exploring" : "Next"}</button>
      </div>
    </aside>
  );
}
