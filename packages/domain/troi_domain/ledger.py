"""Append-only analytical subledger.

Sign convention: benefits are positive; costs and losses are negative. Postings are never updated or deleted. A change
is expressed as a *reversal* (the exact inverse of the active entry, referencing it) followed by a *replacement*.
Revisions are monotonic per economic key. Diffing the desired projection against the active postings makes
re-evaluation idempotent: replaying identical evidence produces no new postings, and the projection depends only
on the evidence set, not on delivery order.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from .evaluate import DesiredPosting
from .money import ZERO


@dataclass
class Posting:
    id: str
    economic_key: str
    revision: int
    entry_type: str  # original | reversal | replacement
    transaction: str
    journey: str
    kind: str
    cost_type: str | None
    basis: str
    amount: Decimal
    currency: str
    effective_at: datetime
    recorded_at: datetime
    reverses: str | None = None
    cause: str = ""
    reason: str = ""
    evidence_ids: list[str] = field(default_factory=list)
    description: str = ""


def _same(p: Posting, d: DesiredPosting) -> bool:
    return (p.amount == d.amount and p.transaction == d.transaction and p.kind == d.kind and p.basis == d.basis
            and p.cost_type == d.cost_type and p.currency == d.currency)


def active_postings(postings: Iterable[Posting]) -> dict[str, Posting]:
    by_key: dict[str, list[Posting]] = defaultdict(list)
    for p in postings:
        by_key[p.economic_key].append(p)
    active: dict[str, Posting] = {}
    for key, items in by_key.items():
        items.sort(key=lambda p: p.revision)
        reversed_ids = {p.reverses for p in items if p.entry_type == "reversal"}
        live = [p for p in items if p.entry_type != "reversal" and p.id not in reversed_ids]
        if len(live) > 1:
            raise ValueError(f"ledger invariant violated: {len(live)} active postings for {key}")
        if live:
            active[key] = live[0]
    return active


def diff(
    desired: Sequence[DesiredPosting],
    existing: Sequence[Posting],
    *,
    now: datetime,
    cause: str,
    reason: str,
    new_id: Callable[[], str],
) -> list[Posting]:
    want = {d.economic_key: d for d in desired}
    if len(want) != len(desired):
        raise ValueError("duplicate economic keys in desired postings")
    active = active_postings(existing)
    next_rev: dict[str, int] = defaultdict(int)
    for p in existing:
        next_rev[p.economic_key] = max(next_rev[p.economic_key], p.revision)
    out: list[Posting] = []

    def reverse(p: Posting, why: str) -> None:
        next_rev[p.economic_key] += 1
        out.append(Posting(
            id=new_id(), economic_key=p.economic_key, revision=next_rev[p.economic_key], entry_type="reversal",
            transaction=p.transaction, journey=p.journey, kind=p.kind, cost_type=p.cost_type, basis=p.basis,
            amount=-p.amount, currency=p.currency, effective_at=p.effective_at, recorded_at=now, reverses=p.id,
            cause=cause, reason=why, evidence_ids=[], description=p.description,
        ))

    def post(d: DesiredPosting, entry_type: str) -> None:
        next_rev[d.economic_key] += 1
        out.append(Posting(
            id=new_id(), economic_key=d.economic_key, revision=next_rev[d.economic_key], entry_type=entry_type,
            transaction=d.transaction, journey=d.journey, kind=d.kind, cost_type=d.cost_type, basis=d.basis,
            amount=d.amount, currency=d.currency, effective_at=d.effective_at, recorded_at=now, cause=cause,
            reason=reason, evidence_ids=list(d.evidence_ids), description=d.description,
        ))

    for key in sorted(set(want) | set(active)):
        d, p = want.get(key), active.get(key)
        if d and not p:
            post(d, "original" if next_rev[key] == 0 else "replacement")
        elif p and not d:
            reverse(p, reason)
        elif p and d and not _same(p, d):
            reverse(p, reason)
            post(d, "replacement")
    return out


def projection(postings: Iterable[Posting], cutoff: datetime | None = None) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for p in postings:
        if cutoff is None or p.recorded_at <= cutoff:
            totals[p.economic_key] += p.amount
    return {k: v for k, v in totals.items()}


def bridge(before: dict[str, Decimal], after: dict[str, Decimal]) -> list[tuple[str, Decimal, Decimal, Decimal]]:
    """Per economic key: (key, before, after, delta) for every key whose amount changed."""
    rows = []
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key, ZERO), after.get(key, ZERO)
        if a != b:
            rows.append((key, a, b, b - a))
    return rows
