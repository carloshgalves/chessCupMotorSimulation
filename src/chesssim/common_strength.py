"""Common strength test: every engine plays the same games against the same rivals.

The strength criterion compares an engine with its own player only. This test
puts all engines on one scale. It never activates, approves or rejects an asset.
"""
import argparse
import base64
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import random
import shutil
from tempfile import TemporaryDirectory
import time

import chess
import chess.engine
import chess.pgn

from . import bilateral_cp as cp
from .catalog import find_player
from .conversion_review import SIMPLE, budget, replay, valid_limits

SCHEMA = "chesscup-common-strength-v1"
RIVALS = {"light": (24, 400_000), "heavy": (24, 3_000_000)}
BOOTSTRAP = 2000
LEVEL = 0.99
MIN_RATING_GAP = 50
MAX_YEARS_APART = 20


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def start_board(line):
    board = chess.Board()
    for san in line.split():
        board.push_san(san)
    return board


def validate_plan(plan):
    boards = [start_board(line) for line in plan["openings"]]
    if plan["schema"] != SCHEMA or len({b.epd() for b in boards}) != len(boards) or len(boards) < 2:
        raise ValueError("Invalid or repeated openings")
    if any(b.is_game_over(claim_draw=True) or b.turn != chess.WHITE for b in boards):
        raise ValueError("Openings must leave White to move")
    for slug, spec in plan["players"].items():
        find_player(slug)
        if set(spec) != {"run", "artifact", "report_sha256"}:
            raise ValueError("Incomplete source: " + slug)
    return boards


def schedule(plan):
    """Every opening with both colours against both rivals."""
    return [(i, rival, white) for i in range(len(plan["openings"]))
            for rival in RIVALS for white in (True, False)]


def candidate(path, slug, expected):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("Report digest mismatch: " + slug)
    report = json.loads(raw)
    profile = base64.b64decode(report["profile_base64"], validate=True)
    limits = report["recipe"][1:]
    if (report["slug"] != slug or sha256(profile).hexdigest() != report["profile_sha256"]
            or report["engine_sha256"] != cp.RODENT_HASHES["rodent"] or not valid_limits(limits)):
        raise ValueError("Invalid candidate: " + slug)
    return profile, limits, report["profile_sha256"]


def install(root, slug, profile):
    alias = "Com" + sha256(profile).hexdigest()[:20]
    name = alias.lower() + ".txt"
    folder = root / "personalities"
    (folder / name).write_bytes(profile)
    ini = folder / "basic.ini"
    ini.write_text(cp.add_to_first_set(ini.read_text(), {alias: name}))
    return replace(find_player(slug), rodent_alias=alias, rodent_file=name)


def play(root, focal, limits, start, rival, focal_white):
    white, black = (focal, SIMPLE) if focal_white else (SIMPLE, focal)
    exe, paths = cp.validate(root, white, black)
    if (cp.file_hash(exe) != cp.RODENT_HASHES["rodent"]
            or cp.file_hash(paths[SIMPLE.slug]) != cp.RODENT_HASHES["simple"]):
        raise ValueError("Unpinned engine or rival")
    board = start.copy(stack=False)
    game = chess.pgn.Game()
    game.setup(board)
    game.headers.update(Event=SCHEMA, White=white.name, Black=black.name, TimeControl="-")
    node = game
    with ExitStack() as stack:
        engines = {color: stack.enter_context(cp._open_engine(root, exe, player, book=False))
                   for color, player in ((True, white), (False, black))}
        while not (outcome := board.outcome(claim_draw=True)):
            depth, cap = budget(limits, board) if board.turn == focal_white else RIVALS[rival]
            move = engines[board.turn].play(board, chess.engine.Limit(depth=depth, nodes=cap)).move
            if move not in board.legal_moves:
                raise ValueError("Illegal UCI reply")
            node = node.add_variation(move)
            board.push(move)
    game.headers.update(Result=outcome.result(), Termination=outcome.termination.name)
    return str(game)


def identity(plan, slug, limits, profile_sha):
    return digest([SCHEMA, slug, limits, profile_sha, plan["openings"], RIVALS,
                   cp.RODENT_HASHES["rodent"], cp.RODENT_HASHES["simple"]])


def run(plan, slug, report, bundle, state, shard=0, shards=1, minutes=330, games=None):
    boards = validate_plan(plan)
    profile, limits, profile_sha = candidate(report, slug, plan["players"][slug]["report_sha256"])
    bound = identity(plan, slug, limits, profile_sha)
    folder = Path(state) / slug
    folder.mkdir(parents=True, exist_ok=True)
    stop = time.monotonic() + minutes * 60
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "rodent"
        shutil.copytree(bundle, root)
        focal = install(root, slug, profile)
        for i, rival, white in schedule(plan)[shard::shards][:games]:
            path = folder / f"{i:02}-{rival}-{'white' if white else 'black'}.json"
            if path.exists():
                continue
            if time.monotonic() > stop:
                print("COMMON_PAUSED", slug, flush=True)
                return
            began = time.monotonic()
            text = play(root, focal, limits, boards[i], rival, white)
            result = replay(text, boards[i].fen(), white)
            cp.atomic_json(path, {"identity": bound, "pgn": text, "result": result})
            print("COMMON_GAME", slug, i, rival, white, result, round(time.monotonic() - began), flush=True)


