"""Analyse historical FIT response inside original measurement contexts."""
import argparse
import base64
from collections import Counter, defaultdict
from hashlib import file_digest, sha256
import json
from math import isfinite, log
from pathlib import Path

from .measured_profiles import parameters as read_parameters
from .response_model import evaluate_feasibility, fit_response

SCHEMA = "response-history-analysis-v1"
PHASES = ("opening", "middlegame", "endgame")


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def _profile_parameters(profile_index):
    proof = {}
    for h, entry in profile_index.get("profiles", {}).items():
        raw = base64.b64decode(entry["profile_base64"], validate=True)
        if sha256(raw).hexdigest() != h:
            raise ValueError("Recovered profile digest mismatch")
        values = read_parameters(raw)
        if values != entry.get("parameters"):
            raise ValueError("Recovered profile numeric parameters mismatch")
        proof[h] = values
    return proof


def _eligible(row, proof):
    """Recovered bytes can supply missing parameters, never repair bad scores."""
    if row.get("arm") != "fit":
        return "NOT_FIT"
    if row.get("conflicts"):
        return "CONFLICTING_MEASUREMENT"
    if not row.get("reference_verified"):
        return "UNVERIFIED_REFERENCE_SCORE"
    if not (row.get("provenance_complete") and row.get("row_legal")
            and row.get("comparable_score") and row.get("profile_attested")):
        return "INCOMPLETE_MEASUREMENT_PROVENANCE"
    if row.get("profile_sha256") not in proof:
        return "UNPROVEN_PROFILE_BYTES"
    if not row.get("source_file_sha256") or not row.get("stage"):
        return "MISSING_MEASUREMENT_CONTEXT"
    if (type(row.get("delta_cp")) not in (int, float) or not isfinite(row["delta_cp"])
            or not row.get("numeric") or not row.get("stable")
            or row.get("phase") not in PHASES or not row.get("game")):
        return "INCOMPLETE_NUMERIC_RESPONSE"
    if (type(row.get("depth")) is not int or row["depth"] <= 0
            or type(row.get("node_cap")) is not int or row["node_cap"] <= 0):
        return "MISSING_SEARCH_BUDGET"
    return None


def _context(row):
    return {key: row.get(key) for key in
            ("source_file_sha256", "checkpoint_binding", "stage", "source_sha256",
             "engine_sha256", "stockfish_sha256")}


def _analyse_group(rows, proof, context):
    samples = []
    references = defaultdict(set)
    for row in rows:
        position = row.get("position_binding") or row.get("position_id")
        references[position].add(row.get("reference_id"))
        values = {**proof[row["profile_sha256"]], "depth": row["depth"],
                  "log_node_cap": log(row["node_cap"])}
        samples.append({"recipe_id": row["recipe_id"], "parameters": values,
                        "arm": "fit", "game": row["game"], "phase": row["phase"],
                        "position_id": row.get("position_id") or row.get("position_binding"),
                        "delta_cp": row["delta_cp"]})
    full_names = sorted(set().union(*(sample["parameters"] for sample in samples)))
    configurations = {_digest(sample["parameters"]) for sample in samples}
    missing = sorted(name for name in full_names if any(name not in s["parameters"] for s in samples))
    varying = sorted(name for name in full_names if name not in missing and
                     len({s["parameters"][name] for s in samples}) > 1)
    summary = {"id": _digest(context), "context": context,
               "observations": len(samples), "configurations": len(configurations),
               "games": len({s["game"] for s in samples}),
               "phase_game_support": {p: len({s["game"] for s in samples if s["phase"] == p})
                                      for p in PHASES},
               "varying_parameters": varying, "missing_parameters": missing,
               "constant_parameters": {name: samples[0]["parameters"][name] for name in full_names
                                       if name not in missing and name not in varying},
               "reference_conditions_sha256": _digest(sorted(
                   (str(position), sorted(str(value) for value in values))
                   for position, values in references.items())),
               "status": "NEED_MEASUREMENTS", "reasons": [], "qualification": False}
    if any(len(values) != 1 or None in values for values in references.values()):
        summary["reasons"].append("MIXED_REFERENCE_CONDITIONS")
    if missing:
        summary["reasons"].append("INCOMPATIBLE_PROFILE_OPTION_SETS")
    if not varying:
        summary["reasons"].append("NO_PARAMETER_CONTRAST")
    if len(varying) > 4:
        summary["reasons"].append("TOO_MANY_VARYING_PARAMETERS")
    if summary["reasons"]:
        return summary, None, None
    for sample in samples:
        sample["parameters"] = {name: sample["parameters"][name] for name in varying}
    try:
        model = fit_response(samples, varying)
    except ValueError as error:
        summary["reasons"].append("INCONSISTENT_MEASURED_CONFIGURATION")
        summary["detail"] = str(error)
        return summary, None, None
    summary["status"] = model["status"]
    summary["reasons"] = model["reasons"]
    candidates = {json.dumps(s["parameters"], sort_keys=True): s["parameters"] for s in samples}
    decision = evaluate_feasibility(model, list(candidates.values())) if model["status"] == "VALIDATED" else None
    return summary, model, decision


