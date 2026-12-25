"""Freeze reviewed strength-equivalence passes into the qualified registry.

Usage: python scripts/register_strength_release.py REPORTS REVIEWS AUDIT_JSON DATE
REPORTS holds <slug>/report.json (the pinned calibration reports), REVIEWS the
conversion-<slug> artifacts. Players with a deficit or a partial review are
refused. DATE is the UTC day of the maintainer's approval. Prints the APPROVALS pairs to record in conversion_policy.py.
"""
import json
import sys
from datetime import date
from hashlib import sha256
from pathlib import Path

from chesssim.conversion_policy import BASELINE, SCHEMA, digest
from chesssim.strength_equivalence import NODE_CEILING

REGISTRY = Path("src/chesssim/data/qualified_game_assets.json")
LAUNCH = Path("docs/evidence/conversion-review-launch.json")
PLAN = Path("docs/evidence/strength-equivalence-plan.json")


def entry(slug, report, source, review, review_sha, period, approved):
    recipe = report["recipe"]
    phases = recipe[1] if isinstance(recipe[1], dict) else None
    limits = [phases] if phases else recipe[1:]
    if (report["status"] != "PRODUCT_PASS" or report["slug"] != slug or review["slug"] != slug
            or review["profile_sha256"] != report["profile_sha256"] or review["limits"] != limits
            or review["panel_sha256"] != BASELINE["panel_sha256"]
            or review["status"] != "REQUIRES_HUMAN_REVIEW" or not review["complete"]):
        raise ValueError("Not releasable: " + slug)
    fields = ("games", "successes", "control_successes", "p_worse", "wins", "draws", "losses", "gains", "setbacks")
    asset = {
        "status": "FROZEN_GAME_ASSET", "profile": recipe[0], "alias": recipe[0],
        "wave_variant": "strength-first-v1" + ("-phase" if phases else ""),
        "depth": 24 if phases else recipe[1], "uci_node_cap": NODE_CEILING if phases else recipe[2],
        "period": period, "internal_opening_book": False, "phase_adaptive_depth": bool(phases),
        "neural_override": False, "release_scope": "MAINTAINER_APPROVED_PRODUCT",
        "partition_version": "strength-equivalence-v1", "criterion_sha256": report["criterion_sha256"],
        "hashes": {"rodent": report["engine_sha256"], "profile": report["profile_sha256"]},
        "profile_base64": report["profile_base64"], "historical_source_sha256": report["source_sha256"],
        "historical_book_digest": report["book_info"]["sha256"],
        "qualification_run_id": int(source["run"]), "qualification_artifact": source["artifact"],
        "qualification_report_sha256": source["report_sha256"], "test_gate": report["status"],
        "evidence": report["confirmation"]["pooled"],
        "practical_evidence": {"clock": "10+2", "opponent": "Simple", "opponent_depths": [10, 10, 16, 16],
                               "games": [{k: g[k] for k in ("status", "termination", "result", "plies", "usable")}
                                         for g in report["clock_games"]]},
        "conversion_review": {"schema": SCHEMA, "panel_sha256": review["panel_sha256"],
                              "report_sha256": review_sha,
                              **{role: {k: review[role][k] for k in fields} for role in ("conversion", "defense")}},
        "decision": f"Maintainer explicitly authorized the product homologation on {approved} (UTC); "
                    "released after the paired conversion and defense review required by the project.",
        "limitations": ["Equivalence covers average move quality in the confirmation panel, not an Elo estimate"],
        "restrictions": ["Frozen exact profile, budget and repertoire; no automatic recalibration"],
    }
    if phases:
        asset["phase_recipes"] = phases
    if "extension_sha256" in report:
        asset["wave_variant"] = "strength-first-v1-extension" + ("-phase" if phases else "")
        asset["extension"] = {
            "sha256": report["extension_sha256"], "attempt": report["attempt"],
            "source": report["extension_source"], "years": report["years"],
            "peak_support": report["peak_support"], "peak_evidence": report["confirmation"]["peak"]}
        asset["limitations"].append("Other years complete the peak sample; the peak alone also met the margin")
    if report["provisional"]:
        asset["provisional"] = True
        asset["limitations"].append("Provisional: independent confirmation of peak-period endgames is still missing")
    return asset


def main():
    reports, reviews = Path(sys.argv[1]), Path(sys.argv[2])
    approved = date.fromisoformat(sys.argv[4]).isoformat()
    audit = {r["slug"]: r for r in json.loads(Path(sys.argv[3]).read_text())["reports"]}
    periods = json.loads(PLAN.read_text())["players"]
    registry = json.loads(REGISTRY.read_text())
    launch = json.loads(LAUNCH.read_text())
    for slug in launch["players"]:  # earlier releases stay exactly as approved
        source = launch["candidates"][slug]
        raw = (reports / slug / "report.json").read_bytes()
        if sha256(raw).hexdigest() != source["report_sha256"]:
            raise ValueError("Wrong calibration report: " + slug)
        path = reviews / f"conversion-{slug}" / "state/candidate" / slug / "report.json"
        try:
            asset = entry(slug, json.loads(raw), source, audit[slug],
                          sha256(path.read_bytes()).hexdigest(), periods[slug]["period"], approved)
        except (ValueError, KeyError) as exc:
            print("REFUSED", slug, audit.get(slug, {}).get("status"), exc)
            continue
        registry["players"][slug] = asset
        print(f'    "{slug}": ("{digest(asset)}",\n        "{asset["conversion_review"]["report_sha256"]}"),')
    REGISTRY.write_text(json.dumps(registry, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
