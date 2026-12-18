"""Persisted journey evaluation (called by the worker).

Concurrency: the journey row is locked ``FOR UPDATE``; a job whose revision is older than the last evaluated revision
is discarded as stale. Determinism: the pure engine receives an explicit snapshot (events, pinned policies, rate cards,
allocations, adjudications, watermarks and the clock), and the ledger is updated by diffing desired against active
postings, so replaying the same evidence creates no postings.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import array as pg_array
from sqlalchemy.orm import Session
from troi_domain.envelope import to_event
from troi_domain.evaluate import (
    DesiredPosting,
    JourneyResult,
    SharedAllocation,
    TransactionResult,
    evaluate_journey,
)
from troi_domain.ledger import Posting as DomainPosting
from troi_domain.ledger import diff
from troi_domain.model import EvidenceSet
from troi_domain.money import fmt
from troi_domain.reconstruct import reconstruct
from troi_policies.compiler import PolicyError

from .. import jobs
from ..db import models as m
from ..ids import clock, new_id
from .registry import PolicyResolver, labour_lookup

Q = Decimal("1e-10")
BUILD = "troi-0.1.0"


def _q(value: Decimal) -> Decimal:
    return value.quantize(Q)


def domain_events(session: Session, journey: m.Journey) -> list:
    rows = session.scalars(select(m.Event).where(m.Event.journey_id == journey.id, m.Event.status == "accepted"))
    tx_refs = {t.id: t.external_ref for t in session.scalars(select(m.Transaction).where(m.Transaction.journey_id == journey.id))}
    out = []
    for r in rows:
        c = {
            "source": r.source_name, "source_event_id": r.source_event_id, "type": r.type,
            "occurred_at": r.occurred_at.isoformat(), "sequence": r.sequence, "objects": r.objects, "data": r.data,
            "attempt_ref": r.attempt_ref, "actor_type": r.actor_type, "actor_ref": r.actor_ref, "actor_role": r.actor_role,
            "channel": r.channel, "team": r.team, "trust": r.trust, "final": r.final, "trace_ref": r.trace_ref,
            "digest": r.digest,
        }
        out.append(to_event(c, event_id=r.id, received_at=r.received_at, journey=journey.external_ref,
                            transaction=tx_refs.get(r.transaction_id) if r.transaction_id else None))
    return out


def _decision_detail(t: TransactionResult) -> dict[str, Any]:
    d = t.decision.as_dict()
    detail = {
        "facts": d["facts"], "fact_evidence": d["fact_evidence"], "fact_detail": d["fact_detail"],
        "costs": [{
            "cost_type": c.cost_type, "description": c.description, "amount": fmt(c.amount), "currency": c.currency,
            "quantity": fmt(c.quantity), "unit": c.unit, "unit_price": fmt(c.unit_price), "provenance": c.provenance,
            "rate_ref": c.rate_ref, "evidence_ids": c.evidence_ids, "economic_key": c.economic_key,
            "explanatory": c.explanatory, "note": c.note,
        } for c in t.costs],
        "effects": [{
            "key": e.key, "effect_id": e.effect_id, "kind": e.kind, "basis": e.basis, "amount": fmt(e.amount),
            "currency": e.currency, "status": e.status, "provenance": e.provenance, "attribution": e.attribution,
            "evidence_ids": e.evidence_ids, "note": e.note,
        } for e in t.effects],
        "valuations": {v: val.as_dict() for v, val in t.valuations.items()},
        "cost_by_type": {k: fmt(v) for k, v in t.cost_by_type.items()},
    }
    detail["digest"] = hashlib.sha256(json.dumps({**detail, **{k: d[k] for k in (
        "label", "state", "chosen_rule", "flags", "reason", "evidence_ids", "pending_reason", "policy_release")},
        "policy_digest": t.policy_digest}, sort_keys=True, default=str).encode()).hexdigest()
    return detail


def _to_domain_posting(p: m.Posting, tx_refs: dict[str, str], journey_ref: str) -> DomainPosting:
    return DomainPosting(
        id=p.id, economic_key=p.economic_key, revision=p.revision, entry_type=p.entry_type,
        transaction=tx_refs[p.transaction_id], journey=journey_ref, kind=p.kind, cost_type=p.cost_type, basis=p.basis,
        amount=p.amount, currency=p.currency, effective_at=p.effective_at, recorded_at=p.recorded_at,
        reverses=p.reverses_id, cause=p.cause, reason=p.reason, evidence_ids=p.evidence_ids, description=p.description,
    )


def _audit_sampled(tx_ref: str, rate: Decimal) -> bool:
    bucket = int(hashlib.sha256(tx_ref.encode()).hexdigest()[:8], 16) % 10000
    return Decimal(bucket) < rate * 10000


def _open_review(session: Session, tenant_id: str, tx: m.Transaction, kind: str, reason: str, *,
                 exposure: Decimal | None = None, currency: str | None = None, detail: dict | None = None) -> None:
    exists = session.scalar(select(m.Review.id).where(m.Review.transaction_id == tx.id, m.Review.kind == kind,
                                                     m.Review.status.notin_(("resolved", "dismissed"))))
    if exists:
        return
    if kind == "audit" and session.scalar(select(m.Review.id).where(m.Review.transaction_id == tx.id, m.Review.kind == kind)):
        return
    session.add(m.Review(id=new_id("rev"), tenant_id=tenant_id, transaction_id=tx.id, kind=kind, status="open",
                         reason=reason, exposure=exposure, currency=currency, detail=detail or {},
                         created_at=clock.now(), created_by="system"))
    if kind in ("unmatched", "conflict", "exposure"):  # advisory semantic review; audits stay blind
        jobs.enqueue(session, tenant_id, "semantic_review", {"transaction_id": tx.id}, dedupe_key=f"sem:{tx.id}")


@dataclass
class Computation:
    result: JourneyResult
    events: list
    evidence: EvidenceSet
    policies: dict[str, dict[str, Any]]
    tx_rows: dict[str, m.Transaction]
    resolver: PolicyResolver
    alloc_versions: list[str]
    warnings: list[str]


PolicyTransform = Callable[[str, dict[str, Any]], dict[str, Any]]


def compute(session: Session, tenant: m.Tenant, journey: m.Journey, now: datetime, *,
            resolver: PolicyResolver | None = None, use_pins: bool = True, write_pins: bool = True,
            transform: PolicyTransform | None = None, adjudication_overrides: dict[str, dict[str, Any]] | None = None
            ) -> Computation:
    """Run the pure engine over a journey's stored evidence. Writes nothing unless ``write_pins`` is set."""
    events = domain_events(session, journey)
    sources = {s.name: s for s in session.scalars(select(m.Source))}
    evidence = EvidenceSet(
        events=events, now=now,
        watermarks={n: s.watermark for n, s in sources.items() if s.watermark is not None},
        source_health={n: bool(s.healthy and s.status == "active") for n, s in sources.items()},
    )
    resolver = resolver or PolicyResolver(session, tenant)
    infos = reconstruct(events, {})
    tx_rows = {t.external_ref: t for t in session.scalars(select(m.Transaction).where(m.Transaction.journey_id == journey.id))}
    policies: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for info in infos:
        row = tx_rows.get(info.key)
        if row is None:
            continue
        content: dict[str, Any] | None = None
        if use_pins and row.pinned_digest:
            content = resolver.pinned(row.pinned_digest)
        if content is None:
            try:
                compiled = resolver.compile(info.task_type, info.channel, info.started_at)
            except PolicyError as exc:
                warnings.append(f"{info.key}: {exc}")
                if write_pins:
                    row.state = "open"
                continue
            if write_pins:
                resolver.pin(compiled)
                row.pinned_digest = compiled.digest
                row.pinned_release = compiled.content["id"] + "@" + compiled.content["version"]
            content = compiled.content
        policies[info.key] = transform(info.key, content) if transform else content

    refs = list(tx_rows)
    shared: list[SharedAllocation] = []
    alloc_versions: list[str] = []
    if refs:
        for run in session.scalars(select(m.AllocationRun).where(m.AllocationRun.current.is_(True),
                                                                 m.AllocationRun.lines.has_any(pg_array(refs)))):
            pool = session.get(m.CostPoolRow, run.pool_id)
            alloc_versions.append(run.id)
            for ref, line in run.lines.items():
                if ref in tx_rows and Decimal(line["amount"]) != 0:
                    shared.append(SharedAllocation(pool.pool_ref if pool else run.pool_id, str(pool.version if pool else 1),
                                                   ref, Decimal(line["amount"]), run.method))
    pending_shared: list[tuple[str, str]] = []
    from .pools import pools_covering
    for info in infos:
        for pool in pools_covering(session, info.started_at, info.team):
            run = session.scalar(select(m.AllocationRun).where(m.AllocationRun.pool_id == pool.id,
                                                               m.AllocationRun.current.is_(True)))
            if run is None or info.key not in run.lines:
                pending_shared.append((info.key, pool.pool_ref))
    adjudications: dict[str, dict[str, Any]] = {}
    ids = {t.id: r for r, t in tx_rows.items()}
    for adj in session.scalars(select(m.Adjudication).where(m.Adjudication.active.is_(True),
                                                           m.Adjudication.transaction_id.in_(list(ids)))):
        adjudications[ids[adj.transaction_id]] = {"label": adj.label, "reason": adj.reason,
                                                  "evidence_ids": [adj.review_id] if adj.review_id else []}
    adjudications.update(adjudication_overrides or {})
    currency = next(iter(policies.values()))["currency"] if policies else tenant.reporting_currency
    result: JourneyResult = evaluate_journey(
        journey.external_ref, [i for i in infos if i.key in policies], evidence, policies, resolver.cards,
        labour_lookup(resolver.cards, currency), shared=shared, adjudications=adjudications,
        pending_shared=pending_shared,
    )
    return Computation(result, events, evidence, policies, tx_rows, resolver, alloc_versions, warnings + result.warnings)


