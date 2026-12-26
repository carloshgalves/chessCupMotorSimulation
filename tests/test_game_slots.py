"""Simultaneous games: shared places, tournament rules and interruptions."""
from __future__ import annotations

import threading
import time

import chess
import chess.pgn
import pytest

import qualified_stub
from chesssim import cups, leagues
from chesssim.game_slots import GameSlots, default_games


def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.01)
    raise AssertionError("Tempo esgotado")


class Boards:
    """Games that end only when the test says so, with the result it wants."""

    def __init__(self):
        self.lock = threading.Lock()
        self.live, self.order, self.done, self.results = {}, [], set(), {}
        self.free = False
        self.most = 0

    def play(self, key, spec, stop):
        with self.lock:
            busy = {p for k, s in self.live.items() if k[0] == key[0]
                    for p in (s["white"], s["black"])}
            assert not busy & {spec["white"], spec["black"]}
            self.live[key] = spec
            self.order.append(key)
            self.most = max(self.most, len(self.live))
        try:
            while not self.free and key not in self.done and not stop():
                time.sleep(.005)
            if not self.free and key not in self.done:
                return None
            return self.results.get(key[1], "1-0")
        finally:
            with self.lock:
                del self.live[key]

    def names(self):
        with self.lock:
            return sorted(k[1] for k in self.live)

    def count(self, owner):
        with self.lock:
            return sum(k[0] == owner for k in self.live)


INCOMPLETE = {"status": "INCOMPLETE", "result": "*", "termination": "OperatorStop"}


@pytest.fixture
def boards(monkeypatch):
    table = Boards()
    monkeypatch.setattr(cups, "resolve_qualified", qualified_stub.resolve)
    monkeypatch.setattr(leagues, "resolve_qualified", qualified_stub.resolve)
    # The PGN checks have their own tests; only the schedule matters here.
    monkeypatch.setattr(cups, "completed_mainlines", lambda *_: {})
    monkeypatch.setattr(cups, "mainline_identity", lambda _: ("", 0))
    monkeypatch.setattr(cups, "verify_headers", lambda *_: None)
    monkeypatch.setattr(cups.CupManager, "_verify_game", lambda *_a, **_k: None)
    monkeypatch.setattr(leagues, "verify_headers", lambda *_: None)
    verify = leagues.LeagueManager._verify_entry
    monkeypatch.setattr(leagues.LeagueManager, "_verify_entry",
                        lambda self, state, match, entry, verify=True, _real=verify:
                        _real(self, state, match, entry, verify=False))
    yield table
    table.free = True


def finished(result, white, black):
    game = chess.pgn.Game()
    game.headers.update(White=white, Black=black, Result=result, Termination="CHECKMATE")
    return game, {"status": "COMPLETED", "result": result, "termination": "CHECKMATE"}


def cup_manager(path, table, slots):
    def runner(_root, spec, _config, _resources, stop):
        result = table.play(("cup", spec["id"]), spec, stop)
        return finished(result, spec["white"], spec["black"]) if result else ("", INCOMPLETE)
    return cups.CupManager(path, path, runner=runner, slots=slots)


def league_manager(path, table, slots, owner=lambda _: "league"):
    from chesssim.catalog import find_player

    def runner(_root, match, _config, stop):
        result = table.play((owner(match), match["id"]), match, stop)
        return (finished(result, find_player(match["white"]).name,
                         find_player(match["black"]).name) if result else ("", INCOMPLETE))
    return leagues.LeagueManager(path, path, runner=runner, slots=slots)


EIGHT = ["fischer", "tal", "karpov", "kasparov", "carlsen", "anand", "kramnik", "spassky"]


def cup(manager, players=EIGHT, preset="standard"):
    return manager.create({"name": "Copa", "edition": "1", "preset": preset,
                           "participants": list(players), "seed": 7, "depth": 6,
                           "execution_mode": "engine_full"})["id"]


def league(manager, players=EIGHT, **changes):
    return manager.create({"name": "Liga", "season": "1", "format": "single",
                           "modality": "bullet", "execution_mode": "engine_full",
                           "participants": list(players), "seed": 7, **changes})["id"]


