"""Opt-in normalization, provenance and real UCI integration."""
import json
import os
from pathlib import Path

import chess.pgn
import pytest

from chesssim.arena import ArenaManager, normalize_config
from chesssim.catalog import load_roster
from chesssim.cups import CupManager
from chesssim.cup_games import play_cup_game
from chesssim.cup_rules import normalize, stage_game
from chesssim.leagues import LeagueManager, default_engine_runner, normalize_config as league_config
from chesssim.matches import play_duel
from chesssim.qualified_runtime import (
    BOOKS, MODE, NODE_CAP, PROFILE_KEYS, SLUGS, VERSION, assets, headers,
    resolve, verify_headers, verify_openings,
)


@pytest.mark.parametrize("manager", [CupManager, LeagueManager])
def test_new_real_events_are_homologated_and_legacy_ones_read_only(tmp_path, manager):
    service = manager(tmp_path, tmp_path)
    try:
        raw = {"name": "Evento novo", "participants": ["fischer", "tal"]}
        ident = service.create(raw)["id"]
        assert service.detail(ident)["config"]["personality_mode"] == MODE
        with pytest.raises(ValueError, match="Escolha os motores homologados"):
            service.create({**raw, "personality_mode": "legacy"})
        projected = service.create({**raw, "execution_mode": "fast_statistical"})["id"]
        assert "personality_mode" not in service.detail(projected)["config"]
        # A legacy event saved before the removal: listed and opened, never played.
        folder = service._dir(ident)
        path = next(folder.glob("*.json"))
        saved = json.loads(path.read_text())
        del saved["config"]["personality_mode"]
        if "rules_digest" in saved:
            from chesssim.cup_rules import checksum
            saved["rules_digest"] = checksum(saved["config"])
        path.write_text(json.dumps(saved))
        before = path.read_bytes()
        assert service.detail(ident)["status"] == "READY"
        with pytest.raises(ValueError, match="Legado"):
            service.run(ident)
        assert path.read_bytes() == before
    finally:
        service.shutdown()


def test_duel_is_homologated_by_default():
    assert normalize_config({"white": "fischer", "black": "tal"})["mode"] == MODE
    raw = {"white": "fischer", "black": "kasparov", "personality_mode": MODE}
    assert normalize_config(raw)["mode"] == MODE
    with pytest.raises(ValueError):
        normalize_config({**raw, "depth": 16})
    pending = next((p.slug for p in load_roster() if p.slug not in SLUGS), None)
    if pending is not None:
        with pytest.raises(ValueError):
            normalize_config({**raw, "black": pending})


@pytest.mark.parametrize("factory", [normalize, league_config])
def test_only_real_qualified_participants(factory):
    # An odd-sized frozen inventory is valid; a league lineup must be even.
    participants = sorted(SLUGS)[:len(SLUGS) - len(SLUGS) % 2]
    raw = {"name": "Teste homologado", "participants": participants,
           "personality_mode": MODE, "execution_mode": "engine_full"}
    assert factory(raw)["personality_mode"] == MODE
    with pytest.raises(ValueError):
        factory({**raw, "execution_mode": "fast_statistical"})
    pending = next((p.slug for p in load_roster() if p.slug not in SLUGS), None)
    if pending is not None:
        with pytest.raises(ValueError):
            factory({**raw, "participants": ["fischer", "tal", "karpov", pending]})


def test_missing_bundle_no_fallback(tmp_path):
    with pytest.raises(ValueError, match="Motores homologados ausentes"):
        resolve(tmp_path, SLUGS)


def test_headers_reject_modified_book_and_depth():
    frozen = assets()
    resources = {"engine_sha256": frozen["fischer"]["hashes"]["rodent"],
                 "profile_sha256": {s: frozen[s]["hashes"][PROFILE_KEYS[s]] for s in SLUGS},
                 "book_sha256": {s: BOOKS[s][0] for s in SLUGS},
                 "depths": {s: frozen[s]["depth"] for s in SLUGS},
                 "personality_mode": MODE, "version": VERSION, "node_cap": NODE_CAP}
    game = chess.pgn.Game()
    headers(game, "fischer", "kasparov", resources, 2029, 1)
    verify_headers(game, "fischer", "kasparov", resources, 2029, 1)
    game.headers["ProductDepthBlack"] = "16"
    with pytest.raises(ValueError):
        verify_headers(game, "fischer", "kasparov", resources, 2029, 1)
    headers(game, "fischer", "kasparov", resources, 2029, 1)
    resources["book_sha256"]["fischer"] = "0" * 64
    with pytest.raises(ValueError):
        verify_headers(game, "fischer", "kasparov", resources, 2029, 1)


