import base64
from hashlib import sha256
import json
from pathlib import Path
import random

import chess
import chess.pgn
import pytest

from chesssim import common_strength as common
from chesssim.bilateral_cp import RODENT_HASHES

ROOT = Path(__file__).parents[1]
PLAN = json.loads((ROOT / "docs/evidence/common-strength-plan.json").read_text())


def test_plan_is_balanced_and_unique():
    boards = common.validate_plan(PLAN)
    assert len(boards) == 40 and len(common.schedule(PLAN)) == 160
    assert len(set(common.schedule(PLAN))) == 160
    assert all(-20 <= cp <= 80 for cp in PLAN["opening_cp"]) and len(PLAN["opening_cp"]) == 40
    assert set(PLAN["ratings"]) <= set(PLAN["players"])
    with pytest.raises(ValueError, match="repeated"):
        common.validate_plan({**PLAN, "openings": PLAN["openings"][:1] * 2})


def test_shards_cover_every_game_once():
    games = common.schedule(PLAN)
    assert sorted(g for k in range(4) for g in games[k::4]) == sorted(games)


def simulated(strengths, seed=3, gap=150, count=40):
    rng = random.Random(seed)
    return {s: {rival: [sum(rng.random() < common.expected(e - shift) for _ in range(2)) for _ in range(count)]
                for rival, shift in (("light", 0), ("heavy", gap))} for s, e in strengths.items()}


def test_scale_recovers_known_strengths():
    truth = {"a": 250, "b": 100, "c": -50, "d": -200}
    result = common.summarize(simulated(truth, count=400), {})
    assert [r["slug"] for r in result["table"]] == ["a", "b", "c", "d"]
    assert abs(result["rival_gap"] - 150) < 40
    for row in result["table"]:
        assert abs(row["elo"] - truth[row["slug"]]) < 45
        assert row["interval"][0] <= truth[row["slug"]] <= row["interval"][1]


def test_inversion_needs_clear_evidence_and_the_same_era():
    ratings = {"a": {"rating": 2840, "year": 2014}, "b": {"rating": 2700, "year": 2010},
               "c": {"rating": 2600, "year": 1975}}
    clear = common.summarize(simulated({"a": -200, "b": 200, "c": 400}), ratings)
    assert [(p["stronger"], p["weaker"]) for p in clear["pairs"]] == [("a", "b")]
    assert len(clear["inversions"]) == 1
    assert not common.summarize(simulated({"a": 100, "b": 100, "c": 0}), ratings)["inversions"]
    assert clear["activation"] is False and clear["status"] == "REQUIRES_HUMAN_REVIEW"


def test_extreme_scores_stay_finite():
    scores = {"a": {r: [2.0] * 4 for r in common.RIVALS}, "b": {r: [0.0] * 4 for r in common.RIVALS}}
    table = common.summarize(scores, {})["table"]
    assert table[0]["slug"] == "a" and abs(table[0]["elo"]) < 1500


def report(tmp_path, **change):
    profile = b"; test\n"
    doc = {"slug": "caruana", "profile_base64": base64.b64encode(profile).decode(),
           "profile_sha256": sha256(profile).hexdigest(), "engine_sha256": RODENT_HASHES["rodent"],
           "recipe": ["Seq", 24, 623000], **change}
    path = tmp_path / "caruana" / "report.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(doc))
    return path, sha256(path.read_bytes()).hexdigest()


def test_candidate_is_bound_to_its_report(tmp_path):
    path, sha = report(tmp_path)
    assert common.candidate(path, "caruana", sha)[1] == [24, 623000]
    with pytest.raises(ValueError, match="digest"):
        common.candidate(path, "caruana", "0" * 64)
    path, sha = report(tmp_path, recipe=["Seq", 24, 10_000_000])
    with pytest.raises(ValueError, match="Invalid candidate"):
        common.candidate(path, "caruana", sha)


def test_run_resumes_and_collect_rejects_changes(tmp_path, monkeypatch):
    path, sha = report(tmp_path)
    plan = {**PLAN, "openings": PLAN["openings"][:2], "players": {"caruana": {
        "run": "1", "artifact": "x", "report_sha256": sha}}}
    calls = []

    def fake(root, focal, limits, start, rival, white):
        calls.append((rival, white))
        game = chess.pgn.Game()
        game.setup(start)
        node, board = game, start.copy(stack=False)
        # Shuffle a knight on each side until the third repetition.
        while not board.is_game_over(claim_draw=True):
            legal = list(board.legal_moves)
            back = board.move_stack[-2] if len(board.move_stack) > 1 else None
            move = chess.Move(back.to_square, back.from_square) if back else next(
                m for m in legal if board.piece_type_at(m.from_square) == chess.KNIGHT
                and not board.is_capture(m))
            node = node.add_variation(move)
            board.push(move)
        game.headers["Result"] = board.outcome(claim_draw=True).result()
        return str(game)

    monkeypatch.setattr(common, "play", fake)
    monkeypatch.setattr(common, "install", lambda root, slug, profile: None)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    state = tmp_path / "state"
    common.run(plan, "caruana", path, bundle, state, games=3)
    assert len(calls) == 3 and common.collect(plan, "caruana", path, state) is None
    common.run(plan, "caruana", path, bundle, state)
    assert len(calls) == 8
    assert common.collect(plan, "caruana", path, state) == {r: [1.0, 1.0] for r in common.RIVALS}
    stored = next((state / "caruana").glob("*.json"))
    doc = json.loads(stored.read_text())
    stored.write_text(json.dumps({**doc, "result": "win"}))
    with pytest.raises(ValueError, match="binding"):
        common.collect(plan, "caruana", path, state)
