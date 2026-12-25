"""Evidence remains tied to exact profiles, positions, arms and references."""
import base64
from copy import deepcopy
from hashlib import sha256
import json
import sys
from zipfile import ZipFile

import chess

from chesssim.adaptive_quality_parity import _policy_metric
from chesssim.measurement_inventory import consolidate


RAW = b"setoption name OwnAttack value 100\n"
PROFILE = sha256(RAW).hexdigest()
RECIPE = ["personal", 10, 50000]


def report():
    return {"slug": "p", "source_sha256": "a"*64, "engine_sha256": "b"*64,
            "stockfish_sha256": "c"*64, "profile_base64": base64.b64encode(RAW).decode(),
            "profile_sha256": PROFILE, "recipe": RECIPE, "selected": "r",
            "passes": [{"cases": {"r": RECIPE}, "selected": "r",
                        "inventory": {"r": {"profile_sha256": PROFILE, "depth": 10, "nodes": 50000}}}]}


def row(*, game="game1", chosen="d2d4", best=10):
    evaluations = {"g1f3": {"move": "g1f3", "cp": best, "mate": None},
                   "e2e4": {"move": "e2e4", "cp": 6, "mate": None},
                   chosen: {"move": chosen, "cp": 8, "mate": None}}
    return {"id": "position1", "game": game, "arm": "fit", "phase": "opening",
            "fen": chess.STARTING_FEN, "prefix": [], "move": "e2e4",
            "moves": {"human": "e2e4", "r": chosen}, "stable": True,
            "telemetry": {"r": {"depth": 10, "nodes": 45000}},
            "scores": {"human": _policy_metric(evaluations["g1f3"], evaluations["e2e4"]),
                       "r": _policy_metric(evaluations["g1f3"], evaluations[chosen])},
            "reference": [{"depth": 24, "ranked": [evaluations["g1f3"]],
                           "evals": evaluations, "inconsistent": False}]}


def archive(tmp_path, name="1.zip", **members):
    path = tmp_path / name
    with ZipFile(path, "w") as zipped:
        for member, value in members.items():
            zipped.writestr(member, json.dumps(value))
    return path


def consolidate_test(tmp_path, **kwargs):
    return consolidate(tmp_path, roster=["p"], registry=kwargs.pop("registry", {}), **kwargs)


def test_roster_checkpoint_has_verified_parameters_and_exact_reference(tmp_path):
    archive(tmp_path, **{"p/report.json": report(),
                         "p/fit1.json": {"binding": "binding-fit", "rows": [row()]}})
    doc = consolidate_test(tmp_path)
    assert doc["schema"] == "measurement-inventory-v1"
    obs, = doc["observations"]
    assert obs["arm"] == "fit" and obs["delta_cp"] == 2
    assert obs["parameters"] == {"OwnAttack": 100, "depth": 10, "node_cap": 50000}
    assert obs["profile_bytes_verified"] and obs["profile_attested"]
    assert obs["model_eligible"] and obs["reference_verified"]
    assert obs["checkpoint_binding"] == "binding-fit"


def test_legacy_embedded_rows_prove_other_search_recipes_of_same_profile(tmp_path):
    legacy = report()
    legacy.pop("passes")
    legacy.update(coarse_cases={"r": RECIPE, "more": ["personal", 12, 80000]})
    r = row()
    r["moves"]["more"] = r["moves"]["r"]
    r["scores"]["more"] = dict(r["scores"]["r"])
    r["telemetry"]["more"] = {"depth": 12, "nodes": 79000}
    legacy["coarse_rows"] = [r]
    archive(tmp_path, **{"results/report.json": legacy})
    doc = consolidate_test(tmp_path)
    assert len(doc["observations"]) == 2
    assert all(obs["model_eligible"] for obs in doc["observations"])
    assert {obs["depth"] for obs in doc["observations"]} == {10, 12}


