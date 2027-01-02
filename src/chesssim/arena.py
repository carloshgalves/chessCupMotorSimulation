"""Explicit opt-in local arena: one UCI duel at a time, protected POST controls.

The existing chesssim watch server stays read-only. No user-supplied paths,
shell commands or untrusted executable names are accepted by this service.
"""
from __future__ import annotations

from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
import json
import math
import re
import secrets
import threading
import uuid
from urllib.parse import urlsplit, parse_qs

from .catalog import load_roster, find_player
from .custom_profiles import _library as custom_library_path, list_fictional
from .history_profiles import list_history_players, load_history_profile
from .history_games import InvalidCatalogue, UnknownGame, list_games, replay
from .history_stats import player_stats
from .history_archive import archive as player_archive, replay as archive_replay, export_page as archive_export, ArchiveInput
from .representation import RepresentationLab, RepresentationInput
from .competition_rating import rating_report, RATING_POOLS
from .human_game import HumanGame, HumanInput, HumanBusy
from .my_games import listing as personal_listing, replay as personal_replay, pgn as personal_pgn, MyGamesInput
from .game_slots import GameSlots, default_games
from .leagues import LeagueManager, LeagueInput, LeagueBusy
from .cups import CupManager, CupBusy
from .cup_rules import CupInput, presets as cup_presets
from .live_board import SCHEMA, make_handler, snapshot
from .event_journal import EventJournal
from .event_stats import EventStatistics
from .game_rating import GameRatingInput, GameRatings
from .live_eval import LiveEvaluator
from .live_events import MAX_EVENT_CLIENTS, same_origin, stream_events, stream_events_v2
from .matches import _atomic_text, play_duel
from .peak_windows import CLOCK_PRESETS, PROVISIONAL_PEAKS
from .qualified_runtime import (
    CALIBRATED, MODE, SLUGS as QUALIFIED_SLUGS, UNAVAILABLE, bundle_name, mode_slugs,
    new_event, resolve as resolve_qualified, unavailable, validate_mode)

MAX_JSON_BYTES = 4096
ALLOWED_KEYS = {"white", "black", "preset", "reverse", "seed", "max_plies",
                "initial_seconds", "increment_seconds", "personality_mode"}
STATUSES = {"STARTING", "RUNNING", "COMPLETED", "INCOMPLETE", "FAILED", "INTERRUPTED"}


def _rating_query(query: str) -> str | None:
    if not query:
        return "rapid"
    try:
        params = parse_qs(query, strict_parsing=True, keep_blank_values=True)
    except ValueError:
        return None
    if set(params) != {"modality"} or len(params["modality"]) != 1:
        return None
    mode = params["modality"][0]
    return mode if mode in RATING_POOLS else None


class BadLaunch(ValueError):
    """Client-supplied launch configuration is invalid."""


class ArenaBusy(RuntimeError):
    """A previous match is still executing in this local service."""


def _integer(value: object, lower: int, upper: int, name: str) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise BadLaunch(f"{name} deve ser inteiro entre {lower} e {upper}")
    return value


def normalize_config(raw: object) -> dict:
    if not isinstance(raw, dict) or set(raw) - ALLOWED_KEYS:
        raise BadLaunch("Configuração desconhecida ou inválida")
    white = raw.get("white")
    black = raw.get("black")
    if not isinstance(white, str) or not isinstance(black, str):
        raise BadLaunch("Selecione dois jogadores")
    slugs = {p.slug for p in load_roster()}
    if white not in slugs or black not in slugs or white == black:
        raise BadLaunch("Jogadores diferentes e cadastrados são obrigatórios")
    try:
        personality = validate_mode(new_event(raw), (white, black))
    except ValueError as exc:
        raise BadLaunch(str(exc)) from exc
    reverse = raw.get("reverse", True)
    if type(reverse) is not bool:
        raise BadLaunch("Inversão de cores inválida")
    result = {"white": white, "black": black, "mode": MODE, "reverse": reverse,
              "opening_mode": "historical", "depth": None, "movetime": None, "preset": None,
              "max_plies": _integer(raw.get("max_plies", 600), 40, 600, "max_plies"),
              "seed": _integer(raw.get("seed", 2029), 0, 2147483647, "seed"), **personality}
    preset = raw.get("preset")
    if preset is not None:
        if not isinstance(preset, str) or preset not in (set(CLOCK_PRESETS) | {"custom"}):
            raise BadLaunch("Ritmo de relógio inválido")
        if not reverse:
            raise BadLaunch("Confrontos com relógio exigem ambas as cores")
        result["preset"] = preset
    if preset == "custom":
        result["initial_seconds"] = _integer(
            raw.get("initial_seconds"), 60, 14400, "initial_seconds")
        result["increment_seconds"] = _integer(
            raw.get("increment_seconds"), 0, 120, "increment_seconds")
    elif "initial_seconds" in raw or "increment_seconds" in raw:
        raise BadLaunch("Relógio personalizado exige preset custom")
    return result


def _profiles(ready: bool, calibrated_ready: bool = False) -> list[dict]:
    """Roster; only homologated players with the current bundle can play."""
    players = []
    calculated = mode_slugs(CALIBRATED)
    for p in load_roster():
        qualified = p.slug in QUALIFIED_SLUGS
        period = p.peak_period
        hypothesis = PROVISIONAL_PEAKS.get(p.slug)
        if period:
            window = period
            window_status = "CATALOG_REFERENCE_UNVERIFIED"
            justification = "Metadado do catálogo; intervalo não comprova fidelidade do motor."
        elif hypothesis:
            window = f"{hypothesis[0]}–{hypothesis[1]}"
            window_status = "RESEARCH_HYPOTHESIS"
            justification = hypothesis[2]
        else:
            window = None
            window_status = "UNREVIEWED"
            justification = "Sem janela histórica aprovada no catálogo."
        players.append({
            "slug": p.slug, "name": p.name, "group": p.group,
            "alias": p.rodent_alias, "installed": qualified and ready,
            "qualified": qualified,
            "calibrated": p.slug in calculated,
            "calibrated_installed": p.slug in calculated and calibrated_ready,
            "model_status": "QUALIFIED_PRODUCT" if qualified else "PENDING_QUALIFICATION",
            "historically_validated": False,
            "reference_period": window,
            "reference_status": window_status,
            "reference_note": justification,
            "provenance": ("Personalidade homologada: perfil, repertório e busca próprios"
                           if qualified else "Homologação pendente"),
        })
    return players


