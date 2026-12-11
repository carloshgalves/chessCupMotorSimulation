"""Fit and audit guarded historical move preferences for Mequinho and Leko."""
import argparse
import base64
from collections import Counter
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
from math import exp
from pathlib import Path
from tempfile import TemporaryDirectory

import chess
import chess.engine

from . import bilateral_cp as cp
from .bilateral_cp_global import SCHEMA as ANCHOR_SCHEMA
from .bilateral_cp_local import tune_panel
from .cp_checkpoints import Checkpoints, Paused
from .matches import _open_engine

SCHEMA = "cp-preference-pilot-v1"
PLAYERS = ("mequinho", "leko")
POLICIES = {"anchor": 0, "generic": 0, "half": .5, "personal": 1, "swapped": 1}
GUARD_CP = 25
POOL_DEPTH = 12
CONFIRM_DEPTH = 16
FEATURES = ("capture", "check", "queen_exchange", "pawn", "advance",
            "centralization", "piece_mobility", "pressure_near_king")


def features(board, move):
    piece = board.piece_type_at(move.from_square)
    capture = board.is_capture(move)
    target = board.piece_type_at(move.to_square)
    gives_check = board.gives_check(move)
    distance = chess.square_rank(move.to_square) - chess.square_rank(move.from_square)
    advance = distance if board.turn else -distance
    def center(square):
        return (7 - abs(chess.square_file(square) - 3.5) -
                abs(chess.square_rank(square) - 3.5)) / 7
    enemy_king = board.king(not board.turn)
    king_pressure = (chess.square_distance(move.from_square, enemy_king) -
                     chess.square_distance(move.to_square, enemy_king)) / 7
    before = len(board.attacks(move.from_square))
    board.push(move)
    try:
        after = len(board.attacks(move.to_square))
    finally:
        board.pop()
    return (int(capture), int(gives_check), int(piece == target == chess.QUEEN),
            int(piece == chess.PAWN), advance / 7,
            center(move.to_square) - center(move.from_square), (after - before) / 27,
            king_pressure)


def feature_rows(board, options):
    return {uci: features(board, chess.Move.from_uci(uci)) for uci in options}


def utility(weights, vector):
    return sum(w * v for w, v in zip(weights, vector, strict=True))


def fit_preferences(rows):
    """L2-regularized conditional logit on competitive choices, one model per phase."""
    weights, support = {}, {}
    for phase in cp.PHASES:
        examples = []
        for row in rows:
            if row["phase"] != phase or row["move"] not in row["options"]:
                continue
            vectors = feature_rows(cp.board_for(row), row["options"])
            examples.append((row["move"], vectors, row["options"]))
        support[phase] = len(examples)
        values = [0.0] * len(FEATURES)
        for _ in range(60 if len(examples) >= 8 else 0):
            gradient = [0.0] * len(values)
            for human, vectors, scores in examples:
                logits = {m: scores[m] / GUARD_CP + utility(values, x)
                          for m, x in vectors.items()}
                peak = max(logits.values())
                masses = {m: exp(v - peak) for m, v in logits.items()}
                total = sum(masses.values())
                for i, value in enumerate(vectors[human]):
                    expected = sum(masses[m] * x[i] for m, x in vectors.items()) / total
                    gradient[i] += value - expected
            values = [w + .25 * (g / len(examples) - .08 * w)
                      for w, g in zip(values, gradient, strict=True)]
        weights[phase] = values
    return weights, support


def choose(options, vectors, anchor, weights, strength):
    if anchor not in options:
        return anchor
    return max(options, key=lambda m: (options[m] / GUARD_CP +
                                       strength * utility(weights, vectors[m]),
                                       m == anchor, m))


