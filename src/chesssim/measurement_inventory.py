"""Consolidate original calibration evidence without mixing evaluation contexts.

The inventory is observational. It never changes a frozen asset or promotes a
candidate. Missing provenance remains explicit and reserved observations never
become training examples.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from zipfile import BadZipFile, ZipFile

import chess

SCHEMA = "measurement-inventory-v1"
PHASES = ("opening", "middlegame", "endgame")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _parameters(raw):
    values = {}
    for name, value in re.findall(r"(?m)^setoption name (.+?) value (-?\d+)[ \t]*$",
                                  raw.decode("utf-8-sig")):
        if name in values:
            raise ValueError("Duplicate numeric profile option")
        values[name] = int(value)
    return values


def _profiles(doc, proof, issues, source):
    expected = doc.get("profile_sha256")
    encoded = doc.get("profile_base64")
    if encoded is None:
        return
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not _hash(expected) or sha256(raw).hexdigest() != expected:
            raise ValueError("Profile bytes disagree with declared digest")
        parameters = _parameters(raw)
        if expected in proof and proof[expected] != parameters:
            raise ValueError("Profile parameters disagree for one digest")
        proof[expected] = parameters
    except (ValueError, TypeError, UnicodeError) as exc:
        issues.append({"kind": "PROFILE_BYTES_MISMATCH", "source": source,
                       "detail": str(exc)})


def _documents(root):
    """Keep archive member identity and deduplicate payloads by their bytes."""
    docs, issues, archives, payloads = [], [], [], {}
    for path in sorted(Path(root).rglob("*.zip")):
        archive_sha = sha256(path.read_bytes()).hexdigest()
        archive = {"path": str(path.relative_to(root)), "sha256": archive_sha}
        archives.append(archive)
        try:
            with ZipFile(path) as zipped:
                for member in zipped.infolist():
                    name = PurePosixPath(member.filename)
                    if member.is_dir() or name.suffix != ".json":
                        continue
                    if name.is_absolute() or ".." in name.parts:
                        issues.append({"kind": "UNSAFE_ARCHIVE_MEMBER", "archive": archive,
                                       "member": member.filename})
                        continue
                    raw = zipped.read(member)
                    file_sha = sha256(raw).hexdigest()
                    source = {"archive": archive["path"], "archive_sha256": archive_sha,
                              "path": member.filename, "file_sha256": file_sha}
                    try:
                        if file_sha not in payloads:
                            payloads[file_sha] = json.loads(raw)
                        doc = payloads[file_sha]
                    except (ValueError, UnicodeError) as exc:
                        issues.append({"kind": "INVALID_JSON", "source": source,
                                       "detail": str(exc)})
                        continue
                    if isinstance(doc, dict):
                        docs.append((source, doc))
        except (BadZipFile, OSError) as exc:
            issues.append({"kind": "INVALID_ARCHIVE", "archive": archive,
                           "detail": str(exc)})
    return docs, archives, issues, len(payloads)


def _recipe(value):
    if (isinstance(value, (list, tuple)) and len(value) == 3
            and isinstance(value[0], str) and type(value[1]) is int
            and type(value[2]) is int and value[1] > 0 and value[2] > 0):
        return list(value)
    return None


def _profile_hints(report, cases, stage=None):
    """Hash declarations do not prove that their profile bytes are available."""
    result = {}
    for key, value in report.get("profiles", {}).items():
        if _hash(value):
            result[key] = value
    last = report.get("passes", [])
    last = last[-1] if isinstance(last, list) and last else {}
    last = last if isinstance(last, dict) else {}
    last_cases = last.get("fine_cases", last.get("cases", {}))
    for key, value in report.get("profile_inventory", {}).items():
        if key in cases and cases[key] == last_cases.get(key) and _hash(value):
            result[key] = value
    inventory = (stage or {}).get("inventory", {})
    for key, value in inventory.items():
        if isinstance(value, dict) and _hash(value.get("profile_sha256")):
            result[key] = value["profile_sha256"]
    strategy = report.get("strategy", {})
    anchor = strategy.get("anchor") if isinstance(strategy, dict) else None
    if anchor and cases.get("previous-anchor") == anchor.get("recipe"):
        result["previous-anchor"] = anchor.get("profile_sha256")
    selected_recipe, selected_hash = report.get("recipe"), report.get("profile_sha256")
    if _hash(selected_hash) and _recipe(selected_recipe):
        for key, value in cases.items():
            if _recipe(value) and value[0] == selected_recipe[0]:
                result[key] = selected_hash
    return {k: v for k, v in result.items() if _hash(v)}


def _stage_cases(report, stage):
    cases = dict(stage.get("screened", {}))
    cases.update(stage.get("cases", {}))
    cases.update(stage.get("fine_cases", {}))
    for key, value in stage.get("inventory", {}).items():
        if key not in cases and isinstance(value, dict) and _hash(value.get("profile_sha256")):
            cases[key] = ["profile-sha256-" + value["profile_sha256"],
                          value.get("depth"), value.get("nodes")]
    return {k: v for k, v in cases.items() if _recipe(v)}


def _stage_arm(name):
    name = name.lower()
    if "reserved" in name or "test" in name:
        return "test"
    if "tune" in name or "supplement" in name:
        return "tune"
    if "fit" in name or "pilot" in name:
        return "fit"
    return None


def _batches(report, source, siblings):
    """Yield logical measurement arms, which can differ from corpus partitions."""
    emitted = set()

    def batch(rows, cases, arm, name, stage=None, binding=None, src=None):
        if not isinstance(rows, list) or not rows or not arm:
            return None
        cases = {k: v for k, v in cases.items() if _recipe(v)}
        marker = (digest(rows), digest(cases), arm)
        if marker in emitted:
            return None
        emitted.add(marker)
        return {"rows": rows, "cases": cases, "arm": arm, "stage": name,
                "profiles": _profile_hints(report, cases, stage),
                "binding": binding, "source": src or source}

    if report.get("rows"):
        result = batch(report["rows"], report.get("cases", {}), "fit", "fit")
        if result:
            yield result
    if report.get("coarse_rows"):
        result = batch(report["coarse_rows"], report.get("coarse_cases", {}), "fit", "coarse-fit")
        if result:
            yield result
    refinement = report.get("refinement")
    if isinstance(refinement, dict) and refinement.get("rows"):
        result = batch(refinement["rows"], refinement.get("cases", report.get("cases", {})),
                       "fit", "refinement")
        if result:
            yield result
    passes = report.get("passes", [])
    passes = passes if isinstance(passes, list) else []
    for number, stage in enumerate(passes, 1):
        if not isinstance(stage, dict):
            continue
        cases = _stage_cases(report, stage)
        for field, arm in (("fine_rows", "fit"), ("fit_rows", "fit"),
                           ("tune_rows", "tune"), ("supplement_rows", "tune")):
            if stage.get(field):
                result = batch(stage[field], cases, arm, f"pass{number}-{field}", stage)
                if result:
                    yield result
    if report.get("test_rows"):
        cases = {"candidate": report.get("recipe"), "baseline": report.get("baseline_recipe")}
        result = batch(report["test_rows"], cases, "test", "reserved")
        if result:
            yield result
    # Checkpoints preserve stages absent from final reports and interrupted runs.
    for src, checkpoint in siblings:
        if not isinstance(checkpoint.get("rows"), list):
            continue
        name = PurePosixPath(src["path"]).stem
        arm = _stage_arm(name)
        stage_match = re.search(r"(?:pass)?([12])(?:-|$)", name)
        stage = passes[int(stage_match[1]) - 1] if stage_match and len(passes) >= int(stage_match[1]) else None
        if name.startswith("coarse"):
            cases = report.get("coarse_cases", report.get("cases", {}))
        elif name == "reserved":
            cases = {"candidate": report.get("recipe"), "baseline": report.get("baseline_recipe")}
            if not _recipe(cases["baseline"]) and passes:
                cases["baseline"] = _stage_cases(report, passes[-1]).get("baseline")
        elif stage:
            cases = _stage_cases(report, stage)
        else:
            cases = report.get("cases", {})
        result = batch(checkpoint["rows"], cases, arm, name, stage,
                       checkpoint.get("binding"), src)
        if result:
            yield result


@lru_cache(maxsize=50000)
def _legal_moves(fen, prefix):
    board = chess.Board()
    if prefix is not None:
        for move in prefix:
            board.push_uci(move)
        if board.fen() != fen:
            raise ValueError("Position prefix and FEN disagree")
    else:
        board = chess.Board(fen)
    return frozenset(move.uci() for move in board.legal_moves)


def _position(row):
    fen = row.get("fen")
    if not isinstance(fen, str):
        return None, None, False
    try:
        prefix = row.get("prefix")
        legal = _legal_moves(fen, tuple(prefix) if isinstance(prefix, list) else None)
        valid = row.get("move") in legal
        valid = valid and all(move in legal for move in row.get("moves", {}).values())
        identity = digest([fen, prefix, row.get("move")])
        return identity, " ".join(fen.split()[:4]), valid
    except (ValueError, TypeError, KeyError, chess.InvalidMoveError):
        return None, None, False


def _reference_verified(row, label):
    """Recompute the stored metrics from the exact recorded final reference."""
    from .adaptive_quality_parity import _policy_metric
    try:
        history = row["reference"]
        final = history[-1]
        if row.get("stable") is not (not final["inconsistent"]):
            return False
        best = final["evals"][final["ranked"][0]["move"]]
        for role in ("human", label):
            expected = _policy_metric(best, final["evals"][row["moves"][role]])
            if row["scores"][role] != expected:
                return False
        return True
    except (ValueError, TypeError, KeyError, IndexError):
        return False


def _observations(report, batch, proof):
    source = batch["source"]
    slug = report["slug"]
    engine, evaluator, corpus = (report.get(k) for k in
                                 ("engine_sha256", "stockfish_sha256", "source_sha256"))
    for row in batch["rows"]:
        if not isinstance(row, dict):
            continue
        position, fen_key, legal = _position(row)
        reference = row.get("reference")
        reference_id = digest(reference) if reference else None
        complete = all(_hash(h) for h in (engine, evaluator, corpus)) and position is not None
        for label, move in row.get("moves", {}).items():
            if label == "human":
                continue
            recipe = batch["cases"].get(label)
            profile = batch["profiles"].get(label)
            h = row.get("scores", {}).get("human", {})
            m = row.get("scores", {}).get(label, {})
            numeric = (h.get("numeric") is True and m.get("numeric") is True
                       and _number(h.get("cp_loss")) and _number(m.get("cp_loss")))
            stable = row.get("stable") is True
            reference_verified = _reference_verified(row, label)
            verified = profile in proof
            parameters = {**proof[profile], "depth": recipe[1], "node_cap": recipe[2]} if verified and recipe else None
            attested = _hash(profile)
            reusable = bool(complete and attested and recipe and legal)
            comparable = bool(reusable and reference_id and reference_verified and stable and numeric)
            recipe_id = digest([profile, recipe[1:]]) if profile and recipe else None
            comparison = digest([slug, position, corpus, engine, evaluator, reference_id]) if comparable else None
            yield {"slug": slug, "arm": batch["arm"], "partition_arm": row.get("arm"),
                   "stage": batch["stage"], "game": row.get("game"), "phase": row.get("phase"),
                   "position_id": row.get("id"), "position_binding": position, "fen_key": fen_key,
                   "recipe_id": recipe_id, "recipe_label": label, "recipe": recipe,
                   "profile_sha256": profile, "depth": recipe[1] if recipe else None,
                   "node_cap": recipe[2] if recipe else None, "parameters": parameters,
                   "move": move, "human_move": row.get("move"),
                   "telemetry": row.get("telemetry", {}).get(label), "reference_id": reference_id,
                   "delta_cp": h["cp_loss"] - m["cp_loss"] if numeric else None,
                   "numeric": numeric, "stable": stable, "source_sha256": corpus,
                   "engine_sha256": engine, "stockfish_sha256": evaluator,
                   "checkpoint_binding": batch["binding"], "source_file_sha256": source["file_sha256"],
                   "source": source, "provenance_complete": complete,
                   "profile_attested": attested, "profile_bytes_verified": verified,
                   "row_legal": legal, "reusable_move": reusable, "comparable_score": comparable,
                   "reference_verified": reference_verified,
                   "comparison_key": comparison,
                   "model_eligible": bool(comparable and verified and batch["arm"] == "fit"
                                          and row.get("phase") in PHASES and row.get("game")),
                   "conflicts": [], "observed_in": [source]}


def consolidate(artifacts_root, *, roster=None, registry=None):
    """Return auditable historical observations, retaining incomplete evidence."""
    if roster is None:
        from .catalog import load_roster
        roster = [player.slug for player in load_roster()]
    slugs = [player if isinstance(player, str) else player.slug for player in roster]
    if registry is None:
        from .qualified_runtime import assets
        registry = assets()
    root = Path(artifacts_root)
    docs, archives, issues, payload_count = _documents(root)
    proof = {}
    for source, doc in docs:
        _profiles(doc, proof, issues, source)
    for slug, asset in registry.items():
        _profiles({"profile_sha256": asset.get("hashes", {}).get("profile"),
                   "profile_base64": asset.get("profile_base64")}, proof, issues,
                  {"registry": slug})
    observations, reports, exposures = {}, defaultdict(list), {}
    indexed = defaultdict(list)
    for source, doc in docs:
        indexed[source["archive"]].append((source, doc))
    contexts = []
    covered = set()
    for source, report in docs:
        if report.get("slug") in slugs and not (report.get("rows") is not None and not report.get("cases")):
            parent = PurePosixPath(source["path"]).parent
            siblings = [(src, doc) for src, doc in indexed[source["archive"]]
                        if PurePosixPath(src["path"]).parent in (parent, parent / "checkpoints")
                        and src["file_sha256"] != source["file_sha256"]]
            contexts.append((source, report, siblings))
            covered.add((source["archive"], report["slug"]))
    # Interrupted jobs can contain only checkpoints. Keep their exposure even
    # when the absent report prevents proving any engine recipe.
    orphans = defaultdict(list)
    for source, doc in docs:
        parts = PurePosixPath(source["path"]).parts
        if (parts and parts[0] in slugs and isinstance(doc.get("rows"), list)
                and (source["archive"], parts[0]) not in covered):
            orphans[source["archive"], parts[0]].append((source, doc))
    for (_, slug), members in orphans.items():
        contexts.append((members[0][0], {"slug": slug, "schema": "orphan-checkpoints"}, members))
    seen_reports = set()
    for source, report, siblings in contexts:
        slug = report.get("slug")
        if slug not in slugs:
            continue
        if report.get("rows") is not None and not report.get("cases"):
            continue
        marker = (slug, source["file_sha256"])
        if marker in seen_reports:
            continue
        seen_reports.add(marker)
        reports[slug].append({"source": source, "schema": report.get("schema"),
                              "selected": report.get("selected"), "recipe": report.get("recipe"),
                              "profile_sha256": report.get("profile_sha256"),
                              "final": PurePosixPath(source["path"]).name == "report.json"})
        for batch in _batches(report, source, siblings):
            for row in batch["rows"]:
                if not isinstance(row, dict):
                    continue
                position, fen_key, legal = _position(row)
                exposure = {"slug": slug, "arm": batch["arm"], "game": row.get("game"),
                            "phase": row.get("phase"), "position_binding": position,
                            "fen_key": fen_key, "row_legal": legal}
                exposures[digest(exposure)] = exposure
            for obs in _observations(report, batch, proof):
                key = digest([slug, obs["arm"], obs["recipe_id"], obs["recipe_label"] if not obs["recipe_id"] else None,
                              obs["position_binding"], obs["reference_id"], obs["move"], obs["delta_cp"],
                              obs["telemetry"], obs["numeric"], obs["stable"], obs["reference_verified"],
                              obs["source_sha256"], obs["engine_sha256"], obs["stockfish_sha256"]])
                if key in observations:
                    if obs["source"] not in observations[key]["observed_in"]:
                        observations[key]["observed_in"].append(obs["source"])
                else:
                    observations[key] = obs
    rows = list(observations.values())
    _conflicts(rows, issues, exposures.values())
    players = {}
    for slug in slugs:
        own = [row for row in rows if row["slug"] == slug]
        asset = registry.get(slug)
        own_exposures = [item for item in exposures.values() if item["slug"] == slug]
        used_games = {arm: sorted({e["game"] for e in own_exposures if e["arm"] == arm and e["game"]})
                      for arm in ("fit", "tune", "test")}
        used_fens = {arm: sorted({e["fen_key"] for e in own_exposures if e["arm"] == arm and e["fen_key"]})
                     for arm in ("fit", "tune", "test")}
        registry_sources = []
        if asset:
            for src, _ in docs:
                artifact_match = PurePosixPath(src["archive"]).stem == str(asset.get("qualification_artifact_id"))
                hash_match = src["file_sha256"] == asset.get("qualification_report_sha256")
                if artifact_match or hash_match:
                    registry_sources.append({**src, "qualification_report_hash_match": hash_match})
        by_arm = {}
        for arm in sorted({row["arm"] for row in own}):
            arm_rows = [row for row in own if row["arm"] == arm]
            by_arm[arm] = {"observations": len(arm_rows),
                           "positions": len({r["position_binding"] for r in arm_rows}),
                           "games": len({r["game"] for r in arm_rows if r["game"]}),
                           "numeric": sum(r["numeric"] and r["stable"] for r in arm_rows),
                           "phase_positions": {p: len({r["position_binding"] for r in arm_rows
                                                       if r["phase"] == p}) for p in PHASES}}
        eligible = sum(row["model_eligible"] for row in own)
        players[slug] = {"frozen": asset is not None, "readonly": asset is not None,
                         "registry_provenance": {k: asset.get(k) for k in
                                                 ("qualification_run_id", "qualification_artifact_id",
                                                  "qualification_report_sha256")} if asset else None,
                         "registry_artifact_sources": registry_sources,
                         "used_games": used_games, "used_fens": used_fens,
                         "reports": reports[slug], "arms": by_arm,
                         "observations": len(own), "model_eligible": eligible,
                         "verified_profiles": sorted({r["profile_sha256"] for r in own
                                                      if r["profile_bytes_verified"]}),
                         "status": "FROZEN_REFERENCE" if asset else
                                   "FIT_EVIDENCE_AVAILABLE" if eligible else "NEEDS_MEASUREMENT_PROVENANCE"}
    return {"schema": SCHEMA, "scope": "historical evidence only; frozen assets unchanged",
            "archives": archives, "unique_payloads": payload_count,
            "profile_parameters": proof, "players": players, "observations": rows, "issues": issues,
            "summary": {"players": len(players), "frozen": sum(p["frozen"] for p in players.values()),
                        "observations": len(rows), "model_eligible": sum(r["model_eligible"] for r in rows),
                        "reusable_moves": sum(r["reusable_move"] for r in rows),
                        "comparable_scores": sum(r["comparable_score"] for r in rows),
                        "issues": dict(Counter(issue["kind"] for issue in issues))}}


def _conflicts(rows, issues, exposures=()):
    moves, comparisons = defaultdict(list), defaultdict(list)
    games, positions = defaultdict(set), defaultdict(set)
    for exposure in exposures:
        if exposure["game"]:
            games[exposure["slug"], exposure["game"]].add(exposure["arm"])
        if exposure["fen_key"]:
            positions[exposure["slug"], exposure["fen_key"]].add(exposure["arm"])
    for row in rows:
        slug, arm = row["slug"], row["arm"]
        if row["game"]:
            games[slug, row["game"]].add(arm)
        if row["fen_key"]:
            positions[slug, row["fen_key"]].add(arm)
        if row["reusable_move"]:
            key = (slug, row["source_sha256"], row["engine_sha256"], row["profile_sha256"],
                   row["depth"], row["node_cap"], row["position_binding"])
            moves[key].append(row)
        if row["comparable_score"]:
            comparisons[row["comparison_key"], row["recipe_id"]].append(row)
    for key, values in moves.items():
        if len({digest([r["move"], r["telemetry"]]) for r in values}) > 1:
            issues.append({"kind": "CONFLICTING_ENGINE_MEASUREMENT", "identity": digest(key),
                           "observations": len(values)})
            for row in values:
                row["conflicts"].append("CONFLICTING_ENGINE_MEASUREMENT")
    for key, values in comparisons.items():
        if len({r["delta_cp"] for r in values}) > 1:
            issues.append({"kind": "CONFLICTING_REFERENCE_SCORE", "identity": digest(key),
                           "observations": len(values)})
            for row in values:
                row["conflicts"].append("CONFLICTING_REFERENCE_SCORE")
    for row in rows:
        game_arms = games[row["slug"], row["game"]]
        fen_arms = positions[row["slug"], row["fen_key"]]
        if row["arm"] == "fit" and (game_arms - {"fit"} or fen_arms - {"fit"}):
            row["conflicts"].append("DEVELOPMENT_OR_RESERVED_OVERLAP")
        if row["conflicts"]:
            row["model_eligible"] = False
        if "CONFLICTING_ENGINE_MEASUREMENT" in row["conflicts"]:
            row["reusable_move"] = False
            row["comparable_score"] = False
        if "CONFLICTING_REFERENCE_SCORE" in row["conflicts"]:
            row["comparable_score"] = False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--observations-output", type=Path)
    args = parser.parse_args()
    doc = consolidate(args.artifacts_root)
    if args.observations_output:
        args.observations_output.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=args.observations_output.name + ".",
                                         suffix=".tmp", dir=args.observations_output.parent)
        checksum = sha256()
        try:
            with os.fdopen(fd, "wb") as stream:
                for row in doc["observations"]:
                    raw = (json.dumps(row, sort_keys=True, allow_nan=False) + "\n").encode()
                    stream.write(raw)
                    checksum.update(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, args.observations_output)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        doc["observations_file"] = str(args.observations_output)
        doc["observations_sha256"] = checksum.hexdigest()
        doc.pop("observations")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=args.output.name + ".", suffix=".tmp", dir=args.output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(doc, indent=2, sort_keys=True, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, args.output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print(json.dumps(doc["summary"], sort_keys=True))


if __name__ == "__main__":
    main()
