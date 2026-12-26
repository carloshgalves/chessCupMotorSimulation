"""Cross-validated calibration for historical players with few games.

Every serious game takes part. The games are split into folds; the recipe that
plays a fold is chosen only from the other folds, and the held-out positions of
all folds form the confirmation. The margins are those of
``strength_equivalence.CRITERION`` and the reference searches one depth further,
so that fewer positions stay without a stable evaluation.
"""
import argparse
import base64
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

import chess

from . import bilateral_cp as cp, serious_corpus as serious, strength_equivalence as se, strength_revision as rv
from .conversion_policy import SCHEMA as REVIEW_SCHEMA
from .cp_checkpoints import Paused
from .measured_calibration import save
from .qualified_runtime import assets

# Share of the distance from Simple kept by (mobility, attack, structure).
SHARES = {"anchor": (1, 1, 1), "soft": (.5, .5, .5), "quarter": (.25, .25, .25), "soft-no-mobility": (0, .5, .5)}

# Registered on 2026-12-25, before any measurement of this round.
CROSSFIT = {
    "schema": se.SCHEMA + "-crossfit",
    "base_criterion_sha256": se.CRITERION_SHA256,
    "eligible_when": "pending players whose revision ended without a pass and whose serious games are too few "
                     "for another panel of unseen positions; ordered by the maintainer on 2026-12-25",
    "positions": "all serious games, peak first and never outnumbered; at most one position per player's move",
    "positions_per_phase": 900,
    "positions_per_game": {"opening": 8, "middlegame": 8, "endgame": 12},
    "folds": 5,
    "fold_unit": "game, balanced by whether it reached an endgame",
    "profile_rule": "highest agreement with the player's moves outside the fold, among the planned variants",
    "budget_rule": "per phase, the tested budget with the smallest isotonic human-minus-engine gap outside the "
                   "fold; peak positions alone when a phase has at least 150",
    "variants": {k: list(v) for k, v in SHARES.items()},
    "reference_depths": [*se.REF_DEPTHS, 36],
    "reference_node_cap": 400_000_000,
    "confirmation": "held-out positions of all folds, each played by the recipe chosen without its game",
    "interval": "game-clustered bootstrap with the recipe of each fold held fixed; choosing again inside each "
                "resample would pull every estimate to zero and hide the uncertainty",
    "interval_level_by_attempt": {"4": 0.975, "5": 0.98},
    "final_recipe": "the same rule applied to all folds; it must satisfy the same rules by itself",
    "status_of_a_pass": "provisional, because no independent games are left to confirm it",
    "other_rules": "identical to CRITERION, including style, severe errors, support, coverage and clock games",
}
CROSSFIT_SHA256 = sha256(json.dumps(CROSSFIT, sort_keys=True).encode()).hexdigest()
REFERENCE = {"depths": CROSSFIT["reference_depths"], "cap": CROSSFIT["reference_node_cap"]}


# --------------------------------------------------------------------- panel

def dense_panel(slug, sources):
    """Positions spread over all games, taking one more per game at each round."""
    period, found, pool, seen = cp.PERIOD[slug], {}, defaultdict(list), set()
    for pgn in sources:
        for game, meta in serious.serious_games(slug, pgn)[0]:
            found.setdefault(meta["mainline_sha256"], (int(meta["date"]), meta["color"],
                                                       [m.uci() for m in game.mainline_moves()]))
    for gid, (year, color, moves) in sorted(found.items()):
        board, phases = chess.Board(), defaultdict(list)
        for ply, uci in enumerate(moves):
            if board.turn == (color == "white") and ply >= 16 and board.legal_moves.count() > 1:
                stage = cp.phase(board)
                key = se.fen_key(board.fen())
                if key not in seen:
                    seen.add(key)
                    phases[stage].append((cp.digest([CROSSFIT["schema"], gid, stage, ply]), ply, board.fen(), uci))
            board.push_uci(uci)
        for stage, rows in phases.items():
            for turn, (ident, ply, fen, uci) in enumerate(sorted(rows)[:CROSSFIT["positions_per_game"][stage]]):
                away = serious.distance(year, period)
                pool[stage].append((away, turn, ident, {
                    "id": ident, "game": gid, "phase": stage, "arm": "crossfit", "ply": ply, "prefix": moves[:ply],
                    "fen": fen, "move": uci, "year": year, "peak": away == 0}))
    panel = []
    for p in cp.PHASES:
        rows = [r for *_, r in sorted(pool[p], key=lambda x: x[:3])]
        panel += rows[:min(CROSSFIT["positions_per_phase"], 2 * sum(r["peak"] for r in rows))]
    return assign_folds(panel)