def analyse_inventory(inventory, profile_index):
    """Inspect all players while training only pending, comparable FIT data.

    Every varying physical numeric option is included. The four-factor limit is
    a computation and identification limit for this local model. It is not a
    change to product qualification or proof that an engine is impossible.
    """
    proof = _profile_parameters(profile_index)
    own_rows = defaultdict(list)
    for row in inventory.get("observations", []):
        own_rows[row["slug"]].append(row)
    players = {}
    for slug, evidence in inventory["players"].items():
        source_rows = own_rows[slug]
        entry = {"status": "READ_ONLY_BASELINE" if evidence.get("frozen") else "NEED_MEASUREMENTS",
                 "frozen": bool(evidence.get("frozen")), "qualification": False,
                 "historical_support": evidence.get("arms", {}),
                 "observations": len(source_rows), "training_observations": 0,
                 "excluded_observations": {}, "groups": [], "selected_group": None,
                 "model": None, "decision": None, "reasons": []}
        if evidence.get("frozen"):
            entry["reasons"] = ["FROZEN_RECIPE_UNCHANGED"]
            players[slug] = entry
            continue
        groups, contexts, exclusions = defaultdict(list), {}, Counter()
        for row in source_rows:
            reason = _eligible(row, proof)
            if reason:
                exclusions[reason] += 1
                continue
            context = _context(row)
            key = _digest(context)
            contexts[key] = context
            groups[key].append(row)
        entry["excluded_observations"] = dict(sorted(exclusions.items()))
        analyses = []
        for key in sorted(groups):
            group, model, decision = _analyse_group(groups[key], proof, contexts[key])
            entry["groups"].append(group)
            analyses.append((group, model, decision))
        if analyses:
            best = min(analyses, key=lambda item: (
                item[0]["status"] != "VALIDATED",
                min(item[0]["phase_game_support"].values()) < 12,
                bool(set(item[0]["reasons"]) & {"TOO_MANY_VARYING_PARAMETERS",
                     "INCOMPATIBLE_PROFILE_OPTION_SETS", "MIXED_REFERENCE_CONDITIONS",
                     "NO_PARAMETER_CONTRAST"}),
                "INSUFFICIENT_CONFIGURATIONS" in item[0]["reasons"],
                -item[0]["configurations"], -min(item[0]["phase_game_support"].values()),
                -item[0]["observations"], item[0]["id"]))
            selected, model, decision = best
            entry.update(status=selected["status"], selected_group=selected, model=model,
                         decision=decision, reasons=selected["reasons"],
                         training_observations=selected["observations"])
        else:
            entry["reasons"] = ["NO_COMPARABLE_FIT_GROUP"]
        players[slug] = entry
    return {"schema": SCHEMA, "qualification": False,
            "training_scope": "FIT only within one original measurement context",
            "profile_count": len(proof), "players": players,
            "summary": {"players": len(players),
                        "statuses": dict(Counter(p["status"] for p in players.values())),
                        "recovered_profiles": len(proof)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    inventory = json.loads(args.inventory.read_text())
    if "observations" not in inventory:
        path = Path(inventory["observations_file"])
        expected = inventory.get("observations_sha256")
        if expected is not None:
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError("Historical observations file digest mismatch")
        with path.open(encoding="utf-8") as stream:
            inventory["observations"] = [json.loads(line) for line in stream if line.strip()]
    result = analyse_inventory(inventory, json.loads(args.profiles.read_text()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(args.output.name + ".tmp")
    temporary.write_text(json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n")
    temporary.replace(args.output)
    print(json.dumps(result["summary"], sort_keys=True))


if __name__ == "__main__":
    main()
