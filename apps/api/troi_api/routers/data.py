"""Events, transactions, journeys, metrics, overview and sources."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from troi_core.db import models as m
from troi_core.db.queries import latest_decisions
from troi_core.ids import clock, new_id
from troi_core.logging import redact
from troi_core.services import ingest, metrics
from troi_core.services.common import NotFound, ServiceError, audit
from troi_domain.money import fmt

from ..deps import CommitRoute, Ctx, clamp_limit, decode_cursor, encode_cursor, require

router = APIRouter(prefix="/v1", tags=["events, transactions & metrics"], route_class=CommitRoute)

SORTS = {"started_at": m.Transaction.started_at, "channel": m.Transaction.channel, "label": m.Transaction.label,
         "external_ref": m.Transaction.external_ref}


class BatchIn(BaseModel):
    events: list[dict[str, Any]] = Field(max_length=1000)


@router.post("/events:batch", summary="Idempotent batch ingestion with per-item receipts")
def events_batch(body: BatchIn, c: Ctx = Depends(require("ingest"))) -> dict[str, Any]:
    receipts = ingest.ingest(c.session, c.actor, body.events)
    counts: dict[str, int] = {}
    for r in receipts:
        counts[r.status] = counts.get(r.status, 0) + 1
    audit(c.session, c.actor, "events.batch", "events", None, counts=counts)
    c.session.commit()  # acknowledge only after the events and their outbox jobs are durable
    return {"receipts": [r.as_dict() for r in receipts], "counts": counts}


def _mask_costs(costs: list[dict[str, Any]], can_view_rates: bool) -> list[dict[str, Any]]:
    if can_view_rates:
        return costs
    out = []
    for cost in costs:
        if cost.get("cost_type") == "labour":
            cost = {**cost, "unit_price": None, "rate_ref": "masked",
                    "description": cost["description"].split(" x ")[0] + " x [rate masked]"}
        out.append(cost)
    return out


@router.get("/transactions")
def list_transactions(
    c: Ctx = Depends(require("read")),
    q: str | None = Query(default=None, max_length=100),
    channel: str | None = None, team: str | None = None, label: str | None = None, state: str | None = None,
    task_type: str | None = None, journey: str | None = None, release: str | None = None,
    date_from: datetime | None = None, date_to: datetime | None = None,
    sort: str = "started_at", order: str = "desc", limit: int | None = None, cursor: str | None = None,
) -> dict[str, Any]:
    if sort not in SORTS or order not in {"asc", "desc"}:
        raise ServiceError("invalid_sort", f"sort must be one of {sorted(SORTS)} and order asc|desc")
    limit = clamp_limit(limit)
    col = SORTS[sort]
    query = select(m.Transaction, m.Journey.external_ref).join(
        m.Journey, (m.Journey.tenant_id == m.Transaction.tenant_id) & (m.Journey.id == m.Transaction.journey_id))
    for value, column in ((channel, m.Transaction.channel), (team, m.Transaction.team), (task_type, m.Transaction.task_type),
                          (release, m.Transaction.release_label), (state, m.Transaction.state)):
        if value:
            query = query.where(column.in_(value.split(",")))
    if label:
        labels = label.split(",")
        cond = m.Transaction.label.in_([x for x in labels if x != "pending"])
        query = query.where(or_(cond, m.Transaction.label.is_(None)) if "pending" in labels else cond)
    if journey:
        query = query.where(m.Journey.external_ref == journey)
    if date_from:
        query = query.where(m.Transaction.started_at >= date_from)
    if date_to:
        query = query.where(m.Transaction.started_at < date_to)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(or_(m.Transaction.external_ref.ilike(like, escape="\\"),
                                m.Journey.external_ref.ilike(like, escape="\\")))
    total = c.session.scalar(select(func.count()).select_from(query.subquery()))
    position = decode_cursor(cursor)
    if position:
        value, last_id = position
        if sort == "started_at" and value is not None:
            value = datetime.fromisoformat(value)
        cmp = (col < value) if order == "desc" else (col > value)
        query = query.where(or_(cmp, and_(col == value, m.Transaction.id > last_id)))
    query = query.order_by(col.desc() if order == "desc" else col.asc(), m.Transaction.id).limit(limit + 1)
    rows = c.session.execute(query).all()
    txs = [t for t, _ in rows[:limit]]
    decisions = {d.transaction_id: d for d in c.session.scalars(latest_decisions(tx_ids=[t.id for t in txs]))}
    items = []
    for t, journey_ref in rows[:limit]:
        d = decisions.get(t.id)
        val = (d.detail.get("valuations", {}) if d else {})
        items.append({
            "id": t.id, "ref": t.external_ref, "journey": journey_ref, "task_type": t.task_type, "channel": t.channel,
            "team": t.team, "started_at": t.started_at, "ended_at": t.ended_at, "end_reason": t.end_reason,
            "label": t.label, "state": t.state, "release": t.release_label,
            "confidence": d.confidence_basis if d else None, "flags": d.flags if d else [],
            "handling_cost": fmt(d.handling_cost) if d and d.handling_cost is not None else None,
            "currency": d.currency if d else None,
            "net_scenario": val.get("scenario", {}).get("net"), "net_modelled": val.get("modelled", {}).get("net"),
            "net_observed": val.get("observed", {}).get("net"),
            "pending_reason": d.pending_reason if d else "awaiting first evaluation",
        })
    next_cursor = None
    if len(rows) > limit:
        last = txs[-1]
        v = getattr(last, sort)
        next_cursor = encode_cursor([v.isoformat() if isinstance(v, datetime) else v, last.id])
    return {"items": items, "total": total, "next_cursor": next_cursor}


def _tx_by_ref_or_id(c: Ctx, tx_id: str) -> m.Transaction:
    tx = c.session.get(m.Transaction, tx_id) or c.session.scalar(select(m.Transaction).where(m.Transaction.external_ref == tx_id))
    if tx is None:
        raise NotFound("transaction")
    return tx


def _event_view(e: m.Event, show_text: bool = True) -> dict[str, Any]:
    data = dict(e.data or {})
    if e.redacted:
        data = {"redacted": True}
    elif not show_text and "text" in data:
        data["text"] = "[hidden]"
    return {"id": e.id, "type": e.type, "source": e.source_name, "source_event_id": e.source_event_id,
            "occurred_at": e.occurred_at, "received_at": e.received_at, "sequence": e.sequence,
            "actor_type": e.actor_type, "actor_role": e.actor_role, "channel": e.channel, "trust": e.trust,
            "final": e.final, "objects": e.objects, "data": data, "trace_ref": e.trace_ref,
            "evidence_uri": e.evidence_uri, "status": e.status, "receipt_id": e.receipt_id,
            "transaction_ref": e.transaction_ref, "redacted": e.redacted}


@router.get("/transactions/{tx_id}/explain", summary="Receipt: timeline, decision path, amounts, evidence, revisions")
def explain(tx_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    tx = _tx_by_ref_or_id(c, tx_id)
    journey = c.session.get(m.Journey, tx.journey_id)
    decisions = list(c.session.scalars(select(m.Decision).where(m.Decision.transaction_id == tx.id)
                                       .order_by(m.Decision.revision)))
    latest = decisions[-1] if decisions else None
    own = list(c.session.scalars(select(m.Event).where(m.Event.transaction_id == tx.id).order_by(m.Event.occurred_at)))
    referenced = set(latest.evidence_ids if latest else [])
    if latest:
        for ids in (latest.detail.get("fact_evidence") or {}).values():
            referenced |= set(ids)
        for cost in latest.detail.get("costs", []):
            referenced |= set(cost.get("evidence_ids") or [])
        for eff in latest.detail.get("effects", []):
            referenced |= set(eff.get("evidence_ids") or [])
    related = [e for e in c.session.scalars(select(m.Event).where(m.Event.id.in_(referenced - {e.id for e in own})))]
    timeline = sorted(own + related, key=lambda e: (e.occurred_at, e.sequence or 0))
    postings = list(c.session.scalars(select(m.Posting).where(m.Posting.transaction_id == tx.id)
                                      .order_by(m.Posting.recorded_at, m.Posting.economic_key, m.Posting.revision)))
    reviews = list(c.session.scalars(select(m.Review).where(m.Review.transaction_id == tx.id).order_by(m.Review.created_at)))
    adjudications = list(c.session.scalars(select(m.Adjudication).where(m.Adjudication.transaction_id == tx.id)))
    can_rates = "rates.view" in c.actor.permissions
    detail = latest.detail if latest else {}
    allocation = []
    for run in c.session.scalars(select(m.AllocationRun).where(m.AllocationRun.current.is_(True),
                                                               m.AllocationRun.lines.has_key(tx.external_ref))):
        pool = c.session.get(m.CostPoolRow, run.pool_id)
        line = run.lines[tx.external_ref]
        allocation.append({"pool": pool.pool_ref if pool else run.pool_id, "pool_name": pool.name if pool else None,
                           "method": run.method, "amount": line["amount"], "weight": line["weight"],
                           "distributable": fmt(run.distributable), "idle": fmt(run.idle),
                           "unassigned": fmt(run.unassigned), "driver": pool.driver if pool else None,
                           "total_weight": fmt(sum((Decimal(v["weight"]) for v in run.lines.values() if v.get("weight")),
                                                   Decimal(0)))})
    audit(c.session, c.actor, "transaction.viewed", "transaction", tx.id)
    return {
        "transaction": {"id": tx.id, "ref": tx.external_ref, "journey": journey.external_ref if journey else None,
                        "journey_id": tx.journey_id, "task_type": tx.task_type, "channel": tx.channel, "team": tx.team,
                        "started_at": tx.started_at, "ended_at": tx.ended_at, "end_reason": tx.end_reason,
                        "actor_types": tx.actor_types, "state": tx.state, "label": tx.label,
                        "policy_release": tx.pinned_release, "policy_digest": tx.pinned_digest,
                        "release": tx.release_label},
        "decision": None if latest is None else {
            "revision": latest.revision, "label": latest.label, "state": latest.state, "chosen_rule": latest.chosen_rule,
            "matched_rules": latest.matched_rules, "flags": latest.flags, "reason": latest.reason,
            "evidence_ids": latest.evidence_ids, "confidence_basis": latest.confidence_basis, "method": latest.method,
            "pending_reason": latest.pending_reason, "owner": latest.owner, "next_check": latest.next_check,
            "policy_release": latest.policy_release, "recorded_at": latest.recorded_at,
            "facts": detail.get("facts"), "fact_evidence": detail.get("fact_evidence"),
            "fact_detail": redact(detail.get("fact_detail") or {}),
        },
        "history": [{"revision": d.revision, "label": d.label, "state": d.state, "reason": d.reason,
                     "recorded_at": d.recorded_at, "run": d.evaluation_run_id, "method": d.method} for d in decisions],
        "costs": _mask_costs(detail.get("costs", []), can_rates),
        "cost_by_type": detail.get("cost_by_type", {}),
        "allocation": allocation,
        "effects": detail.get("effects", []),
        "valuations": detail.get("valuations", {}),
        "formula": {"handling_cost": "direct + labour + shared_allocated + other_in_scope",
                    "net_value": "benefit - loss - handling_cost", "roi_pct": "100 x net_value / handling_cost"},
        "timeline": [_event_view(e) for e in timeline],
        "postings": [{"id": p.id, "economic_key": p.economic_key, "revision": p.revision, "entry_type": p.entry_type,
                      "kind": p.kind, "cost_type": p.cost_type, "basis": p.basis, "amount": fmt(p.amount),
                      "currency": p.currency, "recorded_at": p.recorded_at, "cause": p.cause, "reason": p.reason,
                      "reverses": p.reverses_id} for p in postings],
        "reviews": [{"id": r.id, "kind": r.kind, "status": r.status, "reason": r.reason, "created_at": r.created_at,
                     "resolved_at": r.resolved_at} for r in reviews],
        "corrections": [{"id": a.id, "label": a.label, "reason": a.reason, "decided_by": a.decided_by,
                         "approved_by": a.approved_by, "active": a.active, "created_at": a.created_at} for a in adjudications],
        "traces": sorted({e.trace_ref for e in own if e.trace_ref}),
        "rates_masked": not can_rates,
    }


class DisputeIn(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)
    proposed_label: str | None = None
    evidence_note: str | None = Field(default=None, max_length=2000)


@router.post("/transactions/{tx_id}/disputes", status_code=201, summary="Challenge a label or amount")
def dispute(tx_id: str, body: DisputeIn, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    tx = _tx_by_ref_or_id(c, tx_id)
    d = c.session.scalar(latest_decisions(tx_ids=[tx.id]))
    exposure = None
    if d and d.detail.get("valuations"):
        val = d.detail["valuations"].get("scenario", {})
        exposure = Decimal(val["benefit"]) + Decimal(val["loss"]) if val.get("benefit") is not None else None
    review = m.Review(id=new_id("rev"), tenant_id=c.actor.tenant_id, transaction_id=tx.id, kind="dispute", status="open",
                      reason=body.reason, exposure=exposure, currency=d.currency if d else None, created_by=c.actor.ref,
                      detail={"proposed_label": body.proposed_label, "evidence_note": body.evidence_note,
                              "label_at_dispute": tx.label}, created_at=clock.now())
    c.session.add(review)
    tx.state = "disputed"
    audit(c.session, c.actor, "transaction.disputed", "transaction", tx.id, review=review.id)
    return {"review_id": review.id, "status": "open"}


@router.get("/journeys/{journey_id}", summary="Attempt graph, attribution and deduplicated totals")
def journey(journey_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    j = c.session.get(m.Journey, journey_id) or c.session.scalar(select(m.Journey).where(m.Journey.external_ref == journey_id))
    if j is None:
        raise NotFound("journey")
    txs = list(c.session.scalars(select(m.Transaction).where(m.Transaction.journey_id == j.id).order_by(m.Transaction.started_at)))
    decisions = {d.transaction_id: d for d in c.session.scalars(latest_decisions(tx_ids=[t.id for t in txs]))}
    heads = list(c.session.scalars(select(m.LedgerHead).where(m.LedgerHead.journey_id == j.id)))
    owners = {t.id: t.external_ref for t in txs}
    unlinked = c.session.scalar(select(func.count()).select_from(m.Event).where(m.Event.journey_id == j.id,
                                                                                m.Event.transaction_id.is_(None)))
    view_rows = {v: metrics.metrics(c.session, view=v, filters={"journey": j.external_ref})["totals"]
                 for v in ("observed", "modelled", "scenario")}
    nodes = []
    for i, t in enumerate(txs):
        d = decisions.get(t.id)
        nodes.append({"id": t.id, "ref": t.external_ref, "order": i, "channel": t.channel, "team": t.team,
                      "actor_types": t.actor_types, "label": t.label, "state": t.state, "started_at": t.started_at,
                      "ended_at": t.ended_at, "end_reason": t.end_reason, "flags": d.flags if d else [],
                      "handling_cost": fmt(d.handling_cost) if d and d.handling_cost is not None else None,
                      "valuations": d.detail.get("valuations") if d else None})
    edges = [{"from": a["ref"], "to": b["ref"], "kind": "transfer" if a["end_reason"] == "transfer" else "next"}
             for a, b in zip(nodes, nodes[1:], strict=False)]
    return {
        "journey": {"id": j.id, "ref": j.external_ref, "status": j.status, "opened_at": j.opened_at,
                    "origin_channel": j.origin_channel, "evidence_revision": j.evidence_revision,
                    "evaluated_revision": j.evaluated_revision, "last_evaluated_at": j.last_evaluated_at},
        "transactions": nodes, "edges": edges, "journey_level_events": unlinked,
        "ownership": [{"economic_key": h.economic_key, "owner": owners.get(h.transaction_id),
                       "active_amount": fmt(h.active_amount), "revision": h.revision} for h in heads],
        "totals": view_rows,
    }


def _metric_params(request: Request) -> dict[str, Any]:
    return {k: v for k, v in request.query_params.items()}


@router.get("/metrics", summary="Allowlisted groups, basis, cohort, coverage and cutoff")
def get_metrics(request: Request, view: str = "scenario", group_by: str | None = None, cutoff: datetime | None = None,
                c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    params = _metric_params(request)
    filters = metrics.parse_filters(params)
    tz = params.get("tz") or tenant.timezone
    fx, reporting = _fx(c, tenant.reporting_currency)
    return metrics.metrics(c.session, view=view, filters=filters, group_by=(group_by or "").split(",") if group_by else [],
                           cutoff=cutoff, tz=tz, fx=fx, reporting_currency=reporting)


def _fx(c: Ctx, reporting: str) -> tuple[dict[str, Decimal] | None, str | None]:
    rates = list(c.session.scalars(select(m.FxRate).where(m.FxRate.quote == reporting, m.FxRate.approved_by.is_not(None))
                                   .order_by(m.FxRate.as_of)))
    if not rates:
        return None, None
    return {r.base: r.rate for r in rates}, reporting


@router.get("/overview", summary="Workspace overview for the default landing page")
def overview(request: Request, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    params = _metric_params(request)
    filters = metrics.parse_filters({k: v for k, v in params.items() if k != "view"})
    tz = tenant.timezone
    fx, reporting = _fx(c, tenant.reporting_currency)
    views = {v: metrics.metrics(c.session, view=v, filters=filters, tz=tz, fx=fx, reporting_currency=reporting)["totals"]
             for v in ("observed", "modelled", "scenario")}
    view = params.get("view", "scenario")
    by_label = metrics.metrics(c.session, view=view, filters=filters, group_by=["label"], tz=tz, fx=fx,
                               reporting_currency=reporting).get("groups", [])
    by_channel = metrics.metrics(c.session, view=view, filters=filters, group_by=["channel"], tz=tz, fx=fx,
                                 reporting_currency=reporting).get("groups", [])
    by_confidence = metrics.metrics(c.session, view=view, filters=filters, group_by=["confidence"], tz=tz, fx=fx,
                                    reporting_currency=reporting).get("groups", [])
    by_week = metrics.metrics(c.session, view=view, filters=filters, group_by=["week"], tz=tz, fx=fx,
                              reporting_currency=reporting).get("groups", [])
    sources = [_source_view(s) for s in c.session.scalars(select(m.Source).order_by(m.Source.name))]
    unassigned = c.session.scalar(select(func.coalesce(func.sum(m.AllocationRun.unassigned), 0)).where(m.AllocationRun.current.is_(True)))
    idle = c.session.scalar(select(func.coalesce(func.sum(m.AllocationRun.idle), 0)).where(m.AllocationRun.current.is_(True)))
    recon = c.session.scalar(select(func.coalesce(func.sum(func.abs(m.Reconciliation.difference)), 0))
                             .where(m.Reconciliation.status == "difference"))
    open_reviews = c.session.scalar(select(func.count()).select_from(m.Review).where(m.Review.status.in_(("open", "assigned", "deferred", "evidence_requested"))))
    unlinked = c.session.scalar(select(func.count()).select_from(m.Event).where(m.Event.status.in_(("unlinked", "quarantined"))))
    queued = c.session.scalar(select(func.count()).select_from(m.Job).where(m.Job.status.in_(("queued", "running"))))
    last_eval = c.session.scalar(select(func.max(m.Journey.last_evaluated_at)))
    alerts_open = c.session.scalar(select(func.count()).select_from(m.Alert).where(m.Alert.status == "open"))
    return {"views": views, "view": view, "by_label": by_label, "by_channel": by_channel, "by_confidence": by_confidence,
            "by_week": by_week, "sources": sources,
            "reconciliation": {"unassigned_pool_amount": fmt(Decimal(unassigned)), "idle_pool_amount": fmt(Decimal(idle)),
                               "open_differences": fmt(Decimal(recon))},
            "health": {"open_reviews": open_reviews, "unlinked_events": unlinked, "jobs_in_flight": queued,
                       "last_evaluated_at": last_eval, "open_alerts": alerts_open, "generated_at": clock.now()},
            "currency": tenant.reporting_currency, "timezone": tz}


def _source_view(s: m.Source) -> dict[str, Any]:
    now = clock.now()
    lag = (now - s.last_event_at).total_seconds() if s.last_event_at else None
    stale = bool(s.expected_interval_seconds and (lag is None or lag > 2 * s.expected_interval_seconds))
    return {"id": s.id, "name": s.name, "kind": s.kind, "description": s.description, "status": s.status,
            "max_trust": s.max_trust, "healthy": s.healthy and not stale, "stale": stale, "health_note": s.health_note,
            "last_event_at": s.last_event_at, "watermark": s.watermark, "lag_seconds": lag,
            "expected_interval_seconds": s.expected_interval_seconds, "verification": s.verification,
            "connector": (s.connector or {}).get("adapter"), "default_task_type": s.default_task_type}


@router.get("/sources")
def sources(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    rows = list(c.session.scalars(select(m.Source).order_by(m.Source.name)))
    counts = dict(c.session.execute(select(m.Event.source_name, func.count()).group_by(m.Event.source_name)).all())
    return {"items": [{**_source_view(s), "events": counts.get(s.name, 0)} for s in rows]}


class SourceIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    kind: str = Field(default="custom", max_length=40)
    description: str | None = None
    max_trust: str = Field(default="reported", pattern="^(derived|reported|authoritative)$")
    default_task_type: str | None = None
    expected_interval_seconds: int | None = Field(default=None, ge=60)
    allowed_types: list[str] | None = None
    aliases: dict[str, str] | None = None


@router.post("/sources", status_code=201)
def create_source(body: SourceIn, c: Ctx = Depends(require("sources.manage"))) -> dict[str, Any]:
    if c.session.scalar(select(m.Source.id).where(m.Source.name == body.name)):
        raise ServiceError("source_exists", "a source with this name exists", status=409)
    src = m.Source(id=new_id("src"), tenant_id=c.actor.tenant_id, name=body.name, kind=body.kind,
                   description=body.description, max_trust=body.max_trust, default_task_type=body.default_task_type,
                   expected_interval_seconds=body.expected_interval_seconds, allowed_types=body.allowed_types,
                   aliases=body.aliases, status="active", healthy=True, verification="fixture-tested",
                   created_at=clock.now())
    c.session.add(src)
    audit(c.session, c.actor, "source.created", "source", src.id, name=body.name)
    return _source_view(src)


class WatermarkIn(BaseModel):
    complete_through: datetime
    healthy: bool = True
    note: str | None = None


@router.post("/sources/{source_id}/watermark", summary="Source progress marker: complete through a time")
def watermark(source_id: str, body: WatermarkIn, c: Ctx = Depends(require("ingest"))) -> dict[str, Any]:
    src = c.session.get(m.Source, source_id) or c.session.scalar(select(m.Source).where(m.Source.name == source_id))
    if src is None:
        raise NotFound("source")
    if c.actor.source_name and c.actor.source_name != src.name:
        raise ServiceError("forbidden", "credential is bound to another source", status=403)
    if body.complete_through.tzinfo is None:
        raise ServiceError("missing_timezone", "complete_through needs a timezone")
    if src.watermark is None or body.complete_through > src.watermark:
        src.watermark = body.complete_through
    src.healthy, src.health_note = body.healthy, body.note
    audit(c.session, c.actor, "source.watermark", "source", src.id, through=body.complete_through.isoformat(),
          healthy=body.healthy)
    return _source_view(src)


class SourceStatusIn(BaseModel):
    status: str = Field(pattern="^(active|paused|disconnected)$")


@router.post("/sources/{source_id}/status")
def source_status(source_id: str, body: SourceStatusIn, c: Ctx = Depends(require("sources.manage"))) -> dict[str, Any]:
    src = c.session.get(m.Source, source_id)
    if src is None:
        raise NotFound("source")
    src.status = body.status
    if body.status == "disconnected":
        src.secret_ref = None
    audit(c.session, c.actor, "source.status", "source", src.id, status=body.status)
    return _source_view(src)


@router.get("/losses", summary="Loss categories ranked by absolute loss, with examples and possible drivers")
def losses(request: Request, view: str = "scenario", c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    from troi_core.services import analysis
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    filters = metrics.parse_filters({k: v for k, v in request.query_params.items() if k != "view"})
    return analysis.losses(c.session, view=view, filters=filters, tz=tenant.timezone)


@router.get("/operations", summary="AI and human operations by release, channel, team or task (no individual rankings)")
def operations(request: Request, by: str = "release", c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    from troi_core.services import analysis
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    filters = metrics.parse_filters({k: v for k, v in request.query_params.items() if k != "by"})
    return analysis.operations(c.session, by=by, filters=filters, tz=tenant.timezone)
