"""Per-phase budgets for registry engines that miss the current criterion.

The starting budgets come from a model of 51 players, computed before the run.
Training games correct them once, and disjoint games confirm the result with
the margins of ``strength_equivalence.CRITERION``. The registry keeps the old
recipe until the maintainer approves a new one.
"""
import argparse
import base64
from collections import defaultdict
from hashlib import sha256
import json
from math import log2, sqrt
from pathlib import Path

import chess

from . import bilateral_cp as cp, serious_corpus as serious, strength_equivalence as se, strength_revision as rv
from .conversion_policy import SCHEMA as REVIEW_SCHEMA
from .cp_checkpoints import Paused
from .measured_calibration import save
from .qualified_runtime import assets

# Registered on 2026-12-25, before any measurement of this round.
RETUNE = {
    "schema": se.SCHEMA + "-retune",
    "base_criterion_sha256": se.CRITERION_SHA256,
    "eligible_when": "registry engines whose diagnostic under CRITERION was FAIL or INCONCLUSIVE; ordered by the "
                     "maintainer on 2026-12-25",
    "start": "per phase, the budget where the pooled engine curve meets the player's loss estimated by a "
             "three-phase random-effects model of 51 players",
    "training_positions_per_phase": 900,
    "budget_rule": "gap measured at the start, weighted by precision with the model's expectation of zero, moved "
                   "along the pooled curve; peak positions alone when a phase has at least 150",
    "confirmation_positions_per_phase": 1200,
    "confirmation": "positions never measured nor exposed, from games disjoint from the training games, outside "
                    "every earlier TEST set and outside the diagnostic; peak first and never outnumbered, and "
                    "games that no calibration used before the others",
    "confirmation_share_of_eligible_games": 0.65,
    "positions_per_game": {"opening": 8, "middlegame": 8, "endgame": 12},
    "profile": "unchanged: over 14 players no profile variant changed the agreement by more than its error, and "
               "the style differences between registry engines are within sampling error",
    "interval_level": 0.95,
    "other_rules": "identical to CRITERION, including style, severe errors, support, coverage and clock games; "
                   "peak check as in the extension",
}
RETUNE_SHA256 = sha256(json.dumps(RETUNE, sort_keys=True).encode()).hexdigest()


# -------------------------------------------------------------------- budget

def curve_loss(curve, cap):
    """Pooled engine loss at ``cap`` nodes, interpolated in log nodes."""
    nodes, loss = curve["nodes"], curve["loss"]
    if cap <= nodes[0]:
        return loss[0]
    for (a, b), (x, y) in zip(zip(nodes, nodes[1:]), zip(loss, loss[1:])):
        if cap <= b:
            return x + (log2(cap) - log2(a)) / (log2(b) - log2(a)) * (y - x)
    return loss[-1]


def curve_cap(curve, target):
    """Smallest budget whose pooled loss is not above ``target``."""
    nodes, loss = curve["nodes"], curve["loss"]
    if target >= loss[0]:
        return nodes[0], "LOWEST_TESTED"
    for (a, b), (x, y) in zip(zip(nodes, nodes[1:]), zip(loss, loss[1:])):
        if x > y and target >= y:
            return rv.clip(2 ** (log2(a) + (x - target) / (x - y) * (log2(b) - log2(a)))), None
    return nodes[-1], "HIGHEST_TESTED"


def tune(rows, own, curves):
    """One correction of the starting budgets from the training games."""
    result = {}
    for p in cp.PHASES:
        usable = [r for r in rows if r["stable"] and r["phase"] == p]
        peak = [r for r in usable if r["peak"]]
        used = peak if len(peak) >= rv.REVISION["peak_only_from"] else usable
        games = defaultdict(list)
        for r in used:
            games[r["game"]].append(r["scores"]["human"]["wp_loss"] - r["scores"]["start"]["wp_loss"])
        gap = sum(map(sum, games.values())) / len(used)
        variance = sum((sum(v) - gap * len(v)) ** 2 for v in games.values()) / len(used) ** 2
        start, expected, spread = own["start"][p], own["expected_gap"][p], own["model_sd"][p]
        weight = spread ** 2 / (spread ** 2 + variance)
        best = expected + weight * (gap - expected)
        cap, bound = curve_cap(curves[p], curve_loss(curves[p], start) + best)
        result[p] = {"depth": se.LADDER_DEPTH, "cap": cap, "bound": bound, "start": start, "positions": len(used),
                     "peak_only": used is peak, "gap": gap, "standard_error": sqrt(variance), "weight": weight,
                     "gap_used": best}
    return result


