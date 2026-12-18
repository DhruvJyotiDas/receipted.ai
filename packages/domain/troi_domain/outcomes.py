"""Outcome decisions: ordered rules, configurable precedence, secondary flags and explicit pending reasons.

Lifecycle state is stored separately from the outcome label:

* ``open``        - no terminal evidence yet
* ``waiting``     - waiting for a deadline, a lagging source or a settlement window
* ``provisional`` - a label is determined but the evidence is not final
* ``final``       - label determined on final evidence
* ``disputed``    - conflicting authority or an open challenge; requires review
* ``adjusted``    - changed after finalization by an authorized adjudication or correction
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from . import predicates
from .facts import FactContext, FactValue, compute_facts
from .model import EvidenceSet, TransactionInfo

STATES = ("open", "waiting", "provisional", "final", "disputed", "adjusted")
DEFAULT_LABELS = ("success", "wrong", "looped", "errored", "no_answer")
TRUST_ORDER = {"authoritative": 3, "reported": 2, "derived": 1}


@dataclass
class Decision:
    transaction: str
    label: str | None
    state: str
    chosen_rule: str | None
    matched_rules: list[str]
    flags: list[str]
    reason: str
    evidence_ids: list[str]
    confidence_basis: str
    policy_release: str
    facts: dict[str, Any] = field(default_factory=dict)
    fact_evidence: dict[str, list[str]] = field(default_factory=dict)
    fact_detail: dict[str, Any] = field(default_factory=dict)
    pending_reason: str | None = None
    owner: str | None = None
    next_check: str | None = None
    needs_review: bool = False
    review_reason: str | None = None
    method: str = "rules"

    def as_dict(self) -> dict[str, Any]:
        return {
            "transaction": self.transaction,
            "label": self.label,
            "state": self.state,
            "chosen_rule": self.chosen_rule,
            "matched_rules": self.matched_rules,
            "flags": self.flags,
            "reason": self.reason,
            "evidence_ids": self.evidence_ids,
            "confidence_basis": self.confidence_basis,
            "policy_release": self.policy_release,
            "facts": {k: _jsonable(v) for k, v in self.facts.items()},
            "fact_evidence": self.fact_evidence,
            "fact_detail": {k: _jsonable(v) for k, v in self.fact_detail.items()},
            "pending_reason": self.pending_reason,
            "owner": self.owner,
            "next_check": self.next_check,
            "needs_review": self.needs_review,
            "review_reason": self.review_reason,
            "method": self.method,
        }


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return str(value)


def decide(
    policy: Mapping[str, Any],
    tx: TransactionInfo,
    evidence: EvidenceSet,
    adjudication: Mapping[str, Any] | None = None,
) -> Decision:
    decision = _decide(policy, tx, evidence, adjudication)
    flag_values = {**decision.facts, "_label": decision.label}
    for flag in policy.get("flags", []):
        if predicates.evaluate(flag["when"], flag_values):
            decision.flags.append(flag["id"])
    return decision


def _decide(
    policy: Mapping[str, Any],
    tx: TransactionInfo,
    evidence: EvidenceSet,
    adjudication: Mapping[str, Any] | None,
) -> Decision:
    relations = frozenset(policy.get("link_relations", ["creates", "acts_on", "asserts"]))
    ctx = FactContext(tx=tx, evidence=evidence, relations=relations)
    fact_values: dict[str, FactValue] = compute_facts(policy.get("facts", {}), ctx)
    values = {k: v.value for k, v in fact_values.items()}
    release = f"{policy.get('id')}@{policy.get('version')}"
    pending_cfg = policy.get("pending", {})
    owner = pending_cfg.get("owner", "review:default")
    precedence: list[str] = list(policy.get("taxonomy", {}).get("precedence", DEFAULT_LABELS))

    decision = Decision(
        transaction=tx.key, label=None, state="open", chosen_rule=None, matched_rules=[], flags=[], reason="",
        evidence_ids=[], confidence_basis="none", policy_release=release, facts=values,
        fact_evidence={k: v.evidence_ids for k, v in fact_values.items() if v.evidence_ids},
        fact_detail={k: v.detail for k, v in fact_values.items() if v.detail},
    )

    conflicts = [name for name in policy.get("conflict_facts", []) if values.get(name) == "conflict"]
    if conflicts:
        decision.state = "disputed"
        decision.needs_review = True
        decision.review_reason = f"conflicting authoritative records: {', '.join(conflicts)}"
        decision.reason = decision.review_reason
        decision.pending_reason = "awaiting adjudication of conflicting authority"
        decision.owner = owner
        decision.evidence_ids = sorted({i for n in conflicts for i in fact_values[n].evidence_ids})
        decision.confidence_basis = "conflict"

    matched: list[Mapping[str, Any]] = [r for r in policy.get("rules", []) if predicates.evaluate(r["when"], values)]
    decision.matched_rules = [r["id"] for r in matched]

    if adjudication:
        decision.label = adjudication["label"]
        decision.state = "adjusted"
        decision.chosen_rule = "adjudication"
        decision.reason = f"authorized adjudication: {adjudication.get('reason', '')}".strip()
        decision.evidence_ids = list(adjudication.get("evidence_ids", []))
        decision.confidence_basis = "adjudicated"
        decision.needs_review = False
        decision.pending_reason = None
        decision.method = "human_adjudication"
        return decision

    if conflicts:
        return decision

    if matched:
        rank = {label: i for i, label in enumerate(precedence)}
        chosen = min(matched, key=lambda r: (rank.get(r["label"], len(rank)), policy["rules"].index(r)))
        decision.label = chosen["label"]
        decision.chosen_rule = chosen["id"]
        decision.state = chosen.get("state", "final")
        used = predicates.facts_used(chosen["when"])
        ids = sorted({i for name in used for i in fact_values[name].evidence_ids})
        decision.evidence_ids = ids
        decision.confidence_basis = _basis(ids, evidence, used, fact_values)
        others = [r["id"] for r in matched if r is not chosen]
        decision.reason = chosen.get("reason") or f"rule {chosen['id']} matched"
        if others:
            decision.reason += f"; also matched {', '.join(others)} (lower precedence)"
        if "repetition" in {policy["facts"][n]["op"] for n in used if n in policy.get("facts", {})}:
            decision.method = "rules+local_similarity"
        return decision

    waiting = {n: v for n, v in fact_values.items() if v.value in ("pending", "unknown")}
    wait_on = [n for n in pending_cfg.get("wait_while", []) if values.get(n) is True]
    max_wait = pending_cfg.get("max_wait")
    if wait_on and max_wait and tx.ended_at:
        due = tx.ended_at + predicates.parse_duration(max_wait)
        if evidence.now >= due:
            wait_on = []  # waited long enough: fall through to review
        else:
            decision.next_check = due.isoformat()
    if wait_on:  # declared in-flight evidence (e.g. a non-final settlement): wait for it rather than review
        decision.state = "waiting"
        decision.pending_reason = f"{wait_on[0]}: awaiting final evidence"
        decision.evidence_ids = sorted({i for n in wait_on for i in fact_values[n].evidence_ids})
    elif waiting:
        decision.state = "waiting"
        name, value = next(iter(waiting.items()))
        decision.next_check = value.detail.get("next_check")
        if value.value == "unknown":
            decision.pending_reason = f"{name}: source coverage incomplete ({', '.join(value.detail.get('lagging_sources', []))})"
        else:
            decision.pending_reason = f"{name}: deadline not yet reached"
    else:
        decision.state = "open"
        unknown = sorted(n for n, v in values.items() if v is None)
        ended = f"transaction ended ({tx.end_reason})" if tx.ended_at else "transaction still open"
        decision.pending_reason = f"no terminal rule matched; {ended}" + (f"; unknown facts: {', '.join(unknown)}" if unknown else "")
        decision.needs_review = bool(tx.ended_at) and pending_cfg.get("review_when_ended_unmatched", True)
        decision.review_reason = "ended without qualifying evidence" if decision.needs_review else None
    decision.owner = owner
    decision.reason = decision.pending_reason or ""
    return decision


def _basis(ids: list[str], evidence: EvidenceSet, used: set[str], facts: Mapping[str, FactValue]) -> str:
    if not ids:
        return "derived"
    by_id = {e.id: e for e in evidence.events}
    tiers = [TRUST_ORDER.get(by_id[i].trust, 1) for i in ids if i in by_id]
    if any(facts[n].detail.get("method") for n in used):
        tiers.append(TRUST_ORDER["derived"])
    worst = min(tiers) if tiers else 1
    return {3: "authoritative", 2: "reported", 1: "derived"}[worst]
