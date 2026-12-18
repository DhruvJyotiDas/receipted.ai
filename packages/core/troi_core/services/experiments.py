"""Experiments: deterministic assignment, maturity windows and per-variant economics with uncertainty.

Randomised designs assign journeys by a keyed hash, so assignment is reproducible and cannot be steered. Results use
only *mature* journeys (closed, or opened at least ``maturity_days`` ago), report per-variant coverage, and compare
mean net value per journey with a Welch 95% interval. Observational designs are labelled as non-causal.
"""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_domain.money import fmt

from ..db import models as m
from ..ids import clock, new_id
from .common import Conflict, NotFound, ServiceError
from .metrics import build_rows

DESIGNS = ("randomized", "observational", "repricing")


def variant_for(experiment_id: str, journey_ref: str, variants: list[str]) -> str:
    h = int(hashlib.sha256(f"{experiment_id}:{journey_ref}".encode()).hexdigest()[:12], 16)
    return variants[h % len(variants)]


def assign(session: Session, tenant_id: str, exp: m.Experiment, journey_refs: list[str],
           explicit: dict[str, str] | None = None) -> list[dict[str, str]]:
    if exp.status not in ("draft", "running"):
        raise Conflict("invalid_transition", f"cannot assign to a {exp.status} experiment")
    out = []
    for ref in journey_refs:
        variant = (explicit or {}).get(ref) or variant_for(exp.id, ref, exp.variants)
        if variant not in exp.variants:
            raise ServiceError("invalid_variant", f"{variant} is not a variant")
        if exp.design == "randomized" and explicit and ref in explicit:
            raise ServiceError("invalid_assignment", "randomized experiments assign variants by hash; explicit choice is "
                                                     "only allowed for observational designs")
        existing = session.scalar(select(m.ExperimentAssignment).where(
            m.ExperimentAssignment.experiment_id == exp.id, m.ExperimentAssignment.journey_ref == ref))
        if existing is None:
            session.add(m.ExperimentAssignment(id=new_id("asg"), tenant_id=tenant_id, experiment_id=exp.id,
                                               journey_ref=ref, variant=variant, exposed=True, assigned_at=clock.now()))
            out.append({"journey": ref, "variant": variant})
        else:
            out.append({"journey": ref, "variant": existing.variant})
    return out


def _welch(a: list[Decimal], b: list[Decimal]) -> dict[str, Any] | None:
    if len(a) < 2 or len(b) < 2:
        return None
    fa, fb = [float(x) for x in a], [float(x) for x in b]
    ma, mb = sum(fa) / len(fa), sum(fb) / len(fb)
    va = sum((x - ma) ** 2 for x in fa) / (len(fa) - 1)
    vb = sum((x - mb) ** 2 for x in fb) / (len(fb) - 1)
    se = math.sqrt(va / len(fa) + vb / len(fb))
    diff = mb - ma
    if se == 0:
        return {"difference": f"{diff:.2f}", "low": f"{diff:.2f}", "high": f"{diff:.2f}", "standard_error": "0.00"}
    return {"difference": f"{diff:.2f}", "low": f"{diff - 1.96 * se:.2f}", "high": f"{diff + 1.96 * se:.2f}",
            "standard_error": f"{se:.4f}"}


def results(session: Session, exp_id: str, view: str = "scenario") -> dict[str, Any]:
    exp = session.get(m.Experiment, exp_id)
    if exp is None:
        raise NotFound("experiment")
    assignments = {a.journey_ref: a.variant for a in session.scalars(
        select(m.ExperimentAssignment).where(m.ExperimentAssignment.experiment_id == exp.id))}
    cutoff_open = clock.now() - timedelta(days=exp.maturity_days)
    journeys = {j.external_ref: j for j in session.scalars(select(m.Journey).where(
        m.Journey.external_ref.in_(list(assignments))))}
    mature = {ref for ref, j in journeys.items() if j.status == "closed" or j.opened_at <= cutoff_open}
    rows = [r for r in build_rows(session, view=view) if r.journey in assignments]
    per: dict[str, dict[str, Any]] = {v: {"assigned": 0, "mature": 0, "rows": []} for v in exp.variants}
    for ref, variant in assignments.items():
        per[variant]["assigned"] += 1
        if ref in mature:
            per[variant]["mature"] += 1
    for r in rows:
        if r.journey in mature:
            per[assignments[r.journey]]["rows"].append(r)
    out_variants = []
    journey_nets: dict[str, list[Decimal]] = {}
    for variant, info in per.items():
        rs = info["rows"]
        by_journey: dict[str, list] = defaultdict(list)
        for r in rs:
            by_journey[r.journey].append(r)
        complete_journeys = {j: g for j, g in by_journey.items() if all(r.complete for r in g)}
        nets = [sum((r.net for r in g if r.net is not None), Decimal(0)) for g in complete_journeys.values()]
        journey_nets[variant] = nets
        cost = sum((r.handling_cost for r in rs if r.handling_cost is not None), Decimal(0))
        successes = len({r.journey for r in rs if r.success_objective})
        unknown_cost = any(r.handling_cost is None for r in rs)
        out_variants.append({
            "variant": variant, "assigned": info["assigned"], "mature": info["mature"],
            "evaluated_journeys": len(by_journey), "complete_journeys": len(complete_journeys),
            "success_rate": f"{(Decimal(successes) / len(by_journey) * 100):.1f}" if by_journey else None,
            "cost_per_success": None if unknown_cost or not successes else fmt(cost / successes),
            "mean_net_per_journey": fmt(sum(nets, Decimal(0)) / len(nets)) if nets else None,
            "total_handling_cost": fmt(cost),
        })
    comparison = None
    if len(exp.variants) >= 2:
        control, *others = exp.variants
        comparison = [{"variant": v, "versus": control, **(_welch(journey_nets[control], journey_nets[v]) or
                                                           {"difference": None, "note": "need at least 2 complete journeys per arm"})}
                      for v in others]
    guardrails = []
    for g in exp.guardrails or []:
        metric, limit = g.get("metric"), g.get("max_increase_pct")
        guardrails.append({"metric": metric, "limit": limit, "status": "monitor manually" if metric is None else "reported"})
    return {"experiment": {"id": exp.id, "name": exp.name, "status": exp.status, "design": exp.design,
                           "variants": exp.variants, "maturity_days": exp.maturity_days, "hypothesis": exp.hypothesis,
                           "decision": exp.decision},
            "view": view, "variants": out_variants, "comparison": comparison, "guardrails": guardrails,
            "interpretation": ("Randomised assignment: differences estimate the effect of the variant within the "
                               "stated interval." if exp.design == "randomized" else
                               "Not randomised: differences are associations and may reflect who was routed to each "
                               "variant, not the effect of the variant."),
            "immature_excluded": sum(v["assigned"] - v["mature"] for v in out_variants)}
