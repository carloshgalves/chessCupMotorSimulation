"""Bounded local recovery: exact FIT reuse and at most two development passes."""
import argparse
import base64
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import fcntl
import json
import re
import chess

from . import bilateral_cp as cp
from . import bilateral_cp_recovery as recovery
from . import cp_global_policy as policy
from . import cp_directional as directional
from . import cp_product_policy as product
from .conversion_policy import SCHEMA as REVIEW_SCHEMA
from .cp_checkpoints import Checkpoints, Paused
from . import cp_measure_reuse as reuse
from . import cp_sensitivity as sensitivity
from . import cp_v5 as v5_strategy
from .matches import _open_engine

SCHEMA = "cp-global-recovery-v3"
MAX_NEW_RECIPES = 12
TARGETED_V3 = frozenset(("leko", "carlsen", "bronstein", "pillsbury", "mequinho",
                         "kramnik", "gelfand", "shirov", "chigorin"))
RETRY_WAVE2 = frozenset(("leko", "carlsen", "svidler", "kamsky",
                         "hou-yifan", "kosteniuk", "caruana", "karjakin", "wesley-so"))


def fit_from_artifact(path, slug, data, panels, cases, hashes, book, book_info):
    old = cp.load(path)
    if (old["schema"] != cp.SCHEMA or old["slug"] != slug
            or old["source_sha256"] != sha256(data[0]).hexdigest()
            or old["fit_panel_sha256"] != cp.digest(panels["fit"])
            or old["engine_sha256"] != cp.RODENT_HASHES["rodent"]
            or old["stockfish_sha256"] != cp.STOCKFISH_SHA
            or old["book"] != book or old["book_info"] != book_info):
        raise ValueError("Prior FIT artifact source, engine or book mismatch")
    if old["cases"] != json.loads(json.dumps(cases)) or old["profiles"] != hashes:
        raise ValueError("Prior FIT recipe/profile mismatch")
    rows, summary = old["rows"], old["fit"]
    cp.verify_rows(rows, panels["fit"], cases)
    recomputed = {k: cp.stats(rows, k) for k in cases}
    if recomputed != summary or cp.select(recomputed, strict=old.get("strict", False)) != old["selected"]:
        raise ValueError("Prior FIT statistics or selection mismatch")
    return rows, recomputed


def tune_panel(slug, data, original, excluded=()):
    pgn, rows, _, _, surname = data
    start, end = cp.PERIOD[slug]
    eligible = [r for r in rows if str(r["date"]).isdigit() and start <= int(r["date"]) <= end]
    grouped = defaultdict(list)
    reserved = original["fit"] + original["excluded_test"] + list(excluded)
    used_games = {r["game"] for r in reserved}
    for game, row in cp._iter_verified_games(pgn, eligible, surname):
        gid = row["mainline_sha256"]
        arm = cp.partition(slug, gid)
        if gid in used_games or arm not in ("fit", "tune"):
            continue
        board = game.board()
        if board.fen() != chess.STARTING_FEN or game.headers.get("Result") not in ("1-0", "0-1", "1/2-1/2"):
            continue
        prefix, choices = [], {}
        for move in game.mainline_moves():
            if board.turn == (row["color"] == "white") and board.ply() >= 16 and board.legal_moves.count() > 1:
                stage = cp.phase(board)
                key = ("0" if arm == "tune" else "1") + cp.digest([SCHEMA, gid, stage, board.ply()])
                if stage not in choices or key < choices[stage]["id"]:
                    choices[stage] = {"id": key, "game": gid, "phase": stage, "arm": arm,
                                      "prefix": prefix.copy(), "fen": board.fen(), "move": move.uci()}
            board.push(move)
            prefix.append(move.uci())
        for stage, item in choices.items():
            grouped["tune", stage].append(item)
    return recovery.choose_panels(grouped, reserved)["tune"]


