from chesssim.cp_directional import error_signal, probes


def panel(delta, phase=None):
    return {"delta_cp": delta, "numeric": 90,
            "phase_delta": phase or dict.fromkeys(("opening", "middlegame", "endgame"), delta)}


def test_positive_reduces_search_and_negative_increases():
    anchor = ("individual", 16, 2_000_000)
    pos = probes(anchor, panel(7), panel(8))
    neg = probes(anchor, panel(-7), panel(-8))
    assert pos[0][1] < 16 and pos[1][2] < 2_000_000
    assert neg[0][1] > 16 and neg[1][2] > 2_000_000
    assert error_signal(panel(1), panel(-8)) == -8
    assert error_signal(panel(8), panel(-8)) == 0


def test_measured_bracket_uses_interpolation_not_extrapolation():
    anchor = ("individual", 16, 2_000_000)
    old = [("individual", 14, 2_000_000), ("individual", 18, 2_000_000)]
    got = probes(anchor, panel(7), panel(8), [(old[0], -2), (old[1], 6)], seen=old)
    assert got[0] == ("individual", 15, 2_000_000)
    assert not set(old) & set(got)
    assert len(got) == len(set(got)) <= 12


def test_phase_direction_and_limits_preserve_fixed_recipe():
    anchor = ("individual", 24, 5_000_000)
    p = panel(.1, {"opening": 1, "middlegame": -2, "endgame": 16})
    got = probes(anchor, p, p, alternatives=("retry-mid-up", "retry-final-up", "retry-final-down"))
    names = [r[0] for r in got]
    assert names.index("retry-final-down") < names.index("retry-final-up")
    assert all(6 <= d <= 24 and 50_000 <= n <= 5_000_000 for _, d, n in got)