def safe_pool(fast, board, anchor):
    infos = fast.analyse(board, chess.engine.Limit(depth=POOL_DEPTH),
                         multipv=min(5, board.legal_moves.count()), game=object())
    options = {}
    for info in infos:
        move = info["pv"][0]
        score = info["score"].pov(board.turn).score()
        if move not in board.legal_moves:
            raise ValueError("Illegal MultiPV result")
        if score is None:
            return {}
        options[move.uci()] = score
    best = max(options.values())
    safe = {m: score - best for m, score in options.items() if best - score <= GUARD_CP}
    return safe if anchor in safe and len(safe) >= 2 else {}


def confirm(fast, board, candidate, anchor):
    def score(uci):
        move = chess.Move.from_uci(uci)
        info = fast.analyse(board, chess.engine.Limit(depth=CONFIRM_DEPTH),
                            root_moves=[move], game=object())
        if info["pv"][0] != move or info["depth"] < CONFIRM_DEPTH:
            raise ValueError("Incomplete forced-root confirmation")
        return info["score"].pov(board.turn).score()
    if candidate == anchor:
        return candidate
    old, new = score(anchor), score(candidate)
    return candidate if old is not None and new is not None and new >= old - GUARD_CP else anchor


def verify_training(rows, expected, _):
    if len(rows) != len(expected):
        raise ValueError("Training checkpoint length mismatch")
    for row, position in zip(rows, expected, strict=True):
        if any(row[k] != v for k, v in position.items()) or position["arm"] != "fit":
            raise ValueError("Training row outside FIT")
        legal = {m.uci() for m in cp.board_for(position).legal_moves}
        scores = row["options"]
        if row["anchor"] not in legal or set(scores) - legal or (scores and (
                row["anchor"] not in scores or not 2 <= len(scores) <= 5 or
                max(scores.values()) != 0 or
                any(type(v) is not int or not -GUARD_CP <= v <= 0 for v in scores.values()))):
            raise ValueError("Invalid guarded training row")


def train_rows(fast, anchor, recipe, positions):
    output = []
    for position in positions:
        board = cp.board_for(position)
        move, _ = cp.engine_move(anchor, board, recipe)
        output.append({**position, "anchor": move, "options": safe_pool(fast, board, move)})
    return output


def evaluate(ref, fast, anchor, recipe, models, labels, positions):
    output = []
    for position in positions:
        board = cp.board_for(position)
        fallback, telemetry = cp.engine_move(anchor, board, recipe)
        options = safe_pool(fast, board, fallback)
        vectors = feature_rows(board, options)
        moves, confirmed = {"human": position["move"]}, {fallback: fallback}
        for label in labels:
            weights = models["swapped" if label == "swapped" else "own"][position["phase"]]
            proposal = fallback if label == "anchor" else choose(
                options, vectors, fallback, weights, POLICIES[label])
            if proposal not in confirmed:
                confirmed[proposal] = confirm(fast, board, proposal, fallback)
            moves[label] = confirmed[proposal]
        history = cp.adaptive_reference(ref, board, moves)
        final = history[-1]
        best = final["evals"][final["ranked"][0]["move"]]
        scores = {label: cp._policy_metric(best, final["evals"][m])
                  for label, m in moves.items()}
        output.append({**position, "moves": moves, "scores": scores, "reference": history,
                       "telemetry": {"anchor": telemetry}, "stable": not final["inconsistent"],
                       "safe_options": options})
    return output


def identity(rows, label):
    # Positions where the historical choice was an available guarded alternative.
    eligible = [r for r in rows if r["move"] in r["safe_options"]]
    return {"available": len(eligible),
            "hits": sum(r["moves"][label] == r["move"] for r in eligible),
            "changed": sum(r["moves"][label] != r["moves"]["anchor"] for r in rows)}