# -------------------------------------------------------------------- panels

def spread(games, period, target, arm, touched=frozenset(), known=frozenset()):
    """Positions taken one per game at each round, peak years and untouched games first."""
    limits, pool, seen = RETUNE["positions_per_game"], defaultdict(list), set(known)
    for gid, (year, color, moves) in sorted(games.items()):
        board, phases = chess.Board(), defaultdict(list)
        for ply, uci in enumerate(moves):
            if board.turn == (color == "white") and ply >= 16 and board.legal_moves.count() > 1:
                stage, key = cp.phase(board), se.hashed(se.fen_key(board.fen()))
                if key not in seen:
                    seen.add(key)
                    phases[stage].append((cp.digest([RETUNE["schema"], gid, stage, ply]), ply, board.fen(), uci))
            board.push_uci(uci)
        away = serious.distance(year, period)
        for stage, rows in phases.items():
            for turn, (ident, ply, fen, uci) in enumerate(sorted(rows)[:limits[stage]]):
                pool[stage].append(((away, gid in touched, turn, ident), {
                    "id": ident, "game": gid, "phase": stage, "arm": arm, "ply": ply, "prefix": moves[:ply],
                    "fen": fen, "move": uci, "year": year, "peak": away == 0,
                    "untouched": gid not in touched}))
    panel = []
    for p in cp.PHASES:
        rows = [r for _, r in sorted(pool[p], key=lambda x: x[0])]
        panel += rows[:min(target, 2 * sum(r["peak"] for r in rows))]
    return panel


def build_panels(slug, data, spec, used):
    sources = [data[0], rv.patient(lambda: serious.pinned_archive(spec["extension"]["source"]))]
    found = {}
    for pgn in sources:
        for game, meta in serious.serious_games(slug, pgn)[0]:
            found.setdefault(meta["mainline_sha256"], (int(meta["date"]), meta["color"],
                                                       [m.uci() for m in game.mainline_moves()]))
    earlier = se.select_panels(slug, data, used)
    measured = [r for arm in ("tune", "test") for r in earlier[arm]]
    barred = {r["game"] for r in measured} | set(used.get("test", {}).get("games", []))
    touched = barred | {g for a in used.values() for g in a.get("games", [])}
    known = {se.hashed(se.fen_key(r["fen"])) for r in measured} | {
        k for a in used.values() for k in a.get("positions", [])}
    eligible = sorted((g for g in found if g not in barred),
                      key=lambda g: (g in touched, cp.digest([RETUNE["schema"], g])))
    chosen = set(eligible[:round(len(eligible) * RETUNE["confirmation_share_of_eligible_games"])])
    period = cp.PERIOD[slug]
    fresh = spread({g: found[g] for g in chosen}, period, RETUNE["confirmation_positions_per_phase"],
                   "confirmation", touched, known)
    known |= {se.hashed(se.fen_key(r["fen"])) for r in fresh}
    training = spread({g: v for g, v in found.items() if g not in chosen}, period,
                      RETUNE["training_positions_per_phase"], "training", known=known)
    return {"training": training, "confirmation": fresh}


# ----------------------------------------------------------------------- run

def load_plan(path):
    plan = se.load_plan(path)
    if plan.get("retune_sha256") != RETUNE_SHA256:
        raise ValueError("Plan was not frozen with this retune")
    for spec in plan["players"].values():
        spec["curves"] = plan["curves"]
    return plan


