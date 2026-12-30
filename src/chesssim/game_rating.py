"""Rating shown beside each player of one game: before it and what it changed.

Read-only view of the general Elo of the game's pace. It never writes, never
configures an engine and never rates a game by itself.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import re
from threading import Lock
from time import monotonic

from .catalog import find_player
from .competition_rating import RATING_POOLS, build_rating_ledger, classify_clock
from .history_stats import verified_competition_games

FRESH_SECONDS = 3


class GameRatingInput(ValueError):
    """Unknown player or pace requested by the browser."""


def pace_of(value: str) -> str | None:
    """A pace name or a clock such as "3600+30"; None when there is no clock."""
    if value in ("", "-"):
        return None
    if value in RATING_POOLS:
        return value
    if not re.fullmatch(r"[0-9]{1,5}\+[0-9]{1,4}", value):
        raise GameRatingInput("Ritmo desconhecido")
    try:
        return classify_clock(*map(int, value.split("+")))
    except ValueError as exc:
        raise GameRatingInput("Ritmo desconhecido") from exc


def _whole(value: str) -> int:
    return int(Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _slug(name: str) -> str | None:
    if not name:
        return None
    try:
        return find_player(name).slug
    except ValueError as exc:
        raise GameRatingInput("Jogador desconhecido") from exc


class GameRatings:
    """Keeps the last reading; a new one only when it may have changed."""

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self._lock = Lock()
        self._read_at: float | None = None
        self._games: dict[str, dict] = {}
        self._current: dict[str, dict[str, str]] = {}

    def _read(self) -> None:
        began = monotonic()
        records, _ = verified_competition_games(self.workspace)
        games, current = {}, {}
        for pace in RATING_POOLS:
            ledger = build_rating_ledger(records, modality=pace)
            current[pace] = {row["slug"]: row["rating"] for row in ledger["ratings"]}
            for event in ledger["rating_ledger"]:
                games[event["id"]] = event
                if event["source"] == "arena":
                    # The viewer knows a duel by its folder, not by its session.
                    games["duel:" + event["id"].split(":", 2)[2]] = event
        self._games, self._current, self._read_at = games, current, began

    def lookup(self, game_id: str, white: str, black: str, pace: str) -> dict:
        slugs = {"white": _slug(white), "black": _slug(black)}
        pace = pace_of(pace)
        with self._lock:
            if (self._read_at is None or game_id not in self._games and
                    monotonic() - self._read_at > FRESH_SECONDS):
                self._read()
            event = self._games.get(game_id)
            if event and any(slug != event[side] for side, slug in slugs.items()):
                event = None
            current = self._current.get(event["modality"] if event else pace, {})
        answer = {"pace": event["modality"] if event else pace}
        for side, slug in slugs.items():
            if event:
                # The points one side wins are the points the other loses.
                delta = _whole(event["delta_white"])
                answer[side] = {"rating": _whole(event[side + "_before"]),
                                "change": delta if side == "white" else -delta}
            else:
                answer[side] = ({"rating": _whole(current[slug]), "change": None}
                                if slug in current else None)
        return answer
