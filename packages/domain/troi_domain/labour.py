"""Human labour attribution from measured work intervals.

* Only intervals in an *active* state are priced. Waiting, queue and passive windows are reported but excluded.
* For one worker, overlapping active intervals are first unioned per transaction, then elementary segments are
  shared equally among the transactions the worker was concurrently active on. Two different workers can
  legitimately contribute simultaneous time; they are never split against each other.
* Price = attributed active seconds / 3600 x the effective fully loaded hourly role rate at the segment start.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from .money import ZERO, MoneyError

ACTIVE_STATES = frozenset({"active"})


@dataclass(frozen=True)
class WorkInterval:
    worker: str  # pseudonymous worker reference, never a name
    transaction: str
    start: datetime
    end: datetime
    state: str = "active"
    role: str = "agent"
    evidence_id: str | None = None

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise MoneyError("work intervals require timezone-aware timestamps")
        if self.end < self.start:
            raise MoneyError("work interval ends before it starts")


@dataclass
class LabourLine:
    transaction: str
    worker: str
    role: str
    seconds: Decimal
    hourly_rate: Decimal | None
    amount: Decimal | None
    rate_ref: str | None
    evidence_ids: list[str] = field(default_factory=list)
    excluded_seconds: Decimal = ZERO  # waiting/passive time recorded but not priced

    @property
    def minutes(self) -> Decimal:
        return self.seconds / Decimal(60)


RateLookup = Callable[[str, datetime], tuple[Decimal, str] | None]


def _seconds(a: datetime, b: datetime) -> Decimal:
    delta = b - a
    return Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / Decimal(1_000_000)


def attribute_labour(intervals: Iterable[WorkInterval], rate_for: RateLookup) -> list[LabourLine]:
    """Return one priced line per (transaction, worker, role)."""
    by_worker: dict[str, list[WorkInterval]] = defaultdict(list)
    excluded: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: ZERO)
    for iv in intervals:
        if iv.state in ACTIVE_STATES:
            by_worker[iv.worker].append(iv)
        else:
            excluded[(iv.transaction, iv.worker, iv.role)] += _seconds(iv.start, iv.end)

    seconds: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: ZERO)
    first_start: dict[tuple[str, str, str], datetime] = {}
    evidence: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for worker, ivs in by_worker.items():
        points = sorted({p for iv in ivs for p in (iv.start, iv.end)})
        for seg_start, seg_end in zip(points, points[1:], strict=False):
            if seg_end <= seg_start:
                continue
            active = sorted({(iv.transaction, iv.role) for iv in ivs if iv.start <= seg_start and iv.end >= seg_end})
            if not active:
                continue
            share = _seconds(seg_start, seg_end) / Decimal(len(active))
            for tx, role in active:
                key = (tx, worker, role)
                seconds[key] += share
                first_start.setdefault(key, seg_start)
                first_start[key] = min(first_start[key], seg_start)
        for iv in ivs:
            if iv.evidence_id:
                evidence[(iv.transaction, worker, iv.role)].append(iv.evidence_id)

    lines: list[LabourLine] = []
    for key in sorted(set(seconds) | set(excluded)):
        tx, worker, role = key
        secs = seconds.get(key, ZERO)
        rate = rate_for(role, first_start[key]) if key in first_start else None
        hourly = rate[0] if rate else None
        amount = (secs / Decimal(3600) * hourly) if hourly is not None else (ZERO if secs == 0 else None)
        lines.append(
            LabourLine(
                transaction=tx,
                worker=worker,
                role=role,
                seconds=secs,
                hourly_rate=hourly,
                amount=amount,
                rate_ref=rate[1] if rate else None,
                evidence_ids=sorted(set(evidence.get(key, []))),
                excluded_seconds=excluded.get(key, ZERO),
            )
        )
    return lines