@pytest.mark.skipif(not os.getenv("CHESSSIM_QUALIFIED_RODENT"), reason="Requires pinned real Rodent bundle")
def test_real_qualified_three_execution_paths(tmp_path, monkeypatch):
    root = Path(os.environ["CHESSSIM_QUALIFIED_RODENT"])
    folder, players, books, depths, resources = resolve(root, sorted(SLUGS))
    assert depths == {"fischer": 16, "tal": 16, "karpov": 16, "kasparov": 20,
                      "alekhine": 16, "botvinnik": 20, "smyslov": 20, "petrosian": 16,
                      "spassky": 20, "lasker": 20, "rubinstein": 20, "anand": 20,
                      "steinitz": 20, "anderssen": 16, "tarrasch": 20, "marshall": 16,
                      "nimzowitsch": 20, "reti": 20, "larsen": 16, "topalov": 20,
                      "chiburdanidze": 16, "vachier-lagrave": 10,
                      "taimanov": 16, "gligoric": 16, "grischuk": 15,
                      "mamedyarov": 18, "portisch": 20, "ivanchuk": 14, "kamsky": 20, "capablanca": 18, "kramnik": 19, "carlsen": 17, "korchnoi": 24,
                      "caruana": 24, "gelfand": 24, "hou-yifan": 24, "karjakin": 24,
                      "leko": 24, "nepomniachtchi": 24, "pillsbury": 24, "polugaevsky": 24,
                      "reshevsky": 24, "svidler": 24, "mequinho": 24,
                      "aronian": 24, "ding-liren": 24, "geller": 24, "keres": 24, "wesley-so": 24}
    pair = ("chiburdanidze", "vachier-lagrave")
    _, p, b, d, res = resolve(root, pair)
    output = play_duel(folder, tmp_path, p[pair[0]], p[pair[1]], depth=20,
                       reverse=False, max_plies=24, use_books=False,
                       historical_openings=b, node_cap=res.get("node_cap"),
                       product_depths=d, qualified_resources=res, opening_seed=2029)
    report = json.loads((output / "summary.json").read_text())
    assert report["qualified_resources"] == res
    assert res["node_caps"] == {"chiburdanidze": 5000000, "vachier-lagrave": 1125000}
    with (output / "jogo_1.pgn").open() as stream:
        game = chess.pgn.read_game(stream)
    assert game is not None and not game.errors
    verify_headers(game, *pair, res, 2029, 1)
    verify_openings(game, *pair, books, 2029, 1)
    assert len(list(game.mainline_moves())) > 16

    # Exercise the actual Arena session/preflight path with a bounded real runner.
    def arena_runner(root, output, white, black, **kwargs):
        assert kwargs["product_depths"] == d
        kwargs["max_plies"] = 24
        return play_duel(root, output, white, black, **kwargs)

    manager = ArenaManager(root, tmp_path / "arena", runner=arena_runner)
    try:
        manager.launch({"white": pair[0], "black": pair[1], "personality_mode": MODE,
                        "reverse": False})
        manager._thread.join(timeout=180)
        assert not manager._thread.is_alive()
        session = manager.status()["session"]
        assert session["status"] in ("COMPLETED", "INCOMPLETE")
        assert session["config"]["personality_mode"] == MODE
    finally:
        manager.shutdown()

    cfg = normalize({"name": "Copa homologada", "preset": "custom",
                     "participants": sorted(SLUGS), "personality_mode": MODE})
    spec = stage_game({"id": "r01-m01", "round": 1, "players": ["anderssen", "vachier-lagrave"]}, cfg, 0, 0)
    game, meta = play_cup_game(root, spec, cfg, resources, lambda: False, max_plies=24)
    verify_headers(game, spec["white"], spec["black"], resources, cfg["seed"], spec["round"])
    verify_openings(game, spec["white"], spec["black"], books, cfg["seed"], spec["round"])
    assert meta["plies"] > 16
    assert game.headers["TimeControl"] == "40/5400:1800+30"

    import chesssim.leagues as leagues
    original = leagues._play_one

    def bounded(*args, **kwargs):
        args = list(args)
        args[6] = 24
        return original(*args, **kwargs)

    monkeypatch.setattr(leagues, "_play_one", bounded)
    cfg = league_config({"name": "Liga homologada", "participants": sorted(SLUGS)[:len(SLUGS) - len(SLUGS) % 2],
                         "personality_mode": MODE})
    match = {"white": "vachier-lagrave", "black": "nimzowitsch", "round": 1}
    game, meta = default_engine_runner(root, match, cfg, lambda: False)
    verify_headers(game, match["white"], match["black"], resources, cfg["seed"], 1)
    verify_openings(game, match["white"], match["black"], books, cfg["seed"], 1)
    assert meta["plies"] > 16
    assert game.headers["TimeControl"] == "+".join(map(str, cfg["clock"]))


