"""Run one resumable historical calibration, independently of its runner mate."""
import argparse
import base64
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import chess

from . import bilateral_cp as cp
from . import bilateral_cp_global as recovery
from . import cp_global_policy as policy
from . import cp_measure_reuse as reuse
from . import cp_product_policy as product
from .conversion_policy import SCHEMA as REVIEW_SCHEMA
from . import cp_sensitivity as sensitivity
from . import cp_v5 as v5
from . import roster_strategy as plan
from .cp_checkpoints import Checkpoints, Paused
from .cp_preference_pilot import support, without_overlap
from .matches import _play_one
from .supplemental_corpus_search import context_excluded


def previous_report(slug, spec, directory):
    anchor = spec["anchor"]
    if not anchor:
        return None
    path = directory / f"prior-{slug}.json"
    if not path.exists():
        repo = os.environ["GITHUB_REPOSITORY"]
        blob = subprocess.check_output(["gh", "api", f"repos/{repo}/actions/artifacts/{anchor['artifact']}/zip"])
        if sha256(blob).hexdigest() != anchor["zip_sha256"]:
            raise ValueError("Anchor archive digest mismatch")
        with ZipFile(BytesIO(blob)) as archive:
            raw = archive.read(anchor["path"])
        path.write_bytes(raw)
    if cp.file_hash(path) != anchor["report_sha256"]:
        raise ValueError("Anchor report digest mismatch")
    report = cp.load(path)
    if (report["slug"] != slug or report["schema"] != recovery.SCHEMA
            or report["engine_sha256"] != cp.RODENT_HASHES["rodent"]
            or report["stockfish_sha256"] != cp.STOCKFISH_SHA
            or report["recipe"] != anchor["recipe"] or report["profile_sha256"] != anchor["profile_sha256"]
            or report["mean_development_nodes"] != spec["mean_nodes"]):
        raise ValueError("Wrong historical calibration")
    key = report["selected"]
    for arm in ("fit", "tune"):
        panel = report[arm][key]
        if spec["development"][arm] != {"delta": round(panel["delta_cp"], 4), "phase": panel["phase_delta"]}:
            raise ValueError("Development summary changed")
    if spec["family"] == "search" and spec["direction"] != plan.search_sign(
            report["fit"][key], report["tune"][key]):
        raise ValueError("Search sign disagrees with evidence")
    return report


def prepare_panels(slug, prior, spec, previous):
    data, _ = cp.historical(slug, prior)
    source_sha = sha256(data[0]).hexdigest()
    if slug == "philidor":
        clean = [r for g, r in cp._iter_verified_games(data[0], data[1], data[4])
                 if not context_excluded(g)]
        data = (data[0], clean, *data[2:])
    original, _ = cp.panel(slug, data)
    tune = recovery.tune_panel(slug, data, original)
    extra = []
    if spec["family"] == "stratified" or slug in sensitivity.SUPPLEMENT:
        pool = recovery.tune_panel(slug, data, original, excluded=tune)
        extra = plan.stratify(pool)
    arms = {**original, "tune": tune, "supplement": extra}
    used = []
    for rows in arms.values():
        if len(without_overlap(rows, used)) != len(rows):
            raise ValueError("Shared position or trajectory")
        used.extend(rows)
    counts = {k: support(rows) for k, rows in arms.items()}
    if spec["family"] != "limited" and min(n for a in ("fit", "tune")
                                           for n in counts[a].values()) < product.MIN_PHASE:
        raise ValueError("Insufficient development coverage")
    # FIT for Philidor has no two-color repertoire after context filtering.
    book, info = (None, {"reason": "INSUFFICIENT_COLOR_SUPPORT"}) if slug == "philidor" else (
        cp.historical_book(slug, data, prior))
    if previous and (source_sha != previous["source_sha256"]
                     or book != previous["book"] or info != previous["book_info"]):
        raise ValueError("Historical input changed")
    return arms, {"source_sha256": source_sha, "support": counts, "book": book, "book_info": info,
                  "panel_sha256": {k: cp.digest(rows) for k, rows in arms.items()}}


