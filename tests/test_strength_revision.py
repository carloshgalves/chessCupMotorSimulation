"""The readjustment keeps every margin and confirms only on unseen positions."""
import base64
import json
from hashlib import sha256
from pathlib import Path

import pytest

from chesssim import bilateral_cp as cp, strength_equivalence as se, strength_revision as rv
from chesssim.qualified_runtime import assets

PLAN = "docs/evidence/strength-equivalence-revision-plan.json"
SIMPLE = ("setoption name OwnAttack value 100\nsetoption name PiecePressure value 100\n"
          "setoption name OwnMobility value 0\nsetoption name PawnStructure value 100\n")
ANCHOR = SIMPLE.replace("OwnAttack value 100", "OwnAttack value 160").replace("Mobility value 0", "Mobility value 90")


def test_revision_is_frozen_and_keeps_the_criterion():
    assert sha256(json.dumps(rv.REVISION, sort_keys=True).encode()).hexdigest() == rv.REVISION_SHA256
    assert rv.REVISION["base_criterion_sha256"] == se.CRITERION_SHA256
    levels = rv.REVISION["interval_level_by_attempt"]
    assert all(level in se.CI_KEY and level == pytest.approx(1 - 0.10 / int(k), abs=1e-4)
               for k, level in levels.items())


def test_plan_covers_every_undecided_player_once():
    plan = rv.load_plan(PLAN)["players"]
    extension = se.load_plan("docs/evidence/strength-equivalence-extension-plan.json")["players"]
    assert set(plan) == set(extension) - {s for s, a in assets().items() if "extension" in a}
    assert len(plan) == 14
    for slug, spec in plan.items():
        revision = spec["revision"]
        assert {k: v for k, v in spec.items() if k != "revision"} == extension[slug]
        assert revision["attempt"] == extension[slug]["extension"]["attempt"] + 1
        assert set(revision["start"]) == set(cp.PHASES)
        assert all(se.NODE_FLOOR <= c <= se.NODE_CEILING for c in revision["start"].values())
        assert sha256(base64.b64decode(spec["profile_base64"])).hexdigest() == spec["profile_sha256"]


def test_variants_change_only_their_group():
    found = {k: rv.options(v.decode()) for k, v in rv.profile_variants(ANCHOR.encode(), SIMPLE.encode()).items()}
    assert found["anchor"]["OwnAttack"] == "160"
    assert found["soft"] == {**found["anchor"], "OwnAttack": "130", "OwnMobility": "45"}
    assert found["strong"]["OwnAttack"] == "175"
    assert found["no-attack"] == {**found["anchor"], "OwnAttack": "100"}
    assert found["no-mobility"] == {**found["anchor"], "OwnMobility": "0"}
    assert "no-structure" not in found  # identical to the anchor here


def _style(gain, games=60):
    return [{"game": str(g), "move": "a", "moves": {"anchor": "a" if g % 2 else "b",
                                                    "soft": "a" if g % 2 or g < gain else "b"}}
            for g in range(games)]


def test_variant_needs_a_clear_gain():
    assert rv.choose_variant(_style(20), ["anchor", "soft"])[0] == "soft"
    assert rv.choose_variant(_style(1), ["anchor", "soft"])[0] == "anchor"
    assert rv.choose_variant(_style(0), ["anchor", "soft"])[0] == "anchor"


def test_crossing_interpolates_and_reports_bounds():
    assert rv.crossing([(10_000, -1), (40_000, 1), (160_000, 2)]) == (20_000, None)
    assert rv.crossing([(10_000, .1), (40_000, 1)]) == (10_000, "LOWEST_TESTED")
    assert rv.crossing([(10_000, -2), (40_000, -1)]) == (40_000, "HIGHEST_TESTED")
    levels = rv.level_caps({"opening": 5_000_000, "middlegame": 10_000, "endgame": 200_000})
    for p in cp.PHASES:
        caps = [levels[k][p]["cap"] for k in ("low", "mid", "high")]
        assert caps == sorted(set(caps)) and caps[0] >= se.NODE_FLOOR and caps[-1] <= se.NODE_CEILING


def _pgn(year, moves):
    return (f'[Event "Linares"]\n[Site "X"]\n[Date "{year}.01.02"]\n[White "Polgar, Judit"]\n'
            f'[Black "Other"]\n[Result "1-0"]\n\n{moves} 1-0\n\n')


def test_fresh_panel_never_repeats_a_measured_position():
    shuffle = " ".join(f"{n}. {w} {b}" for n, (w, b) in enumerate(
        [("Nf3", "Nf6"), ("g3", "g6"), ("Bg2", "Bg7"), ("O-O", "O-O"), ("d3", "d6"), ("c3", "c6"), ("h3", "h6"),
         ("a3", "a6"), ("b3", "b6"), ("Bb2", "Bb7"), ("Nbd2", "Nbd7"), ("Qc2", "Qc7"), ("Rfe1", "Rfe8"),
         ("Rad1", "Rad8"), ("e4", "e5"), ("d4", "exd4"), ("cxd4", "c5"), ("d5", "b5"), ("a4", "b4")], 1))
    blob = (_pgn(2002, shuffle) + _pgn(1990, shuffle.replace("19. a4 b4", "19. Kh2 Kh7"))).encode()
    first = rv.fresh_panel("judit-polgar", [blob], {}, [])
    assert first and all(r["arm"] == "fresh" for r in first)
    assert sum(r["peak"] for r in first) * 2 >= len(first)
    again = rv.fresh_panel("judit-polgar", [blob], {}, [{**first[0], "arm": "fit"}])
    assert not {se.fen_key(first[0]["fen"])} & {se.fen_key(r["fen"]) for r in again}
    gap = se.CRITERION["min_ply_gap_within_game_phase"]
    assert all(abs(r["ply"] - first[0]["ply"]) >= gap for r in again if r["game"] == first[0]["game"]
               and r["phase"] == first[0]["phase"])
    exposed = {"test": {"games": [first[0]["game"]], "positions": []}}
    assert first[0]["game"] not in {r["game"] for r in rv.fresh_panel("judit-polgar", [blob], exposed, [])}


def test_workflow_runs_the_revision_module():
    text = Path(".github/workflows/strength-equivalence-slice.yml").read_text()
    assert "module=strength_revision" in text and "(-frozen|-extension|-revision|-crossfit|-retune)?$" in text


def test_a_busy_source_is_tried_again(monkeypatch):
    from urllib.error import HTTPError
    calls, waits = [], []
    monkeypatch.setattr(rv.time, "sleep", waits.append)

    def busy():
        calls.append(1)
        if len(calls) < 3:
            raise HTTPError("https://example.com", 503, "Backend.max_conn reached", None, None)
        return b"games"
    assert rv.patient(busy) == b"games" and waits == [20, 60]

    def changed():
        raise ValueError("hash")
    with pytest.raises(ValueError):
        rv.patient(changed)
    assert len(waits) == 2
