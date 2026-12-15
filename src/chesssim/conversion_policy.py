"""Release checks for paired advantage conversion and inferior-position defence."""
from hashlib import sha256
from importlib.resources import files
import json

SCHEMA = "chesscup-conversion-defense-v1"
PANEL_SIZE = 20
BASELINE = json.loads(files("chesssim.data").joinpath("conversion_baseline.json").read_text())
# Explicitly reviewed (asset digest, completed report digest) per identity.
# Recording this pair requires review of the raw games and both competencies.
APPROVALS = {}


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
