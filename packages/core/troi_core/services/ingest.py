"""Event ingestion: validate, canonicalize, persist idempotently, link, and enqueue evaluation atomically.

Receipt statuses per item: ``accepted``, ``duplicate`` (identical redelivery; returns the prior receipt),
``conflict`` (same identity, different normalized content; nothing stored), ``rejected`` (validation error with code
and field). Accepted events are persisted together with their outbox job in the caller's transaction; the API only
acknowledges after commit, so a failed write never receives a success receipt.

Linking order: explicit journey correlation -> transaction's journey -> verified business-object index. Several
candidate journeys quarantine the event for review; no candidate keeps it ``unlinked`` until a later event creates
the object link (out-of-order delivery), at which point it is linked and the journey re-evaluated.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from troi_domain.envelope import EnvelopeError, SourcePolicy, canonical, digest

from .. import jobs
from ..db.models import BusinessObject, Event, Journey, Review, Source, Transaction, UsageMeter
from ..ids import clock, new_id
from .common import Actor, ServiceError

INDEXED_RELATIONS = {"creates", "acts_on", "asserts", "subject"}


@dataclass
class Receipt:
    index: int
    status: str
    receipt_id: str | None = None
    event_id: str | None = None
    source: str | None = None
    source_event_id: str | None = None
    journey: str | None = None
    transaction: str | None = None
    link_status: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in (None, [])} | {"index": self.index,
                                                                                  "status": self.status}


def source_policies(session: Session) -> dict[str, tuple[Source, SourcePolicy]]:
    out = {}
    for s in session.scalars(select(Source)):
        allowed = frozenset(s.allowed_types) if s.allowed_types else None
        out[s.name] = (s, SourcePolicy(s.name, s.max_trust, allowed, s.aliases or None))
    return out


def _journey(session: Session, tenant_id: str, ref: str, at: datetime, channel: str | None) -> Journey:
    found = session.scalar(select(Journey).where(Journey.external_ref == ref))
    if found:
        return found
    stmt = insert(Journey).values(
        id=new_id("jrn"), tenant_id=tenant_id, external_ref=ref, status="open", opened_at=at, origin_channel=channel,
        evidence_revision=0, evaluated_revision=0,
    ).on_conflict_do_nothing(index_elements=["tenant_id", "external_ref"])
    session.execute(stmt)
    return session.scalar(select(Journey).where(Journey.external_ref == ref))  # type: ignore[return-value]


def _transaction(session: Session, tenant_id: str, ref: str, journey: Journey, c: Mapping[str, Any]) -> Transaction:
    found = session.scalar(select(Transaction).where(Transaction.external_ref == ref))
    if found:
        return found
    now = clock.now()
    at = datetime.fromisoformat(c["occurred_at"])
    stmt = insert(Transaction).values(
        id=new_id("txn"), tenant_id=tenant_id, external_ref=ref, journey_id=journey.id,
        task_type=str((c.get("data") or {}).get("task_type") or "unknown"), channel=c.get("channel"), team=c.get("team"),
        started_at=at, actor_types=[c["actor_type"]] if c.get("actor_type") else [], state="open",
        created_at=now, updated_at=now,
    ).on_conflict_do_nothing(index_elements=["tenant_id", "external_ref"])
    session.execute(stmt)
    tx = session.scalar(select(Transaction).where(Transaction.external_ref == ref))
    assert tx is not None
    session.execute(insert(UsageMeter).values(
        id=new_id("use"), tenant_id=tenant_id, transaction_ref=ref, period=at.strftime("%Y-%m"),
        channel=c.get("channel"), created_at=now,
    ).on_conflict_do_nothing(index_elements=["tenant_id", "transaction_ref"]))
    return tx


def _candidate_journeys(session: Session, objects: Iterable[Mapping[str, str]]) -> set[str]:
    keys = [(o["type"], o["id"]) for o in objects]
    if not keys:
        return set()
    found = set()
    for obj_type, obj_id in keys:
        row = session.scalar(select(BusinessObject.journey_id).where(
            BusinessObject.type == obj_type, BusinessObject.external_id == obj_id))
        if row:
            found.add(row)
    return found


def _index_objects(session: Session, tenant_id: str, journey_id: str, event_id: str,
                   objects: Iterable[Mapping[str, str]], basis: str) -> list[tuple[str, str]]:
    added = []
    for o in objects:
        if o.get("relation") not in INDEXED_RELATIONS:
            continue
        res = session.execute(insert(BusinessObject).values(
            id=new_id("obj"), tenant_id=tenant_id, type=o["type"], external_id=o["id"], journey_id=journey_id,
            basis=basis, first_event_id=event_id, created_at=clock.now(),
        ).on_conflict_do_nothing(index_elements=["tenant_id", "type", "external_id"]))
        if res.rowcount:
            added.append((o["type"], o["id"]))
    return added


def _relink_unlinked(session: Session, tenant_id: str, journey: Journey, added: list[tuple[str, str]]) -> int:
    """Link previously unlinked events (delivered out of order) that reference newly indexed objects."""
    linked = 0
    for obj_type, obj_id in added:
        rows = session.scalars(select(Event).where(
            Event.status == "unlinked", Event.objects.contains([{"type": obj_type, "id": obj_id}])))
        for ev in rows:
            ev.journey_id = journey.id
            ev.status = "accepted"
            ev.status_reason = f"linked later via {obj_type}/{obj_id}"
            linked += 1
    return linked


def ingest(session: Session, actor: Actor, items: list[Mapping[str, Any]], *, import_job_id: str | None = None,
           policies: dict[str, tuple[Source, SourcePolicy]] | None = None) -> list[Receipt]:
    if not isinstance(items, list):
        raise ServiceError("invalid_batch", "events must be a list")
    policies = policies if policies is not None else source_policies(session)
    receipts: list[Receipt] = []
    touched: dict[str, Journey] = {}
    now = clock.now()
    for index, raw in enumerate(items):
        receipt = Receipt(index=index, status="rejected")
        receipts.append(receipt)
        if not isinstance(raw, Mapping):
            receipt.errors.append({"code": "invalid_envelope", "message": "item must be an object"})
            continue
        receipt.source, receipt.source_event_id = raw.get("source"), raw.get("id")
        if actor.source_name and raw.get("source") != actor.source_name:
            receipt.errors.append({"code": "source_not_permitted", "field": "source",
                                   "message": "this credential may only submit events for its bound source"})
            continue
        registered = policies.get(str(raw.get("source")))
        if registered is None:
            receipt.errors.append({"code": "unknown_source", "field": "source", "message": "source is not registered"})
            continue
        source_row, source_policy = registered
        if source_row.status != "active":
            receipt.errors.append({"code": "source_inactive", "field": "source", "message": f"source is {source_row.status}"})
            continue
        try:
            c = canonical(raw, source_policy)
        except EnvelopeError as exc:
            receipt.errors.append({"code": exc.code, "field": exc.field, "message": str(exc)})
            continue
        d = digest(c)
        existing = session.scalar(select(Event).where(Event.source_name == c["source"],
                                                      Event.source_event_id == c["source_event_id"]))
        if existing is not None:
            if existing.digest == d:
                receipt.status, receipt.receipt_id, receipt.event_id = "duplicate", existing.receipt_id, existing.id
            else:
                receipt.status = "conflict"
                receipt.errors.append({"code": "identity_conflict",
                                       "message": "an event with this source and id was already accepted with different content",
                                       "prior_receipt": existing.receipt_id})
            continue

        occurred = datetime.fromisoformat(c["occurred_at"])
        journey: Journey | None = None
        link_basis = "explicit"
        tx: Transaction | None = None
        if c["journey_ref"]:
            journey = _journey(session, actor.tenant_id, c["journey_ref"], occurred, c.get("channel"))
        if c["transaction_ref"]:
            existing_tx = session.scalar(select(Transaction).where(Transaction.external_ref == c["transaction_ref"]))
            if existing_tx is not None:
                if journey is not None and existing_tx.journey_id != journey.id:
                    receipt.status = "rejected"
                    receipt.errors.append({"code": "ambiguous_link", "field": "correlation.journey",
                                           "message": "transaction already belongs to a different journey"})
                    continue
                journey = journey or session.get(Journey, existing_tx.journey_id)
                tx = existing_tx
        status, status_reason = "accepted", None
        if journey is None:
            candidates = _candidate_journeys(session, c["objects"])
            if len(candidates) == 1:
                journey = session.get(Journey, next(iter(candidates)))
                link_basis = "verified"
            elif len(candidates) > 1:
                status, status_reason = "quarantined", f"ambiguous: objects link to {len(candidates)} journeys"
            elif c["transaction_ref"]:
                journey = _journey(session, actor.tenant_id, f"auto:{c['transaction_ref']}", occurred, c.get("channel"))
            else:
                status, status_reason = "unlinked", "no journey correlation and no verified object link yet"
        if journey is not None and c["transaction_ref"] and tx is None:
            tx = _transaction(session, actor.tenant_id, c["transaction_ref"], journey, c)

        event_id = new_id("evt")
        receipt_id = new_id("rcp")
        session.add(Event(
            id=event_id, tenant_id=actor.tenant_id, source_name=c["source"], source_event_id=c["source_event_id"],
            type=c["type"], schema_version=c["schema_version"], occurred_at=occurred, received_at=now,
            sequence=c["sequence"], subject=c["subject"], journey_ref=c["journey_ref"],
            transaction_ref=c["transaction_ref"], journey_id=journey.id if journey else None,
            transaction_id=tx.id if tx else None, attempt_ref=c["attempt_ref"], trace_ref=c["trace_ref"],
            actor_type=c["actor_type"], actor_ref=c["actor_ref"], actor_role=c["actor_role"], channel=c["channel"],
            team=c["team"], trust=c["trust"], final=c["final"], digest=d, idempotency_key=c["idempotency_key"],
            objects=c["objects"], data=c["data"], evidence_uri=c["evidence_uri"], status=status,
            status_reason=status_reason, import_job_id=import_job_id, receipt_id=receipt_id,
        ))
        session.flush()
        if source_row.last_event_at is None or occurred > source_row.last_event_at:
            source_row.last_event_at = occurred
        if status == "quarantined":
            session.add(Review(id=new_id("rev"), tenant_id=actor.tenant_id, kind="link", status="open",
                               reason=status_reason or "ambiguous link", detail={"event_id": event_id},
                               created_at=now, created_by=actor.ref))
        if journey is not None:
            added = _index_objects(session, actor.tenant_id, journey.id, event_id, c["objects"], link_basis)
            _relink_unlinked(session, actor.tenant_id, journey, added)
            touched[journey.id] = journey
        receipt.status = "accepted"
        receipt.receipt_id, receipt.event_id = receipt_id, event_id
        receipt.journey = journey.external_ref if journey else None
        receipt.transaction = c["transaction_ref"]
        receipt.link_status = status if status != "accepted" else link_basis
    for journey in touched.values():
        journey.evidence_revision += 1
        jobs.enqueue(session, actor.tenant_id, "evaluate_journey",
                     {"journey_id": journey.id, "revision": journey.evidence_revision},
                     dedupe_key=f"eval:{journey.id}")
    return receipts
