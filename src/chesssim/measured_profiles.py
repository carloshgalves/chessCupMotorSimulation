"""Recover historical personality bytes by replaying hash-bound operations."""
import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZipFile

from .cp_v5 import changed

SCHEMA = "measured-profile-recovery-v1"


def parameters(raw):
    """Read exact integer UCI settings without treating book names as factors."""
    result = {}
    for match in re.finditer(r"(?m)^setoption name (.+?) value (-?\d+)[ \t]*$",
                             raw.decode("utf-8-sig")):
        name, value = match.groups()
        if name in result:
            raise ValueError("Missing or ambiguous numeric parameter: " + name)
        result[name] = int(value)
    return result


def _selected(report):
    if not report.get("profile_base64"):
        return None
    raw = base64.b64decode(report["profile_base64"], validate=True)
    if sha256(raw).hexdigest() != report.get("profile_sha256"):
        raise ValueError("Selected profile digest mismatch")
    return raw


def _operation(raw, label, stage, spec):
    """Replay recorded historical labels, preserving the original rounding."""
    if not isinstance(label, str):
        return None
    a, b = spec["axes"]
    step = (.08 if stage == 1 else .035) * (.5 if spec["family"] == "limited" else 1)
    if label.startswith(("reduce:", "raise:", "depth:")):
        return raw
    kind, separator, value = label.partition(":")
    if not separator or value not in ("-1", "1"):
        return None
    sign = int(value)
    if kind == "primary":
        changes = dict.fromkeys(a, sign * step)
    elif kind == "secondary":
        changes = dict.fromkeys(b, sign * step)
    elif kind == "opposed":
        changes = dict.fromkeys(a, sign * step) | dict.fromkeys(b, -sign * step)
    elif kind == "joint":
        changes = dict.fromkeys(a + b, sign * step * .65)
    elif kind == "primary-small":
        changes = dict.fromkeys(a, sign * step * .5)
    elif kind == "ceiling-interaction":
        changes = dict.fromkeys(a, sign * step * .75)
    else:
        return None
    return changed(raw, changes)


def recover_profiles(report, prior=None, baseline_bytes=None, *, diagnostics=None):
    """Return proven profiles by SHA, leaving unavailable variants unproven.

    ``prior`` may be the preceding report or a record from ``index_reports``.
    A record additionally proves the exact report-file SHA named by the anchor.
    Missing evidence is diagnostic. A contradiction in provided evidence raises.
    """
    diagnostics = diagnostics if diagnostics is not None else []
    result, raw_by_hash, names = {}, {}, {}

    def remember(raw, *, name=None, evidence=None):
        h = sha256(raw).hexdigest()
        values = parameters(raw)
        raw_by_hash[h] = raw
        entry = result.setdefault(h, {"profile_base64": base64.b64encode(raw).decode(),
                                      "parameters": values, "recipe_names": [], "evidence": []})
        if name is not None:
            if name in names and names[name] != h:
                raise ValueError("Conflicting physical profile name: " + name)
            names[name] = h
            if name not in entry["recipe_names"]:
                entry["recipe_names"].append(name)
                entry["recipe_names"].sort()
        if evidence and evidence not in entry["evidence"]:
            entry["evidence"].append(evidence)
        return h

    selected = _selected(report)
    recipe = report.get("recipe")
    if selected is not None:
        remember(selected, name=recipe[0] if recipe else None, evidence={"kind": "selected_bytes"})
    spec = report.get("strategy")
    if not isinstance(spec, dict) or not spec.get("axes"):
        return result
    anchor = spec.get("anchor")
    prior_record = prior if isinstance(prior, dict) and "report" in prior else None
    previous = prior_record["report"] if prior_record else prior
    if previous is not None:
        for field in ("engine_sha256", "source_sha256", "stockfish_sha256"):
            if report.get(field) is not None and previous.get(field) != report[field]:
                raise ValueError("Previous " + field + " mismatch")
        if anchor:
            if previous.get("profile_sha256") != anchor["profile_sha256"]:
                raise ValueError("Previous anchor profile mismatch")
            if previous.get("recipe") != anchor.get("recipe"):
                raise ValueError("Previous anchor recipe mismatch")
            if (prior_record and anchor.get("report_sha256")
                    and prior_record["file_sha256"] != anchor["report_sha256"]):
                raise ValueError("Previous anchor report digest mismatch")
        raw = _selected(previous)
        if raw is not None:
            remember(raw, name="retry-anchor", evidence={"kind": "previous_selected_bytes",
                                                         "report_sha256": prior_record["file_sha256"] if prior_record else None})
    stages = report.get("passes", [])
    if baseline_bytes is not None and stages:
        baseline_recipe = stages[0].get("cases", {}).get("baseline")
        if baseline_recipe:
            remember(baseline_bytes, name=baseline_recipe[0], evidence={"kind": "supplied_baseline_bytes"})
    if anchor:
        current = anchor["profile_sha256"]
        if current in raw_by_hash:
            names["retry-anchor"] = current
    else:
        baseline_recipe = stages[0].get("cases", {}).get("baseline") if stages else None
        current = names.get(baseline_recipe[0]) if baseline_recipe else None

    completed = 0
    for stage, measurement in enumerate(stages, 1):
        if current not in raw_by_hash:
            diagnostics.append({"reason": "MISSING_ANCHOR_BYTES", "stage": stage,
                                "profile_sha256": current})
            break
        raw = raw_by_hash[current]
        for key, meta in measurement.get("inventory", {}).items():
            candidate = _operation(raw, meta.get("hypothesis"), stage, spec)
            if candidate is None:
                diagnostics.append({"reason": "UNKNOWN_HYPOTHESIS", "stage": stage,
                                    "key": key, "hypothesis": meta.get("hypothesis")})
                continue
            h = sha256(candidate).hexdigest()
            if h != meta.get("profile_sha256"):
                raise ValueError("Replayed inventory digest mismatch: " + key)
            case = measurement.get("cases", {}).get(key)
            if case and list(case[1:]) != [meta["depth"], meta["nodes"]]:
                raise ValueError("Inventory recipe budget mismatch: " + key)
            # Profiles omitted from the TUNE shortlist still have attested bytes.
            name = case[0] if case else ("v5-profile-" + h[:20] if h != current else None)
            remember(candidate, name=name, evidence={"kind": "replayed_operation", "stage": stage,
                                                     "key": key, "hypothesis": meta["hypothesis"],
                                                     "anchor_sha256": current})
        chosen = measurement.get("cases", {}).get(measurement.get("selected"))
        if chosen:
            current = names.get(chosen[0])
        else:
            diagnostics.append({"reason": "MISSING_SELECTED_RECIPE", "stage": stage})
            break
        completed = stage
    if completed == len(stages) and stages and recipe and current and selected is not None:
        if current != report["profile_sha256"]:
            raise ValueError("Final selected profile differs from replay")
    return result