def practical(chk, dest, player, recipe, book, *, smoke=False):
    simple = cp.Player(0, "Simple", "control-simple", "control", "Simple", "simple.txt")
    exe, paths = cp.validate(dest, player, simple)
    hashes = {"exe": cp.file_hash(exe), **{k: cp.file_hash(v) for k, v in paths.items()}}
    results = []
    for num, depth in enumerate((10, 10, 16, 16), 1):
        if chk.stopped():
            raise Paused("games")
        path = chk.directory / f"game-{num}.json"
        binding = cp.digest([chk.identity, hashes, recipe, num, depth, smoke])
        if path.exists():
            doc = cp.load(path)
            if doc["binding"] != binding:
                raise ValueError("Mismatched game checkpoint")
        else:
            white, black = (player, simple) if num % 2 else (simple, player)
            game, meta = _play_one(dest, exe, white, black, None, None, 2 if smoke else 400,
                                   num, hashes, clock=(600, 2), use_books=False,
                                   historical_openings={player.slug: book} if book else None,
                                   stop_check=chk.stopped, max_wall_seconds=2100,
                                   node_cap=recipe[2], product_depths={player.slug: recipe[1], simple.slug: depth})
            if meta["termination"] == "OperatorStop":
                raise Paused("games")
            game.headers.update(Event="Experimental roster calibration", ProtocolSHA256=binding)
            meta["usable"] = meta["status"] == "COMPLETED" and meta["termination"] != "TimeForfeit"
            doc = {"binding": binding, "pgn": str(game), "meta": meta}
            chk.write(path, doc)
        results.append(doc["meta"])
        if smoke:
            if results[-1]["plies"] != 2:
                raise ValueError("Game smoke failed")
            break
    return results


