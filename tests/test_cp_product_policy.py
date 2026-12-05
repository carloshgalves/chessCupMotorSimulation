from copy import deepcopy

from chesssim.cp_product_policy import assess, PHASES


def sample(delta=0, support=8, games=20):
    return {"delta_cp": delta, "numeric": 3 * support, "games": games, "coverage": .80,
            "phase_support": dict.fromkeys(PHASES, support),
            "phase_delta": dict.fromkeys(PHASES, delta), "severe_gap": 0, "mate_gap": 0,
            "ci95": [-20, 20]}


def test_product_policy_accepts_uncertain_and_small_but_present_sample():
    p = sample()
    assert assess(p, p, p)["eligible"]
    assert assess(p, p, {**p, "ci95": None})["eligible"]


def test_numeric_gates_are_not_waived():
    p = sample()
    assert not assess(p, p, None)["eligible"]
    assert not assess(p, p, sample(5.01))["eligible"]
    assert not assess(sample(3), sample(4), sample(4))["eligible"]
    bad = deepcopy(p)
    bad["phase_delta"]["endgame"] = 10.01
    assert not assess(p, p, bad)["eligible"]
    assert not assess(p, p, sample(support=7))["eligible"]
    assert not assess(p, p, sample(games=19))["eligible"]
    assert not assess(p, p, {**p, "coverage": .79})["eligible"]
    assert not assess(p, p, {**p, "mate_gap": .051})["eligible"]