def test_reserved_and_tune_never_enter_training_even_if_partition_says_fit(tmp_path):
    r = report()
    r["baseline_recipe"] = RECIPE
    archive(tmp_path, **{"p/report.json": r,
                         "p/tune1.json": {"binding": "tune", "rows": [row()]},
                         "p/reserved.json": {"binding": "test", "rows": [row()]}})
    doc = consolidate_test(tmp_path)
    assert {obs["arm"] for obs in doc["observations"]} == {"tune", "test"}
    assert all(obs["partition_arm"] == "fit" for obs in doc["observations"])
    assert not any(obs["model_eligible"] for obs in doc["observations"])


def test_game_or_position_reused_across_arms_is_quarantined(tmp_path):
    archive(tmp_path, **{"p/report.json": report(),
                         "p/fit1.json": {"binding": "fit", "rows": [row()]},
                         "p/tune1.json": {"binding": "tune", "rows": [row(game="another-game")]}})
    doc = consolidate_test(tmp_path)
    fit = next(obs for obs in doc["observations"] if obs["arm"] == "fit")
    assert "DEVELOPMENT_OR_RESERVED_OVERLAP" in fit["conflicts"]
    assert not fit["model_eligible"]


def test_profile_digest_mismatch_is_preserved_but_not_model_eligible(tmp_path):
    r = report()
    r["profile_base64"] = base64.b64encode(RAW+b"; changed\n").decode()
    archive(tmp_path, **{"p/report.json": r,
                         "p/fit1.json": {"binding": "fit", "rows": [row()]}})
    doc = consolidate_test(tmp_path)
    assert doc["issues"][0]["kind"] == "PROFILE_BYTES_MISMATCH"
    obs, = doc["observations"]
    assert obs["profile_attested"] and not obs["profile_bytes_verified"]
    assert not obs["model_eligible"]


def test_different_recorded_references_are_separate_comparison_groups(tmp_path):
    r = report()
    r["passes"].append(deepcopy(r["passes"][0]))
    archive(tmp_path, **{"p/report.json": r,
                         "p/fit1.json": {"binding": "fit1", "rows": [row(best=10)]},
                         "p/fit2.json": {"binding": "fit2", "rows": [row(best=20)]}})
    doc = consolidate_test(tmp_path)
    assert len(doc["observations"]) == 2
    assert len({obs["comparison_key"] for obs in doc["observations"]}) == 2
    assert all(obs["comparable_score"] for obs in doc["observations"])


def test_conflicting_exact_engine_choices_cannot_be_reused(tmp_path):
    r = report()
    r["passes"].append(deepcopy(r["passes"][0]))
    archive(tmp_path, **{"p/report.json": r,
                         "p/fit1.json": {"binding": "fit1", "rows": [row()]},
                         "p/fit2.json": {"binding": "fit2", "rows": [row(chosen="e2e3")]}})
    doc = consolidate_test(tmp_path)
    assert len(doc["observations"]) == 2
    assert not any(obs["reusable_move"] for obs in doc["observations"])
    assert all("CONFLICTING_ENGINE_MEASUREMENT" in obs["conflicts"] for obs in doc["observations"])


def test_duplicate_scores_do_not_hide_conflicting_telemetry(tmp_path):
    r = report()
    r["passes"].append(deepcopy(r["passes"][0]))
    changed = row()
    changed["telemetry"]["r"]["nodes"] = 44999
    archive(tmp_path, **{"p/report.json": r,
                         "p/fit1.json": {"binding": "fit1", "rows": [row()]},
                         "p/fit2.json": {"binding": "fit2", "rows": [changed]}})
    doc = consolidate_test(tmp_path)
    assert len(doc["observations"]) == 2
    assert not any(obs["reusable_move"] for obs in doc["observations"])


