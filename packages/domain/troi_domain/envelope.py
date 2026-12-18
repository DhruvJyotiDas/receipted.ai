"""Versioned event envelope (inspired by CloudEvents 1.0) and canonical normalization.

The tenant is never taken from the payload: it comes from authentication. ``received_at``, the payload digest and
the normalization version are added server-side. The digest covers the normalized content that defines the event's
meaning (not ``received_at``), so an identical redelivery hashes identically and a changed payload under the same
identity is detected as a conflict.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from .model import Event, ObjectRef

NORMALIZATION_VERSION = 1
MAX_PAYLOAD_BYTES = 64 * 1024
ACTOR_TYPES = {"customer", "ai", "human", "system"}
TRUST_TIERS = {"derived": 1, "reported": 2, "authoritative": 3}
RELATIONS = {"creates", "acts_on", "asserts", "subject", "concerns", "pays", "corrects", "supersedes"}
SUPPORTED_SCHEMA_VERSIONS = {1}


class EnvelopeError(ValueError):
    def __init__(self, code: str, message: str, field: str | None = None):
        super().__init__(message)
        self.code = code
        self.field = field


def _parse_time(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise EnvelopeError("invalid_time", f"{field} must be an ISO-8601 string", field)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise EnvelopeError("invalid_time", f"{field}: {value!r} is not ISO-8601", field) from exc
    if parsed.tzinfo is None:
        raise EnvelopeError("missing_timezone", f"{field} must include a timezone offset", field)
    return parsed.astimezone(UTC)


def _str(value: Any, field: str, *, required: bool = False, max_len: int = 200) -> str | None:
    if value is None:
        if required:
            raise EnvelopeError("missing_field", f"{field} is required", field)
        return None
    if not isinstance(value, str) or not value.strip():
        raise EnvelopeError("invalid_field", f"{field} must be a non-empty string", field)
    if len(value) > max_len:
        raise EnvelopeError("invalid_field", f"{field} exceeds {max_len} characters", field)
    return value


def _no_floats(node: Any, path: str = "data") -> None:
    if isinstance(node, float):
        raise EnvelopeError("float_amount", f"{path}: send numbers as decimal strings or integers, not floats", path)
    if isinstance(node, Mapping):
        for k, v in node.items():
            _no_floats(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _no_floats(v, f"{path}[{i}]")


@dataclass(frozen=True)
class SourcePolicy:
    """What a credential's source is allowed to assert."""

    name: str
    max_trust: str = "reported"
    allowed_types: frozenset[str] | None = None  # None = any
    aliases: Mapping[str, str] | None = None


