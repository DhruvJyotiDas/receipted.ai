"""Published statements (snapshots), reproduction, and the corrections bridge."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_domain.evaluate import VIEWS
from troi_domain.money import fmt

from ..db import models as m
from ..ids import clock, new_id
from .common import Actor, NotFound, audit
from .metrics import build_rows, metrics, parse_filters

BUILD = "troi-0.1.0"


def _digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _totals(session: Session, filters: dict[str, Any], cutoff: datetime | None, tz: str) -> dict[str, Any]:
    return {v: metrics(session, view=v, filters=filters, cutoff=cutoff, tz=tz)["totals"] for v in VIEWS}


def manifest(session: Session, filters: dict[str, Any], cutoff: datetime, tz: str) -> dict[str, Any]:
    rows = build_rows(session, view="scenario", filters=filters, cutoff=cutoff, tz=tz)
    refs = sorted(r.transaction for r in rows)
    txs = {t.external_ref: t for t in session.scalars(select(m.Transaction).where(m.Transaction.external_ref.in_(refs)))}
    journeys = sorted({t.journey_id for t in txs.values()})
    events = session.execute(select(m.Event.digest, m.Event.redacted).where(
        m.Event.journey_id.in_(journeys), m.Event.received_at <= cutoff)).all()
    policies = sorted({t.pinned_digest for t in txs.values() if t.pinned_digest})
    cards = session.scalars(select(m.RateCardRow).where(m.RateCardRow.recorded_at <= cutoff))
    runs = session.scalars(select(m.AllocationRun).where(m.AllocationRun.created_at <= cutoff))
    fx = session.scalars(select(m.FxRate).where(m.FxRate.recorded_at <= cutoff))
    methods: dict[str, int] = defaultdict(int)
    for r in rows:
        methods[str(r.dims.get("method"))] += 1
    redacted = sum(1 for _, red in events if red)
    return {
        "cutoff": cutoff.isoformat(), "timezone": tz,
        "filters": {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in filters.items()},
        "transactions": len(refs), "transactions_digest": _digest(refs),
        "events": len(events), "event_digest": _digest(sorted(d for d, _ in events)),
        "policy_digests": policies,
        "rate_cards": sorted(f"{c.card_id}@{c.version}:{c.digest[:19]}" for c in cards),
        "allocation_runs": sorted(r.id for r in runs),
        "fx_rates": sorted(f"{x.base}{x.quote}@{x.as_of.date()}={x.rate.normalize():f}" for x in fx),
        "rounding": {"settlement": "half_up", "scale": 2, "storage_scale": 10},
        "classifier_methods": dict(methods),
        "evidence_basis": list(VIEWS),
        "software_build": BUILD,
        "replay_limits": (f"{redacted} source events were redacted after publication; totals remain reproducible from the "
                          "ledger, but decisions depending on redacted text cannot be re-derived") if redacted else None,
    }


def publish(session: Session, actor: Actor, name: str, filters_raw: dict[str, Any], tz: str = "UTC") -> m.Snapshot:
    actor.require("statements.publish")
    filters = parse_filters(filters_raw)
    cutoff = clock.now()
    totals = _totals(session, filters, cutoff, tz)
    man = manifest(session, filters, cutoff, tz)
    snap = m.Snapshot(id=new_id("snp"), tenant_id=actor.tenant_id, name=name, kind="statement", cutoff=cutoff,
                      filters=man["filters"], timezone=tz, manifest=man, totals=totals,
                      digest=_digest({"totals": totals, "manifest": man}), created_by=actor.ref, created_at=cutoff)
    session.add(snap)
    audit(session, actor, "statement.published", "snapshot", snap.id, digest=snap.digest)
    return snap


def reproduce(session: Session, snapshot_id: str) -> dict[str, Any]:
    snap = session.get(m.Snapshot, snapshot_id)
    if snap is None:
        raise NotFound("snapshot")
    filters = parse_filters(snap.filters)
    totals = _totals(session, filters, snap.cutoff, snap.timezone)
    return {"snapshot": snap.id, "matches": totals == snap.totals, "published": snap.totals, "reproduced": totals,
            "cutoff": snap.cutoff.isoformat()}


def bridge(session: Session, snapshot_id: str, view: str = "scenario") -> dict[str, Any]:
    """Explain every change between the snapshot (as originally reported) and the latest corrected view."""
    snap = session.get(m.Snapshot, snapshot_id)
    if snap is None:
        raise NotFound("snapshot")
    filters = parse_filters(snap.filters)
    rows = build_rows(session, view=view, filters=filters, cutoff=None, tz=snap.timezone)
    refs = [r.transaction for r in rows]
    txs = {t.id: t for t in session.scalars(select(m.Transaction).where(m.Transaction.external_ref.in_(refs)))}
    allowed = set(VIEWS[: VIEWS.index(view) + 1])
    late = list(session.scalars(select(m.Posting).where(m.Posting.transaction_id.in_(list(txs)),
                                                       m.Posting.recorded_at > snap.cutoff)
                                .order_by(m.Posting.recorded_at, m.Posting.economic_key, m.Posting.revision)))
    items = []
    total_delta = Decimal(0)
    for p in late:
        in_view = p.kind == "cost" or p.basis in allowed
        if not in_view:
            continue
        total_delta += p.amount
        items.append({
            "economic_key": p.economic_key, "transaction": txs[p.transaction_id].external_ref, "kind": p.kind,
            "basis": p.basis, "entry_type": p.entry_type, "delta": fmt(p.amount), "currency": p.currency,
            "recorded_at": p.recorded_at.isoformat(), "cause": p.cause, "reason": p.reason,
            "evidence_ids": p.evidence_ids, "description": p.description,
        })
    latest = metrics(session, view=view, filters=filters, tz=snap.timezone)["totals"]
    original = snap.totals[view]
    reconciles = None
    if original.get("net") is not None and latest.get("net") is not None:
        reconciles = Decimal(original["net"]) + total_delta == Decimal(latest["net"])
    return {"snapshot": snap.id, "view": view, "original": original, "latest": latest, "net_delta": fmt(total_delta),
            "items": items, "reconciles": reconciles}
