from chesssim import cp_global_policy as p
from chesssim.bilateral_cp import PHASES


def summary(delta, n=90):
    return {"delta_cp": delta, "numeric": n, "coverage": 1,
            "phase_support": dict.fromkeys(PHASES, 30),
            "phase_delta": dict.fromkeys(PHASES, delta),
            "severe_gap": 0, "mate_gap": 0}


def test_relaxed_development():
    assert p.development_ok(summary(-2.59), summary(.47))
    assert not p.development_ok(summary(3.01), summary(0))
    assert not p.development_ok(summary(0), summary(5.01))


def test_global_target_and_incomplete():
    r = p.classify(summary(-2), summary(2), summary(0))
    assert r["category"] == "A" and r["complete"]
    assert not r["activation"]
    assert not p.classify(summary(0))["complete"]
    assert p.classify(summary(-12), summary(12), summary(0))["category"] == "D"


def test_select_without_test():
    assert p.select({"a": summary(-2), "b": summary(1)},
                    {"a": summary(2), "b": summary(2)}) == "a"


def test_refinement_uses_global_target_without_rejecting_test():
    from chesssim.bilateral_cp_global import needs_refinement, in_band
    fit, tune = {"a": summary(2)}, {"a": summary(2)}
    assert in_band(fit, tune, "a")
    assert needs_refinement(False, fit, tune, "a")
    assert not needs_refinement(True, fit, tune, "a")
    assert not needs_refinement(False, {"a": summary(.8)}, tune={"a": summary(.9)}, key="a")


def test_cost_breaks_equivalent_recipe_tie():
    fit = {"a": summary(.5), "b": summary(.5)}
    tune = {"a": summary(.5), "b": summary(.5)}
    cases = {"a": ("individual", 16, 5000000), "b": ("individual", 16, 1600000)}
    assert p.select(fit, tune, cases) == "b"
    assert p.select(fit, tune, cases, {"a": 900000, "b": 1000000}) == "a"
    assert p.select(fit, tune, cases, {"a": None, "b": 1000000}) == "b"


def test_measured_cost_requires_complete_telemetry():
    rows = [{"telemetry": {"a": {"nodes": 100}}}, {"telemetry": {"a": {"nodes": 300}}}]
    assert p.measured_cost(rows, "a") == 200
    assert p.measured_cost(rows, "b") is None
    assert p.measured_cost(rows + [{}], "a") is None


def test_invalid_candidates_rank_by_phase_without_passing_gate():
    a, b = summary(12), summary(.5)
    a["phase_delta"] = dict.fromkeys(PHASES, 30)
    b["phase_delta"] = dict.fromkeys(PHASES, 15)
    assert p.select({"baseline": a, "better": b}, {"baseline": a, "better": b}) == "better"
    assert not p.development_ok(b, b)


def test_retry_grid_excludes_previous_recipes():
    from chesssim.bilateral_cp_global import recovery_cases
    baseline = ("individual", 20, 5000000)
    old = {"slug": "chiburdanidze", "coarse_cases": {"old": ["individual", 15, 1200000]},
           "passes": [{"cases": {"baseline": baseline}}]}
    cases, seen = recovery_cases(dict.fromkeys(("individual", "toward", "away", "restriction")), baseline, old)
    assert cases["baseline"] == baseline
    assert all(v not in seen for k, v in cases.items() if k != "baseline")
    assert 1 < len(cases) <= 13

def test_wave_two_targeted_grid_is_bounded_and_excludes_old_anchor_recipe():
    from chesssim.bilateral_cp_global import recovery_cases
    baseline = ("individual", 20, 5000000)
    old = {"slug": "leko", "recipe": ["restriction", 22, 5000000],
           "coarse_cases": {"seen": ["restriction", 21, 5000000]},
           "passes": [{"cases": {"old": ["restriction", 22, 5000000]}}]}
    players = dict.fromkeys(("individual", "retry-anchor", "retry-final-down", "retry-final-up",
                             "retry-mid-down", "retry-mid-up"))
    cases, seen = recovery_cases(players, baseline, old)
    assert ("retry-anchor", 21, 5000000) in seen
    assert all(v not in seen for k, v in cases.items() if k != "baseline")
    assert 1 < len(cases) <= 13


def test_fresh_confirmation_excludes_game_and_position_overlap():
    from collections import defaultdict
    from chesssim.cp_global_followup import pick_fresh
    old = [{"game": "old", "fen": "a b c d 0 1"}]
    group = defaultdict(list, {"opening": [
        {"game": "old", "fen": "e f g h 0 1", "id": "a"},
        {"game": "other", "fen": "a b c d 1 2", "id": "b"},
        {"game": "new", "fen": "i j k l 0 1", "id": "c"}]})
    assert [r["game"] for r in pick_fresh(group, old)] == ["new"]


def test_robust_development_selection_prefers_phase_headroom():
    a, b = summary(0), summary(1)
    a["phase_delta"] = dict(zip(PHASES, (9, -9, 0)))
    b["phase_delta"] = dict(zip(PHASES, (3, -2, 2)))
    assert p.select({"a": a, "b": b}, {"a": a, "b": b}, robust=True) == "b"
