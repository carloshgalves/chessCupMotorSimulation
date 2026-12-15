"""New measurements retain provenance, arm separation and exact installed values."""
from collections import defaultdict
import json
from math import exp, log

import pytest

from chesssim.measured_calibration import (
    DurableMeasurements, measured_bracket, physical_point,
    training_samples, used_evidence,
)
from chesssim.cp_checkpoints import Paused


def test_neighbor_bounds_follow_actual_observations():
    assert measured_bracket([10, 15, 16, 20], 15, []) == [10, 16]
    assert measured_bracket([15], 15, [6, 14, 16, 24]) == [14, 16]
    assert measured_bracket([15, 16], 15, []) == [15, 16]


def test_installed_node_budget_preserves_non_round_historical_anchor():
    p = physical_point({"depth": 17.2, "log_node_cap": log(1034483), "OwnAttack": 101.2})
    assert round(exp(p["log_node_cap"])) == 1034483
    assert p["depth"] == 17 and p["OwnAttack"] == 101


def test_all_previous_exposures_exclude_independent_reserved_games():
    inv = {"players": {"p": {"used_games": {"fit": ["f"], "tune": ["v"], "test": ["t"]},
                              "used_fens": {"test": ["fen"]}}}}
    used = used_evidence(inv, "p")
    assert used["fit"]["games"] == {"f"}
    assert used["tune"]["games"] == {"v"}
    assert used["test"]["positions"] == {"fen"}


@pytest.mark.parametrize("arm", ["tune", "test", "excluded_test"])
def test_runner_refuses_validation_or_reserved_training(arm):
    with pytest.raises(ValueError, match="FIT"):
        training_samples([{"arm": arm}], {}, {})


def verify(rows, panel, _cases):
    assert [r["id"] for r in rows] == [r["id"] for r in panel]


def test_each_completed_position_survives_pause_and_partial_tail(tmp_path):
    chk = DurableMeasurements(tmp_path, None, ["identity"])
    panel = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    calls = []
    def first(_ref, _engines, _cases, rows):
        calls.append(rows[0]["id"])
        chk.request_stop()
        return rows
    with pytest.raises(Paused):
        chk.measure("fit", None, {}, {}, panel, {}, measure=first, verify=verify)
    journal = tmp_path / "fit.jsonl"
    with journal.open("ab") as stream:
        stream.write(b'{"interrupted')
    resumed = DurableMeasurements(tmp_path, None, ["identity"])
    def rest(_ref, _engines, _cases, rows):
        calls.append(rows[0]["id"])
        return rows
    rows = resumed.measure("fit", None, {}, {}, panel, {}, measure=rest, verify=verify)
    assert calls == ["a", "b", "c"]
    assert rows == panel
    assert len(journal.read_text().splitlines()) == 4


def test_changed_measurement_binding_and_corrupted_chain_are_rejected(tmp_path):
    c = DurableMeasurements(tmp_path, None, [1])
    c.measure("fit", None, {}, {}, [{"id": "a"}], {},
              measure=lambda _r, _e, _c, p: p, verify=verify)
    with pytest.raises(ValueError, match="identity"):
        DurableMeasurements(tmp_path, None, [2]).measure("fit", None, {}, {}, [{"id": "a"}], {}, verify=verify)
    path = tmp_path / "fit.jsonl"
    lines = path.read_text().splitlines()
    record = json.loads(lines[1])
    record["row"]["id"] = "tampered"
    path.write_text(lines[0] + "\n" + json.dumps(record) + "\n")
    with pytest.raises(ValueError, match="hash"):
        c.measure("fit", None, {}, {}, [{"id": "a"}], {}, verify=verify)


def test_historical_census_does_not_reassign_test_to_fit(monkeypatch):
    import chess
    from chesssim import measured_calibration as runner
    game = chess.pgn.Game()
    game.headers["Result"] = "1-0"
    meta = {"mainline_sha256": "previous-test", "date": 2015, "color": "white"}
    monkeypatch.setitem(runner.cp.PERIOD, "p", (2010, 2020))
    monkeypatch.setattr(runner.cp, "_iter_verified_games", lambda *a: iter([(game, meta)]))
    monkeypatch.setattr(runner.cp, "partition", lambda *a: "fit")
    used = defaultdict(lambda: {"games": set(), "positions": set()})
    used["test"]["games"].add("previous-test")
    panels = runner.historical_panels("p", (b"", [meta], None, None, "p"), used)
    assert panels == {"fit": [], "tune": [], "test": []}


def test_old_reserved_position_in_new_game(monkeypatch):
    import chess
    from chesssim import measured_calibration as runner
    game = chess.pgn.Game()
    game.headers["Result"] = "1-0"
    board = chess.Board()
    node = game
    for san in "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7 Re1 b5 Bb3 d6 c3 O-O h3".split():
        node = node.add_variation(board.push_san(san))
    meta = {"mainline_sha256": "fresh", "date": 2015, "color": "white"}
    monkeypatch.setitem(runner.cp.PERIOD, "p", (2010, 2020))
    monkeypatch.setattr(runner.cp, "_iter_verified_games", lambda *a: iter([(game, meta)]))
    monkeypatch.setattr(runner.cp, "partition", lambda *a: "excluded_test")
    used = defaultdict(lambda: {"games": set(), "positions": set()})
    data = (b"", [meta], None, None, "p")
    row, = runner.historical_panels("p", data, used)["test"]
    used["test"]["positions"].add(" ".join(row["fen"].split()[:4]))
    assert not runner.historical_panels("p", data, used)["test"]


def test_exclusive_and_stale_evidence(tmp_path):
    from chesssim.measured_calibration import checked_report, exclusive
    with exclusive(tmp_path), pytest.raises(BlockingIOError), exclusive(tmp_path):
        pass
    for name in ("report.json", "preflight.json"):
        path = tmp_path / name
        path.write_text(json.dumps({"identity": ["schema", "slug", 1], "slug": "slug"}))
        with pytest.raises(ValueError, match="Stale"):
            checked_report(path, ["schema", "slug", 2])


def test_queue_restart_preserves_budget():
    from scripts.run_response_queue import allowance
    assert allowance({"elapsed_seconds": 86390}, 315) == (86390, 10)
    assert allowance({"elapsed_seconds": 86401}, 315) == (86401, 0)
