"""Pure journey evaluation: evidence snapshot in, decisions, costs, effects and desired postings out.

The function performs no I/O. Given identical inputs it returns identical outputs, which is what makes replays,
historical snapshots and scenario simulation reproducible.

Formulas (per transaction and per group)::

    handling_cost = direct + labour + shared_allocated + other_in_scope
    net_value     = benefit - loss - handling_cost
    roi_pct       = 100 * net_value / handling_cost          (null with a reason when handling_cost <= 0)
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from .effects import BASES, Effect, compute_effects
from .labour import attribute_labour
from .model import EvidenceSet, TransactionInfo
from .money import ZERO, fmt
from .outcomes import Decision, decide
from .pricing import CostLine, RateCard, UsageFact, price_usage
from .reconstruct import extract_usage, extract_work

VIEWS = ("observed", "modelled", "scenario")
COST_TYPES = ("direct", "labour", "shared", "other", "evaluation")


@dataclass(frozen=True)
class SharedAllocation:
    pool_id: str
    pool_version: str
    transaction: str
    amount: Decimal
    method: str


@dataclass
class Valuation:
    view: str
    complete: bool
    reason: str | None
    handling_cost: Decimal | None
    benefit: Decimal
    loss: Decimal
    net: Decimal | None
    roi_pct: Decimal | None
    roi_reason: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "view": self.view, "complete": self.complete, "reason": self.reason,
            "handling_cost": fmt(self.handling_cost), "benefit": fmt(self.benefit), "loss": fmt(self.loss),
            "net": fmt(self.net), "roi_pct": fmt(self.roi_pct), "roi_reason": self.roi_reason,
        }


@dataclass
class TransactionResult:
    info: TransactionInfo
    decision: Decision
    costs: list[CostLine]
    effects: list[Effect]
    valuations: dict[str, Valuation]
    currency: str
    policy_release: str
    policy_digest: str

    @property
    def cost_by_type(self) -> dict[str, Decimal | None]:
        out: dict[str, Decimal | None] = {}
        for line in self.costs:
            if line.explanatory:
                continue
            prev = out.get(line.cost_type, ZERO)
            out[line.cost_type] = None if prev is None or line.amount is None else prev + line.amount
        return out


@dataclass
class DesiredPosting:
    economic_key: str
    transaction: str
    journey: str
    kind: str  # cost | benefit | loss
    cost_type: str | None
    basis: str  # observed | modelled | scenario
    amount: Decimal  # signed: benefits positive, costs and losses negative
    currency: str
    effective_at: datetime
    evidence_ids: list[str] = field(default_factory=list)
    description: str = ""


@dataclass
class JourneyResult:
    journey: str
    transactions: list[TransactionResult]
    postings: list[DesiredPosting]
    warnings: list[str] = field(default_factory=list)


LabourRateLookup = Callable[[str, datetime], tuple[Decimal, str] | None]


def _labour_note(line) -> str | None:  # noqa: ANN001
    if line.hourly_rate is None:
        return f"no effective labour rate for role {line.role}"
    if line.excluded_seconds:
        return f"{fmt(line.excluded_seconds / Decimal(60))} min waiting/passive time excluded"
    return None


def value_transaction(costs: Sequence[CostLine], effects: Sequence[Effect], decision: Decision,
                      view: str) -> Valuation:
    allowed = VIEWS[: VIEWS.index(view) + 1]
    counted = [c for c in costs if not c.explanatory]
    unknown_costs = [c for c in counted if c.amount is None]
    handling = None if unknown_costs else sum((c.amount for c in counted if c.amount is not None), ZERO)
    benefit = sum((e.counted for e in effects if e.kind == "benefit" and e.basis in allowed), ZERO)
    loss = sum((e.counted for e in effects if e.kind == "loss" and e.basis in allowed), ZERO)
    reason = None
    if decision.label is None:
        reason = f"outcome pending: {decision.pending_reason}"
    elif unknown_costs:
        reason = "handling cost unknown: " + "; ".join(sorted({c.note or c.description for c in unknown_costs}))
    else:
        for e in effects:
            if e.basis not in allowed and e.basis != "scenario" and e.status == "active":
                reason = f"{e.effect_id} value is {e.basis}; not included in the {view} view"
                break
            if e.basis in allowed and e.status == "unknown":
                reason = f"{e.effect_id}: {e.note}"
                break
    complete = reason is None
    net = benefit - loss - handling if complete and handling is not None else None
    roi, roi_reason = None, None
    if not complete:
        roi_reason = "incomplete"
    elif handling is None or handling <= 0:
        roi_reason = "handling cost is zero; ratio undefined"
    elif net is not None:
        roi = (Decimal(100) * net / handling).quantize(Decimal("0.01"))
    return Valuation(view, complete, reason, handling, benefit, loss, net, roi, roi_reason)


def evaluate_journey(
    journey: str,
    txs: Sequence[TransactionInfo],
    evidence: EvidenceSet,
    policies: Mapping[str, Mapping[str, Any]],
    rate_cards: Sequence[RateCard],
    labour_rate: LabourRateLookup,
    shared: Sequence[SharedAllocation] = (),
    adjudications: Mapping[str, Mapping[str, Any]] | None = None,
    scope_quantities: Mapping[tuple[str, str], Decimal] | None = None,
    extra_usage: Sequence[UsageFact] = (),
    pending_shared: Sequence[tuple[str, str]] = (),
) -> JourneyResult:
    adjudications = adjudications or {}
    result = JourneyResult(journey=journey, transactions=[], postings=[])
    decisions: dict[str, Decision] = {}
    for tx in txs:
        policy = policies.get(tx.key)
        if policy is None:
            continue
        decisions[tx.key] = decide(policy, tx, evidence, adjudications.get(tx.key))

    usage = extract_usage(evidence.events) + list(extra_usage)
    work = extract_work(evidence.events)
    labour_lines = attribute_labour(work, labour_rate)
    labour_by_tx: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for line in labour_lines:
        if line.amount is not None:
            labour_by_tx[line.transaction] += line.amount

    # Effects per policy group; journey-scoped keys are owned once across groups.
    by_policy: dict[str, list[TransactionInfo]] = defaultdict(list)
    for tx in txs:
        if tx.key in policies:
            by_policy[policies[tx.key]["digest"]].append(tx)
    effects: list[Effect] = []
    seen: dict[str, Effect] = {}
    for group in by_policy.values():
        policy = policies[group[0].key]
        for effect in compute_effects(policy, group, decisions, evidence, labour_by_tx):
            prior = seen.get(effect.key)
            if prior is None:
                seen[effect.key] = effect
                effects.append(effect)
            else:
                result.warnings.append(f"{effect.key}: second owner {effect.transaction} ignored; owned by {prior.transaction}")

    for tx in txs:
        policy = policies.get(tx.key)
        if policy is None:
            result.warnings.append(f"{tx.key}: no effective policy for task {tx.task_type!r}; left unevaluated")
            continue
        currency = policy["currency"]
        tx_usage = [u for u in usage if u.transaction == tx.key]
        costs = price_usage(tx_usage, rate_cards, currency, scope_quantities)
        for line in labour_lines:
            if line.transaction != tx.key:
                continue
            costs.append(CostLine(
                transaction=tx.key, cost_type="labour",
                description=f"{fmt(line.minutes)} active min x {fmt(line.hourly_rate)}/h ({line.role})",
                amount=line.amount, currency=currency, quantity=line.seconds, unit="active_second",
                unit_price=None if line.hourly_rate is None else line.hourly_rate / Decimal(3600),
                provenance="interval", rate_ref=line.rate_ref, evidence_ids=line.evidence_ids,
                economic_key=f"labour:{tx.key}:{line.worker}:{line.role}",
                note=_labour_note(line),
            ))
        for alloc in shared:
            if alloc.transaction == tx.key:
                costs.append(CostLine(
                    transaction=tx.key, cost_type="shared", description=f"pool {alloc.pool_id} ({alloc.method})",
                    amount=alloc.amount, currency=currency, provenance="allocation",
                    rate_ref=f"{alloc.pool_id}@{alloc.pool_version}", economic_key=f"alloc:{alloc.pool_id}:{tx.key}",
                ))
        for tx_key, pool_id in pending_shared:
            if tx_key == tx.key:
                costs.append(CostLine(
                    transaction=tx.key, cost_type="shared", description=f"pool {pool_id}", amount=None,
                    currency=currency, provenance="allocation", economic_key=f"alloc:{pool_id}:{tx.key}",
                    note=f"shared pool {pool_id} allocation pending",
                ))
        decision = decisions[tx.key]
        tx_effects = [e for e in effects if e.transaction == tx.key]
        valuations = {view: value_transaction(costs, tx_effects, decision, view) for view in VIEWS}
        result.transactions.append(TransactionResult(
            info=tx, decision=decision, costs=costs, effects=tx_effects, valuations=valuations, currency=currency,
            policy_release=decision.policy_release, policy_digest=policy["digest"],
        ))
        for line in costs:
            if line.explanatory or line.amount is None:
                continue
            result.postings.append(DesiredPosting(
                economic_key=f"cost:{line.economic_key}", transaction=tx.key, journey=journey, kind="cost",
                cost_type=line.cost_type, basis="observed", amount=-line.amount, currency=currency,
                effective_at=tx.started_at, evidence_ids=line.evidence_ids, description=line.description,
            ))
        for effect in tx_effects:
            if effect.status != "active" or effect.amount is None:
                continue
            sign = Decimal(1) if effect.kind == "benefit" else Decimal(-1)
            result.postings.append(DesiredPosting(
                economic_key=f"effect:{effect.key}", transaction=tx.key, journey=journey, kind=effect.kind,
                cost_type=None, basis=effect.basis, amount=sign * effect.amount, currency=effect.currency,
                effective_at=tx.ended_at or tx.started_at, evidence_ids=effect.evidence_ids,
                description=effect.effect_id,
            ))
    assert all(p.basis in BASES for p in result.postings)
    return result
