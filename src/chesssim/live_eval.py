"""Avaliação do Stockfish para quem assiste. Nunca é enviada aos jogadores."""
from __future__ import annotations

import os
import shutil
from collections import OrderedDict
from pathlib import Path
from threading import Lock

import chess
import chess.engine

from .endgame import game_outcome

SECONDS = 0.25
CACHE = 2048


def find_stockfish() -> str | None:
    chosen = os.environ.get("CHESSSIM_STOCKFISH")
    for candidate in ([chosen] if chosen else
                      [shutil.which("stockfish"), "/usr/games/stockfish"]):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


class LiveEvaluator:
    """Um processo de uma linha, com prioridade baixa para não disputar o relógio."""

    def __init__(self, path: str | None = None):
        self.path = path or find_stockfish()
        self._lock = Lock()
        self._engine: chess.engine.SimpleEngine | None = None
        self._cache: OrderedDict[str, dict] = OrderedDict()
        self._closed = False

    def evaluate(self, fen: str) -> dict:
        if self.path is None:
            return {"available": False}
        if len(fen) > 128:
            raise ValueError("Posição inválida")
        board = chess.Board(fen)
        if not board.is_valid():
            raise ValueError("Posição inválida")
        outcome = game_outcome(board, claim_draw=False)
        if outcome is not None:
            return {"available": True, "result": outcome.result(), "cp": None, "mate": None}
        if not self._lock.acquire(timeout=2):
            return {"available": True, "busy": True}
        try:
            if self._closed:
                return {"available": False}
            key = board.fen()
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            try:
                if self._engine is None:
                    nice = shutil.which("nice")
                    self._engine = chess.engine.SimpleEngine.popen_uci(
                        ([nice, "-n", "10"] if nice else []) + [self.path], timeout=10)
                    self._engine.configure({"Threads": 1, "Hash": 32})
                info = self._engine.analyse(board, chess.engine.Limit(time=SECONDS))
            except (chess.engine.EngineError, OSError, TimeoutError):
                self._quit()
                return {"available": False}
            score = info["score"].white()
            value = {"available": True, "result": None, "cp": score.score(),
                     "mate": score.mate(), "depth": info.get("depth")}
            self._cache[key] = value
            if len(self._cache) > CACHE:
                self._cache.popitem(last=False)
            return value
        finally:
            self._lock.release()

    def _quit(self) -> None:
        engine, self._engine = self._engine, None
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            self._quit()