def bounded_fine(coarse, anchor, extra, fit=None, tune=None, measured=(), already=()):
    if fit is not None and tune is not None:
        candidates = directional.probes(coarse[anchor], fit, tune, measured,
                                         sorted(extra), [*coarse.values(), *already],
                                         MAX_NEW_RECIPES)
        return {f"direct-{name}-{depth}-{cap}": (name, depth, cap)
                for name, depth, cap in candidates}
    all_cases = cp.refine_cases(coarse, anchor, extra)
    name, depth, cap = coarse[anchor]
    new = [(k, v) for k, v in all_cases.items() if k not in coarse]
    buckets = [
        [(k, v) for k, v in new if v[0] == name and v[2] == cap],
        [(k, v) for k, v in new if v[0] == name and v[2] != cap],
        [(k, v) for k, v in new if v[0] != name],
    ]
    for bucket in buckets:
        bucket.sort(key=lambda x: (abs(x[1][1]-depth), abs(x[1][2]-cap), x[0]))
    result = {}
    while any(buckets) and len(result) < MAX_NEW_RECIPES:
        for bucket in buckets:
            if bucket and len(result) < MAX_NEW_RECIPES:
                k, v = bucket.pop(0)
                result[k] = v
    return result


def install_retry_profiles(dest, players, baseline, previous):
    """Use the exact previous recipe as an anchor, not phase-dependent search."""
    raw = base64.b64decode(previous["profile_base64"], validate=True)
    if sha256(raw).hexdigest() != previous["profile_sha256"]:
        raise ValueError("Previous selected profile hash mismatch")
    directory = dest / "personalities"
    ini = directory / "basic.ini"
    additions = {}
    seen = set()

    def install(label, content):
        digest = sha256(content).hexdigest()
        if digest in seen:
            return
        seen.add(digest)
        alias = cp.safe_alias("CpRetry" + digest[:20])
        filename = alias.lower() + ".txt"
        path = directory / filename
        if path.exists() and path.read_bytes() != content:
            raise ValueError("Retry profile filename collision")
        path.write_bytes(content)
        players[label] = replace(players[baseline[0]], rodent_alias=alias, rodent_file=filename)
        additions[alias] = filename

    install("retry-anchor", raw)
    original = raw.decode("utf-8-sig")
    # Conservative static evaluation perturbations. Their effect is measured,
    # not assumed; search and book options remain identical to the anchor.
    groups = {"final": ("PassedPawns", "PawnStructure", "Material"),
              "mid": ("OwnAttack", "PiecePressure", "OwnMobility"),
              "open": ("OwnMobility", "PawnShield", "Outposts")}
    for name, keys in groups.items():
        for label, factor in (("down5", .95), ("up5", 1.05), ("down", .90), ("up", 1.10)):
            params = {}
            for key in keys:
                match = re.search(rf"(?m)^setoption name {key} value (-?\d+)[ \t]*$", original)
                if match:
                    value = int(match[1])
                    params[key] = max(0, round(value * factor))
            if params:
                install(f"retry-{name}-{label}", cp.render(original, params).encode("utf-8"))
    # New static, independently varied parameters. No runtime phase switching.
    if previous["slug"] in TARGETED_V3:
        v3 = {"open": (("mobility", ("OwnMobility", "OppMobility"), .15),
                       ("shield", ("PawnShield", "PawnStorm"), .15)),
              "mid": (("pressure", ("PiecePressure",), .15),
                      ("attack", ("OwnAttack",), .15)),
              "final": (("passed", ("PassedPawns",), .15),
                        ("structure", ("PawnStructure",), .15))}
        for group, variants in v3.items():
            for name, keys, fraction in variants:
                for direction, sign in (("down", -1), ("up", 1)):
                    params = {}
                    for key in keys:
                        match = re.search(rf"(?m)^setoption name {key} value (-?\d+)[ \t]*$", original)
                        if match:
                            value = int(match[1])
                            params[key] = max(0, round(value * (1 + sign * fraction)))
                    if params:
                        install(f"retry-{group}-v3-{name}-{direction}",
                                cp.render(original, params).encode("utf-8"))
    registered = cp.registered_aliases(ini)
    if any(alias in registered and registered[alias] != filename
           for alias, filename in additions.items()):
        raise ValueError("Retry alias collision")
    new = {alias: filename for alias, filename in additions.items() if alias not in registered}
    if new:
        ini.write_text(cp.add_to_first_set(ini.read_text(), new), encoding="utf-8")
    for label in players:
        if label.startswith("retry-"):
            cp.validate(dest, players[label], players[label])


