"""Shared-cost pool allocation.

A pool is one economic identity (for example a monthly ticketing licence or a GPU node bill). Its total is
split into idle, excluded, explicitly unassigned and distributable parts. The distributable part is allocated by
measured resource weights; if no measured weight exists and the pool declares a fallback, the fallback is used
and labelled; otherwise the distributable amount stays visibly unassigned. Parts always sum to the pool total.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from .money import ZERO, MoneyError, largest_remainder


@dataclass(frozen=True)
class PoolConsumer:
    transaction: str
    weight: Decimal | None  # measured driver quantity; None = not measured


@dataclass(frozen=True)
class CostPool:
    id: str
    currency: str
    total: Decimal
    idle: Decimal = ZERO
    excluded: Decimal = ZERO  # e.g. direct charges already captured elsewhere
    unassigned: Decimal = ZERO  # declared unexplained consumption
    driver: str = "active_seconds"
    fallback: str | None = None  # "equal" or None
    scale: int = 2
    version: str = "1"

    def __post_init__(self) -> None:
        for name in ("total", "idle", "excluded", "unassigned"):
            value = getattr(self, name)
            if value < 0 or not value.is_finite():
                raise MoneyError(f"pool {self.id}: {name} must be a finite nonnegative amount")
        if self.idle + self.excluded + self.unassigned > self.total:
            raise MoneyError(f"pool {self.id}: idle + excluded + unassigned exceed the pool total")
        if self.fallback not in (None, "equal"):
            raise MoneyError(f"pool {self.id}: unsupported fallback {self.fallback!r}")


@dataclass
class PoolAllocation:
    pool_id: str
    currency: str
    total: Decimal
    idle: Decimal
    excluded: Decimal
    unassigned: Decimal
    distributable: Decimal
    allocated: dict[str, Decimal] = field(default_factory=dict)
    method: str = "measured"
    measured_coverage: Decimal = ZERO  # share of distributable amount allocated by measured drivers
    notes: list[str] = field(default_factory=list)

    @property
    def allocated_total(self) -> Decimal:
        return sum(self.allocated.values(), ZERO)

    def check_conservation(self) -> None:
        parts = self.idle + self.excluded + self.unassigned + self.allocated_total
        if parts != self.total:
            raise MoneyError(f"pool {self.pool_id} does not conserve: {parts} != {self.total}")


def allocate_pool(pool: CostPool, consumers: Sequence[PoolConsumer]) -> PoolAllocation:
    distributable = pool.total - pool.idle - pool.excluded - pool.unassigned
    result = PoolAllocation(
        pool_id=pool.id,
        currency=pool.currency,
        total=pool.total,
        idle=pool.idle,
        excluded=pool.excluded,
        unassigned=pool.unassigned,
        distributable=distributable,
    )
    measured = [(c.transaction, c.weight) for c in consumers if c.weight is not None and c.weight > 0]
    weights: list[tuple[str, Decimal]]
    if measured:
        weights = [(tx, w) for tx, w in measured if w is not None]
        result.method = "measured"
        unmeasured = [c.transaction for c in consumers if c.weight is None]
        if unmeasured:
            result.notes.append(f"{len(unmeasured)} consumer(s) without measured weight received no share")
    elif consumers and pool.fallback == "equal":
        weights = [(c.transaction, Decimal(1)) for c in consumers]
        result.method = "fallback_equal"
        result.notes.append("no measured driver; declared equal-share fallback applied")
    else:
        result.method = "none"
        result.unassigned = pool.unassigned + distributable
        result.notes.append("zero total weight; distributable amount left unassigned")
        result.check_conservation()
        return result
    if distributable > 0:
        result.allocated = largest_remainder(distributable, weights, scale=pool.scale)
    else:
        result.allocated = {tx: ZERO for tx, _ in weights}
    result.measured_coverage = Decimal(1) if result.method == "measured" else ZERO
    result.check_conservation()
    return result
