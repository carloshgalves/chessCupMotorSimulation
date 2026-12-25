"""Strength-first product calibration with a pre-registered equivalence decision.

The player's verified profile keeps its style weights. Only the search budget
moves, along one monotone ladder measured on FIT. The selected budget is locked
before any TUNE or TEST position is measured. The decision uses win-probability
loss, game-clustered bootstrap intervals and the criterion frozen in
``CRITERION`` (see docs/STRENGTH_EQUIVALENCE.md).
"""
import argparse
import base64
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from math import erf, exp, log, sqrt
import json
import multiprocessing
from pathlib import Path
import random
import tempfile
import threading

import chess
import chess.engine

from . import bilateral_cp as cp, serious_corpus as serious
from .adaptive_quality_parity import DEPTHS as REF_DEPTHS, _disagree, _reference_top2, _score
from .conversion_policy import SCHEMA as REVIEW_SCHEMA
from .cp_checkpoints import Paused
from .measured_calibration import DurableMeasurements, exclusive, save
from .qualified_runtime import assets

SCHEMA = "strength-equivalence-v1"
WP_SLOPE = 0.00368208
LADDER_DEPTH = 24
NODE_FLOOR = 10_000
NODE_CEILING = 5_000_000
NODE_LEVELS = (10_000, 20_000, 40_000, 80_000, 160_000, 320_000, 640_000,
               1_280_000, 2_560_000, 5_000_000)
DEPTH_LEVELS = (4, 5, 6)
LADDER = tuple(("depth", d, NODE_FLOOR) for d in DEPTH_LEVELS) + tuple(
    ("nodes", LADDER_DEPTH, c) for c in NODE_LEVELS)
CONTROL = cp.Player(0, "Simple", "control-simple", "control", "Simple", "simple.txt")
WORKERS = 4
# Per Stockfish search, about ten times a typical depth-24 endgame search.
REFERENCE_NODE_CAP = 200_000_000

# Frozen before any confirmation position is measured. Changing any value
# requires a new schema version and invalidates earlier decisions.
CRITERION = {
    "schema": SCHEMA,
    "metric": "win-probability loss in percentage points, logistic slope 0.00368208, mate = 0 or 100",
    "sign": "human loss minus engine loss; positive means the engine lost less",
    "selection_arm": "fit",
    "confirmation_arms": ["tune", "test"],
    "positions_per_phase_per_game": 2,
    "min_ply_gap_within_game_phase": 8,
    "fit_positions_per_phase": 150,
    "confirmation_positions_per_phase_per_arm": 150,
    "global_margin_wp": 0.5,
    "phase_margin_wp": 1.0,
    "interval": "two-sided 90% game-clustered percentile bootstrap (equivalence at 5% each side)",
    "bootstraps": 2000,
    "seed": 20261219,
    "severe_threshold_wp": 10.0,
    "severe_gap_max": 0.05,
    "style_control": "Rodent IV Simple at the same depth and node cap",
    "style_noninferiority": -0.03,
    "min_games": 20,
    "min_phase_positions": 8,
    "min_stable_coverage": 0.90,
    "clock_games": "four games against Simple at depth 10 and 16, 10+2, colors alternated",
    "outcomes": {
        "PRODUCT_PASS": "every rule satisfied",
        "INCONCLUSIVE": "point estimates inside margins but an interval is too wide",
        "FAIL": "a point estimate or a measured rate outside its margin",
    },
}
CRITERION_SHA256 = sha256(json.dumps(CRITERION, sort_keys=True).encode()).hexdigest()

# Registered on 2026-12-19, while every v1 job was still measuring FIT and
# before any confirmation position existed. It is the only allowed second
# attempt and splits the global equivalence error between the two attempts.
PHASE_FALLBACK = {
    "schema": SCHEMA + "-phase-fallback",
    "base_criterion_sha256": CRITERION_SHA256,
    "eligible_when": "v1 outcome FAIL or INCONCLUSIVE and every reason is GLOBAL_POINT, "
                     "GLOBAL_INTERVAL or PHASE_POINT_*",
    "selection": "per-phase budgets interpolated from the same v1 FIT ladder (no new selection data)",
    "confirmation": "the same pooled TUNE and TEST positions as v1",
    "global_interval": "two-sided 95% game-clustered percentile bootstrap (alpha split over two attempts)",
    "other_rules": "identical to CRITERION, including style, severe errors, support and clock games",
    "runtime": "requires per-phase depth and node caps in the product runtime before promotion",
}
PHASE_FALLBACK_SHA256 = sha256(json.dumps(PHASE_FALLBACK, sort_keys=True).encode()).hexdigest()
FALLBACK_REASONS = ("GLOBAL_POINT", "GLOBAL_INTERVAL")
CI_KEY = {0.90: "ci90", 0.95: "ci95", 0.9667: "ci9667", 0.975: "ci975", 0.98: "ci98"}

# Registered on 2026-12-24, before any extension measurement. It enlarges the
# sample for players still outside the registry. Margins never change, and
# releases already approved under v1 or the fallback stay valid.
EXTENSION = {
    "schema": SCHEMA + "-extension",
    "base_criterion_sha256": CRITERION_SHA256,
    "eligible_when": "pending players without a v1 or fallback PRODUCT_PASS in the registry",
    "corpus": "serious over-the-board games of the whole career (serious-corpus-v1)",
    "peak_rule": "peak-period positions first; other years only fill a phase short of its target, nearest "
                 "first, and never outnumber the peak positions of that phase",
    "fit_positions_per_phase": 300,
    "confirmation_positions_per_phase": 600,
    "recipe_form": "one budget; per-phase budgets when the chosen one leaves a FIT phase gap above 0.5 wp",
    "phase_gap_wp": 0.5,
    "interval_level_by_attempt": {"1": 0.90, "2": 0.95, "3": 0.9667},
    "peak_check": "with other years in the confirmation, the peak-only global estimate must also be within the margin",
    "other_rules": "identical to CRITERION, including style, severe errors, support, coverage and clock games",
}
EXTENSION_SHA256 = sha256(json.dumps(EXTENSION, sort_keys=True).encode()).hexdigest()


def win_probability(score):
    if score["mate"] is not None:
        return 100.0 if score["mate"] > 0 else 0.0
    return 100.0 / (1.0 + exp(-WP_SLOPE * score["cp"]))


def decision_metric(best, chosen):
    loss = max(0.0, win_probability(best) - win_probability(chosen))
    cp_loss = None
    if best["mate"] is None and chosen["mate"] is None:
        cp_loss = max(0, best["cp"] - chosen["cp"])
    return {"wp_loss": round(loss, 6), "cp_loss": cp_loss,
            "severe": loss > CRITERION["severe_threshold_wp"]}


