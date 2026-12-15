"""Profile recovery accepts only exact, replayed historical bytes."""
import base64
from hashlib import sha256
import json
from zipfile import ZipFile

import pytest

from chesssim import cp_v5, roster_strategy
from chesssim.measured_profiles import (
    consolidate_profiles, index_reports, parameters, recover_profiles,
)

RAW = b"setoption name OwnAttack value 100\nsetoption name PiecePressure value 120\nsetoption name PassedPawns value 150\nsetoption name PawnStructure value 125\nsetoption name Contempt value -5\n"
SPEC = {"family": "phase", "axes": [["OwnAttack", "PiecePressure"],
                                      ["PassedPawns", "PawnStructure"]], "direction": 0}


def attestation(raw=RAW, recipe="original"):
    return {"slug": "sample", "engine_sha256": "engine", "source_sha256": "corpus",
            "stockfish_sha256": "reference", "profile_sha256": sha256(raw).hexdigest(),
            "profile_base64": base64.b64encode(raw).decode(), "recipe": [recipe, 16, 100000]}


def roster_report(two_passes=True, family="phase"):
    spec = {**SPEC, "family": family}
    raw = RAW
    anchor_name = "retry-anchor"
    seen = {cp_v5.identity(raw, 16, 100000)}
    report = attestation()
    report["strategy"] = {**spec, "anchor": {"profile_sha256": sha256(RAW).hexdigest(),
                                            "recipe": ["original", 16, 100000]}}
    report["passes"] = []
    expected = {sha256(RAW).hexdigest(): RAW}
    for stage in range(1, 3 if two_passes else 2):
        proposals = roster_strategy.proposals(spec, raw, 16, 100000, seen, stage, 50000, 0)
        inventory, cases = {}, {}
        for i, (label, blob, depth, cap) in enumerate(proposals):
            h = sha256(blob).hexdigest()
            key = f"v5p{stage}-{i:02}"
            inventory[key] = {"hypothesis": label, "profile_sha256": h, "depth": depth, "nodes": cap}
            cases[key] = ["v5-profile-" + h[:20] if blob != raw else anchor_name, depth, cap]
            expected[h] = blob
        chosen = next(iter(inventory))
        report["passes"].append({"inventory": inventory, "cases": cases, "selected": chosen})
        raw = expected[inventory[chosen]["profile_sha256"]]
        anchor_name = cases[chosen][0]
        seen.update(cp_v5.identity(blob, d, n) for _, blob, d, n in proposals)
    report.update(attestation(raw, report["passes"][-1]["cases"][chosen][0]))
    report["selected"] = chosen
    return report, expected


def test_recovers_all_roster_variants_from_exact_previous_profile():
    report, expected = roster_report()
    result = recover_profiles(report, attestation())
    assert set(result) == set(expected)
    for h, blob in expected.items():
        assert base64.b64decode(result[h]["profile_base64"]) == blob
        assert result[h]["parameters"] == parameters(blob)


def test_numeric_parameters_preserve_negative_values_and_ignore_book_paths():
    values = parameters(RAW + b"setoption name GuideBookFile value guide/simple.bin\n")
    assert values["Contempt"] == -5
    assert "GuideBookFile" not in values
    with pytest.raises(ValueError, match="ambiguous"):
        parameters(RAW + b"setoption name Contempt value 5\n")


def test_corrupt_selected_profile_bytes_are_rejected():
    report = attestation()
    report["profile_base64"] = base64.b64encode(RAW + b"x").decode()
    with pytest.raises(ValueError, match="profile digest"):
        recover_profiles(report)


def test_replayed_inventory_hash_mismatch_is_rejected():
    report, _ = roster_report(False)
    report["passes"][0]["inventory"]["v5p1-01"]["profile_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="inventory digest"):
        recover_profiles(report, attestation())


def test_wrong_prior_engine_or_profile_is_rejected():
    report, _ = roster_report(False)
    prior = attestation()
    prior["engine_sha256"] = "other"
    with pytest.raises(ValueError, match="engine"):
        recover_profiles(report, prior)
    prior = attestation(RAW + b"; comment\n")
    with pytest.raises(ValueError, match="anchor profile"):
        recover_profiles(report, prior)


def test_missing_anchor_does_not_invent_other_profiles():
    report, _ = roster_report(False)
    diagnostics = []
    result = recover_profiles(report, diagnostics=diagnostics)
    assert set(result) == {report["profile_sha256"]}
    assert any(d["reason"] == "MISSING_ANCHOR_BYTES" for d in diagnostics)


def test_legacy_report_with_passes_does_not_replay_roster_hypotheses():
    report = attestation()
    report.update(strategy="v5", passes=[{"cases": {"key": ["unproven", 16, 100000]}}])
    result = recover_profiles(report)
    assert set(result) == {report["profile_sha256"]}
    assert result[report["profile_sha256"]]["recipe_names"] == ["original"]


def test_zip_index_preserves_payload_identity_and_bound_anchor(tmp_path):
    prior = attestation()
    raw = json.dumps(prior).encode()
    report, expected = roster_report(False)
    report["strategy"]["anchor"]["report_sha256"] = sha256(raw).hexdigest()
    with ZipFile(tmp_path / "first.zip", "w") as z:
        z.writestr("prior/report.json", raw)
    with ZipFile(tmp_path / "second.zip", "w") as z:
        z.writestr("sample/report.json", json.dumps(report))
    reports = index_reports(tmp_path)
    assert reports[sha256(raw).hexdigest()]["report"] == prior
    result = consolidate_profiles(tmp_path)
    assert set(expected) <= set(result["profiles"])
    assert not result["errors"]


@pytest.mark.parametrize("family", ["search", "limited", "stratified"])
def test_search_and_limited_hypotheses_replay_exact_historical_rounding(family):
    report, expected = roster_report(False, family)
    result = recover_profiles(report, attestation())
    assert set(expected) == set(result)
    for h, blob in expected.items():
        assert base64.b64decode(result[h]["profile_base64"]) == blob


def test_wrong_prior_file_binding_is_rejected():
    report, _ = roster_report(False)
    report["strategy"]["anchor"]["report_sha256"] = "a" * 64
    prior = {"report": attestation(), "file_sha256": "b" * 64}
    with pytest.raises(ValueError, match="report digest"):
        recover_profiles(report, prior)


def test_recipe_budget_cannot_be_changed_under_verified_profile():
    report, _ = roster_report(False)
    report["passes"][0]["cases"]["v5p1-01"][1] = 20
    with pytest.raises(ValueError, match="budget"):
        recover_profiles(report, attestation())