def test_first_cup_round_is_played_at_once_and_ties_keep_their_place(tmp_path, boards):
    manager = cup_manager(tmp_path, boards, GameSlots(4))
    ident = cup(manager)
    manager.run(ident, auto=True)
    first = [f"r01-m0{n}-s0-g1" for n in range(1, 5)]
    until(lambda: boards.names() == first)
    detail = manager.detail(ident)
    assert sorted(detail["live"]) == first and detail["status"] == "RUNNING"
    # Pairing 2 ends 1-1 and goes on to its tie-break without waiting for others.
    boards.done |= {("cup", "r01-m02-s0-g1"), ("cup", "r01-m02-s0-g2")}
    until(lambda: "r01-m02-s1-g1" in boards.names())
    assert boards.names() == sorted([first[0], "r01-m02-s1-g1", *first[2:]])
    boards.free = True
    until(lambda: not manager.busy)
    done = manager.detail(ident)
    assert done["status"] == "COMPLETED" and done["champion"] and not done["live"]
    assert boards.most == 4
    manager.shutdown()


def test_a_tie_comes_before_a_new_pairing_when_places_are_few(tmp_path, boards):
    manager = cup_manager(tmp_path, boards, GameSlots(2))
    ident = cup(manager)
    manager.run(ident, auto=True)
    until(lambda: boards.names() == ["r01-m01-s0-g1", "r01-m02-s0-g1"])
    manager.run(ident, match="r01-m04", auto=True)
    with pytest.raises(cups.CupInput, match="em andamento"):
        manager.run(ident, match="r01-m01", auto=True)
    boards.done.add(("cup", "r01-m01-s0-g1"))
    until(lambda: "r01-m01-s0-g2" in boards.names())
    boards.results["r01-m01-s0-g2"] = "0-1"  # Same winner twice: decided.
    boards.done.add(("cup", "r01-m01-s0-g2"))
    until(lambda: "r01-m04-s0-g1" in boards.names())
    assert "r01-m03-s0-g1" not in boards.names()
    manager.pause(ident)
    manager.pause(ident)
    until(lambda: not manager.busy)
    paused = manager.detail(ident)
    assert (paused["status"], paused["completed_games"]) == ("PAUSED", 2)
    assert "Partidas interrompidas" in paused["message"]
    manager.shutdown()


def test_women_cup_never_gives_a_player_two_boards(tmp_path):
    from chesssim.cup_rules import presets
    manager = cups.CupManager(tmp_path, tmp_path)
    ident = manager.create({"name": "Copa", "edition": "1", "preset": "women", "seed": 7,
                            "participants": presets()["women"]["participants"], "depth": 6,
                            "execution_mode": "fast_statistical"})["id"]
    computed = manager._state(manager._manifest(ident))
    session = cups.Session(ident, auto=True)
    # Five players: two games in each round, and the next round waits.
    for _ in range(2):
        spec = manager._pick(session, computed)
        session.games[spec["id"]] = spec
    assert {g["round"] for g in session.games.values()} == {1}
    assert len({g[s] for g in session.games.values() for s in ("white", "black")}) == 4
    assert manager._pick(session, computed) is None
    # A game asked for in a later round waits while one of its players is busy.
    taken = {g[s] for g in session.games.values() for s in ("white", "black")}
    session.queued = next(g["id"] for rd in computed["rounds"][1:] for g in rd["games"]
                          if {g["white"], g["black"]} & taken)
    assert manager._pick(session, computed) is None


@pytest.mark.parametrize("changes", [{}, {"format": "swiss", "rounds": 3}])
def test_a_round_is_simultaneous_and_the_next_waits_for_it(tmp_path, boards, changes):
    manager = league_manager(tmp_path, boards, GameSlots(6))
    ident = league(manager, **changes)
    manager.run(ident, auto=True)
    first = [f"r001-g0{n}" for n in range(1, 5)]
    until(lambda: boards.names() == first)
    boards.done |= {("league", g) for g in first[:3]}
    until(lambda: (manager.detail(ident)["running_games"],
                   manager.detail(ident)["completed_games"]) == (1, 3))
    time.sleep(.1)
    assert boards.names() == first[3:]
    boards.done.add(("league", first[3]))
    until(lambda: len(boards.names()) == 4 and boards.names()[0] == "r002-g01")
    boards.free = True
    until(lambda: not manager.busy)
    assert manager.detail(ident)["status"] == "COMPLETED"
    manager.shutdown()