def run(args, dest, stack):
    slug = args.player
    spec = plan.manifest()["players"][slug]
    if spec["family"] == "preference":
        raise ValueError("Use dedicated preference pilot")
    print("PREPARE", slug, spec["family"], spec["phase"], flush=True)
    prior = cp.baseline_inventory()[slug]
    previous = previous_report(slug, spec, args.anchors)
    arms, evidence = prepare_panels(slug, prior, spec, previous)
    players, baseline = cp.prepare(args.rodent, dest, slug, prior)
    cache = reuse.MoveCache()
    controls = {"baseline": baseline}
    seen = {sensitivity.identity(dest, players, baseline)}
    selected = "baseline"
    if previous:
        recovery.install_retry_profiles(dest, players, baseline, previous)
        reuse.seed_previous(cache, previous, arms["fit"], arms["tune"])
        seen.update(v5.measured_identities(previous))
        selected = "previous-anchor"
        controls[selected] = ("retry-anchor", *previous["recipe"][1:])
    ref = cp.reference_engine(stack, args.stockfish)
    revision = os.environ.get("GITHUB_SHA", cp.file_hash(Path(__file__)))
    identity = [revision, slug, spec, evidence["source_sha256"], evidence["panel_sha256"],
                cp.RODENT_HASHES, cp.STOCKFISH_SHA, args.smoke]
    chk = Checkpoints(args.state, args.stop_file, identity)
    chk.install_signals()
    report = dict(evidence, slug=slug, strategy=spec, revision=revision, activation=False,
                  engine_sha256=cp.RODENT_HASHES["rodent"], stockfish_sha256=cp.STOCKFISH_SHA,
                  passes=[], provisional=spec["family"] == "limited")
    engines = {}

    def measure(stage, cases, panel):
        for name in sorted({r[0] for r in cases.values()} - engines.keys()):
            engines[name] = stack.enter_context(cp._open_engine(
                dest, dest / "rodent-iv-plain.exe", players[name], book=False))
        hashes = {k: sensitivity.identity(dest, players, r)[0] for k, r in cases.items()}
        print("MEASURE", slug, stage, len(cases), len(panel), flush=True)
        if stage == "reserved":
            return chk.measure(stage, ref, engines, cases, panel, hashes)
        def cached(reference, active, recipes, rows):
            return cache.measure(reference, active, recipes, rows, hashes)
        rows = chk.measure(stage, ref, engines, cases, panel, hashes, measure=cached)
        cache.ingest(rows, panel, cases, hashes)
        return rows

    effective, sign = spec.get("mean_nodes"), spec["direction"]
    for stage in (1, 2):
        anchor = controls[selected]
        raw = cp.profile_bytes(dest, players[anchor[0]])
        recipes = plan.proposals(spec, raw, *anchor[1:], seen, stage, effective, sign)
        fresh, inventory = v5.install_recipes(dest, players, anchor, recipes, stage)
        seen.update(v5.identity(blob, d, n) for _, blob, d, n in recipes)
        cases = {**controls, **fresh}
        if args.smoke:
            pos = next(r for r in arms["fit"] if r["phase"] == spec["phase"])
            board = cp.board_for(pos)
            moves = {}
            for k, recipe in cases.items():
                with cp._open_engine(dest, dest / "rodent-iv-plain.exe", players[recipe[0]], book=False) as e:
                    moves[k] = cp.engine_move(e, board, recipe)[0]
            if ref.play(board, chess.engine.Limit(depth=8)).move not in board.legal_moves:
                raise ValueError("Reference smoke failed")
            plan.style([{**pos, "moves": {**moves, "human": pos["move"]}}], cases, spec["phase"])
            probe = next(iter(fresh.values()))
            practical(chk, dest, players[probe[0]], probe, evidence["book"], smoke=True)
            print("PREFLIGHT_OK", slug, spec["family"], len(fresh), evidence["support"], flush=True)
            cp.save(args.state / "smoke.json", {"slug": slug, "revision": revision, "inventory": inventory,
                                                "support": evidence["support"], "moves": moves})
            return

        pilot = measure(f"pilot{stage}", cases, sensitivity.sample(arms["fit"], 8))
        screened, audit = v5.pilot_screen(cases, pilot, fresh, retain=(selected,), limit=8)
        fit_rows = measure(f"fit{stage}", screened, arms["fit"])
        fit = {k: cp.stats(fit_rows, k) for k in screened}
        finalists = v5.full_shortlist(fit, screened, fresh, retain=(selected,), limit=6)
        tune_rows = measure(f"tune{stage}", finalists, arms["tune"])
        tune = {k: cp.stats(tune_rows, k) for k in finalists}
        costs = {k: policy.measured_cost(fit_rows + tune_rows, k) for k in finalists}
        extra = {}
        if min(evidence["support"]["supplement"].values()) >= product.MIN_PHASE:
            supplement = measure(f"supplement{stage}", finalists, arms["supplement"])
            extra = {k: cp.stats(supplement, k) for k in finalists}
        elif spec["family"] == "stratified":
            # Sensitivity check within TUNE only. Never count it as fresh evidence.
            balanced = plan.stratify(tune_rows)
            extra = {k: cp.stats(balanced, k) for k in finalists}
            report["supplement_scope"] = "TUNE_SUBSET"
        style = plan.style(tune_rows, finalists, spec["phase"])
        penalty = {k: min(.20, v["distance"]) for k, v in style.items() if v["distance"] is not None}
        selected = sensitivity.select(fit, tune, finalists, costs, extra, style_penalty=penalty)
        recipe = finalists[selected]
        profile = cp.profile_bytes(dest, players[recipe[0]])
        report["passes"].append(dict(inventory=inventory, audit=audit, screened=screened,
                                     cases=finalists, fit=fit, tune=tune, style=style, mean_nodes=costs,
                                     supplement=extra, selected=selected))
        report.update(selected=selected, recipe=recipe, profile_sha256=sha256(profile).hexdigest(),
                      profile_base64=base64.b64encode(profile).decode())
        chk.write(args.state / f"selection-{stage}.json", report)
        print("SELECTED", slug, stage, selected, recipe, flush=True)
        if stage == 2 or spec["family"] == "limited" or policy.development_target(fit[selected], tune[selected]):
            break
        controls[selected] = recipe
        effective = costs[selected]
        sign = plan.search_sign(fit[selected], tune[selected])

    f, t = fit[selected], tune[selected]
    report["games"] = practical(chk, dest, players[recipe[0]], recipe, evidence["book"])
    test = None
    report["test_scope"] = "NOT_RUN"
    if slug != "philidor" and policy.development_ok(f, t):
        rows = measure("reserved", {"baseline": baseline, "candidate": recipe}, arms["excluded_test"])
        test = cp.stats(rows, "candidate", bootstrap=True)
        report.update(test_scope="RESERVED_DIAGNOSTIC", test_gate=cp.gate(test),
                      test_baseline=cp.stats(rows, "baseline", bootstrap=True),
                      test_style=plan.style(rows, ["baseline", "candidate"], spec["phase"]))
    report.update(required_practical_review=REVIEW_SCHEMA, test=test, product_assessment=product.assess(f, t, test))
    chk.write(args.state / "report.json", report)
    print("FINISHED", slug, report["product_assessment"], flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--player", required=True)
    parser.add_argument("--rodent", type=Path, required=True)
    parser.add_argument("--stockfish", type=Path, default=Path("/usr/games/stockfish"))
    parser.add_argument("--anchors", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--stop-file", type=Path)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    args.anchors.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        try:
            run(args, Path(tmp) / "rodent", stack)
        except Paused as exc:
            print("PAUSED", args.player, exc, flush=True)


if __name__ == "__main__":
    main()
