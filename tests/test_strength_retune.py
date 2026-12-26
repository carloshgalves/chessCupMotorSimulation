"""Registry retune: computed starts, one correction, disjoint confirmation."""
import base64
import json
from hashlib import sha256
from pathlib import Path

import pytest

from chesssim import bilateral_cp as cp, strength_equivalence as se, strength_retune as rt, strength_revision as rv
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


def test_only_the_opening_goes_beyond_five_million():
    curves = next(iter(rt.load_plan(PLAN)["players"].values()))["curves"]
    assert curves["opening"]["nodes"][-1] == 10_000_000 and curves["opening"]["loss"][-1] > 0
    assert {curves[p]["nodes"][-1] for p in ("middlegame", "endgame")} == {se.NODE_CEILING}
    longer = rt.extend({"nodes": [2_500_000, 5_000_000], "loss": [1.2, 1.1]})
    assert longer["loss"][-1] == pytest.approx(1.0) and rt.curve_cap(longer, 1.05) == (7_070_000, None)
    assert rt.curve_cap(longer, .5) == (10_000_000, "HIGHEST_TESTED")


def _rows(gap, games=200):
    return [{"game": str(g), "phase": p, "stable": True, "peak": True,
             "scores": {"human": {"wp_loss": 2 + gap + (g % 2 - .5)}, "start": {"wp_loss": 2}}}
            for g in range(games) for p in cp.PHASES]


def test_training_moves_the_budget_in_the_right_direction():
    curves = {p: CURVE for p in cp.PHASES}
    own = {"start": dict.fromkeys(cp.PHASES, 20_000), "expected_gap": dict.fromkeys(cp.PHASES, 0.0),
           "model_sd": dict.fromkeys(cp.PHASES, 0.2)}
    prior = {p: {"shift": 0.0, "sd": 0.2} for p in cp.PHASES}
    weaker, stronger = rt.tune(_rows(.5), own, curves, prior), rt.tune(_rows(-.5), own, curves, prior)
    assert weaker["opening"]["cap"] < 20_000 < stronger["opening"]["cap"]
    assert 0.9 < weaker["opening"]["weight"] < 1 and weaker["opening"]["gap"] == pytest.approx(.5)
    few = rt.tune(_rows(.5, games=4), own, curves, prior)["opening"]
    assert few["weight"] < weaker["opening"]["weight"] and few["gap_used"] < .5
    # The deviation seen in the other players pulls a noisy phase the same way.
    pulled = rt.tune(_rows(0, games=4), own, curves, {p: {"shift": -.4, "sd": .2} for p in cp.PHASES})["opening"]
    assert pulled["gap_used"] < 0 and pulled["cap"] > 20_000


def test_prior_measures_the_bias_and_the_true_spread():
    own = {"expected_gap": dict.fromkeys(cp.PHASES, 0.0)}
    seeds = {s: {str(i): r for i, r in enumerate(_rows(g))} for s, g in zip("abcdefghi", [-.6, -.4, -.2] * 3)}
    found = rt.training_prior(dict.fromkeys(seeds, own), seeds)["middlegame"]
    assert found["shift"] == pytest.approx(-.4, abs=.01) and found["sd"] == .2 and found["players"] == 9
    few = rt.training_prior({"a": own}, {"a": seeds["a"]})["middlegame"]
    assert few == {"shift": 0.0, "sd": 0.5, "players": 1}


def test_a_weak_phase_blocks_the_pass():
    def bar(opening, outcome):
        decision = {"outcome": outcome}
        rv.bar_weak({"point": {"phase": {"opening": opening, "middlegame": -.5, "endgame": .9}}}, decision)
        return decision
    assert bar(-.51, "PRODUCT_PASS") == {"outcome": "INCONCLUSIVE", "weak": ["WEAK_OPENING"]}
    assert bar(-.5, "PRODUCT_PASS") == {"outcome": "PRODUCT_PASS", "weak": []}
    assert bar(-.9, "FAIL")["outcome"] == "FAIL"


def _journal(path, rows):
    previous, lines = "b", [json.dumps({"binding": "b"})]
    for row in rows:
        current = cp.digest([previous, row])
        lines.append(json.dumps({"previous": previous, "hash": current, "row": row}))
        previous = current
    path.write_text("\n".join(lines) + "\n")


def test_carried_rows_keep_their_chain_and_digest(tmp_path):
    rows = [{"id": str(i), "phase": "opening"} for i in range(3)]
    path = tmp_path / "training-s0.jsonl"
    _journal(path, rows)
    whole = rt.read_seed(tmp_path)
    assert list(whole) == ["0", "1", "2"]
    path.write_text(path.read_text() + '{"cut')
    assert rt.read_seed(tmp_path) == whole
    with pytest.raises(ValueError, match="differ from the plan"):
        rt.carried(tmp_path, [], {"seed": {"rows": 3, "sha256": "other"}})
    with pytest.raises(ValueError, match="outside the panel"):
        rt.carried(tmp_path, rows[:2], {"seed": {"rows": 3, "sha256": cp.digest(whole)}})
    path.write_text(path.read_text().replace('"id": "1"', '"id": "9"'))
    with pytest.raises(ValueError, match="hash mismatch"):
        rt.read_seed(tmp_path)
    assert rt.carried(tmp_path, rows, {}) == {}


def test_workflow_uses_the_registry_exclusions():
    text = Path(".github/workflows/strength-equivalence-slice.yml").read_text()
    assert "path: seed-segment" in text and "state/seed/" in text
    assert "module=strength_retune exclusions=strength-equivalence-frozen-exclusions.json" in text