def _load_json_file(path: Path) -> dict:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError("Manifesto de sessão inválido")
    result = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(result, dict) or
            result.get("schema") != "chesssim-arena-session-v1" or
            result.get("id") != path.parent.name or
            result.get("status") not in STATUSES or
            not isinstance(result.get("config"), dict)):
        raise ValueError("Manifesto de sessão incompatível")
    return result


class ArenaManager:
    def __init__(self, root: Path, workspace: Path, *,
                        custom_library: Path | None = None,
                 max_game_wall_seconds: float = 3600,
                 parallel_games: int | None = None,
                 runner=None):
        # Copas, Ligas and Campeonatos share one number of simultaneous games.
        self.slots = GameSlots(default_games() if parallel_games is None else parallel_games)
        self.root = root.expanduser().resolve(strict=True)
        # Validate optional metadata location before creating or locking the
        # Arena workspace, so invalid opt-in config has zero session effects.
        self.custom_library = None
        if custom_library is not None:
            directory = custom_library_path(custom_library)
            if not directory.is_dir():
                raise ValueError("Biblioteca de personagens personalizada inexistente")
            self.custom_library = directory
        self.workspace = workspace.expanduser().absolute()
        if self.workspace.is_symlink():
            raise ValueError("A pasta da arena não pode ser um link simbólico")
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.workspace = self.workspace.resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError("Saída da arena inválida")
        # Opt-in metadata source; no creation or inspection of identities at
        # server startup. A broken catalog must not block the core Arena.
        if not isinstance(max_game_wall_seconds, (float, int)) or (
                not math.isfinite(max_game_wall_seconds) or
                not 30 <= max_game_wall_seconds <= 86400):
            raise ValueError("Limite de duração deve estar entre 30 e 86400 segundos")
        self.max_game_wall_seconds = float(max_game_wall_seconds)
        self.runner = runner or play_duel
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._active = False
        self._thread: threading.Thread | None = None
        self._selected: Path | None = None
        candidates = sorted(self.workspace.glob("session-*/session.json"))
        if candidates:
            chosen = candidates[-1]
            if chosen.parent.parent.resolve() != self.workspace:
                raise ValueError("Sessão fora da arena")
            _load_json_file(chosen)
            self._selected = chosen.parent
        # Pré-voo da sessão concluído; só agora reter o bloqueio do workspace.
        # Erros de leitura anteriores não deixam a arena bloqueada.
        from .tournament import _lock
        self._process_lock = _lock(self.workspace)
        self._process_lock.__enter__()
        self._process_lock_closed = False
        self.evaluator = LiveEvaluator()
        self._qualified_bundle = self.root / bundle_name()
        self._calibrated_bundle = self.root / bundle_name(CALIBRATED)
        try:
            self.human = HumanGame(self.root, self.workspace,
                                   max_wall_seconds=self.max_game_wall_seconds)
            try:
                self.leagues = LeagueManager(self.root, self.workspace, slots=self.slots)
                try:
                    self.cups = CupManager(self.root, self.workspace, slots=self.slots)
                    self.representation = RepresentationLab(self.root, self.workspace)
                    self.game_ratings = GameRatings(self.workspace)
                    self.event_stats = EventStatistics(self.workspace, self.cups,
                                                       self.leagues)
                except BaseException:
                    self.leagues.shutdown()
                    raise
            except BaseException:
                self.human.shutdown()
                raise
        except BaseException:
            self._process_lock_closed = True
            self._process_lock.__exit__(None, None, None)
            raise

    def _save(self, folder: Path, state: dict) -> None:
        _atomic_text(folder / "session.json",
                     json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    def _status_unlocked(self) -> dict | None:
        if self._selected is None:
            return None
        state = _load_json_file(self._selected / "session.json")
        if state["status"] in ("STARTING", "RUNNING") and not self._active:
            state = {**state, "status": "INTERRUPTED"}
        folder = self._duel_folder()
        duel_summary = None
        if folder is not None and (folder / "summary.json").is_file():
            # Checkpoints created by our own engine are atomic; during a
            # third-party/legacy non-atomic write, an active duel may briefly
            # expose an incomplete file. Do not present it as a final result.
            try:
                summary = json.loads((folder / "summary.json").read_text(
                    encoding="utf-8"))
            except json.JSONDecodeError as exc:
                if not self._active:
                    raise ValueError("Resumo de confronto final inválido") from exc
                summary = None
            if summary is not None and not isinstance(summary, dict):
                if not self._active:
                    raise ValueError("Resumo de confronto final inválido")
                summary = None
            if summary is not None:
                games = summary.get("games", [])
                if not isinstance(games, list):
                    if not self._active:
                        raise ValueError("Lista final de partidas inválida")
                    games = []
                duel_summary = {
                    "status": summary.get("status", "UNKNOWN"),
                    "results": [g.get("result") for g in games
                                if isinstance(g, dict)],
                }
        return {"id": state["id"], "status": state["status"],
                "config": state["config"], "created_utc": state["created_utc"],
                "duel": duel_summary,
                "error": state.get("error_code")}

    def status(self) -> dict:
        with self._lock:
            selected = self._status_unlocked()
            ready = self._qualified_bundle.is_dir()
            calibrated_ready = self._calibrated_bundle.is_dir()
            return {"session": selected, "busy": self._active or self.human.busy or
                    self.leagues.busy or self.cups.busy or self.representation.busy,
                    "solo_busy": self._active or self.human.busy or self.representation.busy,
                    "parallel_games": self.slots.limit, "live_games": self.slots.running,
                    "finished_games": self.slots.finished,
                    "duel_busy": self._active, "human_busy": self.human.busy,
                    "league_busy": self.leagues.busy, "cup_busy": self.cups.busy,
                    "representation_busy": self.representation.busy,
                    "players": _profiles(ready, calibrated_ready),
                    "qualified_ready": ready, "calibrated_ready": calibrated_ready,
                    "presets": {name: {"initial_seconds": v[0], "increment_seconds": v[1]}
                                for name, v in CLOCK_PRESETS.items()}}

    def custom_players(self) -> dict:
        """Read-only experimental identities, strictly separate from UCI roster.

        Errors are isolated to the dedicated GET endpoint, not /api/arena.
        """
        if self.custom_library is None:
            return {
                "schema": "chesssim-custom-arena-catalog-v1",
                "configured": False, "players": [],
                "warning": "Biblioteca local não configurada; sem perfis UCI personalizados",
            }
        rows = list_fictional(self.custom_library)
        return {
            "schema": "chesssim-custom-arena-catalog-v1",
            "configured": True,
            "players": [
                {
                    "id": item["id"], "name": item["display_name"],
                    "kind": "fictional-player", "status": item["status"],
                    "revision": item["revision"],
                    "installed": False, "uci_eligible": False,
                    "historically_validated": False,
                    "reason": "Cadastro fictício, sem motor UCI instalado ou validado",
                } for item in rows
            ],
            "warning": (
                "Catálogo somente leitura. Personagens fictícios não podem iniciar "
                "Duelo, Jogar, Copa ou Liga até aprovação de integração UCI."
            ),
        }

    def _duel_folder(self) -> Path | None:
        if self._selected is None:
            return None
        root = self._selected / "duels"
        candidates = sorted(root.glob("*/*/summary.json"))
        if not candidates:
            return None
        path = candidates[-1]
        if path.is_symlink() or path.parent.is_symlink() or (
                path.parent.parent.is_symlink()):
            raise ValueError("Artefato redirecionado por link simbólico")
        if not path.resolve(strict=True).is_relative_to(self._selected.resolve()):
            raise ValueError("Artefato fora da sessão")
        return path.parent

    def state(self) -> dict:
        with self._lock:
            folder = self._duel_folder()
        if folder is None:
            return {"schema": SCHEMA, "mode": "duel", "tournament": None,
                    "duel": None, "server_time": datetime.now(timezone.utc).isoformat()}
        return snapshot(folder)

    def launch(self, raw: object) -> dict:
        config = normalize_config(raw)
        with self._lock:
            if (self._active or self.human.busy or self.leagues.busy or
                    self.cups.busy or self.representation.busy):
                raise ArenaBusy("Já existe execução de motor em andamento")
            white, black = (find_player(config[x]) for x in ("white", "black"))
            try:
                resources = resolve_qualified(self.root, (white.slug, black.slug),
                                              config["personality_mode"])[-1]
            except (OSError, ValueError, KeyError) as exc:
                raise BadLaunch(unavailable(config["personality_mode"])) from exc
            ident = "session-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:12]
            folder = self.workspace / ident
            folder.mkdir(mode=0o700, exist_ok=False)
            state = {
                "schema": "chesssim-arena-session-v1",
                "id": ident, "created_utc": datetime.now(timezone.utc).isoformat(),
                "status": "STARTING", "config": config,
                "qualified_resources": resources,
            }
            self._save(folder, state)
            self._selected = folder
            self._active = True
            self._stop = threading.Event()
            thread = threading.Thread(
                target=self._execute, args=(folder, state, white, black, self._stop),
                name="chesssim-arena-duel", daemon=False)
            self._thread = thread
            thread.start()
            return {"id": ident, "status": "STARTING"}

    def _execute(self, folder, session, white, black, stop_event) -> None:
        config = session["config"]
        try:
            session["status"] = "RUNNING"
            self._save(folder, session)
            clock = ((config["initial_seconds"], config["increment_seconds"])
                     if config["preset"] == "custom" else
                     CLOCK_PRESETS[config["preset"]] if config["preset"] else None)
            root, players, books, depths, resources = resolve_qualified(
                self.root, (white.slug, black.slug), config["personality_mode"])
            if resources != session["qualified_resources"]:
                raise ValueError("Recursos homologados mudaram")
            white, black = players[white.slug], players[black.slug]
            wall = self.max_game_wall_seconds
            if clock:
                # The safety budget must outlast both clocks of a legal game.
                wall = max(wall, 2 * clock[0] + config["max_plies"] * clock[1] + 600)
            kwargs = {
                "depth": max(depths.values()), "movetime": None,
                "clock": clock, "reverse": config["reverse"],
                "max_plies": config["max_plies"], "use_books": False,
                "stop_check": stop_event.is_set, "max_wall_seconds": wall,
                "historical_openings": books, "opening_seed": config["seed"],
                "opening_min_count": 1, "node_cap": resources.get("node_cap"),
                "product_depths": depths, "qualified_resources": resources,
            }
            output = self.runner(root, folder / "duels", white, black, **kwargs)
            if not output.resolve().is_relative_to(folder.resolve()):
                raise RuntimeError("Saída do duelo fora da sessão autorizada")
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            if summary.get("qualified_resources") != session["qualified_resources"]:
                raise ValueError("Resultado não vinculado às personalidades homologadas")
            if summary.get("status") not in {"COMPLETED", "INCOMPLETE", "FAILED"}:
                raise RuntimeError("Estado final do duelo não reconhecido")
            session["status"] = summary["status"]
        except Exception as exc:
            # Keep details on the local server stderr, never expose path/stack to UI.
            print(f"Falha do confronto local: {type(exc).__name__}: {exc}", flush=True)
            session["status"] = "FAILED"
            session["error_code"] = "ENGINE_OR_ARTIFACT_FAILURE"
        finally:
            # Publish the terminal checkpoint and clear the busy flag as one
            # observable transition. Readers of status() use this same lock.
            with self._lock:
                try:
                    self._save(folder, session)
                finally:
                    self._active = False

    def human_start(self, raw: object) -> dict:
        with self._lock:
            return self.human.start(
                raw, duel_busy=self._active or self.leagues.busy or
                self.cups.busy or self.representation.busy)

    def human_resume(self, raw: object) -> dict:
        with self._lock:
            return self.human.resume(
                raw, duel_busy=self._active or self.leagues.busy or
                self.cups.busy or self.representation.busy)

    def league_create(self, raw: object) -> dict:
        """A Swiss starts from the current Elo order; equal ratings are drawn."""
        if type(raw) is dict and raw.get("format") == "swiss":
            entrants = raw.get("participants")
            if type(entrants) is list and all(type(s) is str for s in entrants):
                order = entrants.copy()
                secrets.SystemRandom().shuffle(order)
                modality = raw.get("modality", "rapid")
                if type(modality) is str and modality in CLOCK_PRESETS:
                    try:
                        report = rating_report(self.workspace, modality=modality)
                        elo = {r["slug"]: float(r["rating"]) for r in report["ratings"]}
                        order.sort(key=lambda slug: -elo.get(slug, 0))
                    except (OSError, ValueError, TypeError, KeyError):
                        pass  # Without ratings the draw alone decides.
                raw = {"seed": secrets.randbelow(2147483648), **raw, "participants": order}
        return self.leagues.create(raw)

    def league_run(self, ident: str) -> dict:
        with self._lock:
            return self.leagues.run(ident, auto=True, arena_busy=self._active or
                self.human.busy or self.representation.busy)

    def cup_run(self, ident: str, match: str | None = None) -> dict:
        with self._lock:
            return self.cups.run(
                ident, match=match, auto=True, arena_busy=self._active or
                self.human.busy or self.representation.busy)

    def representation_start(self, slug: str, raw: object) -> dict:
        # Serialize the reservation of the shared UCI resource with every
        # other Arena start operation, rather than racing a status() read.
        with self._lock:
            return self.representation.start(
                slug, raw, simulator_busy=bool(
                    self._active or self.human.busy or
                    self.leagues.busy or self.cups.busy))

    def stop(self) -> dict:
        with self._lock:
            if not self._active:
                raise ArenaBusy("Não há confronto em execução")
            self._stop.set()
            return {"stop_requested": True}

    def shutdown(self) -> None:
        self.evaluator.shutdown()
        self.representation.shutdown()
        # Interrupt both before waiting for either.
        self.cups._closed.set()
        self.leagues._shutdown.set()
        self.cups.shutdown()
        self.leagues.shutdown()
        self.human.shutdown()
        with self._lock:
            if self._active:
                self._stop.set()
            thread = self._thread
        try:
            if thread is not None:
                thread.join()
        finally:
            if not self._process_lock_closed:
                self._process_lock_closed = True
                self._process_lock.__exit__(None, None, None)


def _decode_json(body: bytes) -> dict:
    def pairs(items):
        result = {}
        for key, val in items:
            if key in result:
                raise BadLaunch("Campo JSON duplicado")
            result[key] = val
        return result
    try:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=pairs)
    except BadLaunch:
        raise
    except (ValueError, UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise BadLaunch("Corpo JSON inválido") from exc
    if not isinstance(payload, dict):
        raise BadLaunch("Corpo deve ser um objeto JSON")
    return payload


def make_arena_handler(manager: ArenaManager, token: str):
    Base = make_handler(manager.workspace)

    class ArenaHandler(Base):
        server_version = "ChessSimArena/1"

        def _authorized_host(self) -> bool:
            host = self.headers.get("Host")
            return host in {f"127.0.0.1:{self.server.server_port}",
                            f"localhost:{self.server.server_port}"}

        def _json(self, status: int, payload: dict) -> None:
            self._reply(status, json.dumps(payload, ensure_ascii=False,
                                          allow_nan=False).encode("utf-8"),
                        "application/json; charset=utf-8")

        def do_GET(self) -> None:
            if not self._authorized_host():
                self._reply(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            url = urlsplit(self.path)
            observe = re.fullmatch(r"/api/(cups|leagues)/((?:cup|league)-[a-f0-9]{16})/observe(?:/([a-z0-9-]{1,40}))?", url.path)
            if observe and not url.query:
                try:
                    kind, ident, game_id = observe.groups()
                    target = manager.cups if kind == "cups" else manager.leagues
                    self._json(200, target.observe(ident, game_id))
                except (CupInput, LeagueInput) as exc:
                    self._json(404, {"error": str(exc)})
                except (OSError, ValueError, KeyError, TypeError):
                    self._json(503, {"error": "Observação indisponível"})
            elif url.path == "/api/eval":
                if not same_origin(self):
                    self._json(403, {"error": "Origem não autorizada"})
                    return
                try:
                    query = parse_qs(url.query, strict_parsing=True) if url.query else {}
                    if not query:
                        self._json(200, {"available": manager.evaluator.path is not None})
                    elif set(query) != {"fen"} or len(query["fen"]) != 1:
                        raise ValueError("Consulta inválida")
                    else:
                        self._json(200, manager.evaluator.evaluate(query["fen"][0]))
                except ValueError:
                    self._json(400, {"error": "Posição inválida"})
            elif url.path == "/api/cups/presets" and not url.query:
                self._json(200, cup_presets())
            elif url.path == "/api/cups" and not url.query:
                try:
                    self._json(200, manager.cups.list())
                except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Catálogo de Copas indisponível"})
            elif re.fullmatch(
                    r"/api/cups/cup-[0-9a-f]{16}/games/"
                    r"(?:r[0-9]{2}-m[0-9]{2}-(?:s[0-5]-g[12]|c[0-9]{2})|w[0-9]{2}-g0[12])/replay",
                    url.path) and not url.query:
                parts=url.path.split("/")
                try:
                    self._json(200, manager.cups.replay(parts[3],parts[5]))
                except CupInput as exc:
                    self._json(404, {"error": str(exc)})
                except (ValueError, OSError, KeyError, TypeError,
                        json.JSONDecodeError):
                    self._json(503, {"error": "Replay da Copa indisponível"})
            elif re.fullmatch(r"/api/(cups/cup|leagues/league)-[a-f0-9]{16}/stats",
                              url.path) and not url.query:
                _, _, kind, ident, _ = url.path.split("/")
                try:
                    self._json(200, (manager.event_stats.cup if kind == "cups" else
                                     manager.event_stats.league)(ident))
                except (CupInput, LeagueInput) as exc:
                    self._json(404, {"error": str(exc)})
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Estatísticas indisponíveis no momento"})
            elif url.path.startswith("/api/cups/") and not url.query:
                suffix=url.path.removeprefix("/api/cups/")
                export=re.fullmatch(r"(cup-[a-f0-9]{16})/export/(json|pgn)",suffix)
                try:
                    if export:
                        payload,kind=manager.cups.export(export.group(1),export.group(2))
                        self.send_response(200)
                        self.send_header("Content-Type",kind)
                        self.send_header("Content-Length",str(len(payload)))
                        self.send_header("Content-Disposition",
                                         'attachment; filename="chesssim-'+
                                         export.group(1)+'.'+export.group(2)+'"')
                        self.send_header("Cache-Control","no-store")
                        self.send_header("X-Content-Type-Options","nosniff")
                        self.end_headers()
                        self.wfile.write(payload)
                    elif re.fullmatch(r"cup-[a-f0-9]{16}",suffix):
                        self._json(200,manager.cups.detail(suffix))
                    else:
                        self._json(404,{"error":"Copa não encontrada"})
                except CupInput as exc:
                    self._json(404, {"error": str(exc)})
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Dados da Copa inconsistentes"})
            elif url.path == "/api/leagues" and not url.query:
                try:
                    self._json(200, manager.leagues.list())
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Catálogo de ligas indisponível"})
            elif re.fullmatch(r"/api/leagues/league-[a-f0-9]{16}/games", url.path):
                ident = url.path.split("/")[3]
                try:
                    qs = parse_qs(url.query, strict_parsing=True, keep_blank_values=True) if url.query else {}
                    if set(qs) - {"player", "offset", "limit"} or any(
                            len(items) != 1 for items in qs.values()):
                        raise LeagueInput("Filtro de partidas inválido")
                    player = qs.get("player", [None])[0]
                    offset = int(qs.get("offset", ["0"])[0])
                    limit = int(qs.get("limit", ["50"])[0])
                    self._json(200, manager.leagues.history(
                        ident, player=player, offset=offset, limit=limit))
                except (LeagueInput, ValueError):
                    self._json(400, {"error": "Filtro de partidas inválido"})
                except (OSError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Histórico da liga indisponível"})
            elif re.fullmatch(r"/api/leagues/league-[a-f0-9]{16}/round/[0-9]{1,3}", url.path) and not url.query:
                try:
                    parts = url.path.split("/")
                    self._json(200, manager.leagues.round_detail(parts[3], int(parts[5])))
                except LeagueInput as exc:
                    self._json(404, {"error": str(exc)})
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Rodada indisponível"})
            elif url.path.startswith("/api/leagues/") and not url.query:
                league_part = url.path.removeprefix("/api/leagues/")
                export = re.fullmatch(r"(league-[a-f0-9]{16})/export/(json|pgn)", league_part)
                try:
                    if export:
                        payload, kind = manager.leagues.export(export.group(1), export.group(2))
                        # The downloadable artifact is derived solely from the verified ledger.
                        self.send_response(200)
                        self.send_header("Content-Type", kind)
                        self.send_header("Content-Length", str(len(payload)))
                        self.send_header("Content-Disposition",
                                         'attachment; filename="chesssim-' +
                                         export.group(1) + '.' + export.group(2) + '"')
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.end_headers()
                        self.wfile.write(payload)
                    elif re.fullmatch(r"league-[a-f0-9]{16}", league_part):
                        self._json(200, manager.leagues.detail(league_part))
                    else:
                        self._json(404, {"error": "Liga não encontrada"})
                except LeagueInput as exc:
                    self._json(404, {"error": str(exc)})
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Dados da temporada inconsistentes"})
            elif url.path == "/api/my-games":
                try:
                    self._json(200, personal_listing(manager.workspace, url.query))
                except MyGamesInput as exc:
                    self._json(400, {"error": str(exc)})
                except (OSError, ValueError, TypeError, KeyError,
                        json.JSONDecodeError, UnicodeError):
                    self._json(503, {"error": "Minhas Partidas indisponível"})
            elif re.fullmatch(
                    r"/api/my-games/human-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}/(replay|pgn)",
                    url.path) and not url.query:
                ident, kind = url.path.split("/")[3:5]
                try:
                    if kind == "replay":
                        self._json(200, personal_replay(manager.workspace, ident))
                    else:
                        payload = personal_pgn(manager.workspace, ident)
                        self.send_response(200)
                        self.send_header("Content-Type", "application/x-chess-pgn")
                        self.send_header("Content-Length", str(len(payload)))
                        self.send_header("Content-Disposition",
                                         'attachment; filename="' + ident + '.pgn"')
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.end_headers()
                        self.wfile.write(payload)
                except MyGamesInput as exc:
                    self._json(404, {"error": str(exc)})
                except (OSError, ValueError, TypeError, KeyError,
                        json.JSONDecodeError, UnicodeError):
                    self._json(503, {"error": "Partida pessoal indisponível"})
            elif url.path == "/api/competition/game-rating":
                try:
                    query = parse_qs(url.query, strict_parsing=True, keep_blank_values=True)
                    if (set(query) != {"id", "white", "black", "pace"} or
                            any(len(v) != 1 or len(v[0]) > 512 for v in query.values())):
                        raise GameRatingInput("Consulta inválida")
                    self._json(200, manager.game_ratings.lookup(
                        *(query[k][0] for k in ("id", "white", "black", "pace"))))
                except GameRatingInput as exc:
                    self._json(400, {"error": str(exc)})
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Rating indisponível no momento"})
            elif url.path == "/api/competition/ratings":
                modality = _rating_query(url.query)
                if modality is None:
                    self._json(404, {"error": "Modalidade desconhecida"})
                    return
                try:
                    self._json(200, rating_report(manager.workspace,
                                                  modality=modality))
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Elo experimental indisponível"})
            elif url.path.startswith("/api/history/players/") and url.path.endswith("/rating"):
                slug = url.path.removeprefix("/api/history/players/").removesuffix("/rating")
                modality = _rating_query(url.query)
                if modality is None or not slug or "/" in slug:
                    self._json(404, {"error": "Jogador ou modalidade desconhecido"})
                    return
                if slug not in {p.slug for p in load_roster()}:
                    self._json(404, {"error": "Jogador não encontrado"})
                    return
                try:
                    report = rating_report(manager.workspace, modality=modality)
                    row = next(x for x in report["ratings"] if x["slug"] == slug)
                    report["ratings"] = [row]
                    report["slug"] = slug
                    self._json(200, report)
                except (OSError, ValueError, KeyError, TypeError, StopIteration,
                        json.JSONDecodeError):
                    self._json(503, {"error": "Elo experimental indisponível"})
            elif re.fullmatch(r"/api/history/players/[a-z0-9-]{2,48}/archive/export/(json|csv|pgn)",url.path):
                match = re.fullmatch(
                    r"/api/history/players/([a-z0-9-]{2,48})/archive/export/(json|csv|pgn)",url.path)
                try:
                    body, kind, ext = archive_export(
                        manager.workspace, match.group(1), url.query, match.group(2))
                    self.send_response(200)
                    self.send_header("Content-Type",kind)
                    self.send_header("Content-Length",str(len(body)))
                    self.send_header("Content-Disposition",
                        'attachment; filename="chesssim-'+match.group(1)+'-archive.'+ext+'"')
                    self.send_header("Cache-Control","no-store")
                    self.send_header("X-Content-Type-Options","nosniff")
                    self.end_headers()
                    self.wfile.write(body)
                except ArchiveInput as exc:
                    self._json(400,{"error":str(exc)})
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503,{"error":"Exportação do arquivo indisponível"})
            elif re.fullmatch(r"/api/history/players/[a-z0-9-]{2,48}/archive",url.path):
                slug=url.path.split("/")[4]
                try:
                    self._json(200,player_archive(manager.workspace,slug,url.query))
                except ArchiveInput as exc:
                    self._json(400,{"error":str(exc)})
                except (OSError, ValueError, KeyError, TypeError,
                        json.JSONDecodeError):
                    self._json(503,{"error":"Arquivo de partidas indisponível"})
            elif url.path == "/api/history/archive/replay":
                query=parse_qs(url.query,keep_blank_values=True)
                if (set(query)!={"slug","id"} or len(query["slug"])!=1 or
                        len(query["id"])!=1):
                    self._json(400,{"error":"Identificação de replay inválida"})
                else:
                    try:
                        self._json(200,archive_replay(manager.workspace,
                                                    query["slug"][0],query["id"][0]))
                    except ArchiveInput as exc:
                        self._json(404,{"error":str(exc)})
                    except (OSError, ValueError, KeyError, TypeError,
                            json.JSONDecodeError):
                        self._json(503,{"error":"Replay indisponível"})
            elif re.fullmatch(r"/api/history/representation/[a-z0-9-]{2,48}",url.path) and not url.query:
                slug=url.path.rsplit("/",1)[1]
                try:
                    self._json(200,manager.representation.status(slug))
                except RepresentationInput as exc:
                    self._json(404,{"error":str(exc)})
                except (OSError,ValueError,TypeError,KeyError,json.JSONDecodeError):
                    self._json(503,{"error":"Laboratório de representação indisponível"})
            elif url.path == "/api/history/players" and not url.query:
                try:
                    self._json(200, list_history_players())
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Catálogo histórico indisponível"})
            elif url.path.startswith("/api/history/players/") and url.path.endswith("/stats"):
                slug = url.path.removeprefix("/api/history/players/").removesuffix("/stats")
                if url.query or not slug or "/" in slug:
                    self._json(404, {"error": "Jogador não encontrado"})
                    return
                try:
                    self._json(200, player_stats(manager.workspace, slug))
                except ValueError as exc:
                    if str(exc) in {"Slug inválido", "Jogador fora do elenco"}:
                        self._json(404, {"error": "Jogador não encontrado"})
                    else:
                        self._json(503, {"error": "Estatísticas locais indisponíveis"})
                except (OSError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Estatísticas locais indisponíveis"})
            elif url.path.startswith("/api/history/players/") and url.path.endswith("/games"):
                slug = url.path.removeprefix("/api/history/players/").removesuffix("/games")
                if url.query or not slug or "/" in slug:
                    self._json(404, {"error": "Jogador não encontrado"})
                    return
                try:
                    self._json(200, list_games(manager.workspace, slug))
                except ValueError as exc:
                    if str(exc) in {"Slug inválido", "Jogador fora do elenco"}:
                        self._json(404, {"error": "Jogador não encontrado"})
                    else:
                        self._json(503, {"error": "Catálogo de partidas indisponível"})
                except (OSError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Catálogo de partidas indisponível"})
            elif url.path.startswith("/api/history/games/") and url.path.endswith("/replay"):
                game_id = url.path.removeprefix("/api/history/games/").removesuffix("/replay")
                if url.query or not game_id or "/" in game_id:
                    self._json(404, {"error": "Partida não encontrada"})
                    return
                try:
                    self._json(200, replay(manager.workspace, game_id))
                except UnknownGame:
                    self._json(404, {"error": "Partida não encontrada"})
                except (InvalidCatalogue, OSError, KeyError, TypeError,
                        json.JSONDecodeError):
                    self._json(503, {"error": "Replay indisponível"})
            elif url.path.startswith("/api/history/players/"):
                slug = url.path.removeprefix("/api/history/players/")
                if url.query or not slug or "/" in slug:
                    self._json(404, {"error": "Jogador não encontrado"})
                    return
                try:
                    self._json(200, load_history_profile(slug))
                except ValueError as exc:
                    if str(exc) in {"Slug inválido", "Jogador fora do elenco"}:
                        self._json(404, {"error": "Jogador não encontrado"})
                    else:
                        self._json(503, {"error": "Perfil histórico indisponível"})
                except (OSError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Perfil histórico indisponível"})
            elif url.path.startswith("/api/history/portraits/"):
                name = url.path.removeprefix("/api/history/portraits/")
                slug = name.removesuffix(".jpg")
                if url.query or not name.endswith(".jpg") or not slug or "/" in slug:
                    self._reply(404, b"Not Found", "text/plain; charset=utf-8")
                    return
                try:
                    profile = load_history_profile(slug)
                    if profile["portrait"] is None:
                        self._reply(404, b"Not Found", "text/plain; charset=utf-8")
                    else:
                        photo = files("chesssim.data").joinpath(
                            "history", "portraits", slug + ".jpg").read_bytes()
                        self._reply(200, photo, "image/jpeg")
                except (ValueError, OSError, KeyError):
                    self._reply(404, b"Not Found", "text/plain; charset=utf-8")
            elif url.path.startswith("/piece-assets/"):
                # Source-pinned SVG files, allowlisted by the read-only handler.
                super().do_GET()
            elif url.path == "/api/arena/human" and not url.query:
                try:
                    self._json(200, manager.human.state())
                except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Estado do modo Jogar indisponível"})
            elif url.path == "/api/arena/custom-players" and not url.query:
                try:
                    self._json(200, manager.custom_players())
                except (ValueError, OSError, KeyError, TypeError, UnicodeError,
                        json.JSONDecodeError):
                    self._json(503, {"error": "Catálogo personalizado indisponível"})
            elif url.path == "/api/arena":
                try:
                    self._json(200, manager.status())
                except (ValueError, OSError, KeyError, TypeError,
                        json.JSONDecodeError):
                    self._json(503, {"error": "Estado da arena indisponível"})
            elif url.path == "/api/state":
                try:
                    self._json(200, manager.state())
                except (ValueError, OSError, FileNotFoundError,
                        KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Estado do duelo indisponível"})
            elif url.path in ("/api/events", "/api/events/v2"):
                if not same_origin(self):
                    self._json(403, {"error": "Origem não autorizada"})
                    return
                if url.query:
                    self._json(400, {"error": "Consulta de eventos inválida"})
                    return
                try:
                    report = manager.state()
                except (ValueError, OSError, FileNotFoundError,
                        KeyError, TypeError, json.JSONDecodeError):
                    self._json(503, {"error": "Estado do duelo indisponível"})
                    return
                if url.path == "/api/events/v2":
                    stream_events_v2(self, report, manager.state, "arena:live")
                else:
                    stream_events(self, report, manager.state)
            elif url.path in ("/", "/engine-family.js", "/arena.js", "/arena.css", "/history.js", "/history_replay.js", "/history_stats.js", "/competition_rating.js", "/history.css", "/chess-board.js", "/chess-board.css", "/board-preferences.js", "/human-play.js", "/league.js", "/league.css", "/layout.css",
                              "/cup.js", "/cup.css", "/competition-observer.js", "/event-stats.js", "/event-stats.css", "/rating-list.js", "/eval-bar.js", "/eval-bar.css", "/player-bar.js", "/player-bar.css", "/representation.js", "/representation.css",
                              "/history_archive.js", "/history_archive.css", "/my-games.js", "/my-games.css", "/viewer"):
                asset = {"/": "arena.html", "/arena.js": "arena.js", "/engine-family.js": "engine_family.js",
                         "/arena.css": "arena.css", "/history.js": "history.js",
                         "/history_replay.js": "history_replay.js",
                         "/history_stats.js": "history_stats.js",
                         "/competition_rating.js": "competition_rating.js",
                         "/history.css": "history.css",
                         "/chess-board.js": "chess_board.js",
                         "/board-preferences.js": "board_preferences.js",
                         "/human-play.js": "human_play.js",
                         "/league.js": "league.js",
                         "/league.css": "league.css", "/layout.css": "layout.css",
                         "/cup.js": "cup.js", "/cup.css": "cup.css",
                         "/competition-observer.js": "competition_observer.js",
                         "/rating-list.js": "rating_list.js",
                         "/event-stats.js": "event_stats.js", "/event-stats.css": "event_stats.css",
                         "/eval-bar.js": "eval_bar.js", "/eval-bar.css": "eval_bar.css",
                         "/player-bar.js": "player_bar.js", "/player-bar.css": "player_bar.css",
                         "/representation.js": "representation.js",
                         "/representation.css": "representation.css",
                         "/history_archive.js": "history_archive.js",
                         "/history_archive.css": "history_archive.css",
                         "/my-games.js": "my_games.js",
                         "/my-games.css": "my_games.css",
                         "/chess-board.css": "chess_board.css", "/viewer": "monitor.html"}[url.path]
                kind = ("text/html; charset=utf-8" if asset.endswith(".html") else
                        "text/javascript; charset=utf-8" if asset.endswith(".js") else
                        "text/css; charset=utf-8")
                body = files("chesssim.data").joinpath(asset).read_bytes()
                if url.path == "/viewer":
                    # The read-only viewer can be embedded only by this same-origin arena.
                    self.send_response(200)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "SAMEORIGIN")
                    self.send_header("Content-Security-Policy",
                                     "default-src 'none'; script-src 'self'; style-src 'self'; "
                                     "connect-src 'self'; img-src 'self'; object-src 'none'; "
                                     "base-uri 'none'; frame-ancestors 'self'")
                    self.end_headers()
                    self.wfile.write(body)
                elif url.path == "/":
                    # Only the opt-in launcher embeds its own read-only local viewer.
                    self.send_response(200)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Content-Security-Policy",
                                     "default-src 'none'; script-src 'self'; style-src 'self'; "
                                     "connect-src 'self'; img-src 'self'; frame-src 'self'; form-action 'none'; "
                                     "base-uri 'none'; frame-ancestors 'none'")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self._reply(200, body, kind)
            else:
                super().do_GET()  # /app.js, /app.css and nothing else

        def do_POST(self) -> None:
            if not self._authorized_host():
                self._json(403, {"error": "Host não autorizado"})
                return
            route = urlsplit(self.path)
            league_action = re.fullmatch(
                r"/api/leagues/(league-[a-f0-9]{16})/(run|pause)", route.path)
            cup_action = re.fullmatch(
                r"/api/cups/(cup-[a-f0-9]{16})/(run|pause)",route.path)
            representation_action = re.fullmatch(
                r"/api/history/representation/([a-z0-9-]{2,48})/run",route.path)
            if (route.path not in (
                "/api/arena/launch", "/api/arena/stop",
                "/api/arena/human/start", "/api/arena/human/move",
                "/api/arena/human/action", "/api/arena/human/resume",
                "/api/leagues/create", "/api/cups/create",
            ) and league_action is None and cup_action is None and
                    representation_action is None) or route.query:
                self._json(404, {"error": "Rota desconhecida"})
                return
            origins = {f"http://127.0.0.1:{self.server.server_port}",
                       f"http://localhost:{self.server.server_port}"}
            if (self.headers.get("Origin") not in origins or
                    not secrets.compare_digest(self.headers.get("X-Chesssim-Token", ""), token)):
                self._json(403, {"error": "Acesso não autorizado"})
                return
            if (self.headers.get("Content-Type", "").split(";")[0] != "application/json"
                    or self.headers.get("Transfer-Encoding")):
                self._json(415, {"error": "Apenas JSON local é permitido"})
                return
            try:
                size = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                size = -1
            if not 0 <= size <= MAX_JSON_BYTES:
                self._json(413, {"error": "Corpo excede limite"})
                return
            body = self.rfile.read(size)
            if len(body) != size:
                self._json(400, {"error": "Corpo incompleto"})
                return
            try:
                data = _decode_json(body)
                if representation_action:
                    self._json(202,manager.representation_start(
                        representation_action.group(1),data))
                elif route.path == "/api/cups/create":
                    self._json(201, manager.cups.create(data))
                elif cup_action:
                    if cup_action.group(2)=="run":
                        match=data.get("match")
                        if set(data)-{"match"} or not (match is None or (
                                isinstance(match,str) and re.fullmatch(r"[a-z0-9-]{1,40}",match))):
                            raise CupInput("Confronto inválido")
                        self._json(202,manager.cup_run(cup_action.group(1),match))
                    elif data:
                        raise CupInput("Ação da Copa não recebe parâmetros")
                    else:
                        self._json(202,manager.cups.pause(cup_action.group(1)))
                elif route.path == "/api/leagues/create":
                    self._json(201, manager.league_create(data))
                elif league_action:
                    if data:
                        raise LeagueInput("Ação da liga não aceita parâmetros")
                    if league_action.group(2) == "run":
                        self._json(202, manager.league_run(league_action.group(1)))
                    else:
                        self._json(202, manager.leagues.pause(league_action.group(1)))
                elif route.path == "/api/arena/launch":
                    self._json(202, manager.launch(data))
                elif route.path == "/api/arena/stop":
                    if data:
                        raise BadLaunch("Parada não aceita parâmetros")
                    self._json(202, manager.stop())
                elif route.path == "/api/arena/human/start":
                    self._json(201, manager.human_start(data))
                elif route.path == "/api/arena/human/move":
                    self._json(200, manager.human.move(data))
                elif route.path == "/api/arena/human/action":
                    self._json(200, manager.human.action(data))
                else:
                    self._json(200, manager.human_resume(data))
            except (BadLaunch, HumanInput, LeagueInput, CupInput, RepresentationInput) as exc:
                self._json(400, {"error": str(exc)})
            except (ArenaBusy, HumanBusy, LeagueBusy, CupBusy) as exc:
                self._json(409, {"error": str(exc)})
            except (OSError, RuntimeError, ValueError) as exc:
                print(f"Falha operacional local: {type(exc).__name__}: {exc}",
                      flush=True)
                self._json(503, {"error": "Não foi possível iniciar o motor local"})

    return ArenaHandler


def create_server(root: Path, workspace: Path, *, port: int = 8766,
                  custom_library: Path | None = None,
                  max_game_wall_seconds: float = 3600,
                  parallel_games: int | None = None,
                  runner=None):
    if not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("Porta inválida")
    manager = ArenaManager(root, workspace, custom_library=custom_library,
                           max_game_wall_seconds=max_game_wall_seconds,
                           parallel_games=parallel_games,
                           runner=runner)
    token = secrets.token_urlsafe(32)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port),
                                     make_arena_handler(manager, token))
    except BaseException:
        manager.shutdown()
        raise
    server.daemon_threads = True
    server.event_stream_slots = threading.BoundedSemaphore(MAX_EVENT_CLIENTS)
    server.event_journal = EventJournal()
    server.arena_manager = manager
    server.arena_token = token
    return server


def serve(root: Path, workspace: Path, *, port: int = 8766,
          custom_library: Path | None = None,
          max_game_wall_seconds: float = 3600,
          parallel_games: int | None = None) -> None:
    server = create_server(root, workspace, port=port,
                           custom_library=custom_library,
                           max_game_wall_seconds=max_game_wall_seconds,
                           parallel_games=parallel_games)
    print(f"Arena local: http://127.0.0.1:{server.server_port}/#token={server.arena_token}",
          flush=True)
    if not server.arena_manager.status()["qualified_ready"]:
        print(UNAVAILABLE, flush=True)
    print("Token local: não compartilhe o endereço completo. Ctrl+C solicita parada.", flush=True)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.arena_manager.shutdown()
