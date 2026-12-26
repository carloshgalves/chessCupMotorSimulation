"""Statistics tab: places, Elo and performance of each event."""
from __future__ import annotations

from decimal import Decimal
import threading
from importlib.resources import files
from pathlib import Path
import json
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from chesssim import arena, event_stats
from chesssim.competition_rating import build_rating_ledger
from chesssim.cups import CupManager
from chesssim.event_stats import (EventStatistics, campaign, knockout_places,
                                  performance, rate)

ROSTER = ["fischer", "tal", "karpov", "kasparov"]


def game(ident, white, black, result, pool="classical", day=1, minutes=10):
    return {"id": ident, "white": white, "black": black, "result": result, "pool": pool,
            "started": f"2026-01-{day:02d}T10:00:00+00:00",
            "finished": f"2026-01-{day:02d}T10:{minutes:02d}:00+00:00"}


def record(ident, white, black, result, day, event="other", clock=(5400, 30)):
    return {"id": ident, "white": white, "black": black, "result": result,
            "status": "COMPLETED", "origin": "cup", "event_id": event,
            "clock": list(clock), "time_control": "classical",
            "recorded_utc": f"2026-01-{day:02d}T08:00:00+00:00",
            "finished_at_utc": f"2026-01-{day:02d}T09:00:00+00:00"}


def test_performance_follows_the_rivals_and_the_score():
    rivals = [Decimal(2400), Decimal(2600)]
    assert performance([], 0) is None
    assert performance(rivals, 1) == 2500
    assert performance(rivals, 2) == 3300
    assert performance(rivals, 0) == 1700
    assert performance(rivals * 2, 3) == pytest.approx(2690.8, abs=.1)


def test_elo_matches_the_general_ledger():
    games = [game("a1", "fischer", "tal", "1-0"), game("a2", "tal", "karpov", "1/2-1/2"),
             game("a3", "karpov", "fischer", "1-0")]
    after, changes = rate(games, dict.fromkeys(ROSTER, Decimal(2500)))
    ledger = build_rating_ledger([record(g["id"], g["white"], g["black"], g["result"], 1)
                                  for g in games], modality="classical")
    expected = {r["slug"]: Decimal(r["rating"]) for r in ledger["ratings"]}
    assert after == {slug: expected[slug] for slug in ROSTER}
    assert changes["a1"] == 5


def test_campaign_counts_colours_form_and_unbeaten_run():
    row = campaign("tal", [game("1", "tal", "fischer", "1-0"),
                           game("2", "karpov", "tal", "1/2-1/2"),
                           game("3", "karpov", "tal", "1-0"),
                           game("4", "fischer", "karpov", "1-0")])
    assert (row["played"], row["wins"], row["draws"], row["losses"]) == (3, 1, 1, 1)
    assert (row["white"], row["black"]) == ([1, 1], [.5, 2])
    assert [(g["result"], g["opponent"], g["side"]) for g in row["form"]] == [
        ("V", "Bobby Fischer", "white"), ("E", "Anatoly Karpov", "black"),
        ("D", "Anatoly Karpov", "black")]
    assert (row["unbeaten"], row["share"]) == (2, .5)


def test_initial_rating_ignores_games_finished_after_the_event_began(tmp_path, monkeypatch):
    records = [record("x1", "fischer", "tal", "1-0", 1),
               record("x2", "fischer", "tal", "1-0", 5),
               record("mine", "fischer", "tal", "0-1", 1, event="league-1")]
    calls = []
    monkeypatch.setattr(event_stats, "verified_competition_games",
                        lambda _: calls.append(1) or (records, {}))
    stats = EventStatistics(tmp_path, None, None)
    start = "2026-01-03T00:00:00+00:00"
    before = stats._ratings_before("league-1", start)
    assert before["classical"]["fischer"] == 2505
    assert before["rapid"]["fischer"] == 2500
    # Another event going on does not move it, nor is it read again.
    records.append(record("x3", "tal", "fischer", "1-0", 6))
    assert stats._ratings_before("league-1", start) == before and len(calls) == 1
    # Before the first game, everything already played counts.
    assert stats._ratings_before("league-1", None)["classical"]["fischer"] < 2510


def test_knockout_places_put_who_is_still_in_first():
    def match(a, b, winner):
        return {"players": [a, b], "winner": winner}
    bracket = [{"round": 1, "matches": [match("a", "b", "a"), match("c", "d", None),
                                        match("e", None, "e"), match("f", "g", "f")]},
               {"round": 2, "matches": [match("a", None, None), match("e", "f", "f")]},
               {"round": 3, "matches": [match(None, "f", None)]}]
    rows = {s: {"share": .5, "wins": 1} for s in "abcdefg"}
    knockout_places(bracket, None, rows)
    assert [s for s in sorted(rows, key=lambda s: rows[s]["rank"])] == list("facdebg")
    assert rows["c"]["rank"] == rows["d"]["rank"] == 3 and rows["b"]["rank"] == rows["g"]["rank"]
    assert rows["f"]["situation"] == "Final" and rows["e"]["situation"] == "Fora · Semifinal"
    final = [{"round": 1, "matches": [match("a", "b", "b")]}]
    rows = {s: {"share": .5, "wins": 1} for s in "ab"}
    knockout_places(final, "b", rows)
    assert (rows["b"]["situation"], rows["a"]["situation"]) == ("Título", "Vice")


