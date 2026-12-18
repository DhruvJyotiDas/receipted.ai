"""Offline benchmark harness: outcome methods and cost allocation on held-out synthetic evidence.

What this measures, and what it does not:

* The data comes from the synthetic generator (``synth``), which writes each journey from a *story*. The story's
  intended outcome is the answer key and is never given to any method. Because the deterministic policy packs were
  written for the same event vocabulary, results show **correctness against intent on synthetic data**. They say
  nothing about accuracy on real customer records: business accuracy stays **unvalidated** until independently
  labelled customer data exists. No competitor is compared.
* Two scenarios: ``annotated`` (turns carry intent/slot annotations, as some platforms emit) and ``unannotated``
  (annotations stripped, so loop detection must rely on text similarity, closer to raw transcripts).
* Methods: ``status_only`` (labels from end/transfer/failure status alone, the common containment metric),
  ``similarity`` (local prototype classifier on transcript text only, no training data), ``supervised`` (nearest-
  centroid classifier trained on the train split's transcripts and labels), ``rules`` (the production policy engine:
  authoritative checks, sequence rules and local similarity), and ``hybrid`` (rules first; where rules abstain, the
  similarity suggestion). The class ``pending`` means "no outcome assigned": the engine is waiting on declared
  evidence or has routed the case to a person. Rules never abstain in that sense, so hybrid equals rules here; in
  the product the model suggestion on a routed case is advisory and never assigns the label.
* Splits to prevent leakage: by time (train before a cutoff, test after), by customer and by journey (hash buckets).
  The synthetic generator uses one customer per journey, so the customer and journey splits coincide here.
* Net-value error re-values every test transaction with the real valuation engine under each method's label (via
  the adjudication path) and compares it with the value under the intended label. Abstentions have no value and are
  reported as reduced coverage, not as zero error.
"""

from __future__ import annotations

import hashlib
import json
import platform
import random
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from troi_domain.allocation import CostPool, PoolConsumer, allocate_pool
from troi_domain.envelope import SourcePolicy, canonical, digest, to_event
from troi_domain.evaluate import evaluate_journey
from troi_domain.model import EvidenceSet
from troi_domain.reconstruct import extract_work, reconstruct
from troi_domain.semantic import (
    Calibrator,
    CentroidClassifier,
    build_request,
    classification_report,
    train_centroids,
)
from troi_policies.compiler import Scope
from troi_policies.packs import PackRegistry, labour_lookup

from . import synth

SOURCES = {"urn:demo:helpdesk": "authoritative", "urn:demo:chatbot": "reported", "urn:demo:voice": "authoritative",
           "urn:demo:processor": "authoritative"}
NOW = datetime(2027, 1, 31, tzinfo=UTC)  # well after the synthetic window: deadlines have passed
TIME_CUTOFF = datetime(2026, 12, 2, tzinfo=UTC)
CLASSES = ("success", "wrong", "looped", "errored", "no_answer", "pending")
REVIEW_MINUTES = Decimal(4)  # assumption for the review-cost report; configurable via run(review_minutes=...)


@dataclass
class Case:
    journey: str
    transaction: str
    customer: str
    started_at: datetime  # journey start: splits are by journey so no journey spans train and test
    truth: str  # intended label, or "pending"
    turns: list[tuple[str, str, str]]
    status: dict[str, Any]
    rules: str | None
    rules_state: str
    needs_review: bool
    values: dict[str, Decimal | None] = field(default_factory=dict)  # label -> scenario net


def _bucket(key: str, n: int = 10) -> int:
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) % n