def test_individual_node_caps_and_headers(monkeypatch):
    import chesssim.qualified_runtime as runtime
    frozen = assets()
    frozen["fischer"]["uci_node_cap"] = 1600000
    monkeypatch.setattr(runtime, "assets", lambda: frozen)
    pair = ("fischer", "kasparov")
    resources = {"engine_sha256": frozen["fischer"]["hashes"]["rodent"],
                 "profile_sha256": {s: frozen[s]["hashes"][PROFILE_KEYS[s]] for s in pair},
                 "book_sha256": {s: BOOKS[s][0] for s in pair},
                 "depths": {s: frozen[s]["depth"] for s in pair},
                 "personality_mode": MODE, "version": VERSION,
                 "node_caps": {"fischer": 1600000, "kasparov": NODE_CAP}}
    game = chess.pgn.Game()
    headers(game, *pair, resources, 2029, 1)
    verify_headers(game, *pair, resources, 2029, 1)
    assert game.headers["NodeCapWhite"] == "1600000"
    assert game.headers["NodeCapBlack"] == str(NODE_CAP)
    assert "NodeCap" not in game.headers
    assert runtime.search_limit(resources, *pair).endswith("nodes-white=1600000;nodes-black=5000000")
    headers(game, *reversed(pair), resources, 2029, 2)
    assert game.headers["NodeCapBlack"] == "1600000"
    verify_headers(game, *reversed(pair), resources, 2029, 2)
    game.headers["NodeCapBlack"] = str(NODE_CAP)
    with pytest.raises(ValueError):
        verify_headers(game, *reversed(pair), resources, 2029, 2)
    resources["node_caps"]["fischer"] = NODE_CAP
    with pytest.raises(ValueError):
        runtime.node_caps(resources, pair)


@pytest.mark.parametrize("cap", [True, 0, -1, 5000001, 1.6, "1600000"])
def test_invalid_individual_budget(cap):
    from chesssim.qualified_runtime import asset_node_cap
    with pytest.raises(ValueError):
        asset_node_cap({"uci_node_cap": cap})


def test_explicit_product_exceptions_preserve_calibration_and_limits():
    import base64
    from hashlib import sha256
    from chesssim.qualified_runtime import asset_node_cap
    frozen = assets()
    expected = {"chiburdanidze": (16, 5000000, 15453916053),
                "vachier-lagrave": (10, 1125000, 15452919562)}
    for slug, (depth, nodes, artifact) in expected.items():
        a = frozen[slug]
        assert a["release_scope"] == "MAINTAINER_APPROVED_PRODUCT"
        assert a["depth"] == depth and asset_node_cap(a) == nodes
        assert a["qualification_artifact_id"] == artifact
        assert sha256(base64.b64decode(a["profile_base64"], validate=True)).hexdigest() == a["hashes"]["profile"]
        assert a["test_gate"] == "NOT_RUN_DEVELOPMENT_FAILED"
        assert not a["gates"]["phase_balance"] and a["evidence"]["test"] is None


def test_numeric_product_profiles_and_deferred_confirmation():
    from chesssim.cp_product_policy import assess
    frozen = assets()
    for slug in ("taimanov", "gligoric", "grischuk", "mamedyarov", "portisch", "ivanchuk", "kamsky", "kramnik"):
        asset = frozen[slug]
        ev = asset["evidence"]
        assert assess(ev["fit"], ev["tune"], ev["test"])["eligible"]
        assert asset["test_gate"] == "UNCERTAIN_EQUIVALENCE"
        assert ev["confirmation"] == "PENDING"
        assert not asset["gates"]["independent_confirmation"]


@pytest.mark.skipif(not os.getenv("CHESSSIM_QUALIFIED_RODENT"), reason="Requires pinned real Rodent bundle")
@pytest.mark.parametrize("pair", [("taimanov", "gligoric"), ("grischuk", "mamedyarov"),
                                 ("portisch", "ivanchuk"), ("kamsky", "gligoric"),
                                 ("capablanca", "kamsky"), ("kramnik", "capablanca"), ("carlsen", "kramnik"),
                                 ("korchnoi", "carlsen"),
                                 ("caruana", "karjakin"), ("gelfand", "svidler"),
                                 ("hou-yifan", "leko"), ("nepomniachtchi", "polugaevsky"),
                                 ("pillsbury", "reshevsky"), ("mequinho", "korchnoi"),
                                 ("aronian", "ding-liren"), ("geller", "keres"), ("wesley-so", "mequinho")])