def evaluate(session: Session, tenant_id: str, journey_id: str, revision: int | None = None,
             now: datetime | None = None) -> dict[str, Any]:
    journey = session.scalar(select(m.Journey).where(m.Journey.id == journey_id).with_for_update())
    if journey is None:
        return {"status": "missing"}
    if revision is not None and revision < journey.evaluated_revision:
        return {"status": "stale_discarded", "revision": revision, "evaluated": journey.evaluated_revision}
    tenant = session.get(m.Tenant, tenant_id)
    assert tenant is not None
    now = now or clock.now()
    current_revision = journey.evidence_revision
    comp = compute(session, tenant, journey, now)
    result, events, evidence, policies = comp.result, comp.events, comp.evidence, comp.policies
    tx_rows, resolver, alloc_versions, warnings = comp.tx_rows, comp.resolver, comp.alloc_versions, comp.warnings

    run_id = new_id("run")
    # --- transactions and decisions
    for t in result.transactions:
        row = tx_rows[t.info.key]
        row.task_type, row.channel, row.team = t.info.task_type, t.info.channel, t.info.team
        row.started_at, row.ended_at, row.end_reason = t.info.started_at, t.info.ended_at, t.info.end_reason
        row.actor_types = list(t.info.actor_types)
        row.state, row.label, row.updated_at = t.decision.state, t.decision.label, now
        if session.scalar(select(m.Review.id).where(m.Review.transaction_id == row.id, m.Review.kind == "dispute",
                                                    m.Review.status.notin_(("resolved", "dismissed"))).limit(1)):
            row.state = "disputed"  # an open challenge outranks the computed state until it is resolved
        agent = next((e.actor_ref for e in events if e.transaction == t.info.key and e.actor_type == "ai"), None)
        row.release_label = agent
        detail = _decision_detail(t)
        latest = session.scalar(select(m.Decision).where(m.Decision.transaction_id == row.id)
                                .order_by(m.Decision.revision.desc()).limit(1))
        if latest is None or latest.detail.get("digest") != detail["digest"]:
            d = t.decision
            session.add(m.Decision(
                id=new_id("dec"), tenant_id=tenant_id, transaction_id=row.id,
                revision=(latest.revision + 1) if latest else 1, label=d.label, state=d.state,
                chosen_rule=d.chosen_rule, matched_rules=d.matched_rules, flags=d.flags, reason=d.reason,
                evidence_ids=d.evidence_ids, confidence_basis=d.confidence_basis, policy_release=d.policy_release,
                policy_digest=t.policy_digest, method=d.method, pending_reason=d.pending_reason, owner=d.owner,
                next_check=d.next_check, detail=detail,
                complete_views=[v for v, val in t.valuations.items() if val.complete],
                handling_cost=None if t.valuations["scenario"].handling_cost is None else _q(t.valuations["scenario"].handling_cost),
                currency=t.currency, evaluation_run_id=run_id, recorded_at=now,
            ))
        policy = policies[t.info.key]
        review_cfg = policy.get("review", {})
        if t.decision.needs_review:
            kind = "conflict" if t.decision.state == "disputed" else "unmatched"
            _open_review(session, tenant_id, row, kind, t.decision.review_reason or t.decision.reason, currency=t.currency)
        threshold = Decimal(review_cfg.get("exposure_threshold", "1000000"))
        loss = t.valuations["scenario"].loss
        if t.decision.label and loss >= threshold and t.decision.confidence_basis != "authoritative":
            _open_review(session, tenant_id, row, "exposure", f"loss {fmt(loss)} at or above review threshold {fmt(threshold)}",
                         exposure=loss, currency=t.currency)
        rate = Decimal(review_cfg.get("random_audit_rate", "0"))
        if t.decision.label and rate > 0 and _audit_sampled(t.info.key, rate):
            _open_review(session, tenant_id, row, "audit", "random audit sample (unbiased quality control)",
                         currency=t.currency)

    # --- ledger
    by_ref = {t.external_ref: t for t in tx_rows.values()}
    id_to_ref = {t.id: t.external_ref for t in tx_rows.values()}
    existing = [_to_domain_posting(p, id_to_ref, journey.external_ref)
                for p in session.scalars(select(m.Posting).where(m.Posting.journey_id == journey.id))]
    desired: list[DesiredPosting] = []
    for p in result.postings:
        p.amount = _q(p.amount)
        desired.append(p)
    new_postings = diff(desired, existing, now=now, cause=f"evaluation:{run_id}",
                        reason="re-evaluation" if existing else "initial evaluation", new_id=lambda: new_id("pst"))
    created = 0
    for p in new_postings:
        head = session.scalar(select(m.LedgerHead).where(m.LedgerHead.economic_key == p.economic_key).with_for_update())
        tx_row = by_ref[p.transaction]
        if head is not None and head.journey_id != journey.id:
            warnings.append(f"{p.economic_key}: already owned by another journey; posting withheld")
            _open_review(session, tenant_id, tx_row, "duplicate_effect",
                         f"economic key {p.economic_key} is already owned by another journey",
                         exposure=abs(p.amount), currency=p.currency, detail={"economic_key": p.economic_key})
            continue
        session.add(m.Posting(
            id=p.id, tenant_id=tenant_id, economic_key=p.economic_key, revision=p.revision, entry_type=p.entry_type,
            transaction_id=tx_row.id, journey_id=journey.id, kind=p.kind, cost_type=p.cost_type, basis=p.basis,
            amount=p.amount, currency=p.currency, effective_at=p.effective_at, recorded_at=p.recorded_at,
            posting_period=p.recorded_at.strftime("%Y-%m"), reverses_id=p.reverses, cause=p.cause, reason=p.reason,
            evidence_ids=p.evidence_ids, description=p.description,
        ))
        active_amount = Decimal(0) if p.entry_type == "reversal" else p.amount
        if head is None:
            session.add(m.LedgerHead(id=new_id("hd"), tenant_id=tenant_id, economic_key=p.economic_key,
                                     journey_id=journey.id, transaction_id=tx_row.id, revision=p.revision,
                                     active_amount=active_amount))
            session.flush()
        else:
            head.revision, head.transaction_id, head.active_amount = p.revision, tx_row.id, active_amount
        created += 1
    if created and any(p.entry_type != "original" for p in new_postings):
        published = session.scalar(select(m.Snapshot.id).order_by(m.Snapshot.cutoff.desc()).limit(1))
        if published:
            from .alerts import raise_alert
            raise_alert(session, tenant_id, f"adjusted:{journey.id}:{run_id}", "info",
                        f"Journey {journey.external_ref} changed after a published statement",
                        {"journey": journey.external_ref, "postings": [p.economic_key for p in new_postings]})

    evidence_digest = hashlib.sha256("".join(sorted(e.digest for e in events)).encode()).hexdigest()
    manifest = {
        "event_count": len(events), "evidence_digest": evidence_digest, "cutoff": now.isoformat(),
        "policy_digests": sorted({p["digest"] for p in policies.values()}),
        "rate_cards": sorted(f"{c.id}@{c.version}:{c.digest[:19]}" for c in resolver.cards),
        "allocation_runs": sorted(alloc_versions), "rounding": "half_up@2 at settlement; storage scale 10",
        "build": BUILD, "watermarks": {k: v.isoformat() for k, v in evidence.watermarks.items()},
    }
    session.add(m.EvaluationRun(id=run_id, tenant_id=tenant_id, journey_id=journey.id, evidence_revision=current_revision,
                                evidence_digest=evidence_digest, manifest=manifest, status="applied",
                                warnings=warnings, postings_created=created, created_at=now))
    journey.evaluated_revision = current_revision
    journey.last_evaluated_at = now
    labels = {t.decision.label for t in result.transactions}
    journey.status = "closed" if "success" in labels and all(t.info.ended_at for t in result.transactions) else "open"
    periods = sorted({t.info.started_at.strftime("%Y-%m") for t in result.transactions})
    for period in periods:
        jobs.enqueue(session, tenant_id, "allocate_pools", {"period": period}, dedupe_key=f"alloc:{period}")
    return {"status": "applied", "run_id": run_id, "postings": created, "warnings": warnings,
            "transactions": len(result.transactions)}


def result_summary(result: JourneyResult) -> dict[str, Any]:
    return {"journey": result.journey, "transactions": [asdict(t.info) for t in result.transactions]}