def fen_key(fen):
    return " ".join(fen.split()[:4])


def hashed(value):
    return sha256(value.encode()).hexdigest()


# --------------------------------------------------------------------- panels

def exclusions_from_inventory(inventory, slugs):
    """Compact, corpus-free record of games and positions already used.

    One pass over the consolidated observations. Positions are stored as
    SHA-256 of the FEN key, games as their mainline hash.
    """
    used = {s: {a: {"games": set(), "positions": set()} for a in ("fit", "tune", "test")} for s in slugs}
    with open(inventory["observations_file"], encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["slug"] not in used:
                continue
            arm = str(row.get("arm", "")).lower()
            arm = "test" if arm in ("test", "excluded_test", "reserved") else arm
            if arm not in ("fit", "tune", "test"):
                continue
            if row.get("game"):
                used[row["slug"]][arm]["games"].add(row["game"])
            key = row.get("fen_key") or (fen_key(row["fen"]) if row.get("fen") else None)
            if key:
                used[row["slug"]][arm]["positions"].add(hashed(key))
    return {s: {a: {k: sorted(v) for k, v in arms[a].items()} for a in arms} for s, arms in used.items()}


def select_panels(slug, data, used):
    """All eligible games, up to two spaced positions per phase per game.

    Previously observed games keep their arm; previously observed TEST games
    and any position seen in another arm never enter a confirmation arm.
    """
    pgn, metadata, _, _, surname = data
    start, end = cp.PERIOD[slug]
    eligible = [r for r in metadata if str(r["date"]).isdigit() and start <= int(r["date"]) <= end]
    games = {arm: set(used.get(arm, {}).get("games", [])) for arm in ("fit", "tune", "test")}
    positions = {arm: set(used.get(arm, {}).get("positions", [])) for arm in ("fit", "tune", "test")}
    seen_before = games["fit"] | games["tune"] | games["test"]
    per_game = CRITERION["positions_per_phase_per_game"]
    gap = CRITERION["min_ply_gap_within_game_phase"]
    result, seen = defaultdict(list), set()
    for game, meta in cp._iter_verified_games(pgn, eligible, surname):
        if slug == "philidor":
            from .supplemental_corpus_search import context_excluded
            if context_excluded(game):
                continue
        gid = meta["mainline_sha256"]
        if gid in games["test"] or (gid in games["fit"] and gid in games["tune"]):
            continue
        arm = "tune" if gid in games["tune"] else "fit" if gid in games["fit"] else cp.partition(slug, gid)
        if arm == "excluded_test":
            if gid in seen_before:
                continue
            arm = "test"
        if arm not in ("fit", "tune", "test"):
            continue
        board = game.board()
        if board.fen() != chess.STARTING_FEN or game.headers.get("Result") not in ("1-0", "0-1", "1/2-1/2"):
            continue
        candidates, prefix = defaultdict(list), []
        for move in game.mainline_moves():
            if board.turn == (meta["color"] == "white") and board.ply() >= 16 and board.legal_moves.count() > 1:
                stage = cp.phase(board)
                candidates[stage].append({
                    "id": cp.digest([SCHEMA, gid, stage, board.ply()]), "game": gid, "phase": stage,
                    "arm": arm, "ply": board.ply(), "prefix": list(prefix), "fen": board.fen(),
                    "move": move.uci(), "year": meta["date"]})
            board.push(move)
            prefix.append(move.uci())
        for stage, rows in candidates.items():
            chosen = []
            for row in sorted(rows, key=lambda r: r["id"]):
                if len(chosen) == per_game:
                    break
                if any(abs(row["ply"] - c["ply"]) < gap for c in chosen):
                    continue
                key = hashed(fen_key(row["fen"]))
                if key in seen or any(key in positions[a] for a in positions if a != arm or arm == "test"):
                    continue
                chosen.append(row)
                seen.add(key)
            result[arm].extend(chosen)
    panels = {}
    for arm, limit in (("fit", CRITERION["fit_positions_per_phase"]),
                       ("tune", CRITERION["confirmation_positions_per_phase_per_arm"]),
                       ("test", CRITERION["confirmation_positions_per_phase_per_arm"])):
        rows = sorted(result[arm], key=lambda r: r["id"])
        panels[arm] = [r for p in cp.PHASES for r in [x for x in rows if x["phase"] == p][:limit]]
    if any({r["game"] for r in panels[a]} & {r["game"] for r in panels[b]}
           for a, b in (("fit", "tune"), ("fit", "test"), ("tune", "test"))):
        raise ValueError("Historical trajectory leakage")
    return panels


def select_extension_panels(slug, sources, used):
    """Serious career games with every peak position ahead of other years.

    ``sources`` are (pgn bytes) archives; repeated trajectories count once.
    Arms follow the v1 partition, so no game changes side.
    """
    period = cp.PERIOD[slug]
    games = {arm: set(used.get(arm, {}).get("games", [])) for arm in ("fit", "tune", "test")}
    positions = {arm: set(used.get(arm, {}).get("positions", [])) for arm in ("fit", "tune", "test")}
    seen_before = games["fit"] | games["tune"] | games["test"]
    per_game = CRITERION["positions_per_phase_per_game"]
    gap = CRITERION["min_ply_gap_within_game_phase"]
    found = {}
    for pgn in sources:
        for game, meta in serious.serious_games(slug, pgn)[0]:
            gid = meta["mainline_sha256"]
            if gid in found or gid in games["test"] or (gid in games["fit"] and gid in games["tune"]):
                continue
            arm = "tune" if gid in games["tune"] else "fit" if gid in games["fit"] else cp.partition(slug, gid)
            if arm == "excluded_test":
                if gid in seen_before:
                    continue
                arm = "test"
            if arm not in ("fit", "tune", "test"):
                continue
            found[gid] = (arm, int(meta["date"]), meta["color"], [m.uci() for m in game.mainline_moves()])
    result, seen = defaultdict(list), set()
    for gid in sorted(found, key=lambda g: (serious.distance(found[g][1], period), g)):
        arm, year, color, moves = found[gid]
        board, candidates = chess.Board(), defaultdict(list)
        for ply, uci in enumerate(moves):
            if board.turn == (color == "white") and ply >= 16 and board.legal_moves.count() > 1:
                stage = cp.phase(board)
                candidates[stage].append((cp.digest([SCHEMA, gid, stage, ply]), ply, board.fen(), uci))
            board.push_uci(uci)
        for stage, rows in candidates.items():
            chosen = []
            for ident, ply, fen, uci in sorted(rows):
                if len(chosen) == per_game:
                    break
                key = hashed(fen_key(fen))
                if (any(abs(ply - c["ply"]) < gap for c in chosen) or key in seen
                        or any(key in positions[a] for a in positions if a != arm or arm == "test")):
                    continue
                chosen.append({"id": ident, "game": gid, "phase": stage, "arm": arm, "ply": ply,
                               "prefix": moves[:ply], "fen": fen, "move": uci, "year": year,
                               "peak": serious.distance(year, period) == 0})
                seen.add(key)
            result["fit" if arm == "fit" else "confirm", stage].extend(chosen)
    fit = [r for p in cp.PHASES
           for r in serious.peak_first(result["fit", p], EXTENSION["fit_positions_per_phase"], period)]
    confirm = [r for p in cp.PHASES for r in serious.peak_first(
        result["confirm", p], EXTENSION["confirmation_positions_per_phase"], period)]
    return {"fit": fit, "tune": [r for r in confirm if r["arm"] == "tune"],
            "test": [r for r in confirm if r["arm"] == "test"]}


# ---------------------------------------------------------------- measurement

class ReferenceBudget(Exception):
    """One reference search needed more nodes than REFERENCE_NODE_CAP."""


class BoundedReference:
    """Stockfish with a deterministic node ceiling added to every depth limit.

    Drawn endings can make depths 28 and 32 effectively endless. A search cut
    short never yields a score: the position is recorded as unstable instead.
    """

    def __init__(self, engine, cap=REFERENCE_NODE_CAP):
        self.engine, self.cap = engine, cap

    def analyse(self, board, limit, **options):
        # Callers may select score fields only; the depth check needs the rest.
        options["info"] = chess.engine.INFO_ALL
        infos = self.engine.analyse(board, replace(limit, nodes=self.cap), **options)
        for info in infos if isinstance(infos, list) else [infos]:
            if type(info.get("depth")) is not int or info["depth"] < limit.depth:
                raise ReferenceBudget
        return infos


def bounded_reference(ref, board, moves, depths=REF_DEPTHS, cap=REFERENCE_NODE_CAP):
    """adaptive_reference, keeping only depths whose searches all finished."""
    history, bounded = [], BoundedReference(ref, cap)
    for depth in depths:
        try:
            ranked = _reference_top2(bounded, board, depth)
            roots = sorted(set(moves.values()) | {item["move"] for item in ranked})
            evals = {m: _score(bounded, board, chess.Move.from_uci(m), depth) for m in roots}
        except ReferenceBudget:
            return history, True
        history.append({"depth": depth, "ranked": ranked, "evals": evals,
                        "inconsistent": _disagree(ranked, evals)})
        if not history[-1]["inconsistent"]:
            break
    return history, False


def reference_scores(history, evaluated):
    if not history:
        return {}
    evals = history[-1]["evals"]
    best = evals[history[-1]["ranked"][0]["move"]]
    return {k: decision_metric(best, evals[m]) for k, m in evaluated.items()}


def measure_rows(ref, engines, cases, rows, scored, depths=REF_DEPTHS, cap=REFERENCE_NODE_CAP):
    """Engine choices for every case; reference scores only for ``scored``."""
    result = []
    for row in rows:
        board = cp.board_for(row)
        moves, telemetry = {"human": row["move"]}, {}
        for label, recipe in cases.items():
            if isinstance(recipe[1], dict):
                recipe = (recipe[0], recipe[1][row["phase"]]["depth"], recipe[1][row["phase"]]["cap"])
            moves[label], telemetry[label] = cp.engine_move(engines[recipe[0]], board, recipe)
        evaluated = {k: v for k, v in moves.items() if k == "human" or k in scored}
        history, truncated = bounded_reference(ref, board, evaluated, depths, cap)
        result.append({**row, "moves": moves, "scores": reference_scores(history, evaluated),
                       "reference": history, "reference_truncated": truncated, "telemetry": telemetry,
                       "stable": not truncated and not history[-1]["inconsistent"]})
    return result


def verify_measured(rows, expected, cases, scored, depths=REF_DEPTHS):
    if len(rows) != len(expected):
        raise ValueError("Measurement count mismatch")
    for r, e in zip(rows, expected):
        if any(r[k] != v for k, v in e.items()):
            raise ValueError("Historical panel mismatch")
        board = cp.board_for(e)
        legal = {m.uci() for m in board.legal_moves}
        if set(r["moves"]) != {"human", *cases} or r["moves"]["human"] != e["move"]:
            raise ValueError("Measurement policies mismatch")
        if any(m not in legal for m in r["moves"].values()):
            raise ValueError("Illegal recorded choice")
        history = r["reference"]
        truncated = r["reference_truncated"]
        if type(truncated) is not bool or (truncated and len(history) == len(depths)):
            raise ValueError("Invalid reference truncation")
        if (not history and not truncated) or [s["depth"] for s in history] != list(depths[:len(history)]):
            raise ValueError("Invalid reference-depth sequence")
        for step in history:
            if len(step["ranked"]) != 2 or step["inconsistent"] != _disagree(step["ranked"], step["evals"]):
                raise ValueError("Reference stability mismatch")
        if any(not s["inconsistent"] for s in (history if truncated else history[:-1])):
            raise ValueError("Invalid adaptive reference termination")
        evaluated = {k: v for k, v in r["moves"].items() if k == "human" or k in scored}
        if reference_scores(history, evaluated) != r["scores"]:
            raise ValueError("Score replay mismatch")
        if r["stable"] != (not truncated and not history[-1]["inconsistent"]):
            raise ValueError("Stability replay mismatch")


def baseline_record(slug):
    """Earlier baseline; registry engines are bound by the registry instead."""
    record = cp.baseline_inventory().get(slug)
    if record is None and slug not in assets():
        raise ValueError("Missing baseline record: " + slug)
    return record or {}


def install_profile(dest, players, raw, label):
    """Install the verified profile bytes under a content-derived alias."""
    h = sha256(raw).hexdigest()
    name = label + h[:16]
    path = dest / "personalities" / (name.lower() + ".txt")
    if path.exists() and path.read_bytes() != raw:
        raise ValueError("Profile filename collision")
    path.write_bytes(raw)
    ini = dest / "personalities/basic.ini"
    if name not in cp.registered_aliases(ini):
        ini.write_text(cp.add_to_first_set(ini.read_text(), {name: path.name}))
    parent = next(iter(players.values()))
    players[name] = replace(parent, rodent_alias=name, rodent_file=path.name)
    return name, h


def ladder_cases(alias):
    return {f"L{i:02}": (alias, depth, cap) for i, (_, depth, cap) in enumerate(LADDER)}


def _worker(job):
    """Measure one shard in its own engines; resumable through its journal."""
    (slug, stage, shard, rows, raw, case_spec, scored, rodent, stockfish,
     state, stop_file, identity) = job
    prior = baseline_record(slug)
    chk = DurableMeasurements(Path(state), stop_file, identity)
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        dest = Path(tmp) / "rodent"
        players, _ = cp.prepare(Path(rodent), dest, slug, prior)
        alias, profile_hash = install_profile(dest, players, raw, "Seq")
        players[CONTROL.rodent_alias] = CONTROL
        cases = {k: (alias if spec[0] == "player" else CONTROL.rodent_alias, *spec[1:])
                 for k, spec in case_spec.items()}
        engines = {name: stack.enter_context(cp._open_engine(
            dest, dest / "rodent-iv-plain.exe", players[name], book=False))
            for name in sorted({c[0] for c in cases.values()})}
        ref = cp.reference_engine(stack, Path(stockfish))
        binding_cases = {k: json.loads(json.dumps(list(v))) for k, v in case_spec.items()}
        return chk.measure(
            f"{stage}-s{shard}", ref, engines, binding_cases, rows, profile_hash,
            measure=lambda r, e, c, pos: measure_rows(r, e, cases, pos, scored),
            verify=lambda got, exp_, c: verify_measured(got, exp_, cases, scored))


def measure_parallel(slug, stage, rows, raw, case_spec, scored, args, identity, workers=None):
    workers = workers or getattr(args, "workers", None) or WORKERS
    shards = [rows[i::workers] for i in range(workers)]
    jobs = [(slug, stage, i, shard, raw, case_spec, sorted(scored), str(args.rodent),
             str(args.stockfish), str(args.state), str(args.stop_file) if args.stop_file else None,
             identity) for i, shard in enumerate(shards) if shard]
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(len(jobs)) as pool:
        results = pool.map(_worker_safe, jobs)
    if any(r is None for r in results):
        raise Paused(stage)
    merged = {r["id"]: r for shard in results for r in shard}
    return [merged[r["id"]] for r in rows]


def _worker_safe(job):
    try:
        return _worker(job)
    except Paused:
        return None


# ------------------------------------------------------------------ statistics

def _mean(values):
    return sum(values) / len(values) if values else None


def ladder_curve(rows):
    """Mean win-probability loss per phase for the human and every level."""
    curve = {"human": defaultdict(list)}
    for r in rows:
        if not r["stable"]:
            continue
        curve["human"][r["phase"]].append(r["scores"]["human"]["wp_loss"])
        for label in r["scores"]:
            if label != "human":
                curve.setdefault(label, defaultdict(list))[r["phase"]].append(r["scores"][label]["wp_loss"])
    summary = {}
    for label, phases in curve.items():
        means = {p: _mean(phases[p]) for p in cp.PHASES}
        summary[label] = {"phase": means, "n": {p: len(phases[p]) for p in cp.PHASES},
                          "macro": _mean([v for v in means.values() if v is not None])
                          if all(v is not None for v in means.values()) else None}
    return summary


def isotonic_decreasing(values):
    """Pool-adjacent-violators: non-increasing loss as strength grows."""
    blocks = [[v, 1] for v in values]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] < blocks[i + 1][0]:
            v = (blocks[i][0] * blocks[i][1] + blocks[i + 1][0] * blocks[i + 1][1]) / (blocks[i][1] + blocks[i + 1][1])
            blocks[i:i + 2] = [[v, blocks[i][1] + blocks[i + 1][1]]]
            i = max(0, i - 1)
        else:
            i += 1
    return [b[0] for b in blocks for _ in range(b[1])]


