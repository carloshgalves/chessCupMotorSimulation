"""Individual readjustment of pending engines, confirmed on unseen positions.

Every position measured by the extension becomes training data. It chooses the
profile variant that best reproduces the player's own moves and then one search
budget per phase. The recipe is locked before any confirmation position, and
the confirmation contains only positions that no calibration ever measured.
The margins are those of ``strength_equivalence.CRITERION``.
"""
import argparse
import base64
from collections import defaultdict
from contextlib import ExitStack
from hashlib import sha256
import json
from math import exp, log, sqrt
import multiprocessing
from pathlib import Path
import re
import tempfile
import threading
import time

import chess

from . import bilateral_cp as cp, serious_corpus as serious, strength_equivalence as se
from .conversion_policy import SCHEMA as REVIEW_SCHEMA
from .cp_checkpoints import Paused
from .measured_calibration import DurableMeasurements, exclusive, save
from .qualified_runtime import assets

GROUPS = {"mobility": ("OwnMobility", "OppMobility", "Outposts"),
          "attack": ("OwnAttack", "PiecePressure"),
          "structure": ("PawnStructure", "PassedPawns", "Material")}
# Share of the anchor's distance from Simple that each variant keeps, by group.
VARIANTS = {"anchor": (1, 1, 1), "soft": (.5, .5, .5), "strong": (1.25, 1.25, 1.25),
            "no-mobility": (0, 1, 1), "no-attack": (1, 0, 1), "no-structure": (1, 1, 0)}
DEFAULT_REFERENCE = {"depths": list(se.REF_DEPTHS), "cap": se.REFERENCE_NODE_CAP}
# Set by the maintainer's order of 2026-12-25: stricter than the margin of 1.0
# of CRITERION, and only on the weak side.
WEAKEST_PHASE_POINT = -0.5
LEVELS = {"low": 0.25, "mid": 1.0, "high": 4.0}

# Registered on 2026-12-25, before any measurement of this round.
REVISION = {
    "schema": se.SCHEMA + "-revision",
    "base_criterion_sha256": se.CRITERION_SHA256,
    "eligible_when": "pending players whose extension decision was FAIL or INCONCLUSIVE; the maintainer "
                     "ordered this further round on 2026-12-25",
    "training": "every position of the extension panels, all of them already measured",
    "variants": {k: list(v) for k, v in VARIANTS.items()},
    "variant_groups": {k: list(v) for k, v in GROUPS.items()},
    "variant_rule": "highest agreement with the player's moves on the training positions; it replaces the "
                    "anchor only if the paired gain exceeds 1.5 game-clustered standard errors",
    "budget_rule": "per phase, zero crossing of the isotonic human-minus-engine gap at 1/4, 1 and 4 times the "
                   "starting budget (window kept inside 10 thousand to 5 million nodes), interpolated in log nodes; peak positions alone when a phase has enough",
    "training_positions_per_phase": 600,
    "peak_only_from": 150,
    "confirmation": "only positions never measured nor exposed, at least 8 plies from any measured position "
                    "of the same game; peak first and never outnumbered; untouched games before the others",
    "confirmation_positions_per_phase": 900,
    "confirmation_positions_per_phase_per_game": 4,
    "interval_level_by_attempt": {"2": 0.95, "3": 0.9667, "4": 0.975},
    "peak_check": "as in the extension",
    "other_rules": "identical to CRITERION, including style, severe errors, support, coverage and clock games",
}
REVISION_SHA256 = sha256(json.dumps(REVISION, sort_keys=True).encode()).hexdigest()


# -------------------------------------------------------------------- profile

def options(text):
    return dict(re.findall(r"^\s*setoption name (\S+) value (\S+)\s*$", text, re.M))


def profile_variants(raw, simple, table=VARIANTS):
    """Distinct profiles between and just beyond Simple and the anchor."""
    text, base = raw.decode("utf-8-sig"), options(simple.decode("utf-8-sig"))
    own, result = options(text), {"anchor": raw}
    for name, shares in table.items():
        if name == "anchor":
            continue
        changed = text
        for (group, keys), share in zip(GROUPS.items(), shares):
            for key in keys:
                if key not in own or key not in base:
                    continue
                value = max(0, round(int(base[key]) + share * (int(own[key]) - int(base[key]))))
                changed, n = re.subn(rf"(?m)^(\s*setoption name {key} value )\S+", rf"\g<1>{value}", changed)
                if n != 1:
                    raise ValueError("Ambiguous profile option: " + key)
        data = changed.encode()
        if options(changed) not in [options(v.decode("utf-8-sig")) for v in result.values()]:
            result[name] = data
    return result


