"""Policies, rate cards, reviews and corrections."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from troi_core import jobs
from troi_core.db import models as m
from troi_core.services import policies, reviews
from troi_core.services.common import NotFound, ServiceError, audit
from troi_core.services.registry import PolicyResolver
from troi_policies.compiler import PolicyError, parse_document

from ..deps import CommitRoute, Ctx, clamp_limit, require

router = APIRouter(prefix="/v1", tags=["policies & reviews"], route_class=CommitRoute)


class PolicyDocIn(BaseModel):
    document: dict[str, Any] | None = None
    text: str | None = Field(default=None, max_length=512 * 1024)
    format: str = Field(default="json", pattern="^(json|yaml|yml)$")


def _doc(body: PolicyDocIn) -> dict[str, Any]:
    if body.document is not None:
        return body.document
    if body.text is None:
        raise ServiceError("invalid_policy", "send document (object) or text with format")
    try:
        return parse_document(body.text, body.format)
    except PolicyError as exc:
        raise ServiceError("invalid_policy", "could not parse the policy", detail=exc.errors) from exc


def _tenant(c: Ctx) -> m.Tenant:
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    assert tenant is not None
    return tenant


@router.get("/policies", summary="Policy releases (all lifecycle states)")
def list_policies(c: Ctx = Depends(require("read")), status: str | None = None, kind: str | None = None) -> dict[str, Any]:
    q = select(m.PolicyRelease).order_by(m.PolicyRelease.policy_id, m.PolicyRelease.created_at.desc())
    if status:
        q = q.where(m.PolicyRelease.status.in_(status.split(",")))
    if kind:
        q = q.where(m.PolicyRelease.kind == kind)
    return {"items": [policies.release_view(r) for r in c.session.scalars(q)]}


@router.get("/policies/releases/{release_id}")
def get_release(release_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    rel = c.session.get(m.PolicyRelease, release_id)
    if rel is None:
        raise NotFound("policy release")
    history = [policies.release_view(r) for r in c.session.scalars(
        select(m.PolicyRelease).where(m.PolicyRelease.policy_id == rel.policy_id).order_by(m.PolicyRelease.created_at))]
    return {**policies.release_view(rel, with_content=True), "history": history}


@router.get("/policies/effective", summary="Compiled policy for a scope, with layer provenance")
def effective(task_type: str, channel: str | None = None, at: datetime | None = None,
              c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    from troi_core.ids import clock
    resolver = PolicyResolver(c.session, _tenant(c))
    try:
        compiled = resolver.compile(task_type, channel, at or clock.now())
    except PolicyError as exc:
        raise ServiceError("no_policy", "no effective policy for this scope", detail=exc.errors) from exc
    return {"digest": compiled.digest, "layers": compiled.layers, "warnings": compiled.warnings,
            "policy": compiled.content}


@router.post("/policies/validate", summary="Schema, safety, compile and fixture checks for a candidate layer")
def validate(body: PolicyDocIn, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return policies.validate_document(c.session, _tenant(c), _doc(body))


class SimulateIn(PolicyDocIn):
    release_id: str | None = None
    journey: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    task_type: str | None = None


@router.post("/policies/simulate", summary="Replay historical evidence under a candidate release (no writes)")
def simulate(body: SimulateIn, c: Ctx = Depends(require("scenarios.manage"))) -> dict[str, Any]:
    from troi_core.services import scenarios
    release_id = body.release_id
    if release_id is None:
        raise ServiceError("release_required", "save the candidate as a draft first and pass release_id")
    rel = c.session.get(m.PolicyRelease, release_id)
    if rel is None:
        raise NotFound("policy release")
    task_type = body.task_type or (rel.scope or {}).get("task_type")
    return scenarios.run(c.session, _tenant(c), {"policy_release": release_id}, journey=body.journey,
                         date_from=body.date_from, date_to=body.date_to, task_type=task_type)


class DraftIn(PolicyDocIn):
    change_reason: str = Field(min_length=5, max_length=2000)
    based_on: str | None = None


@router.post("/policies/releases", status_code=201, summary="Create a draft release")
def create_release(body: DraftIn, c: Ctx = Depends(require("policy.author"))) -> dict[str, Any]:
    rel = policies.create_draft(c.session, c.actor, _tenant(c), _doc(body), body.change_reason, based_on=body.based_on)
    return policies.release_view(rel, with_content=True)


class UpdateIn(PolicyDocIn):
    change_reason: str | None = None
    lock_version: int | None = None


@router.put("/policies/releases/{release_id}")
def update_release(release_id: str, body: UpdateIn, c: Ctx = Depends(require("policy.author"))) -> dict[str, Any]:
    rel = policies.update_draft(c.session, c.actor, release_id, _doc(body), body.change_reason, body.lock_version)
    return policies.release_view(rel, with_content=True)


class LockIn(BaseModel):
    lock_version: int | None = None
    comment: str = Field(default="", max_length=2000)


@router.post("/policies/releases/{release_id}/submit")
def submit(release_id: str, body: LockIn, c: Ctx = Depends(require("policy.author"))) -> dict[str, Any]:
    return policies.submit(c.session, c.actor, _tenant(c), release_id, body.lock_version)


@router.post("/policies/releases/{release_id}/approve")
def approve(release_id: str, body: LockIn, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return policies.release_view(policies.approve(c.session, c.actor, release_id, body.comment, body.lock_version))


@router.post("/policies/releases/{release_id}/reject")
def reject(release_id: str, body: LockIn, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return policies.release_view(policies.reject(c.session, c.actor, release_id, body.comment))


class ActivateIn(BaseModel):
    valid_from: datetime | None = None
    backfill: bool = False


@router.post("/policies/releases/{release_id}/activate")
def activate(release_id: str, body: ActivateIn, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return policies.activate(c.session, c.actor, release_id, valid_from=body.valid_from, backfill=body.backfill)


class RollbackIn(BaseModel):
    new_version: str = Field(min_length=1, max_length=20)
    change_reason: str = Field(default="", max_length=2000)


@router.post("/policies/releases/{release_id}/rollback", status_code=201,
             summary="Draft a new version restoring an earlier release's content")
def rollback(release_id: str, body: RollbackIn, c: Ctx = Depends(require("policy.author"))) -> dict[str, Any]:
    rel = policies.rollback(c.session, c.actor, _tenant(c), release_id, body.new_version, body.change_reason)
    return policies.release_view(rel, with_content=True)


@router.get("/policies/releases/{release_id}/diff")
def diff(release_id: str, against: str | None = None, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    from troi_core.services.registry import release_doc
    from troi_policies.compiler import diff_documents, is_monetary_change
    rel = c.session.get(m.PolicyRelease, release_id)
    if rel is None:
        raise NotFound("policy release")
    base = c.session.get(m.PolicyRelease, against) if against else c.session.scalar(
        select(m.PolicyRelease).where(m.PolicyRelease.policy_id == rel.policy_id, m.PolicyRelease.status == "active",
                                      m.PolicyRelease.id != rel.id).limit(1))
    if base is None:
        return {"against": None, "changes": [], "monetary": True}
    changes = diff_documents(release_doc(base), release_doc(rel))
    return {"against": policies.release_view(base), "changes": changes, "monetary": is_monetary_change(changes)}


# ---------------------------------------------------------------------------------------------------- rate cards
@router.get("/rates")
def list_rates(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    can = "rates.view" in c.actor.permissions
    rows = c.session.scalars(select(m.RateCardRow).order_by(m.RateCardRow.card_id, m.RateCardRow.effective_from))
    return {"items": [policies.rate_view(r, can) for r in rows], "labour_rates_masked": not can}


class RateCardIn(BaseModel):
    document: dict[str, Any]


@router.post("/rates", status_code=201, summary="Draft a new rate-card version (needs independent approval)")
def draft_rate(body: RateCardIn, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    row = policies.draft_rate_card(c.session, c.actor, body.document)
    return policies.rate_view(row, True)


@router.post("/rates/{row_id}/approve")
def approve_rate(row_id: str, c: Ctx = Depends(require("rates.manage"))) -> dict[str, Any]:
    return policies.rate_view(policies.approve_rate_card(c.session, c.actor, row_id), True)


# ---------------------------------------------------------------------------------------------------- reviews
@router.get("/reviews", summary="Review queue")
def list_reviews(c: Ctx = Depends(require("read")), status: str | None = "open,assigned,deferred,evidence_requested,awaiting_second_approval",
                 kind: str | None = None, assignee: str | None = None, limit: int | None = None,
                 offset: int = 0) -> dict[str, Any]:
    limit = clamp_limit(limit)
    q = select(m.Review, m.Transaction).outerjoin(
        m.Transaction, (m.Transaction.tenant_id == m.Review.tenant_id) & (m.Transaction.id == m.Review.transaction_id))
    if status:
        q = q.where(m.Review.status.in_(status.split(",")))
    if kind:
        q = q.where(m.Review.kind.in_(kind.split(",")))
    if assignee:
        q = q.where(m.Review.assignee_id == (c.actor.ref if assignee == "me" else assignee))
    total = c.session.scalar(select(func.count()).select_from(q.subquery()))
    q = q.order_by(m.Review.exposure.desc().nulls_last(), m.Review.created_at).offset(max(offset, 0)).limit(limit)
    items = [reviews.review_view(r, t) for r, t in c.session.execute(q)]
    counts = dict(c.session.execute(select(m.Review.kind, func.count()).where(m.Review.status.in_(reviews.OPEN))
                                    .group_by(m.Review.kind)).all())
    return {"items": items, "total": total, "open_by_kind": counts}


@router.get("/reviews/{review_id}")
def get_review(review_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    r = c.session.get(m.Review, review_id)
    if r is None:
        raise NotFound("review")
    tx = c.session.get(m.Transaction, r.transaction_id) if r.transaction_id else None
    decisions = [{"id": d.id, "reviewer_id": d.reviewer_id, "action": d.action, "label": d.label,
                  "reason_code": d.reason_code, "comment": d.comment, "status": d.status, "approved_by": d.approved_by,
                  "created_at": d.created_at}
                 for d in c.session.scalars(select(m.ReviewDecision).where(m.ReviewDecision.review_id == r.id)
                                            .order_by(m.ReviewDecision.created_at))]
    return {**reviews.review_view(r, tx), "decisions": decisions}


class ReviewActIn(BaseModel):
    action: str
    label: str | None = None
    reason_code: str | None = Field(default=None, max_length=60)
    comment: str = Field(default="", max_length=4000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=100)
    assignee_id: str | None = None
    due_at: datetime | None = None
    lock_version: int | None = None


@router.post("/reviews/{review_id}/decisions", summary="Assign, defer, request evidence, dismiss, confirm or adjudicate")
def review_decision(review_id: str, body: ReviewActIn, c: Ctx = Depends(require("review.act"))) -> dict[str, Any]:
    return reviews.act(c.session, c.actor, _tenant(c), review_id, action=body.action, label=body.label,
                       reason_code=body.reason_code, comment=body.comment, evidence_ids=body.evidence_ids,
                       assignee_id=body.assignee_id, due_at=body.due_at, lock_version=body.lock_version)


@router.post("/reviews/{review_id}/semantic", summary="Re-run the advisory semantic review (stored as a new model run)")
def rerun_semantic(review_id: str, c: Ctx = Depends(require("review.act"))) -> dict[str, Any]:
    r = c.session.get(m.Review, review_id)
    if r is None or not r.transaction_id:
        raise NotFound("review")
    if r.kind == "audit":
        raise ServiceError("blind_audit", "random-audit reviews stay blind: no model suggestion is attached")
    jobs.enqueue(c.session, c.actor.tenant_id, "semantic_review", {"transaction_id": r.transaction_id},
                 dedupe_key=f"sem:{r.transaction_id}")
    audit(c.session, c.actor, "semantic.requested", "review", r.id)
    return {"status": "queued"}


class ApprovalIn(BaseModel):
    approve: bool
    comment: str = Field(default="", max_length=4000)


@router.post("/reviews/{review_id}/approval", summary="Second approval for a high-exposure correction")
def review_approval(review_id: str, body: ApprovalIn, c: Ctx = Depends(require("review.approve"))) -> dict[str, Any]:
    return reviews.second_approval(c.session, c.actor, review_id, approve=body.approve, comment=body.comment)


class RevokeIn(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)


@router.post("/corrections/{adjudication_id}/revoke")
def revoke(adjudication_id: str, body: RevokeIn, c: Ctx = Depends(require("review.approve"))) -> dict[str, Any]:
    return reviews.revoke_correction(c.session, c.actor, adjudication_id, body.reason)
