"""Simultaneous games shared fairly by every competition of one Arena.

A game keeps about one processor core busy, and games with short clocks lose
strength when cores run out. One pool therefore limits all competitions
together instead of each one choosing its own number.
"""
from __future__ import annotations

from collections import Counter
from os import cpu_count
from threading import Condition, Event, Thread
from typing import Callable

MAX_GAMES = 8


def default_games() -> int:
    """Up to six, never more than half of the logical processors."""
    return max(1, min(6, (cpu_count() or 2) // 2))


class GameSlots:
    def __init__(self, limit: int = 1):
        if type(limit) is not int or not 1 <= limit <= MAX_GAMES:
            raise ValueError(f"Escolha de 1 a {MAX_GAMES} partidas simultâneas")
        self.limit = limit
        self.finished = 0  # Places given back since the application opened.
        self._changed = Condition()
        self._held: Counter = Counter()
        self._waiting: Counter = Counter()

    @property
    def running(self) -> int:
        with self._changed:
            return self._held.total()

    def _turn(self, owner: str) -> bool:
        if self._held.total() >= self.limit:
            return False
        # The competition with the fewest games on the boards goes first.
        return self._held[owner] <= min(self._held[o] for o in self._waiting)

    def acquire(self, owner: str, cancelled: Callable[[], bool]) -> bool:
        """Wait for a place; False when the competition stops waiting."""
        with self._changed:
            self._waiting[owner] += 1
            try:
                while not cancelled():
                    if self._turn(owner):
                        self._held[owner] += 1
                        return True
                    self._changed.wait(.2)
                return False
            finally:
                self._waiting[owner] -= 1
                self._waiting += Counter()  # Drop owners at zero.
                self._changed.notify_all()

    def release(self, owner: str) -> None:
        with self._changed:
            self._held[owner] -= 1
            self.finished += 1
            self._held += Counter()
            self._changed.notify_all()


class Session:
    """One competition being played now."""

    def __init__(self, ident: str, *, auto: bool = False):
        self.ident = ident
        self.auto = auto
        self.hold = Event()  # Finish the games under way and start no other.
        self.stop = Event()  # Interrupt the games under way.
        self.games: dict[str, dict] = {}
        self.first: str | None = None
        self.queued: str | None = None
        self.started = 0
        self.interrupted = 0
        self.failure: tuple[str, str] | None = None
        self.thread: Thread | None = None
        self._wake = Event()

    def fail(self, status: str, message: str) -> None:
        self.failure = self.failure or (status, message)
        self.hold.set()

    def drive(self, slots: GameSlots | None, lock, closed: Event,
              pick: Callable[[bool], dict | None], play: Callable[[dict], None]) -> None:
        """Start every game ``pick`` allows, as places open, until none is left.

        ``pick(True)`` commits the choice; both calls happen under ``lock``.
        Without ``slots`` the games run one by one in this thread.
        """
        def halted() -> bool:
            return self.hold.is_set() or self.stop.is_set() or closed.is_set()

        def begin() -> dict | None:
            with lock:
                spec = None if halted() else pick(True)
                if spec is not None:
                    self.games[spec["id"]] = spec
                    self.started += 1
                return spec

        def body(spec: dict) -> None:
            try:
                play(spec)
            finally:
                with lock:
                    self.games.pop(spec["id"], None)
                if slots is not None:
                    slots.release(self.ident)
                self._wake.set()

        workers: list[Thread] = []
        try:
            while not halted():
                if slots is None:
                    spec = begin()
                    if spec is None:
                        break
                    body(spec)
                    continue
                self._wake.clear()
                with lock:
                    ready, playing = pick(False) is not None, bool(self.games)
                if not ready:
                    if not playing:
                        break
                    self._wake.wait()
                    continue
                if not slots.acquire(self.ident, halted):
                    break
                spec = None
                try:
                    spec = begin()
                finally:
                    if spec is None:
                        slots.release(self.ident)
                if spec is not None:
                    workers = [w for w in workers if w.is_alive()]
                    worker = Thread(target=body, args=(spec,), daemon=True,
                                    name="chesssim-game-" + spec["id"])
                    workers.append(worker)
                    worker.start()
        finally:
            for worker in workers:
                worker.join()
