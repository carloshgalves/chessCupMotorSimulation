"""Registry retune: computed starts, one correction, disjoint confirmation."""
import base64
import json
from hashlib import sha256
from pathlib import Path

import pytest

from chesssim import bilateral_cp as cp, strength_equivalence as se, strength_retune as rt
from chesssim.qualified_runtime import assets

PLAN = "docs/evidence/strength-equivalence-retune-plan.json"
CURVE = {"nodes": [10_000, 20_000, 40_000, 80_000], "loss": [3.0, 2.0, 2.0, 1.0]}


def test_rules_are_frozen_and_keep_the_criterion():
    assert sha256(json.dumps(rt.RETUNE, sort_keys=True).encode()).hexdigest() == rt.RETUNE_SHA256
    assert rt.RETUNE["base_criterion_sha256"] == se.CRITERION_SHA256
    assert rt.RETUNE["interval_level"] == 0.95 and 0.95 in se.CI_KEY


def test_plan_covers_the_27_registry_engines_with_their_own_profiles():
    plan = rt.load_plan(PLAN)["players"]
    frozen = se.load_plan("docs/evidence/strength-equivalence-frozen-plan.json")["players"]
    status = [p["retune"]["previous_status"] for p in plan.values()]
    assert set(plan) <= set(assets()) and (status.count("INCONCLUSIVE"), status.count("FAIL")) == (15, 12)
    for slug, spec in plan.items():
        assert spec["profile_sha256"] == frozen[slug]["profile_sha256"]
        assert sha256(base64.b64decode(spec["profile_base64"])).hexdigest() == spec["profile_sha256"]
        for p in cp.PHASES:
            curve = spec["curves"][p]
            assert curve["loss"] == sorted(curve["loss"], reverse=True)
            assert se.NODE_FLOOR <= spec["retune"]["start"][p] <= se.NODE_CEILING
            # Only a budget at a limit may leave a gap that the model already expects.
            if spec["retune"]["start"][p] not in (se.NODE_FLOOR, se.NODE_CEILING):
                assert abs(spec["retune"]["expected_gap"][p]) < 0.02


def test_curve_is_inverted_and_reports_its_limits():
    assert rt.curve_loss(CURVE, 10_000) == 3.0 and rt.curve_loss(CURVE, 9e9) == 1.0
    assert rt.curve_cap(CURVE, 2.5) == (14_000, None)
    assert rt.curve_cap(CURVE, 2.0) == (20_000, None)
    assert rt.curve_cap(CURVE, 1.5) == (57_000, None)
    assert rt.curve_cap(CURVE, 5.0) == (10_000, "LOWEST_TESTED")
    assert rt.curve_cap(CURVE, 0.2) == (80_000, "HIGHEST_TESTED")


def _rows(gap, games=200):
    return [{"game": str(g), "phase": p, "stable": True, "peak": True,
             "scores": {"human": {"wp_loss": 2 + gap + (g % 2 - .5)}, "start": {"wp_loss": 2}}}
            for g in range(games) for p in cp.PHASES]


def test_training_moves_the_budget_in_the_right_direction():
    curves = {p: CURVE for p in cp.PHASES}
    own = {"start": dict.fromkeys(cp.PHASES, 20_000), "expected_gap": dict.fromkeys(cp.PHASES, 0.0),
           "model_sd": dict.fromkeys(cp.PHASES, 0.2)}
    weaker, stronger = rt.tune(_rows(.5), own, curves), rt.tune(_rows(-.5), own, curves)
    assert weaker["opening"]["cap"] < 20_000 < stronger["opening"]["cap"]
    assert 0.9 < weaker["opening"]["weight"] < 1 and weaker["opening"]["gap"] == pytest.approx(.5)
    few = rt.tune(_rows(.5, games=4), own, curves)["opening"]
    assert few["weight"] < weaker["opening"]["weight"] and few["gap_used"] < .5


def test_workflow_uses_the_registry_exclusions():
    text = Path(".github/workflows/strength-equivalence-slice.yml").read_text()
    assert "module=strength_retune exclusions=strength-equivalence-frozen-exclusions.json" in text
