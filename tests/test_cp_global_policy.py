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