def select_development(rows, stats):
    comparisons = {label: identity(rows, label) for label in POLICIES}
    control_hits = max(comparisons[k]["hits"] for k in ("anchor", "generic", "swapped"))
    eligible = [
        label for label in ("half", "personal")
        if cp.fit_eligible(stats[label]) and comparisons[label]["hits"] > control_hits
        and comparisons[label]["changed"] >= 5
    ]
    def rank(label):
        s = stats[label]
        return (-comparisons[label]["hits"], max(abs(v) for v in s["phase_delta"].values()),
                abs(s["delta_cp"]), POLICIES[label])
    return min(eligible, key=rank, default=None), comparisons


def anchor_report(path, slug):
    report = cp.load(path)
    raw = base64.b64decode(report["profile_base64"], validate=True)
    if (slug not in PLAYERS or report["slug"] != slug or report["schema"] != ANCHOR_SCHEMA
            or report["strategy"] != "individual-sensitivity-v5"
            or report["status"] != "DEVELOPMENT_TARGET_NOT_ESTABLISHED"
            or report["test"] is not None
            or report["engine_sha256"] != cp.RODENT_HASHES["rodent"]
            or report["stockfish_sha256"] != cp.STOCKFISH_SHA
            or sha256(raw).hexdigest() != report["profile_sha256"]):
        raise ValueError("Unexpected V5 anchor report: " + slug)
    _, depth, cap = report["recipe"]
    if not (type(depth) is int and 6 <= depth <= 24 and type(cap) is int and 0 < cap <= cp.CAP):
        raise ValueError("Invalid anchor search limits")
    return report, raw


@contextmanager
def open_anchor(stack, root, dest, slug, prior, report, raw):
    players, baseline = cp.prepare(root, dest, slug, prior)
    alias = cp.safe_alias("CpPref" + report["profile_sha256"][:20])
    filename = alias.lower() + ".txt"
    directory = dest / "personalities"
    ini = directory / "basic.ini"
    if alias in cp.registered_aliases(ini) or (directory / filename).exists():
        raise ValueError("Preference anchor alias collision")
    (directory / filename).write_bytes(raw)
    ini.write_text(cp.add_to_first_set(ini.read_text(), {alias: filename}))
    player = replace(players[baseline[0]], rodent_alias=alias, rodent_file=filename)
    with _open_engine(dest, dest / "rodent-iv-plain.exe", player, book=False) as engine:
        yield engine


def support(rows):
    counts = Counter(row["phase"] for row in rows)
    return {phase: counts[phase] for phase in cp.PHASES}


def without_overlap(rows, held):
    held_games = {r["game"] for r in held}
    held_fens = {" ".join(r["fen"].split()[:4]) for r in held}
    return [r for r in rows if r["game"] not in held_games and
            " ".join(r["fen"].split()[:4]) not in held_fens]


