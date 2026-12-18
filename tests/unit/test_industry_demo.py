"""Industry demo seeding: copies are independent, synthetic, answer-free, and the engine reproduces fixture labels."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, date, datetime

import pytest
from troi_core import industry_demo
from troi_domain.evaluate import evaluate_journey
from troi_domain.model import EvidenceSet
from troi_domain.reconstruct import reconstruct
from troi_policies.compiler import Scope
from troi_policies.packs import PackRegistry, labour_lookup

from tests.helpers import normalize_all

TODAY = date(2026, 12, 18)


@pytest.mark.parametrize("demo", industry_demo.INDUSTRY_DEMOS, ids=lambda d: d.slug)
def test_copies_are_independent_and_carry_no_answers(demo):
    events, sources, intended = industry_demo.build(demo.pack, 3, TODAY)
    assert len({e["id"] for e in events}) == len(events)
    journeys = {e["correlation"]["journey"] for e in events}
    owner: dict[str, str] = {}
    for e in events:  # no business object or charge id is shared by two seeded journeys
        ids = [f"obj:{o['type']}:{o['id']}" for o in e.get("objects", [])]
        ids += [f"data:{k}:{e['data'][k]}" for k in industry_demo.ID_FIELDS if k in e["data"]]
        for key in ids:
            assert owner.setdefault(key, e["correlation"]["journey"]) == e["correlation"]["journey"], key
        assert e["time"] < "2026-12-16"  # history ends before today
    assert intended and len(journeys) <= len(intended)  # multi-intent journeys hold several transactions
    blob = json.dumps(events)
    assert "expect" not in blob and "intended" not in blob
    assert {s["max_trust"] for s in sources} <= {"reported", "authoritative"}


@pytest.mark.parametrize("demo", industry_demo.INDUSTRY_DEMOS, ids=lambda d: d.slug)
def test_engine_reproduces_fixture_outcomes_for_seeded_copies(demo):
    """With healthy, current sources, every seeded transaction gets its fixture's expected label from events alone."""
    events, sources, intended = industry_demo.build(demo.pack, 2, TODAY)
    now = datetime(2026, 12, 18, tzinfo=UTC)
    normalized = normalize_all(events, {"sources": sources})
    registry = PackRegistry()
    by_journey = defaultdict(list)
    for e in normalized:
        by_journey[e.journey].append(e)
    labels = {}
    for journey, evs in by_journey.items():
        txs = reconstruct(evs)
        policies = {t.key: registry.compile(Scope(t.task_type, t.channel, demo.industry), t.started_at).content
                    for t in txs}
        evidence = EvidenceSet(events=evs, now=now, watermarks=dict.fromkeys((s["name"] for s in sources), now),
                               source_health=dict.fromkeys((s["name"] for s in sources), True))
        result = evaluate_journey(journey, txs, evidence, policies, registry.cards, labour_lookup(registry.cards, "USD"))
        labels.update({t.info.key: t.decision.label for t in result.transactions})
    assert labels == intended