def canonical(raw: Mapping[str, Any], source: SourcePolicy | None = None) -> dict[str, Any]:
    """Validate and normalize an envelope; returns the canonical dict (without received_at)."""
    if not isinstance(raw, Mapping):
        raise EnvelopeError("invalid_envelope", "event must be an object")
    size = len(json.dumps(raw, default=str))
    if size > MAX_PAYLOAD_BYTES:
        raise EnvelopeError("payload_too_large", f"event is {size} bytes; limit is {MAX_PAYLOAD_BYTES}")
    if raw.get("specversion", "1.0") != "1.0":
        raise EnvelopeError("unsupported_specversion", "specversion must be 1.0", "specversion")
    schema_version = raw.get("schema_version", 1)
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise EnvelopeError("unsupported_schema", f"schema_version {schema_version!r} is not supported", "schema_version")
    source_name = _str(raw.get("source"), "source", required=True)
    if source is not None and source_name != source.name:
        raise EnvelopeError("source_not_permitted", f"credential may not submit events for source {source_name!r}", "source")
    event_type = _str(raw.get("type"), "type", required=True, max_len=120)
    if source is not None and source.aliases and event_type in source.aliases:
        event_type = source.aliases[event_type]
    if source is not None and source.allowed_types is not None and event_type not in source.allowed_types:
        raise EnvelopeError("type_not_permitted", f"source may not submit {event_type!r}", "type")
    data = raw.get("data") or {}
    if not isinstance(data, Mapping):
        raise EnvelopeError("invalid_field", "data must be an object", "data")
    _no_floats(data)
    for money_field in ("amount", "requested_amount"):
        if money_field in data:
            try:
                value = Decimal(str(data[money_field]))
            except Exception as exc:  # noqa: BLE001 - normalize any parse failure into a typed error
                raise EnvelopeError("invalid_amount", f"data.{money_field} is not a decimal", f"data.{money_field}") from exc
            if not value.is_finite() or value < 0:
                raise EnvelopeError("invalid_amount", f"data.{money_field} must be finite and nonnegative", f"data.{money_field}")
            if "currency" not in data:
                raise EnvelopeError("missing_currency", f"data.{money_field} requires data.currency", "data.currency")
    if "currency" in data:
        cur = data["currency"]
        if not (isinstance(cur, str) and len(cur) == 3 and cur.isalpha() and cur.isupper()):
            raise EnvelopeError("invalid_currency", "data.currency must be an ISO 4217 code", "data.currency")
    objects = []
    for i, obj in enumerate(raw.get("objects") or []):
        if not isinstance(obj, Mapping):
            raise EnvelopeError("invalid_field", f"objects[{i}] must be an object", f"objects[{i}]")
        rel = obj.get("relation", "concerns")
        if rel not in RELATIONS:
            raise EnvelopeError("invalid_relation", f"objects[{i}].relation must be one of {sorted(RELATIONS)}", f"objects[{i}]")
        objects.append({"type": _str(obj.get("type"), f"objects[{i}].type", required=True, max_len=60),
                        "id": _str(obj.get("id"), f"objects[{i}].id", required=True), "relation": rel})
    corr = raw.get("correlation") or {}
    actor = raw.get("actor") or {}
    if actor.get("type") is not None and actor["type"] not in ACTOR_TYPES:
        raise EnvelopeError("invalid_actor", f"actor.type must be one of {sorted(ACTOR_TYPES)}", "actor.type")
    evidence = raw.get("evidence") or {}
    trust = evidence.get("trust", "reported")
    if trust not in TRUST_TIERS:
        raise EnvelopeError("invalid_trust", f"evidence.trust must be one of {sorted(TRUST_TIERS)}", "evidence.trust")
    clamped = False
    if source is not None and TRUST_TIERS[trust] > TRUST_TIERS[source.max_trust]:
        trust, clamped = source.max_trust, True
    seq = raw.get("sequence")
    if seq is not None and (not isinstance(seq, int) or isinstance(seq, bool) or seq < 0):
        raise EnvelopeError("invalid_field", "sequence must be a nonnegative integer", "sequence")
    occurred = _parse_time(raw.get("time"), "time")
    return {
        "specversion": "1.0",
        "schema_version": schema_version,
        "normalization_version": NORMALIZATION_VERSION,
        "source": source_name,
        "source_event_id": _str(raw.get("id"), "id", required=True),
        "type": event_type,
        "occurred_at": occurred.isoformat(),
        "sequence": seq,
        "subject": _str(raw.get("subject"), "subject"),
        "objects": objects,
        "journey_ref": _str(corr.get("journey"), "correlation.journey"),
        "transaction_ref": _str(corr.get("transaction"), "correlation.transaction"),
        "attempt_ref": _str(corr.get("attempt"), "correlation.attempt"),
        "trace_ref": _str(corr.get("trace_id"), "correlation.trace_id"),
        "actor_type": actor.get("type"),
        "actor_ref": _str(actor.get("ref"), "actor.ref"),
        "actor_role": _str(actor.get("role"), "actor.role"),
        "channel": _str(raw.get("channel"), "channel", max_len=60),
        "team": _str(raw.get("team"), "team", max_len=60),
        "trust": trust,
        "trust_clamped": clamped,
        "final": bool(evidence.get("final", False)),
        "evidence_uri": _str(evidence.get("uri"), "evidence.uri", max_len=500),
        "idempotency_key": _str(raw.get("idempotency_key"), "idempotency_key"),
        "data": dict(data),
    }


def digest(canonical_event: Mapping[str, Any]) -> str:
    content = {k: v for k, v in canonical_event.items() if k not in {"trust_clamped"}}
    blob = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def to_event(c: Mapping[str, Any], *, event_id: str, received_at: datetime, journey: str | None,
             transaction: str | None) -> Event:
    return Event(
        id=event_id, source=c["source"], source_event_id=c["source_event_id"], type=c["type"],
        occurred_at=datetime.fromisoformat(c["occurred_at"]), received_at=received_at, data=c.get("data") or {},
        transaction=transaction, journey=journey, attempt=c.get("attempt_ref"), sequence=c.get("sequence"),
        objects=tuple(ObjectRef(o["type"], o["id"], o.get("relation", "concerns")) for o in c.get("objects", [])),
        actor_type=c.get("actor_type"), actor_ref=c.get("actor_ref"), actor_role=c.get("actor_role"),
        channel=c.get("channel"), team=c.get("team"), trust=c.get("trust", "reported"), final=bool(c.get("final")),
        trace_ref=c.get("trace_ref"), digest=c.get("digest", ""),
    )
