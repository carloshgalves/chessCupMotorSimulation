"""Predictive calibration uses held games and held configurations together."""
from copy import deepcopy
from itertools import product

import pytest

from chesssim.response_model import (
    deterministic_design, evaluate_feasibility, fit_response, predict,
)

PHASES = ("opening", "middlegame", "endgame")


def observations(function, values=range(-4, 5), games=24):
    return [dict(recipe_id=f"r{x}", parameters={"x": x}, game=f"g{g}",
                 phase=phase, arm="fit", position_id=f"p{g}-{phase}",
                 delta_cp=function(x, phase))
            for x in values for g in range(games) for phase in PHASES]


def test_linear_effect_is_identified_and_validated_without_group_leakage():
    model = fit_response(observations(lambda x, phase: 2*x), ["x"])
    assert model["status"] == "VALIDATED"
    result = predict(model, {"x": 1.5})
    assert result["phase_delta"]["opening"] == pytest.approx(3)
    assert result["empirical_error_cp"]["opening"] < 1e-8
    for fold in model["validation"]["folds"]:
        assert not set(fold["train_games"]) & set(fold["test_games"])
        assert not set(fold["train_configurations"]) & set(fold["test_configurations"])
    assert model["validation"]["scope"] == "empirical held-game and held-configuration errors"


def test_aliases_do_not_invent_independent_configurations():
    rows = observations(lambda x, p: x, values=[0])
    for i, row in enumerate(rows):
        row["recipe_id"] = f"alias-{i}"
    model = fit_response(rows, ["x"])
    assert model["status"] == "NEED_MEASUREMENTS"
    assert model["configurations"] == 1
    assert evaluate_feasibility(model, [{"x": 0}])["status"] == "NEED_MEASUREMENTS"


@pytest.mark.parametrize("arm", ["tune", "excluded_test", "test", "TEST"])
def test_validation_and_reserved_arms_cannot_enter_training(arm):
    rows = observations(lambda x, p: x)
    rows[0]["arm"] = arm
    with pytest.raises(ValueError, match="FIT"):
        fit_response(rows, ["x"])


def test_measured_curvature_supports_non_monotonic_response():
    model = fit_response(observations(lambda x, p: x*x - 2), ["x"])
    assert model["status"] == "VALIDATED"
    assert model["order"] == 2
    assert predict(model, {"x": 0})["phase_delta"]["endgame"] == pytest.approx(-2)
    assert predict(model, {"x": 1.5})["phase_delta"]["endgame"] == pytest.approx(.25)


def test_outside_measured_region_is_not_a_prediction():
    model = fit_response(observations(lambda x, p: x), ["x"])
    result = predict(model, {"x": 5})
    assert result["status"] == "OUTSIDE_MEASURED_REGION"
    decision = evaluate_feasibility(model, [{"x": 5}])
    assert decision["status"] == "NO_VALIDATED_SOLUTION"
    assert decision["selected"] is None


def test_convex_hull_rejects_unmeasured_corner_inside_coordinate_ranges():
    rows = []
    points = [(x, y) for x in range(4) for y in range(4) if x+y <= 3]
    for i, (x, y) in enumerate(points):
        for game in range(24):
            for phase in PHASES:
                rows.append(dict(recipe_id=str(i), parameters={"x": x, "y": y},
                                 game=str(game), phase=phase, arm="fit", delta_cp=x-y))
    model = fit_response(rows, ["x", "y"])
    assert model["status"] == "VALIDATED"
    assert predict(model, {"x": 2, "y": 2})["status"] == "OUTSIDE_MEASURED_REGION"
    assert predict(model, {"x": 1, "y": 1})["status"] == "PREDICTED"


def test_error_margin_can_reject_nominally_acceptable_mean():
    model = fit_response(observations(lambda x, p: x), ["x"])
    model = deepcopy(model)
    model["validation"]["empirical_error_cp"] = dict.fromkeys(PHASES, 2)
    decision = evaluate_feasibility(model, [{"x": 2}, {"x": 0}])
    assert decision["status"] == "CANDIDATE_REQUIRES_MEASUREMENT"
    assert decision["selected"] == {"x": 0}
    assert decision["candidates"][0]["feasible"] is False
    assert decision["qualification"] is False