def choose_variant(rows, names):
    """Paired agreement gain over the anchor, clustered by game."""
    table = {}
    for name in names:
        games = defaultdict(list)
        for r in rows:
            games[r["game"]].append((r["moves"][name] == r["move"]) - (r["moves"]["anchor"] == r["move"]))
        gain = sum(map(sum, games.values())) / len(rows)
        error = sqrt(sum((sum(v) - gain * len(v)) ** 2 for v in games.values())) / len(rows)
        table[name] = {"gain": gain, "standard_error": error,
                       "match": sum(r["moves"][name] == r["move"] for r in rows) / len(rows)}
    best = max(names, key=lambda n: (table[n]["gain"], n == "anchor"))
    if table[best]["gain"] <= 1.5 * table[best]["standard_error"]:
        best = "anchor"
    return best, table


# --------------------------------------------------------------------- budget

def clip(cap):
    cap = min(se.NODE_CEILING, max(se.NODE_FLOOR, cap))
    return int(round(cap, -3)) if cap < 1_000_000 else int(round(cap, -4))


def crossing(points):
    """Budget where a non-decreasing gap reaches zero; ``points`` are (cap, gap)."""
    points = sorted(points)
    gaps = [-v for v in se.isotonic_decreasing([-g for _, g in points])]
    if gaps[0] >= 0:
        return points[0][0], "LOWEST_TESTED"
    if gaps[-1] <= 0:
        return points[-1][0], "HIGHEST_TESTED"
    for (a, _), (b, _), low, high in zip(points, points[1:], gaps, gaps[1:]):
        if low <= 0 <= high and high > low:
            return clip(exp(log(a) + (0 - low) / (high - low) * (log(b) - log(a)))), None
    raise AssertionError("unreachable")


def mean_gap(rows, label):
    values = [r["scores"]["human"]["wp_loss"] - r["scores"][label]["wp_loss"] for r in rows]
    return sum(values) / len(values)


def level_caps(start):
    """Three distinct budgets; the window slides inwards at the runtime limits."""
    centre = {p: min(se.NODE_CEILING / 4, max(se.NODE_FLOOR * 4, start[p])) for p in cp.PHASES}
    return {name: {p: {"depth": se.LADDER_DEPTH, "cap": clip(centre[p] * factor)} for p in cp.PHASES}
            for name, factor in LEVELS.items()}


def choose_budgets(rows, start):
    levels, result = level_caps(start), {}
    for p in cp.PHASES:
        usable = [r for r in rows if r["stable"] and r["phase"] == p]
        peak = [r for r in usable if r["peak"]]
        used = peak if len(peak) >= REVISION["peak_only_from"] else usable
        points = {levels[k][p]["cap"]: mean_gap(used, k) for k in LEVELS}
        cap, bound = crossing(list(points.items()))
        result[p] = {"depth": se.LADDER_DEPTH, "cap": cap, "bound": bound, "positions": len(used),
                     "peak_only": used is peak, "gaps": {str(c): g for c, g in sorted(points.items())}}
    return result


def starting_budgets(report, fit, confirmation):
    """FIT ladder corrected by the gap that the confirmation measured."""
    recipe = report["recipe"]
    caps = {p: recipe[1][p]["cap"] if isinstance(recipe[1], dict) else recipe[2] for p in cp.PHASES}
    first, start, evidence = len(se.DEPTH_LEVELS), {}, {}
    for p in cp.PHASES:
        f = [r for r in fit if r["stable"] and r["phase"] == p]
        c = [r for r in confirmation if r["stable"] and r["phase"] == p]
        ladder = [mean_gap(f, f"L{i:02}") for i in range(first, len(se.LADDER))]
        ladder = [-v for v in se.isotonic_decreasing([-g for g in ladder])]
        nodes = [log(n) for n in se.NODE_LEVELS]
        x = log(caps[p])
        i = max(0, min(len(nodes) - 2, sum(n <= x for n in nodes) - 1))
        at = ladder[i] + (x - nodes[i]) / (nodes[i + 1] - nodes[i]) * (ladder[i + 1] - ladder[i])
        measured = mean_gap(c, "candidate")
        shift = len(c) / (len(c) + len(f)) * (measured - at)
        start[p], bound = crossing([(n, g + shift) for n, g in zip(se.NODE_LEVELS, ladder)])
        evidence[p] = {"previous_cap": caps[p], "confirmation_gap": round(measured, 4),
                       "fit_gap": round(at, 4), "bound": bound}
    return start, evidence


