"""Reconstruct transactions and extract usage and work facts from normalized events.

Generic platform event types (connectors normalize vendor data into these):

* ``usage.recorded``   data: unit, quantity, provider?, charge_id?, component?, revision?, amount?, currency?,
                       cost_type?, retry?
* ``charge.recorded``  an authoritative provider total; data: provider, charge_id, amount, currency, revision?,
                       components: [{component, unit, quantity, amount?}] (kept as explanation only)
* ``work.interval``    data: start, end, state (active|waiting|passive), role; actor_ref = worker pseudonym

A transaction is identified by an explicit correlation reference. Trace spans and chat turns never create
transactions on their own; they are evidence inside one.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from .labour import WorkInterval
from .model import Event, TransactionInfo
from .money import MoneyError, parse_decimal
from .pricing import UsageFact

DEFAULT_END_EVENTS = {
    "conversation.ended": "completed",
    "call.ended": "completed",
    "call.transferred": "transfer",
    "conversation.transferred": "transfer",
    "task.completed": "completed",
    "task.cancelled": "cancelled",
    "work.item.closed": "completed",
}


def _parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise MoneyError("timestamps must include a timezone offset")
    return result


def reconstruct(events: Iterable[Event], end_events: Mapping[str, str] | None = None,
                default_task: str = "unknown") -> list[TransactionInfo]:
    ends = dict(DEFAULT_END_EVENTS)
    ends.update(end_events or {})
    grouped: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        if e.transaction:
            grouped[e.transaction].append(e)
    result: list[TransactionInfo] = []
    for key, evs in grouped.items():
        evs.sort(key=Event.order_key)
        journey = next((e.journey for e in evs if e.journey), None) or f"unlinked:{key}"
        task = next((str(e.get("data.task_type")) for e in evs if e.get("data.task_type")), default_task)
        channel = next((e.channel for e in evs if e.channel), None)
        team = next((e.team for e in evs if e.team), None)
        end = next((e for e in reversed(evs) if e.type in ends), None)
        actor_types = tuple(sorted({e.actor_type for e in evs if e.actor_type}))
        attempts = tuple(sorted({e.attempt for e in evs if e.attempt})) or (f"{key}#1",)
        result.append(TransactionInfo(
            key=key, journey=journey, task_type=task, channel=channel, team=team,
            started_at=evs[0].occurred_at, ended_at=end.occurred_at if end else None,
            end_reason=ends[end.type] if end else None, actor_types=actor_types, attempts=attempts,
            period=evs[0].occurred_at.strftime("%Y-%m"),
        ))
    result.sort(key=lambda t: (t.started_at, t.key))
    return result


def extract_usage(events: Sequence[Event]) -> list[UsageFact]:
    facts: list[UsageFact] = []
    for e in events:
        if not e.transaction:
            continue
        if e.type == "usage.recorded":
            d = e.data
            facts.append(UsageFact(
                id=e.id, transaction=e.transaction, unit=str(d["unit"]),
                quantity=parse_decimal(d.get("quantity", "0"), field="quantity"), occurred_at=e.occurred_at,
                provider=d.get("provider"), charge_id=d.get("charge_id"), component=d.get("component"),
                revision=int(d.get("revision", 0)),
                amount=None if d.get("amount") is None else parse_decimal(d["amount"], field="amount"),
                currency=d.get("currency"), cost_type=d.get("cost_type", "direct"), retry=bool(d.get("retry")),
            ))
        elif e.type == "charge.recorded":
            d = e.data
            facts.append(UsageFact(
                id=e.id, transaction=e.transaction, unit=str(d.get("unit", "charge")), quantity=Decimal(1),
                occurred_at=e.occurred_at, provider=d.get("provider"), charge_id=str(d["charge_id"]), component=None,
                revision=int(d.get("revision", 0)), amount=parse_decimal(d["amount"], field="amount"),
                currency=d.get("currency"), cost_type=d.get("cost_type", "direct"),
            ))
            for comp in d.get("components") or []:
                facts.append(UsageFact(
                    id=e.id, transaction=e.transaction, unit=str(comp.get("unit", comp["component"])),
                    quantity=parse_decimal(comp.get("quantity", "1"), field="quantity"), occurred_at=e.occurred_at,
                    provider=d.get("provider"), charge_id=str(d["charge_id"]), component=str(comp["component"]),
                    revision=int(d.get("revision", 0)),
                    amount=None if comp.get("amount") is None else parse_decimal(comp["amount"], field="amount"),
                    currency=d.get("currency"), cost_type=d.get("cost_type", "direct"),
                ))
    return facts


def extract_work(events: Sequence[Event]) -> list[WorkInterval]:
    intervals: list[WorkInterval] = []
    for e in events:
        if e.type != "work.interval" or not e.transaction:
            continue
        d = e.data
        intervals.append(WorkInterval(
            worker=str(e.actor_ref or d.get("worker") or "unknown"), transaction=e.transaction,
            start=_parse_time(d["start"]), end=_parse_time(d["end"]), state=str(d.get("state", "active")),
            role=str(e.actor_role or d.get("role") or "agent"), evidence_id=e.id,
        ))
    return intervals
