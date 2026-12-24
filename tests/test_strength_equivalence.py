"""Strength-first calibration keeps selection on FIT and a frozen decision rule."""
import json
from hashlib import sha256

import pytest

from chesssim import qualified_runtime as qr, strength_equivalence as se


def test_criterion_is_frozen_by_hash():
    digest = sha256(json.dumps(se.CRITERION, sort_keys=True).encode()).hexdigest()
    assert digest == se.CRITERION_SHA256
    plan = json.load(open("docs/evidence/strength-equivalence-plan.json"))
    assert plan["criterion_sha256"] == se.CRITERION_SHA256
    registry = json.load(open("src/chesssim/data/qualified_game_assets.json"))["players"]
    released = {s for s, a in registry.items() if a.get("partition_version") == qr.STRENGTH_PARTITION}
    assert set(plan["players"]) & set(registry) == released


def test_strength_releases_replay_the_frozen_decision():
    released = {s: a for s, a in qr.assets().items() if a.get("partition_version") == qr.STRENGTH_PARTITION}
    assert qr.STRENGTH_CRITERION == se.CRITERION_SHA256
    assert set(released) == {"caruana", "gelfand", "hou-yifan", "karjakin", "leko", "nepomniachtchi",
                             "pillsbury", "polugaevsky", "reshevsky", "svidler"}
    launch = json.load(open("docs/evidence/conversion-review-launch.json"))["candidates"]
    for slug, asset in released.items():
        assert se.decide(asset["evidence"])["outcome"] == "PRODUCT_PASS"
        assert asset["qualification_report_sha256"] == launch[slug]["report_sha256"]
        assert asset["qualification_run_id"] == int(launch[slug]["run"])
        bad = json.loads(json.dumps(asset))
        bad["evidence"]["ci90"]["global"][1] = 0.6
        with pytest.raises(ValueError, match="evidence"):
            qr.check_strength_release(slug, bad)


def test_win_probability_compresses_decided_positions():
    best, chosen = {"cp": 900, "mate": None}, {"cp": 600, "mate": None}
    tail = se.decision_metric(best, chosen)
    equal = se.decision_metric({"cp": 150, "mate": None}, {"cp": -150, "mate": None})
    assert tail["cp_loss"] == equal["cp_loss"] == 300
    assert tail["wp_loss"] < equal["wp_loss"] / 3
    mate = se.decision_metric({"cp": None, "mate": 3}, {"cp": 0, "mate": None})
    assert mate["wp_loss"] == pytest.approx(50) and mate["severe"] and mate["cp_loss"] is None
    assert se.decision_metric({"cp": 10, "mate": None}, {"cp": 40, "mate": None})["wp_loss"] == 0


def test_isotonic_fit_enforces_monotone_strength():
    assert se.isotonic_decreasing([5, 4, 4.5, 2, 2.5, 1]) == pytest.approx([5, 4.25, 4.25, 2.25, 2.25, 1])


def _curve(values, human):
    phases = dict.fromkeys(se.cp.PHASES)
    curve = {"human": {"macro": human, "phase": {p: human for p in phases}}}
    for i, v in enumerate(values):
        curve[f"L{i:02}"] = {"macro": v, "phase": {p: v for p in phases}}
    return curve


def test_budget_interpolates_in_log_nodes_and_reports_bounds():
    n = len(se.LADDER)
    values = [10 - i * 0.5 for i in range(n)]
    i = len(se.DEPTH_LEVELS) + 2  # between 40k and 80k nodes
    target = (values[i] + values[i + 1]) / 2
    chosen = se.choose_budget(_curve(values, target))
    assert chosen["depth"] == se.LADDER_DEPTH and 40_000 < chosen["cap"] < 80_000
    assert chosen["cap"] == 57_000 and chosen["bound"] is None
    assert se.choose_budget(_curve(values, 99))["bound"] == "FLOOR"
    assert se.choose_budget(_curve(values, -1))["bound"] == "CEILING"


def _rows(diff_by_phase, games=40, style=0):
    rows = []
    for g in range(games):
        for p in se.cp.PHASES:
            d = diff_by_phase[p] + (0.4 if g % 2 else -0.4)
            human = 2.0
            rows.append({"game": f"g{g}", "phase": p, "arm": "tune", "stable": True,
                         "moves": {"human": "a", "candidate": "a" if g % 3 else "b",
                                   "control": "a" if (g % 3 and g % 7 > style) else "b"},
                         "scores": {"human": {"wp_loss": human, "severe": False},
                                    "candidate": {"wp_loss": human - d, "severe": False}}})
    return rows


def test_equivalence_passes_inside_margins_and_fails_outside():
    ok = se.decide(se.confirmation_stats(_rows({"opening": 0.1, "middlegame": -0.2, "endgame": 0.0})))
    assert ok["outcome"] == "PRODUCT_PASS"
    bad = se.decide(se.confirmation_stats(_rows({"opening": 0.1, "middlegame": 1.6, "endgame": 0.0})))
    assert bad["outcome"] == "FAIL" and "PHASE_POINT_MIDDLEGAME" in bad["reasons"]


def test_too_few_games_is_inconclusive_not_failed():
    out = se.decide(se.confirmation_stats(_rows({p: 0.0 for p in se.cp.PHASES}, games=6)))
    assert out["outcome"] == "INCONCLUSIVE"


def test_panels_keep_arms_disjoint_and_skip_used_reserved_positions():
    used = {"fit": {"games": [], "positions": []}, "tune": {"games": [], "positions": []},
            "test": {"games": ["seen"], "positions": [se.hashed("x")]}}
    assert se.hashed("x") in used["test"]["positions"]
    assert se.fen_key("r1b k - - 0 1") == "r1b k - -"