def _normalize(raw: Sequence[Mapping[str, Any]]) -> list:
    policies = {name: SourcePolicy(name, trust) for name, trust in SOURCES.items()}
    canon = [canonical(r, policies[r["source"]]) for r in raw]
    index: dict[tuple[str, str], str] = {}
    for c in canon:
        if c["journey_ref"]:
            for o in c["objects"]:
                index.setdefault((o["type"], o["id"]), c["journey_ref"])
    events, seen = [], set()
    for i, c in enumerate(canon):
        key = (c["source"], c["source_event_id"])
        if key in seen:
            continue
        seen.add(key)
        journey = c["journey_ref"] or next((index[(o["type"], o["id"])] for o in c["objects"]
                                            if (o["type"], o["id"]) in index), None)
        events.append(to_event({**c, "digest": digest(c)}, event_id=f"ev{i:06d}", received_at=NOW,
                               journey=journey, transaction=c["transaction_ref"]))
    return events


def _strip_annotations(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for e in raw:
        if e["type"] == "conversation.turn":
            e = {**e, "data": {k: v for k, v in e["data"].items() if k not in ("intent", "requested_slot", "state")}}
        out.append(e)
    return out


def status_only(status: Mapping[str, Any]) -> str | None:
    """What a status dashboard would report: failure, timeout, transfer or a normal end."""
    if status.get("failed"):
        return "errored"
    if status.get("end_reason") == "timeout":
        return "no_answer"
    if status.get("transferred"):
        return "looped"
    if status.get("end_reason") in ("customer_left", "completed", "refund_reissued"):
        return "success"
    return None


def build_cases(raw: list[dict[str, Any]], stories: Sequence[synth.Story], registry: PackRegistry) -> list[Case]:
    events = _normalize(raw)
    by_journey: dict[str, list] = defaultdict(list)
    for e in events:
        if e.journey:
            by_journey[e.journey].append(e)
    truth = {tx: label for s in stories for tx, label in s.intended.items()}
    lookup = labour_lookup(registry.cards, "USD")
    cases: list[Case] = []
    for journey, evs in sorted(by_journey.items()):
        infos = reconstruct(evs)
        policies = {t.key: registry.compile(Scope(t.task_type, t.channel, "ecommerce"), t.started_at).content
                    for t in infos}
        evidence = EvidenceSet(events=evs, now=NOW, watermarks=dict.fromkeys(SOURCES, NOW),
                               source_health=dict.fromkeys(SOURCES, True))
        result = evaluate_journey(journey, infos, evidence, policies, registry.cards, lookup)
        forced: dict[str, dict[str, Decimal | None]] = defaultdict(dict)
        for label in CLASSES[:-1]:
            alt = evaluate_journey(journey, infos, evidence, policies, registry.cards, lookup,
                                   adjudications={t.key: {"label": label, "reason": "benchmark"} for t in infos})
            for t in alt.transactions:
                forced[t.info.key][label] = t.valuations["scenario"].net
        journey_start = min(t.started_at for t in infos) if infos else NOW
        journey_customer = next((e.actor_ref for e in evs if e.actor_type == "customer" and e.actor_ref), journey)
        for t in result.transactions:
            if t.info.key not in truth:
                continue
            tx_events = [e for e in evs if e.transaction == t.info.key]
            status = {"end_reason": t.info.end_reason,
                      "transferred": any(e.type in ("conversation.transferred", "call.transferred") for e in tx_events),
                      "failed": any(e.type == "task.failed" for e in tx_events)}
            turns = [(e.id, str(e.actor_type or "unknown"), str(e.get("data.text") or ""))
                     for e in tx_events if e.type == "conversation.turn" and e.get("data.text")]
            cases.append(Case(journey, t.info.key, journey_customer, journey_start, truth[t.info.key], turns, status,
                              t.decision.label, t.decision.state, t.decision.needs_review, dict(forced[t.info.key])))
    return cases


def _predict(case: Case, method: str, sim: Any, sup: CentroidClassifier | None
             ) -> tuple[str | None, float | None]:
    labels = CLASSES[:-1]
    if method == "status_only":
        return status_only(case.status), None
    if method in ("similarity", "supervised"):
        clf = sim if method == "similarity" else sup
        if clf is None or not case.turns:
            return None, None
        out = clf.judge(build_request(case.transaction, None, labels, case.turns))
        return (None if out["label"] == "abstain" else out["label"]), float(out["score"])
    if method == "rules":
        if case.rules is None:
            # "pending" means no outcome assigned yet: waiting on declared evidence, or held open and routed to a
            # person. Withholding a label is the correct response when final evidence never arrived.
            return "pending", None
        return case.rules, None
    if method == "hybrid":
        label, _ = _predict(case, "rules", sim, sup)
        return (label, None) if label is not None else _predict(case, "similarity", sim, sup)
    raise ValueError(method)


def _bootstrap(cases: Sequence[Case], preds: Mapping[str, str | None], metric: Callable[[Sequence[Case]], float],
               n: int = 300, seed: int = 11) -> tuple[float, float]:
    journeys = sorted({c.journey for c in cases})
    by_j: dict[str, list[Case]] = defaultdict(list)
    for c in cases:
        by_j[c.journey].append(c)
    rng = random.Random(seed)
    stats = []
    for _ in range(n):
        sample = [c for j in rng.choices(journeys, k=len(journeys)) for c in by_j[j]]
        stats.append(metric(sample))
    stats.sort()
    return round(stats[int(0.025 * n)], 4), round(stats[int(0.975 * n) - 1], 4)


def _net_errors(cases: Sequence[Case], preds: Mapping[str, str | None]) -> list[Decimal]:
    errs = []
    for c in cases:
        p = preds[c.transaction]
        if p is None or p == "pending" or c.truth == "pending":
            continue
        pred_v, true_v = c.values.get(p), c.values.get(c.truth)
        if pred_v is not None and true_v is not None:
            errs.append(pred_v - true_v)
    return errs


def _mae(errs: Sequence[Decimal]) -> Decimal | None:
    return sum((abs(e) for e in errs), Decimal(0)) / len(errs) if errs else None


def _method_metrics(test: Sequence[Case], preds: Mapping[str, str | None]) -> dict[str, Any]:
    def report(sample: Sequence[Case]) -> dict[str, Any]:
        return classification_report([(preds[c.transaction], c.truth) for c in sample])

    rep = report(test)
    errs = _net_errors(test, preds)
    mae, bias = _mae(errs), (sum(errs, Decimal(0)) / len(errs) if errs else None)
    rep["macro_f1_ci95"] = _bootstrap(test, preds, lambda s: report(s)["macro_f1"])
    rep["wrong_recall"] = rep["per_class"].get("wrong", {}).get("recall")
    rep["wrong_recall_ci95"] = _bootstrap(test, preds, lambda s: report(s)["per_class"].get("wrong", {})
                                          .get("recall", 0.0))
    rep["net_value"] = {"valued": len(errs), "mae": None if mae is None else f"{mae:.4f}",
                        "signed_bias": None if bias is None else f"{bias:.4f}",
                        "mae_ci95": _bootstrap(test, preds, lambda s: float(_mae(_net_errors(s, preds)) or 0))}
    return rep


def evaluate_methods(train: Sequence[Case], test: Sequence[Case], sim: Any) -> dict[str, Any]:
    examples = [(" ".join(t for _, _, t in c.turns), c.truth) for c in train if c.turns and c.truth != "pending"]
    sup = CentroidClassifier(train_centroids(examples, version="bench", data_source="benchmark train split")) \
        if examples else None
    out: dict[str, Any] = {}
    for method in ("status_only", "similarity", "supervised", "rules", "hybrid"):
        scored = {c.transaction: _predict(c, method, sim, sup) for c in test}
        preds = {k: v[0] for k, v in scored.items()}

        rep = _method_metrics(test, preds)
        if method in ("similarity", "supervised"):
            rep["calibration"] = _calibration(train, test, method, sim, sup)
        out[method] = rep
    return out


def _calibration(train: Sequence[Case], test: Sequence[Case], method: str, sim: Any,
                 sup: CentroidClassifier | None) -> dict[str, Any]:
    def pairs(cases: Sequence[Case]) -> list[tuple[float, bool]]:
        res = []
        for c in cases:
            label, score = _predict(c, method, sim, sup)
            if label is not None and score is not None:
                res.append((score, label == c.truth))
        return res

    cal = Calibrator(min_bin=10).fit(pairs(train))
    test_pairs = pairs(test)
    bins: dict[int, list[tuple[float, bool]]] = defaultdict(list)
    for score, ok in test_pairs:
        bins[cal._bin(score)].append((score, ok))
    ece, rows = 0.0, []
    for b, items in sorted(bins.items()):
        predicted = cal.rates[b] if cal.rates and cal.rates[b] is not None else None
        observed = sum(ok for _, ok in items) / len(items)
        if predicted is not None:
            ece += len(items) / max(1, len(test_pairs)) * abs(predicted - observed)
        rows.append({"bin": b, "n": len(items), "mean_raw": round(sum(s for s, _ in items) / len(items), 4),
                     "calibrated": None if predicted is None else round(predicted, 4), "observed": round(observed, 4)})
    used = sum(int(r["n"] or 0) for r in rows if r["calibrated"] is not None)
    return {"bins": rows, "expected_calibration_error": round(ece, 4), "fitted_on": "train split",
            "scored": len(test_pairs), "in_calibrated_bins": used,
            "note": "bins with fewer than 10 training examples stay uncalibrated and are excluded from the error"}


def allocation_comparison(raw: list[dict[str, Any]]) -> dict[str, Any]:
    """Flat (equal per transaction) versus measured active-seconds allocation of the weekly desk pools."""
    intervals = [w for w in extract_work(_normalize(raw)) if w.state == "active"]
    pools = synth.weekly_pools()
    diffs: list[Decimal] = []
    covered, total = Decimal(0), Decimal(0)
    for p in pools:
        start, end = datetime.fromisoformat(p["period_start"]), datetime.fromisoformat(p["period_end"])
        seconds: dict[str, Decimal] = defaultdict(Decimal)
        for w in intervals:
            if start <= w.start < end:
                seconds[w.transaction] += Decimal(int((w.end - w.start).total_seconds()))
        pool = CostPool(p["id"], p["currency"], Decimal(p["total"]), Decimal(p["idle"]), Decimal(p["excluded"]),
                        Decimal(p["unassigned"]), p["driver"], p["fallback"])
        distributable = pool.total - pool.idle - pool.excluded - pool.unassigned
        total += distributable
        if not seconds:
            continue
        measured = allocate_pool(pool, [PoolConsumer(tx, sec) for tx, sec in sorted(seconds.items())])
        flat_share = distributable / len(seconds)
        diffs += [abs(flat_share - amt) for amt in measured.allocated.values()]
        covered += sum(measured.allocated.values(), Decimal(0))
    return {"pools": len(pools), "transactions": len(diffs),
            "mean_abs_difference_flat_vs_measured": f"{(sum(diffs, Decimal(0)) / len(diffs)):.4f}" if diffs else None,
            "applicable_cost_covered_pct": f"{(100 * covered / total):.1f}" if total else None,
            "note": "Measured allocation follows recorded active seconds; flat splits each pool equally across the "
                    "transactions that used it. The difference is how far a flat split misstates each share; it is "
                    "not an accuracy figure."}


def run(journeys: int = 1200, seed: int = 2027, *, review_minutes: Decimal = REVIEW_MINUTES) -> dict[str, Any]:
    started = time.perf_counter()
    registry = PackRegistry()
    raw, stories = synth.generate(journeys, seed)
    from .services.semantic import local_method
    sim = local_method()
    splits = {
        "time": lambda c: c.started_at < TIME_CUTOFF,
        "customer": lambda c: _bucket("c:" + c.customer) < 7,
        "journey": lambda c: _bucket("j:" + c.journey) < 7,
    }
    scenarios: dict[str, Any] = {}
    for name, data in (("annotated", raw), ("unannotated", _strip_annotations(raw))):
        cases = build_cases(data, stories, registry)
        by_split = {}
        for split, is_train in splits.items():
            train = [c for c in cases if is_train(c)]
            test = [c for c in cases if not is_train(c)]
            assert not {c.journey for c in train} & {c.journey for c in test}, "journey leaked across the split"
            by_split[split] = {"train": len(train), "test": len(test),
                               "methods": evaluate_methods(train, test, sim)}
        rate = labour_lookup(registry.cards, "USD")("support_specialist", NOW)
        hourly = rate[0] if rate else None
        routed = sum(1 for c in cases if c.needs_review)
        scenarios[name] = {
            "transactions": len(cases), "class_support": dict(sorted(_counts(c.truth for c in cases).items())),
            "splits": by_split,
            "review_cost": {"routed_to_review": routed, "share": round(routed / len(cases), 4) if cases else 0,
                            "minutes_each_assumed": str(review_minutes),
                            "hourly_rate": None if hourly is None else f"{hourly:.2f}",
                            "estimated_cost": None if hourly is None else
                            f"{routed * review_minutes / 60 * hourly:.2f}"},
        }
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "data": {"generator": "troi_core.synth", "journeys": journeys, "seed": seed, "synthetic": True},
        "validity": "Synthetic correctness benchmark. Business accuracy is unvalidated until independently labelled "
                    "customer records exist. No competitor is compared.",
        "environment": {"python": platform.python_version(), "machine": platform.machine(),
                        "seconds": round(time.perf_counter() - started, 1)},
        "scenarios": scenarios,
        "allocation": allocation_comparison(raw),
        "gates": gates(scenarios),
    }


