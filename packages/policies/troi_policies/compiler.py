"""Compile policy layers into one deterministic, immutable effective policy.

Layer order: base -> industry -> task -> channel -> tenant. ``extends`` pulls in further layers explicitly.

Merge semantics
---------------
* objects merge key by key (deep); scalars are overridden by the later layer
* ``rules``, ``effects`` and ``flags`` merge by ``id``: a later layer replaces an entry in place, appends a new one,
  or removes it with ``{"id": ..., "$remove": true}``
* ``taxonomy.labels`` is the union; ``taxonomy.precedence`` is overridden when supplied

Validation rejects: schema violations, cycles in ``extends``, ambiguous scopes (two layers of the same kind that
match equally), unknown fact references, unknown operators, unsafe keys (no code, SQL, templates or URLs), labels
outside the taxonomy, unreachable rules, invalid units or amounts, and modelled amounts without estimate metadata.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import jsonschema
import yaml
from troi_domain import predicates
from troi_domain.facts import validate_fact_spec
from troi_domain.pricing import validate_price_rule

from .schema import POLICY_SCHEMA, UNSAFE_KEYS

KIND_ORDER = {"base": 0, "industry": 1, "task": 2, "channel": 3, "tenant": 4}
SCOPE_KEY = {"base": None, "industry": "industry", "task": "task_type", "channel": "channel", "tenant": "tenant"}
MERGE_BY_ID = ("rules", "effects", "flags")
MAX_DOC_BYTES = 512 * 1024


class PolicyError(ValueError):
    def __init__(self, errors: Sequence[str] | str):
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class Scope:
    task_type: str
    channel: str | None = None
    industry: str | None = None
    tenant: str | None = None


@dataclass
class Diagnostic:
    path: str
    message: str
    severity: str = "error"

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "message": self.message, "severity": self.severity}


@dataclass
class CompiledPolicy:
    content: dict[str, Any]
    digest: str
    layers: list[str]
    warnings: list[str] = field(default_factory=list)


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest_of(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def parse_document(text: str, fmt: str = "json") -> dict[str, Any]:
    """Safely parse JSON or YAML (``yaml.safe_load``: no tags, no object construction)."""
    if len(text.encode("utf-8")) > MAX_DOC_BYTES:
        raise PolicyError(f"document exceeds {MAX_DOC_BYTES} bytes")
    try:
        doc = yaml.safe_load(text) if fmt in {"yaml", "yml"} else json.loads(text)
    except (yaml.YAMLError, json.JSONDecodeError) as exc:
        raise PolicyError(f"could not parse {fmt}: {exc}") from exc
    if not isinstance(doc, dict):
        raise PolicyError("policy document must be an object")
    return doc


def _unsafe_paths(node: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(node, Mapping):
        for key, value in node.items():
            sub = f"{path}.{key}" if path else str(key)
            if sub == "meta":
                continue
            if str(key).lower() in UNSAFE_KEYS:
                found.append(sub)
            found.extend(_unsafe_paths(value, sub))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            found.extend(_unsafe_paths(item, f"{path}[{i}]"))
    return found


def validate_layer(doc: Mapping[str, Any]) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    validator = jsonschema.Draft202012Validator(POLICY_SCHEMA)
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in err.absolute_path) or "(root)"
        diags.append(Diagnostic(path, err.message))
    for path in _unsafe_paths(doc):
        diags.append(Diagnostic(path, "executable or remote content is not allowed in policies"))
    kind = doc.get("kind")
    scope = doc.get("scope") or {}
    if kind in SCOPE_KEY and SCOPE_KEY[kind] and not scope.get(SCOPE_KEY[kind]):
        diags.append(Diagnostic("scope", f"a {kind} layer must set scope.{SCOPE_KEY[kind]}"))
    for key in ("valid_from", "valid_to"):
        if doc.get(key):
            try:
                _ts(doc[key])
            except ValueError:
                diags.append(Diagnostic(key, "expected an ISO-8601 timestamp with timezone"))
    return diags


def _ts(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("timezone required")
    return value


def _merge_by_id(base: list[dict[str, Any]], overlay: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [copy.deepcopy(item) for item in base]
    index = {item["id"]: i for i, item in enumerate(out)}
    for item in overlay:
        if item.get("$remove"):
            if item["id"] in index:
                out = [x for x in out if x["id"] != item["id"]]
                index = {x["id"]: i for i, x in enumerate(out)}
            continue
        if item["id"] in index:
            out[index[item["id"]]] = copy.deepcopy(item)
        else:
            index[item["id"]] = len(out)
            out.append(copy.deepcopy(item))
    return out


def _deep_merge(base: dict[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in overlay.items():
        if key in MERGE_BY_ID:
            out[key] = _merge_by_id(out.get(key, []), value)
        elif key == "taxonomy":
            tax = out.setdefault("taxonomy", {})
            labels = list(tax.get("labels", []))
            labels += [lab for lab in value.get("labels", []) if lab not in labels]
            tax["labels"] = labels
            if "precedence" in value:
                tax["precedence"] = list(value["precedence"])
        elif isinstance(value, Mapping) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _matches(doc: Mapping[str, Any], scope: Scope) -> bool:
    kind = doc["kind"]
    key = SCOPE_KEY[kind]
    if key is None:
        return True
    wanted = getattr(scope, key)
    return wanted is not None and (doc.get("scope") or {}).get(key) == wanted


def _valid_at(doc: Mapping[str, Any], at: datetime | None) -> bool:
    if at is None:
        return True
    start = _ts(doc["valid_from"]) if doc.get("valid_from") else None
    end = _ts(doc["valid_to"]) if doc.get("valid_to") else None
    return (start is None or start <= at) and (end is None or at < end)


def select_layers(candidates: Iterable[Mapping[str, Any]], scope: Scope, at: datetime | None = None
                  ) -> list[Mapping[str, Any]]:
    """Choose one layer per kind that matches ``scope`` at ``at``; follow ``extends``; reject ambiguity/cycles."""
    pool = [c for c in candidates if _valid_at(c, at)]
    by_id: dict[str, Mapping[str, Any]] = {}
    for doc in pool:
        if doc["id"] in by_id:
            raise PolicyError(f"ambiguous: several active releases of {doc['id']} at {at}")
        by_id[doc["id"]] = doc
    chosen: dict[str, Mapping[str, Any]] = {}
    for kind in KIND_ORDER:
        matching = [d for d in pool if d["kind"] == kind and _matches(d, scope)]
        if kind == "base":
            matching = [d for d in matching if not any(d["id"] in (o.get("extends") or []) for o in pool)] or matching
        if len(matching) > 1:
            if kind == "base":
                matching = sorted(matching, key=lambda d: d["id"])[:1]
            else:
                raise PolicyError(f"ambiguous scope: {len(matching)} {kind} layers match {scope}: "
                                  f"{sorted(d['id'] for d in matching)}")
        if matching:
            chosen[matching[0]["id"]] = matching[0]
    ordered: list[Mapping[str, Any]] = []
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(doc: Mapping[str, Any]) -> None:
        if doc["id"] in done:
            return
        if doc["id"] in visiting:
            raise PolicyError(f"cycle in extends at {doc['id']}")
        visiting.add(doc["id"])
        for parent in doc.get("extends") or []:
            if parent not in by_id:
                raise PolicyError(f"{doc['id']} extends unknown policy {parent}")
            visit(by_id[parent])
        visiting.discard(doc["id"])
        done.add(doc["id"])
        ordered.append(doc)

    for doc in sorted(chosen.values(), key=lambda d: KIND_ORDER[d["kind"]]):
        visit(doc)
    if not any(d["kind"] == "task" for d in ordered):
        raise PolicyError(f"no task policy for task_type {scope.task_type!r}")
    return ordered


def compile_layers(layers: Sequence[Mapping[str, Any]], *, rate_card_ids: set[str] | None = None,
                   labour_roles: set[str] | None = None) -> CompiledPolicy:
    errors: list[str] = []
    for doc in layers:
        errors.extend(f"{doc.get('id', '?')}: {d.path}: {d.message}" for d in validate_layer(doc))
    if errors:
        raise PolicyError(errors)
    effective: dict[str, Any] = {}
    for doc in layers:
        body = {k: v for k, v in doc.items() if k not in {"id", "version", "kind", "extends", "scope", "valid_from",
                                                          "valid_to", "meta", "fixtures"}}
        effective = _deep_merge(effective, body)
    task = next(d for d in reversed(layers) if d["kind"] == "task")
    top = layers[-1]
    effective["id"] = task["id"] if top["kind"] in {"task"} else f"{task['id']}+{top['id']}"
    effective["version"] = "+".join(f"{d['id']}@{d['version']}" for d in layers if d["kind"] != "base") or task["version"]
    effective["layers"] = [f"{d['id']}@{d['version']}" for d in layers]
    effective.setdefault("currency", "USD")
    effective.setdefault("rounding", {"scale": 2, "mode": "half_up"})
    warnings = semantic_errors(effective, rate_card_ids=rate_card_ids, labour_roles=labour_roles)
    hard = [w for w in warnings if not w.startswith("warning:")]
    if hard:
        raise PolicyError(hard)
    content = {k: v for k, v in effective.items() if k != "digest"}
    digest = digest_of(content)
    content["digest"] = digest
    return CompiledPolicy(content=content, digest=digest, layers=effective["layers"],
                          warnings=[w for w in warnings if w.startswith("warning:")])


def semantic_errors(policy: Mapping[str, Any], *, rate_card_ids: set[str] | None = None,
                    labour_roles: set[str] | None = None) -> list[str]:
    errors: list[str] = []
    facts = policy.get("facts", {})
    for name, spec in facts.items():
        errors.extend(validate_fact_spec(name, spec))
    known = set(facts) | {"_label"}
    taxonomy = policy.get("taxonomy", {})
    labels = set(taxonomy.get("labels", []))
    precedence = taxonomy.get("precedence", [])
    if not labels:
        errors.append("taxonomy.labels: at least one outcome label is required")
    for lab in precedence:
        if lab not in labels:
            errors.append(f"taxonomy.precedence: {lab!r} is not a declared label")
    seen_when: dict[str, str] = {}
    for i, rule in enumerate(policy.get("rules", [])):
        where = f"rules[{i}] ({rule.get('id')})"
        if "label" not in rule or "when" not in rule:
            errors.append(f"{where}: needs label and when")
            continue
        if rule["label"] not in labels:
            errors.append(f"{where}: label {rule['label']!r} is not in the taxonomy")
        elif precedence and rule["label"] not in precedence:
            errors.append(f"{where}: label {rule['label']!r} has no precedence position")
        sub, _ = predicates.validate(rule["when"], known, path=f"{where}.when")
        errors.extend(sub)
        sig = canonical_json(rule["when"])
        if sig in seen_when:
            errors.append(f"{where}: unreachable; same condition as rule {seen_when[sig]}")
        seen_when.setdefault(sig, rule["id"])
    for i, flag in enumerate(policy.get("flags", [])):
        sub, _ = predicates.validate(flag.get("when"), known, path=f"flags[{i}].when")
        errors.extend(sub)
    for name in policy.get("conflict_facts", []):
        if name not in known:
            errors.append(f"conflict_facts: unknown fact {name!r}")
    for name in policy.get("pending", {}).get("wait_while", []):
        if name not in known:
            errors.append(f"pending.wait_while: unknown fact {name!r}")
    if "max_wait" in policy.get("pending", {}):
        try:
            predicates.parse_duration(policy["pending"]["max_wait"])
        except (ValueError, TypeError):
            errors.append("pending.max_wait: expected an ISO-8601 duration such as P7D")
    for i, eff in enumerate(policy.get("effects", [])):
        where = f"effects[{i}] ({eff.get('id')})"
        for lab in eff.get("labels", []) + ([eff["label"]] if "label" in eff else []):
            if lab not in labels:
                errors.append(f"{where}: label {lab!r} is not in the taxonomy")
        if "when" in eff:
            sub, _ = predicates.validate(eff["when"], known, path=f"{where}.when")
            errors.extend(sub)
        sources = [k for k in ("amount", "amount_from") if k in eff]
        if len(sources) != 1:
            errors.append(f"{where}: exactly one of amount or amount_from is required")
        if "amount" in eff:
            try:
                value = Decimal(eff["amount"])
                if not value.is_finite() or value < 0:
                    raise InvalidOperation
            except InvalidOperation:
                errors.append(f"{where}: amount must be a nonnegative decimal string")
        for key in ("amount_from", "actual_from", "reversed_by"):
            if key in eff:
                spec = {"op": "latest", **eff[key]} if key == "reversed_by" else {"op": "sum", **eff[key]}
                errors.extend(validate_fact_spec(f"{eff.get('id')}.{key}", spec))
        if eff.get("basis") == "modelled" and "amount" in eff:
            est = eff.get("estimate") or {}
            missing = [k for k in ("rationale", "owner", "evidence_period", "bounds", "expires") if not est.get(k)]
            if missing:
                errors.append(f"{where}: modelled amount requires estimate fields {missing}")
            elif len(est["bounds"]) == 2:
                try:
                    lo, hi, amt = Decimal(est["bounds"][0]), Decimal(est["bounds"][1]), Decimal(eff["amount"])
                    if not lo <= amt <= hi:
                        errors.append(f"{where}: amount {amt} outside estimate bounds [{lo}, {hi}]")
                except InvalidOperation:
                    errors.append(f"{where}: estimate bounds must be decimal strings")
        if eff.get("basis") == "observed" and "amount" in eff:
            errors.append(f"{where}: an observed amount must come from evidence (amount_from), not a constant")
    if rate_card_ids is not None:
        for ref in policy.get("rate_cards", []):
            if ref not in rate_card_ids:
                errors.append(f"rate_cards: unknown rate card reference {ref!r}")
    if labour_roles is not None:
        for role in policy.get("labour_roles", []):
            if role not in labour_roles:
                errors.append(f"labour_roles: no rate configured for role {role!r}")
    review = policy.get("review", {})
    for key in ("exposure_threshold", "random_audit_rate"):
        if key in review:
            try:
                Decimal(review[key])
            except InvalidOperation:
                errors.append(f"review.{key}: must be a decimal string")
    return errors


def validate_rate_card(doc: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in ("id", "version", "currency", "effective_from", "items"):
        if key not in doc:
            errors.append(f"rate card: missing {key}")
    for unit, rule in (doc.get("items") or {}).items():
        errors.extend(validate_price_rule(unit, rule))
    return errors


def diff_documents(old: Mapping[str, Any], new: Mapping[str, Any], path: str = "") -> list[dict[str, Any]]:
    """Structural diff for the policy studio (added/removed/changed leaf paths)."""
    changes: list[dict[str, Any]] = []
    if isinstance(old, Mapping) and isinstance(new, Mapping):
        for key in sorted(set(old) | set(new)):
            sub = f"{path}.{key}" if path else str(key)
            if key not in old:
                changes.append({"path": sub, "change": "added", "new": new[key]})
            elif key not in new:
                changes.append({"path": sub, "change": "removed", "old": old[key]})
            else:
                changes.extend(diff_documents(old[key], new[key], sub))
    elif isinstance(old, list) and isinstance(new, list) and all(isinstance(x, Mapping) and "id" in x for x in old + new):
        o = {x["id"]: x for x in old}
        n = {x["id"]: x for x in new}
        for key in sorted(set(o) | set(n)):
            sub = f"{path}[{key}]"
            if key not in o:
                changes.append({"path": sub, "change": "added", "new": n[key]})
            elif key not in n:
                changes.append({"path": sub, "change": "removed", "old": o[key]})
            else:
                changes.extend(diff_documents(o[key], n[key], sub))
    elif old != new:
        changes.append({"path": path, "change": "changed", "old": old, "new": new})
    return changes


def is_monetary_change(changes: Sequence[Mapping[str, Any]]) -> bool:
    monetary_roots = ("effects", "rate_cards", "currency", "rounding", "labour_roles", "cost")
    return any(c["path"].split(".")[0].split("[")[0] in monetary_roots for c in changes)


def windows_overlap(a_from: str | None, a_to: str | None, b_from: str | None, b_to: str | None) -> bool:
    floor = datetime.min.replace(tzinfo=UTC)
    lo_a = _ts(a_from) if a_from else floor
    lo_b = _ts(b_from) if b_from else floor
    hi_a = _ts(a_to) if a_to else None
    hi_b = _ts(b_to) if b_to else None
    return (hi_b is None or lo_a < hi_b) and (hi_a is None or lo_b < hi_a)