# --------------------------------------------------------------------- panels

def patient(download, waits=(20, 60, 180, 420, 900)):
    """Repeat a pinned download: one busy server must not end a chain of hours."""
    for wait in waits:
        try:
            return download()
        except OSError as exc:  # URLError, HTTPError and timeouts
            print("SEQ_RETRY", wait, exc, flush=True)
            time.sleep(wait)
    return download()


def fresh_panel(slug, sources, used, measured):
    """Unseen positions, peak first, preferring games no calibration touched."""
    period, gap = cp.PERIOD[slug], se.CRITERION["min_ply_gap_within_game_phase"]
    arms = ("fit", "tune", "test")
    games = {a: set(used.get(a, {}).get("games", [])) for a in arms}
    seen = {k for a in arms for k in used.get(a, {}).get("positions", [])}
    plies, touched, tuned = defaultdict(list), set().union(*games.values()), set(games["fit"])
    for r in measured:
        seen.add(se.hashed(se.fen_key(r["fen"])))
        plies[r["game"], r["phase"]].append(r["ply"])
        touched.add(r["game"])
        if r["arm"] == "fit":
            tuned.add(r["game"])
    found = {}
    for pgn in sources:
        for game, meta in serious.serious_games(slug, pgn)[0]:
            gid = meta["mainline_sha256"]
            if gid not in found and gid not in games["test"]:
                found[gid] = (int(meta["date"]), meta["color"], [m.uci() for m in game.mainline_moves()])

    def order(gid):
        return (serious.distance(found[gid][0], period), (gid in touched) + (gid in tuned), gid)

    result = defaultdict(list)
    for gid in sorted(found, key=order):
        year, color, moves = found[gid]
        board, candidates = chess.Board(), defaultdict(list)
        for ply, uci in enumerate(moves):
            if board.turn == (color == "white") and ply >= 16 and board.legal_moves.count() > 1:
                stage = cp.phase(board)
                candidates[stage].append((cp.digest([REVISION["schema"], gid, stage, ply]), ply, board.fen(), uci))
            board.push_uci(uci)
        for stage, rows in candidates.items():
            taken, chosen = list(plies[gid, stage]), 0
            for ident, ply, fen, uci in sorted(rows):
                if chosen == REVISION["confirmation_positions_per_phase_per_game"]:
                    break
                key = se.hashed(se.fen_key(fen))
                if key in seen or any(abs(ply - t) < gap for t in taken):
                    continue
                seen.add(key)
                taken.append(ply)
                chosen += 1
                result[stage].append({
                    "id": ident, "game": gid, "phase": stage, "arm": "fresh", "ply": ply, "prefix": moves[:ply],
                    "fen": fen, "move": uci, "year": year, "peak": serious.distance(year, period) == 0,
                    "tier": order(gid)[1]})
    panel = []
    for p in cp.PHASES:
        rows = result[p]  # already ordered by distance to the peak and tier
        peak = sum(r["peak"] for r in rows)
        panel += rows[:min(REVISION["confirmation_positions_per_phase"], 2 * peak)]
    return panel


def build_panels(slug, data, spec, used):
    sources = [data[0], patient(lambda: serious.pinned_archive(spec["extension"]["source"]))]
    extension = se.select_extension_panels(slug, sources, used)
    if {a: cp.digest(rows) for a, rows in extension.items()} != spec["revision"]["training_panel_sha256"]:
        raise ValueError("The training positions differ from the measured extension panels")
    training = [r for a in ("fit", "tune", "test") for r in extension[a]]
    earlier = [r for rows in se.select_panels(slug, data, used).values() for r in rows]
    fresh = fresh_panel(slug, sources, used, training + earlier)
    known = {se.fen_key(r["fen"]) for r in training + earlier}
    if any(se.fen_key(r["fen"]) in known for r in fresh):
        raise ValueError("A confirmation position was already measured")
    strength = [r for p in cp.PHASES for r in serious.peak_first(
        [x for x in training if x["phase"] == p], REVISION["training_positions_per_phase"], cp.PERIOD[slug])]
    return {"style": training, "strength": strength, "fresh": fresh}


# ---------------------------------------------------------------- measurement