def _counts(items: Any) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for i in items:
        out[i] += 1
    return dict(out)


def gates(scenarios: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The proposed outcome and financial gates, measured on synthetic data only."""
    rows = []
    for name, sc in scenarios.items():
        m = sc["splits"]["time"]["methods"]
        hyb, rules = m["hybrid"], m["rules"]
        # Applicable baselines value (nearly) the same transactions as the hybrid: a method that abstains on most
        # cases can show a small error on the few it answers, which is not a like-for-like comparison.
        floor = hyb["coverage"] * 0.9
        baselines = {k: v for k, v in m.items() if k in ("status_only", "similarity", "supervised")
                     and v["coverage"] >= floor and v["net_value"]["mae"] is not None}
        best_name = min(baselines, key=lambda k: Decimal(baselines[k]["net_value"]["mae"]), default=None)
        best_base = baselines[best_name]["net_value"]["mae"] if best_name else None
        rows.append({
            "scenario": name,
            "outcome_quality": {"goal": "macro-F1 >= 0.85 and wrong-outcome recall >= 0.90 on held-out real cases",
                                "rules_macro_f1": rules["macro_f1"], "rules_wrong_recall": rules["wrong_recall"],
                                "met_on_synthetic": rules["macro_f1"] >= 0.85 and (rules["wrong_recall"] or 0) >= 0.90,
                                "status": "not validated: no labelled real cases available"},
            "financial_accuracy": {"goal": "at least 20% lower mean absolute net error than the strongest baseline",
                                   "hybrid_mae": hyb["net_value"]["mae"], "strongest_baseline": best_name,
                                   "strongest_baseline_mae": best_base,
                                   "excluded_low_coverage": sorted(k for k in ("status_only", "similarity", "supervised")
                                                                   if k not in baselines),
                                   "met_on_synthetic": None if best_base is None or hyb["net_value"]["mae"] is None
                                   else Decimal(hyb["net_value"]["mae"]) <= Decimal(best_base) * Decimal("0.8"),
                                   "status": "not validated: synthetic only"},
        })
    return rows


def markdown(result: Mapping[str, Any]) -> str:
    lines = ["# Benchmark (synthetic)", "", f"> {result['validity']}", "",
             f"Generated {result['generated_at']} from `{result['data']['generator']}` "
             f"({result['data']['journeys']} journeys, seed {result['data']['seed']}); "
             f"Python {result['environment']['python']}, {result['environment']['seconds']} s.", "",
             "## How to read this", "",
             "- The policy packs and the generator share one event vocabulary, so a near-perfect rules score is "
             "expected and is a **consistency check**, not evidence of accuracy on real data. The useful signals are "
             "where methods disagree, the gap to status-only reporting, and anything rules miss.",
             "- `pending` means no outcome assigned yet (waiting on declared evidence, or routed to a person). For a "
             "refund whose settlement never became final, withholding the label is the correct response.",
             "- `unannotated` strips intent and slot annotations from turns, so loop detection must work from text "
             "alone (English, Hinglish and Devanagari paraphrases).",
             "- Net MAE compares the value under each method's label with the value under the intended label, in the "
             "workspace currency per transaction. Methods that answer few cases are reported but excluded from the "
             "financial gate, because a small error on a small subset is not comparable.", ""]
    for name, sc in result["scenarios"].items():
        lines += [f"## Scenario: {name}", "", f"{sc['transactions']} transactions; class support "
                  + ", ".join(f"{k} {v}" for k, v in sc["class_support"].items()) + ".", ""]
        for split, data in sc["splits"].items():
            lines += [f"### Split by {split} (train {data['train']}, test {data['test']})", "",
                      "| Method | Macro-F1 (95% CI) | Wrong recall (95% CI) | Coverage | Abstentions | Net MAE | "
                      "Signed bias | Valued |",
                      "|---|---|---|---|---|---|---|---|"]
            for method, r in data["methods"].items():
                nv = r["net_value"]
                wr = "—" if r["wrong_recall"] is None else f"{r['wrong_recall']:.3f}"
                lo, hi = r["macro_f1_ci95"]
                wlo, whi = r["wrong_recall_ci95"]
                lines.append(f"| {method} | {r['macro_f1']:.3f} ({lo:.3f}–{hi:.3f}) | {wr} ({wlo:.3f}–{whi:.3f}) | "
                             f"{r['coverage']:.3f} | {r['abstentions']} | {nv['mae'] or '—'} | "
                             f"{nv['signed_bias'] or '—'} | {nv['valued']} |")
            lines.append("")
        rc = sc["review_cost"]
        lines += [f"Review routing: {rc['routed_to_review']} transactions ({rc['share']:.1%}); at "
                  f"{rc['minutes_each_assumed']} min each and {rc['hourly_rate']}/h that is about {rc['estimated_cost']} "
                  "(assumption, not measured).", ""]
        cal = sc["splits"]["time"]["methods"]["similarity"].get("calibration")
        if cal:
            lines += [f"Similarity calibration (time split): expected calibration error {cal['expected_calibration_error']} "
                      f"over {cal['in_calibrated_bins']} of {cal['scored']} scored test cases "
                      f"({len(cal['bins'])} score bins, fitted on the train split; {cal['note']}).", ""]
    a = result["allocation"]
    lines += ["## Cost allocation: flat versus measured", "",
              f"{a['transactions']} transaction shares across {a['pools']} weekly pools; mean absolute difference "
              f"{a['mean_abs_difference_flat_vs_measured']} USD per transaction; applicable cost covered "
              f"{a['applicable_cost_covered_pct']}%. {a['note']}", "", "## Proposed gates", ""]
    for g in result["gates"]:
        oq, fa = g["outcome_quality"], g["financial_accuracy"]
        lines += [f"- **{g['scenario']}**: outcome quality on synthetic data macro-F1 {oq['rules_macro_f1']}, wrong recall "
                  f"{oq['rules_wrong_recall']} (goal met on synthetic: {oq['met_on_synthetic']}; {oq['status']}). "
                  f"Financial: hybrid MAE {fa['hybrid_mae']} vs strongest applicable baseline "
                  f"{fa['strongest_baseline'] or 'none'} {fa['strongest_baseline_mae'] or ''} "
                  f"(low-coverage methods excluded: {', '.join(fa['excluded_low_coverage']) or 'none'}) "
                  f"(met on synthetic: {fa['met_on_synthetic']}; {fa['status']})."]
    return "\n".join(lines) + "\n"


def write(result: Mapping[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    j, md = out_dir / "latest.json", out_dir / "latest.md"
    j.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    md.write_text(markdown(result), encoding="utf-8")
    return j, md