def assign_folds(panel):
    ending = {r["game"] for r in panel if r["phase"] == "endgame"}
    order = sorted({r["game"] for r in panel}, key=lambda g: (g not in ending, cp.digest([CROSSFIT["schema"], g])))
    fold = {g: i % CROSSFIT["folds"] for i, g in enumerate(order)}
    return [{**r, "fold": fold[r["game"]]} for r in panel]


# ------------------------------------------------------------------- choice

def label(variant, level):
    return f"{variant}:{level}"


def pick_variant(rows, names):
    """``rows`` hold the engine-only choices of every variant."""
    if len(names) == 1:
        return names[0]
    return max(names, key=lambda n: (sum(r["moves"][n] == r["move"] for r in rows), -names.index(n)))


def pick_levels(rows, variant, grid):
    """Tested budget whose smoothed gap to the player is nearest to zero."""
    result = {}
    for p in cp.PHASES:
        usable = [r for r in rows if r["stable"] and r["phase"] == p]
        peak = [r for r in usable if r["peak"]]
        used = peak if len(peak) >= rv.REVISION["peak_only_from"] else usable
        gaps = [rv.mean_gap(used, label(variant, i)) for i in range(len(grid[p]))]
        smooth = [-g for g in se.isotonic_decreasing([-g for g in gaps])]
        result[p] = {"level": min(range(len(smooth)), key=lambda i: (abs(smooth[i]), i)),
                     "gaps": gaps, "positions": len(used), "peak_only": used is peak}
    return result


def choose(rows, style, names, grid):
    variant = pick_variant(style, names)
    levels = pick_levels(rows, variant, grid)
    return {"variant": variant, "levels": levels,
            "recipes": {p: {"depth": se.LADDER_DEPTH, "cap": grid[p][levels[p]["level"]]} for p in cp.PHASES}}


def played(row, choice):
    """The row as the chosen recipe and its Simple control played it."""
    level = choice["levels"][row["phase"]]["level"]
    own, control = label(choice["variant"], level), label("control", level)
    keep = {k: v for k, v in row.items() if k not in ("moves", "scores", "telemetry", "reference")}
    return {**keep, "moves": {"human": row["move"], "candidate": row["moves"][own], "control": row["moves"][control]},
            "scores": {k: row["scores"][source] for k, source in (("human", "human"), ("candidate", own))
                       if source in row["scores"]}}


def judge(rows, level):
    stats = {"pooled": se.confirmation_stats(rows, level=level)}
    decision = se.decide(stats["pooled"])
    stats["peak"] = se.peak_decision(decision, rows, level)
    return stats, decision


def crossfit(rows, style, names, grid, level):
    folds = {k: choose([r for r in rows if r["fold"] != k], [r for r in style if r["fold"] != k], names, grid)
             for k in range(CROSSFIT["folds"])}
    final = choose(rows, style, names, grid)
    held, held_decision = judge([played(r, folds[r["fold"]]) for r in rows], level)
    whole, whole_decision = judge([played(r, final) for r in rows], level)
    decision = {"reasons": held_decision["reasons"] + ["FINAL_" + r for r in whole_decision["reasons"]],
                "wide": held_decision["wide"] + ["FINAL_" + r for r in whole_decision["wide"]]}
    outcomes = {held_decision["outcome"], whole_decision["outcome"]}
    decision["outcome"] = next(o for o in ("FAIL", "INCONCLUSIVE", "PRODUCT_PASS") if o in outcomes)
    return {"folds": {str(k): v for k, v in folds.items()}, "final": final, "decision": decision,
            "confirmation": held, "final_check": whole}


