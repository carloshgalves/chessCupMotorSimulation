"""Cup #58 acceptance: verified UCI outcomes enter History/Elo, projections do not."""
from __future__ import annotations

import time
from types import SimpleNamespace

import chess
import pytest

import qualified_stub
from chesssim import cups
from chesssim import cup_games
from chesssim.competition_rating import build_rating_ledger, rating_report
from chesssim.history_stats import player_stats, verified_competition_games


def settings(*, method="engine_full"):
    return {
        "name": "Copa dos Imortais", "edition": "2026",
        "preset": "custom", "participants": ["fischer", "tal"],
        "execution_mode": method, "seed": 2025, "depth": 4,
    }


def until_done(manager: cups.CupManager, ident: str):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        report = manager.detail(ident)
        if not manager.busy and report["status"] != "RUNNING":
            return report
        time.sleep(0.02)
    raise AssertionError("Cup worker did not complete")


class LegalUci:
    def play(self, board, limit, game, info):
        uci = ("f2f3", "e7e5", "g2g4", "d8h4")[board.ply()]
        move = chess.Move.from_uci(uci)
        assert move in board.legal_moves
        return SimpleNamespace(move=move)

    def quit(self):
        pass

    def close(self):
        pass


@pytest.fixture
def local_cups(tmp_path, monkeypatch):
    root = tmp_path / "engine"
    root.mkdir()
    workspace = tmp_path / "local"
    workspace.mkdir()
    monkeypatch.setattr(cups,"resolve_qualified",qualified_stub.resolve)
    monkeypatch.setattr(cup_games,"resolve",qualified_stub.resolve)
    manager = cups.CupManager(root, workspace)
    manager.runner = lambda root_arg, spec, cfg, resources, stop: (
        cup_games.play_cup_game(
            root_arg, spec, cfg, resources, stop,
            factory=lambda *args, **kwargs: LegalUci(),
        )
    )
    try:
        yield workspace, manager
    finally:
        manager.shutdown()


def test_cup_uci_game_updates_profile_history_and_classical_rating(local_cups):
    workspace, manager = local_cups
    ident = manager.create(settings())["id"]
    manager.run(ident)
    result = until_done(manager, ident)
    assert result["completed_games"] == 1
    assert result["recent"][0]["source"] == "engine_full"
    assert result["available_pgn"] == 1
    assert result["status"] == "PAUSED"

    before = {p.relative_to(workspace).as_posix(): p.read_bytes()
              for p in (workspace / "cups" / ident).rglob("*") if p.is_file()}
    fischer = player_stats(workspace, "fischer")
    tal = player_stats(workspace, "tal")
    # The seeded stage lottery decides colors independently; Fool's Mate
    # is always a Black victory, not necessarily Tal's victory.
    played = result["recent"][0]
    assert played["result"] == "0-1"
    winner = played["black"]
    assert fischer["totals"] == {
        "games": 1, "completed": 1,
        "wins": int(winner == "fischer"), "draws": 0,
        "losses": int(winner != "fischer"),
        "incomplete": 0, "tournaments": 1, "duels": 1,
    }
    assert tal["totals"]["games"] == 1
    assert tal["totals"]["wins"] == int(winner == "tal")
    assert tal["totals"]["duels"] == 1
    assert fischer["coverage"]["cup_verified_games"] == 1
    assert fischer["coverage"]["arena_verified_games"] == 0
    assert fischer["coverage"]["tournament_verified_games"] == 0
    assert fischer["coverage"]["cups_seen"] == 1
    assert "cup_local" in fischer["scope"]["sources"]
    assert tal["opponents"][0]["slug"] == "fischer"

    records, coverage = verified_competition_games(workspace)
    assert len(records) == 1
    game = records[0]
    assert game["origin"] == "cup"
    assert game["id"].startswith("cup:" + ident)
    assert game["time_control"] == "classical"
    assert game["clock"] == [5400, 30]
    assert game["rating_eligible"] is True
    assert len(game["evidence_pgn_sha256"]) == 64
    assert coverage["verified_games"] == 1
    assert coverage["cup_verified_games"] == 1
    report = rating_report(workspace, modality="classical")
    assert report["counts"]["scored_games"] == 1
    assert report["available_modalities"]["classical"] == 1
    assert rating_report(workspace, modality="rapid")["counts"]["scored_games"] == 0
    assert rating_report(workspace, modality="blitz")["counts"]["scored_games"] == 0
    after = {p.relative_to(workspace).as_posix(): p.read_bytes()
             for p in (workspace / "cups" / ident).rglob("*") if p.is_file()}
    assert after == before, "GET stats and Elo must not rewrite any Cup artifacts"


