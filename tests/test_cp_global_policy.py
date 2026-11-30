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
