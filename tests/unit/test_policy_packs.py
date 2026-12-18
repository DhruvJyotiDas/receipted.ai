"""Shipped policy packs: executable fixtures, required coverage, raw example inputs and a config-only extension.

Fixture expectations are hand-written in the fixture files. Nothing here derives an expected label or amount from
the engine; the runner only receives the fixture's events.
"""

from __future__ import annotations

import copy
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import pytest
from troi_domain.evaluate import evaluate_journey
from troi_domain.model import EvidenceSet
from troi_domain.reconstruct import reconstruct
from troi_policies.compiler import PolicyError, Scope
from troi_policies.packs import (
    PACK_DIRS,
    PACK_ROOT,
    PackRegistry,
    labour_lookup,
    layer_documents,
    load_json,
    pack_fixtures,
    run_all_fixtures,
    run_fixture,
)

from tests.helpers import normalize_all

STANDARD_LABELS = {"success", "wrong", "looped", "errored", "no_answer"}
EXTENSION = Path(PACK_ROOT).parent / "extensions" / "telecom-plan-change"


@pytest.fixture(scope="module")
def registry() -> PackRegistry:
    return PackRegistry()


def test_seven_packs_are_shipped():
    assert len(PACK_DIRS) == 7
    for pack in PACK_DIRS:
        assert (PACK_ROOT / pack / "policy.json").is_file(), pack
        assert pack_fixtures(pack), f"{pack} has no fixtures"
        assert (PACK_ROOT / pack / "examples" / "raw-events.jsonl").is_file(), pack


def test_every_shipped_fixture_passes(registry):
    outcomes = run_all_fixtures(registry)
    failed = [f"{o.pack}/{o.name}: {o.failures}" for o in outcomes if not o.passed]
    assert not failed, "\n".join(failed)
    assert len(outcomes) >= 7 * 15


@pytest.mark.parametrize("pack", PACK_DIRS)
def test_pack_covers_required_paths(pack):
    fixtures = pack_fixtures(pack)
    labels, states, names = set(), set(), {f["name"] for f in fixtures}
    unknown_effect = False
    for f in fixtures:
        for exp in f["expect"].values():
            labels.add(exp.get("label"))
            states.add(exp.get("state"))
            unknown_effect |= "unknown" in (exp.get("effects") or {}).values()
    assert STANDARD_LABELS <= labels, f"{pack} misses labels {STANDARD_LABELS - labels}"
    assert {"waiting", "open", "disputed"} <= states, f"{pack} misses unresolved paths"
    assert unknown_effect, f"{pack} has no missing-evidence (unknown amount) fixture"
    for required in ("legitimate repeat is not a loop", "customer corrects a typo", "recovered error",
                     "multi-intent conversation", "contradictory authoritative outcomes",
                     "wrong amount or value; loss record missing", "handled by a person only",
                     "late reversal removes the closure value"):
        assert required in names, f"{pack} misses fixture {required!r}"


@pytest.mark.parametrize("pack", PACK_DIRS)
def test_pack_policy_declares_value_and_pricing(pack, registry):
    doc = load_json(PACK_ROOT / pack / "policy.json")
    kinds = {(e["kind"], e["basis"]) for e in doc["effects"]}
    assert ("loss", "observed") in kinds and ("benefit", "modelled") in kinds
    assert all("amount_from" in e for e in doc["effects"] if e["basis"] == "observed")
    assert doc["rate_cards"] and doc["labour_roles"]
    assert set(doc["rate_cards"]) <= registry.rate_card_ids
    assert set(doc["labour_roles"]) <= registry.labour_roles


def test_professional_services_is_human_only():
    for f in pack_fixtures("professional-services"):
        actors = {e.get("actor") for e in f["events"]}
        assert "ai" not in actors, f["name"]


def test_industry_layers_apply_only_to_their_industry(registry):
    hospital = registry.compile(Scope("appointment_reschedule", "chat", "healthcare"))
    assert "industry.healthcare@1.0.0" in hospital.layers
    assert hospital.content["review"]["random_audit_rate"] == "0.10"
    plain = registry.compile(Scope("appointment_reschedule", "chat", None))
    assert not any(layer.startswith("industry.") for layer in plain.layers)
    # The refund pilot's industry has no layer, so the new industry packs do not touch its compiled policy.
    # (chat-support 1.1.0 adds pending.wait_while; the pilot has no pending settlement, so its results are unchanged.)
    pilot = registry.compile(Scope("refund_assistance", "chat", "ecommerce"))
    assert pilot.layers == ["base.core@1.0.0", "chat-support.refund-assistance@1.1.0", "channel.chat@1.0.0"]


def test_fixtures_are_synthetic_and_never_carry_expectations_in_events():
    for pack in PACK_DIRS:
        for f in pack_fixtures(pack):
            for e in f["events"]:
                assert e["source"].startswith("urn:fixture:"), (pack, f["name"])
                assert not {"expect", "label", "roi", "expected"} & set(e.get("data", {})), (pack, f["name"])


