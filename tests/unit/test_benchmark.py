"""Benchmark harness: leakage-safe splits, honest labelling, and answers never reaching a method."""

from __future__ import annotations

import inspect

import pytest
from troi_core import benchmark


@pytest.fixture(scope="module")
def result():
    return benchmark.run(journeys=60, seed=99)


def test_result_is_labelled_synthetic_and_unvalidated(result):
    assert result["data"]["synthetic"] is True
    assert "unvalidated" in result["validity"] and "No competitor" in result["validity"]
    for gate in result["gates"]:
        assert gate["outcome_quality"]["status"].startswith("not validated")
        assert gate["financial_accuracy"]["status"].startswith("not validated")
    md = benchmark.markdown(result)
    assert "unvalidated" in md and "| rules |" in md and "| status_only |" in md


def test_every_split_and_method_reports_required_metrics(result):
    for scenario in result["scenarios"].values():
        assert set(scenario["splits"]) == {"time", "customer", "journey"}
        for split in scenario["splits"].values():
            assert split["train"] and split["test"]
            for method in ("status_only", "similarity", "supervised", "rules", "hybrid"):
                r = split["methods"][method]
                for key in ("per_class", "macro_f1", "macro_f1_ci95", "coverage", "abstentions", "net_value"):
                    assert key in r
                lo, hi = r["macro_f1_ci95"]
                assert 0 <= lo <= hi <= 1
                assert {"mae", "signed_bias", "valued", "mae_ci95"} <= set(r["net_value"])
    assert result["allocation"]["applicable_cost_covered_pct"] is not None


def test_methods_never_see_the_answer():
    """Predictions use evidence only: the intended label is not an argument and is not read by _predict."""
    src = inspect.getsource(benchmark._predict)
    assert "truth" not in src
    case = benchmark.Case("j", "t", "c", benchmark.NOW, truth="wrong", turns=[], status={"end_reason": "customer_left"},
                          rules="success", rules_state="final", needs_review=False)
    flipped = benchmark.Case(**{**case.__dict__, "truth": "success"})
    for method in ("status_only", "rules", "hybrid"):
        assert benchmark._predict(case, method, None, None) == benchmark._predict(flipped, method, None, None)


def test_status_only_baseline_mirrors_a_containment_dashboard():
    f = benchmark.status_only
    assert f({"failed": True}) == "errored" and f({"end_reason": "timeout"}) == "no_answer"
    assert f({"transferred": True, "end_reason": "customer_left"}) == "looped"
    assert f({"end_reason": "customer_left"}) == "success"  # cannot see a failed settlement: the gap rules close
    assert f({}) is None


def test_splits_keep_each_journey_on_one_side(result):
    raw, stories = benchmark.synth.generate(40, 5)
    cases = benchmark.build_cases(raw, stories, benchmark.PackRegistry())
    by_journey = {}
    for c in cases:
        by_journey.setdefault(c.journey, set()).add((c.started_at, c.customer))
    assert all(len(v) == 1 for v in by_journey.values())  # split keys are per journey, not per transaction
