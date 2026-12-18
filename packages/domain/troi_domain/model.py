"""Normalized evidence model shared by the pure evaluation engine."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class ObjectRef:
    type: str
    id: str
    relation: str = "concerns"  # creates | acts_on | asserts | subject | concerns | pays | corrects | supersedes

    @property
    def key(self) -> tuple[str, str]:
        return (self.type, self.id)


@dataclass(frozen=True)
class Event:
    id: str  # internal id, unique per tenant
    source: str
    source_event_id: str
    type: str
    occurred_at: datetime
    received_at: datetime
    data: Mapping[str, Any] = field(default_factory=dict)
    transaction: str | None = None
    journey: str | None = None
    attempt: str | None = None
    sequence: int | None = None
    objects: tuple[ObjectRef, ...] = ()
    actor_type: str | None = None  # customer | ai | human | system
    actor_ref: str | None = None  # pseudonymous
    actor_role: str | None = None
    channel: str | None = None
    team: str | None = None
    trust: str = "reported"  # authoritative | reported | derived
    final: bool = False
    trace_ref: str | None = None
    digest: str = ""

    def order_key(self) -> tuple[datetime, int, str]:
        return (self.occurred_at, self.sequence if self.sequence is not None else 0, self.id)

    def get(self, path: str) -> Any:
        """Resolve a dotted field path such as ``data.amount`` or ``actor.type``."""
        if path in _TOP_LEVEL:
            return getattr(self, _TOP_LEVEL[path])
        if path.startswith("data."):
            node: Any = self.data
            for part in path[5:].split("."):
                if isinstance(node, Mapping) and part in node:
                    node = node[part]
                else:
                    return None
            return node
        if path.startswith("object."):
            wanted = path[7:]
            for obj in self.objects:
                if obj.type == wanted:
                    return obj.id
            return None
        return None


_TOP_LEVEL = {
    "type": "type",
    "source": "source",
    "channel": "channel",
    "team": "team",
    "trust": "trust",
    "final": "final",
    "actor.type": "actor_type",
    "actor.role": "actor_role",
    "actor.ref": "actor_ref",
    "transaction": "transaction",
    "journey": "journey",
    "attempt": "attempt",
    "occurred_at": "occurred_at",
}

FIELD_ROOTS = tuple(_TOP_LEVEL) + ("data.", "object.")


@dataclass(frozen=True)
class TransactionInfo:
    key: str
    journey: str
    task_type: str
    channel: str | None
    team: str | None
    started_at: datetime
    ended_at: datetime | None
    end_reason: str | None
    actor_types: tuple[str, ...]
    attempts: tuple[str, ...]
    release: str | None = None  # pinned effective policy release id
    period: str | None = None


@dataclass
class EvidenceSet:
    """Events visible when evaluating one journey."""

    events: list[Event]
    now: datetime
    watermarks: Mapping[str, datetime] = field(default_factory=dict)  # source -> complete-through time
    source_health: Mapping[str, bool] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.events = sorted(self.events, key=Event.order_key)
        self._owned: dict[str, set[tuple[str, str]]] = {}

    def for_transaction(self, tx: str) -> list[Event]:
        return [e for e in self.events if e.transaction == tx]

    def owned_objects(self, tx: str, relations: frozenset[str]) -> set[tuple[str, str]]:
        cache_key = f"{tx}|{','.join(sorted(relations))}"
        if cache_key not in self._owned:
            self._owned[cache_key] = {
                o.key for e in self.events if e.transaction == tx for o in e.objects if o.relation in relations
            }
        return self._owned[cache_key]

    def linked(self, tx: str, relations: frozenset[str]) -> list[Event]:
        """Transaction events plus evidence about objects the transaction created, acted on or asserted about."""
        owned = self.owned_objects(tx, relations)
        return [e for e in self.events if e.transaction == tx or any(o.key in owned for o in e.objects)]

    def journey(self, journey: str) -> list[Event]:
        return [e for e in self.events if e.journey == journey]
