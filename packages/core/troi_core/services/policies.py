"""Policy and rate-card lifecycle: draft -> validated -> pending_approval -> approved -> scheduled/active -> superseded.

* Validation runs the JSON schema, the unsafe-content scan, compilation against the current live layers (with the
  candidate replacing any release of the same id) and every shipped fixture for the affected pack.
* Monetary changes (effects, rate cards, currency, rounding, labour roles, cost settings) need an independent approver:
  the author can never approve their own monetary change, enforced here and not only in the UI.
* Activation applies prospectively. Backfilling earlier transactions is an explicit, separately approved choice and
  re-evaluates through the ledger, so earlier statements stay reproducible.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from troi_policies.compiler import (
    PolicyError,
    Scope,
    compile_layers,
    diff_documents,
    digest_of,
    is_monetary_change,
    select_layers,
    validate_layer,
    validate_rate_card,
    windows_overlap,
)
from troi_policies.packs import PACK_DIRS, PACK_ROOT, PackRegistry, load_json, pack_fixtures, run_fixture

from .. import jobs
from ..db import models as m
from ..ids import clock, new_id
from .common import Actor, Conflict, Forbidden, NotFound, ServiceError, audit
from .registry import LIVE_STATUSES, rate_cards, release_doc

EDITABLE = ("draft", "validated", "rejected")
META_KEYS = {"id", "version", "kind", "valid_from", "valid_to"}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _content(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in META_KEYS}


def release_view(r: m.PolicyRelease, *, with_content: bool = False) -> dict[str, Any]:
    out = {"id": r.id, "policy_id": r.policy_id, "version": r.version, "kind": r.kind, "scope": r.scope,
           "status": r.status, "digest": r.digest, "valid_from": r.valid_from, "valid_to": r.valid_to,
           "author_id": r.author_id, "change_reason": r.change_reason, "monetary": r.monetary,
           "approved_by": r.approved_by, "approved_at": r.approved_at, "fixtures_result": r.fixtures_result,
           "impact": r.impact, "based_on": r.based_on, "rollback_of": r.rollback_of, "lock_version": r.lock_version,
           "created_at": r.created_at}
    if with_content:
        out["document"] = release_doc(r)
    return out


def _live_docs(session: Session, exclude_policy: str | None = None) -> list[dict[str, Any]]:
    rows = session.scalars(select(m.PolicyRelease).where(m.PolicyRelease.status.in_(LIVE_STATUSES)))
    return [release_doc(r) for r in rows if r.policy_id != exclude_policy]


def _rate_docs(session: Session) -> list[dict[str, Any]]:
    out = []
    for r in session.scalars(select(m.RateCardRow).where(m.RateCardRow.status.in_(("active", "superseded")))):
        out.append({"id": r.card_id, "version": r.version, "kind": r.kind, "currency": r.currency,
                    "effective_from": r.effective_from.isoformat(), "effective_to": _iso(r.effective_to),
                    "scope": r.scope, "items": r.items})
    return out


def _pack_for(doc: dict[str, Any]) -> str | None:
    """The shipped pack whose task policy covers the same task type (its fixtures guard the change)."""
    task = (doc.get("scope") or {}).get("task_type")
    if not task:
        return None
    for pack in PACK_DIRS:
        for path in sorted((PACK_ROOT / pack).glob("policy*.json")):
            if (load_json(path).get("scope") or {}).get("task_type") == task:
                return pack
    return None


def validate_document(session: Session, tenant: m.Tenant, doc: dict[str, Any]) -> dict[str, Any]:
    """Full validation report for a candidate layer; never raises for user errors."""
    diagnostics = [d.as_dict() for d in validate_layer(doc)]
    compiled: dict[str, Any] | None = None
    warnings: list[str] = []
    fixtures: list[dict[str, Any]] = []
    if not diagnostics:
        layers = _live_docs(session, exclude_policy=doc.get("id")) + [doc]
        cards = rate_cards(session)
        roles = {k.split(":", 1)[1] for c in cards for k in c.items if k.startswith("role:")}
        task_type = (doc.get("scope") or {}).get("task_type")
        targets: list[Scope] = []
        if task_type:
            targets.append(Scope(task_type=task_type, channel=None, industry=tenant.industry, tenant=tenant.id))
            for ch in ("voice", "chat", "email", "human"):
                targets.append(Scope(task_type=task_type, channel=ch, industry=tenant.industry, tenant=tenant.id))
        else:  # base/channel/industry/tenant layers: compile every task policy they might touch
            tasks = {(d.get("scope") or {}).get("task_type") for d in layers if d["kind"] == "task"}
            targets = [Scope(task_type=t, industry=tenant.industry, tenant=tenant.id) for t in sorted(x for x in tasks if x)]
        at = datetime.fromisoformat(doc["valid_from"].replace("Z", "+00:00")) if doc.get("valid_from") else clock.now()
        seen: set[str] = set()
        for scope in targets:
            try:
                chosen = select_layers(layers, scope, at)
            except PolicyError as exc:
                if "no task policy" in str(exc):
                    continue
                diagnostics.extend({"path": "(compile)", "message": e, "severity": "error"} for e in exc.errors)
                continue
            if doc["id"] not in {c["id"] for c in chosen}:
                continue
            try:
                result = compile_layers(chosen, rate_card_ids={c.id for c in cards}, labour_roles=roles)
            except PolicyError as exc:
                diagnostics.extend({"path": f"(compile {scope.task_type}/{scope.channel or '*'})", "message": e,
                                    "severity": "error"} for e in exc.errors)
                continue
            if result.digest not in seen:
                seen.add(result.digest)
                compiled = compiled or result.content
                warnings.extend(result.warnings)
        if not diagnostics:
            pack = _pack_for(doc)
            if pack:
                registry = PackRegistry(layers=layers, rate_cards=_rate_docs(session))
                for fixture in pack_fixtures(pack):
                    outcome = run_fixture(fixture, registry, pack=pack, industry=tenant.industry)
                    fixtures.append({"pack": pack, "name": outcome.name, "passed": outcome.passed,
                                     "failures": outcome.failures})
    current = session.scalar(select(m.PolicyRelease).where(m.PolicyRelease.policy_id == doc.get("id"),
                                                           m.PolicyRelease.status == "active")
                             .order_by(m.PolicyRelease.recorded_at.desc()).limit(1))
    changes = diff_documents(release_doc(current), doc) if current else [{"path": "(new)", "change": "added"}]
    changes = [c for c in changes if c["path"] not in {"valid_from", "valid_to"}]
    return {"valid": not diagnostics and all(f["passed"] for f in fixtures), "diagnostics": diagnostics,
            "warnings": sorted(set(warnings)), "fixtures": fixtures, "changes": changes,
            "monetary": current is None or is_monetary_change(changes), "compiled": compiled,
            "current_release": current.id if current else None}


def create_draft(session: Session, actor: Actor, tenant: m.Tenant, doc: dict[str, Any], reason: str,
                 based_on: str | None = None, rollback_of: str | None = None) -> m.PolicyRelease:
    actor.require("policy.author")
    for key in ("id", "version", "kind"):
        if not doc.get(key):
            raise ServiceError("invalid_policy", f"document needs {key}")
    if session.scalar(select(m.PolicyRelease.id).where(m.PolicyRelease.policy_id == doc["id"],
                                                       m.PolicyRelease.version == str(doc["version"]))):
        raise Conflict("version_exists", f"{doc['id']}@{doc['version']} already exists; bump the version")
    now = clock.now()

    def ts(key: str) -> datetime | None:
        return datetime.fromisoformat(doc[key].replace("Z", "+00:00")) if doc.get(key) else None

    rel = m.PolicyRelease(
        id=new_id("rel"), tenant_id=tenant.id, policy_id=doc["id"], version=str(doc["version"]), kind=doc["kind"],
        scope=doc.get("scope") or {}, content=_content(doc), digest=digest_of(doc), status="draft",
        valid_from=ts("valid_from"), valid_to=ts("valid_to"), author_id=actor.ref, change_reason=reason,
        monetary=False, based_on=based_on, rollback_of=rollback_of, created_at=now, recorded_at=now,
    )
    session.add(rel)
    audit(session, actor, "policy.drafted", "policy_release", rel.id, policy=doc["id"], version=str(doc["version"]))
    return rel


def _get(session: Session, release_id: str) -> m.PolicyRelease:
    rel = session.get(m.PolicyRelease, release_id)
    if rel is None:
        raise NotFound("policy release")
    return rel


def _check_lock(rel: m.PolicyRelease, lock_version: int | None) -> None:
    if lock_version is not None and lock_version != rel.lock_version:
        raise Conflict("stale_version", "the release changed since you loaded it; reload and retry",
                       detail={"current_lock_version": rel.lock_version})
    rel.lock_version += 1


def update_draft(session: Session, actor: Actor, release_id: str, doc: dict[str, Any], reason: str | None,
                 lock_version: int | None) -> m.PolicyRelease:
    actor.require("policy.author")
    rel = _get(session, release_id)
    if rel.status not in EDITABLE:
        raise Conflict("not_editable", f"a {rel.status} release cannot be edited; create a new version")
    if doc.get("id") != rel.policy_id or str(doc.get("version")) != rel.version:
        raise ServiceError("invalid_policy", "id and version cannot change on an existing draft")
    _check_lock(rel, lock_version)
    rel.content, rel.scope, rel.digest, rel.kind = _content(doc), doc.get("scope") or {}, digest_of(doc), doc["kind"]
    for key in ("valid_from", "valid_to"):
        setattr(rel, key, datetime.fromisoformat(doc[key].replace("Z", "+00:00")) if doc.get(key) else None)
    rel.status, rel.fixtures_result = "draft", None
    if reason:
        rel.change_reason = reason
    audit(session, actor, "policy.edited", "policy_release", rel.id)
    return rel


def submit(session: Session, actor: Actor, tenant: m.Tenant, release_id: str, lock_version: int | None = None
           ) -> dict[str, Any]:
    actor.require("policy.author")
    rel = _get(session, release_id)
    if rel.status not in EDITABLE:
        raise Conflict("invalid_transition", f"cannot submit a {rel.status} release")
    report = validate_document(session, tenant, release_doc(rel))
    _check_lock(rel, lock_version)
    rel.fixtures_result = {"valid": report["valid"], "fixtures": report["fixtures"], "diagnostics": report["diagnostics"],
                           "warnings": report["warnings"]}
    rel.monetary = bool(report["monetary"])
    rel.impact = {"changes": report["changes"][:200]}
    if not report["valid"]:
        rel.status = "draft"
        audit(session, actor, "policy.validation_failed", "policy_release", rel.id)
        return {"release": release_view(rel), "report": report}
    rel.status = "pending_approval"
    audit(session, actor, "policy.submitted", "policy_release", rel.id, monetary=rel.monetary)
    return {"release": release_view(rel), "report": report}


def approve(session: Session, actor: Actor, release_id: str, comment: str, lock_version: int | None = None
            ) -> m.PolicyRelease:
    rel = _get(session, release_id)
    if rel.status != "pending_approval":
        raise Conflict("invalid_transition", f"cannot approve a {rel.status} release")
    if rel.monetary:
        actor.require("policy.approve")
    else:
        if "policy.approve" not in actor.permissions and "policy.author" not in actor.permissions:
            raise Forbidden("missing permission policy.approve")
    if rel.author_id == actor.ref:
        raise Forbidden("authors cannot approve their own policy changes; another approver must review it")
    _check_lock(rel, lock_version)
    rel.status, rel.approved_by, rel.approved_at = "approved", actor.ref, clock.now()
    audit(session, actor, "policy.approved", "policy_release", rel.id, comment=comment, monetary=rel.monetary)
    return rel


def reject(session: Session, actor: Actor, release_id: str, comment: str) -> m.PolicyRelease:
    rel = _get(session, release_id)
    if rel.status != "pending_approval":
        raise Conflict("invalid_transition", f"cannot reject a {rel.status} release")
    if "policy.approve" not in actor.permissions:
        raise Forbidden("missing permission policy.approve")
    rel.status = "rejected"
    rel.lock_version += 1
    audit(session, actor, "policy.rejected", "policy_release", rel.id, comment=comment)
    return rel


def activate(session: Session, actor: Actor, release_id: str, *, valid_from: datetime | None = None,
             backfill: bool = False) -> dict[str, Any]:
    """Make an approved release live from ``valid_from`` (default now). Earlier windows require ``backfill``."""
    rel = _get(session, release_id)
    if rel.status != "approved":
        raise Conflict("invalid_transition", f"only approved releases can be activated (this one is {rel.status})")
    if "policy.approve" not in actor.permissions and not (not rel.monetary and "policy.author" in actor.permissions):
        raise Forbidden("missing permission policy.approve")
    now = clock.now()
    start = valid_from or rel.valid_from or now
    if start.tzinfo is None:
        raise ServiceError("missing_timezone", "valid_from needs a timezone")
    if start < now and not backfill:
        raise ServiceError("backfill_required", "a start time in the past changes history; set backfill=true and "
                                                "an approver will re-evaluate affected transactions")
    if backfill and rel.author_id == actor.ref:
        raise Forbidden("authors cannot approve a backfill of their own change")
    others = list(session.scalars(select(m.PolicyRelease).where(m.PolicyRelease.policy_id == rel.policy_id,
                                                                m.PolicyRelease.id != rel.id,
                                                                m.PolicyRelease.status.in_(LIVE_STATUSES))))
    for other in others:
        if other.valid_from is not None and other.valid_from >= start:
            if windows_overlap(_iso(start), _iso(rel.valid_to), _iso(other.valid_from), _iso(other.valid_to)):
                raise Conflict("overlapping_window", f"{other.policy_id}@{other.version} is scheduled from "
                                                     f"{other.valid_from.isoformat()}; adjust the window")
            continue
        if other.valid_to is None or other.valid_to > start:
            other.valid_to = start
            other.status = "superseded" if start <= now else other.status
            other.lock_version += 1
    rel.valid_from = start
    rel.status = "active" if start <= now else "scheduled"
    rel.recorded_at = now
    rel.lock_version += 1
    affected = 0
    if backfill:
        task_type = (rel.scope or {}).get("task_type")
        q = select(m.Transaction).where(m.Transaction.started_at >= start)
        if rel.valid_to:
            q = q.where(m.Transaction.started_at < rel.valid_to)
        if task_type:
            q = q.where(m.Transaction.task_type == task_type)
        channel = (rel.scope or {}).get("channel")
        if channel:
            q = q.where(m.Transaction.channel == channel)
        journeys: set[str] = set()
        for tx in session.scalars(q):
            tx.pinned_digest, tx.pinned_release = None, None
            journeys.add(tx.journey_id)
            affected += 1
        for jid in journeys:
            j = session.get(m.Journey, jid)
            if j is not None:
                j.evidence_revision += 1
                jobs.enqueue(session, actor.tenant_id, "evaluate_journey", {"journey_id": jid,
                                                                             "revision": j.evidence_revision},
                             dedupe_key=f"eval:{jid}")
    audit(session, actor, "policy.activated", "policy_release", rel.id, valid_from=start.isoformat(),
          backfill=backfill, transactions_reprocessed=affected)
    return {"release": release_view(rel), "backfilled_transactions": affected}


def promote_scheduled(session: Session) -> int:
    """Move scheduled releases whose start has passed to active (worker sweep)."""
    now = clock.now()
    n = 0
    for rel in session.scalars(select(m.PolicyRelease).where(m.PolicyRelease.status == "scheduled",
                                                             m.PolicyRelease.valid_from <= now)):
        rel.status = "active"
        for other in session.scalars(select(m.PolicyRelease).where(
                m.PolicyRelease.policy_id == rel.policy_id, m.PolicyRelease.status == "active",
                m.PolicyRelease.id != rel.id, or_(m.PolicyRelease.valid_to.is_(None), m.PolicyRelease.valid_to <= now))):
            if other.valid_to is not None and other.valid_to <= now:
                other.status = "superseded"
        n += 1
    return n


def rollback(session: Session, actor: Actor, tenant: m.Tenant, release_id: str, new_version: str, reason: str
             ) -> m.PolicyRelease:
    """Roll back by drafting a new version with an earlier release's content (history is never rewritten)."""
    old = _get(session, release_id)
    doc = release_doc(old)
    doc["version"] = new_version
    doc.pop("valid_from", None)
    doc.pop("valid_to", None)
    return create_draft(session, actor, tenant, doc, reason or f"rollback to {old.policy_id}@{old.version}",
                        based_on=old.id, rollback_of=old.id)