def test_missing_phase_cannot_be_modelled_as_zero_loss():
    rows = [r for r in observations(lambda x, p: x) if r["phase"] != "endgame"]
    model = fit_response(rows, ["x"])
    assert model["status"] == "NEED_MEASUREMENTS"
    assert "INSUFFICIENT_PHASE_SUPPORT" in model["reasons"]


def test_design_is_deterministic_discrete_and_excludes_measured_points():
    bounds = {"x": [0, 10], "depth": [10, 20]}
    measured = [{"x": 0, "depth": 10}]
    a = deterministic_design(measured, bounds, limit=12, steps={"x": 2, "depth": 1})
    assert a == deterministic_design(list(reversed(measured)), bounds, limit=12,
                                      steps={"x": 2, "depth": 1})
    assert 2 <= len(a) <= 12
    assert measured[0] not in a
    assert len({tuple(sorted(v.items())) for v in a}) == len(a)
    assert all(0 <= v["x"] <= 10 and v["x"] % 2 == 0 and
               10 <= v["depth"] <= 20 and float(v["depth"]).is_integer() for v in a)


def test_four_factor_hull_rejects_corner_even_inside_all_coordinate_bounds():
    rows = []
    for coordinates in product(range(4), repeat=4):
        if sum(coordinates) > 3:
            continue
        parameters = dict(zip(("a", "b", "c", "d"), coordinates))
        for game in range(12):
            for phase in PHASES:
                rows.append(dict(recipe_id=str(coordinates), parameters=parameters,
                                 game=str(game), phase=phase, arm="fit",
                                 delta_cp=coordinates[0] - coordinates[1]))
    model = fit_response(rows, ["a", "b", "c", "d"])
    assert model["status"] == "VALIDATED"
    assert predict(model, dict.fromkeys(("a", "b", "c", "d"), .75))["status"] == "PREDICTED"
    assert predict(model, dict.fromkeys(("a", "b", "c", "d"), 1))["status"] == "OUTSIDE_MEASURED_REGION"


def test_error_margin_targets_phase_means_and_positions_do_not_overweight_game():
    rows = observations(lambda x, p: 2*x)
    extra = []
    for row in rows:
        if row["game"] == "g0":
            row["delta_cp"] += 600
            extra.extend({**row, "position_id": row["position_id"] + f"-{i}"} for i in range(30))
    model = fit_response(rows + extra, ["x"])
    assert model["status"] == "VALIDATED"
    assert predict(model, {"x": 0})["delta_cp"] == pytest.approx(25)
    assert model["validation"]["empirical_error_cp"]["opening"] == pytest.approx(75)
    assert model["validation"]["confidence_level"] is None


def test_identical_coordinates_and_position_cannot_have_conflicting_scores():
    rows = observations(lambda x, p: x)
    rows.append({**rows[0], "recipe_id": "renamed", "delta_cp": 100})
    with pytest.raises(ValueError, match="Conflicting"):
        fit_response(rows, ["x"])


def test_unproven_observation_cannot_enter_model():
    rows = observations(lambda x, p: x)
    rows[0]["model_eligible"] = False
    with pytest.raises(ValueError, match="eligibility"):
        fit_response(rows, ["x"])


def test_reference_changes_require_a_new_comparable_measurement_cohort():
    rows = observations(lambda x, p: x)
    for row in rows:
        row["reference_id"] = row["position_id"]
    rows[1]["reference_id"] = "different-depth-or-move-set"
    with pytest.raises(ValueError, match="Incomparable"):
        fit_response(rows, ["x"])


def test_design_preserves_continuous_log_nodes_and_discrete_depth():
    bounds = {"log_node_cap": [9.21, 15.42], "depth": [6, 24]}
    design = deterministic_design([], bounds, steps={"depth": 1}, limit=8)
    assert all(float(point["depth"]).is_integer() for point in design)
    assert any(not float(point["log_node_cap"]).is_integer() for point in design)
