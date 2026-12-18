"""Review queue and corrections.

* Adjudicating a label writes an ``Adjudication`` (the correction) and re-evaluates the journey; the ledger then
  posts reversals and replacements, so the original decision and statement stay reproducible.
* High-exposure corrections need a second approval from a different person with ``review.approve``.
* Nobody may resolve a dispute they raised, or approve their own adjudication.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import jobs
from ..db import models as m
from ..ids import clock, new_id
from .common import Actor, Conflict, Forbidden, NotFound, ServiceError, audit

OPEN = ("open", "assigned", "deferred", "evidence_requested", "awaiting_second_approval")
ACTIONS = ("assign", "defer", "request_evidence", "dismiss", "adjudicate", "confirm")
LABELS = ("success", "wrong", "errored", "looped", "no_answer")
DEFAULT_SECOND_APPROVAL = Decimal("25.00")


def review_view(r: m.Review, tx: m.Transaction | None = None) -> dict[str, Any]:
    return {"id": r.id, "kind": r.kind, "status": r.status, "reason": r.reason,
            "exposure": None if r.exposure is None else f"{r.exposure.quantize(Decimal('0.01'))}",
            "currency": r.currency, "assignee_id": r.assignee_id, "created_by": r.created_by, "detail": r.detail,
            "due_at": r.due_at, "created_at": r.created_at, "resolved_at": r.resolved_at,
            "lock_version": r.lock_version,
            "transaction": None if tx is None else {"id": tx.id, "ref": tx.external_ref, "label": tx.label,
                                                    "state": tx.state, "channel": tx.channel, "task_type": tx.task_type}}


def _threshold(tenant: m.Tenant) -> Decimal:
    return Decimal(str((tenant.settings or {}).get("second_approval_threshold", DEFAULT_SECOND_APPROVAL)))


def _reevaluate(session: Session, tenant_id: str, tx: m.Transaction) -> None:
    journey = session.get(m.Journey, tx.journey_id)
    if journey is None:
        return
    journey.evidence_revision += 1
    jobs.enqueue(session, tenant_id, "evaluate_journey", {"journey_id": journey.id, "revision": journey.evidence_revision},
                 dedupe_key=f"eval:{journey.id}")


def _apply_adjudication(session: Session, actor: Actor, review: m.Review, tx: m.Transaction, label: str, reason: str,
                        decided_by: str, approved_by: str | None) -> m.Adjudication:
    for prior in session.scalars(select(m.Adjudication).where(m.Adjudication.transaction_id == tx.id,
                                                             m.Adjudication.active.is_(True))):
        prior.active = False
    adj = m.Adjudication(id=new_id("adj"), tenant_id=actor.tenant_id, transaction_id=tx.id, label=label, reason=reason,
                         review_id=review.id, decided_by=decided_by, approved_by=approved_by, active=True,
                         created_at=clock.now())
    session.add(adj)
    review.status, review.resolved_at = "resolved", clock.now()
    _reevaluate(session, actor.tenant_id, tx)
    audit(session, actor, "transaction.corrected", "transaction", tx.id, label=label, review=review.id,
          previous_label=tx.label)
    return adj


def act(session: Session, actor: Actor, tenant: m.Tenant, review_id: str, *, action: str, label: str | None = None,
        reason_code: str | None = None, comment: str = "", evidence_ids: list[str] | None = None,
        assignee_id: str | None = None, due_at: datetime | None = None, lock_version: int | None = None
        ) -> dict[str, Any]:
    actor.require("review.act")
    if action not in ACTIONS:
        raise ServiceError("invalid_action", f"action must be one of {ACTIONS}")
    review = session.scalar(select(m.Review).where(m.Review.id == review_id).with_for_update())
    if review is None:
        raise NotFound("review")
    if lock_version is not None and lock_version != review.lock_version:
        raise Conflict("stale_version", "this review changed since you loaded it; reload it",
                       detail={"current_lock_version": review.lock_version, "status": review.status})
    if review.status not in OPEN or review.status == "awaiting_second_approval":
        raise Conflict("invalid_transition", f"review is {review.status}")
    tx = session.get(m.Transaction, review.transaction_id) if review.transaction_id else None
    if action in ("adjudicate", "confirm", "dismiss") and review.kind == "dispute" and review.created_by == actor.ref:
        raise Forbidden("you raised this dispute; another reviewer must resolve it")
    status = "final"
    result: dict[str, Any] = {}
    review.lock_version += 1
    if action == "assign":
        review.assignee_id, review.status = assignee_id or actor.ref, "assigned"
    elif action == "defer":
        review.status, review.due_at = "deferred", due_at
    elif action == "request_evidence":
        review.status = "evidence_requested"
    elif action == "dismiss":
        if not comment:
            raise ServiceError("comment_required", "dismissing needs a comment")
        review.status, review.resolved_at = "dismissed", clock.now()
    elif action == "confirm":
        review.status, review.resolved_at = "resolved", clock.now()
    elif action == "adjudicate":
        if tx is None:
            raise ServiceError("invalid_action", "this review has no transaction to label")
        if label not in LABELS:
            raise ServiceError("invalid_label", f"label must be one of {LABELS}")
        if not reason_code:
            raise ServiceError("reason_required", "a reason code is required for a correction")
        exposure = review.exposure if review.exposure is not None else Decimal(0)
        if exposure >= _threshold(tenant):
            status = "awaiting_second_approval"
            review.status = "awaiting_second_approval"
        else:
            adj = _apply_adjudication(session, actor, review, tx, label, f"{reason_code}: {comment}".strip(": "),
                                      actor.ref, None)
            result["adjudication_id"] = adj.id
    decision = m.ReviewDecision(id=new_id("rvd"), tenant_id=actor.tenant_id, review_id=review.id,
                                reviewer_id=actor.ref, action=action, label=label, reason_code=reason_code,
                                comment=comment, evidence_ids=evidence_ids or [], status=status,
                                created_at=clock.now())
    session.add(decision)
    audit(session, actor, f"review.{action}", "review", review.id, label=label, status=status)
    return {"review": review_view(review, tx), "decision_id": decision.id, "status": status, **result}


def second_approval(session: Session, actor: Actor, review_id: str, *, approve: bool, comment: str = ""
                    ) -> dict[str, Any]:
    actor.require("review.approve")
    review = session.scalar(select(m.Review).where(m.Review.id == review_id).with_for_update())
    if review is None:
        raise NotFound("review")
    if review.status != "awaiting_second_approval":
        raise Conflict("invalid_transition", f"review is {review.status}")
    pending = session.scalar(select(m.ReviewDecision).where(m.ReviewDecision.review_id == review.id,
                                                           m.ReviewDecision.status == "awaiting_second_approval")
                             .order_by(m.ReviewDecision.created_at.desc()).limit(1))
    if pending is None:
        raise Conflict("invalid_transition", "no adjudication awaits approval")
    if pending.reviewer_id == actor.ref:
        raise Forbidden("the second approval must come from a different person")
    if review.kind == "dispute" and review.created_by == actor.ref:
        raise Forbidden("you raised this dispute; another approver must decide it")
    tx = session.get(m.Transaction, review.transaction_id)
    review.lock_version += 1
    out: dict[str, Any] = {}
    if approve:
        adj = _apply_adjudication(session, actor, review, tx, pending.label or "",
                                  f"{pending.reason_code}: {pending.comment}".strip(": "), pending.reviewer_id, actor.ref)
        out["adjudication_id"] = adj.id
    else:
        review.status = "open"
    session.add(m.ReviewDecision(id=new_id("rvd"), tenant_id=actor.tenant_id, review_id=review.id,
                                 reviewer_id=actor.ref, action="approve" if approve else "reject", label=pending.label,
                                 reason_code=pending.reason_code, comment=comment, status="final",
                                 approved_by=actor.ref, created_at=clock.now()))
    audit(session, actor, "review.second_approval", "review", review.id, approved=approve)
    return {"review": review_view(review, tx), **out}


def revoke_correction(session: Session, actor: Actor, adjudication_id: str, reason: str) -> dict[str, Any]:
    """Withdraw a correction (e.g. it was mistaken). The journey is re-evaluated; history is kept."""
    actor.require("review.approve")
    adj = session.get(m.Adjudication, adjudication_id)
    if adj is None:
        raise NotFound("correction")
    if not adj.active:
        raise Conflict("invalid_transition", "correction is not active")
    if adj.decided_by == actor.ref:
        raise Forbidden("the person who made a correction cannot withdraw it alone")
    adj.active = False
    tx = session.get(m.Transaction, adj.transaction_id)
    if tx is not None:
        _reevaluate(session, actor.tenant_id, tx)
    audit(session, actor, "correction.revoked", "adjudication", adj.id, reason=reason)
    return {"adjudication_id": adj.id, "active": False}
