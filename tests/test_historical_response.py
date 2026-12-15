"""Historical modelling retains physical controls and evaluation boundaries."""
import base64
from hashlib import sha256
import json
import sys

import pytest

from chesssim import historical_response as history
from chesssim.measured_profiles import parameters

PHASES = ("opening", "middlegame", "endgame")


def dataset(configurations=9, groups=1, extra_parameters=0):
    profiles, rows = {}, []
    for x in range(configurations):
        raw = (f"setoption name OwnAttack value {100 + x}\n"
               "setoption name Contempt value -5\n" +
               ''.join(f"setoption name Extra{i} value {100 + x * (i+2)}\n"
                       for i in range(extra_parameters))).encode()
        h = sha256(raw).hexdigest()
        profiles[h] = {"profile_base64": base64.b64encode(raw).decode(),
                       "parameters": parameters(raw)}
        for group in range(groups):
            for game in range(24):
                for phase in PHASES:
                    rows.append({"slug": "sample", "arm": "fit", "game": f"g{game}",
                                 "phase": phase, "position_id": f"g{game}-{phase}",
                                 "recipe_id": h, "profile_sha256": h, "depth": 16,
                                 "node_cap": 100000, "delta_cp": 2*(x-4),
                                 "checkpoint_binding": f"checkpoint-{group}",
                                 "source_file_sha256": f"file-{group}", "stage": "fit1",
                                 "source_sha256": "corpus", "engine_sha256": "engine",
                                 "stockfish_sha256": "reference", "reference_id": f"ref-{game}-{phase}",
                                 "numeric": True, "stable": True, "provenance_complete": True,
                                 "profile_attested": True, "profile_bytes_verified": False,
                                 "row_legal": True, "reusable_move": True,
                                 "comparable_score": True, "reference_verified": True,
                                 "model_eligible": False, "conflicts": []})
    return {"players": {"sample": {"frozen": False, "arms": {}}}, "observations": rows}, {"profiles": profiles}


def test_exact_recovered_bytes_make_fit_contrasts_available():
    inventory, profiles = dataset()
    result = history.analyse_inventory(inventory, profiles)
    player = result["players"]["sample"]
    assert result["schema"] == "response-history-analysis-v1"
    assert player["status"] == "VALIDATED"
    assert player["model"]["parameter_names"] == ["OwnAttack"]
    assert player["selected_group"]["configurations"] == 9
    assert player["training_observations"] == 9*24*3
    assert player["qualification"] is False


def test_reserved_and_tune_observations_cannot_enter_model():
    inventory, profiles = dataset()
    for arm in ("tune", "test"):
        inventory["observations"] += [{**r, "arm": arm, "delta_cp": 9999}
                                      for r in inventory["observations"] if r["arm"] == "fit"]
    result = history.analyse_inventory(inventory, profiles)
    player = result["players"]["sample"]
    assert player["status"] == "VALIDATED"
    assert player["training_observations"] == 9*24*3
    assert player["excluded_observations"]["NOT_FIT"] == 9*24*3*2


def test_reference_contexts_cannot_supply_missing_configuration_contrasts():
    inventory, profiles = dataset()
    for i, row in enumerate(inventory["observations"]):
        row["checkpoint_binding"] = row["recipe_id"]
    result = history.analyse_inventory(inventory, profiles)
    player = result["players"]["sample"]
    assert len(player["groups"]) == 9
    assert player["status"] == "NEED_MEASUREMENTS"
    assert player["selected_group"]["configurations"] == 1


def test_all_varying_physical_parameters_are_accounted_for():
    inventory, profiles = dataset(extra_parameters=4)
    result = history.analyse_inventory(inventory, profiles)
    player = result["players"]["sample"]
    assert player["status"] == "NEED_MEASUREMENTS"
    assert "TOO_MANY_VARYING_PARAMETERS" in player["reasons"]
    assert len(player["selected_group"]["varying_parameters"]) == 5
    assert player["model"] is None


def test_frozen_assets_are_references_and_never_retrained(monkeypatch):
    inventory, profiles = dataset()
    inventory["players"]["sample"]["frozen"] = True
    def no_fit(*args, **kwargs):
        raise AssertionError("Frozen recipe must not be retrained")
    monkeypatch.setattr(history, "fit_response", no_fit)
    result = history.analyse_inventory(inventory, profiles)
    player = result["players"]["sample"]
    assert player["status"] == "READ_ONLY_BASELINE"
    assert player["model"] is None


def test_uncertain_scores_and_overlap_flags_are_not_rehabilitated_by_profile_bytes():
    inventory, profiles = dataset()
    inventory["observations"][0]["conflicts"] = ["DEVELOPMENT_OR_RESERVED_OVERLAP"]
    inventory["observations"][1]["reference_verified"] = False
    player = history.analyse_inventory(inventory, profiles)["players"]["sample"]
    assert player["excluded_observations"]["CONFLICTING_MEASUREMENT"] == 1
    assert player["excluded_observations"]["UNVERIFIED_REFERENCE_SCORE"] == 1


def test_profile_index_with_unmatched_bytes_is_rejected():
    inventory, profiles = dataset()
    h = next(iter(profiles["profiles"]))
    profiles["profiles"][h]["profile_base64"] = base64.b64encode(b"invalid").decode()
    with pytest.raises(ValueError, match="digest"):
        history.analyse_inventory(inventory, profiles)



def test_one_checkpoint_cannot_pool_different_references_at_same_position():
    inventory, profiles = dataset()
    inventory["observations"][0]["reference_id"] = "different-ref"
    player = history.analyse_inventory(inventory, profiles)["players"]["sample"]
    assert player["status"] == "NEED_MEASUREMENTS"
    assert "MIXED_REFERENCE_CONDITIONS" in player["reasons"]
    assert player["model"] is None



def test_cli_checks_observation_file_binding_before_analysis(tmp_path, monkeypatch):
    rows = tmp_path / "observations.jsonl"
    rows.write_text('{}\n')
    metadata = tmp_path / "inventory.json"
    metadata.write_text(json.dumps({"observations_file": str(rows),
                                    "observations_sha256": "0" * 64, "players": {}}))
    profiles = tmp_path / "profiles.json"
    profiles.write_text('{"profiles": {}}')
    monkeypatch.setattr(sys, "argv", ["historical_response", "--inventory", str(metadata),
                                     "--profiles", str(profiles), "--output", str(tmp_path / "out.json")])
    with pytest.raises(ValueError, match="observations file digest"):
        history.main()



def test_complete_fit_context_is_preferred_over_larger_screening_inventory(monkeypatch):
    full, profiles = dataset(configurations=9)
    pilot, pilot_profiles = dataset(configurations=12)
    for row in pilot["observations"]:
        row["source_file_sha256"] = "pilot-file"
        row["checkpoint_binding"] = "pilot-binding"
    full["observations"] += [r for r in pilot["observations"] if int(r["game"][1:]) < 8]
    profiles["profiles"].update(pilot_profiles["profiles"])
    def insufficient(samples, names):
        count = len({r["game"] for r in samples})
        return {"status": "NEED_MEASUREMENTS", "reasons": [
            "INSUFFICIENT_PHASE_SUPPORT" if count < 12 else "NO_VALIDATED_PREDICTIVE_GAIN"]}
    monkeypatch.setattr(history, "fit_response", insufficient)
    player = history.analyse_inventory(full, profiles)["players"]["sample"]
    assert player["selected_group"]["configurations"] == 9
    assert min(player["selected_group"]["phase_game_support"].values()) == 24
    assert player["reasons"] == ["NO_VALIDATED_PREDICTIVE_GAIN"]
