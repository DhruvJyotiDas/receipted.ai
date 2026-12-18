"""Semantic review stage of the outcome cascade (advisory only).

Runs on a transaction that has an open review the rules could not settle (unmatched, conflict, exposure, dispute).
Each run stores a new ``ModelRun`` row (inputs digest, raw output, validity, raw score, calibrated confidence, cost),
so a rerun never overwrites an earlier result and every suggestion can be replayed. The validated suggestion is
attached to the open reviews; it never changes the decision, the label or the ledger. Random-audit reviews receive
no suggestion so the audit sample stays blind.

Method selection: the LLM judge only when the operator configured a provider **and** the workspace opted in; else
the built-in local prototype classifier (offline, deterministic, no training data).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from troi_domain.outcomes import DEFAULT_LABELS
from troi_domain.semantic import (
    Budget,
    CentroidClassifier,
    LLMJudge,
    LocalSemanticJudge,
    ModelArtifact,
    build_request,
    run_review,
    train_centroids,
    triage,
)

from ..config import Settings, get_settings
from ..db import models as m
from ..ids import clock, new_id
from .common import Actor, audit
from .evaluation import domain_events
from .registry import PolicyResolver

ADVISED_KINDS = ("unmatched", "conflict", "exposure", "dispute")

# Built-in label descriptions: a documented, versioned seed (not customer data) so the local method works with no
# training data. Lineage records this source; a workspace may replace it with a reviewed, validated artifact.
PROTOTYPES: dict[str, list[str]] = {
    "success": ["your refund has been processed", "the change is done", "booking confirmed",
                "issue resolved thank you", "रिफंड हो गया है", "aapka kaam ho gaya", "completed as requested"],
    "wrong": ["that is not what i asked", "you refunded the wrong amount", "this is incorrect",
              "you said it was done but it was not", "galat amount", "गलत जानकारी", "wrong order cancelled"],
    "looped": ["please provide your order number again", "can you repeat that", "i already told you",
               "same question again", "phir se batao", "दोबारा बताइए", "asking the same thing again"],
    "errored": ["something went wrong", "system error please try later", "payment failed", "service unavailable",
                "technical issue", "error aa gaya", "त्रुटि हुई"],
    "no_answer": ["hello are you there", "no one replied", "still waiting for a response", "koi jawab nahi",
                  "कोई जवाब नहीं", "waiting for an answer"],
}
PROTOTYPE_VERSION = "prototype-1"


def prototype_artifact() -> ModelArtifact:
    examples = [(text, label) for label, texts in PROTOTYPES.items() for text in texts]
    return train_centroids(examples, version=PROTOTYPE_VERSION,
                           data_source="built-in label descriptions (troi_core.services.semantic.PROTOTYPES)")


_PROTOTYPE: ModelArtifact | None = None


def local_method() -> LocalSemanticJudge:
    global _PROTOTYPE
    if _PROTOTYPE is None:
        _PROTOTYPE = prototype_artifact()
    return LocalSemanticJudge(CentroidClassifier(_PROTOTYPE))


def _month_spend(session: Session, now: datetime) -> Decimal:
    return Decimal(session.scalar(select(func.coalesce(func.sum(m.ModelRun.cost), 0)).where(
        func.to_char(m.ModelRun.created_at, "YYYY-MM") == now.strftime("%Y-%m"))) or 0)


def choose_method(tenant: m.Tenant, settings: Settings, adapter_factory: Any = None) -> tuple[Any, Decimal]:
    """Return ``(method, per-call cost estimate)``."""
    opted_in = bool(((tenant.settings or {}).get("entitlements") or {}).get("llm_judge"))
    if opted_in and settings.llm_provider not in ("", "none"):
        from ..judge_providers import configured_adapter
        adapter = (adapter_factory or configured_adapter)(settings.llm_provider, settings.llm_model, settings.llm_api_key)
        if adapter is not None:
            return LLMJudge(adapter), Decimal("0.05")
    return local_method(), Decimal(0)


def review_transaction(session: Session, tenant_id: str, transaction_id: str, *, settings: Settings | None = None,
                       method: Any = None, now: datetime | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    now = now or clock.now()
    tx = session.get(m.Transaction, transaction_id)
    tenant = session.get(m.Tenant, tenant_id)
    if tx is None or tenant is None:
        return {"status": "missing"}
    reviews = list(session.scalars(select(m.Review).where(m.Review.transaction_id == tx.id,
                                                         m.Review.kind.in_(ADVISED_KINDS),
                                                         m.Review.status.notin_(("resolved", "dismissed")))))
    if not reviews:
        return {"status": "no_open_review"}
    decision = session.scalar(select(m.Decision).where(m.Decision.transaction_id == tx.id)
                              .order_by(m.Decision.revision.desc()).limit(1))
    journey = session.get(m.Journey, tx.journey_id)
    events = [e for e in domain_events(session, journey) if e.transaction == tx.external_ref] if journey else []
    turns = [(e.id, str(e.actor_type or "unknown"), str(e.get("data.text") or ""))
             for e in events if e.type == "conversation.turn"]
    policy = PolicyResolver(session, tenant).pinned(tx.pinned_digest) if tx.pinned_digest else None
    labels = (policy or {}).get("taxonomy", {}).get("labels") or list(DEFAULT_LABELS)
    request = build_request(tx.external_ref, tx.task_type, labels, [t for t in turns if t[2]],
                            (decision.detail or {}).get("facts", {}) if decision else {},
                            rules_label=decision.label if decision else None,
                            rules_reason=decision.reason if decision else None)

    estimate = Decimal(0)
    if method is None:
        method, estimate = choose_method(tenant, settings)
    limit = (tenant.settings or {}).get("model_budget_month")
    budget = Budget(Decimal(str(limit)) if limit not in (None, "") and estimate else None, _month_spend(session, now))
    outcome = run_review(request, method, budget=budget, estimate=estimate)
    if not request.turns and outcome.status == "ok":  # nothing to read: never suggest from an empty transcript
        outcome.status, outcome.judgement, outcome.error = "abstained", None, "no transcript text available"
    exposure = max((r.exposure for r in reviews if r.exposure is not None), default=None)
    review_cfg = (policy or {}).get("review", {})
    outcome.escalation = triage(outcome, exposure=exposure,
                                exposure_threshold=Decimal(str(review_cfg.get("exposure_threshold", "1000000"))))

    run = m.ModelRun(id=new_id("mrun"), tenant_id=tenant_id, transaction_id=tx.id, method=outcome.method[:40],
                     model=outcome.model[:120], prompt_version=getattr(method, "prompt_version", None),
                     input_digest=outcome.input_digest, output=outcome.output() | {"error": outcome.error},
                     valid=outcome.status in ("ok", "abstained"), error=outcome.error,
                     raw_score=outcome.judgement.raw_score if outcome.judgement else None,
                     calibrated=outcome.calibrated, cost=outcome.cost, created_at=now)
    session.add(run)
    summary = {"model_run": run.id, "method": run.method, "model": run.model, "status": outcome.status,
               "suggested_label": outcome.judgement.label if outcome.judgement else None,
               "reason_codes": list(outcome.judgement.reason_codes) if outcome.judgement else [],
               "evidence_ids": list(outcome.judgement.evidence_ids) if outcome.judgement else [],
               "raw_score": str(outcome.judgement.raw_score) if outcome.judgement else None,
               "calibrated": None if outcome.calibrated is None else str(outcome.calibrated),
               "escalation": outcome.escalation, "advisory": True, "at": now.isoformat()}
    for r in reviews:
        r.detail = {**(r.detail or {}), "semantic": summary}
    audit(session, Actor(tenant_id), "semantic.reviewed", "transaction", tx.id,
          model_run=run.id, status=outcome.status, method=run.method)
    return {"status": outcome.status, "model_run": run.id, "reviews": len(reviews)}
