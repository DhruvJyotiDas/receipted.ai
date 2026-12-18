"""Golden test for the first vertical slice, computed from raw synthetic events by the pure engine.

Expected values come from demo/refund_journey/expected.json (hand-calculated in the specification). The engine never
receives an expected label or ROI.
"""

from __future__ import annotations

import copy
import json
import random

from troi_domain.money import fmt
from troi_policies.packs import PackRegistry

from tests.helpers import REFUND, evaluate_refund, refund_raw, totals

EXPECTED = json.loads((REFUND / "expected.json").read_text(encoding="utf-8"))


def test_labels_and_costs_derived_from_raw_events():
    result = evaluate_refund(refund_raw())
    by_tx = {t.info.key: t for t in result.transactions}
    for key, exp in EXPECTED["transactions"].items():
        tx = by_tx[key]
        assert tx.decision.label == exp["label"], (key, tx.decision.reason, tx.decision.facts)
        assert fmt(tx.valuations["scenario"].handling_cost) == exp["handling_cost"], key
    human = by_tx["desk:t9"]
    assert fmt(human.cost_by_type["labour"]) == "1.60"
    assert fmt(human.cost_by_type["shared"]) == "0.30"
    voice = by_tx["voice:c55"]
    assert voice.decision.fact_detail["loop"]["trigger_turns"]  # turns that triggered the decision are recorded
    explanatory = [c for c in voice.costs if c.explanatory]
    assert len(explanatory) == 3  # provider components shown, counted once through the authoritative total


def test_three_views_match_hand_calculation():
    result = evaluate_refund(refund_raw())
    obs = totals(result, "observed")
    assert obs["handling_cost_known"] == EXPECTED["observed"]["handling_cost"]
    assert obs["known_cost_plus_loss"] == EXPECTED["observed"]["known_cost_plus_loss"]
    assert obs["net"] is None and obs["roi_pct"] is None
    mod = totals(result, "modelled")
    assert (mod["net"], mod["roi_pct"]) == (EXPECTED["modelled"]["net"], EXPECTED["modelled"]["roi_pct"])
    sc = totals(result, "scenario")
    assert (sc["net"], sc["roi_pct"]) == (EXPECTED["scenario"]["net"], EXPECTED["scenario"]["roi_pct"])
    assert sc["cost_per_successful_objective"] == "2.50"


def test_principal_is_never_a_benefit():
    result = evaluate_refund(refund_raw())
    benefits = [e for t in result.transactions for e in t.effects if e.kind == "benefit"]
    assert [fmt(e.amount) for e in benefits] == ["6.00"]


def test_scenario_penalty_sensitivity():
    for penalty, roi in EXPECTED["scenario_penalty_sensitivity"].items():
        registry = PackRegistry()
        for layer in registry.layers:
            for eff in layer.get("effects", []):
                if eff["id"] == "friction_loop":
                    eff["amount"] = penalty
        result = evaluate_refund(refund_raw(), registry=registry)
        assert totals(result, "scenario")["roi_pct"] == roi, penalty


def test_duplicate_settlement_and_redelivery_add_nothing():
    base = totals(evaluate_refund(refund_raw()), "scenario")
    raw = refund_raw()
    doubled = raw + copy.deepcopy(raw)  # identical redelivery of every event
    assert totals(evaluate_refund(doubled), "scenario") == base


def test_reversal_removes_closure_once_in_any_order():
    expected = EXPECTED["after_reversal"]["scenario"]
    raw = refund_raw(with_reversal=True)
    rng = random.Random(7)
    for _ in range(8):
        shuffled = raw + raw[-1:]  # the reversal delivered twice
        rng.shuffle(shuffled)
        sc = totals(evaluate_refund(shuffled), "scenario")
        assert (sc["net"], sc["roi_pct"]) == (expected["net"], expected["roi_pct"])


def test_changed_payload_under_same_identity_is_detected():
    raw = refund_raw()
    changed = copy.deepcopy(raw[0])
    changed["data"]["requested_amount"] = "41.00"
    try:
        evaluate_refund(raw + [changed])
    except AssertionError as exc:
        assert "changed payload" in str(exc)
    else:
        raise AssertionError("conflict not detected")
