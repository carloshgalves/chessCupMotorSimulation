import chess

from chesssim import cp_preference_pilot as pilot


def test_guarded_choices_prefer_player_signal_and_preserve_anchor_when_unsafe():
    board = chess.Board()
    options = {"e2e4": 0, "g1f3": 0}
    vectors = pilot.feature_rows(board, options)
    weights = [0, 0, 0, -2, 0, 0, 0, 0]
    assert pilot.choose(options, vectors, "e2e4", weights, 1) == "g1f3"
    assert pilot.choose(options, vectors, "e2e4", weights, 0) == "e2e4"
    assert pilot.choose({"g1f3": 0}, vectors, "e2e4", weights, 1) == "e2e4"
    assert board == chess.Board()


def test_fit_uses_observed_choices_by_phase_and_excludes_unavailable_decisions():
    board = chess.Board()
    row = {"prefix": [], "fen": board.fen(), "move": "g1f3", "phase": "opening",
           "options": {"e2e4": 0, "g1f3": 0}, "arm": "fit", "anchor": "e2e4"}
    missing = {**row, "move": "a2a3"}
    weights, support = pilot.fit_preferences([row] * 8 + [missing] * 20)
    assert support == {"opening": 8, "middlegame": 0, "endgame": 0}
    vectors = pilot.feature_rows(board, row["options"])
    assert pilot.choose(row["options"], vectors, "e2e4", weights["opening"], 1) == "g1f3"
    assert not any(weights["endgame"])


def test_global_held_positions_exclude_shared_trajectories_and_transpositions():
    board = chess.Board()
    first = {"game": "one", "fen": board.fen()}
    board.push_uci("e2e4")
    peer = {"game": "two", "fen": board.fen()}
    transposed = {"game": "three", "fen": board.fen().rsplit(" ", 2)[0] + " 6 16"}
    board.push_uci("e7e5")
    clean = {"game": "four", "fen": board.fen()}
    assert pilot.without_overlap([first, peer, transposed, clean],
                                 [{**peer, "game": "one"}]) == [clean]


def test_deep_confirmation_keeps_anchor_when_guard_exceeded_or_mate():
    class ForcedScores:
        def __init__(self, score):
            self.score = score

        def analyse(self, board, limit, root_moves, **_):
            assert limit.depth == pilot.CONFIRM_DEPTH
            move, = root_moves
            pov = self.score if move.uci() == "g1f3" else chess.engine.Cp(20)
            return {"score": chess.engine.PovScore(pov, board.turn),
                    "depth": limit.depth, "pv": root_moves}

    board = chess.Board()
    assert pilot.confirm(ForcedScores(chess.engine.Cp(-5)), board, "g1f3", "e2e4") == "g1f3"
    assert pilot.confirm(ForcedScores(chess.engine.Cp(-6)), board, "g1f3", "e2e4") == "e2e4"
    assert pilot.confirm(ForcedScores(chess.engine.Mate(2)), board, "g1f3", "e2e4") == "e2e4"