def recovery_cases(players, baseline, previous):
    """New fixed recipes around observed gaps, without duplicating prior probes."""
    slug = previous["slug"]
    grids = {
        "chiburdanidze": (("individual", "toward", "away", "restriction"), (15, 16, 17), (1_200_000, 1_800_000)),
        "nepomniachtchi": (("individual", "initiative", "restriction", "toward"), (18, 20, 22), (350_000, 600_000)),
        "vachier-lagrave": (("away", "individual", "initiative", "restriction"), (9, 10, 11), (350_000, 900_000)),
        "kosteniuk": (("individual", "toward", "away", "restriction"), (6, 7, 9), (50_000, 150_000)),
    }
    seen = {tuple(v) for v in previous["coarse_cases"].values()}
    for stage in previous["passes"]:
        seen.update(tuple(v) for v in stage.get("fine_cases", {}).values())
        seen.update(tuple(v) for v in stage["cases"].values())
    result = {"baseline": baseline}
    # The exact selected previous profile is the anchor. A single unchanged
    # control is intentionally retained, never the whole old candidate grid.
    if "retry-anchor" in players and "fit" in previous and "tune" in previous:
        key = previous["selected"]
        old_name, old_depth, old_cap = previous["recipe"]
        anchor = ("retry-anchor", old_depth, old_cap)
        seen.update(("retry-anchor", d, n) for name, d, n in list(seen) if name == old_name)
        if anchor != baseline:
            result["previous-anchor"] = anchor
        observations = []
        for stage in previous["passes"]:
            for label, recipe in stage["cases"].items():
                if recipe[0] == old_name and label in stage["fit"] and label in stage["tune"]:
                    observations.append((("retry-anchor", recipe[1], recipe[2]),
                                         directional.error_signal(stage["fit"][label], stage["tune"][label])))
        alternatives = [k for k in players if k.startswith("retry-") and k != "retry-anchor"]
        if slug in TARGETED_V3:
            candidates = directional.targeted_probes(
                anchor, previous["fit"][key], previous["tune"][key],
                alternatives, [*seen, *result.values()],
                previous.get("mean_development_nodes"), MAX_NEW_RECIPES)
        else:
            candidates = directional.probes(anchor, previous["fit"][key], previous["tune"][key],
                                             observations, alternatives,
                                             [*seen, *result.values()], MAX_NEW_RECIPES)
        for name, d, n in candidates:
            result[f"retry-{name}-{d}-{n}"] = (name, d, n)
        if len(result) < 2:
            raise ValueError("No new recovery recipes")
        return result, seen
    if slug in RETRY_WAVE2:
        old_name, depth, cap = previous["recipe"]
        if "retry-anchor" not in players:
            raise ValueError("Exact recovery anchor missing")
        seen.update(("retry-anchor", d, n) for name, d, n in list(seen) if name == old_name)
        def node(value):
            return max(50_000, min(cp.CAP, round(value / 5_000) * 5_000))
        probes = [("retry-anchor", depth, node(cap * .85)),
                  ("retry-anchor", max(6, depth - 1), cap),
                  ("retry-anchor", min(24, depth + 1), cap),
                  ("retry-anchor", depth, node(cap * 1.10))]
        for name in ("retry-final-down", "retry-final-up", "retry-mid-down", "retry-mid-up"):
            if name in players:
                probes += [(name, depth, cap), (name, depth, node(cap * .90))]
        for name, d, n in probes:
            recipe = (name, d, n)
            if recipe not in seen and recipe not in result.values():
                result[f"{name}-{d}-{n}"] = recipe
        if len(result) < 2:
            raise ValueError("No new recovery recipes")
        return result, seen
    names, depths, caps = grids[slug]
    # Round-robin styles; use twelve distinct combinations in pass one.
    for i, depth in enumerate(depths):
        for j, name in enumerate(names):
            recipe = (name, depth, caps[(i+j) % len(caps)])
            if name in players and recipe not in seen:
                result[f"retry-{name}-{depth}-{recipe[2]}"] = recipe
    if len(result) < 2:
        raise ValueError("No new recovery recipes")
    return result, seen


