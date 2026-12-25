"""Release checks for paired advantage conversion and inferior-position defence."""
from hashlib import sha256
from importlib.resources import files
import json

SCHEMA = "chesscup-conversion-defense-v1"
PANEL_SIZE = 20
BASELINE = json.loads(files("chesssim.data").joinpath("conversion_baseline.json").read_text())
# Explicitly reviewed (asset digest, completed report digest) per identity.
# Recording this pair requires review of the raw games and both competencies.
APPROVALS = {
    "caruana": ("8670571f66f2347344250eb469129b4e26e4d0b28eeacd44883dcd9762f7ec38",
        "3c87424ae01242483f17f4f6f78f7b073e1455cbe90725f41c97e5ea275c75b5"),
    "gelfand": ("d8e1ed3185064073d25927ed171a61acffd7d2d5a1e74384ed97f565d8c1411a",
        "154a352f1ce7582de3a245cb3d11e9f65415b58d8a1d5fc72acab0f0069a2812"),
    "hou-yifan": ("8a416afa0e43b563b0fba9ec210d604d876cebd6c118904464d44be69a5fb400",
        "cd40236f20e25a8e50ffb78e15cb5cdd8ce9411cfb5441d8ccc188c2a27a032a"),
    "karjakin": ("127bfad8bb70ac729987d4be8abff527d4ea9efd102b7ce27f52127a5046ce97",
        "9f7283941d4eacc3a375a6ef13552077eace10ef538a0445d915ba4861e1514b"),
    "leko": ("ef205c2b3ccb60e685eb5f90922f89a45cfbab1f546503b2effd07aa6619533f",
        "e51e65cd7e4ebbe54201b41c065aa3b3aabfd1b99b850f68a4f2e05470dee5d6"),
    "mequinho": ("f620ee220e0e202eae218fdaecb14afa2b33c19438228f43f7a8b9eacdeda6df",
        "51c1d32252a5cdbbf49647f9bc19827a43dfd31d35ec234fefb5da047f735cef"),
    "nepomniachtchi": ("dd8a877e03af9eeec1cf14841ed9da97614e5712ce4b5a4b368eb9d9f3edd901",
        "da3c81081ee2bc69a7bd0d3005e18376cfb3859c090b44acdafeece97e67fcbf"),
    "pillsbury": ("0a93ae753f52a30b0d48cc21f3df2c631c65bc75e452e1ca6d4eab629b72e2b5",
        "479f6d7949812042dbe6676cada530fe4427092648b8f7c4e5a8b550f29e089e"),
    "polugaevsky": ("38c4164cdb7f0c0fb3bbd5f9b03a647b11a29e114394dc9b8c6d86dd4b1cf3f3",
        "d24c9647507be07ad4480f6ce9e22661cbbf0ac17c9ab12e0b3a13ad31dfd7a4"),
    "reshevsky": ("d15b14e36393502290a90dce6591ee1c8c8e4ca50b3aef62b23b3862f75e6d20",
        "f99d197ff54770cd0eff41201708377ad701d54535938dff6347021dd8def78f"),
    "svidler": ("56d58ce49a7a34ba43ba7555270d63787ceef4f5265b9098674e30b8473ad29b",
        "feab33008896b067b1186731518353ca3f765bb4a7f4fb2e42fe44f5716d7820"),
}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def require_review(slug, asset):
    original = BASELINE["assets"].get(slug)
    if original and digest(asset) == original:
        return "EXISTING_ASSET_UNDER_REVIEW"
    evidence = asset.get("conversion_review")
    if not isinstance(evidence, dict) or evidence.get("schema") != SCHEMA:
        raise ValueError("Missing conversion and defense review: " + slug)
    if evidence.get("panel_sha256") != BASELINE["panel_sha256"]:
        raise ValueError("Wrong conversion panel")
    # Keep the two outcomes separate. A high conversion rate cannot offset
    # missing defenses or a measured deficit against the matched control.
    for role in ("conversion", "defense"):
        cell = evidence.get(role, {})
        if (not isinstance(cell, dict) or cell.get("games") != PANEL_SIZE
                or type(cell.get("successes")) is not int or not 0 <= cell["successes"] <= PANEL_SIZE
                or type(cell.get("control_successes")) is not int
                or not 0 <= cell["control_successes"] <= PANEL_SIZE
                or type(cell.get("p_worse")) not in (int, float)
                or not 0.025 < cell["p_worse"] <= 1):
            raise ValueError("Incomplete or deficient " + role + " evidence")
    report = evidence.get("report_sha256")
    if (not isinstance(report, str) or len(report) != 64
            or any(c not in "0123456789abcdef" for c in report)
            or APPROVALS.get(slug) != (digest(asset), report)):
        raise ValueError("Unreviewed conversion or defense evidence: " + slug)
    return "REVIEWED"


def summarize(results):
    """One terminal result for each role on every common board."""
    cells = {}
    for index, role, result in results:
        if (type(index) is not int or not 0 <= index < PANEL_SIZE
                or role not in ("conversion", "defense") or result not in ("win", "draw", "loss")
                or (index, role) in cells):
            raise ValueError("Invalid or duplicate paired result")
        cells[index, role] = result
    summary = {}
    for role in ("conversion", "defense"):
        outcomes = [v for (_, r), v in cells.items() if r == role]
        hits = outcomes.count("win") + (outcomes.count("draw") if role == "defense" else 0)
        summary[role] = {"games": len(outcomes), "wins": outcomes.count("win"),
                         "draws": outcomes.count("draw"), "losses": outcomes.count("loss"),
                         "successes": hits, "rate": hits / len(outcomes) if outcomes else None}
    complete = len(cells) == PANEL_SIZE * 2
    return {**summary, "complete": complete, "activation": False,
            "status": "REQUIRES_HUMAN_REVIEW" if complete else "INSUFFICIENT_PAIRED_GAMES"}
