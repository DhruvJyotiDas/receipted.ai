"""Finance: cost pools and allocation runs, FX rates, statements (publish/reproduce/bridge) and reconciliation."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from troi_core import jobs
from troi_core.db import models as m
from troi_core.ids import clock, new_id
from troi_core.services import pools as pool_svc
from troi_core.services import reports
from troi_core.services.alerts import raise_alert
from troi_core.services.common import Conflict, Forbidden, NotFound, ServiceError, audit
from troi_domain.money import fmt

from ..deps import CommitRoute, Ctx, require

router = APIRouter(prefix="/v1/finance", tags=["finance"], route_class=CommitRoute)


def _dec(value: str, field: str, *, allow_negative: bool = False) -> Decimal:
    if isinstance(value, float):
        raise ServiceError("invalid_amount", f"{field} must be a decimal string, not a float")
    try:
        d = Decimal(str(value))
    except InvalidOperation as exc:
        raise ServiceError("invalid_amount", f"{field} must be a decimal string") from exc
    if not d.is_finite() or (d < 0 and not allow_negative):
        raise ServiceError("invalid_amount", f"{field} must be a finite{'' if allow_negative else ', non-negative'} decimal")
    return d


def _pool_view(p: m.CostPoolRow, run: m.AllocationRun | None) -> dict[str, Any]:
    return {"id": p.id, "pool_ref": p.pool_ref, "version": p.version, "name": p.name, "currency": p.currency,
            "total": fmt(p.total), "idle": fmt(p.idle), "excluded": fmt(p.excluded), "unassigned": fmt(p.unassigned),
            "driver": p.driver, "fallback": p.fallback, "period_start": p.period_start, "period_end": p.period_end,
            "team": p.team, "invoice_ref": p.invoice_ref, "status": p.status, "recorded_at": p.recorded_at,
            "allocation": None if run is None else {
                "run_id": run.id, "method": run.method, "distributable": fmt(run.distributable),
                "allocated_total": fmt(run.allocated_total), "unassigned": fmt(run.unassigned), "idle": fmt(run.idle),
                "excluded": fmt(run.excluded), "measured_coverage": fmt(run.measured_coverage), "notes": run.notes,
                "consumers": len(run.lines), "created_at": run.created_at,
                "conserved": (run.allocated_total + run.unassigned + run.idle + run.excluded) == p.total}}


@router.get("/pools")
def list_pools(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    out = []
    for p in c.session.scalars(select(m.CostPoolRow).order_by(m.CostPoolRow.period_start.desc(), m.CostPoolRow.pool_ref,
                                                              m.CostPoolRow.version.desc())):
        run = c.session.scalar(select(m.AllocationRun).where(m.AllocationRun.pool_id == p.id,
                                                             m.AllocationRun.current.is_(True)))
        out.append(_pool_view(p, run))
    return {"items": out}


@router.get("/pools/{pool_id}/allocation")
def pool_allocation(pool_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    p = c.session.get(m.CostPoolRow, pool_id)
    if p is None:
        raise NotFound("pool")
    runs = list(c.session.scalars(select(m.AllocationRun).where(m.AllocationRun.pool_id == p.id)
                                  .order_by(m.AllocationRun.created_at.desc())))
    current = next((r for r in runs if r.current), None)
    return {"pool": _pool_view(p, current), "lines": current.lines if current else {},
            "history": [{"id": r.id, "method": r.method, "allocated_total": fmt(r.allocated_total),
                         "created_at": r.created_at, "current": r.current} for r in runs]}


class PoolIn(BaseModel):
    pool_ref: str = Field(min_length=3, max_length=120)
    name: str = Field(min_length=3, max_length=200)
    currency: str = Field(min_length=3, max_length=3)
    total: str
    idle: str = "0"
    excluded: str = "0"
    unassigned: str = "0"
    driver: str = Field(default="active_seconds", pattern=r"^(active_seconds|transactions|usage:[a-z0-9_.]+)$")
    fallback: str | None = Field(default=None, pattern="^(equal|none)$")
    period_start: datetime
    period_end: datetime
    team: str | None = None
    invoice_ref: str | None = None


@router.post("/pools", status_code=201, summary="Record a pool or a corrected version of one (supersedes the prior)")
def create_pool(body: PoolIn, c: Ctx = Depends(require("finance.manage"))) -> dict[str, Any]:
    total, idle = _dec(body.total, "total"), _dec(body.idle, "idle")
    excluded, unassigned = _dec(body.excluded, "excluded"), _dec(body.unassigned, "unassigned")
    if idle + excluded + unassigned > total:
        raise ServiceError("invalid_pool", "idle + excluded + unassigned cannot exceed the total")
    if body.period_start.tzinfo is None or body.period_end <= body.period_start:
        raise ServiceError("invalid_period", "period needs timezone-aware start < end")
    prior = c.session.scalar(select(m.CostPoolRow).where(m.CostPoolRow.pool_ref == body.pool_ref,
                                                         m.CostPoolRow.status == "active"))
    version = 1
    if prior is not None:
        prior.status, version = "superseded", prior.version + 1
        for run in c.session.scalars(select(m.AllocationRun).where(m.AllocationRun.pool_id == prior.id,
                                                                   m.AllocationRun.current.is_(True))):
            run.current = False
            for ref in run.lines:
                tx = c.session.scalar(select(m.Transaction).where(m.Transaction.external_ref == ref))
                if tx is not None:
                    jobs.enqueue(c.session, c.actor.tenant_id, "evaluate_journey",
                                 {"journey_id": tx.journey_id, "revision": None, "cause": "pool_corrected"},
                                 dedupe_key=f"eval:{tx.journey_id}")
    p = m.CostPoolRow(id=new_id("pool"), tenant_id=c.actor.tenant_id, pool_ref=body.pool_ref, version=version,
                      name=body.name, currency=body.currency.upper(), total=total, idle=idle, excluded=excluded,
                      unassigned=unassigned, driver=body.driver, fallback=body.fallback, period_start=body.period_start,
                      period_end=body.period_end, team=body.team, invoice_ref=body.invoice_ref, status="active",
                      recorded_at=clock.now())
    c.session.add(p)
    c.session.flush()
    jobs.enqueue(c.session, c.actor.tenant_id, "allocate_pools", {"period": body.period_start.strftime("%Y-%m")},
                 dedupe_key=f"alloc:{body.period_start.strftime('%Y-%m')}")
    audit(c.session, c.actor, "pool.recorded", "cost_pool", p.id, pool=body.pool_ref, version=version, total=fmt(total))
    return _pool_view(p, None)


@router.post("/pools/{pool_id}/allocate", summary="Run allocation for a pool now")
def allocate(pool_id: str, c: Ctx = Depends(require("finance.manage"))) -> dict[str, Any]:
    p = c.session.get(m.CostPoolRow, pool_id)
    if p is None or p.status != "active":
        raise NotFound("active pool")
    result = pool_svc.run_pool(c.session, c.actor.tenant_id, p)
    audit(c.session, c.actor, "pool.allocated", "cost_pool", p.id, **{k: str(v) for k, v in result.items()})
    return result


# ---------------------------------------------------------------------------------------------------- FX
class FxIn(BaseModel):
    base: str = Field(min_length=3, max_length=3)
    quote: str = Field(min_length=3, max_length=3)
    rate: str
    as_of: datetime
    source: str = Field(min_length=2, max_length=120)


@router.get("/fx")
def list_fx(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    rows = c.session.scalars(select(m.FxRate).order_by(m.FxRate.as_of.desc()))
    return {"items": [{"id": r.id, "base": r.base, "quote": r.quote, "rate": f"{r.rate.normalize():f}",
                       "as_of": r.as_of, "source": r.source, "approved_by": r.approved_by,
                       "status": "approved" if r.approved_by else "pending_approval"} for r in rows]}


@router.post("/fx", status_code=201, summary="Propose an FX rate (needs a second finance approver)")
def create_fx(body: FxIn, c: Ctx = Depends(require("finance.manage"))) -> dict[str, Any]:
    rate = _dec(body.rate, "rate")
    if rate <= 0:
        raise ServiceError("invalid_amount", "rate must be positive")
    row = m.FxRate(id=new_id("fx"), tenant_id=c.actor.tenant_id, base=body.base.upper(), quote=body.quote.upper(),
                   rate=rate, as_of=body.as_of, source=body.source, recorded_at=clock.now())
    c.session.add(row)
    audit(c.session, c.actor, "fx.proposed", "fx_rate", row.id, pair=f"{row.base}{row.quote}", rate=body.rate)
    return {"id": row.id, "status": "pending_approval"}


@router.post("/fx/{fx_id}/approve")
def approve_fx(fx_id: str, c: Ctx = Depends(require("finance.manage"))) -> dict[str, Any]:
    row = c.session.get(m.FxRate, fx_id)
    if row is None:
        raise NotFound("fx rate")
    if row.approved_by:
        raise Conflict("invalid_transition", "already approved")
    proposer = c.session.scalar(select(m.AuditRecord.actor_id).where(m.AuditRecord.action == "fx.proposed",
                                                                     m.AuditRecord.target_id == row.id))
    if proposer == c.actor.ref:
        raise Forbidden("the proposer cannot approve their own FX rate")
    row.approved_by = c.actor.ref
    audit(c.session, c.actor, "fx.approved", "fx_rate", row.id)
    return {"id": row.id, "status": "approved"}


# ---------------------------------------------------------------------------------------------------- statements
class StatementIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    filters: dict[str, Any] = Field(default_factory=dict)


@router.post("/statements", status_code=201, summary="Publish an immutable statement with its manifest")
def publish(body: StatementIn, c: Ctx = Depends(require("statements.publish"))) -> dict[str, Any]:
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    snap = reports.publish(c.session, c.actor, body.name, body.filters, tz=tenant.timezone if tenant else "UTC")
    return _snap_view(snap)


def _snap_view(s: m.Snapshot) -> dict[str, Any]:
    return {"id": s.id, "name": s.name, "kind": s.kind, "cutoff": s.cutoff, "filters": s.filters,
            "timezone": s.timezone, "manifest": s.manifest, "totals": s.totals, "digest": s.digest,
            "created_by": s.created_by, "created_at": s.created_at}


@router.get("/statements")
def list_statements(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return {"items": [_snap_view(s) for s in c.session.scalars(select(m.Snapshot).order_by(m.Snapshot.cutoff.desc()))]}


@router.get("/statements/{snapshot_id}")
def get_statement(snapshot_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    s = c.session.get(m.Snapshot, snapshot_id)
    if s is None:
        raise NotFound("statement")
    return _snap_view(s)


@router.get("/statements/{snapshot_id}/reproduce", summary="Recompute the statement as of its cutoff")
def reproduce(snapshot_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return reports.reproduce(c.session, snapshot_id)


@router.get("/statements/{snapshot_id}/bridge", summary="Original vs latest, with every correction itemised")
def bridge(snapshot_id: str, view: str = "scenario", c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return reports.bridge(c.session, snapshot_id, view)


# ---------------------------------------------------------------------------------------------------- reconciliation
class InvoiceIn(BaseModel):
    reference: str = Field(min_length=2, max_length=200)
    period: str = Field(pattern=r"^\d{4}-\d{2}$")
    amount: str
    currency: str = Field(min_length=3, max_length=3)
    cost_type: str = Field(default="direct", pattern="^(direct|labour|shared|other)$")
    provider: str | None = Field(default=None, max_length=60, description="compare only usage billed by this provider")
    tolerance: str = "0.01"


@router.post("/reconciliations", status_code=201, summary="Compare a provider invoice with ledger costs")
def reconcile(body: InvoiceIn, c: Ctx = Depends(require("finance.manage"))) -> dict[str, Any]:
    invoice, tol = _dec(body.amount, "amount"), _dec(body.tolerance, "tolerance")
    start = datetime.fromisoformat(f"{body.period}-01T00:00:00+00:00")
    y, mo = int(body.period[:4]), int(body.period[5:])
    end = datetime(y + (mo == 12), mo % 12 + 1, 1, tzinfo=start.tzinfo)
    q = select(m.Posting).where(m.Posting.kind == "cost", m.Posting.cost_type == body.cost_type,
                                m.Posting.currency == body.currency.upper(), m.Posting.effective_at >= start,
                                m.Posting.effective_at < end)
    postings = list(c.session.scalars(q))
    if body.provider:
        postings = [p for p in postings if p.economic_key.startswith(f"cost:usage:{body.provider}:")]
    ledger = -sum((p.amount for p in postings), Decimal(0))
    diff_ = invoice - ledger
    status = "matched" if abs(diff_) <= tol else "difference"
    rec = m.Reconciliation(id=new_id("rec"), tenant_id=c.actor.tenant_id, kind="invoice", period=body.period,
                           reference=body.reference, source_total=invoice, ledger_total=ledger, difference=diff_,
                           currency=body.currency.upper(), status=status,
                           detail={"cost_type": body.cost_type, "provider": body.provider, "postings": len(postings),
                                   "tolerance": body.tolerance,
                                   "explanation": None if status == "matched" else
                                   ("ledger below invoice: usage may be missing, unlinked or priced on an older card"
                                    if diff_ > 0 else "ledger above invoice: duplicate usage, wrong rate or credits not yet recorded")},
                           created_by=c.actor.ref, created_at=clock.now())
    c.session.add(rec)
    if status == "difference":
        raise_alert(c.session, c.actor.tenant_id, f"recon:{rec.id}", "warning",
                    f"Invoice {body.reference} differs from ledger by {fmt(diff_)} {rec.currency}",
                    {"reconciliation": rec.id})
    audit(c.session, c.actor, "reconciliation.run", "reconciliation", rec.id, status=status)
    return _rec_view(rec)


def _rec_view(r: m.Reconciliation) -> dict[str, Any]:
    return {"id": r.id, "kind": r.kind, "period": r.period, "reference": r.reference, "source_total": fmt(r.source_total),
            "ledger_total": fmt(r.ledger_total), "difference": fmt(r.difference), "currency": r.currency,
            "status": r.status, "detail": r.detail, "created_at": r.created_at}


@router.get("/reconciliations")
def list_reconciliations(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    rows = c.session.scalars(select(m.Reconciliation).order_by(m.Reconciliation.created_at.desc()))
    pools = []
    for p in c.session.scalars(select(m.CostPoolRow).where(m.CostPoolRow.status == "active")):
        run = c.session.scalar(select(m.AllocationRun).where(m.AllocationRun.pool_id == p.id, m.AllocationRun.current.is_(True)))
        posted = c.session.scalar(select(func.coalesce(func.sum(m.Posting.amount), 0))
                                  .where(m.Posting.economic_key.like(f"cost:alloc:{p.pool_ref}:%")))
        pools.append({"pool": p.pool_ref, "version": p.version, "total": fmt(p.total),
                      "allocated": fmt(run.allocated_total) if run else None,
                      "posted_to_ledger": fmt(-Decimal(posted or 0)),
                      "unassigned": fmt(run.unassigned) if run else fmt(p.total), "idle": fmt(p.idle),
                      "excluded": fmt(p.excluded), "status": "allocated" if run else "pending allocation"})
    return {"items": [_rec_view(r) for r in rows], "pools": pools}
