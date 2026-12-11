"""Compare historical source candidates with the current pinned corpus, without exporting PGNs."""
import argparse
import json
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

import chess
import chess.pgn

from . import bilateral_cp as cp
from .game_diversity import mainline_identity
from .historical_real_corpus import _decode_pgn, _played_year
from .real_training_cohorts import _target_color
from .roster_product_wave import source

MORPHY_ARCHIVE = "https://timkr.home.xs4all.nl/ChessTutor/morphy.zip"
CLASSIC = "https://classicchess.com/api/v1"
MAX_BYTES = 4 * 1024 * 1024
UNSUITABLE = ("analyse", "analysis", "back game", "blindfold", "composition", "handicap",
              "odds", "postal", "problem", "simul", "study", "correspondence")


def source_urls(slug):
    if slug == "morphy":
        first, last = cp.PERIOD[slug]
        master = tuple(f"{CLASSIC}/games/export/?" + urlencode({
            "q": f"Paul Morphy {year}", "format": "pgn",
        }) for year in range(first, last + 1))
        return (MORPHY_ARCHIVE, *master)
    if slug == "philidor":
        return (f"{CLASSIC}/games/export/?" + urlencode({"q": "Philidor", "format": "pgn"}),)
    first, last = cp.PERIOD[slug]
    return tuple(f"{CLASSIC}/public/games/export/?" + urlencode({
        "archive_player": "paul-keres", "since": start,
        "until": min(start + 3, last), "format": "pgn",
    }) for start in range(first, last + 1, 4))


def download(url):
    with urlopen(Request(url, headers={"User-Agent": "ChessSimHistoricalAudit/1.0"}), timeout=20) as response:
        target = urlsplit(response.url)
        if target.scheme != "https" or target.hostname != urlsplit(url).hostname:
            raise ValueError(f"Source redirected outside its HTTPS origin: {target.hostname}")
        blob = response.read(MAX_BYTES + 1)
    if not 0 < len(blob) <= MAX_BYTES:
        raise ValueError("Missing or oversized source")
    return blob


def pgn_bytes(blob):
    if blob.startswith(b"PK\x03\x04"):
        with ZipFile(BytesIO(blob)) as archive:
            members = [member for member in archive.infolist() if member.filename.lower().endswith(".pgn")]
            if len(members) != 1 or not 0 < members[0].file_size <= MAX_BYTES:
                raise ValueError("Expected one bounded PGN member")
            with archive.open(members[0]) as stream:
                blob = stream.read(MAX_BYTES + 1)
    if not 0 < len(blob) <= MAX_BYTES or b"[White " not in blob or b"[Black " not in blob or b"\x00" in blob:
        raise ValueError("Source did not supply a player PGN")
    return blob


class QuietGameBuilder(chess.pgn.GameBuilder):
    def handle_error(self, error):
        self.game.errors.append(error)


def games(blob):
    decoded, _ = _decode_pgn(pgn_bytes(blob))
    stream = StringIO(decoded)
    while (game := chess.pgn.read_game(stream, Visitor=QuietGameBuilder)) is not None:
        yield game


def standard_moves(game, surname):
    if game.errors or _target_color(game, surname) is None:
        return ()
    if game.board().fen() != chess.STARTING_FEN:
        return ()
    return tuple(move.uci() for move in game.mainline_moves())


def context_excluded(game):
    tags = " ".join(game.headers.get(k, "") for k in ("Event", "Site", "Variant", "Mode", "White", "Black"))
    return any(label in tags.casefold() for label in UNSUITABLE)


def duplicate_status(moves, seen):
    if moves in seen:
        return "same_trajectory"
    for prior in seen:
        shorter = min(len(prior), len(moves))
        if shorter >= 16 and prior[:shorter] == moves[:shorter]:
            return "same_game_truncated_or_extended"
    return None


