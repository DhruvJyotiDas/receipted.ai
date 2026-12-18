"""Asynchronous exports (CSV/JSON) with redaction, formula-injection protection, checksums and expiry."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_domain.money import fmt

from .. import jobs
from ..db import models as m
from ..ids import clock, new_id
from ..storage import default_store
from .common import Actor, NotFound, ServiceError, audit
from .metrics import build_rows, parse_filters

KINDS = ("transactions", "ledger", "statement", "focus")
NUMERIC = re.compile(r"^-?\d+(\.\d+)?$")
RETENTION = timedelta(days=7)


def safe_cell(value: Any) -> str:
    """Neutralise spreadsheet formulas (=, +, -, @, tab, CR) unless the value is a plain number."""
    text = "" if value is None else str(value)
    if text and text[0] in "=+-@\t\r" and not NUMERIC.match(text):
        return "'" + text
    return text


def _csv(header: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow([safe_cell(v) for v in r])
    return buf.getvalue().encode("utf-8")


def create(session: Session, actor: Actor, kind: str, params: dict[str, Any]) -> m.Export:
    actor.require("exports.create")
    if kind not in KINDS:
        raise ServiceError("invalid_kind", f"kind must be one of {KINDS}")
    if kind == "statement" and not params.get("snapshot_id"):
        raise ServiceError("snapshot_required", "statement exports need snapshot_id")
    if kind in ("transactions",):
        parse_filters({k: v for k, v in params.items() if k != "view"})
    exp = m.Export(id=new_id("xpt"), tenant_id=actor.tenant_id, kind=kind, status="queued", params=params,
                   redacted=True, created_by=actor.ref, created_at=clock.now())
    session.add(exp)
    session.flush()
    jobs.enqueue(session, actor.tenant_id, "export", {"export_id": exp.id}, dedupe_key=f"export:{exp.id}")
    audit(session, actor, "export.created", "export", exp.id, kind=kind)
    return exp


def _transactions(session: Session, params: dict[str, Any]) -> tuple[bytes, int]:
    view = params.get("view", "scenario")
    filters = parse_filters({k: v for k, v in params.items() if k != "view"})
    rows = build_rows(session, view=view, filters=filters)
    out = [[r.transaction, r.journey, r.dims.get("channel"), r.dims.get("team"), r.dims.get("task_type"),
            r.dims.get("period"), r.label or "pending", r.state, r.dims.get("confidence"), r.currency,
            fmt(r.handling_cost), fmt(r.cost_parts.get("direct")), fmt(r.cost_parts.get("labour")),
            fmt(r.cost_parts.get("shared")), fmt(r.benefit), fmt(r.loss), fmt(r.net),
            "complete" if r.complete else f"incomplete: {r.reason}"] for r in rows]
    header = ["transaction", "journey", "channel", "team", "task_type", "period", "label", "state", "confidence",
              "currency", "handling_cost", "direct_cost", "labour_cost", "shared_cost", "benefit", "loss",
              f"net_{view}", "coverage"]
    return _csv(header, out), len(out)


def _ledger(session: Session, params: dict[str, Any]) -> tuple[bytes, int]:
    q = select(m.Posting, m.Transaction.external_ref).join(
        m.Transaction, (m.Transaction.tenant_id == m.Posting.tenant_id) & (m.Transaction.id == m.Posting.transaction_id)
    ).order_by(m.Posting.recorded_at, m.Posting.economic_key, m.Posting.revision)
    if params.get("period"):
        q = q.where(m.Posting.posting_period == params["period"])
    rows = [[p.id, p.recorded_at.isoformat(), p.effective_at.isoformat(), p.posting_period, ref, p.economic_key,
             p.revision, p.entry_type, p.kind, p.cost_type, p.basis, fmt(p.amount), p.currency, p.reverses_id,
             p.cause, p.reason] for p, ref in session.execute(q)]
    header = ["posting_id", "recorded_at", "effective_at", "posting_period", "transaction", "economic_key", "revision",
              "entry_type", "kind", "cost_type", "basis", "amount", "currency", "reverses", "cause", "reason"]
    return _csv(header, rows), len(rows)


def _focus(session: Session, params: dict[str, Any]) -> tuple[bytes, int]:
    """Cost postings shaped like FOCUS columns so finance tools can join them (not a certified FOCUS dataset)."""
    q = select(m.Posting, m.Transaction).join(
        m.Transaction, (m.Transaction.tenant_id == m.Posting.tenant_id) & (m.Transaction.id == m.Posting.transaction_id)
    ).where(m.Posting.kind == "cost")
    if params.get("period"):
        q = q.where(m.Posting.posting_period == params["period"])
    agg: dict[tuple[str, str, str, str], Decimal] = {}
    for p, tx in session.execute(q):
        key = (p.posting_period, p.cost_type or "other", tx.channel or "unknown", p.currency)
        agg[key] = agg.get(key, Decimal(0)) - p.amount
    rows = [[f"{period}-01", period, cost_type, channel, fmt(amount), currency, f"troi_channel={channel}"]
            for (period, cost_type, channel, currency), amount in sorted(agg.items())]
    return _csv(["ChargePeriodStart", "BillingPeriod", "ChargeCategory", "SubAccountName", "EffectiveCost",
                 "BillingCurrency", "Tags"], rows), len(rows)


def _statement(session: Session, params: dict[str, Any]) -> tuple[bytes, int]:
    snap = session.get(m.Snapshot, params["snapshot_id"])
    if snap is None:
        raise NotFound("statement")
    body = {"statement": {"id": snap.id, "name": snap.name, "cutoff": snap.cutoff.isoformat(), "timezone": snap.timezone,
                          "filters": snap.filters, "digest": snap.digest}, "totals": snap.totals, "manifest": snap.manifest}
    return json.dumps(body, indent=2, sort_keys=True, default=str).encode(), 1


BUILDERS = {"transactions": _transactions, "ledger": _ledger, "focus": _focus, "statement": _statement}


def run_export(session: Session, tenant_id: str, export_id: str) -> dict[str, Any]:
    exp = session.get(m.Export, export_id, with_for_update=True)
    if exp is None or exp.status == "ready":
        return {"status": "skipped"}
    data, count = BUILDERS[exp.kind](session, exp.params)
    ext = "json" if exp.kind == "statement" else "csv"
    exp.object_key = f"exports/{exp.id}.{ext}"
    default_store().put(tenant_id, exp.object_key, data)
    exp.sha256 = hashlib.sha256(data).hexdigest()
    exp.row_count, exp.status, exp.expires_at = count, "ready", clock.now() + RETENTION
    return {"status": "ready", "rows": count}


def view(e: m.Export) -> dict[str, Any]:
    return {"id": e.id, "kind": e.kind, "status": e.status, "params": e.params, "sha256": e.sha256,
            "row_count": e.row_count, "redacted": e.redacted, "expires_at": e.expires_at, "created_by": e.created_by,
            "created_at": e.created_at}
