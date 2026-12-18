"""Shared test helpers. The golden expectations live in demo/*/expected.json and are hand-calculated."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from troi_domain.allocation import CostPool, PoolConsumer, allocate_pool
from troi_domain.envelope import SourcePolicy, canonical, digest, to_event
from troi_domain.evaluate import SharedAllocation, evaluate_journey
from troi_domain.labour import attribute_labour
from troi_domain.metrics import Row, summarize
from troi_domain.model import EvidenceSet
from troi_domain.reconstruct import extract_work, reconstruct
from troi_policies.compiler import Scope
from troi_policies.packs import PackRegistry, labour_lookup

ROOT = Path(__file__).resolve().parents[1]
REFUND = ROOT / "demo" / "refund_journey"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def refund_raw(with_reversal: bool = False) -> list[dict[str, Any]]:
    raw = read_jsonl(REFUND / "events.jsonl")
    if with_reversal:
        raw += read_jsonl(REFUND / "reversal.jsonl")
    return raw


def normalize_all(raw: list[dict[str, Any]], config: dict[str, Any]) -> list:
    sources = {s["name"]: SourcePolicy(s["name"], s.get("max_trust", "reported")) for s in config["sources"]}
    canon = [canonical(r, sources[r["source"]]) for r in raw]
    # Journey resolution: explicit correlation first, then verified object links.
    index: dict[tuple[str, str], str] = {}
    for c in canon:
        if c["journey_ref"]:
            for o in c["objects"]:
                index.setdefault((o["type"], o["id"]), c["journey_ref"])
    events = []
    seen: dict[tuple[str, str], str] = {}
    for i, c in enumerate(canon):
        key = (c["source"], c["source_event_id"])
        d = digest(c)
        if key in seen:
            assert seen[key] == d, "changed payload under same identity"
            continue
        seen[key] = d
        journey = c["journey_ref"] or next((index[(o["type"], o["id"])] for o in c["objects"]
                                            if (o["type"], o["id"]) in index), None)
        events.append(to_event({**c, "digest": d}, event_id=f"ev{i:04d}", received_at=datetime(2026, 12, 20, tzinfo=UTC),
                               journey=journey, transaction=c["transaction_ref"]))
    return events


def evaluate_refund(raw: list[dict[str, Any]], now: datetime | None = None, registry: PackRegistry | None = None):
    config = json.loads((REFUND / "config.json").read_text(encoding="utf-8"))
    registry = registry or PackRegistry()
    events = normalize_all(raw, config)
    evidence = EvidenceSet(events=events, now=now or datetime(2026, 12, 20, tzinfo=UTC))
    txs = reconstruct(events)
    policies = {t.key: registry.compile(Scope(t.task_type, t.channel, config["industry"]), t.started_at).content
                for t in txs}
    lookup = labour_lookup(registry.cards, "USD")
    labour = attribute_labour(extract_work(events), lookup)
    shared: list[SharedAllocation] = []
    for p in config["cost_pools"]:
        pool = CostPool(p["id"], p["currency"], Decimal(p["total"]), Decimal(p["idle"]), Decimal(p["excluded"]),
                        Decimal(p["unassigned"]), p["driver"], p["fallback"])
        consumers = [PoolConsumer(line.transaction, line.seconds) for line in labour]
        alloc = allocate_pool(pool, consumers)
        shared += [SharedAllocation(pool.id, pool.version, tx, amt, alloc.method) for tx, amt in alloc.allocated.items()]
    return evaluate_journey("j_17", txs, evidence, policies, registry.cards, lookup, shared=shared)


def rows_for(result, view: str) -> list[Row]:
    rows = []
    for t in result.transactions:
        v = t.valuations[view]
        rows.append(Row(transaction=t.info.key, journey=t.info.journey, currency=t.currency, label=t.decision.label,
                        state=t.decision.state, complete=v.complete, reason=v.reason, handling_cost=v.handling_cost,
                        benefit=v.benefit, loss=v.loss, net=v.net,
                        dims={"channel": t.info.channel, "team": t.info.team, "period": t.info.period},
                        success_objective=t.decision.label == "success"))
    return rows


def totals(result, view: str) -> dict[str, Any]:
    return summarize(rows_for(result, view))