def test_real_numeric_product_pairs(tmp_path, pair):
    root = Path(os.environ["CHESSSIM_QUALIFIED_RODENT"])
    folder, p, books, depths, resources = resolve(root, pair)
    output = play_duel(folder, tmp_path, p[pair[0]], p[pair[1]], depth=20,
                       reverse=False, max_plies=24, use_books=False,
                       historical_openings=books, node_cap=resources.get("node_cap"),
                       product_depths=depths, qualified_resources=resources)
    with (output / "jogo_1.pgn").open() as stream:
        game = chess.pgn.read_game(stream)
    assert game is not None and not game.errors
    verify_headers(game, *pair, resources, 2029, 1)
    verify_openings(game, *pair, books, 2029, 1)
    assert len(list(game.mainline_moves())) > 16


def test_capablanca_product_release_is_diagnostic_not_independent():
    from chesssim.cp_product_policy import assess
    a = assets()["capablanca"]
    ev = a["evidence"]
    assert assess(ev["fit"], ev["tune"], ev["test"])["eligible"]
    assert a["qualification_artifact_id"] == 16106329790
    assert a["depth"] == 18 and a["uci_node_cap"] == 1470000
    assert a["test_scope"] == "REUSED_RESERVED_DIAGNOSTIC"
    assert a["test_gate"] == "INSUFFICIENT_RESERVED_EVIDENCE"
    assert ev["confirmation"] == "PENDING"
    assert not a["gates"]["independent_confirmation"]


def test_carlsen_reserved_product_release():
    from chesssim.cp_product_policy import assess
    a = assets()["carlsen"]
    ev = a["evidence"]
    assert assess(ev["fit"], ev["tune"], ev["test"])["eligible"]
    assert a["qualification_artifact_id"] == 16354172942
    assert a["depth"] == 17 and a["uci_node_cap"] == 1870000
    assert a["test_scope"] == "RESERVED" and a["test_gate"] == "EXCELLENT"
    assert ev["confirmation"] == "PENDING"
    assert not a["gates"]["independent_confirmation"]


def test_korchnoi_numeric_product_release_preserves_diagnostic_scope():
    from chesssim.cp_product_policy import assess
    a = assets()["korchnoi"]
    ev = a["evidence"]
    assert len(SLUGS) == 49
    assert a["qualification_run_id"] == 48904429562
    assert a["qualification_artifact_id"] == 16616311046
    assert a["depth"] == 24 and a["uci_node_cap"] == 5000000
    assert a["hashes"]["profile"] == "17f36c89aa7752128723ab61081be2c467f9726e9666cb73d360107e15e3463a"
    assert assess(ev["fit"], ev["tune"], ev["test"])["eligible"]
    assert ev["category"] == "A"
    assert ev["global_delta_cp"] == pytest.approx(.9733268423155521)
    assert a["test_scope"] == "RESERVED_DIAGNOSTIC" and a["test_gate"] == "EXCELLENT"
    assert ev["confirmation"] == "PENDING"
    assert not a["gates"]["independent_confirmation"]
    assert a["practical_evidence"]["wdl"] == [4, 0, 0]
    assert all(g["usable"] for g in a["practical_evidence"]["games"])
    assert normalize_config({"white": "korchnoi", "black": "carlsen", "personality_mode": MODE})["mode"] == MODE


@pytest.mark.parametrize("factory", [normalize, league_config])
@pytest.mark.parametrize("rated", [True, False])
def test_qualified_competitions_support_explicit_rating(factory, rated):
    cfg = factory({"name": "Homologados com escolha de rating",
                   "participants": ["fischer", "tal"],
                   "personality_mode": MODE, "rated": rated})
    assert cfg["rated"] is rated
    assert cfg["personality_mode"] == MODE


@pytest.mark.parametrize("factory", [normalize, league_config])
@pytest.mark.parametrize("rated", ["false", 0, 1, None])
def test_rating_choice_requires_boolean(factory, rated):
    with pytest.raises(ValueError, match="booleana"):
        factory({"name": "Configuração inválida",
                 "participants": ["fischer", "tal"], "rated": rated})


@pytest.mark.parametrize("factory", [normalize, league_config])
def test_projection_cannot_enable_rating(factory):
    with pytest.raises(ValueError, match="Projeções"):
        factory({"name": "Projeção sem Elo", "participants": ["fischer", "tal"],
                 "execution_mode": "fast_statistical", "rated": True})
