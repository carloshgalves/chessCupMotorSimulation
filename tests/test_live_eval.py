"""Avaliação ao vivo: opcional, limitada e sempre na visão das brancas."""
import json
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import chess
import pytest

from chesssim import live_eval
from chesssim.live_eval import LiveEvaluator, find_stockfish
from test_arena import arena_server, rodent_stub  # noqa: F401

needs_stockfish = pytest.mark.skipif(find_stockfish() is None, reason="Requires Stockfish")


def test_without_stockfish_the_feature_is_simply_unavailable(monkeypatch):
    monkeypatch.setenv("CHESSSIM_STOCKFISH", "/nao/existe")
    evaluator = LiveEvaluator()
    assert evaluator.evaluate(chess.STARTING_FEN) == {"available": False}
    evaluator.shutdown()


def test_finished_and_invalid_positions_never_reach_the_engine(monkeypatch):
    monkeypatch.setattr(live_eval.chess.engine.SimpleEngine, "popen_uci",
                        lambda *a, **k: pytest.fail("engine started"))
    evaluator = LiveEvaluator("/usr/games/stockfish")
    assert evaluator.evaluate("8/8/4k3/8/3BK3/8/5n2/8 w - - 0 1")["result"] == "1/2-1/2"
    for bad in ("x", "8/8/8/8/8/8/8/8 w - - 0 1", "k" * 200):
        with pytest.raises(ValueError):
            evaluator.evaluate(bad)


@needs_stockfish
def test_scores_are_from_white_and_repeated_positions_are_cached():
    evaluator = LiveEvaluator()
    try:
        winning = "4k3/8/8/8/8/8/8/QQ2K3 b - - 0 1"
        score = evaluator.evaluate(winning)
        assert score["mate"] > 0 or score["cp"] > 500
        assert evaluator.evaluate(winning) is score
        lost = evaluator.evaluate("qq2k3/8/8/8/8/8/8/4K3 w - - 0 1")
        assert (lost["mate"] or lost["cp"]) < 0
    finally:
        evaluator.shutdown()
    assert evaluator.evaluate("4k3/8/8/8/8/8/P7/4K3 w - - 0 1") == {"available": False}


def test_eval_route_rejects_other_sites_and_bad_positions(rodent_stub):  # noqa: F811
    with arena_server(rodent_stub) as (server, base):
        server.arena_manager.evaluator.path = None
        with urlopen(base + "/api/eval?fen=" + quote(chess.STARTING_FEN)) as reply:
            assert json.load(reply) == {"available": False}
        for path, headers, code in (("/api/eval?x=1", {}, 400),
                                    ("/api/eval", {"Origin": "http://evil.test"}, 403)):
            with pytest.raises(HTTPError) as error:
                urlopen(Request(base + path, headers=headers))
            assert error.value.code == code


def test_eval_bar_in_the_browser():
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["node", str(root / "tests/assets/eval_bar_harness.cjs"),
         str(root / "src/chesssim/data/eval_bar.js")],
        capture_output=True, text=True, timeout=20, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