def stages(args, slug, spec, identity, used):
    if slug not in assets():
        raise ValueError("The retune covers registry engines only")
    state, prior, own, level = args.state, se.baseline_record(slug), spec["retune"], RETUNE["interval_level"]
    data, _ = rv.patient(lambda: cp.historical(slug, prior))
    corpus = sha256(data[0]).hexdigest()
    if spec.get("source_sha256") and spec["source_sha256"] != corpus:
        raise ValueError("Historical corpus changed")
    panels = rv.locked(state / "panels.json", identity, lambda: build_panels(slug, data, spec, used))
    raw = base64.b64decode(spec["profile_base64"], validate=True)
    if sha256(raw).hexdigest() != spec["profile_sha256"]:
        raise ValueError("Profile bytes changed")
    training, fresh = panels["training"], panels["confirmation"]
    start = {p: {"depth": se.LADDER_DEPTH, "cap": own["start"][p]} for p in cp.PHASES}

    def support(rows):
        return {p: sum(r["phase"] == p for r in rows) for p in cp.PHASES}

    report = {"schema": RETUNE["schema"], "slug": slug, "identity": identity, "criterion": se.CRITERION,
              "criterion_sha256": se.CRITERION_SHA256, "retune": RETUNE, "retune_sha256": RETUNE_SHA256,
              "attempt": 2, "extension_source": spec["extension"]["source"], "activation": False,
              "required_practical_review": REVIEW_SCHEMA, "source_sha256": corpus,
              "panel_sha256": {k: cp.digest(v) for k, v in panels.items()},
              "support": {k: support(v) for k, v in panels.items()},
              "peak_support": {k: support([r for r in v if r["peak"]]) for k, v in panels.items()},
              "untouched_games_support": support([r for r in fresh if r["untouched"]]),
              "years": [min(r["year"] for r in fresh), max(r["year"] for r in fresh)],
              "profile_sha256": spec["profile_sha256"], "profile_base64": spec["profile_base64"],
              "provisional": spec.get("provisional", False), "engine_sha256": cp.RODENT_HASHES["rodent"],
              "stockfish_sha256": cp.STOCKFISH_SHA}
    if args.preflight:
        probe = [next(r for r in training if r["phase"] == p) for p in cp.PHASES]
        rv.measure(slug, "preflight", probe, {"player": raw}, {"start": ("player", start)}, {"start"},
                   args, identity, workers=1)
        report["status"] = "PREFLIGHT_PASSED"
        save(state / "preflight.json", report)
        return report

    budgets = rv.locked(state / "selection.json", identity, lambda: tune(
        rv.measure(slug, "training", training, {"player": raw}, {"start": ("player", start)}, {"start"},
                   args, identity), own, spec["curves"]))
    recipes = {p: {"depth": budgets[p]["depth"], "cap": budgets[p]["cap"]} for p in cp.PHASES}
    print("SEQ_LOCKED", slug, json.dumps(recipes, sort_keys=True), flush=True)
    rows = rv.measure(slug, "confirm", fresh, {"player": raw},
                      {"candidate": ("player", recipes), "control": ("control", recipes)}, {"candidate"},
                      args, identity)
    stats = {"pooled": se.confirmation_stats(rows, level=level)}
    decision = se.decide(stats["pooled"])
    stats["peak"] = se.peak_decision(decision, rows, level)
    report.update(selection=budgets, recipe=["Seq" + spec["profile_sha256"][:16], recipes],
                  confirmation=stats, decision=decision)
    if decision["outcome"] != "FAIL":
        rv.clock_check(args, slug, prior, data, raw, recipes, identity, report, decision)
    report["status"] = decision["outcome"]
    save(state / "report.json", report)
    return report


def retune_plan(frozen, corpus, model):
    players = {}
    for slug, own in sorted(model["players"].items()):
        if slug not in assets() or own["previous_status"] not in ("FAIL", "INCONCLUSIVE"):
            raise ValueError("Not eligible for the retune: " + slug)
        record = json.loads((Path(corpus) / f"{slug}.source.json").read_text())
        players[slug] = {**{k: v for k, v in frozen["players"][slug].items() if k != "frozen_recheck"},
                         "extension": {"source": {"file": record["source_file"].removesuffix(".zip"),
                                                  "url": record["url"], "pgn_sha256": record["pgn_sha256"]}},
                         "retune": own}
    return {"schema": RETUNE["schema"] + "-plan", "criterion_sha256": se.CRITERION_SHA256,
            "extension_sha256": se.EXTENSION_SHA256, "retune_sha256": RETUNE_SHA256,
            "model": model["model"], "curves": model["curves"], "players": players}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--frozen", type=Path, default=Path("docs/evidence/strength-equivalence-frozen-plan.json"))
    pl.add_argument("--corpus", type=Path, required=True, help="Folder with <slug>.source.json")
    pl.add_argument("--model", type=Path, required=True)
    pl.add_argument("--output", type=Path, required=True)
    rv.run_arguments(sub.add_parser("run"))
    args = parser.parse_args()
    if args.action == "plan":
        save(args.output, retune_plan(se.load_plan(args.frozen), args.corpus, cp.load(args.model)))
        return
    try:
        result = rv.run(args, load_plan, stages, RETUNE_SHA256, registry=True)
        print("SEQ_RESULT", args.player, result["status"], flush=True)
    except Paused as exc:
        print("SEQ_PAUSED", args.player, str(exc), flush=True)


if __name__ == "__main__":
    main()
