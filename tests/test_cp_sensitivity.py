from chesssim import cp_sensitivity as s
from chesssim import cp_global_policy as p
from chesssim.bilateral_cp import PHASES


def panel(delta, gaps):
    return {"delta_cp": delta, "numeric": 90, "coverage": 1,
            "phase_support": dict.fromkeys(PHASES, 30),
            "phase_delta": dict(zip(PHASES, gaps)), "severe_gap": 0, "mate_gap": 0}


def test_sample_is_balanced_and_deterministic():
    rows = [{"id": f"{phase}-{i}", "phase": phase} for phase in PHASES for i in range(30)]
    got = s.sample(rows)
    assert len(got) == 30 and got == s.sample(rows)
    assert all(sum(x["phase"] == phase for x in got) == 10 for phase in PHASES)


def test_joint_selection_does_not_prefer_large_panel_violation():
    a, b = panel(1.53, (1, 9.64, 2)), panel(.616, (1, 10.833, 10.885))
    t = {"a": panel(6.45, (1, 9.64, 2)), "b": panel(-.348, (1, 1, 1))}
    cases = {"a": ("a", 16, 5000000), "b": ("b", 15, 3500000)}
    assert s.select({"a": a, "b": b}, t, cases, {}) == "b"
    assert not p.development_ok(b, t["b"])


def test_fingerprint_screen_keeps_control_and_distinct_choices(monkeypatch):
    monkeypatch.setattr(s.cp, "stats", lambda rows, k: panel(0, (0, 0, 0)))
    cases = {k: (k, 16, 1000000) for k in ("baseline", "previous-anchor", "a", "b", "c", "d")}
    rows = [{"moves": dict.fromkeys(cases, "e2e4")} for _ in range(30)]
    rows[0]["moves"]["c"] = "d2d4"
    chosen, audit = s.screen(cases, rows, limit=4)
    assert {"baseline", "previous-anchor", "c"} <= set(chosen)
    assert len(chosen) == 4 and audit["distinct_move_fingerprints"] == 2