def style_rows(engines, cases, rows):
    result = []
    for row in rows:
        board = cp.board_for(row)
        moves = {}
        for label, (alias, recipes) in cases.items():
            r = recipes[row["phase"]]
            moves[label], _ = cp.engine_move(engines[alias], board, (alias, r["depth"], r["cap"]))
        result.append({**row, "moves": moves})
    return result


def verify_style(rows, expected, cases):
    if len(rows) != len(expected):
        raise ValueError("Style count mismatch")
    for r, e in zip(rows, expected):
        legal = {m.uci() for m in cp.board_for(e).legal_moves}
        if any(r[k] != v for k, v in e.items()) or set(r["moves"]) != set(cases):
            raise ValueError("Style row mismatch")
        if any(m not in legal for m in r["moves"].values()):
            raise ValueError("Illegal recorded choice")


def _worker(job):
    slug, stage, shard, rows, profiles, spec, scored, rodent, stockfish, state, stop_file, identity, reference = job
    chk = DurableMeasurements(Path(state), stop_file, identity)
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        dest = Path(tmp) / "rodent"
        players, _ = cp.prepare(Path(rodent), dest, slug, se.baseline_record(slug))
        aliases = {k: se.install_profile(dest, players, raw, "Seq")[0] for k, raw in sorted(profiles.items())}
        players[se.CONTROL.rodent_alias] = se.CONTROL
        aliases["control"] = se.CONTROL.rodent_alias
        cases = {k: (aliases[who], recipes) for k, (who, recipes) in spec.items()}
        engines = {a: stack.enter_context(cp._open_engine(dest, dest / "rodent-iv-plain.exe", players[a], book=False))
                   for a in sorted({c[0] for c in cases.values()})}
        binding = json.loads(json.dumps(spec))
        hashes = {k: sha256(raw).hexdigest() for k, raw in profiles.items()}
        name = f"{stage}-s{shard}"
        if scored is None:
            return chk.measure(name, None, engines, binding, rows, hashes,
                               measure=lambda r, e, c, pos: style_rows(e, cases, pos),
                               verify=lambda got, want, c: verify_style(got, want, cases))
        ref = cp.reference_engine(stack, Path(stockfish))
        if reference != DEFAULT_REFERENCE:
            binding = {"cases": binding, "reference": reference}
        depths, cap = tuple(reference["depths"]), reference["cap"]
        return chk.measure(name, ref, engines, binding, rows, hashes,
                           measure=lambda r, e, c, pos: se.measure_rows(r, e, cases, pos, scored, depths, cap),
                           verify=lambda got, want, c: se.verify_measured(got, want, cases, scored, depths))


def _safe(job):
    try:
        return _worker(job)
    except Paused:
        return None


def measure(slug, stage, rows, profiles, spec, scored, args, identity, workers=None, reference=None):
    workers = workers or args.workers
    jobs = [(slug, stage, i, rows[i::workers], profiles, spec, scored, str(args.rodent), str(args.stockfish),
             str(args.state), str(args.stop_file) if args.stop_file else None, identity,
             reference or DEFAULT_REFERENCE)
            for i in range(workers) if rows[i::workers]]
    with multiprocessing.get_context("spawn").Pool(len(jobs)) as pool:
        results = pool.map(_safe, jobs)
    if any(r is None for r in results):
        raise Paused(stage)
    merged = {r["id"]: r for shard in results for r in shard}
    return [merged[r["id"]] for r in rows]


# ------------------------------------------------------------------------ run

def load_plan(path):
    plan = se.load_plan(path)
    if plan.get("revision_sha256") != REVISION_SHA256:
        raise ValueError("Plan was not frozen with this revision")
    return plan


def locked(path, identity, compute):
    """Compute one selection step once and bind it to this run."""
    if not path.exists():
        save(path, {"identity": identity, "value": compute()})
    doc = cp.load(path)
    if doc["identity"] != identity:
        raise ValueError("Selection binding mismatch")
    return doc["value"]


def run(args, loader=None, stages=None, seal=REVISION_SHA256, registry=False):
    with exclusive(args.state):
        slug, plan = args.player, (loader or load_plan)(args.plan)
        exclusions = cp.load(args.exclusions)["players"]
        identity = se.identity_for(args, slug, plan, exclusions) + [seal]
        if (args.state / "report.json").exists():
            doc = cp.load(args.state / "report.json")
            if doc["identity"] != identity:
                raise ValueError("Stale report")
            return doc
        if slug in assets() and not registry:
            raise ValueError("Registry engines are never readjusted")
        timer = threading.Timer(args.segment_minutes * 60, lambda: Path(args.stop_file).touch())
        timer.daemon = True
        if args.stop_file:
            timer.start()
        try:
            return (stages or _stages)(args, slug, plan["players"][slug], identity, exclusions.get(slug, {}))
        finally:
            timer.cancel()


