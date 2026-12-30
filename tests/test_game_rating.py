"""Name and rating beside each player of a game that is open on the screen."""
from importlib.resources import files
from pathlib import Path
import subprocess

import pytest

from chesssim import game_rating
from chesssim.game_rating import GameRatingInput, GameRatings, pace_of
from test_league_history_integration import complete, config, league  # noqa: F401


def text(name):
    return files("chesssim.data").joinpath(name).read_text(encoding="utf-8")


def test_a_finished_game_shows_the_rating_before_it_and_the_change(league):  # noqa: F811
    manager, work = league
    ident = manager.create(config())["id"]
    ratings = GameRatings(work)
    game = manager.observe(ident)
    match, pace = game["games"][0], game["pace"]
    key = f"league:{ident}:{match['id']}"
    before = ratings.lookup(key, match["white"], match["black"], pace)
    assert before == {"pace": "rapid", "white": {"rating": 2500, "change": None},
                      "black": {"rating": 2500, "change": None}}
    manager.run(ident)
    complete(manager, ident)
    ratings._read_at -= game_rating.FRESH_SECONDS + 1
    after = ratings.lookup(key, match["white"], match["black"], pace)
    assert after["white"] == {"rating": 2500, "change": -5}
    assert after["black"] == {"rating": 2500, "change": 5}
    # The next game of the same players starts from the new rating.
    following = ratings.lookup("league:other:r001-g01", match["white"], match["black"], pace)
    assert following["white"] == {"rating": 2495, "change": None}
    # A tampered file is noticed even after an earlier reading accepted it.
    pgn = next((work / "leagues" / ident / "games").glob("*.pgn"))
    pgn.write_text(pgn.read_text().replace("0-1", "1-0"))
    ratings._read_at -= game_rating.FRESH_SECONDS + 1
    assert ratings.lookup("x", "tal", "fischer", pace)["white"]["rating"] == 2500


def test_paces_and_unknown_players(tmp_path):
    assert pace_of("3600+30") == "classical" and pace_of("60+0") == "bullet"
    assert pace_of("") is None and pace_of("rapid") == "rapid"
    for value in ("40/5400:1800+30", "a+b", "0+0"):
        with pytest.raises(GameRatingInput):
            pace_of(value)
    ratings = GameRatings(tmp_path)
    assert ratings.lookup("", "", "Mikhail Tal", "300+3") == {
        "pace": "blitz", "white": None, "black": {"rating": 2500, "change": None}}
    with pytest.raises(GameRatingInput):
        ratings.lookup("", "nobody", "", "rapid")


def test_every_viewer_shows_the_players():
    for name in ("competition_observer.js", "cup.js", "history_archive.js",
                 "history_replay.js", "my_games.js"):
        assert "ChessSimPlayers?.mount(" in text(name), name
    for name in ("monitor.js", "human_play.js"):
        assert "ChessSimPlayers?.follow(" in text(name), name
    for name in ("arena.html", "monitor.html"):
        page = text(name)
        assert page.index("/eval-bar.js") < page.index("/player-bar.js"), name
        assert 'href="/player-bar.css"' in page
    assert "innerHTML" not in text("player_bar.js")


def test_player_bar_in_the_browser():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["node", str(root / "tests/assets/player_bar_harness.cjs"),
         str(root / "src/chesssim/data/player_bar.js")],
        capture_output=True, text=True, timeout=20, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