def collect(plan, slug, report, state):
    """Replay every stored game; return one score per opening and rival."""
    boards = validate_plan(plan)
    _, limits, profile_sha = candidate(report, slug, plan["players"][slug]["report_sha256"])
    bound = identity(plan, slug, limits, profile_sha)
    scores = {rival: [0.0] * len(boards) for rival in RIVALS}
    for i, rival, white in schedule(plan):
        path = Path(state) / slug / f"{i:02}-{rival}-{'white' if white else 'black'}.json"
        if not path.exists():
            return None
        doc = json.loads(path.read_text())
        result = replay(doc["pgn"], boards[i].fen(), white)
        if doc["identity"] != bound or doc["result"] != result:
            raise ValueError("Wrong game binding: " + str(path))
        scores[rival][i] += {"win": 1, "draw": 0.5, "loss": 0}[result]
    return scores


def expected(elo):
    return 1 / (1 + 10 ** (-elo / 400))


def solve(score, gap):
    """Elo over the light rival that gives this mean score against both rivals."""
    low, high = -1500.0, 1500.0
    for _ in range(40):
        middle = (low + high) / 2
        if (expected(middle) + expected(middle - gap)) / 2 < score:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def fit_gap(means):
    """Rating gap between the rivals, shared by every engine."""
    low, high = -400.0, 1200.0
    for _ in range(40):
        gap = (low + high) / 2
        predicted = sum(expected(solve((a + b) / 2, gap)) - expected(solve((a + b) / 2, gap) - gap)
                        for a, b in means)
        if predicted < sum(a - b for a, b in means):
            low = gap
        else:
            high = gap
    return (low + high) / 2


def comparable(a, b):
    return (a["rating"] - b["rating"] >= MIN_RATING_GAP
            and abs(a["year"] - b["year"]) <= MAX_YEARS_APART)


def summarize(scores, ratings, seed=1):
    """Shared scale, paired bootstrap over openings and order against peak ratings."""
    slugs = sorted(scores)
    count = len(next(iter(scores.values()))["light"])
    games = 4 * count

    def mean(slug, rival, picks):
        return sum(scores[slug][rival][i] for i in picks) / (2 * len(picks))

    def elo(slug, picks, gap):
        value = (mean(slug, "light", picks) + mean(slug, "heavy", picks)) / 2
        return solve(min(max(value, 0.5 / games), 1 - 0.5 / games), gap)

    everything = range(count)
    gap = fit_gap([(mean(s, "light", everything), mean(s, "heavy", everything)) for s in slugs])
    rng = random.Random(seed)
    draws = [rng.choices(everything, k=count) for _ in range(BOOTSTRAP)]
    sampled = {s: [elo(s, picks, gap) for picks in draws] for s in slugs}

    def interval(values):
        values = sorted(values)
        cut = int((1 - LEVEL) / 2 * len(values))
        return [round(values[cut]), round(values[-cut - 1])]

    point = {s: elo(s, everything, gap) for s in slugs}
    table = [{"slug": s, "elo": round(point[s]), "interval": interval(sampled[s]),
              "light": round(mean(s, "light", everything), 4),
              "heavy": round(mean(s, "heavy", everything), 4), "rating": ratings.get(s)}
             for s in sorted(slugs, key=lambda s: -point[s])]
    pairs = []
    for a in slugs:
        for b in slugs:
            if a in ratings and b in ratings and comparable(ratings[a], ratings[b]):
                limits = interval([x - y for x, y in zip(sampled[a], sampled[b])])
                pairs.append({"stronger": a, "weaker": b, "measured": round(point[a] - point[b]),
                              "interval": limits, "inverted": limits[1] < 0,
                              "history": ratings[a]["rating"] - ratings[b]["rating"]})
    return {"schema": SCHEMA, "activation": False, "status": "REQUIRES_HUMAN_REVIEW",
            "games_per_engine": games, "rival_gap": round(gap), "level": LEVEL, "table": table,
            "pairs": pairs, "inversions": [p for p in pairs if p["inverted"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "report"))
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--candidates", type=Path, required=True, help="<slug>/report.json per engine")
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--slug")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--minutes", type=float, default=330)
    parser.add_argument("--games", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    if args.command == "run":
        run(plan, args.slug, args.candidates / args.slug / "report.json", args.bundle, args.state,
            args.shard, args.shards, args.minutes, args.games)
        return
    scores, missing = {}, []
    for slug in plan["players"]:
        path = args.candidates / slug / "report.json"
        found = collect(plan, slug, path, args.state) if path.exists() else None
        if found is None:
            missing.append(slug)
        else:
            scores[slug] = found
    if not scores:
        raise SystemExit("No complete engine")
    result = {**summarize(scores, plan["ratings"]), "missing": missing}
    cp.atomic_json(args.output, result)
    for row in result["table"]:
        print(row["slug"], row["elo"], row["interval"], row["light"], row["heavy"])
    print("INVERSIONS", result["inversions"], "MISSING", missing)


if __name__ == "__main__":
    main()
