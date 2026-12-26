"""Cross-validation: the recipe that plays a game never saw that game."""
import base64
import json
import random
from hashlib import sha256
from pathlib import Path

import pytest

from chesssim import bilateral_cp as cp, strength_crossfit as cf, strength_equivalence as se
from chesssim.qualified_runtime import assets

PLAN = "docs/evidence/strength-equivalence-crossfit-plan.json"
GRID = {p: [10_000, 20_000, 40_000] for p in cp.PHASES}


@pytest.fixture(autouse=True)
def quick_bootstrap(monkeypatch):
    monkeypatch.setitem(se.CRITERION, "bootstraps", 200)


def table(games=60, per_phase=4, noise=2.0, seed=3):
    """Level 1 matches the player; levels 0 and 2 are weaker and stronger."""
    rng, rows = random.Random(seed), []
    for g in range(games):
        for p in cp.PHASES:
            for i in range(per_phase):
                human = 3 + rng.uniform(-noise, noise)
                scores = {"human": {"wp_loss": human, "severe": False}}
                moves = {"human": "a"}
                for level, loss in enumerate((5, 3, 1)):
                    scores[f"own:{level}"] = {"wp_loss": loss + rng.uniform(-noise, noise), "severe": False}
                    moves[f"own:{level}"] = "a" if rng.random() < .6 else "b"
                    moves[f"control:{level}"] = "a" if rng.random() < .3 else "b"
                rows.append({"id": f"{g}{p}{i}", "game": f"g{g}", "phase": p, "peak": True, "stable": True,
                             "move": "a", "moves": moves, "scores": scores})
    return cf.assign_folds(rows)


def test_rules_are_frozen_and_keep_the_criterion():
    assert sha256(json.dumps(cf.CROSSFIT, sort_keys=True).encode()).hexdigest() == cf.CROSSFIT_SHA256
    assert cf.CROSSFIT["base_criterion_sha256"] == se.CRITERION_SHA256
    assert cf.CROSSFIT["reference_depths"][:len(se.REF_DEPTHS)] == list(se.REF_DEPTHS)
    for attempt, level in cf.CROSSFIT["interval_level_by_attempt"].items():
        assert level in se.CI_KEY and level == pytest.approx(1 - 0.10 / int(attempt))


def test_plan_is_bound_to_the_frozen_rules():
    plan = cf.load_plan(PLAN)["players"]
    assert set(plan) == {"euwe", "kosteniuk", "morphy", "staunton", "zukertort"} and not set(plan) & set(assets())
    for spec in plan.values():
        own = spec["crossfit"]
        assert str(own["attempt"]) in cf.CROSSFIT["interval_level_by_attempt"]
        assert set(own["variants"]) <= set(cf.SHARES)
        assert sha256(base64.b64decode(spec["profile_base64"])).hexdigest() == spec["profile_sha256"]
        for phase, caps in own["grid"].items():
            ceiling = 2 * se.NODE_CEILING if phase == "opening" else se.NODE_CEILING
            assert caps == sorted(set(caps)) and se.NODE_FLOOR <= caps[0] and caps[-1] <= ceiling


def test_folds_keep_games_whole():
    rows = table()
    fold = {}
    for r in rows:
        assert fold.setdefault(r["game"], r["fold"]) == r["fold"]
    assert set(fold.values()) == set(range(cf.CROSSFIT["folds"]))


def test_matching_level_is_found_and_passes():
    result = cf.crossfit(table(), table(), ["own"], GRID, 0.975)
    assert result["decision"]["outcome"] == "PRODUCT_PASS"
    assert result["final"]["recipes"]["endgame"]["cap"] == 20_000
    assert "ci975" in result["confirmation"]["pooled"]


def test_noisy_or_unmatched_player_does_not_pass():
    noisy = table(noise=40.0)
    assert cf.crossfit(noisy, noisy, ["own"], GRID, 0.975)["decision"]["outcome"] != "PRODUCT_PASS"
    weak = table()
    for r in weak:
        r["scores"]["human"]["wp_loss"] = 9.0
    assert cf.crossfit(weak, weak, ["own"], GRID, 0.975)["decision"]["outcome"] == "FAIL"


def test_held_out_games_never_choose_their_own_recipe():
    rows = table()
    before = cf.crossfit(rows, rows, ["own"], GRID, 0.975)["folds"]["0"]
    for r in rows:
        if r["fold"] == 0:
            r["scores"]["human"]["wp_loss"] = 50.0
    assert cf.crossfit(rows, rows, ["own"], GRID, 0.975)["folds"]["0"] == before


def test_unstable_rows_without_scores_only_reduce_coverage():
    rows = table()
    for r in rows[::5]:
        r.update(stable=False, scores={})
    result = cf.crossfit(rows, rows, ["own"], GRID, 0.975)
    assert "STABLE_COVERAGE" in result["decision"]["reasons"]


def test_workflow_runs_the_crossfit_module():
    text = Path(".github/workflows/strength-equivalence-slice.yml").read_text()
    assert "module=strength_crossfit" in text and "base%-crossfit" in text