# ---------------------------------------------------------------------------------------------------- rate cards
def rate_view(r: m.RateCardRow, can_view: bool) -> dict[str, Any]:
    hidden = r.kind == "labour" and not can_view
    return {"id": r.id, "card_id": r.card_id, "version": r.version, "kind": r.kind, "currency": r.currency,
            "effective_from": r.effective_from, "effective_to": r.effective_to, "scope": r.scope,
            "items": {k: ({"unit": v.get("unit"), "model": v.get("model"), "price": "masked"} if hidden else v)
                      for k, v in r.items.items()},
            "description": r.description, "status": r.status, "digest": r.digest, "author_id": r.author_id,
            "approved_by": r.approved_by, "recorded_at": r.recorded_at, "masked": hidden}


def draft_rate_card(session: Session, actor: Actor, doc: dict[str, Any]) -> m.RateCardRow:
    if "rates.draft" not in actor.permissions and "rates.manage" not in actor.permissions:
        raise Forbidden("missing permission rates.draft")
    errors = validate_rate_card(doc)
    if errors:
        raise ServiceError("invalid_rate_card", "rate card failed validation", detail=errors)
    if session.scalar(select(m.RateCardRow.id).where(m.RateCardRow.card_id == doc["id"],
                                                     m.RateCardRow.version == str(doc["version"]))):
        raise Conflict("version_exists", f"{doc['id']}@{doc['version']} exists")
    row = m.RateCardRow(
        id=new_id("rc"), tenant_id=actor.tenant_id, card_id=doc["id"], version=str(doc["version"]),
        kind=doc.get("kind", "usage"), currency=doc["currency"],
        effective_from=datetime.fromisoformat(doc["effective_from"].replace("Z", "+00:00")),
        effective_to=datetime.fromisoformat(doc["effective_to"].replace("Z", "+00:00")) if doc.get("effective_to") else None,
        scope=doc.get("scope", "tenant"), items=doc["items"], description=doc.get("description"),
        masked=doc.get("kind") == "labour", digest=digest_of(doc), status="pending_approval", author_id=actor.ref,
        recorded_at=clock.now())
    session.add(row)
    audit(session, actor, "rate_card.drafted", "rate_card", row.id, card=doc["id"], version=str(doc["version"]))
    return row


def approve_rate_card(session: Session, actor: Actor, row_id: str) -> m.RateCardRow:
    actor.require("rates.manage")
    row = session.get(m.RateCardRow, row_id)
    if row is None:
        raise NotFound("rate card")
    if row.status != "pending_approval":
        raise Conflict("invalid_transition", f"cannot approve a {row.status} rate card")
    if row.author_id == actor.ref:
        raise Forbidden("authors cannot approve their own rate changes")
    for other in session.scalars(select(m.RateCardRow).where(m.RateCardRow.card_id == row.card_id,
                                                             m.RateCardRow.status == "active")):
        if other.effective_from < row.effective_from and (other.effective_to is None or other.effective_to > row.effective_from):
            other.effective_to = row.effective_from
            other.status = "superseded"
        elif windows_overlap(_iso(other.effective_from), _iso(other.effective_to), _iso(row.effective_from),
                             _iso(row.effective_to)):
            raise Conflict("overlapping_window", f"{other.card_id}@{other.version} overlaps this window")
    row.status, row.approved_by = "active", actor.ref
    audit(session, actor, "rate_card.approved", "rate_card", row.id)
    return row