# ---------------------------------------------------------------------- run

def load_plan(path):
    plan = se.load_plan(path)
    if plan.get("crossfit_sha256") != CROSSFIT_SHA256:
        raise ValueError("Plan was not frozen with this cross-validation")
    return plan


def profiles_for(spec, simple):
    anchor = base64.b64decode(spec["profile_base64"], validate=True)
    if sha256(anchor).hexdigest() != spec["profile_sha256"]:
        raise ValueError("Profile bytes changed")
    found = rv.profile_variants(anchor, simple, SHARES)
    return {k: found[k] for k in spec["crossfit"]["variants"]}


def stages(args, slug, spec, identity, _used):
    state, prior, own = args.state, se.baseline_record(slug), spec["crossfit"]
    level, grid = CROSSFIT["interval_level_by_attempt"][str(own["attempt"])], own["grid"]
    data, _ = rv.patient(lambda: cp.historical(slug, prior))
    corpus = sha256(data[0]).hexdigest()
    if spec.get("source_sha256") and spec["source_sha256"] != corpus:
        raise ValueError("Historical corpus changed")
    panel = rv.locked(state / "panels.json", identity, lambda: dense_panel(
        slug, [data[0], rv.patient(lambda: serious.pinned_archive(spec["extension"]["source"]))]))
    profiles = profiles_for(spec, (args.rodent / "personalities/simple.txt").read_bytes())
    names = list(profiles)
    middle = {p: {"depth": se.LADDER_DEPTH, "cap": grid[p][len(grid[p]) // 2]} for p in cp.PHASES}

    def ladder(variants):
        caps = [{p: {"depth": se.LADDER_DEPTH, "cap": grid[p][i]} for p in cp.PHASES}
                for i in range(len(grid["opening"]))]
        return {label(v, i): (v, c) for v in [*variants, "control"] for i, c in enumerate(caps)}

    def strength(stage, rows, variants, workers=None):
        cases = ladder(variants)
        return rv.measure(slug, stage, rows, {v: profiles[v] for v in variants}, cases,
                          {k for k, (who, _) in cases.items() if who != "control"}, args, identity,
                          workers=workers, reference=REFERENCE)

    def support(rows):
        return {p: sum(r["phase"] == p for r in rows) for p in cp.PHASES}

    report = {"schema": CROSSFIT["schema"], "slug": slug, "identity": identity, "criterion": se.CRITERION,
              "criterion_sha256": se.CRITERION_SHA256, "crossfit": CROSSFIT, "crossfit_sha256": CROSSFIT_SHA256,
              "attempt": own["attempt"], "extension_source": spec["extension"]["source"], "activation": False,
              "required_practical_review": REVIEW_SCHEMA, "source_sha256": corpus, "panel_sha256": cp.digest(panel),
              "support": support(panel), "peak_support": support([r for r in panel if r["peak"]]),
              "games": len({r["game"] for r in panel}),
              "years": [min(r["year"] for r in panel), max(r["year"] for r in panel)],
              "anchor_profile_sha256": spec["profile_sha256"], "provisional": True,
              "engine_sha256": cp.RODENT_HASHES["rodent"], "stockfish_sha256": cp.STOCKFISH_SHA}
    if args.preflight:
        probe = [next(r for r in panel if r["phase"] == p) for p in cp.PHASES]
        strength("preflight", probe, names, workers=1)
        report["status"] = "PREFLIGHT_PASSED"
        save(state / "preflight.json", report)
        return report

    style = panel
    if len(names) > 1:
        style = rv.measure(slug, "style", panel, profiles, {k: (k, middle) for k in names}, None, args, identity)
    # Only variants that some fold can choose need the expensive reference.
    wanted = [n for n in names if n in {
        pick_variant([r for r in style if r["fold"] != k], names) for k in range(CROSSFIT["folds"])}
        | {pick_variant(style, names)}]
    print("SEQ_VARIANTS", slug, *wanted, flush=True)
    rows = strength("strength", panel, wanted)
    result = rv.locked(state / "selection.json", identity, lambda: crossfit(rows, style, names, grid, level))
    final, decision = result["final"], dict(result["decision"])
    for stats in (result["confirmation"], result["final_check"]):
        rv.bar_weak(stats["pooled"], decision)
    raw = profiles[final["variant"]]
    profile = sha256(raw).hexdigest()
    report.update(
        selection={"folds": result["folds"], "final": final, "grid": grid,
                   "style_match": {n: sum(r["moves"][n] == r["move"] for r in style) / len(style)
                                   for n in names} if len(names) > 1 else None},
        profile_sha256=profile, profile_base64=base64.b64encode(raw).decode(),
        recipe=["Seq" + profile[:16], final["recipes"]], confirmation=result["confirmation"],
        final_check=result["final_check"], decision=decision)
    if decision["outcome"] != "FAIL":
        rv.clock_check(args, slug, prior, data, raw, final["recipes"], identity, report, decision)
    report["status"] = decision["outcome"]
    save(state / "report.json", report)
    return report


def crossfit_plan(revision, folder, runs, grids, variants, base=None):
    """Plan entries for ``runs``; players already frozen in ``base`` stay as they are."""
    players = dict(base or {})
    for slug, run_id in sorted(runs.items()):
        raw = (Path(folder) / slug / "report.json").read_bytes()
        report = json.loads(raw)
        if (report["slug"] != slug or report["schema"] != rv.REVISION["schema"]
                or report["status"] not in ("FAIL", "INCONCLUSIVE") or slug in assets()):
            raise ValueError("Not eligible for the cross-validation: " + slug)
        spec = {k: v for k, v in revision["players"][slug].items() if k != "revision"}
        if base is not None:
            # Later entries start from the profile that the revision chose.
            spec.update(profile_base64=report["profile_base64"], profile_sha256=report["profile_sha256"])
        players[slug] = {**spec, "crossfit": {
            "attempt": report["attempt"] + 1, "previous_status": report["status"], "previous_run": run_id,
            "previous_report_sha256": sha256(raw).hexdigest(), "grid": grids[slug], "variants": variants[slug],
            **({"profile_from_revision": report["selection"]["variant"]} if base is not None else {})}}
    return {"schema": CROSSFIT["schema"] + "-plan", "criterion_sha256": se.CRITERION_SHA256,
            "extension_sha256": se.EXTENSION_SHA256, "crossfit_sha256": CROSSFIT_SHA256,
            "players": dict(sorted(players.items()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--revision", type=Path, default=Path("docs/evidence/strength-equivalence-revision-plan.json"))
    pl.add_argument("--reports", type=Path, required=True, help="Folder with <slug>/report.json")
    pl.add_argument("--settings", type=Path, required=True, help="JSON: player -> run, grid, variants")
    pl.add_argument("--base", type=Path, help="Frozen plan whose players are kept and extended")
    pl.add_argument("--output", type=Path, required=True)
    rv.run_arguments(sub.add_parser("run"))
    args = parser.parse_args()
    if args.action == "plan":
        chosen = cp.load(args.settings)
        runs, grids, variants = ({s: v[k] for s, v in chosen.items()} for k in ("run", "grid", "variants"))
        save(args.output, crossfit_plan(rv.load_plan(args.revision), args.reports, runs, grids, variants,
                                         load_plan(args.base)["players"] if args.base else None))
        return
    try:
        result = rv.run(args, load_plan, stages, CROSSFIT_SHA256)
        print("SEQ_RESULT", args.player, result["status"], flush=True)
    except Paused as exc:
        print("SEQ_PAUSED", args.player, str(exc), flush=True)


if __name__ == "__main__":
    main()
