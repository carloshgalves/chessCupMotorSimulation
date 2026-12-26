"""Execução UCI real, partidas legais e PGNs atômicos. Importa python-chess sob demanda."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import math
import os
import threading
import uuid
import re
import time
from typing import Callable

from .protocol import OFFICIAL

import chess
import chess.engine
import chess.pgn

from .catalog import Player
from .clock_guard import DESCRIPTION as CLOCK_GUARD, guard
from .endgame import game_outcome
from .game_diversity import audit_mainlines, mainline_identity
from .registry import registered_aliases
from .experimental_policy_adapter import ExperimentalPolicyAdapter, trace_summary


def file_hash(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validate(root: Path, white: Player, black: Player) -> tuple[Path, dict[str, Path]]:
    exe = root / "rodent-iv-plain.exe"
    if not exe.is_file():
        raise FileNotFoundError(f"Motor não encontrado: {exe}")
    aliases = registered_aliases(root / "personalities" / "basic.ini")
    paths = {}
    for p in (white, black):
        if p.rodent_alias is None:
            raise ValueError(f"{p.name} ainda NÃO tem perfil histórico calibrado. Não será simulado.")
        registered = aliases.get(p.rodent_alias)
        expected = p.profile_filename
        if registered != expected:
            raise ValueError(f"{p.name}: Personality {p.rodent_alias} não registrado como {expected} no basic.ini")
        path = root / "personalities" / expected
        if not path.is_file():
            raise FileNotFoundError(f"Perfil não encontrado: {path}")
        paths[p.slug] = path
    return exe, paths


def official_book_hashes(root: Path, profile_paths: dict[str, Path]) -> dict[str, str]:
    """Recusa torneio oficial com livros faltantes ou vazios."""
    books = {}
    rx = re.compile(r"(?m)^setoption name (?:GuideBookFile|MainBookFile) value ((?:players|hist)/[\w.-]+\.bin)\s*$")
    for path in profile_paths.values():
        for rel in rx.findall(path.read_text(encoding="utf-8-sig", errors="replace")):
            p = root / "books" / rel
            if not p.is_file() or p.stat().st_size == 0:
                raise FileNotFoundError(f"Livro histórico exigido não encontrado: {p}")
            books[rel] = file_hash(p)
    return books


def _open_engine(root: Path, executable: Path, p: Player, *, book: bool | None = None):
    # Rodent IV's Linux SetRodentHomeDir() supports RODENT4HOME. Explicitly
    # bind that home to the same installation we validated instead of relying
    # on the upstream /proc/self/exe readlink fallback, whose buffer is not
    # guaranteed NUL-terminated in the pinned C++ implementation.
    # This internal launcher also accepts mocked roots in existing unit
    # tests. Actual duels validate the installation before reaching here.
    root = root.expanduser().resolve()
    env = {**os.environ, "RODENT4HOME": str(root)}
    e = chess.engine.SimpleEngine.popen_uci(
        str(executable), cwd=str(root), timeout=120.0, env=env)
    try:
        if "Personality" not in e.options:
            raise RuntimeError("Motor não anunciou opção UCI 'Personality'")
        personality = e.options["Personality"]
        if personality.var and p.rodent_alias not in personality.var:
            raise RuntimeError(f"{p.rodent_alias} não anunciado na opção Personality")
        # IMPORTANTE: Personality pode redefinir os parâmetros de força.
        e.configure({"Personality": p.rodent_alias})
        settings = {}
        for key, val in (("Threads", OFFICIAL.threads_per_engine), ("Hash", OFFICIAL.hash_mb_per_engine), ("UCI_LimitStrength", False), ("UseBook", book)):
            if key in e.options and val is not None:
                settings[key] = val
        if settings:
            e.configure(settings)
        return e
    except BaseException:
        try:
            e.quit()
        except Exception:
            e.close()
        raise


def _fsync_directory_tree(directory: Path) -> None:
    """Sync the containing directory and its ancestors after publishing.

    The ancestor pass also persists newly created attempt directories; a
    rename in an unsynced child directory alone is not a power-loss guarantee.
    POSIX only: callers explicitly choose this stricter durability boundary.
    """
    if os.name != "posix":
        raise OSError("Directory fsync durability requires POSIX")
    current = directory
    while True:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        fd = os.open(current, flags)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if current == current.parent:
            break
        current = current.parent


def _atomic_text(path: Path, contents: str, *, durable: bool = False) -> None:
    """Publish by same-directory rename; durable mode also orders fsyncs.

    On an fsync failure after rename, the new file may be visible: propagate
    the exception rather than pretending the durable commit was confirmed.
    Per-move partial PGNs intentionally use the fast (non-fsynced) mode.
    """
    if durable and os.name != "posix":
        raise OSError("Durable checkpoint mode requires POSIX")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("x", encoding="utf-8", newline="\n") as f:
            f.write(contents)
            if durable:
                f.flush()
                os.fsync(f.fileno())
        temp.replace(path)
        if durable:
            _fsync_directory_tree(path.parent)
    finally:
        temp.unlink(missing_ok=True)



def _publish_exclusive_text(path: Path, contents: str) -> None:
    """POSIX durable create-if-absent; readers never see a half-written flag.

    Unlike rename, link(2) fails if the destination already exists. The
    temporary file is synced before publication, and the directory is synced
    after removing the temporary hard link. The caller owns idempotency.
    """
    if os.name != "posix":
        raise OSError("Exclusive durable publish requires POSIX")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        # Atomic create-if-absent: never clobber an earlier stop request.
        os.link(temporary, path)
        temporary.unlink()
        _fsync_directory_tree(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _play_one(root: Path, exe: Path, white: Player, black: Player,
              depth: int | None, movetime: float | None, max_plies: int, round_number: int,
              hashes: dict[str, str], *, clock: tuple[int, int] | None = None,
              use_books: bool | None = None,
              historical_openings: dict | None = None, opening_seed: int = 2029,
              opening_min_count: int = 1,
              stop_check: Callable[[], bool] | None = None,
              on_progress: Callable[[chess.pgn.Game], None] | None = None,
              max_wall_seconds: float | None = None,
              experimental_policy: ExperimentalPolicyAdapter | None = None,
              experimental_depths: dict[str, int] | None = None,
              experimental_start_fen: str | None = None,
              node_cap: int | None = None,
              product_depths: dict[str, int] | None = None,
              qualified_resources: dict | None = None) -> tuple[chess.pgn.Game, dict]:
    if experimental_policy is not None:
        if clock is not None or use_books is not False:
            raise ValueError("Learned policy control is development-only: no clocks or internal books")
        if set(experimental_policy.bindings) != {white.slug, black.slug}:
            raise ValueError("Policy bindings disagree with current players")
        if historical_openings:
            # ONLY the source-locked, mate-aware neural style policy may
            # coexist with a historical book, and it cannot act until AFTER
            # the entire configured empirical opening window has ended.
            # Legacy policies remain forbidden from combining with books.
            from .real85_neural_guarded_uci import NeuralGuardedPolicy
            if type(experimental_policy) is not NeuralGuardedPolicy:
                raise ValueError("Only frozen Stockfish-guarded neural policy supports opening books")
            if "control-simple" in historical_openings:
                raise ValueError("Rodent Simple control opening must stay free UCI")
            if set(historical_openings) != {experimental_policy.player}:
                raise ValueError("Only the focal historical player's book may be applied")
            try:
                cutoff = historical_openings[experimental_policy.player]["policy"]["max_plies"]
            except (KeyError, TypeError) as exc:
                raise ValueError("Historical book lacks an explicit maximum ply") from exc
            if (type(cutoff) is not int or not 1 <= cutoff <= 40 or
                    experimental_policy.min_ply <= cutoff):
                raise ValueError("Neural intervention must start after the complete historical book")
        if experimental_policy.gate is not None and (
                depth != experimental_policy.gate["engine_depth"] or
                movetime is not None):
            raise ValueError("Real calibrated gate requires the same UCI search depth and no movetime")
    if experimental_depths is not None:
        if clock is not None or movetime is not None or depth is None:
            raise ValueError("Per-player depth overrides require unclocked UCI-only experimental play")
        if experimental_policy is not None:
            from .real85_neural_guarded_uci import NeuralGuardedPolicy
            if (type(experimental_policy) is not NeuralGuardedPolicy or
                    experimental_policy.gate is not None or
                    experimental_depths.get(experimental_policy.player) != depth):
                raise ValueError("Depth-graded neural play requires fixed focal Rodent depth")
        if set(experimental_depths) != {white.slug, black.slug} or any(
                type(v) is not int or not 1 <= v <= 12 for v in experimental_depths.values()):
            raise ValueError("Depth overrides must map exactly both players to integer 1..12")
    if experimental_start_fen is not None:
        from .real85_neural_guarded_uci import NeuralGuardedPolicy
        if (type(experimental_start_fen) is not str or clock is not None or
                use_books is not False or movetime is not None or
                type(experimental_policy) is not NeuralGuardedPolicy or
                experimental_depths is None):
            raise ValueError("Historical FEN starts require experimental guarded UCI-only play")
        try:
            source_board = chess.Board(experimental_start_fen)
        except ValueError as exc:
            raise ValueError("Invalid authentic historic FEN opening") from exc
        if (not source_board.is_valid() or source_board.ply() != 12 or
                source_board.is_game_over(claim_draw=True)):
            raise ValueError("Historic FIT starting board must be legal, live, after 12 plies")
    individual_caps = None
    if qualified_resources is not None:
        from .qualified_runtime import MODES, node_caps
        individual_caps = node_caps(qualified_resources, (white.slug, black.slug))
        if (qualified_resources["personality_mode"] not in MODES
                or (node_cap is not None and any(v != node_cap for v in individual_caps.values()))
                or product_depths != {p.slug: qualified_resources["depths"][p.slug] for p in (white, black)}
                or set(historical_openings or {}) != {white.slug, black.slug}
                or use_books is not False or experimental_policy is not None):
            raise ValueError("Invalid qualified game binding")
    engines = []
    failed_engine_ids: set[int] = set()
    try:
        w = _open_engine(root, exe, white, book=use_books)
        engines.append(w)
        b = _open_engine(root, exe, black, book=use_books)
        engines.append(b)
        board = chess.Board(experimental_start_fen) if experimental_start_fen else chess.Board()
        game = chess.pgn.Game()
        if experimental_start_fen is not None:
            game.setup(board)
            game.headers["ExperimentalOpeningSource"] = "REAL85_FIT_START_12_PLIES"
        game.headers.update({
            "Event": ("Copa dos Imortais - Oficial" if clock == (600, 2) else
                      "Copa dos Imortais - Ritmo Experimental" if clock else
                      "Copa dos Imortais - Duelo de Desenvolvimento"),
            "Site": "Local WSL",
            "Date": datetime.now(timezone.utc).strftime("%Y.%m.%d"),
            "Round": str(round_number),
            "White": white.name,
            "Black": black.name,
            "WhiteModel": f"RodentIV:{white.rodent_alias}",
            "BlackModel": f"RodentIV:{black.rodent_alias}",
            "EngineSHA256": hashes["exe"],
            "WhiteProfileSHA256": hashes[white.slug],
            "BlackProfileSHA256": hashes[black.slug],
            "SearchLimit": (f"clock={clock[0]}+{clock[1]};depth={depth}"
                            if clock and depth is not None else
                            f"{clock[0]//60}+{clock[1]}" if clock else
                            f"depth={depth}" if depth is not None else f"time={movetime}s"),
            "ProtocolSHA256": (OFFICIAL.json()["sha256"] if clock == (600, 2) else
                                "v06-experimental-clock" if clock else "development"),
            "TimeControl": f"{clock[0]}+{clock[1]}" if clock else "-",
            "BookMode": "historical-v09-exploratory" if historical_openings else "historical" if use_books else "disabled" if use_books is not None else "legacy",
        })
        if experimental_depths is not None:
            game.headers["SearchLimit"] = (
                f"experimental:depth-white={experimental_depths[white.slug]},"
                f"depth-black={experimental_depths[black.slug]}")
            game.headers["ExperimentalDepthWhite"] = str(experimental_depths[white.slug])
            game.headers["ExperimentalDepthBlack"] = str(experimental_depths[black.slug])
            game.headers["DepthByPlayerOptIn"] = "true"
        if experimental_policy is not None:
            game.headers["Event"] = "ChessSim - Experimental Learned Policy vs Rodent IV"
            game.headers["PolicyMechanism"] = "EXTERNAL_MOVE_OVERRIDE_NOT_ENGINE_TRAINING"
            game.headers["PolicyModelSHA256"] = experimental_policy.model["model_sha256"]
            game.headers["PolicyOverridePercent"] = str(experimental_policy.override_percent)
            game.headers["PolicyMinPly"] = str(experimental_policy.min_ply)
            game.headers["PolicyWhiteEra"] = experimental_policy.bindings[white.slug]
            game.headers["PolicyBlackEra"] = experimental_policy.bindings[black.slug]
            game.headers["PolicyOfficial"] = "false"
            if experimental_policy.gate is not None:
                game.headers["SearchLimit"] = (
                    f"depth={depth};time={experimental_policy.gate['engine_seconds_per_position']}s")
                game.headers["PolicyGateSHA256"] = experimental_policy.gate["gate_sha256"]
                game.headers["PolicyGateMechanism"] = "GAME_DISJOINT_CALIBRATED_EXTERNAL_OVERRIDE"
        if product_depths is not None:
            game.headers["ProductDepthWhite"] = str(product_depths[white.slug])
            game.headers["ProductDepthBlack"] = str(product_depths[black.slug])
        if clock and (depth is not None or node_cap is not None or product_depths is not None):
            game.headers["ClockGuard"] = CLOCK_GUARD
        if node_cap is not None:
            game.headers["NodeCap"] = str(node_cap)
        if historical_openings:
            game.headers["OpeningSeed"] = str(opening_seed)
            game.headers["OpeningMinCount"] = str(opening_min_count)
        if qualified_resources is not None:
            from .qualified_runtime import CALIBRATED, headers, verify_headers, book_digest, search_limit
            headers(game, white.slug, black.slug, qualified_resources, opening_seed, round_number)
            verify_headers(game, white.slug, black.slug, qualified_resources, opening_seed, round_number)
            family, version = (qualified_resources[k] for k in ("personality_mode", "version"))
            for p in (white, black):
                if (book_digest(historical_openings[p.slug], p.slug, family) != qualified_resources["book_sha256"][p.slug]
                        or hashes[p.slug] != qualified_resources["profile_sha256"][p.slug]
                        or hashes["exe"] != qualified_resources["engine_sha256"]):
                    raise ValueError("Qualified game assets mismatch")
            game.headers["Event"] = ("ChessSim - Nova calibração" if family == CALIBRATED
                                     else "ChessSim - Personalidades homologadas")
            game.headers["ProtocolSHA256"] = version
            game.headers["BookMode"] = version
            game.headers["SearchLimit"] = search_limit(qualified_resources, white.slug, black.slug)
        opening_trace = []
        policy_trace: list[dict] = []
        node = game
        # Calibration calls Rodent with BOTH depth and a wall-clock search
        # budget. A gate-backed game must use the same UCI Limit tuple,
        # otherwise its measured style-lift is based on a different baseline.
        limit = (chess.engine.Limit(
                     depth=depth,
                     time=experimental_policy.gate["engine_seconds_per_position"])
                 if experimental_policy is not None and experimental_policy.gate is not None
                 else chess.engine.Limit(depth=depth) if depth is not None
                 else chess.engine.Limit(time=movetime) if movetime is not None
                 else None)
        clocks = [float(clock[0]), float(clock[0])] if clock else None
        elapsed = [0.0, 0.0]
        opening_moves = {'white': 0, 'black': 0}
        started = time.monotonic()
        interrupted = None
        from .competition_observer import publish
        publish(game, clocks)
        if on_progress is not None:
            on_progress(game)
        # Calibration protocols keep the plain rules they were frozen with.
        finished = (game_outcome if qualified_resources is not None else
                    lambda position: position.outcome(claim_draw=True))
        for ply in range(max_plies):
            if finished(board) is not None:
                break
            if stop_check is not None and stop_check():
                interrupted = "OperatorStop"
                break
            if max_wall_seconds is not None and time.monotonic() - started >= max_wall_seconds:
                interrupted = "WallTimeLimit"
                break
            actor = w if board.turn == chess.WHITE else b
            idx = 0 if board.turn else 1
            turn_limit = (chess.engine.Limit(white_clock=max(0.001, clocks[0]),
                         black_clock=max(0.001, clocks[1]),
                         white_inc=clock[1], black_inc=clock[1],
                         depth=depth) if clock else
                         chess.engine.Limit(depth=experimental_depths[
                             white.slug if board.turn == chess.WHITE else black.slug])
                         if experimental_depths is not None else limit)
            if product_depths is not None:
                turn_limit.depth = product_depths[white.slug if board.turn else black.slug]
            if individual_caps is not None:
                turn_limit.nodes = individual_caps[white.slug if board.turn else black.slug]
            elif node_cap is not None:
                turn_limit.nodes = node_cap
            if qualified_resources is not None and qualified_resources.get("phase_recipes"):
                from .qualified_runtime import turn_limit as qualified_turn_limit
                turn_limit.depth, turn_limit.nodes = qualified_turn_limit(
                    qualified_resources, white.slug if board.turn else black.slug, board)
            if clock:
                guard(turn_limit, clocks[idx], clock[1])
            opening_move = None
            opening_source = None
            if historical_openings:
                from .opening_books import select_book_move
                owner = white.slug if board.turn == chess.WHITE else black.slug
                selected = historical_openings.get(owner)
                if selected is not None:
                    opening_move = select_book_move(selected, board, seed=opening_seed,
                                                    game_number=round_number,
                                                    min_count=opening_min_count)
                    if opening_move is not None:
                        opening_source = owner
            start = time.monotonic()
            if opening_move is not None:
                actual_move = opening_move
            else:
                # python-chess SimpleEngine._timeout_for(limit) is UNBOUNDED
                # for depth/clock searches (Limit.time is None), even when
                # SimpleEngine.timeout has been shortened. A separate daemon
                # watchdog must close the transport when the game budget ends.
                original_timeout = getattr(actor, "timeout", None)
                deadline_limited = False
                cancel_watchdog = threading.Event()
                watchdog_expired = threading.Event()
                if max_wall_seconds is not None:
                    remaining = max_wall_seconds - (time.monotonic() - started)
                    if remaining <= 0:
                        interrupted = "WallTimeLimit"
                        break
                    if isinstance(original_timeout, (int, float)) and original_timeout > 0:
                        deadline_limited = remaining < original_timeout
                        actor.timeout = min(original_timeout, max(0.001, remaining))

                    def close_on_deadline(engine=actor, stop=cancel_watchdog,
                                          expired=watchdog_expired, seconds=remaining):
                        # Bind this ply's actor/event/deadline immediately.
                        # Otherwise a late-starting worker could see the
                        # NEXT ply's variables and close the wrong process.
                        if not stop.wait(timeout=seconds):
                            expired.set()
                            # SimpleEngine.close is thread-safe and causes the
                            # pending play() to terminate without a UCI bestmove.
                            try:
                                engine.close()
                            except BaseException:
                                pass

                    threading.Thread(
                        target=close_on_deadline, daemon=True,
                        name="chesssim-uci-deadline").start()
                try:
                    result = actor.play(board, turn_limit, game=game,
                                        info=chess.engine.INFO_NONE)
                except TimeoutError:
                    failed_engine_ids.add(id(actor))
                    interrupted = ("WallTimeLimit" if deadline_limited or
                                   watchdog_expired.is_set() else
                                   "EngineResponseTimeout")
                    break
                except chess.engine.EngineTerminatedError:
                    failed_engine_ids.add(id(actor))
                    interrupted = ("WallTimeLimit" if watchdog_expired.is_set() else
                                   "EngineTerminated")
                    break
                except Exception:
                    if not watchdog_expired.is_set():
                        raise
                    failed_engine_ids.add(id(actor))
                    interrupted = "WallTimeLimit"
                    break
                finally:
                    cancel_watchdog.set()
                    if watchdog_expired.is_set():
                        failed_engine_ids.add(id(actor))
                    if original_timeout is not None and id(actor) not in failed_engine_ids:
                        actor.timeout = original_timeout
                actual_move = result.move
            policy_event = None
            if experimental_policy is not None:
                current_slug = white.slug if board.turn == chess.WHITE else black.slug
                applied = experimental_policy.select(
                    board, slug=current_slug, engine_move=actual_move,
                    round_number=round_number, ply=board.ply() + 1)
                actual_move = applied.move
                policy_event = applied.audit
            spent = time.monotonic() - start
            elapsed[idx] += spent
            if max_wall_seconds is not None and time.monotonic() - started >= max_wall_seconds:
                # A late answer never becomes a legal, scored move: preserve
                # the last accepted checkpoint and flag the run incomplete.
                interrupted = "WallTimeLimit"
                break
            if clocks is not None:
                clocks[idx] -= spent
                if clocks[idx] <= 0:
                    # O último lance não conta; vitória por tempo se o adversário
                    # possui material suficiente para dar mate em princípio.
                    loser_is_white = board.turn == chess.WHITE
                    res = "0-1" if loser_is_white else "1-0"
                    if board.has_insufficient_material(not board.turn):
                        res = "1/2-1/2"
                    game.headers["Result"] = res
                    game.headers["Termination"] = "TimeForfeit"
                    meta = {"round": round_number, "white": white.slug, "black": black.slug,
                            "result": res, "status": "COMPLETED", "termination": "TimeForfeit",
                            "plies": board.ply(), "elapsed_seconds": elapsed, "clock_left": clocks,
                            "opening_moves": opening_moves, "opening_trace": opening_trace,
                             "policy_trace": policy_trace,
                             "policy_counts": trace_summary(policy_trace),
                            "opening_seed": opening_seed if historical_openings else None,
                            "opening_mode": game.headers["BookMode"],
                            "color_order": f"{white.slug}|{black.slug}"}
                    return game, meta
                clocks[idx] += clock[1]
            if actual_move is None or actual_move not in board.legal_moves:
                raise RuntimeError("Motor/repertório devolveu um lance ausente ou ilegal")
            san = board.san(actual_move)
            prefix = f"{board.fullmove_number}." if board.turn else f"{board.fullmove_number}..."
            print(f"{prefix} {san}", flush=True)
            node = node.add_variation(actual_move)
            if policy_event is not None:
                policy_trace.append(policy_event)
                if policy_event["outcome"] == "EXTERNAL_POLICY_OVERRIDE":
                    node.comment = (
                        "Experimental external policy override; Rodent UCI bestmove="
                        + policy_event["rodent_move"] + "; policy="
                        + policy_event["played_move"]
                        + "; Rodent personality is unchanged."
                    )
            if opening_source is not None:
                node.comment = 'ChessSimulation64 historical opening policy (exploratory)'
                opening_moves['white' if board.turn == chess.WHITE else 'black'] += 1
                opening_trace.append({
                    "ply": board.ply() + 1,
                    "player": opening_source,
                    "move": actual_move.uci(),
                    "seed": opening_seed,
                    "round": round_number,
                    "book_source_sha256": historical_openings[opening_source].get("source", {}).get("pgn_sha256"),
                })
            board.push(actual_move)
            if clocks is not None:
                # Standard PGN [%clk] tag: replay and monitor show actual time
                # remaining at this ply, not a guessed rating or engine claim.
                node.set_clock(max(0.0, clocks[idx]))
            publish(game, clocks)
            if on_progress is not None:
                on_progress(game)
            if clocks is not None:
                print(f"Relógios: brancas={clocks[0]:.1f}s | pretas={clocks[1]:.1f}s",
                      flush=True)

        outcome = finished(board)
        if interrupted is not None:
            res, term, status = "*", interrupted, "INCOMPLETE"
        elif outcome is None:
            # Não se inventam empates: partida interrompida fica como inconclusiva.
            res, term, status = "*", "InterruptedAtPlyLimit", "INCOMPLETE"
        else:
            res, term, status = outcome.result(), outcome.termination.name, "COMPLETED"
        game.headers["Result"] = res
        game.headers["Termination"] = term
        meta = {"round": round_number, "white": white.slug, "black": black.slug,
                "result": res, "status": status, "termination": term, "plies": board.ply(),
                "elapsed_seconds": elapsed, "clock_left": clocks, "opening_moves": opening_moves,
                "opening_trace": opening_trace,
                             "policy_trace": policy_trace,
                             "policy_counts": trace_summary(policy_trace),
                "opening_seed": opening_seed if historical_openings else None,
                "opening_mode": game.headers["BookMode"],
                "color_order": f"{white.slug}|{black.slug}"}
        return game, meta
    finally:
        for e in reversed(engines):
            if id(e) in failed_engine_ids:
                # Avoid awaiting UCI 'quit' for an already unresponsive process.
                try:
                    e.close()
                except BaseException:
                    pass
                continue
            try:
                e.quit()
            except BaseException:
                # SimpleEngine.close encerra o transporte, mesmo se o UCI quit falhar.
                pass
            finally:
                try:
                    e.close()
                except BaseException:
                    pass


def play_duel(root: Path, output_dir: Path, white: Player, black: Player,
              *, depth: int | None = 6, movetime: float | None = None,
              reverse: bool = True, max_plies: int = 400,
              clock: tuple[int, int] | None = None, use_books: bool | None = None,
              historical_openings: dict | None = None, opening_seed: int = 2029,
              opening_min_count: int = 1,
              stop_check: Callable[[], bool] | None = None,
              max_wall_seconds: float | None = None,
              experimental_policy: ExperimentalPolicyAdapter | None = None,
              node_cap: int | None = None,
              product_depths: dict[str, int] | None = None,
              qualified_resources: dict | None = None) -> Path:
    if product_depths is not None and (set(product_depths) != {white.slug, black.slug}
            or any(type(v) is not int or not 1 <= v <= (24 if qualified_resources is not None else 20) for v in product_depths.values())
            or (clock is not None and qualified_resources is None)
            or movetime is not None or experimental_policy is not None
            or use_books is not False or (qualified_resources is None and node_cap != 5_000_000)):
        raise ValueError("Invalid product depth configuration")
    if node_cap is not None and (type(node_cap) is not int or node_cap < 1 or experimental_policy is not None):
        raise ValueError("Invalid standalone UCI node cap")
    if qualified_resources is not None:
        from .qualified_runtime import node_caps
        caps = node_caps(qualified_resources, (white.slug, black.slug))
        if node_cap is not None and any(v != node_cap for v in caps.values()):
            raise ValueError("Standalone node cap conflicts with qualified recipe")
    root = root.expanduser().resolve()
    exe, profile_paths = validate(root, white, black)
    if (movetime is not None and (depth is not None or clock is not None)) or (
            depth is None and movetime is None and clock is None):
        raise ValueError("Use depth, movetime ou clock; depth pode limitar clock")
    if clock and (clock[0] <= 0 or clock[1] < 0):
        raise ValueError("Relógio inválido")
    if depth is not None and not 1 <= depth <= 99:
        raise ValueError("Depth fora do intervalo 1..99")
    if movetime is not None and movetime <= 0:
        raise ValueError("Movetime deve ser positivo")
    if max_plies < 1:
        raise ValueError("Max-plies deve ser >= 1")
    if max_wall_seconds is not None and (
            isinstance(max_wall_seconds, bool) or
            not math.isfinite(max_wall_seconds) or max_wall_seconds <= 0):
        raise ValueError("max_wall_seconds deve ser finito e positivo")
    if not 1 <= opening_min_count <= 100:
        raise ValueError('Opening min_count must be 1..100')
    if historical_openings and (use_books is True or (clock == (600, 2) and qualified_resources is None)):
        raise ValueError('Aberturas condicionadas não integram protocolo oficial; execute como desenvolvimento')
    if historical_openings and not all(k in (white.slug, black.slug) for k in historical_openings):
        raise ValueError('Opening book is not bound to a participating player')
    if experimental_policy is not None:
        if clock is not None or use_books is not False or historical_openings:
            raise ValueError("Experimental policy requires books disabled and a development-only duel")
        if set(experimental_policy.bindings) != {white.slug, black.slug}:
            raise ValueError("Experimental policy must be bound to the two duel players")
        if experimental_policy.gate is not None:
            if depth != experimental_policy.gate["engine_depth"] or movetime is not None:
                raise ValueError("Calibrated gate requires its exact UCI depth and no movetime")
            # Bound to the exact UCI build/personality files used during
            # real-data calibration. Fail BEFORE creating any result files.
            calibrated = experimental_policy.gate
            if calibrated["engine_binary_sha256"] != file_hash(exe):
                raise ValueError("Real Rodent binary differs from calibrated gate")
            for slug, profile in profile_paths.items():
                if calibrated["engine_profile_sha256"].get(slug) != file_hash(profile):
                    raise ValueError("Real Rodent profile differs from calibrated gate: " + slug)

    attempt = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    folder = output_dir.expanduser().resolve() / f"{white.slug}-vs-{black.slug}" / attempt
    folder.mkdir(parents=True, exist_ok=False)
    hashes = {"exe": file_hash(exe)}
    book_hashes = official_book_hashes(root, profile_paths) if use_books else {}
    for slug, path in profile_paths.items():
        hashes[slug] = file_hash(path)
    games: list[chess.pgn.Game] = []
    summary = {"status": "RUNNING", "protocol": (OFFICIAL.json() if clock == (600, 2) else
               {"version":"v06-experimental-clock","time_control":f"{clock[0]}+{clock[1]}",
                "historical_mode_strength_verified":False} if clock else "development"), "attempt": attempt, "players": [white.slug, black.slug],
               "engine_path": str(exe), "file_hashes": hashes,
               "book_hashes": book_hashes,
               "historical_opening_policy": ("EXPLORATORY_POSITION_CONDITIONED" if historical_openings else "DISABLED"),
               "opening_seed": opening_seed if historical_openings else None,
               "node_cap": node_cap,
               "product_depths": product_depths,
               "experimental_learned_policy": (
                    experimental_policy.manifest() if experimental_policy is not None
                    else {"status": "DISABLED"}),
               "variation_control": {
                   "historical_opening_seed_effective": bool(historical_openings),
                   "internal_uci_book": use_books,
                   "colors_reversed": reverse,
                   "warning": ("An opening seed has no effect without the external historical opening policy; "
                               "internal engine book/engine search randomness is not controlled by this seed."),
               },
               "games": [], "diversity": audit_mainlines([])[1]}
    if qualified_resources is not None:
        summary["protocol"] = {"version": qualified_resources["version"], "historical_mode_strength_verified": False}
        summary["qualified_resources"] = qualified_resources
        summary["historical_opening_policy"] = "QUALIFIED_PRODUCT_V1"
    _atomic_text(folder / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                 durable=os.name == "posix")
    lineups = [(white, black)] + ([(black, white)] if reverse else [])
    try:
        for i, (w, b) in enumerate(lineups, 1):
            if stop_check is not None and stop_check():
                break
            print(f"\n=== Jogo {i}: {w.name} (brancas) x {b.name} (pretas) ===", flush=True)

            def checkpoint(partial_game: chess.pgn.Game) -> None:
                # O arquivo .partial é uma evidência, nunca um resultado válido.
                _atomic_text(folder / f"jogo_{i}.partial.pgn",
                             str(partial_game) + "\n\n")

            game, meta = _play_one(root, exe, w, b, depth, movetime, max_plies, i, hashes,
                                   clock=clock, use_books=use_books,
                                   historical_openings=historical_openings,
                                   opening_seed=opening_seed, opening_min_count=opening_min_count,
                                   stop_check=stop_check, on_progress=checkpoint,
                                   max_wall_seconds=max_wall_seconds,
                                   experimental_policy=experimental_policy, node_cap=node_cap,
                                   product_depths=product_depths, qualified_resources=qualified_resources)
            if qualified_resources is not None:
                from .qualified_runtime import verify_openings
                verify_openings(game, w.slug, b.slug, historical_openings, opening_seed, i)
            digest, plies = mainline_identity(game)
            if plies != meta["plies"]:
                raise RuntimeError("PGN/mainline ply count disagrees with engine record")
            meta.update({"mainline_sha256": digest, "source": f"game_{i}"})
            games.append(game)
            _atomic_text(folder / f"jogo_{i}.pgn", str(game) + "\n\n",
                         durable=os.name == "posix")
            _atomic_text(folder / "duelo.pgn", "\n\n".join(str(g) for g in games) + "\n\n",
                         durable=os.name == "posix")
            summary["games"].append(meta)
            summary["games"], summary["diversity"] = audit_mainlines(summary["games"])
            _atomic_text(folder / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                 durable=os.name == "posix")
            print(f"Resultado: {meta['result']} ({meta['termination']})", flush=True)
            # Partidas limitadas por plies continuam úteis para auditoria de
            # diversidade; somente parada/timeout operacional cancela o par.
            if meta["termination"] in {
                    "OperatorStop", "WallTimeLimit", "EngineResponseTimeout",
                    "EngineTerminated"}:
                break
        summary["status"] = ("COMPLETED" if len(summary["games"]) == len(lineups)
                             and all(g["status"] == "COMPLETED" for g in summary["games"])
                             else "INCOMPLETE")
    except BaseException as ex:
        summary["status"] = "FAILED"
        summary["error"] = f"{type(ex).__name__}: {ex}"
        raise
    finally:
        _atomic_text(folder / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                 durable=os.name == "posix")
        print(f"\nArquivos do confronto: {folder}", flush=True)
    return folder
