"""Bounded, typed predicate evaluation.

Policies never contain code. A predicate is a small JSON tree::

    {"all": [ {"fact": "contradicted", "op": "is_true"},
              {"not": {"fact": "feed_healthy", "op": "is_false"}} ]}

Leaves compare one named fact with a literal. The tree depth and node count are bounded at validation time, and
evaluation is a straightforward walk with no loops over user-controlled sizes beyond the tree itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_DEPTH = 8
MAX_NODES = 200

LEAF_OPS = {
    "eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte",
    "is_true", "is_false", "is_missing", "is_present",
    "duration_gte", "duration_lt", "count_gte", "count_lt", "contains",
}
NO_VALUE_OPS = {"is_true", "is_false", "is_missing", "is_present"}
_DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


class PredicateError(ValueError):
    pass


def parse_duration(text: str) -> timedelta:
    match = _DURATION.match(text or "")
    if not match or text in ("P", "PT"):
        raise PredicateError(f"invalid ISO-8601 duration {text!r}")
    d, h, m, s = (int(x) if x else 0 for x in match.groups())
    return timedelta(days=d, hours=h, minutes=m, seconds=s)


def validate(node: Any, known_facts: set[str], *, path: str = "when", depth: int = 0) -> tuple[list[str], int]:
    """Return (errors, node_count)."""
    errors: list[str] = []
    if depth > MAX_DEPTH:
        return [f"{path}: predicate nesting deeper than {MAX_DEPTH}"], 1
    if not isinstance(node, Mapping):
        return [f"{path}: predicate must be an object"], 1
    combinators = [k for k in ("all", "any", "not") if k in node]
    if combinators:
        if len(node) != 1:
            return [f"{path}: a combinator node must contain only {combinators[0]!r}"], 1
        key = combinators[0]
        count = 1
        if key == "not":
            sub_errors, sub_count = validate(node["not"], known_facts, path=f"{path}.not", depth=depth + 1)
            return sub_errors, count + sub_count
        children = node[key]
        if not isinstance(children, list) or not children:
            return [f"{path}.{key}: expected a non-empty list"], 1
        for i, child in enumerate(children):
            sub_errors, sub_count = validate(child, known_facts, path=f"{path}.{key}[{i}]", depth=depth + 1)
            errors.extend(sub_errors)
            count += sub_count
        if count > MAX_NODES:
            errors.append(f"{path}: predicate exceeds {MAX_NODES} nodes")
        return errors, count
    allowed = {"fact", "op", "value"}
    extra = set(node) - allowed
    if extra:
        errors.append(f"{path}: unknown predicate keys {sorted(extra)}")
    fact, op = node.get("fact"), node.get("op")
    if not isinstance(fact, str):
        errors.append(f"{path}: leaf needs a fact name")
    elif fact not in known_facts:
        errors.append(f"{path}: unknown fact reference {fact!r}")
    if op not in LEAF_OPS:
        errors.append(f"{path}: unsupported operator {op!r}")
    elif op in NO_VALUE_OPS and "value" in node:
        errors.append(f"{path}: operator {op} takes no value")
    elif op not in NO_VALUE_OPS and "value" not in node:
        errors.append(f"{path}: operator {op} needs a value")
    elif op in {"in", "not_in"} and not isinstance(node.get("value"), list):
        errors.append(f"{path}: operator {op} needs a list value")
    elif op in {"duration_gte", "duration_lt"}:
        try:
            parse_duration(node.get("value"))
        except PredicateError as exc:
            errors.append(f"{path}: {exc}")
    return errors, 1


def facts_used(node: Any) -> set[str]:
    if not isinstance(node, Mapping):
        return set()
    for key in ("all", "any"):
        if key in node:
            return set().union(*(facts_used(c) for c in node[key]))
    if "not" in node:
        return facts_used(node["not"])
    return {node["fact"]} if isinstance(node.get("fact"), str) else set()


def _num(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, Decimal)):
        return Decimal(value)
    if isinstance(value, str):
        try:
            number = Decimal(value)
        except InvalidOperation:
            return None
        return number if number.is_finite() else None
    return None


def _eq(a: Any, b: Any) -> bool:
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return na == nb
    return a == b


def evaluate(node: Mapping[str, Any], facts: Mapping[str, Any]) -> bool:
    if "all" in node:
        return all(evaluate(c, facts) for c in node["all"])
    if "any" in node:
        return any(evaluate(c, facts) for c in node["any"])
    if "not" in node:
        return not evaluate(node["not"], facts)
    value = facts.get(node["fact"])
    op = node["op"]
    target = node.get("value")
    if op == "is_missing":
        return value is None
    if op == "is_present":
        return value is not None
    if op == "is_true":
        return value is True
    if op == "is_false":
        return value is False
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
    if op == "contains":
        return isinstance(value, (list, tuple, set, str)) and target in value
    if op in {"gt", "gte", "lt", "lte", "count_gte", "count_lt"}:
        a, b = _num(value), _num(target)
        if a is None or b is None:
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b, "count_gte": a >= b, "count_lt": a < b}[op]
    if op in {"duration_gte", "duration_lt"}:
        if not isinstance(value, timedelta):
            return False
        limit = parse_duration(target)
        return value >= limit if op == "duration_gte" else value < limit
    raise PredicateError(f"unsupported operator {op!r}")
