"""Homologated engines in the Play mode: recipe, provenance, resume and real UCI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

import chess
import chess.engine
import chess.pgn
import pytest

from chesssim import arena, human_game, my_games, qualified_runtime as qr
from chesssim.opening_books import SCHEMA as BOOK_SCHEMA, position_token

REAL = os.getenv("CHESSSIM_QUALIFIED_RODENT")
GOOD = {"opponent": "carlsen", "color": "white", "preset": "blitz",
        "personality_mode": "qualified"}


def wait(game, ready, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = game.state()["game"]
        if ready(state):
            return state
        time.sleep(0.02)
    raise AssertionError(state)


def play(game, uci):
    state = game.state()["game"]
    game.move({"id": state["id"], "revision": state["revision"], "uci": uci})


def snapshot(slug):
    asset = qr.assets()[slug]
    resources = {"engine_sha256": asset["hashes"]["rodent"],
                 "profile_sha256": {slug: asset["hashes"][qr.PROFILE_KEYS[slug]]},
                 "book_sha256": {slug: qr.BOOKS[slug][0]},
                 "depths": {slug: asset["depth"]},
                 "personality_mode": qr.MODE, "version": qr.VERSION}
    recipe = qr.asset_phase_recipes(asset)
    if recipe:
        resources["phase_recipes"] = {slug: recipe}
    cap = qr.asset_node_cap(asset)
    resources.update({"node_cap": cap} if cap == qr.NODE_CAP else {"node_caps": {slug: cap}})
    return resources


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    """Registry-accurate resources, a one-move book and an engine that records limits."""
    after_e4 = chess.Board()
    after_e4.push_uci("e2e4")
    found = {"limits": [], "roots": [], "changed": False}

    def resolve(root, slugs, mode="qualified"):
        (slug,) = slugs
        resources = snapshot(slug)
        if found["changed"]:
            resources["profile_sha256"] = {slug: "0" * 64}
        book = {"schema": BOOK_SCHEMA, "player": slug, "policy": {"max_plies": 16},
                "positions": {"white": {}, "black": {position_token(after_e4): {"c7c5": 3}}}}
        return (tmp_path / "bundle", {slug: qr.player_for(slug, qr.assets()[slug])},
                {slug: book}, resources["depths"], resources)

    class Engine:
        def play(self, board, limit, **_):
            found["limits"].append(limit)
            return chess.engine.PlayResult(next(iter(board.legal_moves)), None)

        def quit(self):
            pass

        close = quit

    def factory(root, exe, player, *, book):
        found["roots"].append((root, exe.name, player.rodent_alias, book))
        return Engine()

    monkeypatch.setattr(human_game.qualified_runtime, "resolve", resolve)
    workspace = tmp_path / "arena"
    workspace.mkdir()
    found["workspace"] = workspace
    found["new"] = lambda: human_game.HumanGame(tmp_path, workspace, engine_factory=factory)
    return found


def test_only_homologated_opponents_and_no_search_choice():
    config = human_game.normalize_human(GOOD)
    assert config["opening_mode"] == "historical"
    assert config["depth"] == qr.assets()["carlsen"]["depth"]
    pending = next(p.slug for p in human_game.load_roster() if p.slug not in qr.SLUGS)
    for change in ({"opponent": pending}, {"depth": 4}, {"opening_mode": "internal"},
                   {"personality_mode": "other"}, {"seed": 1}):
        with pytest.raises(human_game.HumanInput):
            human_game.normalize_human({**GOOD, **change})


@pytest.mark.parametrize("slug", sorted(qr.SLUGS))
def test_every_homologated_engine_plays_its_own_recipe(bundle, slug):
    game = bundle["new"]()
    game.start({**GOOD, "opponent": slug})
    play(game, "e2e4")
    state = wait(game, lambda g: g["revision"] == 2)
    assert state["moves"][1]["uci"] == "c7c5" and not bundle["limits"], "book move needs no search"
    play(game, "g1f3")
    wait(game, lambda g: g["revision"] == 4)
    (limit,) = bundle["limits"]
    board = chess.Board()
    for move in state["moves"]:
        board.push_uci(move["uci"])
    board.push_uci("g1f3")
    assert (limit.depth, limit.nodes) == qr.turn_limit(snapshot(slug), slug, board)
    assert 0 < limit.time <= (180 + 2) / 20 + 0.8 * 2, "clock guard"
    root, exe, alias, book = bundle["roots"][0]
    assert (root.name, exe, book) == ("bundle", "rodent-iv-plain.exe", False)
    assert alias == qr.player_for(slug, qr.assets()[slug]).rodent_alias
    game.shutdown()


def test_saved_game_is_listed_and_outlives_a_new_registry(bundle):
    game = bundle["new"]()
    ident = game.start(GOOD)["id"]
    play(game, "e2e4")
    wait(game, lambda g: g["revision"] == 2)
    game.action({"id": ident, "action": "interrupt"})
    record, pgn, _ = my_games._document(bundle["workspace"], ident)
    assert record["profile_source"] == "qualified" and record["rating_eligible"] is False
    assert pgn.headers["PersonalityMode"] == qr.VERSION
    assert pgn.headers["EngineBookSHA256"] == qr.BOOKS["carlsen"][0]

    bundle["changed"] = True
    later = bundle["new"]()
    assert later.state()["game"]["id"] == ident
    assert my_games._document(bundle["workspace"], ident)[0]["ply_count"] == 2
    with pytest.raises(human_game.HumanInput, match="mudou"):
        later.resume({"id": ident})
    bundle["changed"] = False
    assert later.resume({"id": ident})["status"] == "RUNNING"
    later.shutdown()


def test_engine_changed_during_the_game_fails_closed(bundle):
    game = bundle["new"]()
    game.start(GOOD)
    bundle["changed"] = True
    play(game, "e2e4")
    state = wait(game, lambda g: g["status"] != "RUNNING")
    assert (state["status"], state["result"]) == ("FAILED", "*")


@pytest.mark.parametrize("change", [
    {"opening_mode": "none"}, {"depth": 25}, {"seed": None}, {"personality_mode": "legacy"},
    {"qualified_resources": {}}, {"profile_source": "individual"},
])
def test_tampered_checkpoint_is_rejected(bundle, change):
    game = bundle["new"]()
    ident = game.start(GOOD)["id"]
    game.shutdown()
    path = bundle["workspace"] / "human-games" / ident / "state.json"
    state = json.loads(path.read_text())
    state["config"].update(change)
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError):
        bundle["new"]()
    with pytest.raises(ValueError):
        my_games._document(bundle["workspace"], ident)


def test_missing_bundle_explains_the_fix_and_is_announced(tmp_path):
    workspace = tmp_path / "arena"
    workspace.mkdir()
    game = human_game.HumanGame(tmp_path, workspace)
    with pytest.raises(human_game.HumanInput, match="qualified_runtime prepare"):
        game.start(GOOD)
    assert not (workspace / "human-games").exists()
    manager = arena.ArenaManager(tmp_path, workspace)
    try:
        assert manager.status()["qualified_ready"] is False
        (tmp_path / qr.bundle_name()).mkdir()
        assert manager.status()["qualified_ready"] is True
    finally:
        manager.shutdown()


@pytest.mark.skipif(not REAL, reason="Requires pinned real Rodent bundle")
@pytest.mark.parametrize("slug", ["fischer", "carlsen", "capablanca", "keres"])
def test_real_homologated_opponent(tmp_path, slug):
    game = human_game.HumanGame(Path(REAL), tmp_path)
    ident = game.start({**GOOD, "opponent": slug})["id"]
    # Unusual on purpose: leaves the historical repertoire quickly.
    for number, uci in enumerate(("a2a4", "h2h4", "a4a5"), 1):
        play(game, uci)
        state = wait(game, lambda g: g["revision"] == 2 * number or g["status"] != "RUNNING", 60)
        assert state["status"] == "RUNNING"
    game.action({"id": ident, "action": "resign"})
    record = my_games._document(tmp_path, ident)[0]
    assert (record["outcome"], record["profile_source"]) == ("loss", "qualified")
