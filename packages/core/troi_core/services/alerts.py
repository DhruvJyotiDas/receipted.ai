"""In-app alert inbox and rule evaluation (source lag, review backlog, reconciliation gaps, dead jobs, budgets)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..db import models as m
from ..ids import clock, new_id

DEFAULT_RULES = [
    {"name": "Source silent beyond expected interval", "kind": "source_lag", "params": {"grace_factor": 2}},
    {"name": "Review backlog above 25 open items", "kind": "review_backlog", "params": {"max_open": 25}},
    {"name": "Reconciliation difference", "kind": "reconciliation_gap", "params": {"tolerance": "0.01"}},
    {"name": "Dead-lettered jobs", "kind": "dead_jobs", "params": {}},
    {"name": "Model evaluation budget", "kind": "model_budget", "params": {"monthly_limit": "50.00"}},
]


def raise_alert(session: Session, tenant_id: str, dedupe_key: str, severity: str, title: str,
                detail: dict[str, Any], rule_id: str | None = None, owner_id: str | None = None) -> None:
    session.execute(insert(m.Alert).values(
        id=new_id("alr"), tenant_id=tenant_id, rule_id=rule_id, dedupe_key=dedupe_key[:200], severity=severity,
        title=title[:300], detail=detail, status="open", owner_id=owner_id, created_at=clock.now(),
    ).on_conflict_do_nothing(index_elements=["tenant_id", "dedupe_key"]))


def evaluate_rules(session: Session, tenant_id: str) -> int:
    now = clock.now()
    raised = 0
    for rule in session.scalars(select(m.AlertRule).where(m.AlertRule.enabled.is_(True))):
        p = rule.params or {}
        if rule.kind == "source_lag":
            for s in session.scalars(select(m.Source).where(m.Source.status == "active",
                                                            m.Source.expected_interval_seconds.is_not(None))):
                limit = timedelta(seconds=(s.expected_interval_seconds or 0) * int(p.get("grace_factor", 2)))
                last = s.last_event_at
                if last is None or now - last > limit:
                    raise_alert(session, tenant_id, f"lag:{s.name}:{now:%Y%m%d%H}", "warning",
                                f"Source {s.name} has not reported within {limit}",
                                {"source": s.name, "last_event_at": last.isoformat() if last else None},
                                rule.id, rule.owner_id)
                    raised += 1
        elif rule.kind == "review_backlog":
            n = session.scalar(select(func.count()).select_from(m.Review).where(m.Review.status.in_(("open", "assigned"))))
            if (n or 0) > int(p.get("max_open", 25)):
                raise_alert(session, tenant_id, f"backlog:{now:%Y%m%d}", "warning", f"{n} reviews are open",
                            {"open": n}, rule.id, rule.owner_id)
                raised += 1
        elif rule.kind == "reconciliation_gap":
            tol = Decimal(p.get("tolerance", "0.01"))
            for r in session.scalars(select(m.Reconciliation).where(m.Reconciliation.status == "difference")):
                if abs(r.difference) > tol:
                    raise_alert(session, tenant_id, f"recon:{r.id}", "critical",
                                f"Reconciliation {r.reference} differs by {r.difference.normalize():f} {r.currency}",
                                {"reconciliation": r.id}, rule.id, rule.owner_id)
                    raised += 1
        elif rule.kind == "dead_jobs":
            n = session.scalar(select(func.count()).select_from(m.Job).where(m.Job.status == "dead"))
            if n:
                raise_alert(session, tenant_id, f"dead:{now:%Y%m%d}", "critical", f"{n} jobs dead-lettered",
                            {"dead": n}, rule.id, rule.owner_id)
                raised += 1
        elif rule.kind == "model_budget":
            month = now.strftime("%Y-%m")
            spent = session.scalar(select(func.coalesce(func.sum(m.ModelRun.cost), 0)).where(
                func.to_char(m.ModelRun.created_at, "YYYY-MM") == month)) or Decimal(0)
            if Decimal(spent) > Decimal(p.get("monthly_limit", "50")):
                raise_alert(session, tenant_id, f"budget:{month}", "warning", "Model evaluation budget exceeded",
                            {"spent": str(spent)}, rule.id, rule.owner_id)
                raised += 1
    return raised
