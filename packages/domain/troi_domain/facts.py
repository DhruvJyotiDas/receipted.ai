"""Generic fact operators that derive typed facts for one transaction from raw evidence.

Each policy fact is ``{"op": <operator>, ...params}``. Operators know nothing about industries; a pack composes
them. All operators return ``FactValue(value, evidence_ids, detail)``. A value of ``None`` means unknown.

Scopes for event selection:

* ``transaction`` - events correlated to the transaction
* ``linked``      - transaction events plus evidence about business objects the transaction created, acted on or
                    asserted about (object-centric linking; ``concerns`` alone does not link)
* ``journey``     - all events in the journey
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from .model import FIELD_ROOTS, Event, EvidenceSet, TransactionInfo
from .predicates import _eq, _num, parse_duration
from .similarity import detect_loop, turns_from_events

DEFAULT_LINK_RELATIONS = frozenset({"creates", "acts_on", "asserts"})
SCOPES = {"transaction", "linked", "journey"}
WHERE_OPS = {"eq", "ne", "in", "not_in", "exists", "missing", "gt", "gte", "lt", "lte"}


@dataclass
class FactValue:
    value: Any
    evidence_ids: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class FactContext:
    tx: TransactionInfo
    evidence: EvidenceSet
    relations: frozenset[str] = DEFAULT_LINK_RELATIONS

    def select(self, spec: Mapping[str, Any], default_scope: str = "transaction") -> list[Event]:
        scope = spec.get("scope", default_scope)
        if scope == "transaction":
            pool = self.evidence.for_transaction(self.tx.key)
        elif scope == "linked":
            pool = self.evidence.linked(self.tx.key, self.relations)
        else:
            pool = self.evidence.journey(self.tx.journey)
        types = spec.get("event")
        if types is not None:
            wanted = set(types if isinstance(types, list) else [types])
            pool = [e for e in pool if e.type in wanted]
        where = spec.get("where") or []
        return [e for e in pool if all(_match(e, cond) for cond in where)]


def _match(event: Event, cond: Mapping[str, Any]) -> bool:
    value = event.get(cond["field"])
    op = cond.get("op", "eq")
    target = cond.get("value")
    if op == "exists":
        return value is not None
    if op == "missing":
        return value is None
    if value is None:
        return op in {"ne", "not_in"}
    if op == "eq":
        return _eq(value, target)
    if op == "ne":
        return not _eq(value, target)
    if op == "in":
        return any(_eq(value, t) for t in target)
    if op == "not_in":
        return not any(_eq(value, t) for t in target)
    a, b = _num(value), _num(target)
    if a is None or b is None:
        return False
    return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]


def _ids(events: Sequence[Event]) -> list[str]:
    return [e.id for e in events]


def op_exists(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    found = ctx.select(spec)
    return FactValue(bool(found), _ids(found))


def op_count(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    found = ctx.select(spec)
    return FactValue(len(found), _ids(found))


def op_latest(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    found = ctx.select(spec)
    if not found:
        return FactValue(None)
    event = found[-1]
    return FactValue(event.get(spec["field"]) if "field" in spec else event.type, [event.id])


def op_first(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    found = ctx.select(spec)
    if not found:
        return FactValue(None)
    event = found[0]
    return FactValue(event.get(spec["field"]) if "field" in spec else event.type, [event.id])


def op_sum(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    found = ctx.select(spec)
    if not found:
        return FactValue(None)
    total = Decimal(0)
    for e in found:
        raw = e.get(spec["field"])
        try:
            total += Decimal(str(raw))
        except (InvalidOperation, TypeError):
            return FactValue(None, _ids(found), {"error": f"non-numeric {spec['field']} on {e.id}"})
    return FactValue(total, _ids(found))


def op_compare(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    left = compute_one(spec["left"], ctx)
    right = compute_one(spec["right"], ctx)
    ids = left.evidence_ids + right.evidence_ids
    if left.value is None or right.value is None:
        return FactValue(None, ids, {"left": left.value, "right": right.value})
    op = spec.get("cmp", "eq")
    if op == "eq":
        result = _eq(left.value, right.value)
    elif op == "ne":
        result = not _eq(left.value, right.value)
    else:
        a, b = _num(left.value), _num(right.value)
        result = None if a is None or b is None else {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    return FactValue(result, ids, {"left": str(left.value), "right": str(right.value)})


def op_value(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    return FactValue(spec.get("value"))


def op_contradiction(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    """An assertion (answer or committed action) contradicted by an authoritative, final record.

    Returns ``True`` with assertion and authority evidence, ``False`` when no assertion is contradicted, or the
    string ``"conflict"`` when authoritative final records disagree about the same object.
    """
    assertion_spec = spec["assertion"]
    claim_field = assertion_spec.get("claim_field", "data.claim")
    object_type = assertion_spec.get("object_type")
    contradicts: Mapping[str, list[str]] = spec["contradicts"]
    confirms: Mapping[str, list[str]] = spec.get("confirms", {})
    authority_types = {t for types in contradicts.values() for t in types} | {
        t for types in confirms.values() for t in types
    }
    require_final = spec.get("require_final", True)
    trust = set(spec.get("trust", ["authoritative"]))
    assertions = ctx.select(assertion_spec, "transaction")
    hits: list[str] = []
    detail: dict[str, Any] = {"checked": []}
    for assertion in assertions:
        claim = assertion.get(claim_field)
        targets = [o for o in assertion.objects if (object_type is None or o.type == object_type)]
        for obj in targets:
            records = [
                e for e in ctx.evidence.events
                if e.type in authority_types and e.trust in trust and (e.final or not require_final)
                and any(o.key == obj.key for o in e.objects)
            ]
            bad = [e for e in records if e.type in contradicts.get(str(claim), [])]
            good = [e for e in records if e.type in confirms.get(str(claim), [])]
            detail["checked"].append({"assertion": assertion.id, "claim": claim, "object": f"{obj.type}/{obj.id}",
                                      "contradicting": _ids(bad), "confirming": _ids(good)})
            if bad and good:
                return FactValue("conflict", [assertion.id, *_ids(bad), *_ids(good)], detail)
            if bad:
                hits.extend([assertion.id, *_ids(bad)])
    return FactValue(bool(hits), hits, detail)


def op_sequence(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    """True when an event matching ``first`` is not followed by one matching ``not_followed_by``."""
    firsts = ctx.select(spec["first"], spec.get("scope", "transaction"))
    if not firsts:
        return FactValue(False)
    followers = ctx.select(spec["not_followed_by"], spec.get("scope", "transaction"))
    last_first = firsts[-1]
    later = [f for f in followers if f.order_key() > last_first.order_key()]
    if later:
        return FactValue(False, [last_first.id, *_ids(later)], {"recovered": True})
    return FactValue(True, [last_first.id])


def op_repetition(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    events = ctx.select({"event": spec.get("turn_events", ["conversation.turn"])}, spec.get("scope", "transaction"))
    turns = turns_from_events(events, spec)
    if not turns:
        return FactValue(None, [], {"reason": "no turns"})
    result = detect_loop(turns, spec)
    return FactValue(result.looped, result.trigger_turns, result.as_fact())


def op_source_healthy(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    """All named sources are healthy and complete through ``through`` (a fact-free reference time)."""
    sources = spec.get("sources", [])
    healthy = all(ctx.evidence.source_health.get(s, False) for s in sources)
    return FactValue(healthy, [], {"sources": {s: ctx.evidence.source_health.get(s, False) for s in sources}})


def op_deadline(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    """Deadline state: ``answered`` | ``pending`` | ``overdue`` | ``unknown`` (source coverage incomplete).

    ``overdue`` requires the deadline plus grace to have elapsed (injectable clock) *and* every required source to
    be complete through that time. A missing or lagging feed therefore never produces an overdue result.
    """
    starts = ctx.select(spec["start"], "transaction")
    if not starts:
        return FactValue(None, [], {"reason": "no start event"})
    start = starts[0]
    deadline = start.occurred_at + parse_duration(spec["within"])
    due = deadline + parse_duration(spec.get("grace", "PT0S"))
    answers = [a for a in ctx.select(spec["answer"], "transaction") if a.order_key() > start.order_key()]
    on_time = [a for a in answers if a.occurred_at <= due]
    if on_time:
        return FactValue("answered", [start.id, on_time[0].id], {"deadline": deadline.isoformat()})
    if ctx.evidence.now < due:
        return FactValue("pending", [start.id], {"deadline": deadline.isoformat(), "next_check": due.isoformat()})
    sources = spec.get("sources") or sorted({e.source for e in ctx.evidence.for_transaction(ctx.tx.key)})
    lagging = [s for s in sources if not _complete_through(ctx, s, due)]
    if lagging:
        return FactValue("unknown", [start.id], {"deadline": deadline.isoformat(), "lagging_sources": lagging,
                                                 "next_check": (ctx.evidence.now + timedelta(minutes=15)).isoformat()})
    if answers:
        return FactValue("late", [start.id, answers[0].id], {"deadline": deadline.isoformat()})
    return FactValue("overdue", [start.id], {"deadline": deadline.isoformat(), "grace_until": due.isoformat()})


def _complete_through(ctx: FactContext, source: str, at: datetime) -> bool:
    if ctx.evidence.source_health.get(source) is False:
        return False
    mark = ctx.evidence.watermarks.get(source)
    return mark is not None and mark >= at


def op_duration(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    starts = ctx.select(spec["from"], "transaction")
    ends = ctx.select(spec["to"], "transaction")
    if not starts or not ends:
        return FactValue(None)
    return FactValue(ends[-1].occurred_at - starts[0].occurred_at, [starts[0].id, ends[-1].id])


def op_tx_attr(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    attr = spec["attr"]
    if attr not in {"channel", "team", "task_type", "end_reason", "actor_types"}:
        return FactValue(None)
    value = getattr(ctx.tx, attr)
    return FactValue(list(value) if isinstance(value, tuple) else value)


OPERATORS: dict[str, Callable[[Mapping[str, Any], FactContext], FactValue]] = {
    "exists": op_exists,
    "count": op_count,
    "latest": op_latest,
    "first": op_first,
    "sum": op_sum,
    "compare": op_compare,
    "value": op_value,
    "contradiction": op_contradiction,
    "sequence": op_sequence,
    "repetition": op_repetition,
    "source_healthy": op_source_healthy,
    "deadline": op_deadline,
    "duration": op_duration,
    "transaction": op_tx_attr,
}


def compute_one(spec: Mapping[str, Any], ctx: FactContext) -> FactValue:
    return OPERATORS[spec["op"]](spec, ctx)


def compute_facts(specs: Mapping[str, Mapping[str, Any]], ctx: FactContext) -> dict[str, FactValue]:
    return {name: compute_one(spec, ctx) for name, spec in specs.items()}


def validate_fact_spec(name: str, spec: Any, depth: int = 0) -> list[str]:
    """Structural validation of an operator spec (used by the policy compiler)."""
    path = f"facts.{name}"
    if depth > 3:
        return [f"{path}: nesting too deep"]
    if not isinstance(spec, Mapping):
        return [f"{path}: must be an object"]
    op = spec.get("op")
    if op not in OPERATORS:
        return [f"{path}: unknown operator {op!r}; available: {sorted(OPERATORS)}"]
    errors: list[str] = []
    if "scope" in spec and spec["scope"] not in SCOPES:
        errors.append(f"{path}: scope must be one of {sorted(SCOPES)}")

    def check_selector(sel: Any, where: str) -> None:
        if not isinstance(sel, Mapping):
            errors.append(f"{path}.{where}: selector must be an object")
            return
        if "scope" in sel and sel["scope"] not in SCOPES:
            errors.append(f"{path}.{where}: invalid scope")
        for i, cond in enumerate(sel.get("where") or []):
            if not isinstance(cond, Mapping) or not isinstance(cond.get("field"), str):
                errors.append(f"{path}.{where}.where[{i}]: needs a field path")
                continue
            if not cond["field"].startswith(FIELD_ROOTS):
                errors.append(f"{path}.{where}.where[{i}]: unsupported field path {cond['field']!r}")
            if cond.get("op", "eq") not in WHERE_OPS:
                errors.append(f"{path}.{where}.where[{i}]: unsupported operator {cond.get('op')!r}")

    if op in {"exists", "count", "latest", "first", "sum"}:
        check_selector(spec, "selector")
        if op == "sum" and "field" not in spec:
            errors.append(f"{path}: sum needs a field")
    elif op == "compare":
        for side in ("left", "right"):
            errors.extend(validate_fact_spec(f"{name}.{side}", spec.get(side), depth + 1))
        if spec.get("cmp", "eq") not in {"eq", "ne", "gt", "gte", "lt", "lte"}:
            errors.append(f"{path}: invalid cmp")
    elif op == "contradiction":
        check_selector(spec.get("assertion"), "assertion")
        if not isinstance(spec.get("contradicts"), Mapping):
            errors.append(f"{path}: contradiction needs a contradicts map of claim -> authority event types")
    elif op == "sequence":
        check_selector(spec.get("first"), "first")
        check_selector(spec.get("not_followed_by"), "not_followed_by")
    elif op == "deadline":
        check_selector(spec.get("start"), "start")
        check_selector(spec.get("answer"), "answer")
        for key in ("within", "grace"):
            if key in spec:
                try:
                    parse_duration(spec[key])
                except ValueError as exc:
                    errors.append(f"{path}.{key}: {exc}")
        if "within" not in spec:
            errors.append(f"{path}: deadline needs 'within'")
    elif op == "duration":
        check_selector(spec.get("from"), "from")
        check_selector(spec.get("to"), "to")
    elif op == "repetition":
        if int(spec.get("min_repeats", 3)) < 2:
            errors.append(f"{path}: min_repeats must be at least 2")
        if not 0 < float(spec.get("similarity_threshold", 0.72)) <= 1:
            errors.append(f"{path}: similarity_threshold must be in (0, 1]")
        if spec.get("method", "semantic_local") not in {"lexical", "semantic_local"}:
            errors.append(f"{path}: unknown similarity method")
    return errors