def needs_refinement(prior_refined, fit, tune, key):
    return not prior_refined and not policy.development_target(fit[key], tune[key])


def in_band(fit, tune, key):
    return policy.development_ok(fit[key], tune[key])


def run(slug, root, stockfish, out, checkpoint_dir, stop_file, prior_fit=None, retry_report=None):
    if slug in cp.assets():
        raise ValueError("Frozen product asset; do not recalibrate")
    if slug in recovery.verify_locks():
        raise ValueError("Retained active baseline")
    prior = cp.baseline_inventory().get(slug, {})
    data, _ = cp.historical(slug, prior)
    original, _ = cp.panel(slug, data)
    tune = tune_panel(slug, data, original)
    v4 = slug in sensitivity.PLAYERS and retry_report is not None
    v5 = v4 and slug in v5_strategy.PLAYERS
    extra_panel = (sensitivity.sample(tune_panel(slug, data, original, excluded=tune))
                   if v4 and slug in sensitivity.SUPPLEMENT else [])
    extra_support = {p: sum(r["phase"] == p for r in extra_panel) for p in cp.PHASES}
    if min(extra_support.values()) < 8:
        extra_panel = []
    source_sha = sha256(data[0]).hexdigest()
    previous = cp.load(retry_report) if retry_report else None
    if previous is not None and (prior_fit or previous.get("schema") != SCHEMA
            or previous.get("slug") != slug or previous.get("source_sha256") != source_sha
            or previous.get("engine_sha256") != cp.RODENT_HASHES["rodent"]
            or previous.get("stockfish_sha256") != cp.STOCKFISH_SHA
            or previous.get("status") not in ("DEVELOPMENT_TARGET_NOT_ESTABLISHED", "FRESH_VALIDATION_REQUIRED")):
        raise ValueError("Recovery report identity mismatch")
    if previous is not None:
        key = previous["selected"]
        if product.assess(previous["fit"][key], previous["tune"][key], previous.get("test"))["eligible"]:
            raise ValueError("Previous recipe already meets numerical product criteria")
    counts = {name: {phase: sum(r["phase"] == phase for r in panel) for phase in cp.PHASES}
              for name, panel in (("fit", original["fit"]), ("tune", tune))}
    if any(n < product.MIN_PHASE for cells in counts.values() for n in cells.values()):
        cp.save(out, {"schema": SCHEMA, "slug": slug, "source_sha256": source_sha,
                      "status": "INSUFFICIENT_DEVELOPMENT_EVIDENCE", "support": counts,
                      "attempts": 0, "activation": False})
        print("CP_LOCAL", slug, "INSUFFICIENT_DEVELOPMENT_EVIDENCE", counts, flush=True)
        return
    histories = []
    if v4:
        for path in sorted(retry_report.parent.glob("history-*.json")):
            report = cp.load(path)
            if any(report[k] != previous[k] for k in ("slug", "source_sha256", "engine_sha256",
                                                      "stockfish_sha256", "book", "book_info")):
                raise ValueError("V4 historical identity mismatch")
            raw = base64.b64decode(report["profile_base64"], validate=True)
            if sha256(raw).hexdigest() != report["profile_sha256"]:
                raise ValueError("V4 historical profile mismatch")
            histories.append((path, report))
    identity = [SCHEMA, slug, source_sha, cp.RODENT_HASHES, cp.STOCKFISH_SHA,
                cp.file_hash(Path(__file__)), cp.file_hash(Path(cp.__file__)),
                cp.file_hash(Path(recovery.__file__)), cp.file_hash(Path(policy.__file__)),
                cp.file_hash(Path(__file__).with_name("cp_checkpoints.py")),
                cp.file_hash(Path(directional.__file__)), cp.file_hash(Path(product.__file__)),
                cp.file_hash(Path(reuse.__file__)), cp.file_hash(Path(sensitivity.__file__)),
                cp.file_hash(Path(v5_strategy.__file__)),
                [cp.file_hash(path) for path, _ in histories],
                cp.file_hash(prior_fit) if prior_fit else None,
                cp.file_hash(retry_report) if retry_report else None]
    chk = Checkpoints(checkpoint_dir, stop_file, identity)
    chk.install_signals()
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        dest = Path(tmp) / "rodent"
        players, baseline = cp.prepare(root, dest, slug, prior)
        coarse = cp.recipes(players, baseline)
        previously_seen = set()
        v5_screened = set()
        v5_inventory = []
        v5_exhausted = False
        if previous is not None:
            install_retry_profiles(dest, players, baseline, previous)
            if v5:
                key = previous["selected"]
                anchor = ("retry-anchor", *previous["recipe"][1:])
                known = set().union(*(v5_strategy.measured_identities(r) for r in
                                      [previous, *(r for _, r in histories)]))
                fresh, metadata = v5_strategy.install(dest, players, anchor, slug,
                    previous["fit"][key], previous["tune"][key],
                    previous.get("mean_development_nodes"), known, v5_screened, 1)
                coarse = {"baseline": baseline, "previous-anchor": anchor, **fresh}
                if not fresh:
                    raise ValueError("V5 initial exploration exhausted; no repeat authorized")
            elif v4:
                key = previous["selected"]
                anchor = ("retry-anchor", *previous["recipe"][1:])
                known = set().union(*(sensitivity.known_recipes(r) for r in
                                      [previous, *(r for _, r in histories)]))
                variants = sensitivity.install_profiles(dest, players, anchor[0], slug, "v4a")
                known.add(sensitivity.identity(dest, players, baseline))
                proposals = sensitivity.proposals(dest, players, anchor,
                    previous["fit"][key], previous["tune"][key], variants, known,
                    previous.get("mean_development_nodes"), MAX_NEW_RECIPES)
                coarse = {"baseline": baseline, "previous-anchor": anchor}
                coarse.update({f"v4-{i}": r for i, r in enumerate(proposals)})
            else:
                coarse, previously_seen = recovery_cases(players, baseline, previous)
        book, book_info = cp.historical_book(slug, data, prior)
        if previous is not None and (previous.get("book") != book or previous.get("book_info") != book_info):
            raise ValueError("Recovery repertoire changed")
        def profiles(cases):
            return {k: sha256(cp.profile_bytes(dest, players[v[0]])).hexdigest() for k, v in cases.items()}
        engines = {}
        cache = reuse.MoveCache()
        if previous is not None:
            reuse.seed_previous(cache, previous, original["fit"], tune)
        for _, history in histories:
            reuse.seed_previous(cache, history, original["fit"], tune)
        ref = cp.reference_engine(stack, stockfish)
        def measure(stage, cases, panel):
            for name in sorted({v[0] for v in cases.values()} - set(engines)):
                engines[name] = stack.enter_context(_open_engine(
                    dest, dest / "rodent-iv-plain.exe", players[name], book=False))
            hashes = profiles(cases)
            if stage == "reserved":
                return chk.measure(stage, ref, engines, cases, panel, hashes)
            def cached_measure(reference, active, recipes, rows):
                return cache.measure(reference, active, recipes, rows, hashes)
            rows = chk.measure(stage, ref, engines, cases, panel, hashes, measure=cached_measure)
            cache.ingest(rows, panel, cases, hashes)
            return rows

        prior_refined = False
        initial_cases = coarse
        screening_audit = []
        if v4:
            pilot = measure("sensitivity1", coarse, sensitivity.sample(original["fit"]))
            if v5:
                v5_screened.update((m["profile_sha256"], m["depth"], m["nodes"]) for m in metadata.values())
                coarse, audit = v5_strategy.pilot_screen(coarse, pilot, fresh, limit=8)
                v5_inventory.append({"pass": 1, "recipes": metadata})
            else:
                coarse, audit = sensitivity.screen(coarse, pilot, limit=8)
            screening_audit.append(audit)
            initial_cases = coarse
        if prior_fit:
            old = cp.load(prior_fit)
            if old.get("refinement"):
                stage = old["refinement"]
                extra = cp.intermediate_profiles(dest, players, baseline, coarse[stage["anchor"]][0])
                players.update(extra)
                initial_cases = cp.recipe_inventory(old, coarse, original, extra)
                prior_refined = True
            coarse_rows, coarse_stats = fit_from_artifact(
                prior_fit, slug, data, original, initial_cases, profiles(initial_cases), book, book_info)
        else:
            coarse_rows = measure("coarse-fit", coarse, original["fit"])
            coarse_stats = {k: cp.stats(coarse_rows, k) for k in coarse}
        finalists = (v5_strategy.full_shortlist(coarse_stats, initial_cases, fresh, limit=8)
                     if v5 else policy.shortlist(coarse_stats, initial_cases, limit=8))
        fit_stats = {k: coarse_stats[k] for k in finalists}
        tune_rows = measure("pass1-tune", finalists, tune)
        tune_stats = {k: cp.stats(tune_rows, k) for k in finalists}
        costs = {k: policy.measured_cost(coarse_rows + tune_rows, k) for k in finalists}
        robust = slug in TARGETED_V3
        supplement_stats = {}
        if extra_panel:
            extra_rows = measure("pass1-supplement", finalists, extra_panel)
            supplement_stats = {k: cp.stats(extra_rows, k) for k in finalists}
        selected = (sensitivity.select(fit_stats, tune_stats, finalists, costs, supplement_stats)
                    if v4 else policy.select(fit_stats, tune_stats, finalists, costs, robust=robust))
        passes = [{"cases": finalists, "fit": fit_stats, "tune": tune_stats,
                   "tune_rows": tune_rows, "selected": selected, "mean_nodes": costs,
                   "supplement": supplement_stats}]
        if v5:
            for k, m in metadata.items():
                m.update(screened=True, full_fit=k in initial_cases, full_tune=k in finalists)
                if m["full_fit"] and m["full_tune"]:
                    known.add((m["profile_sha256"], m["depth"], m["nodes"]))
        inspected = previous is not None and (previous.get("test") is not None
                                             or previous.get("test_scope") == "REUSED_RESERVED_DIAGNOSTIC")
        if needs_refinement(prior_refined, fit_stats, tune_stats, selected) or (robust and inspected and not prior_refined):
            extra = cp.intermediate_profiles(dest, players, baseline, finalists[selected][0])
            players.update(extra)
            observed = [(finalists[k], directional.error_signal(fit_stats[k], tune_stats[k]))
                        for k in finalists]
            if v5:
                anchor = finalists[selected]
                fresh, metadata = v5_strategy.install(dest, players, anchor, slug, fit_stats[selected],
                    tune_stats[selected], costs[selected], known, v5_screened, 2)
                fine = {**finalists, **fresh}
                if fresh:
                    pilot = measure("sensitivity2", fine, sensitivity.sample(original["fit"]))
                    v5_screened.update((m["profile_sha256"], m["depth"], m["nodes"]) for m in metadata.values())
                    fine, audit = v5_strategy.pilot_screen(fine, pilot, fresh, retain=(selected,), limit=10)
                    screening_audit.append(audit)
                    v5_inventory.append({"pass": 2, "recipes": metadata})
                else:
                    v5_exhausted = True
                    print("CP_V5_EXHAUSTED", slug, "no distinct second-pass recipes", flush=True)
            elif v4:
                anchor = finalists[selected]
                variants = sensitivity.install_profiles(dest, players, anchor[0], slug, "v4b")
                proposals = sensitivity.proposals(dest, players, anchor, fit_stats[selected],
                    tune_stats[selected], variants, known, costs[selected], MAX_NEW_RECIPES)
                fine = {**finalists, **{f"v4-fine-{i}": r for i, r in enumerate(proposals)}}
                pilot = measure("sensitivity2", fine, sensitivity.sample(original["fit"]))
                fine, audit = sensitivity.screen(fine, pilot, retain=(selected,), limit=10)
                screening_audit.append(audit)
            elif robust:
                proposals = directional.targeted_probes(
                    finalists[selected], fit_stats[selected], tune_stats[selected],
                    [k for k in players if "-v3-" in k] + list(extra),
                    [*initial_cases.values(), *previously_seen], costs[selected], MAX_NEW_RECIPES)
                fine = {**finalists, **{f"v3-{n}-{d}-{c}": (n, d, c) for n, d, c in proposals}}
            else:
                fine = {**finalists, **bounded_fine(initial_cases, selected, extra,
                                                    fit_stats[selected], tune_stats[selected],
                                                    observed, previously_seen)}
            if not v5_exhausted:
                fine_rows = measure("pass2-fit", fine, original["fit"])
                screening = {k: cp.stats(fine_rows, k) for k in fine}
                finalists = (v5_strategy.full_shortlist(screening, fine, fresh, retain=(selected,), limit=8)
                             if v5 else policy.shortlist(screening, fine, limit=8, retain=(selected,)))
                fit_stats = {k: screening[k] for k in finalists}
                tune_rows = measure("pass2-tune", finalists, tune)
                tune_stats = {k: cp.stats(tune_rows, k) for k in finalists}
                costs = {k: policy.measured_cost(fine_rows + tune_rows, k) for k in finalists}
                supplement_stats = {}
                if extra_panel:
                    extra_rows = measure("pass2-supplement", finalists, extra_panel)
                    supplement_stats = {k: cp.stats(extra_rows, k) for k in finalists}
                selected = (sensitivity.select(fit_stats, tune_stats, finalists, costs, supplement_stats)
                            if v4 else policy.select(fit_stats, tune_stats, finalists, costs, robust=robust))
                passes.append({"cases": finalists, "fit": fit_stats, "tune": tune_stats,
                               "fine_cases": fine, "fine_rows": fine_rows,
                               "tune_rows": tune_rows, "selected": selected, "mean_nodes": costs,
                               "supplement": supplement_stats})
                if v5:
                    for k, m in metadata.items():
                        m.update(screened=True, full_fit=k in fine, full_tune=k in finalists)
                        if m["full_fit"] and m["full_tune"]:
                            known.add((m["profile_sha256"], m["depth"], m["nodes"]))
        recipe = finalists[selected]
        dev_ok = in_band(fit_stats, tune_stats, selected)
        # Do not spend reserved CPU on development failures. Prior TEST evidence
        # stays archived; it must never be used for tuning.
        test_rows = []
        test = test_base = None
        if dev_ok:
            test_rows = measure("reserved", {"baseline": baseline, "candidate": recipe}, original["excluded_test"])
            test = cp.stats(test_rows, "candidate", bootstrap=True)
            test_base = cp.stats(test_rows, "baseline", bootstrap=True)
        profile = cp.profile_bytes(dest, players[recipe[0]])
        report = {"schema": SCHEMA, "slug": slug, "selected": selected, "recipe": recipe,
                  "baseline_recipe": baseline, "source_sha256": source_sha,
                  "engine_sha256": cp.RODENT_HASHES["rodent"], "stockfish_sha256": cp.STOCKFISH_SHA,
                  "coarse_cases": initial_cases, "coarse_rows": coarse_rows, "passes": passes,
                  "reused_refined_fit": prior_refined,
                  "retry_report_sha256": cp.file_hash(retry_report) if retry_report else None,
                  "prior_fit_sha256": cp.file_hash(prior_fit) if prior_fit else None,
                  "fit": fit_stats, "tune": tune_stats, "test": test, "test_baseline": test_base,
                  "test_rows": test_rows, "test_gate": cp.gate(test, strict=False) if test else "NOT_RUN_DEVELOPMENT_FAILED",
                  "profile_sha256": sha256(profile).hexdigest(),
                  "profile_base64": base64.b64encode(profile).decode(),
                  "alias": players[recipe[0]].rodent_alias, "book": book, "book_info": book_info,
                  "global_policy": policy.classify(fit_stats[selected], tune_stats[selected], test),
                  "required_practical_review": REVIEW_SCHEMA,
                  "product_assessment": product.assess(fit_stats[selected], tune_stats[selected], test),
                  "test_scope": ("REUSED_RESERVED_DIAGNOSTIC"
                                 if previous is not None and (previous.get("test") is not None
                                                              or previous.get("test_scope") == "REUSED_RESERVED_DIAGNOSTIC")
                                 else "RESERVED"),
                  "strategy": ("individual-sensitivity-v5" if v5 else
                               "behavioral-sensitivity-v4" if v4 else
                               "phase-directed-effective-search-v3" if robust else "phase-directed-move-reuse-v2"),
                  "sensitivity": screening_audit, "supplement_support": extra_support,
                  "development_inventory": v5_inventory, "exploration_exhausted": v5_exhausted,
                  "supplement_used": bool(extra_panel),
                  "history_report_sha256": [cp.file_hash(path) for path, _ in histories],
                  "profile_inventory": {k: profiles({k: v})[k] for k, v in finalists.items()},
                  "development_move_cache": {"hits": cache.hits, "misses": cache.misses,
                                             "conflicts": len(cache.conflicts)},
                  "mean_development_nodes": costs[selected],
                  "attempts": 2 if prior_refined else len(passes), "activation": False,
                  "status": "FRESH_VALIDATION_REQUIRED" if dev_ok else "DEVELOPMENT_TARGET_NOT_ESTABLISHED"}
        cp.save(out, report)
        print("CP_LOCAL", slug, "attempts", report["attempts"], "FIT", fit_stats[selected]["delta_cp"],
              "TUNE", tune_stats[selected]["delta_cp"], "TEST", test["delta_cp"] if test else None,
              report["status"], report["test_gate"], flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--player", required=True)
    p.add_argument("--rodent", type=Path, required=True)
    p.add_argument("--stockfish", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--checkpoint-dir", type=Path, required=True)
    p.add_argument("--stop-file", type=Path, required=True)
    p.add_argument("--prior-fit", type=Path)
    p.add_argument("--retry-report", type=Path)
    a = p.parse_args()
    a.checkpoint_dir.mkdir(parents=True, exist_ok=True)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with (a.checkpoint_dir / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if a.out.exists():
            raise ValueError("Existing report; do not overwrite evidence")
        try:
            run(a.player, a.rodent, a.stockfish, a.out, a.checkpoint_dir, a.stop_file, a.prior_fit, a.retry_report)
        except Paused:
            raise SystemExit(75) from None


if __name__ == "__main__":
    main()