def run(args):
    priors = cp.baseline_inventory()
    reports, source_ids, panels, books = {}, {}, {}, {}
    for slug in PLAYERS:
        path = args.anchors / slug / "results" / "report.json"
        reports[slug] = anchor_report(path, slug)
        data, _ = cp.historical(slug, priors[slug])
        report, _ = reports[slug]
        source_ids[slug] = cp.file_hash(path)
        book, info = cp.historical_book(slug, data, priors[slug])
        if (info != report["book_info"] or book != report["book"] or
                sha256(data[0]).hexdigest() != report["source_sha256"]):
            raise ValueError("V5 anchor corpus or repertoire mismatch: " + slug)
        books[slug] = info
        original, _ = cp.panel(slug, data)
        expanded, _ = cp.panel(slug, data, fit_limit=80)
        panels[slug] = {**original, "tune": tune_panel(slug, data, original),
                        "fit": expanded["fit"]}
    held = [row for p in panels.values() for name in ("tune", "excluded_test") for row in p[name]]
    training = {s: without_overlap(panels[s]["fit"], held) for s in PLAYERS}
    mode = "smoke" if args.smoke else "calibration"
    if args.smoke:
        training = {s: [next(r for r in rows if r["phase"] == p)
                        for p in cp.PHASES] for s, rows in training.items()}
    provenance = {s: {"v5_report_sha256": source_ids[s], "book": books[s],
                      "profile_sha256": reports[s][0]["profile_sha256"],
                      "corpus_sha256": reports[s][0]["source_sha256"],
                      "recipe": reports[s][0]["recipe"]} for s in PLAYERS}
    binding = [SCHEMA, mode, args.player, provenance, cp.RODENT_HASHES, cp.STOCKFISH_SHA,
               cp.file_hash(Path(__file__)), cp.file_hash(Path(cp.__file__))]
    checkpoints = Checkpoints(args.checkpoint_dir, args.stop_file, binding)
    checkpoints.install_signals()
    target = args.player
    other = next(s for s in PLAYERS if s != target)
    models, fit_support = {}, {}
    print("CP_PREFERENCE_FIT_STARTED", target, mode,
          {s: support(p) for s, p in training.items()}, flush=True)
    with TemporaryDirectory() as temporary, ExitStack() as stack:
        fast = cp.reference_engine(stack, args.stockfish)
        reference = cp.reference_engine(stack, args.stockfish)
        engines = {s: stack.enter_context(open_anchor(stack, args.rodent, Path(temporary) / s,
                    s, priors[s], *reports[s])) for s in PLAYERS}
        for slug, label in ((target, "own"), (other, "swapped")):
            recipe = reports[slug][0]["recipe"]
            rows = checkpoints.measure("fit-" + slug, fast, None, {}, training[slug],
                provenance[slug], measure=lambda f, _, __, p: train_rows(f, engines[slug], recipe, p),
                verify=verify_training)
            models[label], fit_support[label] = fit_preferences(rows)
        tune = panels[target]["tune"]
        if args.smoke:
            tune = tune[:1]
        else:
            print("CP_PREFERENCE_TUNE", target, "training_support", fit_support,
                  "tune_support", support(tune), flush=True)
        recipe = reports[target][0]["recipe"]
        def score(f, _, labels, positions):
            return evaluate(f, fast, engines[target], recipe, models, labels, positions)
        rows = checkpoints.measure("tune", reference, None, POLICIES, tune,
                                   provenance, measure=score)
        stats = {label: cp.stats(rows, label, bootstrap=True) for label in POLICIES}
        selected, comparisons = select_development(rows, stats)
        test = None
        supported = all(min(counts.values()) >= 8 for counts in fit_support.values())
        if not supported:
            selected = None
        if selected is not None and not args.smoke:
            labels = {k: POLICIES[k] for k in ("anchor", "generic", selected, "swapped")}
            rows = checkpoints.measure("reserved", reference, None, labels,
                                       panels[target]["excluded_test"], provenance, measure=score)
            test = {k: {"quality": cp.stats(rows, k, bootstrap=True), "identity": identity(rows, k)}
                    for k in labels}
            for item in test.values():
                item["cp_gate"] = cp.gate(item["quality"])
    status = ("SMOKE_OK" if args.smoke else "RESERVED_DIAGNOSTIC_ONLY" if test is not None
              else "PREFERENCE_DEVELOPMENT_TARGET_NOT_ESTABLISHED")
    cp.save(args.out, {"schema": SCHEMA, "slug": target, "status": status, "activation": False,
            "provenance": provenance, "features": FEATURES, "models": models,
            "training_support": fit_support, "fit_panel_support": support(training[target]),
            "tune": stats, "tune_identity": comparisons, "selected": selected, "test": test,
            "test_scope": "EXISTING_RESERVED_DIAGNOSTIC",
            "clock_games": "SEPARATE_CONFIRMATORY_STAGE_REQUIRED"})
    print("CP_PREFERENCE", target, status, "selected", selected, "support", fit_support, flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", choices=PLAYERS, required=True)
    for option in ("anchors", "rodent", "stockfish", "out", "checkpoint-dir"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--stop-file", type=Path)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args(argv)
    try:
        run(args)
    except Paused:
        return 75
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