def test_competitions_share_the_places_evenly(tmp_path, boards):
    slots = GameSlots(4)
    cup_side = cup_manager(tmp_path / "c", boards, slots)
    league_side = league_manager(tmp_path / "l", boards, slots)
    a, b = cup(cup_side), league(league_side)
    cup_side.run(a, auto=True)
    until(lambda: boards.count("cup") == 4)
    league_side.run(b, auto=True)
    for _ in range(2):
        before = boards.count("league")
        with boards.lock:
            boards.done.add(next(k for k in boards.live
                                 if k[0] == "cup" and k not in boards.done))
        until(lambda n=before: boards.count("league") == n + 1)
    assert (boards.count("cup"), boards.count("league"), slots.running) == (2, 2, 4)
    boards.free = True
    until(lambda: not cup_side.busy and not league_side.busy)
    assert boards.most == 4 and slots.running == 0
    assert cup_side.detail(a)["status"] == league_side.detail(b)["status"] == "COMPLETED"


def test_two_competitions_of_the_same_kind_run_together(tmp_path, boards):
    manager = league_manager(tmp_path, boards, GameSlots(8),
                             owner=lambda m: str(m["white"] in EIGHT[:4]))
    one, two = league(manager, EIGHT[:4]), league(manager, EIGHT[4:])
    manager.run(one, auto=True)
    manager.run(two, auto=True)
    until(lambda: manager.detail(one)["running_games"] == 2 ==
          manager.detail(two)["running_games"])
    with pytest.raises(leagues.LeagueBusy):
        manager.run(one, auto=True)
    manager.pause(one)
    manager.pause(one)
    until(lambda: manager.detail(one)["status"] == "PAUSED")
    assert manager.detail(two)["status"] == "RUNNING"
    boards.free = True
    until(lambda: not manager.busy)
    assert manager.detail(two)["status"] == "COMPLETED"
    manager.shutdown()


def test_one_broken_game_does_not_waste_the_others(tmp_path, boards):
    manager = league_manager(tmp_path, boards, GameSlots(4))
    play = manager.runner

    def runner(root, match, config, stop):
        if match["id"] == "r001-g02":
            until(lambda: len(boards.names()) == 3)
            raise RuntimeError("motor caiu")
        return play(root, match, config, stop)
    manager.runner = runner
    ident = league(manager)
    manager.run(ident, auto=True)
    until(lambda: manager.detail(ident)["running_games"] == 3 and
          manager.detail(ident)["pause_requested"])
    boards.free = True
    until(lambda: not manager.busy)
    detail = manager.detail(ident)
    assert (detail["status"], detail["completed_games"]) == ("FAILED", 3)
    manager.runner = play
    manager.run(ident, auto=True)
    until(lambda: not manager.busy)
    assert manager.detail(ident)["status"] == "COMPLETED"
    manager.shutdown()


def test_closing_stops_every_game(tmp_path, boards):
    manager = cup_manager(tmp_path, boards, GameSlots(3))
    ident = cup(manager)
    manager.run(ident, auto=True)
    until(lambda: len(boards.names()) == 3)
    manager.shutdown()
    assert not boards.names() and manager.detail(ident)["status"] == "PAUSED"
    assert manager.slots.running == 0


@pytest.mark.parametrize("limit", [0, 9, True, "4"])
def test_limit_is_checked(limit):
    with pytest.raises(ValueError):
        GameSlots(limit)


@pytest.mark.parametrize(("cores", "games"), [(1, 1), (4, 2), (16, 6), (64, 6)])
def test_default_leaves_half_of_the_processor_free(monkeypatch, cores, games):
    monkeypatch.setattr("chesssim.game_slots.cpu_count", lambda: cores)
    assert default_games() == games
