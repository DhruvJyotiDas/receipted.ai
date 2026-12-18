"""Build ingestion envelopes and give them stable idempotency identities.

The server de-duplicates on (source, id). An event sent twice with the same id and payload is acknowledged as
``duplicate`` with the original receipt; the same id with a different payload is a ``conflict``. Supplying your own
stable ``id`` (the source system's event id) is best. When you omit it, the SDK derives one from the event's content,
so a retry or a process restart re-sends the same id. Two genuinely distinct events with identical content would then
collapse into one, so pass ``id`` whenever the source has one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

ACTOR_TYPES = frozenset({"customer", "ai", "human", "system"})
TRUST_TIERS = frozenset({"authoritative", "reported", "derived"})
RELATIONS = frozenset({"creates", "acts_on", "asserts", "concerns", "subject"})


class EventError(ValueError):
    """An event cannot be sent as built (checked locally before any request)."""


def _plain(node: Any, path: str) -> Any:
    """Convert Decimals to strings and reject floats, which the server refuses for money safety."""
    if isinstance(node, bool) or node is None or isinstance(node, (int, str)):
        return node
    if isinstance(node, float):
        raise EventError(f"{path}: floats are not accepted; pass a decimal string or Decimal (e.g. '40.00')")
    if isinstance(node, Decimal):
        if not node.is_finite():
            raise EventError(f"{path}: decimal must be finite")
        return format(node, "f")
    if isinstance(node, datetime):
        return _iso(node, path)
    if isinstance(node, Mapping):
        return {str(k): _plain(v, f"{path}.{k}") for k, v in node.items()}
    if isinstance(node, (list, tuple)):
        return [_plain(v, f"{path}[{i}]") for i, v in enumerate(node)]
    raise EventError(f"{path}: unsupported value of type {type(node).__name__}")


def _iso(value: datetime | str, path: str) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise EventError(f"{path}: datetime must be timezone-aware")
        return value.isoformat()
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise EventError(f"{path}: not an ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise EventError(f"{path}: timestamp must include a timezone offset")
    return str(value)


def content_id(event: Mapping[str, Any]) -> str:
    """Deterministic id from everything except ``id`` and ``idempotency_key``."""
    body = {k: v for k, v in event.items() if k not in {"id", "idempotency_key"}}
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sdk-" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:40]


def make_event(
    *,
    source: str,
    type: str,  # noqa: A002 - mirrors the envelope field name
    time: datetime | str,
    data: Mapping[str, Any] | None = None,
    id: str | None = None,  # noqa: A002
    journey: str | None = None,
    transaction: str | None = None,
    attempt: str | None = None,
    trace_id: str | None = None,
    sequence: int | None = None,
    objects: Iterable[tuple[str, str, str] | Mapping[str, str]] = (),
    actor_type: str | None = None,
    actor_ref: str | None = None,
    actor_role: str | None = None,
    channel: str | None = None,
    team: str | None = None,
    trust: str | None = None,
    final: bool | None = None,
    subject: str | None = None,
    evidence_uri: str | None = None,
) -> dict[str, Any]:
    """Return one envelope ready for :meth:`TroiClient.send_events`.

    ``actor_ref`` must be a pseudonym, never a name, email or employee number. Keep raw audio, payment credentials
    and free-text medical notes out of ``data``.
    """
    if not source or not type:
        raise EventError("source and type are required")
    if actor_type is not None and actor_type not in ACTOR_TYPES:
        raise EventError(f"actor_type must be one of {sorted(ACTOR_TYPES)}")
    if trust is not None and trust not in TRUST_TIERS:
        raise EventError(f"trust must be one of {sorted(TRUST_TIERS)}")
    if sequence is not None and (not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0):
        raise EventError("sequence must be a nonnegative integer")
    event: dict[str, Any] = {"source": source, "type": type, "time": _iso(time, "time")}
    objs = []
    for i, obj in enumerate(objects):
        o = dict(obj) if isinstance(obj, Mapping) else {"type": obj[0], "id": obj[1], "relation": obj[2]}
        if o.get("relation", "concerns") not in RELATIONS:
            raise EventError(f"objects[{i}].relation must be one of {sorted(RELATIONS)}")
        objs.append(o)
    if objs:
        event["objects"] = objs
    correlation = {k: v for k, v in (("journey", journey), ("transaction", transaction), ("attempt", attempt),
                                     ("trace_id", trace_id)) if v is not None}
    if correlation:
        event["correlation"] = correlation
    actor = {k: v for k, v in (("type", actor_type), ("ref", actor_ref), ("role", actor_role)) if v is not None}
    if actor:
        event["actor"] = actor
    for key, value in (("sequence", sequence), ("channel", channel), ("team", team), ("subject", subject)):
        if value is not None:
            event[key] = value
    evidence = {k: v for k, v in (("trust", trust), ("final", final), ("uri", evidence_uri)) if v is not None}
    if evidence:
        event["evidence"] = evidence
    event["data"] = _plain(dict(data or {}), "data")
    amounts = [k for k in ("amount", "requested_amount") if k in event["data"]]
    if amounts and "currency" not in event["data"]:
        raise EventError(f"data.{amounts[0]} needs data.currency")
    event["id"] = id or content_id(event)
    return event


def prepare(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Copy events, check them for floats and give every event an id (content-derived when missing)."""
    out = []
    for i, raw in enumerate(events):
        if not isinstance(raw, Mapping):
            raise EventError(f"events[{i}] must be an object")
        event = _plain(dict(raw), f"events[{i}]")
        if not event.get("source") or not event.get("type") or not event.get("time"):
            raise EventError(f"events[{i}]: source, type and time are required")
        if not event.get("id"):
            event["id"] = content_id(event)
        out.append(event)
    return out