def test_runner_rejects_wrong_expectations(registry):
    fixture = copy.deepcopy(pack_fixtures("insurance")[0])
    tx = next(iter(fixture["expect"]))
    fixture["expect"][tx]["label"] = "looped"
    outcome = run_fixture(fixture, registry, pack="insurance")
    assert not outcome.passed and "label" in outcome.failures[0]
    fixture = copy.deepcopy(next(f for f in pack_fixtures("voice") if f["name"].startswith("legitimate")))
    tx = next(iter(fixture["expect"]))
    fixture["expect"][tx]["flags"] = fixture["expect"][tx].pop("no_flags")
    assert not run_fixture(fixture, registry, pack="voice").passed


def test_reviewed_re_estimate_keeps_fixtures_valid_and_configured_is_strict():
    """Changing a modelled estimate is a reviewed monetary change, not a fixture failure; the engine must apply it."""
    layers = layer_documents()
    for doc in layers:
        if doc["id"] == "chat-support.refund-assistance":
            for eff in doc["effects"]:
                if eff["id"] == "closure":
                    eff["amount"] = "7.00"
    changed = PackRegistry(layers=layers)
    fixtures = pack_fixtures("chat-support")
    assert all(run_fixture(f, changed, pack="chat-support").passed for f in fixtures)
    success = next(f for f in fixtures if f["name"] == "verified completion")
    tx = next(iter(success["expect"]))
    result = run_fixture(success, changed, pack="chat-support").result
    closure = next(e for e in result.transactions[0].effects if e.effect_id == "closure")
    assert str(closure.amount) == "7.00"
    # "configured" on an evidence-derived effect has no configured amount to match, so it must fail.
    contradicted = copy.deepcopy(next(f for f in fixtures if f["name"] == "claim contradicted by authority"))
    tx = next(iter(contradicted["expect"]))
    contradicted["expect"][tx]["effects"] = {"goodwill_credit": "configured"}
    assert not run_fixture(contradicted, changed, pack="chat-support").passed


@pytest.mark.parametrize("pack", PACK_DIRS)
def test_example_raw_inputs_normalize_and_evaluate(pack, registry):
    """Raw envelopes go through the real normalizer, reconstruction and the pack's compiled policy."""
    folder = PACK_ROOT / pack / "examples"
    config = load_json(folder / "config.json")
    raw = [json.loads(line) for line in (folder / "raw-events.jsonl").read_text(encoding="utf-8").splitlines() if line]
    events = normalize_all(raw, config)
    by_journey = defaultdict(list)
    for e in events:
        by_journey[e.journey].append(e)
    labels = {}
    for journey, evs in by_journey.items():
        txs = reconstruct(evs)
        policies = {t.key: registry.compile(Scope(t.task_type, t.channel, config.get("industry")), t.started_at).content
                    for t in txs}
        result = evaluate_journey(journey, txs, EvidenceSet(events=evs, now=datetime(2026, 12, 31, tzinfo=UTC)),
                                  policies, registry.cards, labour_lookup(registry.cards, "USD"))
        labels.update({t.info.key: t.decision.label for t in result.transactions})
    assert labels == config["expected_labels"]


def test_eighth_pack_is_configuration_only(registry):
    """A new task, its own sixth label and its fixtures, added as JSON with no engine or loader change."""
    policy = load_json(EXTENSION / "policy.json")
    assert "telecom-plan-change" not in PACK_DIRS
    with pytest.raises(PolicyError):
        registry.compile(Scope("plan_change", "chat", None))
    extended = PackRegistry(layers=[*layer_documents(), policy])
    compiled = extended.compile(Scope("plan_change", "chat", None))
    assert "deferred" in compiled.content["taxonomy"]["labels"]
    fixtures = [load_json(p) for p in sorted((EXTENSION / "fixtures").glob("*.json"))]
    assert len(fixtures) == 3
    for fixture in fixtures:
        outcome = run_fixture(fixture, extended, pack="telecom-plan-change")
        assert outcome.passed, f"{fixture['name']}: {outcome.failures}"
    # The other seven packs are unaffected by the extension.
    assert all(o.passed for o in run_all_fixtures(extended))


def _pending_variant(registry, now: str):
    fixture = copy.deepcopy(load_json(PACK_ROOT / "chat-support" / "fixtures" / "01-success.json"))
    for e in fixture["events"]:
        if e["type"] == "payment.refund.settled":
            e["type"], e["final"] = "payment.refund.pending", False
    fixture["now"] = now
    fixture["expect"] = {}
    return run_fixture(fixture, registry, pack="chat-support").result.transactions[0].decision


def test_pending_settlement_waits_then_goes_to_review(registry):
    waiting = _pending_variant(registry, "2026-12-16T00:00:00Z")
    assert waiting.state == "waiting" and waiting.label is None and not waiting.needs_review
    assert "refund_pending" in waiting.pending_reason and waiting.next_check.startswith("2026-12-25")
    overdue = _pending_variant(registry, "2027-01-15T00:00:00Z")  # past max_wait (P10D)
    assert overdue.state == "open" and overdue.needs_review


def test_wait_while_must_name_known_facts(registry):
    from troi_policies.compiler import semantic_errors
    policy = copy.deepcopy(registry.compile(Scope("refund_assistance", "chat", "ecommerce")).content)
    assert not semantic_errors(policy)
    policy["pending"] = {"wait_while": ["no_such_fact"], "max_wait": "ten days"}
    errors = semantic_errors(policy)
    assert "pending.wait_while: unknown fact 'no_such_fact'" in errors
    assert any(e.startswith("pending.max_wait") for e in errors)