def test_synthetic_cup_game_never_adds_history_or_elo(local_cups):
    workspace, manager = local_cups
    ident = manager.create(settings(method="fast_statistical"))["id"]
    manager.run(ident)
    outcome = until_done(manager, ident)
    assert outcome["completed_games"] == 1
    assert outcome["available_pgn"] == 0
    fischer = player_stats(workspace, "fischer")
    assert fischer["totals"]["games"] == 0
    assert fischer["totals"]["tournaments"] == 0
    assert fischer["coverage"]["cup_synthetic_excluded"] == 1
    records, coverage = verified_competition_games(workspace)
    assert records == []
    assert coverage["cup_synthetic_excluded"] == 1
    assert rating_report(workspace, modality="classical")["counts"]["scored_games"] == 0


def test_tampered_cup_pgn_removed_from_statistics_with_coverage(local_cups):
    workspace, manager = local_cups
    ident = manager.create(settings())["id"]
    manager.run(ident)
    game = until_done(manager, ident)["recent"][0]
    pgn = workspace / "cups" / ident / "games" / (game["id"] + ".pgn")
    pgn.write_bytes(pgn.read_bytes() + b"\n; tampered")
    report = player_stats(workspace, "fischer")
    assert report["totals"]["games"] == 0
    assert report["coverage"]["cup_verified_games"] == 0
    assert report["coverage"]["rejected_records"] >= 1
    assert report["coverage"]["partial"] is True
    records, coverage = verified_competition_games(workspace)
    assert records == []
    assert coverage["rejected_records"] >= 1


def test_armageddon_record_counts_in_history_but_not_elo():
    base = {
        "id": "cup:abc:r01-m01-s5-g1",
        "duel_id": "cup:abc:r01-m01",
        "white": "fischer", "black": "tal",
        "status": "COMPLETED", "result": "1/2-1/2",
        "origin": "cup", "recorded_utc": "2026-11-08T00:00:00+00:00",
        "time_control": "unclassified", "clock": None,
        "rating_eligible": False,
        "evidence_pgn_sha256": "a" * 64,
        "engine_strength_config": {
            "engine_sha256": "b" * 64,
            "white_profile_sha256": "c" * 64,
            "black_profile_sha256": "d" * 64,
        },
    }
    report = build_rating_ledger([base], modality="unclassified",
                                  roster=("fischer", "tal"))
    assert report["counts"]["scored_games"] == 0
    assert report["counts"]["ignored_ineligible"] == 1
    with pytest.raises(ValueError, match="booleana"):
        build_rating_ledger([{**base, "rating_eligible": "false"}],
                            modality="unclassified", roster=("fischer", "tal"))


