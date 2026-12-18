"""Loss investigation and AI/human operations read models, built from the same ledger rows as every report.

Associations are labelled as associations: a flag that is more common in a loss category is a *possible driver*
to investigate, not a cause. Operations groups never go below team level (no individual employee rankings).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_domain.money import fmt

from ..db import models as m
from ..db.queries import latest_decisions
from .common import ServiceError
from .metrics import build_rows

OPS_DIMENSIONS = ("release", "channel", "team", "task_type", "week", "period")


def _decisions(session: Session) -> dict[str, m.Decision]:
    out = {}
    refs = dict(session.execute(select(m.Transaction.id, m.Transaction.external_ref)).all())
    for d in session.scalars(latest_decisions()):
        out[refs[d.transaction_id]] = d
    return out


def losses(session: Session, *, view: str = "scenario", filters: Mapping[str, Any] | None = None,
           tz: str = "UTC") -> dict[str, Any]:
    rows = build_rows(session, view=view, filters=filters, tz=tz)
    decisions = _decisions(session)
    all_flags: Counter[str] = Counter()
    for r in rows:
        d = decisions.get(r.transaction)
        all_flags.update(d.flags if d else [])
    cats: dict[tuple[str, str, str, str], list] = defaultdict(list)
    for r in rows:
        if r.loss <= 0:
            continue
        d = decisions.get(r.transaction)
        key = (r.label or "pending", r.dims.get("channel") or "unknown", r.dims.get("task_type") or "unknown",
               (d.chosen_rule if d else None) or "unclassified")
        cats[key].append((r, d))
    total_loss = sum((r.loss for r in rows), Decimal(0))
    out = []
    for (label, channel, task_type, rule), items in cats.items():
        loss = sum((r.loss for r, _ in items), Decimal(0))
        basis = Counter((d.confidence_basis if d else "unknown") for _, d in items)
        flags = Counter(f for _, d in items for f in (d.flags if d else []))
        drivers = []
        for flag, n in flags.most_common(5):
            share_in = n / len(items)
            share_all = all_flags[flag] / len(rows) if rows else 0
            drivers.append({"flag": flag, "share_in_category": f"{share_in * 100:.1f}",
                            "share_overall": f"{share_all * 100:.1f}",
                            "lift": f"{share_in / share_all:.2f}" if share_all else None})
        examples = sorted(items, key=lambda x: x[0].loss, reverse=True)[:5]
        out.append({
            "category": {"label": label, "channel": channel, "task_type": task_type, "rule": rule},
            "key": f"{label}/{channel}/{task_type}/{rule}",
            "cases": len(items), "loss": fmt(loss), "loss_per_case": fmt(loss / len(items)),
            "share_of_loss_pct": f"{Decimal(100) * loss / total_loss:.1f}" if total_loss else None,
            "evidence_basis": dict(basis),
            "possible_drivers": drivers,
            "examples": [{"transaction": r.transaction, "journey": r.journey, "loss": fmt(r.loss),
                          "reason": d.reason if d else None} for r, d in examples],
        })
    out.sort(key=lambda c: Decimal(c["loss"]), reverse=True)
    return {"view": view, "total_loss": fmt(total_loss), "categories": out,
            "note": "Possible drivers are flags that are more frequent in a category than overall (association, "
                    "not causation). Investigate with the example cases before acting."}


def operations(session: Session, *, by: str = "release", filters: Mapping[str, Any] | None = None,
               tz: str = "UTC") -> dict[str, Any]:
    if by not in OPS_DIMENSIONS:
        raise ServiceError("unsupported_group", f"by must be one of {OPS_DIMENSIONS}")
    rows = build_rows(session, view="scenario", filters=filters, tz=tz)
    decisions = _decisions(session)
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[str(r.dims.get(by) or "none")].append(r)
    out = []
    for key, rs in sorted(groups.items()):
        ds = [decisions.get(r.transaction) for r in rs]
        labelled = [r for r in rs if r.label]
        labels = Counter(r.label or "pending" for r in rs)
        flags = Counter(f for d in ds if d for f in d.flags)
        active_seconds = Decimal(0)
        for d in ds:
            for c in (d.detail.get("costs", []) if d else []):
                if c.get("cost_type") == "labour" and c.get("quantity") and not c.get("explanatory"):
                    active_seconds += Decimal(c["quantity"])
        costed = [r for r in rs if r.handling_cost is not None]
        cost = sum((r.handling_cost for r in costed), Decimal(0))
        successes = labels.get("success", 0)
        n = len(rs)

        def pct(x: int, d: int) -> str | None:
            return f"{x / d * 100:.1f}" if d else None

        out.append({
            "group": key, "transactions": n, "evaluated": len(labelled), "labels": dict(labels),
            "success_rate_pct": pct(successes, len(labelled)),
            "loop_rate_pct": pct(flags.get("loop_detected", 0), n),
            "recovered_loops": flags.get("recovered_loop", 0), "recovered_errors": flags.get("recovered_error", 0),
            "handoff_rate_pct": pct(flags.get("routed_by_transfer", 0), n),
            "active_minutes_per_transaction": f"{Decimal(active_seconds) / 60 / n:.2f}" if n else None,
            "handling_cost": fmt(cost), "cost_unknown": n - len(costed),
            "cost_per_success": fmt(cost / successes) if successes and len(costed) == n else None,
            "case_mix": dict(Counter(r.dims.get("task_type") for r in rs)),
            "channel_mix": dict(Counter(r.dims.get("channel") for r in rs)),
        })
    return {"by": by, "groups": out,
            "note": "Descriptive comparison. Groups may differ in case mix (see case_mix and channel_mix); differences "
                    "are not effects of the release, channel or team unless an experiment randomised them."}