def index_reports(artifacts_root):
    """Index report payloads by original byte hash, retaining archive provenance."""
    records = {}
    for archive in sorted(Path(artifacts_root).rglob("*.zip")):
        archive_hash = sha256(archive.read_bytes()).hexdigest()
        with ZipFile(archive) as source:
            for name in sorted(source.namelist()):
                filename = Path(name).name
                if not (filename == "report.json" or (filename.startswith("selection") and filename.endswith(".json"))):
                    continue
                raw = source.read(name)
                try:
                    report = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(report, dict) or not report.get("slug"):
                    continue
                h = sha256(raw).hexdigest()
                records.setdefault(h, {"report": report, "file_sha256": h,
                                       "archive": str(archive), "archive_sha256": archive_hash,
                                       "path": name})
    return records


def consolidate_profiles(artifacts_root):
    records = index_reports(artifacts_root)
    profiles, summaries, errors, players = {}, [], [], {}
    for h, record in sorted(records.items()):
        report = record["report"]
        spec = report.get("strategy")
        anchor = spec.get("anchor") if isinstance(spec, dict) else None
        prior = records.get(anchor.get("report_sha256")) if anchor else None
        diagnostics = []
        try:
            recovered = recover_profiles(report, prior, diagnostics=diagnostics)
        except (ValueError, KeyError, TypeError) as error:
            errors.append({"report_sha256": h, "slug": report["slug"], "error": str(error)})
            continue
        for ph, profile in recovered.items():
            target = profiles.setdefault(ph, profile)
            target["recipe_names"] = sorted(set(target["recipe_names"]) | set(profile["recipe_names"]))
            for evidence in list(profile["evidence"]):
                item = {**evidence, "report_sha256": h}
                if item not in target["evidence"]:
                    target["evidence"].append(item)
        players.setdefault(report["slug"], set()).update(recovered)
        summaries.append({"report_sha256": h, "slug": report["slug"],
                          "archive_sha256": record["archive_sha256"], "path": record["path"],
                          "recovered": sorted(recovered), "diagnostics": diagnostics})
    return {"schema": SCHEMA, "profiles": profiles, "reports": summaries, "errors": errors,
            "players": {slug: sorted(hashes) for slug, hashes in sorted(players.items())}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = consolidate_profiles(args.artifacts_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(args.output.name + ".tmp")
    temporary.write_text(json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n")
    temporary.replace(args.output)
    print(json.dumps({"schema": SCHEMA, "profiles": len(result["profiles"]),
                      "players": len(result["players"]), "errors": len(result["errors"])}))


if __name__ == "__main__":
    main()
