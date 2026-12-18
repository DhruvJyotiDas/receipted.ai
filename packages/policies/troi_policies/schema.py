"""JSON Schema for policy layer documents (draft 2020-12)."""

from __future__ import annotations

from typing import Any

SEMVER = r"^\d+\.\d+\.\d+$"
ID = r"^[a-z0-9][a-z0-9._-]{1,99}$"

PREDICATE: dict[str, Any] = {"type": "object"}  # deep structure validated by troi_domain.predicates.validate

EFFECT = {
    "type": "object",
    "required": ["id", "kind", "basis"],
    "additionalProperties": False,
    "properties": {
        "id": {"type": "string", "pattern": r"^[a-z0-9_]{1,60}$"},
        "$remove": {"type": "boolean"},
        "label": {"type": "string"},
        "labels": {"type": "array", "items": {"type": "string"}},
        "when": PREDICATE,
        "kind": {"enum": ["benefit", "loss"]},
        "basis": {"enum": ["observed", "modelled", "scenario"]},
        "scope": {"enum": ["transaction", "journey"]},
        "amount": {"type": "string", "pattern": r"^\d+(\.\d+)?$"},
        "amount_from": {"type": "object"},
        "actual_from": {"type": "object"},
        "reversed_by": {"type": "object"},
        "excluded_if_cost": {"type": "array", "items": {"enum": ["labour", "direct", "shared", "other"]}},
        "estimate": {
            "type": "object",
            "properties": {
                "rationale": {"type": "string"},
                "owner": {"type": "string"},
                "evidence_period": {"type": "string"},
                "bounds": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2},
                "expires": {"type": "string", "format": "date"},
                "method": {"type": "string"},
            },
        },
        "description": {"type": "string"},
        "attribution_owner": {"type": "string"},
    },
}

RULE = {
    "type": "object",
    "required": ["id"],
    "additionalProperties": False,
    "properties": {
        "id": {"type": "string", "pattern": r"^[a-z0-9_]{1,60}$"},
        "$remove": {"type": "boolean"},
        "label": {"type": "string", "pattern": r"^[a-z][a-z0-9_]{0,39}$"},
        "when": PREDICATE,
        "state": {"enum": ["final", "provisional"]},
        "reason": {"type": "string"},
    },
}

POLICY_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Transaction ROI policy layer",
    "type": "object",
    "required": ["id", "version", "kind"],
    "additionalProperties": False,
    "properties": {
        "id": {"type": "string", "pattern": ID},
        "version": {"type": "string", "pattern": SEMVER},
        "kind": {"enum": ["base", "industry", "task", "channel", "tenant"]},
        "extends": {"type": "array", "items": {"type": "string", "pattern": ID}},
        "scope": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "industry": {"type": ["string", "null"]},
                "task_type": {"type": ["string", "null"]},
                "channel": {"type": ["string", "null"]},
                "tenant": {"type": ["string", "null"]},
            },
        },
        "valid_from": {"type": "string"},
        "valid_to": {"type": ["string", "null"]},
        "meta": {"type": "object"},
        "currency": {"type": "string", "pattern": r"^[A-Z]{3}$"},
        "rounding": {
            "type": "object",
            "properties": {"scale": {"type": "integer", "minimum": 0, "maximum": 6},
                           "mode": {"enum": ["half_up", "half_even", "down"]}},
        },
        "taxonomy": {
            "type": "object",
            "properties": {
                "labels": {"type": "array", "items": {"type": "string"}},
                "precedence": {"type": "array", "items": {"type": "string"}},
            },
        },
        "link_relations": {"type": "array", "items": {"type": "string"}},
        "event_mapping": {
            "type": "object",
            "properties": {"aliases": {"type": "object", "additionalProperties": {"type": "string"}}},
        },
        "boundary": {
            "type": "object",
            "properties": {
                "end_events": {"type": "object", "additionalProperties": {"type": "string"}},
                "transfer_is_routing": {"type": "boolean"},
                "retry_within_attempt": {"type": "boolean"},
            },
        },
        "required_evidence": {"type": "array", "items": {"type": "string"}},
        "facts": {"type": "object", "additionalProperties": {"type": "object"}},
        "rules": {"type": "array", "items": RULE},
        "flags": {"type": "array", "items": {"type": "object", "required": ["id"]}},
        "conflict_facts": {"type": "array", "items": {"type": "string"}},
        "effects": {"type": "array", "items": EFFECT},
        "pending": {"type": "object"},
        "review": {
            "type": "object",
            "properties": {
                "exposure_threshold": {"type": "string"},
                "random_audit_rate": {"type": "string"},
                "route": {"type": "string"},
            },
        },
        "units": {"type": "array", "items": {"type": "string"}},
        "rate_cards": {"type": "array", "items": {"type": "string"}},
        "labour_roles": {"type": "array", "items": {"type": "string"}},
        "timeouts": {"type": "object"},
        "calendars": {"type": "object"},
        "cost": {"type": "object"},
        "attribution": {"type": "object"},
        "fixtures": {"type": "array"},
    },
}

UNSAFE_KEYS = {"expr", "expression", "script", "code", "sql", "eval", "exec", "lambda", "template", "url", "import"}
