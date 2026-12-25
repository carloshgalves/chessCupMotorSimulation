"""Serious career games, with the player's peak always taken first.

Strength is defined by the peak period. Games outside it only fill a phase that
the peak cannot support, nearest years first (docs/SERIOUS_CORPUS.md). The PGN
files stay outside the repository; reports carry counts and hashes only.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import time
from zipfile import ZipFile

import chess

from . import bilateral_cp as cp
from .corpus_collection import SOURCE, _request
from .real_training_cohorts import _iter_verified_games, _player_configuration, _scan

SCHEMA = "serious-corpus-v1"
# Checked in order against the event name; the first match is the reason.
REASONS = tuple((name, re.compile(pattern, flags)) for name, pattern, flags in (
    ("SIMUL", r"\bsim(ul\w*|\d*)?\b|clock[- ]sim", re.I),
    ("BLINDFOLD", r"blindfold|\bblind\b", re.I),
    ("ODDS_OR_ANALYSIS", r"\bodds\b|handicap|analys[ie]s|composition|\bstudy\b|\bproblem\b", re.I),
    ("CORRESPONDENCE", r"\bcorr\b|correspondence|postal", re.I),
    ("CONSULTATION", r"consult", re.I),
    ("COMPUTER", r"\bcomp(uter)?s?\b|advanced", re.I),
    ("VARIANT", r"\b960\b|chess ?960|chess ?9lx|freestyle|fischer ?random", re.I),
    ("BLITZ", r"blitz|bullet|armageddon|banter|titled tue|speed", re.I),
    ("RAPID", r"rapid|\brpd\b|quick|\bactive\b|showdown|\bg/\d+", re.I),
    ("RAPID", r"\bg\d+(/\d+)?\b", 0),
    ("TIEBREAK", r"tie-?break|\btb\b|play-?offs?|\bp/o\b", re.I),
    ("ONLINE", r"online|internet|chess\.com|chess24|lichess|playchess|\bicc\b", re.I),
    ("CASUAL", r"\bexh\w*|training|casual|off-?hand|\bfreie partie\b", re.I),
))
# Earlier play-offs were ordinary slow games.
RAPID_TIEBREAKS_SINCE = 1987
ONLINE_SITE = re.compile(r"\bINT$|internet|chess\.com|chess24|lichess|playchess", re.I)


def excluded(event, site="", start_fen=None):
    """Reason a game is not a serious over-the-board game, or None."""
    if start_fen not in (None, chess.STARTING_FEN):
        return "VARIANT"
    if ONLINE_SITE.search(site.strip()):
        return "ONLINE"
    return next((name for name, pattern in REASONS if pattern.search(event)), None)


def distance(year, period):
    """Years between a game and the peak period; zero inside it."""
    start, end = period
    return max(start - year, year - end, 0)


def peak_first(items, target, period):
    """Up to ``target`` items: every peak item first, then the nearest years.

    ``items`` need ``year`` and a stable ``id``. Other years are used only when
    the peak supplies fewer than ``target``, and never outnumber the peak.
    """
    ranked = sorted(items, key=lambda r: (distance(int(r["year"]), period), r["id"]))
    peak = sum(distance(int(r["year"]), period) == 0 for r in ranked)
    return ranked[:min(target, 2 * peak)]


def pinned_archive(source):
    """Download one public player archive and require the frozen PGN hash."""
    if source["url"] != SOURCE + source["file"] + ".zip":
        raise ValueError("Unexpected archive origin")
    for wait in (30, 120, None):
        try:
            blob = _request(source["url"], 50_000_000)
            break
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)
    with ZipFile(BytesIO(blob)) as archive:
        members = [m for m in archive.infolist() if m.filename.lower().endswith(".pgn")]
        if len(members) != 1 or members[0].file_size > 150_000_000:
            raise ValueError("Unexpected archive content")
        pgn = archive.read(members[0])
    if sha256(pgn).hexdigest() != source["pgn_sha256"]:
        raise ValueError("Public archive changed since the plan was frozen")
    return pgn


def surname(slug):
    if slug == "korchnoi":
        return "Korchnoi|Kortchnoi|Korchnoj|Kortschnoy|Kortschnoi|Kortschnoj"
    return _player_configuration([slug], None, None)[slug]["surname"]


def serious_games(slug, pgn):
    """Yield (game, row) for each distinct, dated, finished serious game."""
    name = surname(slug)
    rows, scan = _scan(pgn, slug, name)
    removed = Counter()

    def stream():
        for game, row in _iter_verified_games(pgn, rows, name):
            reason = excluded(game.headers.get("Event", ""), game.headers.get("Site", ""), game.board().fen())
            if reason is None and not str(row["date"]).isdigit():
                reason = "UNKNOWN_YEAR"
            if reason == "TIEBREAK" and str(row["date"]).isdigit() and int(row["date"]) < RAPID_TIEBREAKS_SINCE:
                reason = None
            if reason is None and row["result"] not in ("1-0", "0-1", "1/2-1/2"):
                reason = "UNFINISHED"
            if reason:
                removed[reason] += 1
            else:
                yield game, row
    return stream(), scan, removed


def game_phases(game, color):
    """Phases in which the player had a choice after the opening moves."""
    board, phases = game.board(), set()
    for move in game.mainline_moves():
        if board.turn == (color == "white") and board.ply() >= 16 and board.legal_moves.count() > 1:
            phases.add(cp.phase(board))
        board.push(move)
    return phases


def census(slug, path):
    pgn = Path(path).read_bytes()
    period = cp.PERIOD[slug]
    stream, scan, removed = serious_games(slug, pgn)
    games, support, years = Counter(), defaultdict(Counter), Counter()
    for game, row in stream:
        where = "peak" if distance(int(row["date"]), period) == 0 else "other"
        games[where] += 1
        years[int(row["date"])] += 1
        support[where].update(game_phases(game, row["color"]))
    return {"slug": slug, "period": list(period), "source_sha256": sha256(pgn).hexdigest(),
            "records": scan["pgn_records"], "removed": dict(sorted(removed.items())),
            "duplicates": scan.get("duplicate_trajectory", 0),
            "identity_unresolved": scan.get("identity_unresolved", 0),
            "invalid": scan.get("invalid_pgn", 0) + scan.get("invalid_length", 0),
            "games": {k: games[k] for k in ("peak", "other")},
            "games_by_phase": {k: {p: support[k][p] for p in cp.PHASES} for k in ("peak", "other")},
            "years": [min(years), max(years)] if years else None}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--corpus", type=Path, required=True, help="Folder with <slug>.pgn files")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()
    slugs = [r.slug for r in cp.load_roster() if (a.corpus / (r.slug + ".pgn")).is_file()]
    with ProcessPoolExecutor(a.workers) as pool:
        players = list(pool.map(census, slugs, [a.corpus / (s + ".pgn") for s in slugs]))
    a.output.write_text(json.dumps({"schema": SCHEMA, "players": {r.pop("slug"): r for r in players}},
                                   indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
