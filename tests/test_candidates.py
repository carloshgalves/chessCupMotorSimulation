"""Candidates cup: long matches decided by wins, as in 1974."""
from types import SimpleNamespace

import chess
import pytest

import qualified_stub
from chesssim import cup_games, cups
from chesssim.cup_rules import (
    CANDIDATES_VERSION, CupInput, candidates_decision, candidates_game,
    candidates_rules, normalize,
)
from test_cups import await_game, settings

TEN = ("karpov", "kramnik", "carlsen", "anand", "vachier-lagrave",
       "mamedyarov", "grischuk", "topalov", "aronian", "nakamura")


def match(wins=3, max_games=16):
    return {"id": "r01-m01", "round": 1, "players": ["fischer", "tal"],
            "rules": {"wins": wins, "max_games": max_games}}


def config(**changes):
    return normalize(settings("candidates", **changes))


def rows(text, white="fischer", black="tal"):
    """w: Fischer wins, l: Tal wins, d: draw."""
    return [{"white": white, "black": black,
             "result": {"w": "1-0", "l": "0-1", "d": "1/2-1/2"}[c]} for c in text]


def test_rounds_are_counted_back_from_the_final():
    assert [candidates_rules(4, r)["wins"] for r in (1, 2, 3, 4)] == [3, 3, 4, 5]
    assert [candidates_rules(4, r)["max_games"] for r in (1, 2, 3, 4)] == [16, 16, 20, 24]
    assert candidates_rules(1, 1) == {"wins": 5, "max_games": 24}


@pytest.mark.parametrize("text,winner,why", [
    ("wdw", None, None), ("wdwdw", "fischer", "wins"), ("lldl", "tal", "wins"),
    ("d" * 15 + "w", "fischer", "lead"), ("w" + "d" * 14, None, None),
    ("w" + "d" * 15, "fischer", "lead"), ("ww" + "d" * 13, "fischer", "lead"),
])
def test_only_wins_decide_the_match(text, winner, why):
    found = candidates_decision(match(), config(), rows(text))
    assert (found["winner"], found["decided_by"]) == (winner, why)


def test_a_tie_at_the_limit_is_drawn_by_reproducible_lots():
    drawn = {candidates_decision(match(), config(seed=s), rows("wl" + "d" * 14))["winner"]
             for s in range(20)}
    assert drawn == {"fischer", "tal"}
    found = candidates_decision(match(), config(), rows("d" * 16))
    assert found["decided_by"] == "lot"
    assert found == candidates_decision(match(), config(), rows("d" * 16))


def test_colors_alternate_and_the_game_limit_holds():
    games = [candidates_game(match(), config(), i) for i in range(16)]
    assert len({g["id"] for g in games}) == 16
    assert all(a["white"] == b["black"] for a, b in zip(games, games[1:]))
    assert games[0]["clock"] == [9000, 0]
    for bad in (-1, 16, True):
        with pytest.raises(CupInput):
            candidates_game(match(), config(), bad)


def test_sizes():
    assert config(players=TEN)["rules_version"] == CANDIDATES_VERSION
    from chesssim.catalog import load_roster
    with pytest.raises(CupInput):
        config(players=[p.slug for p in load_roster()][:17])


def test_ten_players_reach_one_champion_and_survive_a_restart(tmp_path):
    root, workspace = tmp_path / "rodent", tmp_path / "workspace"
    root.mkdir()
    workspace.mkdir()
    manager = cups.CupManager(root, workspace)
    try:
        ident = manager.create(settings("candidates", TEN))["id"]
        manager.run(ident)
        await_game(manager, ident)
    finally:
        manager.shutdown()
    manager = cups.CupManager(root, workspace)
    try:
        assert manager.detail(ident)["completed_games"] == 1
        manager.run(ident, auto=True)
        end = await_game(manager, ident, 100)
        assert end["status"] == "COMPLETED" and end["champion"] in TEN
        assert end["completed_matches"] == end["total_matches"] == 9
        assert [len(r["matches"]) for r in end["bracket"]] == [8, 4, 2, 1]
        for rd in end["bracket"]:
            for m in rd["matches"]:
                if m["status"] == "BYE":
                    continue
                target = m["rules"]["wins"]
                assert len(m["games"]) <= m["rules"]["max_games"]
                assert m["decided_by"] in ("wins", "lead", "lot")
                if m["decided_by"] == "wins":
                    assert m["wins"][m["winner"]] == target
    finally:
        manager.shutdown()


def test_clock_gains_an_hour_at_move_40_and_every_16_moves(tmp_path, monkeypatch):
    monkeypatch.setattr(cup_games, "resolve", qualified_stub.resolve)
    monkeypatch.setattr(cup_games, "verify_openings", lambda *a: None)
    monkeypatch.setattr(cup_games, "select_book_move", lambda *a, **k: None)
    monkeypatch.setattr(cup_games, "game_outcome", lambda board: None)
    seen = {}

    class Shuffle:
        def play(self, board, limit, game, info):
            seen[board.ply()] = limit.white_clock if board.turn else limit.black_clock
            home, away = ("g1", "f3") if board.turn else ("g8", "f6")
            at_home = board.piece_at(chess.parse_square(home))
            return SimpleNamespace(move=chess.Move.from_uci(
                home + away if at_home else away + home))

        def quit(self):
            pass

        close = quit
    cfg = normalize(settings("candidates", execution_mode="engine_full",
                             personality_mode="qualified"))
    spec = candidates_game(match(), cfg, 0)
    game, meta = cup_games.play_cup_game(
        tmp_path, spec, cfg, qualified_stub.snapshot(("fischer", "tal")),
        lambda: False, factory=lambda *a, **k: Shuffle(), max_plies=150)
    assert game.headers["TimeControl"] == cups._spec_time(spec) == "40/9000:16/3600"
    for side in (0, 1):
        # Clock before moves 40, 41, 56, 57 and 73.
        found = [round(seen[2 * (n - 1) + side] / 3600, 1) for n in (40, 41, 56, 57, 73)]
        assert found == [2.5, 3.5, 3.5, 4.5, 5.5]
