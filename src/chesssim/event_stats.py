"""Live statistics of one Cup, League or Championship.

Everything comes from the event's own verified results. Elo keeps one rating
for each pace, as everywhere else in the application. The initial rating is
the one each player had when the event's first game started, so another event
played at the same time never moves it; the current rating adds only the games
of this event, in the order used by the general rating ledger.
"""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
import math
from pathlib import Path
import threading
import time

from .catalog import find_player
from .competition_rating import (BASELINE, DEFAULT_K, SCORES, build_rating_ledger,
                                 expected_score)
from .history_stats import verified_competition_games

POOLS = ("classical", "rapid", "blitz", "bullet")
CUP_POOLS = {"classical": "classical", "candidates_match": "classical", "rapid15": "rapid", "rapid10": "rapid",
             "women_double_round_robin": "rapid", "blitz5": "blitz", "blitz3": "blitz"}
# A perfect (or null) score has no finite performance; FIDE limits it to 800.
PERFORMANCE_LIMIT = 800
# Before the first game the ratings may still change with any other event.
OPEN_SECONDS = 30


def performance(opponents: list[Decimal], score: float) -> float | None:
    """Average rating of the opponents plus the difference worth the score."""
    if not opponents:
        return None
    share = score / len(opponents)
    if share in (0, 1):
        gap = PERFORMANCE_LIMIT if share else -PERFORMANCE_LIMIT
    else:
        gap = max(-PERFORMANCE_LIMIT, min(
            PERFORMANCE_LIMIT, 400 * math.log10(share / (1 - share))))
    return float(sum(opponents) / len(opponents)) + gap


def rate(games: list[dict], start: dict[str, Decimal]) -> tuple[dict, dict]:
    """Ratings after these games, and each game's change for White."""
    values, changes = dict(start), {}
    with localcontext() as ctx:
        ctx.prec = 38
        for game in sorted(games, key=lambda g: (g["finished"], g["id"])):
            white, black = game["white"], game["black"]
            change = DEFAULT_K * (SCORES[game["result"]] -
                                  expected_score(values[white], values[black]))
            values[white] += change
            values[black] -= change
            changes[game["id"]] = change
    return values, changes