def coverage(slug, novel_games):
    by_arm = defaultdict(lambda: {"games": 0, "positions": defaultdict(set)})
    for game in novel_games:
        gid, _ = mainline_identity(game)
        arm = by_arm[cp.partition(slug, gid)]
        arm["games"] += 1
        color = _target_color(game, slug)
        board = game.board()
        occupied = set()
        for move in game.mainline_moves():
            if board.ply() >= 16 and board.turn == color and board.legal_moves.count() > 1:
                phase = cp.phase(board)
                if phase not in occupied:
                    occupied.add(phase)
                    arm["positions"][phase].add(" ".join(board.fen().split()[:4]))
            board.push(move)
    return {name: {"games": by_arm[name]["games"],
                   "distinct_phase_positions": {phase: len(by_arm[name]["positions"][phase]) for phase in cp.PHASES}}
            for name in ("fit", "tune", "excluded_test")}


def compare(slug, old_pgn, archives):
    index = defaultdict(set)
    flagged_baseline_records = 0
    for game in games(old_pgn):
        if moves := standard_moves(game, slug):
            index[moves[:16]].add(moves)
            flagged_baseline_records += context_excluded(game)
    first, last = cp.PERIOD[slug]
    novel = []
    sources = []
    for url, blob in archives:
        counts = Counter()
        for game in games(blob):
            counts["records"] += 1
            moves = standard_moves(game, slug)
            year, _ = _played_year(game.headers.get("Date", ""))
            if not moves:
                counts["invalid_identity_or_nonstandard_start"] += 1
            elif context_excluded(game):
                counts["analysis_or_non_comparable_context"] += 1
            elif year is None or not first <= int(year) <= last:
                counts["outside_dated_window"] += 1
            elif game.headers.get("Result") not in {"1-0", "0-1", "1/2-1/2"}:
                counts["unknown_result"] += 1
            elif duplicate := duplicate_status(moves, index[moves[:16]]):
                counts[duplicate] += 1
            else:
                novel.append(game)
                index[moves[:16]].add(moves)
                counts["candidate_new_standard_trajectory"] += 1
        sources.append({"url": url, "sha256": sha256(blob).hexdigest(), "counts": dict(counts),
                        "possibly_truncated": url.startswith(CLASSIC) and counts["records"] >= 300})
    return sources, coverage(slug, novel), flagged_baseline_records


def audit(slug):
    prior = cp.baseline_inventory().get(slug, {})
    errors = []
    try:
        baseline, _ = cp.historical(slug, prior)
        integrity = "CURRENT_PINNED_CORPUS"
    except (URLError, OSError, ValueError) as exc:
        errors.append({"stage": "pinned baseline", "error": str(exc)})
        baseline, integrity = source(slug), "PGN_MENTOR_ONLY"
    archives = []
    for url in source_urls(slug):
        try:
            blob = download(url)
            pgn_bytes(blob)
            archives.append((url, blob))
        except (URLError, OSError, ValueError, RuntimeError, BadZipFile) as exc:
            errors.append({"url": url, "error": str(exc)})
    sources, arms, flagged = compare(slug, baseline[0], archives)
    incomplete = bool(errors or any(s["possibly_truncated"] for s in sources))
    return {"schema": "historical-supplements-audit-v1", "player": slug, "years": cp.PERIOD[slug],
            "baseline_integrity": integrity, "baseline_sha256": sha256(baseline[0]).hexdigest(),
            "baseline_trajectories": len(baseline[1]), "baseline_context_flags": flagged,
            "source_errors": errors, "sources": sources,
            "novelty_phase_upper_bound": arms, "complete_fetch": not incomplete,
            "status": "INCOMPLETE_SOURCE_COMPARISON" if incomplete else "HISTORICAL_REVIEW_REQUIRED",
            "raw_pgn_published": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", choices=("morphy", "keres", "philidor"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.player)
    cp.save(args.out, report)
    print("SUPPLEMENTAL_CORPUS", json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