def choose_budget(curve, key="macro", phase=None):
    """Interpolate the budget whose FIT loss matches the human loss."""
    get = (lambda s: s["macro"]) if phase is None else (lambda s: s["phase"][phase])
    target = get(curve["human"])
    labels = [f"L{i:02}" for i in range(len(LADDER))]
    raw = [get(curve[label]) for label in labels]
    fitted = isotonic_decreasing(raw)
    if target >= fitted[0]:
        return {"depth": LADDER[0][1], "cap": LADDER[0][2], "bound": "FLOOR", "fitted": fitted, "target": target}
    if target <= fitted[-1]:
        return {"depth": LADDER[-1][1], "cap": LADDER[-1][2], "bound": "CEILING", "fitted": fitted, "target": target}
    for i in range(len(LADDER) - 1):
        hi, lo = fitted[i], fitted[i + 1]
        if hi >= target >= lo:
            a, b = LADDER[i], LADDER[i + 1]
            if a[0] == "nodes" and b[0] == "nodes" and hi > lo:
                t = (hi - target) / (hi - lo)
                cap = exp(log(a[2]) + t * (log(b[2]) - log(a[2])))
                cap = int(round(cap, -3)) if cap < 1_000_000 else int(round(cap, -4))
                return {"depth": LADDER_DEPTH, "cap": max(NODE_FLOOR, min(NODE_CEILING, cap)),
                        "bound": None, "fitted": fitted, "target": target}
            pick = a if abs(hi - target) <= abs(lo - target) else b
            return {"depth": pick[1], "cap": pick[2], "bound": None, "fitted": fitted, "target": target}
    raise AssertionError("unreachable")


