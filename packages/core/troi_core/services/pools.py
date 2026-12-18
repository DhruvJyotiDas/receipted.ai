"""Shared cost pool allocation runs.

A pool covers a period (and optionally a team). Consumers are the transactions that started in the period. Weights
come from the measured driver recorded in each transaction's latest decision. Every consumer appears in the run's
lines (possibly with zero), so the evaluator can distinguish "allocated zero" from "allocation pending". When a run's
lines change, the affected journeys are re-evaluated; the loop converges because allocation never changes the
drivers it reads.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_domain.allocation import CostPool, PoolConsumer, allocate_pool
from troi_domain.money import fmt

from .. import jobs
from ..db import models as m
from ..db.queries import latest_decisions as latest_q
from ..ids import clock, new_id


def _weight(decision: m.Decision | None, driver: str) -> Decimal | None:
    if decision is None:
        return None
    if driver == "transactions":
        return Decimal(1)
    costs = decision.detail.get("costs", [])
    if driver == "active_seconds":
        total = sum((Decimal(c["quantity"]) for c in costs
                     if c["cost_type"] == "labour" and c.get("quantity") and not c.get("explanatory")), Decimal(0))
        return total if total > 0 else None
    if driver.startswith("usage:"):
        unit = driver.split(":", 1)[1]
        total = sum((Decimal(c["quantity"]) for c in costs if c.get("unit") == unit and c.get("quantity")), Decimal(0))
        return total if total > 0 else None
    return None


def latest_decisions(session: Session, tx_ids: list[str]) -> dict[str, m.Decision]:
    if not tx_ids:
        return {}
    return {d.transaction_id: d for d in session.scalars(latest_q(tx_ids=tx_ids))}


def run_pool(session: Session, tenant_id: str, pool: m.CostPoolRow) -> dict[str, Any]:
    q = select(m.Transaction).where(m.Transaction.started_at >= pool.period_start, m.Transaction.started_at < pool.period_end)
    if pool.team:
        q = q.where(m.Transaction.team == pool.team)
    txs = list(session.scalars(q))
    decisions = latest_decisions(session, [t.id for t in txs])
    consumers = [PoolConsumer(t.external_ref, _weight(decisions.get(t.id), pool.driver)) for t in txs]
    domain_pool = CostPool(pool.pool_ref, pool.currency, pool.total, pool.idle, pool.excluded, pool.unassigned,
                           pool.driver, pool.fallback, 2, str(pool.version))
    alloc = allocate_pool(domain_pool, consumers)
    lines = {c.transaction: {"amount": fmt(alloc.allocated.get(c.transaction, Decimal(0))),
                             "weight": fmt(c.weight) if c.weight is not None else None} for c in consumers}
    digest = hashlib.sha256(json.dumps({"lines": lines, "pool": [pool.id, pool.version]}, sort_keys=True).encode()).hexdigest()
    current = session.scalar(select(m.AllocationRun).where(m.AllocationRun.pool_id == pool.id, m.AllocationRun.current.is_(True)))
    if current is not None and current.inputs_digest == digest:
        return {"pool": pool.pool_ref, "changed": False}
    changed_refs = set(lines)
    if current is not None:
        changed_refs = {r for r in set(lines) | set(current.lines)
                        if (lines.get(r) or {}).get("amount") != (current.lines.get(r) or {}).get("amount")}
        current.current = False
    session.add(m.AllocationRun(
        id=new_id("alc"), tenant_id=tenant_id, pool_id=pool.id, method=alloc.method, distributable=alloc.distributable,
        allocated_total=alloc.allocated_total, unassigned=alloc.unassigned, idle=alloc.idle, excluded=alloc.excluded,
        measured_coverage=alloc.measured_coverage, inputs_digest=digest, lines=lines, notes=alloc.notes, current=True,
        created_at=clock.now(),
    ))
    affected = {t.journey_id for t in txs if t.external_ref in changed_refs}
    for jid in affected:
        jobs.enqueue(session, tenant_id, "evaluate_journey", {"journey_id": jid, "revision": None, "cause": "allocation"},
                     dedupe_key=f"eval:{jid}")
    return {"pool": pool.pool_ref, "changed": True, "affected_journeys": len(affected), "method": alloc.method}


def allocate_period(session: Session, tenant_id: str, period: str) -> list[dict[str, Any]]:
    start = datetime.fromisoformat(f"{period}-01T00:00:00+00:00")
    year, month = int(period[:4]), int(period[5:7])
    end = datetime(year + (month == 12), (month % 12) + 1, 1, tzinfo=start.tzinfo)
    pools = session.scalars(select(m.CostPoolRow).where(m.CostPoolRow.status == "active",
                                                        m.CostPoolRow.period_start < end, m.CostPoolRow.period_end > start))
    return [run_pool(session, tenant_id, p) for p in pools]


def pools_covering(session: Session, started_at: datetime, team: str | None) -> list[m.CostPoolRow]:
    q = select(m.CostPoolRow).where(m.CostPoolRow.status == "active", m.CostPoolRow.period_start <= started_at,
                                    m.CostPoolRow.period_end > started_at)
    return [p for p in session.scalars(q) if p.team in (None, team)]
