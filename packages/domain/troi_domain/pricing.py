"""Usage pricing with versioned rate cards.

Supported price rules (all amounts decimal strings):

* ``per_unit``  price per ``per`` units (default 1)
* ``fixed``     price per occurrence (one usage fact)
* ``tiered``    graduated or volume tiers resolved at the billing scope over the billing period; each consumer
                pays quantity x the period's effective average unit price (fully loaded view)
* ``minimum``   per-unit price with a minimum charge per occurrence
* ``duration``  time-based: seconds rounded up to an increment, optional minimum billed seconds

Deduplication rules for usage facts that describe the same charge:

* one economic identity per (provider, charge_id, component); the highest revision wins
* an authoritative total for (provider, charge_id) replaces its component amounts, which are kept as explanation
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any

from .money import ZERO, MoneyError, parse_decimal

PRICE_TYPES = {"per_unit", "fixed", "tiered", "minimum", "duration"}


@dataclass(frozen=True)
class RateCard:
    id: str
    version: str
    currency: str
    effective_from: datetime
    effective_to: datetime | None
    items: Mapping[str, Mapping[str, Any]]
    scope: str = "tenant"  # billing scope at which tiers are resolved
    digest: str = ""

    def covers(self, at: datetime) -> bool:
        return self.effective_from <= at and (self.effective_to is None or at < self.effective_to)


def validate_price_rule(unit: str, rule: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    kind = rule.get("type")
    if kind not in PRICE_TYPES:
        return [f"{unit}: unknown price type {kind!r}"]
    try:
        if kind in {"per_unit", "fixed", "minimum", "duration"}:
            parse_decimal(rule.get("price"), field=f"{unit}.price")
        if kind == "minimum":
            parse_decimal(rule.get("minimum"), field=f"{unit}.minimum")
        if kind == "duration":
            for key in ("increment_seconds", "minimum_seconds"):
                if key in rule:
                    parse_decimal(rule[key], field=f"{unit}.{key}")
        if kind == "tiered":
            tiers = rule.get("tiers")
            if not isinstance(tiers, list) or not tiers:
                errors.append(f"{unit}: tiered price needs tiers")
            else:
                last = ZERO
                for i, tier in enumerate(tiers):
                    parse_decimal(tier.get("price"), field=f"{unit}.tiers[{i}].price")
                    upto = tier.get("up_to")
                    if upto is None:
                        if i != len(tiers) - 1:
                            errors.append(f"{unit}: only the last tier may be open-ended")
                    else:
                        bound = parse_decimal(upto, field=f"{unit}.tiers[{i}].up_to")
                        if bound <= last:
                            errors.append(f"{unit}: tier bounds must increase")
                        last = bound
                if rule.get("mode", "graduated") not in {"graduated", "volume"}:
                    errors.append(f"{unit}: tier mode must be graduated or volume")
    except MoneyError as exc:
        errors.append(str(exc))
    return errors


def tier_cost(rule: Mapping[str, Any], quantity: Decimal) -> Decimal:
    tiers = rule["tiers"]
    if rule.get("mode", "graduated") == "volume":
        for tier in tiers:
            if tier.get("up_to") is None or quantity <= Decimal(tier["up_to"]):
                return quantity * Decimal(tier["price"])
        raise MoneyError("volume tiers do not cover quantity")
    cost, lower = ZERO, ZERO
    for tier in tiers:
        upper = None if tier.get("up_to") is None else Decimal(tier["up_to"])
        span = quantity - lower if upper is None else min(quantity, upper) - lower
        if span > 0:
            cost += span * Decimal(tier["price"])
        if upper is None or quantity <= upper:
            break
        lower = upper
    return cost


def billed_seconds(rule: Mapping[str, Any], seconds: Decimal) -> Decimal:
    inc = Decimal(rule.get("increment_seconds", "1"))
    minimum = Decimal(rule.get("minimum_seconds", "0"))
    billed = (seconds / inc).to_integral_value(rounding=ROUND_CEILING) * inc if inc > 0 else seconds
    return max(billed, minimum) if seconds > 0 else ZERO


@dataclass(frozen=True)
class UsageFact:
    id: str  # evidence (event) id
    transaction: str
    unit: str
    quantity: Decimal
    occurred_at: datetime
    provider: str | None = None
    charge_id: str | None = None
    component: str | None = None  # None = the whole charge
    revision: int = 0
    amount: Decimal | None = None  # authoritative charged amount, if the provider reports one
    currency: str | None = None
    cost_type: str = "direct"
    retry: bool = False


@dataclass
class CostLine:
    transaction: str
    cost_type: str  # direct | labour | shared | other | evaluation
    description: str
    amount: Decimal | None  # None = unknown (missing rate or input)
    currency: str
    quantity: Decimal | None = None
    unit: str | None = None
    unit_price: Decimal | None = None
    provenance: str = "rated"  # rated | charge | interval | allocation
    rate_ref: str | None = None
    evidence_ids: list[str] = field(default_factory=list)
    economic_key: str = ""
    explanatory: bool = False  # True = shown for explanation, excluded from totals
    note: str | None = None


def dedupe_usage(facts: Iterable[UsageFact]) -> tuple[list[UsageFact], list[tuple[UsageFact, str]]]:
    """Return (counted, explanatory_or_duplicate) usage facts."""
    by_identity: dict[tuple[str, str, str], UsageFact] = {}
    dropped: list[tuple[UsageFact, str]] = []
    no_identity: list[UsageFact] = []
    for fact in facts:
        if not fact.charge_id:
            no_identity.append(fact)
            continue
        key = (fact.provider or "", fact.charge_id, fact.component or "")
        prior = by_identity.get(key)
        if prior is None:
            by_identity[key] = fact
        elif fact.revision > prior.revision or (fact.revision == prior.revision and fact.id < prior.id):
            dropped.append((prior, "superseded revision" if fact.revision > prior.revision else "duplicate charge"))
            by_identity[key] = fact
        else:
            dropped.append((fact, "duplicate charge" if fact.revision == prior.revision else "superseded revision"))
    totals = {(k[0], k[1]) for k, f in by_identity.items() if not k[2] and f.amount is not None}
    counted: list[UsageFact] = list(no_identity)
    for key, fact in sorted(by_identity.items()):
        if key[2] and (key[0], key[1]) in totals:
            dropped.append((fact, "component of an authoritative total"))
        else:
            counted.append(fact)
    return counted, dropped


def find_card(cards: Sequence[RateCard], unit: str, at: datetime, currency: str) -> RateCard | None:
    candidates = [c for c in cards if unit in c.items and c.covers(at) and c.currency == currency]
    if not candidates:
        return None
    return max(candidates, key=lambda c: c.effective_from)


def price_usage(
    facts: Iterable[UsageFact],
    cards: Sequence[RateCard],
    currency: str,
    scope_quantities: Mapping[tuple[str, str], Decimal] | None = None,
) -> list[CostLine]:
    """Price usage facts into cost lines. Unknown rates produce lines with ``amount=None``.

    ``scope_quantities`` maps (card id, unit) to the period quantity at the billing scope; it is needed to resolve
    tiered prices. When absent the transaction's own quantity is used (documented degraded behaviour).
    """
    counted, dropped = dedupe_usage(facts)
    lines: list[CostLine] = []
    for fact in counted:
        key = f"usage:{fact.provider or 'self'}:{fact.charge_id or fact.id}:{fact.component or 'total'}"
        if fact.amount is not None:
            if fact.currency and fact.currency != currency:
                lines.append(CostLine(fact.transaction, fact.cost_type, f"{fact.unit} charge in {fact.currency}", None,
                                      currency, fact.quantity, fact.unit, None, "charge", None, [fact.id], key,
                                      note=f"currency {fact.currency} differs from policy currency {currency}"))
                continue
            lines.append(CostLine(fact.transaction, fact.cost_type, f"{fact.provider or ''} charge {fact.charge_id or ''}".strip(),
                                  fact.amount, currency, fact.quantity, fact.unit, None, "charge", None, [fact.id], key,
                                  note="retry usage" if fact.retry else None))
            continue
        card = find_card(cards, fact.unit, fact.occurred_at, currency)
        if card is None:
            lines.append(CostLine(fact.transaction, fact.cost_type, f"{fact.quantity} {fact.unit}", None, currency,
                                  fact.quantity, fact.unit, None, "rated", None, [fact.id], key,
                                  note=f"no effective {currency} rate for unit {fact.unit} at {fact.occurred_at.isoformat()}"))
            continue
        rule = card.items[fact.unit]
        kind = rule["type"]
        qty = fact.quantity
        if kind == "per_unit":
            unit_price = Decimal(rule["price"]) / Decimal(rule.get("per", "1"))
            amount = qty * unit_price
        elif kind == "fixed":
            unit_price = Decimal(rule["price"])
            amount = unit_price
        elif kind == "minimum":
            unit_price = Decimal(rule["price"])
            amount = max(qty * unit_price, Decimal(rule["minimum"])) if qty > 0 else ZERO
        elif kind == "duration":
            unit_price = Decimal(rule["price"])
            qty = billed_seconds(rule, fact.quantity)
            amount = qty * unit_price
        else:  # tiered
            period_qty = (scope_quantities or {}).get((card.id, fact.unit), qty)
            period_qty = max(period_qty, qty)
            unit_price = tier_cost(rule, period_qty) / period_qty if period_qty else ZERO
            amount = qty * unit_price
        lines.append(CostLine(fact.transaction, fact.cost_type, f"{qty} {fact.unit} x {unit_price}", amount, currency,
                              qty, fact.unit, unit_price, "rated", f"{card.id}@{card.version}", [fact.id], key,
                              note="retry usage" if fact.retry else None))
    for fact, reason in dropped:
        key = f"usage:{fact.provider or 'self'}:{fact.charge_id or fact.id}:{fact.component or 'total'}"
        lines.append(CostLine(fact.transaction, fact.cost_type, f"{fact.unit} {fact.component or ''}".strip(),
                              fact.amount, currency, fact.quantity, fact.unit, None, "charge", None, [fact.id], key,
                              explanatory=True, note=reason))
    return lines


def scope_totals(facts: Iterable[UsageFact], cards: Sequence[RateCard], currency: str) -> dict[tuple[str, str], Decimal]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    counted, _ = dedupe_usage(facts)
    for fact in counted:
        if fact.amount is not None:
            continue
        card = find_card(cards, fact.unit, fact.occurred_at, currency)
        if card and card.items[fact.unit]["type"] == "tiered":
            totals[(card.id, fact.unit)] += fact.quantity
    return dict(totals)
