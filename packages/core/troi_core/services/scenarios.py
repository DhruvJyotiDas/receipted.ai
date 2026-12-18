"""What-if analysis: re-run the engine over stored evidence with bounded overrides. Never writes postings.

Supported overrides (validated, no expressions):

* ``effects``: ``{effect_id: {"amount": "0.50"} | {"disabled": true}}`` for scenario or modelled effects only;
  observed amounts come from evidence and cannot be overridden.
* ``labels``: ``{transaction_ref: label}`` hypothetical adjudications.
* ``policy_release``: evaluate with a candidate release (by id) in place of the live release of the same policy.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_domain.evaluate import VIEWS, TransactionResult
from troi_domain.metrics import Row, summarize
from troi_domain.money import fmt

from ..db import models as m
from ..ids import clock
from .common import NotFound, ServiceError
from .evaluation import compute
from .registry import LIVE_STATUSES, PolicyResolver, release_doc

MAX_JOURNEYS = 2000
LABELS = ("success", "wrong", "errored", "looped", "no_answer")


def validate_overrides(raw: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(raw) - {"effects", "labels", "policy_release"}
    if unknown:
        raise ServiceError("invalid_override", f"unsupported overrides: {sorted(unknown)}")
    effects: dict[str, dict[str, Any]] = {}
    for eid, spec in (raw.get("effects") or {}).items():
        if not isinstance(spec, Mapping) or set(spec) - {"amount", "disabled"}:
            raise ServiceError("invalid_override", f"effects.{eid}: use amount or disabled")
        if "amount" in spec:
            try:
                value = Decimal(str(spec["amount"]))
            except InvalidOperation as exc:
                raise ServiceError("invalid_override", f"effects.{eid}.amount must be a decimal string") from exc
            if not value.is_finite() or value < 0 or value > Decimal("1000000000"):
                raise ServiceError("invalid_override", f"effects.{eid}.amount must be between 0 and 1e9")
            if isinstance(spec["amount"], float):
                raise ServiceError("invalid_override", f"effects.{eid}.amount must be a string, not a float")
        effects[str(eid)] = dict(spec)
    labels = {}
    for ref, label in (raw.get("labels") or {}).items():
        if label not in LABELS:
            raise ServiceError("invalid_override", f"labels.{ref}: unknown label {label!r}")
        labels[str(ref)] = label
    return {"effects": effects, "labels": labels, "policy_release": raw.get("policy_release")}


def _transform(effects: dict[str, dict[str, Any]], seen: dict[str, str]):
    def apply(_: str, content: dict[str, Any]) -> dict[str, Any]:
        if not effects:
            return content
        doc = copy.deepcopy(content)
        kept = []
        for eff in doc.get("effects", []):
            spec = effects.get(eff["id"])
            if spec is None:
                kept.append(eff)
                continue
            if eff.get("basis") == "observed":
                raise ServiceError("invalid_override", f"{eff['id']} is an observed effect; its amount comes from evidence")
            seen[eff["id"]] = eff.get("amount", "")
            if spec.get("disabled"):
                continue
            if "amount" in spec:
                eff["amount"] = str(spec["amount"])
                eff.pop("amount_from", None)
            kept.append(eff)
        doc["effects"] = kept
        doc["digest"] = content.get("digest", "") + "+scenario"
        return doc
    return apply


def _rows(results: list[tuple[str, TransactionResult]], view: str) -> list[Row]:
    rows = []
    for journey_ref, t in results:
        v = t.valuations[view]
        rows.append(Row(transaction=t.info.key, journey=journey_ref, currency=t.currency, label=t.decision.label,
                        state=t.decision.state, complete=v.complete, reason=v.reason, handling_cost=v.handling_cost,
                        benefit=v.benefit, loss=v.loss, net=v.net, dims={}, cost_parts={},
                        success_objective=t.decision.label == "success"))
    return rows


def run(session: Session, tenant: m.Tenant, raw_overrides: Mapping[str, Any], *, journey: str | None = None,
        date_from: datetime | None = None, date_to: datetime | None = None, channel: str | None = None,
        task_type: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    overrides = validate_overrides(raw_overrides)
    now = now or clock.now()
    q = select(m.Journey)
    if journey:
        q = q.where(m.Journey.external_ref == journey)
    if date_from or date_to or channel or task_type:
        sub = select(m.Transaction.journey_id)
        if date_from:
            sub = sub.where(m.Transaction.started_at >= date_from)
        if date_to:
            sub = sub.where(m.Transaction.started_at < date_to)
        if channel:
            sub = sub.where(m.Transaction.channel == channel)
        if task_type:
            sub = sub.where(m.Transaction.task_type == task_type)
        q = q.where(m.Journey.id.in_(sub))
    journeys = list(session.scalars(q.order_by(m.Journey.opened_at).limit(MAX_JOURNEYS + 1)))
    if journey and not journeys:
        raise NotFound("journey")
    truncated = len(journeys) > MAX_JOURNEYS
    journeys = journeys[:MAX_JOURNEYS]

    candidate_resolver = None
    if overrides["policy_release"]:
        rel = session.get(m.PolicyRelease, overrides["policy_release"])
        if rel is None:
            raise NotFound("policy release")
        live = [release_doc(r) for r in session.scalars(select(m.PolicyRelease).where(
            m.PolicyRelease.status.in_(LIVE_STATUSES))) if r.policy_id != rel.policy_id]
        doc = release_doc(rel)
        doc.pop("valid_from", None)
        doc.pop("valid_to", None)
        candidate_resolver = PolicyResolver(session, tenant, layers=live + [doc])

    seen: dict[str, str] = {}
    transform = _transform(overrides["effects"], seen)
    base: list[tuple[str, TransactionResult]] = []
    alt: list[tuple[str, TransactionResult]] = []
    warnings: list[str] = []
    for j in journeys:
        b = compute(session, tenant, j, now, write_pins=False)
        s = compute(session, tenant, j, now, write_pins=False, use_pins=candidate_resolver is None,
                    resolver=candidate_resolver, transform=transform,
                    adjudication_overrides={ref: {"label": label, "reason": "scenario: hypothetical label",
                                                  "evidence_ids": []}
                                            for ref, label in overrides["labels"].items()})
        base += [(j.external_ref, t) for t in b.result.transactions]
        alt += [(j.external_ref, t) for t in s.result.transactions]
        warnings += s.warnings
    missing = sorted(set(overrides["effects"]) - set(seen))
    if missing:
        warnings.append(f"effects not present in the evaluated policies: {missing}")
    touched = [o for o in list(session.dirty) + list(session.new)
               if isinstance(o, (m.Transaction, m.Decision, m.Posting, m.LedgerHead, m.EffectivePolicy))]
    if touched:  # analysis must never change the ledger or decisions
        raise RuntimeError(f"scenario analysis attempted writes: {[type(o).__name__ for o in touched]}")
    baseline = {v: summarize(_rows(base, v)) for v in VIEWS}
    scenario = {v: summarize(_rows(alt, v)) for v in VIEWS}
    base_by = {t.info.key: t for _, t in base}
    changes = []
    for _, t in alt:
        b = base_by.get(t.info.key)
        if b is None:
            continue
        bn, sn = b.valuations["scenario"].net, t.valuations["scenario"].net
        if b.decision.label != t.decision.label or bn != sn:
            changes.append({"transaction": t.info.key, "label_before": b.decision.label, "label_after": t.decision.label,
                            "net_before": fmt(bn), "net_after": fmt(sn),
                            "delta": fmt(sn - bn) if sn is not None and bn is not None else None})
    changes.sort(key=lambda c: abs(Decimal(c["delta"])) if c["delta"] else Decimal(0), reverse=True)
    return {"overrides": overrides, "journeys": len(journeys), "truncated": truncated,
            "transactions": len(alt), "baseline": baseline, "scenario": scenario,
            "changes": changes[:200], "changed_transactions": len(changes), "warnings": sorted(set(warnings)),
            "computed_at": now.isoformat(), "writes": "none (analysis only; ledger unchanged)",
            "original_effect_amounts": seen}
