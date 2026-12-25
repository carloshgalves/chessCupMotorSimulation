from pathlib import Path
import chess
import pytest

from chesssim import bilateral_cp as cp
from chesssim import roster_strategy as plan
from chesssim import roster_calibration as runner
from chesssim import cp_sensitivity as sensitivity
from chesssim.cp_v5 import identity

RAW = "".join(f"setoption name {k} value 100\n" for k in cp.EVAL_KEYS).encode()


def test_complete_pending_roster_and_two_running_pilots():
    doc = plan.manifest()
    scheduled = [s for pair in doc["pairs"] for s in pair]
    assert len(scheduled) == len(set(scheduled)) == 29
    assert len(doc["players"]) == 31
    assert ["caruana"] in doc["pairs"]
    assert "korchnoi" not in doc["players"]
    released = {s for s, a in cp.assets().items() if a.get("partition_version") == plan.STRENGTH_PARTITION}
    assert set(doc["players"]) & set(cp.assets()) == released
    assert set(doc["players"]) - set(scheduled) == {"leko", "mequinho"}
    assert doc["existing_run"] == 48900632387


def test_duplicate_rejected(monkeypatch):
    doc = plan.manifest()
    doc["pairs"][0] = doc["pairs"][1]
    monkeypatch.setattr(plan, "MANIFEST", Path("unused"))
    original = cp.load
    monkeypatch.setattr(cp, "load", lambda path: doc if path == plan.MANIFEST else original(path))
    with pytest.raises(ValueError, match="duplicated"):
        plan.manifest()


@pytest.mark.parametrize("slug", [s for pair in plan.manifest()["pairs"] for s in pair])
def test_real_budgets_and_disjoint_second_pass(slug):
    spec = plan.manifest()["players"][slug]
    _, depth, cap = spec["anchor"]["recipe"] if spec["anchor"] else ("seed", 16, cp.CAP)
    seen = {identity(RAW, depth, cap)}
    for stage in (1, 2):
        proposals = plan.proposals(spec, RAW, depth, cap, seen, stage,
                                   spec.get("mean_nodes"), spec["direction"])
        keys = {identity(raw, d, n) for _, raw, d, n in proposals}
        assert len(keys) == len(proposals) >= 2 and not seen & keys
        assert all(6 <= d <= 24 and 10000 <= n <= cp.CAP for _, d, n in keys)
        if spec["family"] in ("phase", "limited"):
            assert all((d, n) == (depth, cap) for _, d, n in keys)
        if spec["direction"] > 0:
            assert any(d > depth or n > cap for _, d, n in keys)
        if spec["direction"] < 0:
            assert any(n < spec["mean_nodes"] for _, _, n in keys)
        seen.update(keys)


def test_karjakin_exhausted_budget_grid():
    spec = plan.manifest()["players"]["karjakin"]
    seen = {identity(RAW, d, cp.CAP) for d in (18, 19)}
    proposals = plan.proposals(spec, RAW, 17, 4500000, seen, 1, spec["mean_nodes"], 1)
    assert any(d > 17 and blob != RAW for _, blob, d, _ in proposals)


def position(prefix, move):
    board = chess.Board()
    for uci in prefix:
        board.push_uci(uci)
    return {"prefix": prefix, "move": move, "fen": board.fen(), "phase": "opening"}


def test_style_and_balance():
    white = position([], "e2e4")
    black = position(["e2e4"], "e7e5")
    capture = position(["e2e4", "d7d5"], "e4d5")
    assert len(plan.stratify([white]*8 + [black, capture], 3)) == 3
    assert black in plan.stratify([white]*8 + [black, capture], 3)
    assert capture in plan.stratify([white]*8 + [black, capture], 3)
    rows = [{**white, "moves": {"human": "e2e4", "same": "e2e4", "other": "g1f3"}}]
    gaps = plan.style(rows, ["same", "other"], "opening")
    assert gaps["same"]["distance"] == 0 < gaps["other"]["distance"]


def test_style_cannot_override_phase_violation():
    good = dict(delta_cp=1, numeric=90, coverage=1, phase_support=dict.fromkeys(cp.PHASES, 30),
                phase_delta=dict.fromkeys(cp.PHASES, 1), severe_gap=0, mate_gap=0)
    bad = {**good, "phase_delta": dict.fromkeys(cp.PHASES, 11)}
    both = {"a": good, "b": good}
    assert sensitivity.select(both, both, both, {}, style_penalty={"a": .2}) == "b"
    assert sensitivity.select(both, {"a": good, "b": bad}, both, {}, style_penalty={"a": .2}) == "a"


def test_digest_check_before_anchor_use(tmp_path):
    (tmp_path / "prior-keres.json").write_text("{}")
    with pytest.raises(ValueError, match="digest"):
        runner.previous_report("keres", plan.manifest()["players"]["keres"], tmp_path)
