"""Independent, resumable UCI play from fixed FIT boards. Never activates assets."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from io import StringIO
from math import exp
from pathlib import Path
import shutil
import tempfile
import time
from zipfile import ZipFile
import json

import chess
import chess.engine
import chess.pgn

from . import bilateral_cp as cp
from . import qualified_runtime as runtime
from .catalog import find_player, load_roster
from .conversion_policy import BASELINE, PANEL_SIZE, SCHEMA, digest, summarize
from .cp_checkpoints import Checkpoints
from .measured_calibration import exclusive

SIMPLE = cp.Player(0, "Simple", "control-simple", "control", "Simple", "simple.txt")
CONTROL = (16, 5_000_000)


def panel_from_artifacts(root):
    panel = []
    for src in BASELINE["sources"]:
        with ZipFile(root / (str(src["artifact_id"]) + ".zip")) as archive:
            raw = archive.read(src["path"])
        if sha256(raw).hexdigest() != src["report_sha256"]:
            raise ValueError("Wrong source report")
        doc = json.loads(raw)
        row, = [r for r in doc["coarse_rows"] if r["id"] == src["position_id"]]
        ref = row["reference"][-1]
        best = ref["ranked"][0]
        if (doc["stockfish_sha256"] != cp.STOCKFISH_SHA or doc["slug"] != src["slug"]
                or doc["source_sha256"] != src["source_sha256"] or row["arm"] != "fit"
                or row["game"] != src["game"] or cp.partition(src["slug"], row["game"]) != "fit"
                or not row["stable"] or ref["inconsistent"] or best["cp"] != src["ranked_cp"]
                or ref["evals"][best["move"]]["cp"] != src["cp"] or ref["depth"] != src["depth"]):
            raise ValueError("Invalid FIT reference")
        panel.append(dict(src, fen=cp.board_for(row).fen()))
    validate_panel(panel)
    return panel


def validate_panel(panel):
    if (len(panel) != PANEL_SIZE or len({p["game"] for p in panel}) != PANEL_SIZE
            or len({" ".join(p["fen"].split()[:4]) for p in panel}) != PANEL_SIZE):
        raise ValueError("Missing or repeated historical starts")
    for p in panel:
        b = chess.Board(p["fen"])
        if (not b.is_valid() or b.is_game_over(claim_draw=True) or b.legal_moves.count() < 2
                or cp.phase(b) != p["phase"] or p["depth"] < 24
                or not 150 <= abs(p["cp"]) <= 300 or not 150 <= abs(p["ranked_cp"]) <= 300
                or p["ranked_cp"] * p["cp"] <= 0 or p["white_adv"] != (b.turn == (p["cp"] > 0))):
            raise ValueError("Unverified advantage or phase")
    if digest(panel) != BASELINE["panel_sha256"]:
        raise ValueError("Panel digest mismatch")


def replay(text, start, focal_white):
    stream = StringIO(text)
    game = chess.pgn.read_game(stream)
    if (game is None or game.errors or game.board().fen() != start or chess.pgn.read_game(stream)):
        raise ValueError("Wrong or malformed review PGN")
    board = game.board()
    for move in game.mainline_moves():
        if board.is_game_over(claim_draw=True) or move not in board.legal_moves:
            raise ValueError("Game continued after terminal state")
        board.push(move)
    outcome = board.outcome(claim_draw=True)
    if outcome is None or outcome.result() != game.headers["Result"]:
        raise ValueError("Incomplete game or wrong result")
    if outcome.winner is None:
        return "draw"
    return "win" if outcome.winner == focal_white else "loss"


def budget(limits, board):
    """Depth and node cap of the reviewed profile, honoring per-phase recipes."""
    if len(limits) == 1:
        chosen = limits[0][cp.phase(board)]
        return chosen["depth"], chosen["cap"]
    return limits


def valid_limits(limits):
    if len(limits) == 1:
        return runtime.asset_phase_recipes({"phase_recipes": limits[0]}) is not None
    return (len(limits) == 2 and all(type(x) is int for x in limits)
            and 1 <= limits[0] <= 24 and 10000 <= limits[1] <= 5000000)


def play(root, focal, limits, fen, focal_white, probe=False):
    white, black = (focal, SIMPLE) if focal_white else (SIMPLE, focal)
    exe, paths = cp.validate(root, white, black)
    if (cp.file_hash(exe) != cp.RODENT_HASHES["rodent"]
            or cp.file_hash(paths[SIMPLE.slug]) != cp.RODENT_HASHES["simple"]):
        raise ValueError("Unpinned engine or control")
    board = chess.Board(fen)
    game = chess.pgn.Game()
    game.setup(board)
    game.headers.update(Event=SCHEMA, White=white.name, Black=black.name, TimeControl="-")
    node = game
    with ExitStack() as stack:
        engines = {color: stack.enter_context(cp._open_engine(root, exe, player, book=False))
                   for color, player in [(True, white), (False, black)]}
        while not (outcome := board.outcome(claim_draw=True)):
            depth, cap = budget(limits, board) if board.turn == focal_white else CONTROL
            move = engines[board.turn].play(board, chess.engine.Limit(depth=depth, nodes=cap)).move
            if move not in board.legal_moves:
                raise ValueError("Illegal UCI reply")
            node = node.add_variation(move)
            board.push(move)
            if probe and node.parent is not game:
                return str(game)
    game.headers.update(Result=outcome.result(), Termination=outcome.termination.name)
    return str(game)


def install(root, slug, spec):
    if spec is None:
        players, _, depths, res = runtime.resolve_bundle(root, [slug])
        return players[slug], (depths[slug], runtime.asset_node_cap(runtime.assets()[slug])), res["profile_sha256"][slug]
    profile = base64.b64decode(spec["profile_base64"], validate=True)
    h = sha256(profile).hexdigest()
    if h != spec["profile_sha256"]:
        raise ValueError("Profile binding changed")
    alias = "Cnv" + h[:20]
    name = alias.lower() + ".txt"
    folder = root / "personalities"
    (folder / name).write_bytes(profile)
    ini = folder / "basic.ini"
    ini.write_text(cp.add_to_first_set(ini.read_text(), {alias: name}))
    if "anchor" in spec:
        limits = (spec["anchor"]["depth"], round(exp(spec["anchor"]["log_node_cap"])))
    else:
        limits = tuple(spec["recipe"][1:])
    if not valid_limits(limits):
        raise ValueError("Invalid search limits")
    return replace(find_player(slug), rodent_alias=alias, rodent_file=name), limits, h


def review_task(bundle, state, panel, slug, kind, spec, index):
    folder = state / kind / slug
    with exclusive(folder), tempfile.TemporaryDirectory() as tmp:
        root = bundle
        if spec is not None:
            root = Path(tmp) / "rodent"
            shutil.copytree(bundle, root)
        focal, limits, profile = install(root, slug, spec)
        _, paths = cp.validate(root, focal, SIMPLE)
        if cp.file_hash(root / "rodent-iv-plain.exe") != cp.RODENT_HASHES["rodent"]:
            raise ValueError("Wrong executable")
        if cp.file_hash(paths[slug]) != profile or cp.file_hash(paths[SIMPLE.slug]) != cp.RODENT_HASHES["simple"]:
            raise ValueError("Wrong installed profiles")
        identity = dict(schema=SCHEMA, slug=slug, kind=kind, profile_sha256=profile,
                        limits=list(limits), panel_sha256=digest(panel), control=list(CONTROL),
                        engine_sha256=cp.RODENT_HASHES["rodent"], simple_sha256=cp.RODENT_HASHES["simple"],
                        source_sha256=digest(spec if spec else runtime.assets()[slug]),
                        implementation=cp.file_hash(Path(__file__)))
        checkpoint = Checkpoints(folder, None, identity)
        records = []
        evidence = []
        for i, point in enumerate(panel):
            for role in ("conversion", "defense"):
                white = point["white_adv"] == (role == "conversion")
                binding = digest([identity, i, role, white])
                path = folder / f"{i:02}-{role}.json"
                if not path.exists():
                    if i != index:
                        continue
                    text = play(root, focal, limits, point["fen"], white)
                    replay(text, point["fen"], white)
                    checkpoint.write(path, {"binding": binding, "pgn": text, "hash": digest([binding, text])})
                doc = cp.load(path)
                if doc["binding"] != binding or digest([binding, doc["pgn"]]) != doc["hash"]:
                    raise ValueError("Wrong review binding")
                result = replay(doc["pgn"], point["fen"], white)
                records.append((i, role, result))
                evidence.append({"index": i, "role": role, "result": result, "hash": doc["hash"]})
                if i == index:
                    print("REVIEW_GAME", kind, slug, i, role, result, flush=True)
                if i == index and (not (folder / "report.json").exists() or len(records) > len(cp.load(folder / "report.json")["evidence"])):
                    checkpoint.write(folder / "report.json", {**identity, **summarize(records),
                                                              "evidence": evidence})
        report = {**identity, **summarize(records), "evidence": evidence}
        checkpoint.write(folder / "report.json", report)
        return report


def candidates(plan, queue):
    registry = runtime.assets()
    if plan["frozen_registry_sha256"] != digest(registry):
        raise ValueError("Frozen registry differs from the response plan")
    if set(plan["players"]) != {p.slug for p in load_roster()} - registry.keys():
        raise ValueError("Incomplete response plan")
    jobs = {(slug, "frozen"): None for slug in registry}
    for slug, spec in plan["players"].items():
        jobs[slug, "anchor"] = spec
        path = queue / "run" / slug / "report.json"
        if path.is_file():
            report = cp.load(path)
            if report.get("profile_base64") and report.get("recipe"):
                proof = cp.load(queue / "preflight" / slug / "preflight.json")
                if (report["slug"] != slug or report["identity"] != proof["identity"]
                        or report["identity"][2] != digest(plan) or proof["status"] != "PREFLIGHT_PASSED"
                        or report["engine_sha256"] != cp.RODENT_HASHES["rodent"]):
                    raise ValueError("Unverified selected candidate")
                jobs[slug, "candidate"] = {k: report[k] for k in ("profile_base64", "profile_sha256", "recipe")}
    return jobs


def run(args):
    panel = panel_from_artifacts(args.artifacts)
    if args.candidate:
        report = cp.load(args.candidate)
        slug = find_player(report["slug"]).slug
        spec = {key: report[key] for key in ("profile_base64", "profile_sha256", "recipe")}
        with exclusive(args.state):
            for index in range(PANEL_SIZE)[args.shard::args.shards]:
                review_task(args.bundle, args.state, panel, slug, "candidate", spec, index)
        return
    plan = cp.load(args.plan)
    first = ["fischer", "kasparov", "carlsen", "aronian", "bronstein", "caruana", "chigorin"]
    with exclusive(args.state), ThreadPoolExecutor(max_workers=args.workers) as pool:
        writer = Checkpoints(args.state, None, SCHEMA)
        jobs = candidates(plan, args.queue)
        progress = {key: 0 for key in jobs}
        errors = {}
        while True:
            jobs = candidates(plan, args.queue)
            for key in jobs:
                progress.setdefault(key, 0)
            writer.write(args.state / "cohort.json", {"schema": SCHEMA, "panel_sha256": digest(panel),
                         "activation": False, "players": [
                             {"slug": s, "kind": k, "pairs": progress[s, k],
                              "error": errors.get((s, k))} for s, k in jobs]})
            available = [key for key in jobs if progress[key] < PANEL_SIZE and key not in errors]
            if not available:
                if errors:
                    raise RuntimeError(str(errors))
                if not args.watch:
                    return
                time.sleep(120)
                continue
            available.sort(key=lambda k: (progress[k], k[1] != "candidate",
                                          first.index(k[0]) if k[0] in first else len(first), k[0]))
            tasks = {key: pool.submit(review_task, args.bundle, args.state, panel, *key,
                                      jobs[key], progress[key]) for key in available[:args.workers]}
            for key, task in tasks.items():
                try:
                    result = task.result()
                    progress[key] = sum(1 for i in range(PANEL_SIZE)
                                        if sum(r["index"] == i for r in result["evidence"]) == 2)
                except Exception as exc:
                    errors[key] = str(exc)
                    print("REVIEW_ERROR", key, str(exc), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("artifacts", "bundle", "state"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--queue", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--shards", type=int, default=1, help="split a candidate's panel over processes")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.shard < args.shards <= PANEL_SIZE:
        parser.error("Invalid shard")
    if not args.candidate and not (args.plan and args.queue):
        parser.error("Provide a candidate or both a plan and a queue")
    run(args)
