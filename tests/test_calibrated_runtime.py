"""The 64 calculated engines: registry, era-bound openings, bundle and events."""
from collections import Counter
from importlib.resources import files
import json
from pathlib import Path

import chess
import pytest

from chesssim import calibrated_runtime as calibrated, qualified_runtime as qualified
from chesssim.catalog import RETIRED_PLAYERS, find_player, load_roster
from chesssim.fischer_full_games import digest
from chesssim.leagues import normalize_config, partial_schedule, planned_rounds, schedule, season_size
from chesssim.opening_books import position_token
from chesssim.product_repertoires import audit

ROSTER = [p.slug for p in load_roster()]


@pytest.fixture(scope="module")
def openings():
    return calibrated.openings()


def _position(line):
    board = chess.Board()
    for text in line.split():
        board.push_uci(text)
    return board


def test_every_active_player_has_one_calculated_engine():
    players = calibrated.registry()
    assert set(players) == set(ROSTER) and len(ROSTER) == 64
    assert len({a["alias"] for a in players.values()}) == 64
    assert not {a["alias"] for a in players.values()} & {
        a.get("alias") for a in qualified.assets().values()}
    for asset in players.values():
        for phase, recipe in asset["phase_recipes"].items():
            assert 20_000 <= recipe["cap"] <= qualified.CALIBRATED_NODE_CAP
            assert asset["estimate"][phase]["positions"] > 0


def test_registry_rejects_a_changed_recipe_or_profile():
    asset = json.loads(json.dumps(calibrated.registry()["tal"]))
    calibrated.check_asset("tal", asset)
    for field, value in (("status", "HOMOLOGATED"), ("uci_node_cap", 1), ("period", [1961, 1957]),
                         ("alias", "Tal"), ("profile_base64", "YQ==")):
        with pytest.raises((ValueError, KeyError)):
            calibrated.check_asset("tal", {**asset, field: value})


def test_books_match_their_registered_digest_and_are_legal(openings):
    for slug in ("anderssen", "sindarov"):
        asset = calibrated.registry()[slug]
        book = calibrated.build_book(slug, asset, openings)
        audit(book)
        assert digest(book) == asset["historical_book_digest"]


def test_anderssen_keeps_the_openings_of_his_time(openings):
    book = calibrated.build_book("anderssen", calibrated.registry()["anderssen"], openings)
    first = book["positions"]["white"][position_token(chess.Board())]
    assert first["e2e4"] / sum(first.values()) > 0.9
    assert not {"g1f3", "g2g3", "c2c4"} & set(first)
    for line, banned in (("e2e4 c7c5 g1f3 e7e6 d2d4 c5d4 f3d4", "b8c6"),
                         ("e2e4 c7c5 g1f3 b8c6 d2d4 c5d4 f3d4", "e7e6")):
        assert banned not in book["positions"]["black"].get(position_token(_position(line)), {})


def test_era_layer_never_uses_a_later_or_isolated_move():
    moves = {"e2e4": [[1850, 9], [1990, 50]], "g1f3": [[1923, 30]], "a2a3": [[1858, 1]]}
    assert calibrated.era_choices(moves, 1870) == {"e2e4": 9}
    assert calibrated.era_choices(moves, 1800) == {}
    # Forty years later the oldest games no longer count as current practice.
    assert calibrated.era_choices(moves, 1930) == {"g1f3": 30}


def test_no_book_knows_a_move_from_after_the_players_peak(openings):
    for slug, player in openings["players"].items():
        end = calibrated.registry()[slug]["period"][1]
        assert player["source"]["partition"] == "fit"
        assert player["source"]["peak_games"] <= player["source"]["games"]
        assert player["source"]["to_year"] - end <= 6


def test_sindarov_replaces_philidor():
    assert "sindarov" in ROSTER and "philidor" not in ROSTER
    assert "philidor" in {p.slug for p in RETIRED_PLAYERS}
    assert find_player("philidor").name.endswith("Philidor")
    league = {"name": "Liga antiga", "participants": ["philidor", "tal", "fischer"]}
    with pytest.raises(ValueError):
        normalize_config(league)
    assert normalize_config(league, allow_retired=True)["participants"] == league["participants"]


