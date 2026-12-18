"""Load shipped policy packs, rate cards and fixtures; run fixtures through the pure engine.

Pack layout (``troi_policies/packs``)::

    base/*.json            base layers
    channels/*.json        channel layers
    industries/*.json      industry layers
    rates/*.json           rate cards (usage and labour role rates)
    <pack>/policy.json     task layer
    <pack>/fixtures/*.json executable fixtures with hand-written expected results

Compact fixture event format::

    {"id": "e1", "type": "payment.refund.settled", "time": "2026-12-15T09:07:00Z", "tx": "tx_3", "journey": "j_17",
     "actor": "system", "channel": "chat", "team": "digital", "trust": "authoritative", "final": true,
     "objects": [["refund", "rf_21", "subject"]], "data": {...}, "source": "processor"}

Expectations per transaction (hand-written; never passed to the engine)::

    label, state, flags, no_flags, handling_cost, pending_reason_contains, no_effects,
    effects: {effect_id: "<amount>" | "configured" | "reversed" | "unknown"}

Use a literal amount for values read from evidence. Use ``"configured"`` for policy parameters (modelled estimates
and scenario assumptions): the effect must be active at exactly the amount the effective policy configures, so a
reviewed re-estimate changes the money without invalidating the classification fixtures.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from troi_domain.evaluate import JourneyResult, SharedAllocation, evaluate_journey
from troi_domain.model import Event, EvidenceSet, ObjectRef
from troi_domain.money import fmt
from troi_domain.pricing import RateCard, find_card
from troi_domain.reconstruct import reconstruct

from .compiler import CompiledPolicy, Scope, compile_layers, digest_of, select_layers

PACK_ROOT = Path(__file__).parent / "packs"
if not PACK_ROOT.exists():  # editable/dev layout
    PACK_ROOT = Path(__file__).resolve().parents[1] / "packs"

PACK_DIRS = ("ecommerce", "insurance", "hospital", "supply-chain", "chat-support", "voice", "professional-services")


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def layer_documents(root: Path = PACK_ROOT) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for sub in ("base", "industries", "channels"):
        for path in sorted((root / sub).glob("*.json")):
            docs.append(load_json(path))
    for pack in PACK_DIRS:
        for path in sorted((root / pack).glob("policy*.json")):
            docs.append(load_json(path))
    return docs


def rate_card_documents(root: Path = PACK_ROOT) -> list[dict[str, Any]]:
    return [load_json(p) for p in sorted((root / "rates").glob("*.json"))]


def to_rate_card(doc: Mapping[str, Any]) -> RateCard:
    return RateCard(
        id=doc["id"], version=str(doc["version"]), currency=doc["currency"],
        effective_from=_ts(doc["effective_from"]),
        effective_to=_ts(doc["effective_to"]) if doc.get("effective_to") else None,
        items=doc["items"], scope=doc.get("scope", "tenant"), digest=digest_of(doc),
    )


def labour_lookup(cards: Sequence[RateCard], currency: str):
    def rate_for(role: str, at: datetime) -> tuple[Decimal, str] | None:
        card = find_card(cards, f"role:{role}", at, currency)
        if card is None:
            return None
        return Decimal(card.items[f"role:{role}"]["price"]), f"{card.id}@{card.version}"
    return rate_for


def compact_event(raw: Mapping[str, Any], *, default_source: str = "fixture") -> Event:
    objects = tuple(ObjectRef(*o) if isinstance(o, (list, tuple)) else ObjectRef(o["type"], o["id"], o.get("relation", "concerns"))
                    for o in raw.get("objects", []))
    time = _ts(raw["time"])
    return Event(
        id=raw["id"], source=raw.get("source", default_source), source_event_id=raw["id"], type=raw["type"],
        occurred_at=time, received_at=_ts(raw.get("received", raw["time"])), data=raw.get("data", {}),
        transaction=raw.get("tx"), journey=raw.get("journey"), attempt=raw.get("attempt"),
        sequence=raw.get("seq"), objects=objects, actor_type=raw.get("actor"), actor_ref=raw.get("actor_ref"),
        actor_role=raw.get("role"), channel=raw.get("channel"), team=raw.get("team"),
        trust=raw.get("trust", "reported"), final=bool(raw.get("final", False)),
    )


class PackRegistry:
    """In-memory registry of shipped layers (used by tests, fixtures and seeding)."""

    def __init__(self, layers: Iterable[Mapping[str, Any]] | None = None,
                 rate_cards: Iterable[Mapping[str, Any]] | None = None):
        self.layers = list(layers if layers is not None else layer_documents())
        self.rate_docs = list(rate_cards if rate_cards is not None else rate_card_documents())
        self.cards = [to_rate_card(d) for d in self.rate_docs]
        self._cache: dict[tuple[Any, ...], CompiledPolicy] = {}

    @property
    def rate_card_ids(self) -> set[str]:
        return {d["id"] for d in self.rate_docs}

    @property
    def labour_roles(self) -> set[str]:
        return {k.split(":", 1)[1] for d in self.rate_docs for k in d["items"] if k.startswith("role:")}

    def compile(self, scope: Scope, at: datetime | None = None) -> CompiledPolicy:
        key = (scope, at)
        if key not in self._cache:
            layers = select_layers(self.layers, scope, at)
            self._cache[key] = compile_layers(layers, rate_card_ids=self.rate_card_ids, labour_roles=self.labour_roles)
        return self._cache[key]


@dataclass
class FixtureOutcome:
    pack: str
    name: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    result: JourneyResult | None = None


def run_fixture(fixture: Mapping[str, Any], registry: PackRegistry, *, pack: str = "",
                industry: str | None = None) -> FixtureOutcome:
    events = [compact_event(e) for e in fixture["events"]]
    now = _ts(fixture.get("now", "2026-12-31T00:00:00Z"))
    watermarks = {k: _ts(v) for k, v in (fixture.get("watermarks") or {}).items()}
    health = fixture.get("source_health") or {s: True for s in watermarks}
    evidence = EvidenceSet(events=events, now=now, watermarks=watermarks, source_health=health)
    txs = reconstruct(events)
    policies: dict[str, dict[str, Any]] = {}
    for tx in txs:
        scope = Scope(task_type=tx.task_type, channel=tx.channel, industry=fixture.get("industry", industry))
        policies[tx.key] = registry.compile(scope, tx.started_at).content
    currency = next(iter(policies.values()))["currency"] if policies else "USD"
    shared = [SharedAllocation(a["pool"], "1", a["tx"], Decimal(a["amount"]), "measured")
              for a in fixture.get("shared", [])]
    journey = txs[0].journey if txs else "none"
    result = evaluate_journey(journey, txs, evidence, policies, registry.cards, labour_lookup(registry.cards, currency),
                              shared=shared, adjudications=fixture.get("adjudications"))
    failures: list[str] = []
    expect = fixture.get("expect", {})
    by_tx = {t.info.key: t for t in result.transactions}
    for tx_key, exp in expect.items():
        got = by_tx.get(tx_key)
        if got is None:
            failures.append(f"{tx_key}: not evaluated")
            continue
        if "label" in exp and got.decision.label != exp["label"]:
            failures.append(f"{tx_key}: label {got.decision.label!r} != expected {exp['label']!r} ({got.decision.reason})")
        if "state" in exp and got.decision.state != exp["state"]:
            failures.append(f"{tx_key}: state {got.decision.state!r} != expected {exp['state']!r}")
        for flag in exp.get("flags", []):
            if flag not in got.decision.flags:
                failures.append(f"{tx_key}: missing flag {flag}")
        for flag in exp.get("no_flags", []):
            if flag in got.decision.flags:
                failures.append(f"{tx_key}: unexpected flag {flag}")
        if "handling_cost" in exp:
            hc = got.valuations["scenario"].handling_cost
            if fmt(hc) != exp["handling_cost"] and not (hc is None and exp["handling_cost"] is None):
                failures.append(f"{tx_key}: handling cost {fmt(hc)} != expected {exp['handling_cost']}")
        for eff_id, amount in (exp.get("effects") or {}).items():
            match = [e for e in got.effects if e.effect_id == eff_id]
            if not match:
                failures.append(f"{tx_key}: missing effect {eff_id}")
            elif amount == "reversed":
                if match[0].status != "reversed":
                    failures.append(f"{tx_key}: effect {eff_id} status {match[0].status} != reversed")
            elif amount == "unknown":
                if match[0].status != "unknown":
                    failures.append(f"{tx_key}: effect {eff_id} status {match[0].status} != unknown")
            elif amount == "configured":
                # A policy parameter (estimate or assumption): it must be active at exactly the amount the effective
                # policy configures, so a reviewed re-estimate does not invalidate the fixture.
                spec = next((e for e in policies[tx_key]["effects"] if e["id"] == eff_id), {})
                if match[0].status != "active" or "amount" not in spec or match[0].amount != Decimal(spec["amount"]):
                    failures.append(f"{tx_key}: effect {eff_id} {match[0].status} {fmt(match[0].amount)} != "
                                    f"configured {spec.get('amount')}")
            elif fmt(match[0].amount) != amount:
                failures.append(f"{tx_key}: effect {eff_id} {fmt(match[0].amount)} != expected {amount}")
        for eff_id in exp.get("no_effects", []):
            if any(e.effect_id == eff_id and e.status == "active" for e in got.effects):
                failures.append(f"{tx_key}: unexpected active effect {eff_id}")
        if "pending_reason_contains" in exp and exp["pending_reason_contains"] not in (got.decision.pending_reason or ""):
            failures.append(f"{tx_key}: pending reason {got.decision.pending_reason!r} lacks {exp['pending_reason_contains']!r}")
    return FixtureOutcome(pack, fixture.get("name", "?"), not failures, failures, result)


def pack_fixtures(pack: str, root: Path = PACK_ROOT) -> list[dict[str, Any]]:
    return [load_json(p) for p in sorted((root / pack / "fixtures").glob("*.json"))]


def run_all_fixtures(registry: PackRegistry | None = None) -> list[FixtureOutcome]:
    registry = registry or PackRegistry()
    out: list[FixtureOutcome] = []
    for pack in PACK_DIRS:
        for fixture in pack_fixtures(pack):
            out.append(run_fixture(fixture, registry, pack=pack))
    return out
