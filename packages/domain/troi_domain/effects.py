"""Economic effects (benefit and loss) derived from decisions and evidence.

Each effect has exactly one economic key. Journey-scoped effects (for example a one-time closure value) are owned by
a single transaction: the earliest transaction whose decision qualifies. Amounts are positive magnitudes; the sign
is applied only when posting to the ledger.

Bases
-----
``observed``  amount read from a source record (a posted credit, a contractual fee)
``modelled``  an approved estimate with owner, rationale, evidence period, bounds and expiry
``scenario``  an assumption (for example a friction penalty); never included in observed totals

An estimate is replaced by an actual under the *same* economic key when ``actual_from`` evidence exists. A reversal
event linked to the owner transaction removes the effect once, however many times it is delivered.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from . import predicates
from .facts import FactContext, op_latest, op_sum
from .model import EvidenceSet, TransactionInfo
from .money import ZERO, MoneyError, parse_decimal
from .outcomes import Decision

BASES = ("observed", "modelled", "scenario")
KINDS = ("benefit", "loss")


@dataclass
class Effect:
    key: str
    effect_id: str
    transaction: str
    journey: str
    kind: str
    basis: str
    amount: Decimal | None
    currency: str
    status: str = "active"  # active | reversed | excluded | unknown
    provenance: dict[str, Any] = field(default_factory=dict)
    attribution: str = "direct"  # direct | convention
    evidence_ids: list[str] = field(default_factory=list)
    note: str | None = None

    @property
    def counted(self) -> Decimal:
        return self.amount if self.status == "active" and self.amount is not None else ZERO


def _applies(spec: Mapping[str, Any], decision: Decision) -> bool:
    if decision.label is None:
        return False
    labels = spec.get("labels") or ([spec["label"]] if "label" in spec else [])
    if labels and decision.label not in labels:
        return False
    if "when" in spec:
        return predicates.evaluate(spec["when"], decision.facts)
    return bool(labels)


def _amount_from(spec: Mapping[str, Any], ctx: FactContext) -> tuple[Decimal | None, list[str]]:
    op = op_sum if spec.get("aggregate", "sum") == "sum" else op_latest
    value = op(spec, ctx)
    if value.value is None:
        return None, value.evidence_ids
    return parse_decimal(str(value.value), field="effect amount"), value.evidence_ids


def _estimate_valid(estimate: Mapping[str, Any], as_of: datetime) -> str | None:
    missing = [k for k in ("rationale", "owner", "evidence_period", "bounds", "expires") if not estimate.get(k)]
    if missing:
        return f"estimate missing {', '.join(missing)}"
    if date.fromisoformat(str(estimate["expires"])) < as_of.date():
        return f"estimate expired on {estimate['expires']}"
    return None


def compute_effects(
    policy: Mapping[str, Any],
    txs: Sequence[TransactionInfo],
    decisions: Mapping[str, Decision],
    evidence: EvidenceSet,
    labour_by_tx: Mapping[str, Decimal] | None = None,
) -> list[Effect]:
    currency = policy["currency"]
    relations = frozenset(policy.get("link_relations", ["creates", "acts_on", "asserts"]))
    ordered = sorted(txs, key=lambda t: (t.started_at, t.key))
    effects: list[Effect] = []
    for spec in policy.get("effects", []):
        scope = spec.get("scope", "transaction")
        qualifying = [t for t in ordered if t.key in decisions and _applies(spec, decisions[t.key])]
        owners = qualifying[:1] if scope == "journey" else qualifying
        for tx in owners:
            ctx = FactContext(tx=tx, evidence=evidence, relations=relations)
            scope_id = tx.journey if scope == "journey" else tx.key
            key = f"{scope}:{scope_id}:{spec['id']}"
            effect = Effect(key=key, effect_id=spec["id"], transaction=tx.key, journey=tx.journey, kind=spec["kind"],
                            basis=spec["basis"], amount=None, currency=currency,
                            attribution="convention" if scope == "journey" else "direct")
            if "actual_from" in spec:
                actual, ids = _amount_from(spec["actual_from"], ctx)
                if actual is not None:
                    effect.amount, effect.basis, effect.evidence_ids = actual, "observed", ids
                    effect.provenance = {"source": "actual", "replaces": "estimate", "evidence_ids": ids}
            if effect.amount is None and "amount_from" in spec:
                amount, ids = _amount_from(spec["amount_from"], ctx)
                effect.amount, effect.evidence_ids = amount, ids
                effect.provenance = {"source": "evidence", "evidence_ids": ids}
                if amount is None:
                    effect.status = "unknown"
                    effect.note = "required evidence for this amount is missing"
            if effect.amount is None and effect.status != "unknown" and "amount" in spec:
                effect.amount = parse_decimal(spec["amount"], field=f"effects.{spec['id']}.amount")
                estimate = spec.get("estimate")
                if spec["basis"] == "modelled":
                    problem = _estimate_valid(estimate or {}, evidence.now)
                    effect.provenance = {"source": "estimate", "estimate": dict(estimate or {})}
                    if problem:
                        effect.status = "unknown"
                        effect.note = problem
                else:
                    effect.provenance = {"source": "assumption" if spec["basis"] == "scenario" else "policy_amount",
                                         "rationale": (estimate or {}).get("rationale")}
            overlap = spec.get("excluded_if_cost")
            if overlap and labour_by_tx and labour_by_tx.get(tx.key, ZERO) > 0 and "labour" in overlap:
                effect.status = "excluded"
                effect.note = "rework already charged as labour; loss excluded to prevent double counting"
            if "reversed_by" in spec and effect.status == "active":
                rev_spec = dict(spec["reversed_by"])
                rev_spec.setdefault("scope", "linked")
                reversals = ctx.select(rev_spec)
                if reversals:
                    effect.status = "reversed"
                    effect.evidence_ids = sorted(set(effect.evidence_ids) | {r.id for r in reversals})
                    reasons = sorted({str(r.get("data.reason")) for r in reversals if r.get("data.reason")})
                    effect.note = f"reversed by {reversals[0].type}" + (f" ({'; '.join(reasons)})" if reasons else "")
                    effect.provenance = {**effect.provenance, "reversal_evidence": [r.id for r in reversals],
                                         "reversal_reasons": reasons}
            effects.append(effect)
    keys = [e.key for e in effects]
    if len(keys) != len(set(keys)):
        raise MoneyError("multiple owners for one economic effect")
    return effects
