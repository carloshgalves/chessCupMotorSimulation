"""Finais já empatados param a partida; registros antigos continuam válidos."""
import random
from types import SimpleNamespace

import chess
import pytest

import qualified_stub
from chesssim import cup_games
from chesssim.cup_rules import normalize, stage_game
from chesssim.endgame import dead_draw, game_outcome, proven_outcome


@pytest.mark.parametrize(("fen", "drawn"), [
    ("8/8/4k3/8/3BK3/8/5n2/8 w - - 0 1", True),   # Fischer x Carlsen
    ("8/8/4k3/8/3NK3/8/5n2/8 w - - 0 1", True),
    ("8/8/4k3/8/3BK3/8/5b2/8 w - - 0 1", True),
    ("8/8/4k3/8/3BK3/8/8/8 w - - 0 1", True),
    ("8/8/4k3/8/3NKN2/8/8/8 w - - 0 1", True),
    ("8/8/4k3/8/3BKN2/8/8/8 w - - 0 1", False),
    ("8/8/4k3/8/3BK1B1/8/8/8 w - - 0 1", False),
    ("8/8/4k3/8/3NKN2/8/5n2/8 w - - 0 1", False),
    ("8/8/4k3/8/3BK3/8/5n1p/8 w - - 0 1", False),
    ("8/8/4k3/8/3RK3/8/5r2/8 w - - 0 1", False),
])
def test_only_endings_without_a_forced_win_stop_the_game(fen, drawn):
    board = chess.Board(fen)
    assert dead_draw(board) is drawn
    outcome = game_outcome(board)
    assert (outcome is not None) is drawn
    if drawn:
        assert outcome.result() == "1/2-1/2"
        assert outcome.termination.name == "INSUFFICIENT_MATERIAL"


def test_a_mate_on_the_board_is_never_turned_into_a_draw():
    board = chess.Board("kb6/8/KN6/8/8/8/8/8 b - - 0 1")
    assert dead_draw(board) and board.is_checkmate()
    assert game_outcome(board).result() == "1-0"


def test_old_records_only_use_the_rule_when_they_declare_it():
    board = chess.Board("8/8/4k3/8/3BK3/8/5n2/8 w - - 0 1")
    assert proven_outcome(board, "INSUFFICIENT_MATERIAL").result() == "1/2-1/2"
    assert proven_outcome(board, "TimeForfeit") is None
    assert proven_outcome(board, None) is None


def moves_to_minor_piece_ending():
    """A legal game that trades down to one minor piece each, plus one extra move."""
    for seed in range(400):
        rng, board = random.Random(seed), chess.Board()
        while board.ply() < 700 and board.outcome(claim_draw=True) is None:
            if dead_draw(board) and board.knights | board.bishops and not (
                    board.has_insufficient_material(chess.WHITE)
                    and board.has_insufficient_material(chess.BLACK)):
                return list(board.move_stack) + [next(iter(board.legal_moves))]
            legal = list(board.legal_moves)
            takes = [m for m in legal if board.is_capture(m)]
            board.push(rng.choice(takes or legal))
    raise AssertionError("no such game")


def test_cup_engines_stop_when_only_a_minor_piece_each_is_left(tmp_path, monkeypatch):
    monkeypatch.setattr(cup_games, "resolve", qualified_stub.resolve)
    line = moves_to_minor_piece_ending()

    class Engine:
        def play(self, board, limit, game, info):
            return SimpleNamespace(move=line[board.ply()])

        def quit(self): pass
        def close(self): pass

    cfg = normalize({"name": "Copa Teste", "preset": "custom",
                     "participants": ["fischer", "tal"],
                     "execution_mode": "engine_full", "personality_mode": "qualified"})
    spec = stage_game({"id": "r01-m01", "round": 1, "players": ["fischer", "tal"]}, cfg, 0, 0)
    game, meta = cup_games.play_cup_game(
        tmp_path, spec, cfg, qualified_stub.snapshot(("fischer", "tal")),
        lambda: False, factory=lambda *a, **k: Engine())
    assert meta["status"] == "COMPLETED"
    assert (meta["result"], meta["termination"]) == ("1/2-1/2", "INSUFFICIENT_MATERIAL")
    assert meta["plies"] == len(line) - 1
    assert proven_outcome(game.end().board(), meta["termination"]).result() == "1/2-1/2"