def _phi(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


def recipe_form(selection, curve):
    """Per-phase budgets only when FIT itself shows an unbalanced single budget."""
    level = curve[selection["nearest_level"]]["phase"]
    gaps = {p: curve["human"]["phase"][p] - level[p] for p in cp.PHASES}
    return ("phase" if max(map(abs, gaps.values())) > EXTENSION["phase_gap_wp"] else "single"), gaps


def peak_decision(decision, rows, level):
    """The strength target stays the peak when other years complete the sample."""
    peak = confirmation_stats([r for r in rows if r["peak"]], level=level)
    point = peak["point"]
    if (len(rows) > sum(r["peak"] for r in rows) and point
            and min(point["support"].values()) >= CRITERION["min_phase_positions"]
            and abs(point["global"]) > CRITERION["global_margin_wp"]):
        decision["reasons"].append("PEAK_GLOBAL_POINT")
        decision["outcome"] = "FAIL"
    return peak


def predicted_power(fit_rows, label, sizes, level=0.90):
    """Chance that the global interval fits the margin if the true gap is zero."""
    diffs = defaultdict(list)
    for r in fit_rows:
        if r["stable"] and label in r["scores"]:
            diffs[r["phase"]].append(r["scores"]["human"]["wp_loss"] - r["scores"][label]["wp_loss"])
    var = 0.0
    for p in cp.PHASES:
        if len(diffs[p]) < 2 or not sizes.get(p):
            return {"probability": 0.0, "half_width": None}
        m = _mean(diffs[p])
        sd2 = sum((d - m) ** 2 for d in diffs[p]) / (len(diffs[p]) - 1)
        var += sd2 / sizes[p]
    se = sqrt(var) / 3
    quantile = {0.90: 1.645, 0.95: 1.96, 0.9667: 2.128}[level]
    z = CRITERION["global_margin_wp"] / se - quantile if se else 10
    return {"probability": max(0.0, 2 * _phi(z) - 1), "half_width": quantile * se, "standard_error": se}


def confirmation_stats(rows, label="candidate", control="control", level=0.90):
    stable = [r for r in rows if r["stable"]]
    clusters = defaultdict(list)
    for r in stable:
        h, m = r["scores"]["human"], r["scores"][label]
        clusters[r["game"]].append({
            "phase": r["phase"], "d": h["wp_loss"] - m["wp_loss"],
            "severe": int(m["severe"]) - int(h["severe"]),
            "style": int(r["moves"][label] == r["moves"]["human"]) - int(r["moves"][control] == r["moves"]["human"]),
            "match": int(r["moves"][label] == r["moves"]["human"]),
            "control_match": int(r["moves"][control] == r["moves"]["human"]),
            "human": h["wp_loss"], "engine": m["wp_loss"]})

    def summarize(keys):
        cells = defaultdict(list)
        for key in keys:
            for item in clusters[key]:
                cells[item["phase"]].append(item)
        if not all(cells[p] for p in cp.PHASES):
            return None
        phase = {p: _mean([i["d"] for i in cells[p]]) for p in cp.PHASES}
        items = [i for p in cp.PHASES for i in cells[p]]
        return {"global": _mean(list(phase.values())), "phase": phase,
                "severe": _mean([i["severe"] for i in items]),
                "style": _mean([i["style"] for i in items]),
                "match": _mean([i["match"] for i in items]),
                "control_match": _mean([i["control_match"] for i in items]),
                "human": _mean([_mean([i["human"] for i in cells[p]]) for p in cp.PHASES]),
                "engine": _mean([_mean([i["engine"] for i in cells[p]]) for p in cp.PHASES]),
                "support": {p: len(cells[p]) for p in cp.PHASES}}

    keys = sorted(clusters)
    point = summarize(keys)
    result = {"positions": len(rows), "stable": len(stable),
              "coverage": len(stable) / len(rows) if rows else 0.0,
              "games": len(keys), "point": point, "interval_level": level, CI_KEY[level]: None}
    if point is None or len(keys) < 2:
        return result
    rng = random.Random(CRITERION["seed"])
    samples = []
    for _ in range(CRITERION["bootstraps"]):
        s = summarize(rng.choices(keys, k=len(keys)))
        if s is not None:
            samples.append(s)
    if len(samples) < 0.95 * CRITERION["bootstraps"]:
        return result

    def interval(get):
        values = sorted(get(s) for s in samples)
        tail = (1 - level) / 2
        return [values[int(tail * len(values))], values[min(len(values) - 1, int((1 - tail) * len(values)))]]

    result[CI_KEY[level]] = {"global": interval(lambda s: s["global"]),
                      "phase": {p: interval(lambda s, p=p: s["phase"][p]) for p in cp.PHASES},
                      "severe": interval(lambda s: s["severe"]),
                      "style": interval(lambda s: s["style"])}
    return result


def decide(stats):
    c, reasons, wide = CRITERION, [], []
    point, ci = stats["point"], stats[CI_KEY[stats.get("interval_level", 0.90)]]
    if point is None or ci is None:
        return {"outcome": "INCONCLUSIVE", "reasons": ["MISSING_PHASE_OR_INTERVAL"], "wide": []}
    if stats["games"] < c["min_games"] or min(point["support"].values()) < c["min_phase_positions"]:
        return {"outcome": "INCONCLUSIVE", "reasons": ["INSUFFICIENT_CONFIRMATION_SUPPORT"], "wide": []}
    if stats["coverage"] < c["min_stable_coverage"]:
        reasons.append("STABLE_COVERAGE")
    g, m = point["global"], c["global_margin_wp"]
    if abs(g) > m:
        reasons.append("GLOBAL_POINT")
    elif not (-m <= ci["global"][0] and ci["global"][1] <= m):
        wide.append("GLOBAL_INTERVAL")
    for p in cp.PHASES:
        if abs(point["phase"][p]) > c["phase_margin_wp"]:
            reasons.append("PHASE_POINT_" + p.upper())
    if abs(point["severe"]) > c["severe_gap_max"]:
        reasons.append("SEVERE_GAP")
    if point["style"] < c["style_noninferiority"]:
        reasons.append("STYLE_BELOW_CONTROL")
    elif ci["style"][0] < c["style_noninferiority"]:
        wide.append("STYLE_INTERVAL")
    outcome = "FAIL" if reasons else "INCONCLUSIVE" if wide else "PRODUCT_PASS"
    return {"outcome": outcome, "reasons": reasons, "wide": wide}


# ------------------------------------------------------------------------ run

def load_plan(path):
    plan = cp.load(path)
    if plan.get("criterion_sha256") != CRITERION_SHA256:
        raise ValueError("Plan was not frozen with this criterion")
    if plan.get("extension_sha256", EXTENSION_SHA256) != EXTENSION_SHA256:
        raise ValueError("Plan was not frozen with this extension")
    return plan


def identity_for(args, slug, plan, exclusions):
    binaries = {"rodent": cp.file_hash(args.rodent / "rodent-iv-plain.exe"),
                "simple": cp.file_hash(args.rodent / "personalities/simple.txt"),
                "stockfish": cp.file_hash(args.stockfish)}
    expected = {**{k: cp.RODENT_HASHES[k] for k in ("rodent", "simple")}, "stockfish": cp.STOCKFISH_SHA}
    if binaries != expected:
        raise ValueError("Engine or Simple profile changed")
    implementation = {p.name: sha256(p.read_bytes()).hexdigest()
                      for p in sorted(Path(__file__).parent.glob("*.py"))}
    return [SCHEMA, slug, CRITERION_SHA256, cp.digest(plan["players"][slug]),
            cp.digest(exclusions.get(slug, {})), cp.digest(implementation), binaries,
            *([EXTENSION_SHA256] if "extension" in plan["players"][slug] else [])]


def run(args):
    with exclusive(args.state):
        return _run(args)


def _run(args):
    slug, state = args.player, args.state
    plan = load_plan(args.plan)
    spec = plan["players"][slug]
    exclusions = cp.load(args.exclusions)["players"]
    identity = identity_for(args, slug, plan, exclusions)
    if (state / "report.json").exists():
        doc = cp.load(state / "report.json")
        if doc["identity"][:len(identity)] != identity:
            raise ValueError("Stale report")
        return doc
    frozen = assets()
    if slug in frozen and not spec.get("frozen_recheck"):
        raise ValueError("Frozen engines are only re-measured in recheck mode")
    timer = threading.Timer(args.segment_minutes * 60, lambda: Path(args.stop_file).touch())
    timer.daemon = True
    if args.stop_file:
        timer.start()
    try:
        if getattr(args, "fallback_from", None):
            return _fallback(args, slug, state, spec, identity)
        return _stages(args, slug, state, spec, identity, exclusions)
    finally:
        timer.cancel()


def phase_clock_games(chk, dest, player, recipes, book, *, max_plies=400):
    """Four 10+2 games against Simple with the per-phase budget applied each move."""
    import time
    import chess.pgn
    from .fischer_baseline import phase
    from .opening_books import select_book_move
    exe = dest / "rodent-iv-plain.exe"
    results = []
    for num, control_depth in enumerate((10, 10, 16, 16), 1):
        if chk.stopped():
            raise Paused("games")
        path = chk.directory / f"phase-game-{num}.json"
        binding = cp.digest([chk.identity, recipes, num, control_depth, cp.file_hash(exe)])
        if path.exists():
            doc = cp.load(path)
            if doc["binding"] != binding:
                raise ValueError("Mismatched game checkpoint")
            results.append(doc["meta"])
            continue
        focal_white = bool(num % 2)
        with ExitStack() as stack:
            engines = {color: stack.enter_context(cp._open_engine(
                dest, exe, player if color == focal_white else CONTROL, book=False))
                for color in (True, False)}
            board, game = chess.Board(), chess.pgn.Game()
            node, clocks, termination = game, {True: 600.0, False: 600.0}, None
            started = time.monotonic()
            while not board.is_game_over(claim_draw=True) and board.ply() < max_plies:
                if chk.stopped():
                    raise Paused("games")
                if time.monotonic() - started > 2100:
                    termination = "WallTimeLimit"
                    break
                move = None
                if board.turn == focal_white and book:
                    move = select_book_move(book, board, seed=2029, game_number=num)
                spent = 0.0
                if move is None:
                    if board.turn == focal_white:
                        r = recipes[phase(board)]
                        depth, nodes = r["depth"], r["cap"]
                    else:
                        depth, nodes = control_depth, NODE_CEILING
                    before = time.monotonic()
                    move = engines[board.turn].play(board, chess.engine.Limit(
                        depth=depth, nodes=nodes, white_clock=max(.001, clocks[True]),
                        black_clock=max(.001, clocks[False]), white_inc=2, black_inc=2),
                        game=game).move
                    spent = time.monotonic() - before
                clocks[board.turn] += 2 - spent
                if clocks[board.turn] < 0:
                    termination = "TimeForfeit"
                    break
                node = node.add_variation(move)
                board.push(move)
            outcome = board.outcome(claim_draw=True)
            result = outcome.result() if outcome else "*"
            termination = termination or (outcome.termination.name if outcome else "MaxPlies")
            game.headers.update(Event="Strength equivalence phase fallback", Result=result,
                                White=player.name if focal_white else "Simple",
                                Black="Simple" if focal_white else player.name, Termination=termination)
            meta = {"status": "COMPLETED" if outcome else "INCOMPLETE", "termination": termination,
                    "result": result, "plies": board.ply(), "focal_white": focal_white,
                    "usable": outcome is not None and termination != "TimeForfeit"}
            chk.write(path, {"binding": binding, "pgn": str(game), "meta": meta})
            results.append(meta)
    return results


def fallback_eligible(decision):
    reasons = decision.get("reasons", []) + decision.get("wide", [])
    return (decision.get("outcome") in ("FAIL", "INCONCLUSIVE") and bool(reasons)
            and all(r in FALLBACK_REASONS or r.startswith("PHASE_POINT_") for r in reasons))


def phase_recipes(selection):
    return {p: {"depth": selection["phase_budgets"][p]["depth"], "cap": selection["phase_budgets"][p]["cap"]}
            for p in cp.PHASES}


def _fallback(args, slug, state, spec, identity):
    source = Path(args.fallback_from)
    base_bytes = (source / "report.json").read_bytes()
    base = json.loads(base_bytes)
    if (base["slug"] != slug or base["criterion_sha256"] != CRITERION_SHA256
            or [base["identity"][i] for i in (3, 4, 6)] != [identity[i] for i in (3, 4, 6)]):
        raise ValueError("Fallback source does not match this plan, exclusions and binaries")
    panels = cp.load(source / "panels.json")["panels"]
    if {a: cp.digest(rows) for a, rows in panels.items()} != base["panel_sha256"]:
        raise ValueError("Fallback panels differ from the v1 report")
    identity = identity + [PHASE_FALLBACK_SHA256, sha256(base_bytes).hexdigest()]
    report = {"schema": PHASE_FALLBACK["schema"], "slug": slug, "identity": identity,
              "criterion": CRITERION, "criterion_sha256": CRITERION_SHA256,
              "fallback": PHASE_FALLBACK, "fallback_sha256": PHASE_FALLBACK_SHA256,
              "base_report_sha256": sha256(base_bytes).hexdigest(), "base_decision": base["decision"],
              "activation": False, "required_practical_review": REVIEW_SCHEMA,
              "source_sha256": base["source_sha256"], "panel_sha256": base["panel_sha256"],
              "support": base["support"], "profile_sha256": spec["profile_sha256"],
              "profile_base64": spec["profile_base64"], "provisional": spec.get("provisional", False),
              "engine_sha256": cp.RODENT_HASHES["rodent"], "stockfish_sha256": cp.STOCKFISH_SHA}
    if not fallback_eligible(base["decision"]):
        report["status"] = "FALLBACK_NOT_ELIGIBLE"
        save(state / "report.json", report)
        return report
    recipes = phase_recipes(base["selection"])
    global_recipe = {"depth": base["selection"]["depth"], "cap": base["selection"]["cap"]}
    report["phase_recipes"] = recipes
    if all(r == global_recipe for r in recipes.values()):
        report["status"] = "FALLBACK_NOT_DISTINCT"
        save(state / "report.json", report)
        return report
    raw = base64.b64decode(spec["profile_base64"], validate=True)
    chk_args = argparse.Namespace(**{**vars(args), "state": state})
    confirmation = panels["tune"] + panels["test"]
    case_spec = {"candidate": ("player", recipes), "control": ("control", recipes)}
    print("SEQ_FALLBACK_CONFIRM", slug, json.dumps(recipes, sort_keys=True), flush=True)
    rows = measure_parallel(slug, "fallback-confirm", confirmation, raw, case_spec, {"candidate"},
                            chk_args, identity)
    stats = {"pooled": confirmation_stats(rows, level=0.95),
             "tune": confirmation_stats([r for r in rows if r["arm"] == "tune"], level=0.95),
             "test": confirmation_stats([r for r in rows if r["arm"] == "test"], level=0.95)}
    decision = decide(stats["pooled"])
    report.update(confirmation=stats, decision=decision,
                  recipe=["Seq" + spec["profile_sha256"][:16], recipes])
    report["status"] = decision["outcome"]
    if decision["outcome"] != "FAIL":
        chk = DurableMeasurements(state, args.stop_file, identity)
        prior = baseline_record(slug)
        data, _ = cp.historical(slug, prior)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "rodent"
            players, _ = cp.prepare(args.rodent, dest, slug, prior)
            alias, _ = install_profile(dest, players, raw, "Seq")
            players[CONTROL.rodent_alias] = CONTROL
            try:
                book, book_info = cp.historical_book(slug, data, prior)
            except ValueError as exc:
                book, book_info = None, {"unavailable": str(exc)}
            report["book_info"] = book_info
            games = phase_clock_games(chk, dest, players[alias], recipes, book)
        report["clock_games"] = games
        if not all(g["usable"] for g in games):
            decision["reasons"].append("CLOCK_VALIDATION")
            decision["outcome"] = "FAIL"
        report["status"] = decision["outcome"]
    save(state / "report.json", report)
    return report


def _stages(args, slug, state, spec, identity, exclusions):
    chk = DurableMeasurements(state, args.stop_file, identity)
    extension = spec.get("extension")
    level = EXTENSION["interval_level_by_attempt"][str(extension["attempt"])] if extension else 0.90
    prior = baseline_record(slug)
    data, _ = cp.historical(slug, prior)
    corpus = sha256(data[0]).hexdigest()
    if spec.get("source_sha256") and spec["source_sha256"] != corpus:
        raise ValueError("Historical corpus changed")
    panels_path = state / "panels.json"
    if panels_path.exists():
        doc = cp.load(panels_path)
        if doc["identity"] != identity or doc["corpus_sha256"] != corpus:
            raise ValueError("Panel binding mismatch")
        panels = doc["panels"]
    else:
        if extension:
            archive = serious.pinned_archive(extension["source"])
            panels = select_extension_panels(slug, [data[0], archive], exclusions.get(slug, {}))
        else:
            panels = select_panels(slug, data, exclusions.get(slug, {}))
        save(panels_path, {"identity": identity, "corpus_sha256": corpus, "panels": panels})
    support = {a: {p: sum(r["phase"] == p for r in rows) for p in cp.PHASES} for a, rows in panels.items()}
    raw = base64.b64decode(spec["profile_base64"], validate=True)
    if sha256(raw).hexdigest() != spec["profile_sha256"]:
        raise ValueError("Profile bytes changed")
    report = {"schema": SCHEMA, "slug": slug, "identity": identity, "criterion": CRITERION,
              "criterion_sha256": CRITERION_SHA256, "activation": False,
              "required_practical_review": REVIEW_SCHEMA, "source_sha256": corpus,
              "panel_sha256": {a: cp.digest(rows) for a, rows in panels.items()},
              "support": support, "profile_sha256": spec["profile_sha256"],
              "profile_base64": spec["profile_base64"], "provisional": spec.get("provisional", False),
              "engine_sha256": cp.RODENT_HASHES["rodent"], "stockfish_sha256": cp.STOCKFISH_SHA}
    if extension:
        report.update(schema=EXTENSION["schema"], extension=EXTENSION, extension_sha256=EXTENSION_SHA256,
                      attempt=extension["attempt"], extension_source=extension["source"],
                      peak_support={a: {p: sum(r["phase"] == p and r["peak"] for r in rows) for p in cp.PHASES}
                                    for a, rows in panels.items()},
                      years={a: [min(r["year"] for r in rows), max(r["year"] for r in rows)]
                             for a, rows in panels.items() if rows})
    if args.preflight:
        probe = [next(r for r in panels["fit"] if r["phase"] == p) for p in cp.PHASES
                 if any(r["phase"] == p for r in panels["fit"])]
        cases = {"L03": ("player", LADDER[3][1], LADDER[3][2]), "control": ("control", 24, 20_000)}
        rows = measure_parallel(slug, "preflight", probe, raw, cases, {"L03"}, args, identity, workers=1)
        report.update(status="PREFLIGHT_PASSED", preflight_rows=len(rows))
        save(state / "preflight.json", report)
        print("SEQ_PREFLIGHT_PASSED", slug, len(rows), flush=True)
        return report

    selection_path = state / "selection.json"
    if spec.get("frozen_recheck"):
        selection = {"depth": spec["recipe"]["depth"], "cap": spec["recipe"]["cap"], "bound": None,
                     "mode": "FROZEN_RECHECK"}
        save(selection_path, {"identity": identity, "selection": selection})
    elif selection_path.exists():
        doc = cp.load(selection_path)
        if doc["identity"] != identity:
            raise ValueError("Selection binding mismatch")
        selection = doc["selection"]
    else:
        fit_games = len({r["game"] for r in panels["fit"]})
        if min(support["fit"].values()) < 12 or fit_games < 20:
            report.update(status="INSUFFICIENT_FIT_CORPUS")
            save(state / "report.json", report)
            return report
        case_spec = {f"L{i:02}": ("player", d, n) for i, (_, d, n) in enumerate(LADDER)}
        print("SEQ_FIT", slug, len(panels["fit"]), flush=True)
        fit_rows = measure_parallel(slug, "fit", panels["fit"], raw, case_spec, set(case_spec), args, identity)
        curve = ladder_curve(fit_rows)
        selection = choose_budget(curve)
        selection["phase_budgets"] = {p: {k: v for k, v in choose_budget(curve, phase=p).items() if k != "fitted"}
                                      for p in cp.PHASES}
        nearest = min(range(len(LADDER)), key=lambda i: abs(selection["fitted"][i] - selection["target"]))
        selection["nearest_level"] = f"L{nearest:02}"
        selection["power"] = predicted_power(
            fit_rows, selection["nearest_level"],
            {p: support["tune"][p] + support["test"][p] for p in cp.PHASES}, level)
        if extension:
            selection["form"], selection["fit_phase_gaps"] = recipe_form(selection, curve)
        selection["curve"] = curve
        selection["mode"] = "FIT_LADDER"
        save(selection_path, {"identity": identity, "selection": selection,
                              "locked_before": ["tune", "test"], "criterion_sha256": CRITERION_SHA256})
        print("SEQ_LOCKED", slug, selection["depth"], selection["cap"], selection["bound"], flush=True)
    report["selection"] = selection
    confirmation = panels["tune"] + panels["test"]
    recipes = phase_recipes(selection) if selection.get("form") == "phase" else None
    limits = (recipes,) if recipes else (selection["depth"], selection["cap"])
    case_spec = {"candidate": ("player", *limits), "control": ("control", *limits)}
    print("SEQ_CONFIRM", slug, len(confirmation), flush=True)
    rows = measure_parallel(slug, "confirm", confirmation, raw, case_spec, {"candidate"}, args, identity)
    stats = {"pooled": confirmation_stats(rows, level=level),
             "tune": confirmation_stats([r for r in rows if r["arm"] == "tune"], level=level),
             "test": confirmation_stats([r for r in rows if r["arm"] == "test"], level=level)}
    decision = decide(stats["pooled"])
    if extension:
        stats["peak"] = peak_decision(decision, rows, level)
    report.update(confirmation=stats, decision=decision, recipe=["Seq" + spec["profile_sha256"][:16], *limits])
    if decision["outcome"] != "FAIL" and not spec.get("frozen_recheck"):
        from .roster_calibration import practical
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "rodent"
            players, _ = cp.prepare(args.rodent, dest, slug, prior)
            alias, _ = install_profile(dest, players, raw, "Seq")
            try:
                book, book_info = cp.historical_book(slug, data, prior)
            except ValueError as exc:
                book, book_info = None, {"unavailable": str(exc)}
            report["book_info"] = book_info
            if recipes:
                players[CONTROL.rodent_alias] = CONTROL
                games = phase_clock_games(chk, dest, players[alias], recipes, book)
            else:
                games = practical(chk, dest, players[alias], (alias, *limits), book)
        report["clock_games"] = games
        if not all(g["usable"] for g in games):
            decision["reasons"].append("CLOCK_VALIDATION")
            decision["outcome"] = "FAIL"
    report["status"] = decision["outcome"]
    save(state / "report.json", report)
    return report


def frozen_plan(bundle):
    """Diagnostic re-measurement of the frozen engines at their exact recipes."""
    from .qualified_runtime import asset_node_cap
    files = {}
    for path in sorted(Path(bundle).glob("**/personalities/*.txt")):
        files.setdefault(sha256(path.read_bytes()).hexdigest(), path)
    players = {}
    for slug, asset in sorted(assets().items()):
        hashes = asset.get("hashes", {})
        digest = hashes.get("profile") or next(v for k, v in sorted(hashes.items()) if k.endswith("_profile"))
        raw = (base64.b64decode(asset["profile_base64"]) if asset.get("profile_base64")
               else files[digest].read_bytes())
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Frozen profile bytes mismatch for {slug}")
        players[slug] = {"profile_base64": base64.b64encode(raw).decode(), "profile_sha256": digest,
                         "recipe": {"depth": asset["depth"], "cap": asset_node_cap(asset)},
                         "source_sha256": asset.get("historical_source_sha256"),
                         "frozen_recheck": True, "provisional": False}
    return {"schema": SCHEMA + "-frozen-plan", "criterion_sha256": CRITERION_SHA256,
            "frozen_registry_sha256": cp.digest(assets()), "players": players}


def extension_plan(pending, corpus, attempts):
    """Pending players with their unchanged profile and a pinned public archive."""
    players = {}
    for slug, attempt in sorted(attempts.items()):
        if slug in assets():
            raise ValueError("Registry engines do not enter the extension: " + slug)
        record = json.loads((Path(corpus) / f"{slug}.source.json").read_text())
        players[slug] = {**pending["players"][slug], "extension": {"attempt": attempt, "source": {
            "file": record["source_file"].removesuffix(".zip"), "url": record["url"],
            "pgn_sha256": record["pgn_sha256"]}}}
    return {"schema": EXTENSION["schema"] + "-plan", "criterion_sha256": CRITERION_SHA256,
            "extension_sha256": EXTENSION_SHA256, "players": players}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    ex = sub.add_parser("exclusions")
    ex.add_argument("--inventory", type=Path, required=True)
    ex.add_argument("--plan", type=Path, default=Path("docs/evidence/strength-equivalence-plan.json"))
    ex.add_argument("--output", type=Path, required=True)
    fz = sub.add_parser("plan-frozen")
    fz.add_argument("--bundle", type=Path, required=True)
    fz.add_argument("--output", type=Path, required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--source-plan", type=Path, required=True)
    pl.add_argument("--output", type=Path, required=True)
    xt = sub.add_parser("plan-extension")
    xt.add_argument("--plan", type=Path, default=Path("docs/evidence/strength-equivalence-plan.json"))
    xt.add_argument("--corpus", type=Path, required=True, help="Folder with <slug>.source.json receipts")
    xt.add_argument("--attempt", action="append", required=True, metavar="PLAYER=N")
    xt.add_argument("--output", type=Path, required=True)
    rn = sub.add_parser("run")
    rn.add_argument("--player", required=True)
    rn.add_argument("--plan", type=Path, required=True)
    rn.add_argument("--exclusions", type=Path, required=True)
    rn.add_argument("--state", type=Path, required=True)
    rn.add_argument("--rodent", type=Path, required=True)
    rn.add_argument("--stockfish", type=Path, default=Path("/usr/games/stockfish"))
    rn.add_argument("--stop-file", type=Path)
    rn.add_argument("--segment-minutes", type=float, default=330)
    rn.add_argument("--preflight", action="store_true")
    rn.add_argument("--workers", type=int, default=WORKERS, choices=range(1, 17))
    rn.add_argument("--fallback-from", type=Path, help="v1 state directory for the phase fallback")
    args = parser.parse_args()
    if args.action == "exclusions":
        inventory = cp.load(args.inventory)
        slugs = sorted(cp.load(args.plan)["players"])
        save(args.output, {"schema": SCHEMA + "-exclusions", "players": exclusions_from_inventory(inventory, slugs)})
    elif args.action == "plan-frozen":
        save(args.output, frozen_plan(args.bundle))
    elif args.action == "plan-extension":
        attempts = {s: int(n) for s, n in (a.split("=") for a in args.attempt)}
        save(args.output, extension_plan(load_plan(args.plan), args.corpus, attempts))
    elif args.action == "plan":
        source = cp.load(args.source_plan)
        players = {s: {k: v[k] for k in ("profile_base64", "profile_sha256", "anchor", "period",
                                         "source_sha256", "provisional", "anchor_report_sha256")}
                   for s, v in source["players"].items()}
        save(args.output, {"schema": SCHEMA + "-plan", "criterion_sha256": CRITERION_SHA256,
                           "source_plan_sha256": sha256(args.source_plan.read_bytes()).hexdigest(),
                           "frozen_registry_sha256": cp.digest(assets()), "players": players})
    else:
        args.state.mkdir(parents=True, exist_ok=True)
        try:
            result = run(args)
            print("SEQ_RESULT", args.player, result["status"], flush=True)
        except Paused as exc:
            print("SEQ_PAUSED", args.player, str(exc), flush=True)


if __name__ == "__main__":
    main()