def test_partial_selection_without_final_report_retains_bound_checkpoint(tmp_path):
    archive(tmp_path, **{"p/selection-1.json": report(),
                         "p/fit1.json": {"binding": "partial-fit", "rows": [row()]}})
    doc = consolidate_test(tmp_path)
    assert doc["observations"][0]["model_eligible"]
    assert not doc["players"]["p"]["reports"][0]["final"]


def test_duplicate_archives_do_not_duplicate_observations(tmp_path):
    members = {"p/report.json": report(), "p/fit1.json": {"binding": "fit", "rows": [row()]}}
    archive(tmp_path, "one.zip", **members)
    archive(tmp_path, "two.zip", **members)
    doc = consolidate_test(tmp_path)
    assert len(doc["observations"]) == 1
    assert doc["unique_payloads"] == 2


def test_tampered_metrics_do_not_pass_reference_verification(tmp_path):
    r = row()
    r["scores"]["r"]["cp_loss"] = 999
    archive(tmp_path, **{"p/report.json": report(),
                         "p/fit1.json": {"binding": "fit", "rows": [r]}})
    doc = consolidate_test(tmp_path)
    obs, = doc["observations"]
    assert not obs["reference_verified"] and not obs["model_eligible"]


def test_legacy_frozen_aggregate_retains_registry_and_artifact_provenance(tmp_path):
    raw = {"players": {"p": {"accepted": True}}}
    archive(tmp_path, "123.zip", **{"release-proposals.json": raw})
    expected = sha256(json.dumps(raw).encode()).hexdigest()
    registry = {"p": {"qualification_run_id": 44, "qualification_artifact_id": 123,
                      "qualification_report_sha256": expected}}
    doc = consolidate_test(tmp_path, registry=registry)
    player = doc["players"]["p"]
    assert player["status"] == "FROZEN_REFERENCE" and player["readonly"]
    assert player["observations"] == 0
    assert player["registry_artifact_sources"][0]["qualification_report_hash_match"]


def test_orphan_checkpoint_keeps_exposure_without_inventing_provenance(tmp_path):
    archive(tmp_path, **{"p/fit1.json": {"binding": "fit", "rows": [row()]},
                         "p/tune1.json": {"binding": "tune", "rows": [row(game="other")]}})
    doc = consolidate_test(tmp_path)
    player = doc["players"]["p"]
    assert player["used_games"]["fit"] == ["game1"]
    assert player["used_games"]["tune"] == ["other"]
    assert len(player["used_fens"]["fit"]) == 1
    assert doc["observations"]
    assert not any(obs["provenance_complete"] for obs in doc["observations"])
    assert not any(obs["model_eligible"] for obs in doc["observations"])


def test_legacy_strategy_label_does_not_mask_embedded_rows(tmp_path):
    r = report()
    r["strategy"] = "older-runner-v2"
    r["coarse_cases"] = {"r": RECIPE}
    r["coarse_rows"] = [row()]
    archive(tmp_path, **{"results/report.json": r})
    assert consolidate_test(tmp_path)["observations"][0]["model_eligible"]


def test_cli_binds_complete_jsonl_before_publishing_metadata(tmp_path, monkeypatch):
    from chesssim import measurement_inventory as inventory
    metadata, observations = tmp_path / "inventory.json", tmp_path / "observations.jsonl"
    doc = {"schema": "measurement-inventory-v1", "observations": [{"arm": "fit", "value": 2}],
           "summary": {"observations": 1}}
    monkeypatch.setattr(inventory, "consolidate", lambda root: deepcopy(doc))
    monkeypatch.setattr(sys, "argv", ["inventory", "--artifacts-root", str(tmp_path),
                                     "--output", str(metadata), "--observations-output", str(observations)])
    inventory.main()
    saved = json.loads(metadata.read_text())
    assert "observations" not in saved
    assert saved["observations_sha256"] == sha256(observations.read_bytes()).hexdigest()
    assert json.loads(observations.read_text()) == doc["observations"][0]
    assert not list(tmp_path.glob("*.tmp"))