def bar_weak(stats, decision):
    """No pass while a phase shows the engine well below the player."""
    weak = ["WEAK_" + p.upper() for p in cp.PHASES if stats["point"]["phase"][p] < WEAKEST_PHASE_POINT]
    decision["weak"] = sorted({*decision.get("weak", []), *weak})
    if weak and decision["outcome"] == "PRODUCT_PASS":
        decision["outcome"] = "INCONCLUSIVE"


def clock_check(args, slug, prior, data, raw, recipes, identity, report, decision):
    chk = DurableMeasurements(args.state, args.stop_file, identity)
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "rodent"
        players, _ = cp.prepare(args.rodent, dest, slug, prior)
        alias, _ = se.install_profile(dest, players, raw, "Seq")
        players[se.CONTROL.rodent_alias] = se.CONTROL
        try:
            book, report["book_info"] = cp.historical_book(slug, data, prior)
        except ValueError as exc:
            book, report["book_info"] = None, {"unavailable": str(exc)}
        games = se.phase_clock_games(chk, dest, players[alias], recipes, book)
    report["clock_games"] = games
    if not all(g["usable"] for g in games):
        decision["reasons"].append("CLOCK_VALIDATION")
        decision["outcome"] = "FAIL"


def _stages(args, slug, spec, identity, used):
    state, prior = args.state, se.baseline_record(slug)
    revision, level = spec["revision"], REVISION["interval_level_by_attempt"][str(spec["revision"]["attempt"])]
    data, _ = patient(lambda: cp.historical(slug, prior))
    corpus = sha256(data[0]).hexdigest()
    if spec.get("source_sha256") and spec["source_sha256"] != corpus:
        raise ValueError("Historical corpus changed")
    panels = locked(state / "panels.json", identity, lambda: build_panels(slug, data, spec, used))
    anchor = base64.b64decode(spec["profile_base64"], validate=True)
    if sha256(anchor).hexdigest() != spec["profile_sha256"]:
        raise ValueError("Profile bytes changed")
    variants = profile_variants(anchor, (args.rodent / "personalities/simple.txt").read_bytes())
    start = revision["start"]
    starting = {p: {"depth": se.LADDER_DEPTH, "cap": start[p]} for p in cp.PHASES}
    fresh = panels["fresh"]
    report = {"schema": REVISION["schema"], "slug": slug, "identity": identity, "criterion": se.CRITERION,
              "criterion_sha256": se.CRITERION_SHA256, "revision": REVISION, "revision_sha256": REVISION_SHA256,
              "attempt": revision["attempt"], "extension_source": spec["extension"]["source"],
              "activation": False, "required_practical_review": REVIEW_SCHEMA, "source_sha256": corpus,
              "panel_sha256": {k: cp.digest(v) for k, v in panels.items()},
              "support": {k: {p: sum(r["phase"] == p for r in v) for p in cp.PHASES} for k, v in panels.items()},
              "peak_support": {p: sum(r["phase"] == p and r["peak"] for r in fresh) for p in cp.PHASES},
              "untouched_games_support": {p: sum(r["phase"] == p and r["tier"] == 0 for r in fresh)
                                          for p in cp.PHASES},
              "years": [min(r["year"] for r in fresh), max(r["year"] for r in fresh)],
              "anchor_profile_sha256": spec["profile_sha256"], "provisional": spec.get("provisional", False),
              "engine_sha256": cp.RODENT_HASHES["rodent"], "stockfish_sha256": cp.STOCKFISH_SHA}
    style_spec = {k: (k, starting) for k in variants}
    level_spec = {k: ("player", v) for k, v in level_caps(start).items()}
    if args.preflight:
        probe = [next(r for r in panels["style"] if r["phase"] == p) for p in cp.PHASES]
        measure(slug, "preflight-style", probe, variants, style_spec, None, args, identity, workers=1)
        measure(slug, "preflight-strength", probe, {"player": anchor}, level_spec, set(level_spec),
                args, identity, workers=1)
        report["status"] = "PREFLIGHT_PASSED"
        save(state / "preflight.json", report)
        return report

    def pick():
        rows = measure(slug, "style", panels["style"], variants, style_spec, None, args, identity)
        best, table = choose_variant(rows, list(variants))
        return {"variant": best, "table": table, "profile_base64": base64.b64encode(variants[best]).decode()}

    style = locked(state / "variant.json", identity, pick)
    raw = base64.b64decode(style["profile_base64"], validate=True)
    if raw != variants[style["variant"]]:
        raise ValueError("Selected profile changed")
    print("SEQ_VARIANT", slug, style["variant"], flush=True)

    budgets = locked(state / "selection.json", identity, lambda: choose_budgets(
        measure(slug, "strength", panels["strength"], {"player": raw}, level_spec, set(level_spec),
                args, identity), start))
    recipes = {p: {"depth": budgets[p]["depth"], "cap": budgets[p]["cap"]} for p in cp.PHASES}
    print("SEQ_LOCKED", slug, json.dumps(recipes, sort_keys=True), flush=True)
    profile = sha256(raw).hexdigest()
    report.update(selection={"variant": style["variant"], "variants": style["table"], "budgets": budgets,
                             "start": start}, profile_sha256=profile, profile_base64=style["profile_base64"],
                  recipe=["Seq" + profile[:16], recipes])

    rows = measure(slug, "confirm", fresh, {"player": raw},
                   {"candidate": ("player", recipes), "control": ("control", recipes)}, {"candidate"},
                   args, identity)
    stats = {"pooled": se.confirmation_stats(rows, level=level)}
    decision = se.decide(stats["pooled"])
    stats["peak"] = se.peak_decision(decision, rows, level)
    report.update(confirmation=stats, decision=decision)
    if decision["outcome"] != "FAIL":
        clock_check(args, slug, prior, data, raw, recipes, identity, report, decision)
    report["status"] = decision["outcome"]
    save(state / "report.json", report)
    return report


