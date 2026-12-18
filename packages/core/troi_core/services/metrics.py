"""Metrics from the ledger, as of any recorded-time cutoff.

Rows are built from the latest decision per transaction recorded at or before the cutoff and from postings recorded
at or before the cutoff. That makes every historical report reproducible as originally reported, while the latest
view simply uses no cutoff.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from troi_domain.evaluate import VIEWS
from troi_domain.metrics import DIMENSIONS, Row, group, summarize

from ..db import models as m
from ..db.queries import latest_decisions
from .common import ServiceError

FILTERS = ("date_from", "date_to", "channel", "team", "journey", "task_type", "release", "label", "state", "currency",
           "cohort")
COHORTS = ("event", "closure", "posting")


def parse_filters(raw: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(raw) - set(FILTERS) - {"view", "group_by", "cutoff", "tz", "limit", "cursor"}
    if unknown:
        raise ServiceError("unsupported_filter", f"unsupported filters: {sorted(unknown)}")
    out: dict[str, Any] = {k: v for k, v in raw.items() if k in FILTERS and v not in (None, "")}
    if out.get("cohort", "event") not in COHORTS:
        raise ServiceError("unsupported_filter", f"cohort must be one of {COHORTS}")
    for key in ("date_from", "date_to"):
        if key in out:
            try:
                out[key] = datetime.fromisoformat(str(out[key]))
            except ValueError as exc:
                raise ServiceError("invalid_filter", f"{key} must be an ISO date") from exc
    return out


def build_rows(session: Session, *, view: str = "scenario", filters: Mapping[str, Any] | None = None,
               cutoff: datetime | None = None, tz: str = "UTC") -> list[Row]:
    if view not in VIEWS:
        raise ServiceError("invalid_view", f"view must be one of {VIEWS}")
    f = dict(filters or {})
    zone = ZoneInfo(tz)
    dq = latest_decisions(cutoff)
    decisions = {d.transaction_id: d for d in session.scalars(dq)}
    tq = select(m.Transaction, m.Journey.external_ref).join(
        m.Journey, (m.Journey.tenant_id == m.Transaction.tenant_id) & (m.Journey.id == m.Transaction.journey_id))
    cohort = f.get("cohort", "event")
    time_col = m.Transaction.ended_at if cohort == "closure" else m.Transaction.started_at
    if "date_from" in f:
        tq = tq.where(time_col >= f["date_from"].replace(tzinfo=f["date_from"].tzinfo or zone))
    if "date_to" in f:
        tq = tq.where(time_col < f["date_to"].replace(tzinfo=f["date_to"].tzinfo or zone))
    for key, col in (("channel", m.Transaction.channel), ("team", m.Transaction.team),
                     ("task_type", m.Transaction.task_type), ("release", m.Transaction.release_label)):
        if key in f:
            values = f[key] if isinstance(f[key], list) else str(f[key]).split(",")
            tq = tq.where(col.in_(values))
    if "journey" in f:
        tq = tq.where(m.Journey.external_ref == f["journey"])
    pq = select(m.Posting.transaction_id, m.Posting.kind, m.Posting.basis, m.Posting.cost_type,
                func.sum(m.Posting.amount)).group_by(m.Posting.transaction_id, m.Posting.kind, m.Posting.basis,
                                                     m.Posting.cost_type)
    if cutoff is not None:
        pq = pq.where(m.Posting.recorded_at <= cutoff)
    sums: dict[str, list[tuple[str, str, str | None, Decimal]]] = defaultdict(list)
    for tx_id, kind, basis, cost_type, amount in session.execute(pq):
        sums[tx_id].append((kind, basis, cost_type, Decimal(amount)))
    allowed = VIEWS[: VIEWS.index(view) + 1]
    rows: list[Row] = []
    for tx, journey_ref in session.execute(tq):
        d = decisions.get(tx.id)
        if d is None:
            continue  # accepted after the cutoff
        if "label" in f and (d.label or "pending") not in str(f["label"]).split(","):
            continue
        if "state" in f and d.state not in str(f["state"]).split(","):
            continue
        if "currency" in f and d.currency != f["currency"]:
            continue
        parts: dict[str, Decimal] = defaultdict(Decimal)
        benefit = loss = Decimal(0)
        for kind, basis, cost_type, amount in sums.get(tx.id, []):
            if kind == "cost":
                parts[cost_type or "other"] += -amount
            elif basis in allowed and kind == "benefit":
                benefit += amount
            elif basis in allowed and kind == "loss":
                loss += -amount
        cost = sum(parts.values(), Decimal(0)) if d.handling_cost is not None else None
        complete = view in (d.complete_views or [])
        net = benefit - loss - cost if complete and cost is not None else None
        reason = None if complete else (d.detail.get("valuations", {}).get(view, {}).get("reason") or d.pending_reason)
        started = tx.started_at.astimezone(zone)
        rows.append(Row(
            transaction=tx.external_ref, journey=journey_ref, currency=d.currency, label=d.label, state=d.state,
            complete=complete, reason=reason, handling_cost=cost, benefit=benefit, loss=loss, net=net,
            dims={"channel": tx.channel, "team": tx.team, "task_type": tx.task_type, "release": tx.release_label,
                  "period": started.strftime("%Y-%m"), "week": started.strftime("%G-W%V"), "day": started.strftime("%Y-%m-%d"),
                  "closure_period": tx.ended_at.astimezone(zone).strftime("%Y-%m") if tx.ended_at else None,
                  "confidence": d.confidence_basis, "method": d.method},
            cost_parts=dict(parts), success_objective=d.label == "success",
        ))
    return rows


def metrics(session: Session, *, view: str = "scenario", filters: Mapping[str, Any] | None = None,
            group_by: list[str] | None = None, cutoff: datetime | None = None, tz: str = "UTC",
            fx: Mapping[str, Decimal] | None = None, reporting_currency: str | None = None) -> dict[str, Any]:
    allowed_dims = set(DIMENSIONS) | {"week", "day", "confidence", "method"}
    group_by = [g for g in (group_by or []) if g]
    bad = [g for g in group_by if g not in allowed_dims]
    if bad or len(group_by) > 3:
        raise ServiceError("unsupported_group", f"group_by must use at most 3 of {sorted(allowed_dims)}")
    rows = build_rows(session, view=view, filters=filters, cutoff=cutoff, tz=tz)
    out: dict[str, Any] = {"view": view, "cutoff": cutoff.isoformat() if cutoff else None, "timezone": tz,
                           "filters": {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in (filters or {}).items()},
                           "totals": summarize(rows, fx=fx, reporting_currency=reporting_currency)}
    if group_by:
        groups = group(rows, group_by, fx=fx, reporting_currency=reporting_currency)
        if len(groups) > 500:
            raise ServiceError("group_cardinality", "grouping produces more than 500 groups; add filters")
        out["groups"] = groups
    return out


def all_views(session: Session, **kwargs: Any) -> dict[str, Any]:
    return {v: metrics(session, view=v, **kwargs)["totals"] for v in VIEWS}