@pytest.mark.parametrize("participants", [ROSTER, None])
def test_simulated_cup_has_places_but_no_elo(tmp_path, participants):
    manager = CupManager(tmp_path, tmp_path)
    config = ({"preset": "custom", "participants": participants} if participants else
              {"preset": "women"})
    if not participants:
        from chesssim.cup_rules import presets
        config["participants"] = presets()["women"]["participants"]
    ident = manager.create({"name": "Copa", "edition": "1", "seed": 3, "depth": 6,
                            "execution_mode": "fast_statistical", **config})["id"]
    stats = EventStatistics(tmp_path, manager, None)
    before = stats.cup(ident)
    assert before["games"] == 0 and len(before["players"]) == len(config["participants"])
    manager.run(ident, auto=True)
    import time
    for _ in range(400):
        report = stats.cup(ident)
        if report["finished"]:
            break
        time.sleep(.02)
    assert report["finished"] and report["stage"] == "Encerrado"
    assert (report["rated"], report["pools"]) == (False, {})
    assert report["players"][0]["slug"] == manager.detail(ident)["champion"]
    assert report["knockout"] is bool(participants)
    assert sum(p["played"] for p in report["players"]) == 2 * report["games"]


def test_real_games_feed_every_pace_of_a_cup(tmp_path):
    stats = EventStatistics(tmp_path, None, None)
    state = {"id": "cup-1", "status": "RUNNING",
             "config": {"execution_mode": "engine_full", "participants": ["fischer", "tal"]}}
    stats._ratings_before = lambda *_: {
        p: {"fischer": Decimal(2520), "tal": Decimal(2480)} for p in event_stats.POOLS}
    games = [game("a", "fischer", "tal", "0-1"), game("b", "tal", "fischer", "0-1", day=2),
             game("c", "tal", "fischer", "1-0", "rapid", day=3), game("d", "tal", "fischer", "1-0", None, day=4)]
    rows = stats._rows(state["config"], games)
    for row in rows.values():
        row.update(rank=1, points=row["score"])
    report = stats._report(state, rows, games, [{"white": "tal", "black": "fischer"}],
                           stage="Final", knockout=True, done=0, total=1,
                           unit="confrontos", main="classical")
    assert list(report["pools"]) == ["classical", "rapid"]
    rapid = report["pools"]["rapid"]
    assert rapid["players"]["tal"]["performance"] == 3320
    assert rapid["players"]["tal"]["initial"] == 2480 and rapid["players"]["tal"]["change"] > 5
    assert rapid["upset"] == {"winner": "Mikhail Tal", "loser": "Bobby Fischer", "gap": 40}
    assert report["pools"]["classical"]["players"]["tal"]["performance"] == 2520
    assert report["average_seconds"] == 600 and report["live"] == 1
    assert report["results"] == {"white": 2, "draw": 0, "black": 2}


def test_routes_and_assets(tmp_path):
    (tmp_path / "engine").mkdir()
    service = arena.create_server(tmp_path / "engine", tmp_path / "data", port=0)
    threading.Thread(target=service.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{service.server_port}"
    try:
        ident = service.arena_manager.leagues.create({
            "name": "Liga", "season": "1", "participants": [
                *ROSTER, "anand", "carlsen", "kramnik", "topalov"], "format": "single",
            "modality": "rapid", "execution_mode": "fast_statistical",
            "points": {"win": 3, "draw": 1, "loss": 0}, "seed": 5, "depth": 6})["id"]
        with urlopen(f"{base}/api/leagues/{ident}/stats") as response:
            report = json.load(response)
        assert report["stage"] == "Rodada 1 de 7" and len(report["players"]) == 8
        for path in ("/event-stats.js", "/event-stats.css"):
            assert urlopen(base + path).status == 200
        for path in ("leagues/league-", "cups/cup-"):
            with pytest.raises(HTTPError) as error:
                urlopen(f"{base}/api/{path}{'0' * 16}/stats")
            assert error.value.code == 404
    finally:
        service.shutdown()
        service.server_close()
        service.arena_manager.shutdown()


def test_every_event_has_the_tab():
    data = files("chesssim.data")
    html = data.joinpath("arena.html").read_text()
    script = data.joinpath("event_stats.js").read_text()
    for prefix in ("cup", "league", "swiss"):
        assert f'id="{prefix}-tab-stats"' in html and f'id="{prefix}-pane-stats"' in html
    assert "innerHTML" not in script and "eval(" not in script
    assert html.index("/event-stats.js") < html.index("/league.js")
    package = (Path(__file__).parents[1] / "pyproject.toml").read_text()
    for name in ("event_stats.js", "event_stats.css", "rating_list.js"):
        assert f'"{name}"' in package