def journal(folder, stage):
    rows = []
    for path in sorted(Path(folder).glob(stage + "-s*.jsonl")):
        rows += [json.loads(line)["row"] for line in path.read_text().splitlines()[1:]]
    return rows


def revision_plan(extension, folder, runs):
    players = {}
    for slug, run_id in sorted(runs.items()):
        raw = (Path(folder) / slug / "report.json").read_bytes()
        report = json.loads(raw)
        if report["slug"] != slug or report["status"] not in ("FAIL", "INCONCLUSIVE") or slug in assets():
            raise ValueError("Not eligible for the revision: " + slug)
        start, evidence = starting_budgets(report, journal(Path(folder) / slug, "fit"),
                                           journal(Path(folder) / slug, "confirm"))
        players[slug] = {**extension["players"][slug], "revision": {
            "attempt": report["attempt"] + 1, "previous_status": report["status"], "previous_run": run_id,
            "previous_report_sha256": sha256(raw).hexdigest(), "training_panel_sha256": report["panel_sha256"],
            "start": start, "diagnosis": evidence}}
    return {"schema": REVISION["schema"] + "-plan", "criterion_sha256": se.CRITERION_SHA256,
            "extension_sha256": se.EXTENSION_SHA256, "revision_sha256": REVISION_SHA256, "players": players}


def run_arguments(rn):
    rn.add_argument("--player", required=True)
    for name in ("plan", "exclusions", "state", "rodent"):
        rn.add_argument("--" + name, type=Path, required=True)
    rn.add_argument("--stockfish", type=Path, default=Path("/usr/games/stockfish"))
    rn.add_argument("--stop-file", type=Path)
    rn.add_argument("--segment-minutes", type=float, default=330)
    rn.add_argument("--preflight", action="store_true")
    rn.add_argument("--workers", type=int, default=se.WORKERS, choices=range(1, 17))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--extension", type=Path, default=Path("docs/evidence/strength-equivalence-extension-plan.json"))
    pl.add_argument("--reports", type=Path, required=True, help="Folder with <slug>/report.json and journals")
    pl.add_argument("--run", action="append", required=True, metavar="PLAYER=RUN_ID")
    pl.add_argument("--output", type=Path, required=True)
    run_arguments(sub.add_parser("run"))
    args = parser.parse_args()
    if args.action == "plan":
        runs = {s: int(n) for s, n in (r.split("=") for r in args.run)}
        save(args.output, revision_plan(se.load_plan(args.extension), args.reports, runs))
        return
    try:
        result = run(args)
        print("SEQ_RESULT", args.player, result["status"], flush=True)
    except Paused as exc:
        print("SEQ_PAUSED", args.player, str(exc), flush=True)


if __name__ == "__main__":
    main()