def test_cup_root_symlink_never_leaks_external_pgns(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    (workspace / "cups").symlink_to(external, target_is_directory=True)
    report = player_stats(workspace, "fischer")
    assert report["totals"]["games"] == 0
    assert report["coverage"]["rejected_records"] == 1
    assert report["coverage"]["partial"] is True
    assert not any(external.iterdir())


@pytest.mark.parametrize("rated", [True, False])
def test_cup_explicit_rating_choice_preserves_games(local_cups, rated):
    workspace, manager = local_cups
    ident = manager.create({**settings(), "rated": rated})["id"]
    manager.run(ident)
    assert until_done(manager, ident)["completed_games"] == 1
    records, _ = verified_competition_games(workspace)
    assert len(records) == 1
    assert records[0]["rating_eligible"] is rated
    first = rating_report(workspace, modality="classical")
    assert first["counts"]["scored_games"] == int(rated)
    assert first == rating_report(workspace, modality="classical")


def test_rematch_rejects_entire_duplicate_and_accepts_shared_opening(local_cups):
    import json
    from chesssim.cup_variety import completed_mainlines

    workspace, manager = local_cups
    opening = ("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5", "c2c3", "g8f6",
               "d2d3", "d7d6", "e1g1", "e8g8", "f1e1", "f8e8", "c4b3", "c5b6")
    repetition = ("f3h4", "f6h5", "h4f3", "h5f6") * 2
    calls = []

    class ScriptedUci(LegalUci):
        def __init__(self, sequence):
            self.sequence = sequence

        def play(self, board, limit, game, info):
            move = chess.Move.from_uci(self.sequence[board.ply()])
            assert move in board.legal_moves
            return SimpleNamespace(move=move)

    def runner(root, spec, cfg, resources, stop):
        calls.append(spec["opening_seed"])
        # Both games share a full sixteen-ply opening. The second accepted
        # game diverges afterwards and is allowed through the complete-game check.
        sequence = opening + (() if len(calls) <= 2 else ("a2a3", "a7a6")) + repetition
        return cup_games.play_cup_game(
            root, spec, cfg, resources, stop,
            factory=lambda *args, **kwargs: ScriptedUci(sequence))

    manager.runner = runner
    first = manager.create(settings())["id"]
    manager.run(first)
    assert until_done(manager, first)["completed_games"] == 1
    second = manager.create(settings())["id"]
    manager.run(second)
    assert until_done(manager, second)["completed_games"] == 1
    assert len(calls) == len(set(calls)) == 3
    attempts = sorted((workspace / "cups" / second / "variation").glob("*.json"))
    assert [json.loads(p.read_text())["status"] for p in attempts] == ["DUPLICATE", "DISTINCT"]
    assert len(list((workspace / "cups" / second / "variation").glob("*.pgn"))) == 1
    assert len(completed_mainlines(workspace, "fischer", "tal")) == 2
    assert rating_report(workspace, modality="classical")["counts"]["scored_games"] == 2
    receipts = list((workspace / "cups" / second / "receipts").glob("*.json"))
    row = json.loads(receipts[0].read_text())
    assert row["opening_attempt"] == 2
    assert row["opening_seed"] == calls[-1]


def test_deterministic_repeats_pause_without_changing_rating(local_cups):
    import json
    from chesssim.cup_variety import RETRIES_PER_RUN
    workspace, manager = local_cups
    first = manager.create(settings())["id"]
    manager.run(first)
    assert until_done(manager, first)["completed_games"] == 1
    second = manager.create(settings())["id"]
    manager.run(second)
    end = until_done(manager, second)
    assert end["status"] == "PAUSED"
    assert end["completed_games"] == 0
    assert "repetida" in end["message"]
    attempts = list((workspace / "cups" / second / "variation").glob("*.json"))
    assert len(attempts) == RETRIES_PER_RUN
    assert all(json.loads(p.read_text())["status"] == "DUPLICATE" for p in attempts)
    assert rating_report(workspace, modality="classical")["counts"]["scored_games"] == 1
    assert not list((workspace / "cups" / second / "receipts").glob("*.json"))
    # Persisted attempts survive a new process and keep their identities.
    reloaded = cups.CupManager(manager.root, workspace, runner=manager.runner)
    try:
        reloaded.run(second)
        assert until_done(reloaded, second)["completed_games"] == 0
        assert len(list((workspace / "cups" / second / "variation").glob("*.json"))) == 2 * RETRIES_PER_RUN
    finally:
        reloaded.shutdown()


def test_existing_cup_gets_rematch_protection_without_rewriting_old_results(local_cups):
    import json
    workspace, manager = local_cups
    ident = manager.create(settings())["id"]
    manager.run(ident)
    assert until_done(manager, ident)["completed_games"] == 1
    folder = workspace / "cups" / ident
    manifest_path = folder / "cup.json"
    state = json.loads(manifest_path.read_text())
    del state["config"]["variation_policy"]
    state["rules_digest"] = cups.checksum(state["config"])
    manifest_path.write_text(json.dumps(state))
    receipt_path = next((folder / "receipts").glob("*.json"))
    row = json.loads(receipt_path.read_text())
    for key in ("variation_policy", "opening_seed", "opening_attempt", "sha256"):
        row.pop(key, None)
    # Before the upgrade every game opened with the cup's own seed.
    pgn = folder / row["pgn"]
    lines = [f'[OpeningSeed "{state["config"]["seed"]}"]' if line.startswith("[OpeningSeed ")
             else line for line in pgn.read_text().splitlines()]
    pgn.write_text("\n".join(lines) + "\n")
    row["pgn_sha256"] = cups.file_hash(pgn)
    row["sha256"] = cups.checksum(row)
    receipt_path.write_text(json.dumps(row))
    # This models a pre-upgrade manifest and receipt. Neither is migrated.
    before = receipt_path.read_bytes()
    config_before = manager.detail(ident)["config"]
    manager.run(ident)
    detail = until_done(manager, ident)
    assert detail["status"] == "PAUSED"
    assert detail["completed_games"] == 1
    assert "repetida" in detail["message"]
    assert receipt_path.read_bytes() == before
    assert detail["config"] == config_before
    assert rating_report(workspace, modality="classical")["counts"]["scored_games"] == 1
