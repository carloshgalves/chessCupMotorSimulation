"""One provenance-bearing UCI chess game with FIDE Cup-specific clock rules."""
from __future__ import annotations

from datetime import datetime, timezone
from time import monotonic
from typing import Callable

import chess
import chess.engine
import chess.pgn

from .catalog import find_player
from .clock_guard import DESCRIPTION as CLOCK_GUARD, guard
from .competition_observer import publish
from .endgame import MAX_PLIES, game_outcome
from .matches import _open_engine
from .qualified_runtime import MODES, RETIRED, node_caps, resolve, headers, search_limit, verify_openings
from .qualified_runtime import turn_limit as qualified_turn_limit
from .opening_books import select_book_move


def play_cup_game(root, spec: dict, config: dict, resources: dict,
                  stop_check: Callable[[], bool], *, factory=None,
                  max_plies: int = MAX_PLIES) -> tuple[chess.pgn.Game, dict]:
    """Play actual Rodent IV engines, never sample a synthetic PGN.

    In classical 2025 rules each player gets +30m after their 40th move.
    Armageddon is asymmetric, including the bid-determined Black clock.
    UCI search depth is independent of both real clock budgets.
    """
    opening_seed = spec.get("opening_seed", config["seed"])
    factory = factory or _open_engine
    white = find_player(spec["white"])
    black = find_player(spec["black"])
    if config.get("personality_mode") not in MODES:
        raise ValueError(RETIRED)
    root, players, books, depths, current = resolve(
        root, config["participants"], config["personality_mode"])
    if current != resources:
        raise ValueError("Recursos homologados da Copa mudaram")
    white, black = players[white.slug], players[black.slug]
    caps = node_caps(resources, (white.slug, black.slug))
    exe = root / "rodent-iv-plain.exe"
    clock = spec["clock"]
    if len(clock) == 3:
        base = [float(clock[0]), float(clock[1])]
        inc = clock[2]
    else:
        base = [float(clock[0]), float(clock[0])]
        inc = clock[1]
    control = spec.get("control")
    # Later controls may come back many times in a long game.
    allowance = (control["next_seconds"] * max_plies // control["next_moves"]
                 if control else 2 * 1800)
    white_engine = factory(root, exe, white, book=False)
    black_engine = None
    try:
        black_engine = factory(root, exe, black, book=False)
        board = chess.Board()
        game = chess.pgn.Game()
        game.headers.update({
            "Event": "ChessCup Motor Simulation - Copa virtual",
            "Site": "Local", "Date": datetime.now(timezone.utc).strftime("%Y.%m.%d"),
            "Round": str(spec["round"]), "White": white.name,
            "Black": black.name, "Result": "*",
            "TimeControl": (f"{control['first_moves']}/{clock[0]}:"
                            f"{control['next_moves']}/{control['next_seconds']}"
                            if control else f"40/{clock[0]}:{spec['extra_after_40']}+{inc}"
                            if spec["extra_after_40"] else
                            f"{clock[0]}+{inc}" if len(clock)==2 else
                            f"{clock[0]}/{clock[1]}+{inc}"),
            "EngineSHA256": resources["engine_sha256"],
            "WhiteProfileSHA256": resources["profile_sha256"][white.slug],
            "BlackProfileSHA256": resources["profile_sha256"][black.slug],
            "SourceKind": "cup_uci_verified",
            "CupStage": spec["stage"],
            "CupMatch": spec["match_id"],
            "CupGame": spec["id"],
            "RulesVersion": config["rules_version"],
            "SearchLimit": search_limit(resources, white.slug, black.slug),
            "ClockGuard": CLOCK_GUARD,
        })
        headers(game, white.slug, black.slug, resources, opening_seed, spec["round"])
        if spec.get("color_draw"):
            game.headers["ColorDrawSHA256"] = spec["color_draw"]["sha256"]
            game.headers["ColorDrawPolicy"] = spec["color_draw"]["policy"]
        if spec["bid_proof"]:
            game.headers["ArmageddonBlackBid"] = str(
                spec["bid_proof"]["winning_black_seconds"])
            game.headers["ArmageddonBlackDrawOdds"] = "true"
            game.headers["BidPolicy"] = "synthetic-deterministic-no-UCI-bid"
        node = game
        engines = (white_engine, black_engine)
        started = monotonic()
        clocks = base.copy()
        elapsed = [0.0, 0.0]
        termination = None
        publish(game, clocks)
        for _ply in range(max_plies):
            result = game_outcome(board)
            if result is not None:
                break
            if stop_check():
                termination = "OperatorStop"
                break
            if monotonic() - started >= min(
                86400, sum(base) + allowance + max_plies * inc + 600
            ):
                termination = "WallTimeLimit"
                break
            idx = 0 if board.turn else 1
            depth = depths[white.slug if idx == 0 else black.slug]
            nodes = caps[white.slug if idx == 0 else black.slug]
            if resources.get("phase_recipes"):
                depth, nodes = qualified_turn_limit(resources, white.slug if idx == 0 else black.slug, board)
            limit = chess.engine.Limit(
                depth=depth,
                nodes=nodes,
                white_clock=max(0.001, clocks[0]),
                black_clock=max(0.001, clocks[1]),
                white_inc=inc, black_inc=inc,
            )
            guard(limit, clocks[idx], inc)
            before = monotonic()
            move = select_book_move(books[white.slug if idx == 0 else black.slug], board,
                                    seed=opening_seed, game_number=spec["round"])
            if move is None:
                move = engines[idx].play(
                    board, limit, game=game, info=chess.engine.INFO_NONE).move
            spent = monotonic() - before
            elapsed[idx] += spent
            clocks[idx] -= spent
            if clocks[idx] <= 0:
                # The flag falls before the proposed move can be applied.
                winner_has_material = not board.has_insufficient_material(
                    not board.turn)
                score = ("0-1" if idx == 0 else "1-0"
                         ) if winner_has_material else "1/2-1/2"
                game.headers["Result"] = score
                game.headers["Termination"] = "TimeForfeit"
                if books is not None:
                    verify_openings(game, white.slug, black.slug, books, opening_seed, spec["round"])
                return game, {
                    "status": "COMPLETED", "result": score,
                    "termination": "TimeForfeit",
                    "clock_left": clocks.copy(),
                    "plies": board.ply(), "elapsed_seconds": elapsed,
                }
            if move is None or move not in board.legal_moves:
                raise RuntimeError("Motor UCI retornou lance ausente ou ilegal")
            node = node.add_variation(move)
            board.push(move)
            clocks[idx] += inc
            if spec["extra_after_40"] and board.ply() == 79 + idx:
                # 40th move = ply 79 for white; 80 for black.
                clocks[idx] += spec["extra_after_40"]
            done = (board.ply() + 1) // 2
            if (control and done >= control["first_moves"]
                    and (done - control["first_moves"]) % control["next_moves"] == 0):
                clocks[idx] += control["next_seconds"]
            node.set_clock(clocks[idx])
            publish(game, clocks)
        outcome = game_outcome(board)
        if termination or outcome is None:
            score, status = "*", "INCOMPLETE"
            term = termination or "PlyLimit"
        else:
            score, status = outcome.result(), "COMPLETED"
            term = outcome.termination.name
        game.headers["Result"] = score
        game.headers["Termination"] = term
        if books is not None:
            verify_openings(game, white.slug, black.slug, books, opening_seed, spec["round"])
        return game, {
            "status": status, "result": score, "termination": term,
            "clock_left": clocks.copy(), "plies": board.ply(),
            "elapsed_seconds": elapsed,
        }
    finally:
        for engine in (black_engine, white_engine):
            if engine is not None:
                try:
                    engine.quit()
                except BaseException:
                    pass
                finally:
                    engine.close()
