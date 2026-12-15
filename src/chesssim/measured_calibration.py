"""Measured response experiments with immutable inputs and independent games."""
import argparse
import base64
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
from math import exp, log
import json
import os
from pathlib import Path
import tempfile
import threading

import chess

from . import bilateral_cp as cp
from . import cp_global_policy as policy
from . import cp_product_policy as product
from .conversion_policy import SCHEMA as REVIEW_SCHEMA
from . import cp_measure_reuse as reuse
from . import roster_strategy
from .cp_checkpoints import Checkpoints, Paused
from .measured_profiles import index_reports, parameters
from .qualified_runtime import assets
from .response_model import deterministic_design, evaluate_feasibility, fit_response

SCHEMA = "measured-response-experiment-v1"


class DurableMeasurements(Checkpoints):
    """Append each completed position with a bound hash chain and fsync."""
    def measure(self, stage, ref, engines, cases, panel, profiles, measure=None, verify=None):
        measure, verify = measure or cp.measure, verify or cp.verify_rows
        binding = cp.digest([self.identity, stage, cases, panel, profiles])
        journal = self.directory / (stage + ".jsonl")
        rows, previous = [], binding
        if journal.exists():
            with journal.open("rb+") as stream:
                header = stream.readline()
                if json.loads(header) != {"binding": binding}:
                    raise ValueError("Measurement journal identity mismatch")
                while True:
                    offset = stream.tell()
                    line = stream.readline()
                    if not line:
                        break
                    if not line.endswith(b"\n"):
                        stream.seek(offset)
                        stream.truncate()
                        stream.flush()
                        os.fsync(stream.fileno())
                        break
                    record = json.loads(line)
                    current = cp.digest([previous, record["row"]])
                    if record["previous"] != previous or record["hash"] != current:
                        raise ValueError("Measurement journal hash mismatch")
                    rows.append(record["row"])
                    previous = current
            if len(rows) > len(panel):
                raise ValueError("Measurement journal exceeds panel")
            verify(rows, panel[:len(rows)], cases)
        else:
            with journal.open("x", encoding="utf-8") as stream:
                stream.write(json.dumps({"binding": binding}) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        with journal.open("a", encoding="utf-8") as stream:
            for position in panel[len(rows):]:
                if self.stopped():
                    raise Paused(stage)
                measured = measure(ref, engines, cases, [position])
                verify(measured, [position], cases)
                row = measured[0]
                current = cp.digest([previous, row])
                stream.write(json.dumps({"previous": previous, "hash": current, "row": row},
                                        sort_keys=True, allow_nan=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                rows.append(row)
                previous = current
                print("RESPONSE_POSITION", stage, len(rows), len(panel), flush=True)
        self.write(self.directory / (stage + ".json"), {"binding": binding, "rows": rows})
        return rows


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and cp.load(path) == json.loads(json.dumps(value)):
        return
    cp.save(path, value)


def physical_point(point):
    """Return the actual installed coordinates after UCI integer rounding."""
    cap = min(cp.CAP, max(10000, round(exp(point["log_node_cap"]))))
    return {k: (log(cap) if k == "log_node_cap" else round(v)) for k, v in point.items()}


def report_cases(report):
    result = dict(report.get("coarse_cases", {}))
    for stage in report.get("passes", []):
        if isinstance(stage, dict):
            result.update(stage.get("cases", {}))
            result.update(stage.get("fine_cases", {}))
    return list(result.values())


def measured_bracket(values, anchor, fallback):
    """Use neighboring observed settings, with an explicit recorded fallback."""
    values = sorted(set(values) | {anchor})
    if len(values) < 2:
        values = sorted(set(fallback) | {anchor})
    lower = [v for v in values if v < anchor]
    upper = [v for v in values if v > anchor]
    return [max(lower) if lower else anchor, min(upper) if upper else anchor]


def make_plan(artifacts_root, profile_index, rodent):
    """Derive experiment bounds from verified historical bytes and budgets."""
    reports = index_reports(artifacts_root)
    audit = cp.load(Path(__file__).resolve().parents[2] / "docs/evidence/eligibility-audit-2026-12-13.json")
    strategy = roster_strategy.manifest()["players"]
    registry = assets()
    inventory = cp.baseline_inventory()
    all_budgets = [r for record in reports.values() for r in report_cases(record["report"])]
    players = {}
    for slug, spec in sorted(strategy.items()):
        candidates = [r for r in reports.values() if r["report"].get("slug") == slug
                      and r["report"].get("profile_base64")]
        candidates.sort(key=lambda r: (bool(r["report"].get("strategy")),
                                      len(r["report"].get("passes", [])),
                                      r["path"].endswith("report.json"), r["file_sha256"]), reverse=True)
        source = reports.get(audit["players"][slug]["source"]["file_sha256"])
        if source and not source["report"].get("profile_base64"):
            proof = source["report"].get("provenance", {}).get(slug, {})
            source = reports.get(proof.get("v5_report_sha256"))
        source = source or (candidates[0] if candidates else None)
        if source:
            doc = source["report"]
            raw = base64.b64decode(doc["profile_base64"], validate=True)
            assert sha256(raw).hexdigest() == doc["profile_sha256"]
            depth, cap = doc["recipe"][1:]
        else:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "rodent"
                ps, recipe = cp.prepare(Path(rodent), dest, slug, inventory[slug])
                raw = cp.profile_bytes(dest, ps[recipe[0]])
                depth, cap = recipe[1:]
        base = parameters(raw)
        local_profiles = [profile_index["profiles"][h]["parameters"]
                          for h in profile_index.get("players", {}).get(slug, [])]
        all_profiles = [p["parameters"] for p in profile_index["profiles"].values()]
        # Each physical weight is varied separately. Historical group labels
        # are hypotheses for selecting controls, never assumed effect signs.
        axes = [group[0] for group in spec["axes"]]
        varied = [key for key in axes if key in base]
        own_budgets = [r for record in reports.values() if record["report"].get("slug") == slug
                       for r in report_cases(record["report"])]
        depth_bounds = measured_bracket([r[1] for r in own_budgets], depth,
                                       [r[1] for r in all_budgets])
        cap_bounds = measured_bracket([r[2] for r in own_budgets], cap,
                                     [r[2] for r in all_budgets])
        bounds = {"depth": depth_bounds, "log_node_cap": list(map(log, cap_bounds))}
        bounds_source = {"depth": "nearest recorded search settings",
                         "log_node_cap": "nearest recorded search settings"}
        for key in varied:
            observed = [p[key] for p in local_profiles if key in p] + [base[key]]
            origin = "player verified profiles"
            if min(observed) == max(observed):
                observed = [p[key] for p in all_profiles if key in p] + observed
                origin = "verified roster profile range"
            if min(observed) != max(observed):
                bounds[key] = measured_bracket(observed, base[key], observed)
                bounds_source[key] = origin
        point = {"depth": depth, "log_node_cap": log(cap)}
        point.update({key: base[key] for key in bounds if key in base})
        steps = {key: 1 for key in point if key != "log_node_cap"}
        design = deterministic_design([point], bounds, limit=12, steps=steps)
        points = []
        for proposed in design:
            actual = physical_point(proposed)
            if actual != point and actual not in points:
                points.append(actual)
        players[slug] = {"slug": slug, "anchor": point,
                         "profile_base64": base64.b64encode(raw).decode(),
                         "profile_sha256": sha256(raw).hexdigest(), "bounds": bounds,
                         "bounds_source": bounds_source, "steps": steps, "design": points,
                         "anchor_report_sha256": source["file_sha256"] if source else None,
                         "source_sha256": source["report"].get("source_sha256") if source else None,
                         "period": spec["period"], "focus_phase": spec["phase"],
                         "provisional": spec["family"] == "limited"}
    return {"schema": SCHEMA, "frozen_registry_sha256": cp.digest(registry),
            "read_only_frozen": sorted(registry), "players": players,
            "selection_inputs": ["FIT"], "confirmation": "new independent reserved games",
            "automatic_activation": False}


def used_evidence(inventory, slug):
    used = defaultdict(lambda: {"games": set(), "positions": set()})
    player = inventory.get("players", {}).get(slug, {})
    if "used_games" in player:
        for arm in ("fit", "tune", "test"):
            used[arm]["games"].update(player["used_games"].get(arm, []))
            used[arm]["positions"].update(player["used_fens"].get(arm, []))
        return used
    if "observations" in inventory:
        rows = iter(inventory["observations"])
    else:
        rows = (json.loads(line) for line in Path(inventory["observations_file"]).read_text().splitlines())
    for row in rows:
        if row["slug"] != slug:
            continue
        arm = row.get("arm", "").lower()
        arm = "test" if arm in ("test", "excluded_test", "reserved") else arm
        if arm not in ("fit", "tune", "test"):
            continue
        if row.get("game"):
            used[arm]["games"].add(row["game"])
        if row.get("fen"):
            used[arm]["positions"].add(" ".join(row["fen"].split()[:4]))
    return used


def prediction_candidates(points):
    """Search the fitted response along measured segments at installed resolution."""
    values = list(points.values())
    proposed = {tuple(sorted(p.items())): p for p in values}
    for i, left in enumerate(values):
        for right in values[i+1:]:
            for numerator in range(1, 16):
                fraction = numerator / 16
                point = physical_point({k: left[k] + fraction * (right[k] - left[k]) for k in left})
                proposed[tuple(sorted(point.items()))] = point
    return list(proposed.values())


def historical_panels(slug, data, used):
    """Census every valid game, preserving all previously observed arm roles."""
    pgn, metadata, _, _, surname = data
    start, end = cp.PERIOD[slug]
    eligible = [r for r in metadata if str(r["date"]).isdigit()
                and start <= int(r["date"]) <= end]
    result = defaultdict(list)
    seen_positions = set()
    previously_seen = set().union(*(v["games"] for v in used.values())) if used else set()
    for game, meta in cp._iter_verified_games(pgn, eligible, surname):
        if slug == "philidor":
            from .supplemental_corpus_search import context_excluded
            if context_excluded(game):
                continue
        gid = meta["mainline_sha256"]
        if gid in used["fit"]["games"] & used["tune"]["games"]:
            continue
        arm = cp.partition(slug, gid)
        if gid in used["test"]["games"]:
            continue
        if gid in used["tune"]["games"]:
            arm = "tune"
        elif gid in used["fit"]["games"]:
            arm = "fit"
        if arm == "excluded_test":
            if gid in previously_seen:
                continue
            arm = "test"
        if arm not in ("fit", "tune", "test"):
            continue
        board = game.board()
        if board.fen() != chess.STARTING_FEN or game.headers.get("Result") not in ("1-0", "0-1", "1/2-1/2"):
            continue
        prefix, chosen = [], {}
        for move in game.mainline_moves():
            if board.turn == (meta["color"] == "white") and board.ply() >= 16 and board.legal_moves.count() > 1:
                phase = cp.phase(board)
                key = cp.digest([SCHEMA, gid, phase, board.ply()])
                if phase not in chosen or key < chosen[phase]["id"]:
                    chosen[phase] = {"id": key, "game": gid, "phase": phase,
                                     "arm": arm, "prefix": list(prefix), "fen": board.fen(),
                                     "move": move.uci(), "year": meta["date"]}
            board.push(move)
            prefix.append(move.uci())
        for row in chosen.values():
            fen = " ".join(row["fen"].split()[:4])
            if fen in seen_positions:
                continue
            if any(fen in v["positions"] for a, v in used.items() if arm == "test" or a != arm):
                continue
            seen_positions.add(fen)
            result[arm].append(row)
    return {arm: sorted(result[arm], key=lambda r: r["id"]) for arm in ("fit", "tune", "test")}


def balanced_sample(rows, per_phase):
    cells = defaultdict(list)
    for row in rows:
        board = cp.board_for(row)
        move = chess.Move.from_uci(row["move"])
        cell = (row["phase"], board.turn, board.is_capture(move) or board.gives_check(move),
                int(row.get("year", 0)) // 5)
        cells[cell].append(row)
    result = []
    for phase in cp.PHASES:
        groups = [sorted(v, key=lambda r: r["id"]) for k, v in sorted(cells.items()) if k[0] == phase]
        ordered = [row for i in range(max(map(len, groups), default=0))
                   for group in groups for row in group[i:i+1]]
        result.extend(ordered[:per_phase])
    return result


def training_samples(rows, cases, points):
    samples = []
    for row in rows:
        if row["arm"] != "fit":
            raise ValueError("Only FIT may enter response training")
        h = row["scores"]["human"]
        for key in cases:
            m = row["scores"][key]
            if row["stable"] and h["numeric"] and m["numeric"]:
                samples.append({"recipe_id": key, "parameters": points[key],
                                "game": row["game"], "position_id": row["id"],
                                "phase": row["phase"], "arm": "fit",
                                "reference_id": cp.digest(row["reference"]),
                                "delta_cp": h["cp_loss"] - m["cp_loss"]})
    return samples


def install_points(dest, players, parent, raw, points):
    cases, profiles = {}, {}
    ini = dest / "personalities/basic.ini"
    additions = {}
    for key, point in points.items():
        settings = {k: round(v) for k, v in point.items() if k not in ("depth", "log_node_cap")}
        content = cp.render(raw.decode("utf-8-sig"), settings).encode()
        h = sha256(content).hexdigest()
        name = "Rsp" + h[:20]
        path = dest / "personalities" / (name.lower() + ".txt")
        if path.exists() and path.read_bytes() != content:
            raise ValueError("Profile filename collision")
        path.write_bytes(content)
        additions[name] = path.name
        players[name] = replace(parent, rodent_alias=name, rodent_file=path.name)
        cases[key] = (name, round(point["depth"]), round(exp(point["log_node_cap"])))
        profiles[key] = h
    registered = cp.registered_aliases(ini)
    additions = {k: v for k, v in additions.items() if k not in registered}
    ini.write_text(cp.add_to_first_set(ini.read_text(), additions))
    return cases, profiles


@contextmanager
def exclusive(directory):
    import fcntl
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def experiment_identity(args, slug):
    plan = cp.load(args.plan)
    if slug in assets() or plan["frozen_registry_sha256"] != cp.digest(assets()):
        raise ValueError("Frozen roster changed or selected player is frozen")
    paths = {"rodent": args.rodent / "rodent-iv-plain.exe",
             "simple": args.rodent / "personalities/simple.txt", "stockfish": args.stockfish}
    binaries = {name: cp.file_hash(path) for name, path in paths.items()}
    expected = {**cp.RODENT_HASHES, "stockfish": cp.STOCKFISH_SHA}
    if any(value != expected[key] for key, value in binaries.items()):
        raise ValueError("Engine or Simple profile changed")
    implementation = {path.name: sha256(path.read_bytes()).hexdigest()
                      for path in Path(__file__).parent.glob("*.py")}
    return [SCHEMA, slug, cp.digest(plan), implementation,
            sha256(args.inventory.read_bytes()).hexdigest(), binaries]


def checked_report(path, identity):
    doc = cp.load(path)
    if doc.get("identity") != identity or doc.get("slug") != identity[1]:
        raise ValueError(f"Stale experiment evidence at {path}")
    return doc


def run_experiment(args):
    with exclusive(args.state):
        return _run_locked(args)


def _run_locked(args):
    slug, state = args.player, args.state
    identity = experiment_identity(args, slug)
    spec = cp.load(args.plan)["players"][slug]
    for path in [state / "report.json"] + ([state / "preflight.json"] if args.preflight else []):
        if path.exists():
            return checked_report(path, identity)
    prior = cp.baseline_inventory()[slug]
    chk = DurableMeasurements(state, args.stop_file, identity)
    chk.install_signals()
    timer = threading.Timer(args.segment_minutes * 60, chk.request_stop)
    timer.daemon = True
    timer.start()
    try:
        inventory = cp.load(args.inventory)
        data, _ = cp.historical(slug, prior)
        corpus_hash = sha256(data[0]).hexdigest()
        if spec["source_sha256"] and corpus_hash != spec["source_sha256"]:
            raise ValueError("Historical corpus changed")
        panels_path = state / "panels.json"
        if panels_path.exists():
            doc = cp.load(panels_path)
            if doc["identity"] != identity or doc["corpus_sha256"] != corpus_hash:
                raise ValueError("Panel binding mismatch")
            panels = doc["panels"]
        else:
            panels = historical_panels(slug, data, used_evidence(inventory, slug))
            save(panels_path, {"identity": identity, "corpus_sha256": corpus_hash,
                               "panels": panels})
        support = {a: {p: sum(r["phase"] == p for r in rows) for p in cp.PHASES}
                   for a, rows in panels.items()}
        report = {"schema": SCHEMA, "slug": slug, "activation": False,
                  "required_practical_review": REVIEW_SCHEMA,
                  "identity": identity, "source_sha256": corpus_hash, "support": support,
                  "engine_sha256": cp.RODENT_HASHES["rodent"], "stockfish_sha256": cp.STOCKFISH_SHA,
                  "passes": [], "provisional": spec["provisional"],
                  "reserved_scope": "NEW_GAME_AND_POSITION_EXCLUSIONS"}
        if min(support["fit"].values()) < 12 or len({r["game"] for r in panels["fit"]}) < 20:
            report["status"] = "INSUFFICIENT_FIT_CORPUS"
            save(state / "report.json", report)
            return report
        raw = base64.b64decode(spec["profile_base64"], validate=True)
        if sha256(raw).hexdigest() != spec["profile_sha256"]:
            raise ValueError("Anchor profile changed")
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            dest = Path(tmp) / "rodent"
            players, baseline = cp.prepare(args.rodent, dest, slug, prior)
            parent = players[baseline[0]]
            ref = cp.reference_engine(stack, args.stockfish)
            cache, engines, points = reuse.MoveCache(), {}, {"anchor": spec["anchor"]}
            for stage in (1, 2):
                proposed = spec["design"] if stage == 1 else deterministic_design(
                    list(points.values()), spec["bounds"], limit=12, steps=spec["steps"])
                for i, point in enumerate(proposed):
                    point = physical_point(point)
                    if point not in points.values():
                        points[f"design{stage}-{i:02}"] = point
                cases, hashes = install_points(dest, players, parent, raw, points)
                report["profile_inventory"] = dict(hashes)
                report["profile_base64_inventory"] = {
                    h: base64.b64encode(cp.profile_bytes(dest, players[cases[key][0]])).decode()
                    for key, h in hashes.items()}
                for name in sorted({r[0] for r in cases.values()} - engines.keys()):
                    engines[name] = stack.enter_context(cp._open_engine(
                        dest, dest / "rodent-iv-plain.exe", players[name], book=False))
                if args.preflight:
                    probe = [next(r for r in balanced_sample(panels["fit"], 1)
                                  if r["phase"] == spec["focus_phase"])]
                    rows = cp.measure(ref, engines, cases, probe)
                    cp.verify_rows(rows, probe, cases)
                    report.update(status="PREFLIGHT_PASSED", installed_profiles=len(cases))
                    save(state / "preflight.json", report)
                    print("RESPONSE_PREFLIGHT_PASSED", slug, len(cases), flush=True)
                    return report
                panel = balanced_sample(panels["fit"], 30 if stage == 1 else 60)
                def measure(reference, active, recipes, positions):
                    return cache.measure(reference, active, recipes, positions, hashes)
                print("RESPONSE_FIT", slug, stage, len(cases), len(panel), flush=True)
                rows = chk.measure(f"fit{stage}", ref, engines, cases, panel, hashes, measure=measure)
                cache.ingest(rows, panel, cases, hashes)
                samples = training_samples(rows, cases, points)
                model = fit_response(samples, list(spec["anchor"]))
                # Proposed settings inside the measured region are ranked by
                # worst normalized margin, including validated prediction error.
                candidates = prediction_candidates(points)
                decision = evaluate_feasibility(model, candidates)
                report["passes"].append({"stage": stage, "points": dict(points), "cases": cases,
                                         "profile_inventory": dict(hashes), "model": model,
                                         "decision": decision,
                                         "fit": {k: cp.stats(rows, k) for k in cases}})
                save(state / f"selection-{stage}.json", report)
                if decision.get("selected") is None:
                    continue
                chosen = decision["selected"]
                points["predicted"] = chosen
                cases, hashes = install_points(dest, players, parent, raw, points)
                name = cases["predicted"][0]
                if name not in engines:
                    engines[name] = stack.enter_context(cp._open_engine(
                        dest, dest / "rodent-iv-plain.exe", players[name], book=False))
                selected = {"candidate": cases["predicted"], "anchor": cases["anchor"]}
                selected_hash = {"candidate": hashes["predicted"], "anchor": hashes["anchor"]}
                fit_rows = chk.measure("candidate-fit", ref, engines, selected, panel, selected_hash)
                tune_panel = balanced_sample(panels["tune"], 40)
                tune_rows = chk.measure("candidate-tune", ref, engines, selected, tune_panel, selected_hash)
                f, t = cp.stats(fit_rows, "candidate"), cp.stats(tune_rows, "candidate")
                report.update(recipe=cases["predicted"], profile_sha256=selected_hash["candidate"],
                              profile_base64=base64.b64encode(cp.profile_bytes(dest, players[name])).decode(),
                              fit=f, tune=t)
                if not policy.development_ok(f, t):
                    report["status"] = "PREDICTION_FAILED_DEVELOPMENT_CONFIRMATION"
                    break
                test_panel = balanced_sample(panels["test"], 100)
                if min(support["test"].values()) < 8 or len({r["game"] for r in test_panel}) < 20:
                    report["status"] = "INDEPENDENT_RESERVED_CORPUS_INSUFFICIENT"
                    break
                test_rows = chk.measure("candidate-test", ref, engines, selected, test_panel, selected_hash)
                test = cp.stats(test_rows, "candidate", bootstrap=True)
                report.update(test=test, product_assessment=product.assess(f, t, test))
                report["style"] = roster_strategy.style(test_rows, selected, "middlegame")
                if report["product_assessment"]["eligible"]:
                    from .roster_calibration import practical
                    book, book_info = cp.historical_book(slug, data, prior)
                    report["book_info"] = book_info
                    report["clock_games"] = practical(chk, dest, players[name], cases["predicted"], book)
                report["status"] = ("NUMERIC_CANDIDATE_REQUIRES_STYLE_REVIEW"
                                    if report["product_assessment"]["eligible"] else "INDEPENDENT_TEST_FAILED")
                if report.get("clock_games") and not all(g["usable"] for g in report["clock_games"]):
                    report["status"] = "CLOCK_VALIDATION_FAILED"
                break
        report.setdefault("status", "NO_VALIDATED_RESPONSE_SOLUTION")
        save(state / "report.json", report)
        return report
    finally:
        timer.cancel()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "run"))
    parser.add_argument("--artifacts-root", type=Path)
    parser.add_argument("--profiles", type=Path)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--rodent", type=Path, required=True)
    parser.add_argument("--stockfish", type=Path, default=Path("/usr/games/stockfish"))
    parser.add_argument("--player")
    parser.add_argument("--state", type=Path)
    parser.add_argument("--stop-file", type=Path)
    parser.add_argument("--segment-minutes", type=float, default=315)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if args.action == "plan":
        save(args.plan, make_plan(args.artifacts_root, cp.load(args.profiles), args.rodent))
    else:
        try:
            result = run_experiment(args)
            print("RESPONSE_RESULT", args.player, result["status"], flush=True)
        except Paused as exc:
            print("RESPONSE_PAUSED", args.player, str(exc), flush=True)


if __name__ == "__main__":
    main()
