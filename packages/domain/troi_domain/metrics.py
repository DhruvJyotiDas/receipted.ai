"""Group metrics with explicit coverage.

Rules
-----
* group ROI = 100 x sum(net) / sum(handling cost); percentages are never averaged
* zero-cost rows contribute their known value to a complete group's numerator
* nonpositive denominators give a null ratio with a reason; ratios below -100% are valid
* a group with pending, uncosted or unvalued rows reports coverage, known amounts and the known cost of excluded
  rows, plus *complete-case* metrics that are labelled as such; the population net and ROI are suppressed
* cost per successful objective = all eligible handling cost / distinct successful objectives (journeys); it is
  null when any eligible cost is unknown or nothing succeeded
* currencies are never mixed without an approved conversion
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .money import ZERO, fmt

DIMENSIONS = ("journey", "channel", "team", "task_type", "release", "period", "label", "state", "closure_period",
              "posting_period")


@dataclass
class Row:
    transaction: str
    journey: str
    currency: str
    label: str | None
    state: str
    complete: bool
    reason: str | None
    handling_cost: Decimal | None
    benefit: Decimal
    loss: Decimal
    net: Decimal | None
    dims: Mapping[str, Any] = field(default_factory=dict)
    cost_parts: Mapping[str, Decimal] = field(default_factory=dict)
    success_objective: bool = False  # this transaction achieved its journey's objective


def _pct(num: Decimal, den: Decimal) -> Decimal:
    return (Decimal(100) * num / den).quantize(Decimal("0.01"))


def summarize(rows: Sequence[Row], fx: Mapping[str, Decimal] | None = None, reporting_currency: str | None = None
              ) -> dict[str, Any]:
    currencies = sorted({r.currency for r in rows})
    if len(currencies) > 1:
        if not (fx and reporting_currency and all(c == reporting_currency or c in fx for c in currencies)):
            return {"error": "mixed_currency", "currencies": currencies, "count": len(rows),
                    "message": "rows use several currencies and no approved conversion was supplied"}
    rate = {c: Decimal(1) if c == (reporting_currency or c) else (fx or {})[c] for c in currencies}
    currency = reporting_currency if len(currencies) > 1 else (currencies[0] if currencies else reporting_currency)

    def conv(r: Row, v: Decimal) -> Decimal:
        return v * rate[r.currency]

    eligible = len(rows)
    evaluated = sum(1 for r in rows if r.label is not None)
    pending = eligible - evaluated
    costed_rows = [r for r in rows if r.handling_cost is not None]
    complete_rows = [r for r in rows if r.complete]
    incomplete_rows = [r for r in rows if not r.complete]
    known_cost = sum((conv(r, r.handling_cost) for r in costed_rows if r.handling_cost is not None), ZERO)
    benefit = sum((conv(r, r.benefit) for r in rows), ZERO)
    loss = sum((conv(r, r.loss) for r in rows), ZERO)
    all_complete = eligible > 0 and not incomplete_rows
    cc_cost = sum((conv(r, r.handling_cost) for r in complete_rows if r.handling_cost is not None), ZERO)
    cc_net = sum((conv(r, r.net) for r in complete_rows if r.net is not None), ZERO)
    net = cc_net if all_complete else None
    roi, roi_reason = None, None
    if eligible == 0:
        roi_reason = "no eligible transactions"
    elif not all_complete:
        roi_reason = f"{len(incomplete_rows)} of {eligible} transactions incomplete; see complete-case metrics"
    elif known_cost <= 0:
        roi_reason = "total handling cost is not positive; ratio undefined"
    else:
        roi = _pct(cc_net, known_cost)
    successes = {r.journey for r in rows if r.success_objective}
    if not successes:
        cpso, cpso_reason = None, "no successful objectives"
    elif len(costed_rows) < eligible:
        cpso, cpso_reason = None, f"{eligible - len(costed_rows)} eligible transactions have unknown cost"
    else:
        cpso, cpso_reason = known_cost / Decimal(len(successes)), None
    parts: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for r in rows:
        for k, v in r.cost_parts.items():
            parts[k] += conv(r, v)
    reasons: dict[str, int] = defaultdict(int)
    for r in incomplete_rows:
        reasons[(r.reason or "incomplete").split(":")[0]] += 1
    return {
        "currency": currency,
        "count": eligible,
        "evaluated": evaluated,
        "pending": pending,
        "costed": len(costed_rows),
        "valued": len(complete_rows),
        "coverage_pct": fmt(_pct(Decimal(len(complete_rows)), Decimal(eligible))) if eligible else None,
        "handling_cost_known": fmt(known_cost),
        "cost_parts": {k: fmt(v) for k, v in sorted(parts.items())},
        "benefit_known": fmt(benefit),
        "loss_known": fmt(loss),
        "known_cost_plus_loss": fmt(known_cost + loss),
        "net": fmt(net),
        "roi_pct": fmt(roi),
        "roi_reason": roi_reason,
        "complete_case": {
            "label": "complete-case (excludes incomplete rows)",
            "count": len(complete_rows),
            "handling_cost": fmt(cc_cost),
            "net": fmt(cc_net),
            "roi_pct": fmt(_pct(cc_net, cc_cost)) if cc_cost > 0 else None,
            "excluded_known_cost": fmt(known_cost - cc_cost),
        },
        "successful_objectives": len(successes),
        "cost_per_successful_objective": fmt(cpso),
        "cost_per_successful_objective_reason": cpso_reason,
        "incomplete_reasons": dict(reasons),
        "currency_conversion": {c: fmt(rate[c]) for c in currencies} if len(currencies) > 1 else None,
    }


def group(rows: Iterable[Row], by: Sequence[str], **kwargs: Any) -> list[dict[str, Any]]:
    buckets: dict[tuple[Any, ...], list[Row]] = defaultdict(list)
    for r in rows:
        key = tuple(r.journey if d == "journey" else r.label if d == "label" else r.state if d == "state"
                    else r.dims.get(d) for d in by)
        buckets[key].append(r)
    out = []
    for key in sorted(buckets, key=lambda k: tuple("" if v is None else str(v) for v in k)):
        summary = summarize(buckets[key], **kwargs)
        summary["group"] = dict(zip(by, key, strict=True))
        out.append(summary)
    return out
