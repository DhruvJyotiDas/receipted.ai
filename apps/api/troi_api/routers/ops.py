"""Scenarios, experiments, alerts, investigations, jobs and health."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from troi_core import jobs
from troi_core.db import models as m
from troi_core.db.session import scoped
from troi_core.ids import clock, new_id
from troi_core.services import experiments as exp_svc
from troi_core.services import scenarios
from troi_core.services.common import Conflict, NotFound, ServiceError, audit

from ..deps import CommitRoute, Ctx, clamp_limit, require, settings_of

router = APIRouter(prefix="/v1", tags=["analysis & operations"], route_class=CommitRoute)
health_router = APIRouter(tags=["health"])


# ---------------------------------------------------------------------------------------------------- scenarios
class ScenarioIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    overrides: dict[str, Any] = Field(default_factory=dict)
    journey: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    channel: str | None = None
    task_type: str | None = None
    save: bool = False


@router.post("/scenarios:run", summary="What-if over stored evidence; never changes the ledger")
def run_scenario(body: ScenarioIn, c: Ctx = Depends(require("scenarios.manage"))) -> dict[str, Any]:
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    result = scenarios.run(c.session, tenant, body.overrides, journey=body.journey, date_from=body.date_from,
                           date_to=body.date_to, channel=body.channel, task_type=body.task_type)
    if body.save:
        sc = m.Scenario(id=new_id("scn"), tenant_id=c.actor.tenant_id, name=body.name or "Untitled scenario",
                        overrides={"overrides": body.overrides, "journey": body.journey, "channel": body.channel,
                                   "task_type": body.task_type,
                                   "date_from": body.date_from.isoformat() if body.date_from else None,
                                   "date_to": body.date_to.isoformat() if body.date_to else None},
                        result={k: result[k] for k in ("baseline", "scenario", "changed_transactions", "journeys")},
                        status="saved", created_by=c.actor.ref, created_at=clock.now())
        c.session.add(sc)
        result["scenario_id"] = sc.id
        audit(c.session, c.actor, "scenario.saved", "scenario", sc.id)
    return result


@router.get("/scenarios")
def list_scenarios(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    rows = c.session.scalars(select(m.Scenario).order_by(m.Scenario.created_at.desc()).limit(100))
    return {"items": [{"id": s.id, "name": s.name, "overrides": s.overrides, "result": s.result, "status": s.status,
                       "created_by": s.created_by, "created_at": s.created_at} for s in rows]}


# ---------------------------------------------------------------------------------------------------- experiments
class ExperimentIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    hypothesis: str = Field(default="", max_length=4000)
    design: str = Field(default="randomized", pattern="^(randomized|observational|repricing)$")
    variants: list[str] = Field(min_length=2, max_length=6)
    eligibility: dict[str, Any] = Field(default_factory=dict)
    guardrails: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    maturity_days: int = Field(default=7, ge=0, le=365)
    linked_release: str | None = None


def _exp_view(e: m.Experiment) -> dict[str, Any]:
    return {"id": e.id, "name": e.name, "hypothesis": e.hypothesis, "status": e.status, "design": e.design,
            "variants": e.variants, "eligibility": e.eligibility, "guardrails": e.guardrails,
            "maturity_days": e.maturity_days, "decision": e.decision, "linked_release": e.linked_release,
            "created_by": e.created_by, "created_at": e.created_at}


@router.get("/experiments")
def list_experiments(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return {"items": [_exp_view(e) for e in c.session.scalars(select(m.Experiment).order_by(m.Experiment.created_at.desc()))]}


@router.post("/experiments", status_code=201)
def create_experiment(body: ExperimentIn, c: Ctx = Depends(require("experiments.manage"))) -> dict[str, Any]:
    if len(set(body.variants)) != len(body.variants):
        raise ServiceError("invalid_variants", "variants must be unique")
    e = m.Experiment(id=new_id("exp"), tenant_id=c.actor.tenant_id, name=body.name, hypothesis=body.hypothesis,
                     status="draft", design=body.design, eligibility=body.eligibility, variants=body.variants,
                     guardrails=body.guardrails, maturity_days=body.maturity_days, linked_release=body.linked_release,
                     created_by=c.actor.ref, created_at=clock.now())
    c.session.add(e)
    audit(c.session, c.actor, "experiment.created", "experiment", e.id)
    return _exp_view(e)


class AssignIn(BaseModel):
    journeys: list[str] = Field(min_length=1, max_length=5000)
    variants: dict[str, str] | None = None


@router.post("/experiments/{exp_id}/assignments")
def assign(exp_id: str, body: AssignIn, c: Ctx = Depends(require("experiments.manage"))) -> dict[str, Any]:
    e = c.session.get(m.Experiment, exp_id)
    if e is None:
        raise NotFound("experiment")
    return {"assignments": exp_svc.assign(c.session, c.actor.tenant_id, e, body.journeys, body.variants)}


class ExpStatusIn(BaseModel):
    status: str = Field(pattern="^(running|analysing|decided)$")
    decision: str | None = Field(default=None, max_length=4000)


@router.post("/experiments/{exp_id}/status")
def experiment_status(exp_id: str, body: ExpStatusIn, c: Ctx = Depends(require("experiments.manage"))) -> dict[str, Any]:
    e = c.session.get(m.Experiment, exp_id)
    if e is None:
        raise NotFound("experiment")
    order = ["draft", "running", "analysing", "decided"]
    if order.index(body.status) <= order.index(e.status):
        raise Conflict("invalid_transition", f"cannot move from {e.status} to {body.status}")
    if body.status == "decided" and not body.decision:
        raise ServiceError("decision_required", "record the decision and its rationale")
    e.status, e.decision = body.status, body.decision or e.decision
    audit(c.session, c.actor, "experiment.status", "experiment", e.id, status=body.status)
    return _exp_view(e)


@router.get("/experiments/{exp_id}/results")
def experiment_results(exp_id: str, view: str = "scenario", c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return exp_svc.results(c.session, exp_id, view)


# ---------------------------------------------------------------------------------------------------- alerts
@router.get("/alerts")
def list_alerts(c: Ctx = Depends(require("read")), status: str = "open,acknowledged") -> dict[str, Any]:
    rows = c.session.scalars(select(m.Alert).where(m.Alert.status.in_(status.split(",")))
                             .order_by(m.Alert.created_at.desc()).limit(200))
    rules = c.session.scalars(select(m.AlertRule).order_by(m.AlertRule.name))
    return {"items": [{"id": a.id, "severity": a.severity, "title": a.title, "detail": a.detail, "status": a.status,
                       "owner_id": a.owner_id, "created_at": a.created_at, "acknowledged_at": a.acknowledged_at,
                       "resolved_at": a.resolved_at} for a in rows],
            "rules": [{"id": r.id, "name": r.name, "kind": r.kind, "params": r.params, "enabled": r.enabled}
                      for r in rules],
            "delivery": "in-app only; external notification channels are disabled in local mode"}


class AlertActIn(BaseModel):
    action: str = Field(pattern="^(acknowledge|resolve|reopen)$")


@router.post("/alerts/{alert_id}")
def act_alert(alert_id: str, body: AlertActIn, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    a = c.session.get(m.Alert, alert_id)
    if a is None:
        raise NotFound("alert")
    now = clock.now()
    if body.action == "acknowledge":
        a.status, a.acknowledged_at, a.owner_id = "acknowledged", now, a.owner_id or c.actor.ref
    elif body.action == "resolve":
        a.status, a.resolved_at = "resolved", now
    else:
        a.status = "open"
    audit(c.session, c.actor, f"alert.{body.action}", "alert", a.id)
    return {"id": a.id, "status": a.status}


class RuleIn(BaseModel):
    enabled: bool | None = None
    params: dict[str, Any] | None = None


@router.put("/alerts/rules/{rule_id}")
def update_rule(rule_id: str, body: RuleIn, c: Ctx = Depends(require("alerts.manage"))) -> dict[str, Any]:
    r = c.session.get(m.AlertRule, rule_id)
    if r is None:
        raise NotFound("alert rule")
    if body.enabled is not None:
        r.enabled = body.enabled
    if body.params is not None:
        allowed = set(r.params or {})
        if set(body.params) - allowed:
            raise ServiceError("invalid_params", f"allowed params: {sorted(allowed)}")
        r.params = {**r.params, **body.params}
    audit(c.session, c.actor, "alert_rule.updated", "alert_rule", r.id)
    return {"id": r.id, "enabled": r.enabled, "params": r.params}


# ---------------------------------------------------------------------------------------------------- investigations
class InvestigationIn(BaseModel):
    category: str = Field(min_length=3, max_length=200)
    title: str = Field(min_length=3, max_length=300)
    note: str | None = Field(default=None, max_length=4000)
    follow_up_at: datetime | None = None


def _inv_view(i: m.Investigation) -> dict[str, Any]:
    return {"id": i.id, "category": i.category, "title": i.title, "owner_id": i.owner_id, "status": i.status,
            "notes": i.notes, "follow_up_at": i.follow_up_at, "created_at": i.created_at}


@router.get("/investigations")
def list_investigations(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return {"items": [_inv_view(i) for i in c.session.scalars(select(m.Investigation).order_by(m.Investigation.created_at.desc()))]}


@router.post("/investigations", status_code=201)
def create_investigation(body: InvestigationIn, c: Ctx = Depends(require("investigations.manage"))) -> dict[str, Any]:
    notes = [{"at": clock.now().isoformat(), "by": c.actor.ref, "text": body.note}] if body.note else []
    i = m.Investigation(id=new_id("inv"), tenant_id=c.actor.tenant_id, category=body.category, title=body.title,
                        owner_id=c.actor.ref, status="open", notes=notes, follow_up_at=body.follow_up_at,
                        created_at=clock.now())
    c.session.add(i)
    audit(c.session, c.actor, "investigation.created", "investigation", i.id)
    return _inv_view(i)


class NoteIn(BaseModel):
    text: str | None = Field(default=None, max_length=4000)
    status: str | None = Field(default=None, pattern="^(open|monitoring|closed)$")
    owner_id: str | None = None
    follow_up_at: datetime | None = None


@router.post("/investigations/{inv_id}")
def update_investigation(inv_id: str, body: NoteIn, c: Ctx = Depends(require("investigations.manage"))) -> dict[str, Any]:
    i = c.session.get(m.Investigation, inv_id)
    if i is None:
        raise NotFound("investigation")
    if body.text:
        i.notes = [*i.notes, {"at": clock.now().isoformat(), "by": c.actor.ref, "text": body.text}]
    if body.status:
        i.status = body.status
    if body.owner_id:
        i.owner_id = body.owner_id
    if body.follow_up_at:
        i.follow_up_at = body.follow_up_at
    audit(c.session, c.actor, "investigation.updated", "investigation", i.id)
    return _inv_view(i)


# ---------------------------------------------------------------------------------------------------- jobs
@router.get("/admin/jobs", summary="Queue depth, failures and dead letters")
def list_jobs(c: Ctx = Depends(require("admin.settings")), status: str = "dead,queued,running",
              limit: int | None = None) -> dict[str, Any]:
    rows = c.session.scalars(select(m.Job).where(m.Job.status.in_(status.split(",")))
                             .order_by(m.Job.updated_at.desc()).limit(clamp_limit(limit)))
    depth = dict(c.session.execute(select(m.Job.status, func.count()).group_by(m.Job.status)).all())
    return {"depth": depth, "oldest_queued_seconds": jobs.oldest_queued_age(c.session),
            "items": [{"id": j.id, "kind": j.kind, "status": j.status, "attempts": j.attempts,
                       "last_error": j.last_error, "run_after": j.run_after, "updated_at": j.updated_at} for j in rows]}


@router.post("/admin/jobs/{job_id}/replay")
def replay(job_id: str, c: Ctx = Depends(require("admin.settings"))) -> dict[str, Any]:
    if not jobs.replay_dead(c.session, job_id):
        raise Conflict("not_dead", "only dead-lettered jobs can be replayed")
    audit(c.session, c.actor, "job.replayed", "job", job_id)
    return {"id": job_id, "status": "queued"}


# ---------------------------------------------------------------------------------------------------- health
@health_router.get("/healthz", summary="Liveness")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@health_router.get("/readyz", summary="Readiness: database reachable and migrated")
def readyz(request: Request) -> dict[str, Any]:
    settings = settings_of(request)
    try:
        with scoped(settings.database_url) as s:
            s.execute(text("select 1"))
            version = s.execute(text("select version_num from alembic_version")).scalar()
    except Exception as exc:  # noqa: BLE001 - readiness reports any failure
        raise ServiceError("not_ready", f"database unavailable: {type(exc).__name__}", status=503) from exc
    return {"status": "ready", "migration": version, "time": clock.now().isoformat()}


# ---------------------------------------------------------------------------------------------------- demo walkthrough
_REVERSAL = ("urn:demo:processor", "pay-evt-5104")


def _reversal_delivered(c: Ctx) -> bool:
    return c.session.scalar(select(func.count()).select_from(m.Event).where(
        m.Event.source_name == _REVERSAL[0], m.Event.source_event_id == _REVERSAL[1])) > 0


def _demo_pilot(request: Request, c: Ctx) -> m.Tenant:
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    if not settings_of(request).demo_mode or tenant is None or tenant.kind != "pilot":
        raise ServiceError("not_available", "only available in demo mode for the synthetic refund pilot", status=404)
    return tenant


@router.get("/demo/reversal", summary="Demo only: whether the refund pilot's late reversal has been delivered")
def reversal_status(request: Request, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    _demo_pilot(request, c)
    return {"delivered": _reversal_delivered(c)}


@router.post("/demo/deliver-reversal", summary="Demo only: deliver the refund pilot's late processor reversal")
def deliver_reversal(request: Request, c: Ctx = Depends(require("ingest"))) -> dict[str, Any]:
    from troi_core.config import ROOT
    from troi_core.services import ingest, workspaces

    tenant = _demo_pilot(request, c)
    if _reversal_delivered(c):
        raise Conflict("already_delivered", "the late reversal has already been delivered to this workspace")
    events = workspaces.read_jsonl(ROOT / "demo" / "refund_journey" / "reversal.jsonl")
    receipts = ingest.ingest(c.session, c.actor, events)
    audit(c.session, c.actor, "demo.reversal_delivered", "tenant", tenant.id)
    return {"receipts": [r.as_dict() for r in receipts],
            "note": "Synthetic processor event pay-evt-5104 (refund rf_21 reversed). The worker re-evaluates the journey."}