def _tenth(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _seconds(game: dict) -> float:
    return (datetime.fromisoformat(game["finished"]) -
            datetime.fromisoformat(game["started"])).total_seconds()


def campaign(slug: str, games: list[dict]) -> dict:
    """What a player did, whatever the pace; games come in playing order."""
    letters, form = [], []
    colours = {"white": [0.0, 0], "black": [0.0, 0]}
    for game in games:
        if slug not in (game["white"], game["black"]):
            continue
        side = "white" if game["white"] == slug else "black"
        score = float(SCORES[game["result"]])
        score = score if side == "white" else 1 - score
        letters.append("V" if score == 1 else "E" if score else "D")
        form.append({"result": letters[-1], "side": side, "pool": game["pool"],
                     "opponent": find_player(
                         game["black" if side == "white" else "white"]).name})
        colours[side][0] += score
        colours[side][1] += 1
    unbeaten = longest = 0
    for letter in letters:
        unbeaten = 0 if letter == "D" else unbeaten + 1
        longest = max(longest, unbeaten)
    score = colours["white"][0] + colours["black"][0]
    return {"played": len(letters), "wins": letters.count("V"),
            "draws": letters.count("E"), "losses": letters.count("D"),
            "score": score, "share": score / len(letters) if letters else None,
            "white": colours["white"], "black": colours["black"],
            "form": form[-5:], "unbeaten": longest}


def round_name(number: int, total: int) -> str:
    return {0: "Final", 1: "Semifinal", 2: "Quartas de final"}.get(total - number) or (
                "Primeira rodada" if number == 1 else f"Rodada {number}")


def knockout_places(bracket: list[dict], champion: str | None,
                    rows: dict[str, dict]) -> None:
    """Champion, players still in and then the eliminated, best round first.

    Within each group: round reached, share of the points and wins. Players
    equal in everything share the place.
    """
    total = len(bracket)
    reached: dict[str, int] = {}
    out: set[str] = set()
    for rd in bracket:
        for match in rd["matches"]:
            for slug in match["players"]:
                if slug is None:
                    continue
                reached[slug] = rd["round"]
                if match["winner"] and match["winner"] != slug:
                    out.add(slug)
    keys = {}
    for slug, row in rows.items():
        stage = round_name(reached[slug], total)
        row["out"] = slug in out
        row["situation"] = (
            "Título" if slug == champion else
            "Vice" if slug in out and reached[slug] == total else
            f"Fora · {stage}" if slug in out else stage)
        keys[slug] = (slug == champion, slug not in out, reached[slug],
                      row["share"] or 0, row["wins"])
    ordered = sorted(keys.values(), reverse=True)
    for slug, row in rows.items():
        row["rank"] = ordered.index(keys[slug]) + 1


class EventStatistics:
    def __init__(self, workspace: Path, cups, leagues):
        self.workspace, self.cups, self.leagues = workspace, cups, leagues
        self._lock = threading.Lock()
        self._initial: dict[str, tuple] = {}

    def _ratings_before(self, ident: str, start: str | None) -> dict:
        """Ratings of every pace when the event's first game started."""
        with self._lock:
            known = self._initial.get(ident)
            if known and known[0] == start and (
                    start or time.monotonic() - known[1] < OPEN_SECONDS):
                return known[2]
            records, _ = verified_competition_games(self.workspace)
            limit = datetime.fromisoformat(start) if start else None
            before = []
            for record in records:
                when = record.get("finished_at_utc") or record.get("recorded_utc")
                if record.get("event_id") != ident and (
                        limit is None or when is None or
                        datetime.fromisoformat(when) <= limit):
                    before.append(record)
            pools = {pool: {row["slug"]: Decimal(row["rating"]) for row in
                            build_rating_ledger(before, modality=pool)["ratings"]}
                     for pool in POOLS}
            self._initial[ident] = (start, time.monotonic(), pools)
            return pools

    @staticmethod
    def _live(manager, ident: str) -> list[dict]:
        session = manager._sessions.get(ident)
        return list(session.games.values()) if session else []

    def cup(self, ident: str) -> dict:
        manager = self.cups
        with manager._lock:
            state = manager._manifest(ident)
            computed = manager._state(state)
            live = self._live(manager, ident)
        config = state["config"]
        games = [{"id": r["id"], "white": r["white"], "black": r["black"],
                  "result": r["result"], "pool": CUP_POOLS.get(r["stage"]),
                  "started": r["started_utc"], "finished": r["finished_utc"]}
                 for r in computed["game_receipts"].values()]
        rows = self._rows(config, games)
        knockout = "bracket" in computed
        if knockout:
            knockout_places(computed["bracket"], computed["champion"], rows)
            for row in rows.values():
                row["points"] = row["score"]
            total = len(computed["bracket"])
            number = next((rd["round"] for rd in computed["bracket"] if any(
                m["winner"] is None for m in rd["matches"])), total)
            stage = round_name(number, total)
        else:
            for row in computed["standings"]:
                rows[row["slug"]].update(rank=row["rank"], points=row["points"])
            number = next((rd["round"] for rd in computed["rounds"] if any(
                g["result"] is None for g in rd["games"])), len(computed["rounds"]))
            stage = f"Rodada {number} de {len(computed['rounds'])}"
        return self._report(
            state, rows, games, live, stage=stage, knockout=knockout,
            done=computed["completed_matches"], total=computed["total_matches"],
            unit="confrontos" if knockout else "partidas",
            main="classical" if knockout else "rapid")

    def league(self, ident: str) -> dict:
        manager = self.leagues
        with manager._lock:
            state = manager._load(ident)
            detail = manager.detail(ident)
            entries = list(manager._ledger(state).values())
            live = self._live(manager, ident)
        config = state["config"]
        games = [{"id": e["match_id"], "white": e["white"], "black": e["black"],
                  "result": e["result"], "pool": config["modality"],
                  "started": e["started_utc"], "finished": e["finished_utc"]}
                 for e in entries]
        rows = self._rows(config, games)
        for row in detail["standings"]:
            rows[row["slug"]].update(rank=row["rank"], points=row["points"])
        return self._report(
            state, rows, games, live, knockout=False,
            stage=f"Rodada {detail['round_current']} de {detail['rounds_total']}",
            done=detail["completed_games"], total=detail["total_games"],
            unit="partidas", main=config["modality"])

    @staticmethod
    def _rows(config: dict, games: list[dict]) -> dict[str, dict]:
        games.sort(key=lambda g: (g["finished"], g["id"]))
        return {slug: {"slug": slug, "name": find_player(slug).name,
                       **campaign(slug, games)} for slug in config["participants"]}

    def _report(self, state: dict, rows: dict, games: list[dict], live: list[dict],
                *, stage: str, knockout: bool, done: int, total: int, unit: str,
                main: str) -> dict:
        config = state["config"]
        rated = config["execution_mode"] == "engine_full" and config.get("rated", True)
        playing = {g[side] for g in live for side in ("white", "black")}
        for row in rows.values():
            row["live"] = row["slug"] in playing
        finished = state["status"] == "COMPLETED"
        report = {
            "id": state["id"], "status": state["status"], "finished": finished,
            "stage": "Encerrado" if finished else stage, "knockout": knockout,
            "done": done, "total": total, "unit": unit, "live": len(live),
            "games": len(games), "main_pool": main, "rated": rated, "pools": {},
            "results": {key: sum(g["result"] == value for g in games) for key, value in
                        (("white", "1-0"), ("draw", "1/2-1/2"), ("black", "0-1"))},
            "average_seconds": (sum(map(_seconds, games)) / len(games)
                                if rated and games else None),
            "players": sorted(rows.values(), key=lambda r: (r["rank"], r["name"])),
        }
        if rated:
            start = min((g["started"] for g in games), default=None)
            before = self._ratings_before(state["id"], start)
            for pool in POOLS:
                chosen = [g for g in games if g["pool"] == pool]
                if chosen or pool == main:
                    report["pools"][pool] = self._pool(rows, chosen, before[pool])
        return report

    @staticmethod
    def _pool(rows: dict, games: list[dict], before: dict) -> dict:
        start = {slug: before.get(slug, BASELINE) for slug in rows}
        after, _ = rate(games, start)
        players = {}
        for slug in rows:
            mine = [g for g in games if slug in (g["white"], g["black"])]
            rivals = [start[g["black"] if g["white"] == slug else g["white"]]
                      for g in mine]
            score = campaign(slug, mine)["score"]
            result = performance(rivals, score)
            players[slug] = {
                "played": len(mine),
                "initial": _tenth(start[slug]),
                "current": _tenth(after[slug]),
                "change": _tenth(after[slug] - start[slug]),
                "opponents": (_tenth(sum(rivals) / len(rivals))
                              if rivals else None),
                "performance": None if result is None else round(result),
            }
        upset = None
        for game in games:
            if game["result"] == "1/2-1/2":
                continue
            winner, loser = ((game["white"], game["black"]) if game["result"] == "1-0"
                             else (game["black"], game["white"]))
            gap = float(start[loser] - start[winner])
            if gap >= 0.5 and (upset is None or gap > upset["gap"]):
                upset = {"winner": rows[winner]["name"], "loser": rows[loser]["name"],
                         "gap": gap}
        return {"players": players, "upset": upset}
