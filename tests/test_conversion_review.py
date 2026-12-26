from copy import deepcopy
import json

import chess
import pytest

from chesssim import conversion_policy as policy, conversion_review as runner
from chesssim.conversion_audit import compare, verified_results
from chesssim.qualified_runtime import assets


def test_existing_assets_have_exact_historical_exception_only():
    assert set(assets()) == set(policy.BASELINE["assets"]) | set(policy.APPROVALS)
    assert not set(policy.BASELINE["assets"]) & set(policy.APPROVALS)
    for slug, asset in assets().items():
        if slug in policy.APPROVALS:
            assert policy.require_review(slug, asset) == "REVIEWED"
            with pytest.raises(ValueError, match="Unreviewed"):
                policy.require_review(slug, dict(asset, depth=asset["depth"] + 1))
            continue
        assert policy.require_review(slug, asset) == "EXISTING_ASSET_UNDER_REVIEW"
        with pytest.raises(ValueError, match="Missing"):
            policy.require_review(slug, dict(asset, depth=asset["depth"] + 1))
    with pytest.raises(ValueError, match="Missing"):
        policy.require_review("other", assets()["fischer"])


def test_complete_review_does_not_auto_approve_or_transfer(monkeypatch):
    metric = dict(games=20, successes=8, control_successes=7, p_worse=0.9)
    review = dict(schema=policy.SCHEMA, panel_sha256=policy.BASELINE["panel_sha256"],
                  conversion=metric, defense=metric.copy(), report_sha256="1" * 64)
    asset = {"conversion_review": review, "depth": 16}
    with pytest.raises(ValueError, match="Unreviewed"):
        policy.require_review("other", asset)
    monkeypatch.setitem(policy.APPROVALS, "other", (policy.digest(asset), "1" * 64))
    assert policy.require_review("other", asset) == "REVIEWED"
    with pytest.raises(ValueError, match="Unreviewed"):
        policy.require_review("other", dict(asset, depth=15))
    for change in ({"games": 19}, {"p_worse": 0.025}, {"successes": True}):
        modified = deepcopy(asset)
        modified["conversion_review"]["defense"].update(change)
        with pytest.raises(ValueError, match="defense"):
            policy.require_review("other", modified)


def test_paired_counts_draw_is_only_success_for_defense():
    results = [(i, role, "draw") for i in range(20) for role in ("conversion", "defense")]
    summary = policy.summarize(results)
    assert summary["complete"] and not summary["activation"]
    assert summary["conversion"]["successes"] == 0
    assert summary["defense"]["successes"] == 20
    assert not policy.summarize(results[:-1])["complete"]
    for extra in (results[0], (20, "defense", "win"), (0, "conversion", "timeout")):
        with pytest.raises(ValueError):
            policy.summarize(results + [extra])


@pytest.mark.parametrize("bad_role", ["conversion", "defense"])
def test_only_paired_discordances_trigger_deficit(bad_role):
    baseline = [(i, role, "win" if role == bad_role else "loss")
                for i in range(20) for role in ("conversion", "defense")]
    actual = [(i, role, "loss" if role == bad_role else "win") for i, role, _ in baseline]
    assert compare(actual, baseline[:-1])["status"] == "INSUFFICIENT_CONTROL"
    result = compare(actual, baseline)
    assert result["status"] == "REVIEW_DEFICIT"
    assert result[bad_role]["setbacks"] == 20
    assert result[bad_role]["p_worse"] == 1 / 2**20
    assert not result["activation"]


def test_replay_rejects_adjudication_and_wrong_pov():
    pgn = '[Result "0-1"]\n\n1. f3 e5 2. g4 Qh4# 0-1'
    assert runner.replay(pgn, chess.STARTING_FEN, False) == "win"
    assert runner.replay(pgn, chess.STARTING_FEN, True) == "loss"
    with pytest.raises(ValueError):
        runner.replay(pgn.replace("Qh4#", "a6"), chess.STARTING_FEN, True)
    with pytest.raises(ValueError):
        runner.replay(pgn.replace("0-1", "1-0"), chess.STARTING_FEN, False)
    with pytest.raises(ValueError):
        runner.replay(pgn, "other", False)


def test_real_starts_balanced_and_distinct():
    points = policy.BASELINE["sources"]
    assert len(points) == len({p["game"] for p in points}) == 20
    for phase in ("middlegame", "endgame"):
        for white in (True, False):
            assert sum(p["phase"] == phase and p["white_adv"] == white for p in points) == 5


def test_live_roster_and_candidate_cannot_replace_anchor(tmp_path):
    current = assets()
    plan = {"frozen_registry_sha256": policy.digest(current), "players": {
        slug: {} for slug in sorted(runner.campaign_slugs()) if slug not in current}}
    assert len(runner.candidates(plan, tmp_path)) == 64
    slug = next(iter(plan["players"]))
    proof = dict(identity=["schema", slug, policy.digest(plan)], status="PREFLIGHT_PASSED")
    report = dict(proof, slug=slug, recipe=["alias", 16, 5000000], profile_sha256="sha",
                  profile_base64="encoded", engine_sha256=runner.cp.RODENT_HASHES["rodent"])
    for sub, name, doc in (("preflight", "preflight", proof), ("run", "report", report)):
        folder = tmp_path / sub / slug
        folder.mkdir(parents=True)
        (folder / (name + ".json")).write_text(json.dumps(doc))
    jobs = runner.candidates(plan, tmp_path)
    assert (slug, "candidate") in jobs and (slug, "anchor") in jobs
    report["identity"] = []
    (folder / "report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="Unverified"):
        runner.candidates(plan, tmp_path)


def test_auditor_rejects_wrong_report_identity(tmp_path):
    bad = dict.fromkeys(("schema", "slug", "kind", "profile_sha256", "limits", "panel_sha256",
                        "control", "engine_sha256", "simple_sha256", "source_sha256", "implementation"))
    (tmp_path / "report.json").write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="identity"):
        verified_results(tmp_path, [])


def test_phase_recipe_limits_follow_the_board():
    recipes = {"opening": {"depth": 24, "cap": 5_000_000}, "middlegame": {"depth": 24, "cap": 150_000},
               "endgame": {"depth": 24, "cap": 62_000}}
    assert runner.valid_limits((recipes,)) and runner.valid_limits((24, 62_000))
    assert not runner.valid_limits((24, 5)) and not runner.valid_limits((24,) * 3)
    with pytest.raises(ValueError, match="phase recipes"):
        runner.valid_limits(({"opening": recipes["opening"]},))
    assert runner.budget((recipes,), chess.Board()) == (24, 5_000_000)
    assert runner.budget((recipes,), chess.Board("8/5k2/8/8/8/8/3K4/6R1 w - - 0 60")) == (24, 62_000)
    assert runner.budget((16, 40_000), chess.Board()) == (16, 40_000)