def test_phase_fallback_is_frozen_and_only_for_strength_shape_failures():
    digest = sha256(json.dumps(se.PHASE_FALLBACK, sort_keys=True).encode()).hexdigest()
    assert digest == se.PHASE_FALLBACK_SHA256
    assert se.PHASE_FALLBACK["base_criterion_sha256"] == se.CRITERION_SHA256
    assert se.fallback_eligible({"outcome": "FAIL", "reasons": ["PHASE_POINT_ENDGAME"], "wide": []})
    assert se.fallback_eligible({"outcome": "INCONCLUSIVE", "reasons": [], "wide": ["GLOBAL_INTERVAL"]})
    assert not se.fallback_eligible({"outcome": "FAIL", "reasons": ["STYLE_BELOW_CONTROL"], "wide": []})
    assert not se.fallback_eligible({"outcome": "FAIL", "reasons": ["PHASE_POINT_OPENING", "SEVERE_GAP"], "wide": []})
    assert not se.fallback_eligible({"outcome": "INCONCLUSIVE", "reasons": [], "wide": ["STYLE_INTERVAL"]})
    assert not se.fallback_eligible({"outcome": "PRODUCT_PASS", "reasons": [], "wide": []})


def test_fallback_decision_uses_wider_interval():
    rows = _rows({"opening": 0.1, "middlegame": -0.2, "endgame": 0.0})
    stats = se.confirmation_stats(rows, level=0.95)
    assert stats["interval_level"] == 0.95 and "ci95" in stats and "ci90" not in stats
    narrow = se.confirmation_stats(rows)["ci90"]["global"]
    assert stats["ci95"]["global"][0] <= narrow[0] and stats["ci95"]["global"][1] >= narrow[1]
    assert se.decide(stats)["outcome"] in ("PRODUCT_PASS", "INCONCLUSIVE")


def test_runtime_phase_recipes_are_validated_and_applied(monkeypatch):
    import chess
    from chesssim import qualified_runtime as qr
    recipes = {"opening": {"depth": 24, "cap": 40_000}, "middlegame": {"depth": 24, "cap": 80_000},
               "endgame": {"depth": 6, "cap": 10_000}}
    registry = {"x": {"depth": 24, "uci_node_cap": 40_000, "phase_recipes": recipes},
                "y": {"depth": 16, "uci_node_cap": 5_000_000}}
    monkeypatch.setattr(qr, "assets", lambda: registry)
    resources = {"depths": {"x": 24, "y": 16}, "node_caps": {"x": 40_000, "y": 5_000_000},
                 "phase_recipes": {"x": recipes}}
    board = chess.Board()
    assert qr.turn_limit(resources, "x", board) == (24, 40_000)
    assert qr.turn_limit(resources, "y", board) == (16, 5_000_000)
    ending = chess.Board("8/5k2/8/8/8/8/3K4/6R1 w - - 0 60")
    assert qr.turn_limit(resources, "x", ending) == (6, 10_000)
    assert "phase-white=opening:24/40000" in qr.search_limit(resources, "x", "y")
    with pytest.raises(ValueError, match="phase recipes mismatch"):
        qr.turn_limit({**resources, "phase_recipes": {}}, "x", board)
    with pytest.raises(ValueError, match="Invalid qualified phase recipes"):
        qr.asset_phase_recipes({"phase_recipes": {"opening": {"depth": 24, "cap": 5}}})


class _Reference:
    """Scripted Stockfish: depths listed in ``endless`` stop short of the limit."""
    def __init__(self, endless=(), unstable=()):
        self.endless, self.unstable, self.caps = endless, unstable, set()

    def analyse(self, board, limit, multipv=None, root_moves=None, game=None, info=None):
        import chess
        assert info == chess.engine.INFO_ALL
        self.caps.add(limit.nodes)
        depth = limit.depth - 1 if limit.depth in self.endless else limit.depth
        def line(move, cp):
            return {"depth": depth, "pv": [move], "score": chess.engine.PovScore(chess.engine.Cp(cp), board.turn)}
        if multipv:
            return [line(m, 100) for m in list(board.legal_moves)[:2]]
        return line(root_moves[0], 0 if limit.depth in self.unstable else 100)


def _measured(ref):
    import chess
    row = {"id": "x", "prefix": [], "fen": chess.STARTING_FEN, "move": "e2e4", "phase": "opening"}
    got = se.measure_rows(ref, {}, {}, [row], set())
    se.verify_measured(got, [row], {}, set())
    return got[0], row


def test_endless_reference_search_marks_the_position_unstable():
    ok, _ = _measured(ref := _Reference())
    assert ok["stable"] and not ok["reference_truncated"] and ref.caps == {se.REFERENCE_NODE_CAP}
    late, row = _measured(_Reference(endless=(28,), unstable=(24,)))
    assert not late["stable"] and late["reference_truncated"] and len(late["reference"]) == 1
    first, _ = _measured(_Reference(endless=(24,)))
    assert first["reference"] == [] and first["scores"] == {} and not first["stable"]
    with pytest.raises(ValueError):
        se.verify_measured([{**late, "stable": True}], [row], {}, set())
    with pytest.raises(ValueError):
        se.verify_measured([{**late, "reference_truncated": False, "stable": True}], [row], {}, set())
    assert se.confirmation_stats([{**first, "game": "g"}])["coverage"] == 0


def test_frozen_plan_players_have_a_baseline_or_registry_binding():
    for slug in json.load(open("docs/evidence/strength-equivalence-frozen-plan.json"))["players"]:
        assert isinstance(se.baseline_record(slug), dict)
    with pytest.raises(ValueError, match="Missing baseline"):
        se.baseline_record("nobody")
