"""Evidence-bound follow-up: fresh Keres holdout; never activates a motor."""
import argparse
import base64
from collections import defaultdict
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import chess

from . import bilateral_cp as cp
from . import cp_global_policy as policy
from .cp_checkpoints import Checkpoints
from .matches import _open_engine

SCHEMA = "cp-independent-confirmation-v1"
FRESH_LIMIT = 100


def load_report(manifest, slug, report):
    record = cp.load(manifest)["players"][slug]
    if cp.file_hash(report) != record["report_sha256"]:
        raise ValueError("Wave-two report SHA-256 mismatch")
    old = cp.load(report)
    if (old["slug"] != slug or old["recipe"] != record["recipe"]
            or old["profile_sha256"] != record["profile_sha256"]
            or sha256(base64.b64decode(old["profile_base64"], validate=True)).hexdigest()
            != record["profile_sha256"]):
        raise ValueError("Wave-two report binding mismatch")
    return old


def fen_key(row):
    return " ".join(row["fen"].split()[:4])


def pick_fresh(groups, excluded, limit=FRESH_LIMIT):
    games = {r["game"] for r in excluded}
    used = {fen_key(r) for r in excluded}
    panel = []
    for phase in cp.PHASES:
        count = 0
        for row in sorted(groups[phase], key=lambda r: r["id"]):
            key = fen_key(row)
            if row["game"] in games or key in used:
                continue
            panel.append(row)
            used.add(key)
            count += 1
            if count >= limit:
                break
    return panel


def fresh_panel(slug, data, excluded):
    pgn, rows, _, _, surname = data
    start, end = cp.PERIOD[slug]
    eligible = [r for r in rows if str(r["date"]).isdigit()
                and start <= int(r["date"]) <= end]
    seen_games = {r["game"] for r in excluded}
    groups = defaultdict(list)
    for game, row in cp._iter_verified_games(pgn, eligible, surname):
        gid = row["mainline_sha256"]
        if gid in seen_games or cp.partition(slug, gid) != "excluded_test":
            continue
        board = game.board()
        if board.fen() != chess.STARTING_FEN or game.headers.get("Result") not in ("1-0", "0-1", "1/2-1/2"):
            continue
        prefix, choices = [], {}
        for move in game.mainline_moves():
            if board.turn == (row["color"] == "white") and board.ply() >= 16 and board.legal_moves.count() > 1:
                phase = cp.phase(board)
                key = cp.digest([SCHEMA, gid, phase, board.ply()])
                if phase not in choices or key < choices[phase]["id"]:
                    choices[phase] = {"id": key, "game": gid, "phase": phase,
                                      "arm": "excluded_test", "prefix": prefix.copy(),
                                      "fen": board.fen(), "move": move.uci()}
            board.push(move)
            prefix.append(move.uci())
        for phase, item in choices.items():
            groups[phase].append(item)
    return pick_fresh(groups, excluded)


def confirm_keres(root, stockfish, manifest, report, out, checkpoint_dir):
    slug = "keres"
    old = load_report(manifest, slug, report)
    if old["test"] is None or old["test_gate"] != "PHASE_IMBALANCE":
        raise ValueError("Expected the inspected Keres test")
    prior = cp.baseline_inventory().get(slug, {})
    data, _ = cp.historical(slug, prior)
    original, _ = cp.panel(slug, data)
    book, book_info = cp.historical_book(slug, data, prior)
    if (sha256(data[0]).hexdigest() != old["source_sha256"]
            or old["engine_sha256"] != cp.RODENT_HASHES["rodent"]
            or old["stockfish_sha256"] != cp.STOCKFISH_SHA
            or old["book"] != book or old["book_info"] != book_info):
        raise ValueError("Keres source/engine/book binding changed")
    excluded = original["fit"] + original["excluded_test"] + old["coarse_rows"] + old["test_rows"]
    for stage in old["passes"]:
        excluded += stage.get("fine_rows", []) + stage["tune_rows"]
    panel = fresh_panel(slug, data, excluded)
    support = {phase: sum(r["phase"] == phase for r in panel) for phase in cp.PHASES}
    result = {"schema": SCHEMA, "slug": slug, "recipe": old["recipe"],
              "previous_report_sha256": cp.file_hash(report),
              "profile_sha256": old["profile_sha256"], "source_sha256": old["source_sha256"],
              "engine_sha256": old["engine_sha256"], "stockfish_sha256": old["stockfish_sha256"],
              "book_info": book_info, "support": support,
              "panel_sha256": cp.digest(panel),
              "excluded_games": len({r["game"] for r in excluded}),
              "new_games": len({r["game"] for r in panel}),
              "activation": False, "status": "INSUFFICIENT_FRESH_EVIDENCE"}
    if min(support.values()) < cp.MIN_PHASE or result["new_games"] < cp.MIN_GAMES:
        cp.save(out, result)
        print("CP_FRESH", slug, result["status"], support, flush=True)
        return
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        dest = Path(tmp) / "rodent"
        players, baseline = cp.prepare(root, dest, slug, prior)
        recipe = tuple(old["recipe"])
        if sha256(cp.profile_bytes(dest, players[recipe[0]])).hexdigest() != old["profile_sha256"]:
            raise ValueError("Keres frozen recipe mismatch")
        cases = {"baseline": baseline, "candidate": recipe}
        profiles = {k: sha256(cp.profile_bytes(dest, players[v[0]])).hexdigest()
                    for k, v in cases.items()}
        engines = {k: stack.enter_context(_open_engine(dest, dest / "rodent-iv-plain.exe", players[k], book=False))
                   for k in {v[0] for v in cases.values()}}
        ref = cp.reference_engine(stack, stockfish)
        chk = Checkpoints(checkpoint_dir, out.parent / "STOP",
                          [SCHEMA, result["previous_report_sha256"], result["panel_sha256"],
                           cp.file_hash(Path(__file__)), cp.file_hash(Path(cp.__file__)), profiles])
        chk.install_signals()
        measured = chk.measure("fresh-test", ref, engines, cases, panel, profiles)
        test = cp.stats(measured, "candidate", bootstrap=True)
        fit, tune = old["fit"][old["selected"]], old["tune"][old["selected"]]
        global_policy = policy.classify(fit, tune, test)
        gate = cp.gate(test, strict=False)
        passed = (policy.development_ok(fit, tune)
                  and gate in ("EXCELLENT", "COMPATIBLE")
                  and global_policy.get("phase_balance_ok")
                  and abs(global_policy.get("global_delta_cp", float("inf"))) <= policy.GLOBAL_TOLERANCE)
        result.update(test=test, test_rows=measured, fit=fit, tune=tune,
                      global_policy=global_policy, test_gate=gate,
                      status="FRESH_CONFIRMATION_PASSED" if passed else "FRESH_CONFIRMATION_NOT_ESTABLISHED")
    cp.save(out, result)
    print("CP_FRESH", slug, result["status"], test["delta_cp"], gate, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("verify", "keres"))
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--player", required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--rodent", type=Path)
    p.add_argument("--stockfish", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--checkpoint-dir", type=Path)
    a = p.parse_args()
    if a.action == "verify":
        load_report(a.manifest, a.player, a.report)
    else:
        if a.player != "keres" or not all((a.rodent, a.stockfish, a.out, a.checkpoint_dir)):
            p.error("Keres confirmation requires engine paths, output and checkpoints")
        confirm_keres(a.rodent, a.stockfish, a.manifest, a.report, a.out, a.checkpoint_dir)


if __name__ == "__main__":
    main()