@pytest.mark.parametrize("count", [2, 3, 7, 49, 63, 64])
def test_a_league_accepts_any_number_of_players(count):
    players = ROSTER[:count]
    config = normalize_config({"name": "Liga", "participants": players, "format": "single"})
    rounds, byes = planned_rounds(config, {})
    pairs = Counter(frozenset((m["white"], m["black"])) for games in rounds for m in games)
    assert len(pairs) == count * (count - 1) // 2 and set(pairs.values()) == {1}
    assert season_size(config) == (len(rounds), len(pairs))
    if count % 2:
        assert sorted(byes) == sorted(players)
    else:
        assert set(byes) == {None}


def test_a_league_can_stop_after_a_chosen_number_of_rounds():
    config = normalize_config({"name": "Liga", "participants": ROSTER, "format": "single",
                               "rounds": 16, "seed": 9})
    rounds, _ = planned_rounds(config, {})
    assert season_size(config) == (16, 16 * 32) and rounds == planned_rounds(config, {})[0]
    colors, pairs = Counter(), Counter()
    for m in (m for games in rounds for m in games):
        colors[m["white"]] += 1
        colors[m["black"]] -= 1
        pairs[frozenset((m["white"], m["black"]))] += 1
    assert max(pairs.values()) == 1 and max(abs(v) for v in colors.values()) <= 2
    assert partial_schedule(ROSTER, 16, 9) != partial_schedule(ROSTER, 16, 10)
    assert len({m["id"] for games in rounds for m in games}) == 512
    for wrong in (0, 63, 64, True, "8"):
        with pytest.raises(ValueError):
            normalize_config({"name": "Liga", "participants": ROSTER, "format": "single", "rounds": wrong})
    with pytest.raises(ValueError):
        normalize_config({"name": "Liga", "participants": ROSTER, "format": "double", "rounds": 8})


def test_full_leagues_keep_the_schedule_of_older_versions():
    config = normalize_config({"name": "Liga", "participants": ROSTER[:8], "format": "single"})
    assert "rounds" not in config
    assert planned_rounds(config, {})[0] == schedule(ROSTER[:8], "single")


def test_the_screens_offer_both_families():
    data = files("chesssim.data")
    html = data.joinpath("arena.html").read_text(encoding="utf-8")
    for name in ("duel", "human", "league", "swiss", "cup"):
        assert f'id="{name}-family"' in html
    assert html.count('data-family="calibrated"') == 5
    assert html.index("/engine-family.js") < html.index("/arena.js")
    assert "innerHTML" not in data.joinpath("engine_family.js").read_text(encoding="utf-8")


def test_personality_list_stays_below_the_engine_limit():
    assert len(calibrated.registry()) + 1 <= calibrated.MAX_PERSONALITIES


def test_the_installer_refuses_a_different_engine(tmp_path):
    Path(tmp_path / "rodent-iv-plain.exe").write_bytes(b"other")
    with pytest.raises(ValueError):
        calibrated.prepare(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["rodent-iv-plain.exe"]


def test_correction_keeps_the_first_version_verifiable():
    first = calibrated.registry("calibrated-historical-v1")
    current = calibrated.registry()
    changed = {s for s in current if current[s] != first[s]}
    assert changed == {"caruana", "chiburdanidze", "ding-liren", "karjakin",
                       "kasparov", "portisch", "sindarov"}
    for slug in changed:
        # Only budgets and estimates move: style and repertoire stay.
        for key in ("profile_base64", "historical_book_digest", "period", "alias"):
            assert current[slug][key] == first[slug][key]

    def snapshot(version, asset):
        return {"personality_mode": "calibrated", "version": version,
                "node_caps": {"caruana": asset["uci_node_cap"]},
                "phase_recipes": {"caruana": asset["phase_recipes"]}}
    old = snapshot("calibrated-historical-v1", first["caruana"])
    assert qualified.phase_recipes(old, ("caruana",))["caruana"] == first["caruana"]["phase_recipes"]
    for bad in (snapshot("calibrated-historical-v2", first["caruana"]),
                snapshot("calibrated-historical-v9", first["caruana"])):
        with pytest.raises(ValueError):
            qualified.phase_recipes(bad, ("caruana",))
