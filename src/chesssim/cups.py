"""Local Cup orchestrator (#58): auditable knockout and five-player women's league.

No uncontrolled executable paths, invented UCI moves, imported ratings or
historical-strength promises. Persist only verified completed games.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from threading import Event, RLock, Thread
import json
import re
import secrets

import chess.pgn

from .catalog import find_player
from .cup_rules import (
    CANDIDATES_SOURCE, CupInput, STAGES, candidates_decision,
    candidates_game, candidates_rules, checksum,
    normalize, projected_game, seed_slots, stage_game, women_schedule,
)
from .cup_games import play_cup_game
from .endgame import proven_outcome
from .cup_variety import POLICY, MAX_ATTEMPTS, RETRIES_PER_RUN, opening_seed, completed_mainlines
from .game_diversity import mainline_identity
from .game_slots import GameSlots, Session
from .matches import _atomic_text, file_hash
from .qualified_runtime import MODE, MODES, RETIRED, ALL_VERSIONS, is_retired, new_event, resolve as resolve_qualified, unavailable, verify_headers

SCHEMA = "chesssim-cup-v1"
RECEIPT_SCHEMA = "chesssim-cup-game-v1"
MAX_CUP_GAMES = 4096
MAX_CUP_PGN_BYTES = 2_000_000
CUP_RX = re.compile(r"cup-[0-9a-f]{16}\Z")
GAME_RX = re.compile(r"(?:r[0-9]{2}-m[0-9]{2}-(?:s[0-5]-g[12]|c[0-9]{2})|w[0-9]{2}-g0[12])\Z")
HEXSHA = re.compile(r"[0-9a-f]{64}\Z")
SOURCE_URL = "https://calendar.fide.com/event_files/2644/WorldCup2025Regulations.pdf"


class CupBusy(RuntimeError):
    """The Arena cannot run another game or competition concurrently."""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _spec_time(spec: dict) -> str:
    clock = spec["clock"]
    if spec.get("control"):
        control = spec["control"]
        return (f"{control['first_moves']}/{clock[0]}:"
                f"{control['next_moves']}/{control['next_seconds']}")
    if spec["extra_after_40"]:
        return f"40/{clock[0]}:{spec['extra_after_40']}+{clock[1]}"
    if len(clock) == 3:
        return f"{clock[0]}/{clock[1]}+{clock[2]}"
    return f"{clock[0]}+{clock[1]}"


def _pace(clock: list[int]) -> str:
    """Clock that names the pace; Armageddon gives each side its own time."""
    return f"{clock[0]}+{clock[-1]}"


def _format_result(result: str, white: str, black: str) -> dict:
    if result not in ("1-0","0-1","1/2-1/2"):
        raise ValueError("Resultado sem prova")
    return {white: 1 if result == "1-0" else 0.5 if result == "1/2-1/2" else 0,
            black: 1 if result == "0-1" else 0.5 if result == "1/2-1/2" else 0}


class CupManager:
    def __init__(self, root: Path, workspace: Path, *, runner=None,
                 slots: GameSlots | None = None):
        self.root = root
        self.folder = workspace / "cups"
        if self.folder.is_symlink():
            raise ValueError("Diretório de Copas redirecionado")
        self.folder.mkdir(exist_ok=True,parents=True)
        from .competition_observer import Observer
        self.observer = Observer()
        self.runner = runner or play_cup_game
        self._lock = RLock()
        self.slots = slots or GameSlots()
        self._sessions: dict[str, Session] = {}
        self._closed = Event()
        self._pgn_cache: dict[tuple[str,str,str], tuple[int,int,int]] = {}
        self._recover_crashed_sessions()

    @classmethod
    def readonly(cls, workspace: Path) -> "CupManager":
        """Stateless verifier for historical statistics; no mkdir or recovery.

        This intentionally exposes only _manifest/_state/_verify_game and
        never runs __init__, which would mutate the workspace on startup.
        """
        observer = object.__new__(cls)
        observer.folder = workspace / "cups"
        observer._pgn_cache = {}
        return observer

    @property
    def busy(self) -> bool:
        with self._lock:
            return bool(self._sessions)

    def _dir(self, ident: str) -> Path:
        if type(ident) is not str or not CUP_RX.fullmatch(ident):
            raise CupInput("ID de Copa inválido")
        folder = self.folder / ident
        if folder.is_symlink():
            raise CupInput("Diretório de Copa redirecionado")
        return folder

    def _manifest(self, ident: str) -> dict:
        path = self._dir(ident) / "cup.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise CupInput("Copa não encontrada")
        data = json.loads(path.read_text(encoding="utf-8"))
        if (type(data) is not dict or data.get("schema") != SCHEMA or
                data.get("id") != ident or
                data.get("status") not in ("READY","RUNNING","PAUSED","FAILED","COMPLETED") or
                type(data.get("config")) is not dict):
            raise ValueError("Manifesto da Copa incompatível")
        config = data["config"]
        if normalize({k:v for k,v in config.items()
                      if k not in ("format","rules_version","armageddon") and
                      not k.startswith("armageddon_")} |
                     {("armageddon_white_seconds" if k == "white_seconds" else
                       "armageddon_increment_seconds" if k == "increment_seconds" else
                       "armageddon_min_black_seconds" if k == "min_black_seconds" else
                       "armageddon_max_black_seconds" if k == "max_black_seconds" else k):v
                      for k,v in config["armageddon"].items()
                      if k in ("white_seconds","increment_seconds",
                               "min_black_seconds","max_black_seconds")}, allow_retired=True) != config:
            raise ValueError("Regras congeladas foram alteradas")
        resources = data.get("resources")
        if resources is not None and (not isinstance(resources,dict) or
                type(resources.get("engine_sha256")) is not str or
                not HEXSHA.fullmatch(resources["engine_sha256"]) or
                type(resources.get("profile_sha256")) is not dict or
                set(resources["profile_sha256"]) != set(config["participants"]) or
                any(type(v) is not str or not HEXSHA.fullmatch(v)
                    for v in resources["profile_sha256"].values())):
            raise ValueError("Snapshot de recursos da Copa inválido")
        return data

    def _save(self, state: dict) -> None:
        _atomic_text(self._dir(state["id"]) / "cup.json",
                     json.dumps(state,ensure_ascii=False,indent=2,allow_nan=False)+"\n")

    def _recover_crashed_sessions(self) -> None:
        for manifest in sorted(self.folder.glob("cup-*/cup.json")):
            if not CUP_RX.fullmatch(manifest.parent.name):
                continue
            data = self._manifest(manifest.parent.name)
            # A crash may happen between persisting the last immutable receipt
            # and updating cup.json. Recompute the winner from verified receipts
            # before deciding whether the interrupted season must be resumed.
            computed = self._state(data)
            if computed["champion"] is not None and data["status"] != "COMPLETED":
                data["status"] = "COMPLETED"
                data["champion"] = computed["champion"]
                data["current_game"] = None
                data["message"] = "Resultado final recuperado de recibos verificados"
                data["updated_utc"] = utc()
                self._save(data)
            elif data["status"] == "RUNNING":
                data["status"] = "PAUSED"
                data["current_game"] = None
                data["message"] = "Execução interrompida; retome manualmente"
                data["updated_utc"] = utc()
                self._save(data)

    def create(self, raw: object) -> dict:
        if type(raw) is dict:
            raw = dict(raw)
            if "seed" not in raw:
                raw["seed"] = secrets.randbelow(2**31)
            raw["variation_policy"] = POLICY
        try:
            config = normalize(new_event(raw))
        except CupInput:
            raise
        except ValueError as exc:
            raise CupInput(str(exc)) from exc
        with self._lock:
            if self._closed.is_set():
                raise CupBusy("Servidor encerrando")
            ident = "cup-" + secrets.token_hex(8)
            path = self._dir(ident)
            path.mkdir(mode=0o700,exist_ok=False)
            state={
                "schema": SCHEMA, "id": ident, "config": config,
                "status": "READY", "created_utc": utc(),
                "updated_utc": utc(), "resources": None,
                "current_game": None, "message": None,
                "champion": None, "rules_digest": checksum(config),
            }
            self._save(state)
            return {"id":ident,"status":"READY"}

    def _receipts(self, state: dict, *, force: bool = False) -> dict:
        directory = self._dir(state["id"]) / "receipts"
        if directory.is_symlink():
            raise ValueError("Recibos redirecionados")
        entries = {}
        if not directory.exists():
            return entries
        if not directory.is_dir():
            raise ValueError("Recibos inválidos")
        for path in sorted(directory.glob("*.json")):
            if (path.is_symlink() or path.stat().st_size > 8192 or
                    not GAME_RX.fullmatch(path.stem)):
                raise ValueError("Recibo não reconhecido")
            row=json.loads(path.read_text(encoding="utf-8"))
            if (type(row) is not dict or row.get("schema") != RECEIPT_SCHEMA or
                    row.get("cup_id") != state["id"] or row.get("id") != path.stem or
                    type(row.get("sha256")) is not str or
                    checksum({k:v for k,v in row.items() if k!="sha256"})!=row["sha256"]):
                raise ValueError("Recibo corrompido ou incompatível")
            if path.stem in entries:
                raise ValueError("Jogo repetido no histórico")
            entries[path.stem]=row
            if len(entries)>MAX_CUP_GAMES:
                raise ValueError("Quantidade de recibos da Copa excedida")
        return entries

    def _verify_game(self, state: dict, spec: dict, row: dict,
                     *, force: bool = False) -> None:
        cfg = state["config"]
        effective_seed = cfg["seed"]
        if (cfg.get("variation_policy") == POLICY or row.get("variation_policy") == POLICY) and cfg["execution_mode"] == "engine_full":
            effective_seed = opening_seed(state["id"], cfg, spec["id"], row.get("opening_attempt"))
            if row.get("opening_seed") != effective_seed:
                raise ValueError("Semente da tentativa divergente do recibo")
        if (row.get("id") != spec["id"] or
                row.get("round") != spec["round"] or
                row.get("white") != spec["white"] or
                row.get("black") != spec["black"] or
                row.get("stage") != spec["stage"] or
                row.get("clock") != spec["clock"] or
                row.get("color_draw") != spec.get("color_draw") or
                row.get("bid_proof") != spec.get("bid_proof") or
                row.get("source") != cfg["execution_mode"] or
                row.get("result") not in ("1-0","0-1","1/2-1/2")):
            raise ValueError("Recibo não corresponde ao calendário")
        if cfg["execution_mode"] == "fast_statistical":
            if (row.get("pgn") is not None or row.get("pgn_sha256") is not None
                    or row.get("resources") is not None or
                    row.get("clock_left") is not None or
                    row.get("termination") != "SyntheticProjection" or
                    row["result"] != projected_game(cfg,spec)):
                raise ValueError("Projeção sintética adulterada ou fingindo PGN")
            return
        snapshot = state.get("resources")
        if not snapshot or row.get("resources") != {
            "engine_sha256": snapshot["engine_sha256"],
            "white_profile_sha256": snapshot["profile_sha256"][spec["white"]],
            "black_profile_sha256": snapshot["profile_sha256"][spec["black"]],
        }:
            raise ValueError("Proveniência dos perfis da Copa divergente")
        relative = f"games/{spec['id']}.pgn"
        if row.get("pgn") != relative or not HEXSHA.fullmatch(str(row.get("pgn_sha256"))):
            raise ValueError("PGN obrigatório ausente ou incompatível")
        path=self._dir(state["id"])/relative
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError("PGN ausente")
        stat=path.stat()
        if stat.st_size > MAX_CUP_PGN_BYTES:
            raise ValueError("PGN excede limite de segurança")
        signature=(stat.st_ino,stat.st_size,stat.st_mtime_ns)
        key=(state["id"],spec["id"],row["sha256"])
        if not force and self._pgn_cache.get(key)==signature:
            return
        if file_hash(path)!=row["pgn_sha256"]:
            raise ValueError("PGN mudou desde o recibo")
        with path.open(encoding="utf-8") as stream:
            pg=chess.pgn.read_game(stream)
            extra=chess.pgn.read_game(stream)
        if (pg is None or pg.errors or extra is not None or
                pg.headers.get("White") != find_player(spec["white"]).name or
                pg.headers.get("Black") != find_player(spec["black"]).name or
                pg.headers.get("Result") != row["result"] or
                pg.headers.get("Termination") != row["termination"] or
                pg.headers.get("CupGame") != spec["id"] or
                pg.headers.get("CupStage") != spec["stage"] or
                pg.headers.get("TimeControl") != _spec_time(spec) or
                pg.headers.get("RulesVersion") != cfg["rules_version"] or
                pg.headers.get("CupMatch") != spec.get("match_id") or
                pg.headers.get("Round") != str(spec["round"]) or
                pg.headers.get("EngineSHA256") != snapshot["engine_sha256"] or
                pg.headers.get("WhiteProfileSHA256") !=
                snapshot["profile_sha256"][spec["white"]] or
                pg.headers.get("BlackProfileSHA256") !=
                snapshot["profile_sha256"][spec["black"]]):
            raise ValueError("Cabeçalhos ou trajetória de PGN inválidos")
        if cfg.get("personality_mode") in MODES:
            verify_headers(pg, spec["white"], spec["black"], snapshot, effective_seed, spec["round"])
        elif pg.headers.get("PersonalityMode") in ALL_VERSIONS:
            raise ValueError("PGN homologado não pertence à Copa legado")
        if spec.get("color_draw") and (
                pg.headers.get("ColorDrawSHA256") !=
                spec["color_draw"]["sha256"] or
                pg.headers.get("ColorDrawPolicy") !=
                spec["color_draw"]["policy"]):
            raise ValueError("Sorteio independente de cores sem proveniência")
        if spec.get("bid_proof") and (
                pg.headers.get("ArmageddonBlackBid") !=
                str(spec["bid_proof"]["winning_black_seconds"]) or
                pg.headers.get("ArmageddonBlackDrawOdds") != "true" or
                pg.headers.get("BidPolicy") != "synthetic-deterministic-no-UCI-bid"):
            raise ValueError("Proveniência do Armagedom inválida")
        board=pg.end().board()
        if row["termination"]=="TimeForfeit":
            clocks=row.get("clock_left")
            loser=0 if board.turn else 1
            expected=("0-1" if loser==0 else "1-0")
            if board.has_insufficient_material(not board.turn):
                expected="1/2-1/2"
            if (type(clocks) is not list or len(clocks)!=2 or
                    type(clocks[loser]) not in (int,float) or
                    clocks[loser]>0 or row["result"]!=expected):
                raise ValueError("Queda de bandeira sem prova")
        else:
            outcome=proven_outcome(board, row["termination"])
            if outcome is None or outcome.result()!=row["result"]:
                raise ValueError("Resultado não decorre da posição final")
        self._pgn_cache[key]=signature

    def _knockout(self,state:dict, rows:dict, *, force=False) -> dict:
        config=state["config"]
        slots=[(True,s) for s in seed_slots(config)]
        brackets=[]
        next_game=None
        expected_ids=set()
        champion=None
        games_count=0
        completed_matches=0
        rounds=len(slots).bit_length()-1
        def record(match,spec,entry):
            nonlocal games_count
            expected_ids.add(spec["id"])
            self._verify_game(state,spec,entry,force=force)
            games_count+=1
            match["games"].append({
                "id":spec["id"], "stage":spec["stage"],
                "white":spec["white"],"black":spec["black"],
                "result":entry["result"],
                "source":entry["source"],"pgn":entry["pgn"],
                "bid_proof":entry.get("bid_proof"),
                "color_draw":entry.get("color_draw"),
                "finished_utc":entry["finished_utc"],
            })
            for slug,points in _format_result(entry["result"],spec["white"],spec["black"]).items():
                match["score"][slug]+=points
        def play_out(match):
            """Long match: no stages, only games until one player is through."""
            nonlocal next_game
            match["rules"]=candidates_rules(rounds,match["round"])
            while True:
                decision=candidates_decision(match,config,match["games"])
                match["wins"],match["decided_by"]=decision["wins"],decision["decided_by"]
                if decision["winner"]:
                    match["status"]="COMPLETED"
                    return decision["winner"]
                spec=candidates_game(match,config,len(match["games"]))
                match["stage"]=spec["stage"]
                entry=rows.get(spec["id"])
                if entry is None:
                    next_game=next_game or spec
                    match["next_game"]=spec
                    return None
                record(match,spec,entry)
        for round_number in range(1,len(slots).bit_length()):
            matches=[]
            upcoming=[]
            for i in range(0,len(slots),2):
                known_a,a=slots[i]
                known_b,b=slots[i+1]
                ident=f"r{round_number:02d}-m{i//2+1:02d}"
                match={
                    "id":ident,"round":round_number,
                    "players":[a,b] if known_a and known_b else [a if known_a else None,
                                                                b if known_b else None],
                    "winner":None,"status":"WAITING",
                    "stage":None,"score":{a:0,b:0} if a and b else {},
                    "games":[],"next_game":None,
                }
                winner=None
                if known_a and known_b:
                    if a is None or b is None:
                        winner=a or b
                        match["winner"]=winner
                        match["status"]="BYE"
                    else:
                        match["status"]="PENDING"
                        long_match=config["preset"]=="candidates"
                        if long_match:
                            winner=play_out(match)
                        for stage in () if long_match else range(len(STAGES)):
                            descriptor=STAGES[stage]
                            phase_games=[]
                            missing=False
                            for game_index in range(descriptor["games"]):
                                spec=stage_game(match,config,stage,game_index)
                                entry=rows.get(spec["id"])
                                if entry is None:
                                    if next_game is None:
                                        next_game=spec
                                    match["next_game"]=spec
                                    match["stage"]=descriptor["key"]
                                    missing=True
                                    break
                                record(match,spec,entry)
                                phase_games.append(entry)
                            if missing:
                                break
                            if stage==len(STAGES)-1:
                                arm=phase_games[0]
                                winner=(stage_game(match,config,stage,0)["black"]
                                        if arm["result"]=="1/2-1/2" else
                                        arm["white"] if arm["result"]=="1-0" else arm["black"])
                                match["status"]="COMPLETED"
                                match["stage"]=descriptor["key"]
                                break
                            score_a=sum(_format_result(e["result"],e["white"],e["black"])[a]
                                        for e in phase_games)
                            score_b=sum(_format_result(e["result"],e["white"],e["black"])[b]
                                        for e in phase_games)
                            if score_a!=score_b:
                                winner=a if score_a>score_b else b
                                match["status"]="COMPLETED"
                                match["stage"]=descriptor["key"]
                                break
                        if winner:
                            completed_matches+=1
                            match["winner"]=winner
                            match["next_game"]=None
                matches.append(match)
                upcoming.append((winner is not None,winner))
            brackets.append({"round":round_number,"matches":matches})
            slots=upcoming
            if len(matches)==1:
                champion=matches[0]["winner"]
        if set(rows)!=expected_ids:
            raise ValueError("Existem jogos não programados ou duplicados após conclusão")
        # A pairing already under way is decided before another one starts.
        under_way=[m for rd in brackets for m in rd["matches"] if m["games"] and m["next_game"]]
        if under_way:
            next_game=max(under_way,
                          key=lambda m:m["games"][-1]["finished_utc"])["next_game"]
        return {"bracket":brackets,"champion":champion,
                "completed_matches":completed_matches,
                "completed_games":games_count,
                "total_matches":len(config["participants"])-1,
                "next_game":next_game}

    def _women(self,state:dict,rows:dict,*,force=False) -> dict:
        config=state["config"]
        rounds=women_schedule(config)
        used=set()
        standings={
            slug:{"slug":slug,"name":find_player(slug).name,
                  "played":0,"wins":0,"draws":0,"losses":0,"points":0}
            for slug in config["participants"]
        }
        details=[]
        results=[]
        next_game=None
        for rnd in rounds:
            games=[]
            for spec in rnd["games"]:
                entry=rows.get(spec["id"])
                if entry:
                    self._verify_game(state,spec,entry,force=force)
                    used.add(spec["id"])
                    results.append((spec,entry))
                    scores=_format_result(entry["result"],spec["white"],spec["black"])
                    for slug,value in scores.items():
                        item=standings[slug]
                        item["played"]+=1
                        item["points"]+=3 if value==1 else 1 if value==.5 else 0
                        item["wins"]+=value==1
                        item["draws"]+=value==.5
                        item["losses"]+=value==0
                elif next_game is None:
                    next_game=spec
                games.append({
                    **spec,"status":"COMPLETED" if entry else "PENDING",
                    "result":entry["result"] if entry else None,
                    "source":entry["source"] if entry else None,
                    "pgn":entry["pgn"] if entry else None,
                })
            details.append({"round":rnd["round"],"bye":rnd["bye"],"games":games})
        if set(rows)!=used:
            raise ValueError("Jogos femininos fora do calendário")
        # Every ranked row uses completed results only. Head-to-head is
        # meaningful for two tied players only after BOTH encounters ended.
        for item in standings.values():
            item["sb"] = 0.0
            item["h2h"] = None
        h2h = {}
        for spec,entry in results:
            pair = frozenset((spec["white"],spec["black"]))
            h2h.setdefault(pair,[]).append((spec,entry))
            points = _format_result(entry["result"],spec["white"],spec["black"])
            for slug, opponent in ((spec["white"],spec["black"]),
                                   (spec["black"],spec["white"])):
                standings[slug]["sb"] += points[slug]*standings[opponent]["points"]
        groups = {}
        for item in standings.values():
            groups.setdefault((item["points"],item["wins"]),[]).append(item)
        table=[]
        for group_key in sorted(groups,reverse=True):
            members=groups[group_key]
            if len(members)==2:
                pair=frozenset(x["slug"] for x in members)
                encounters=h2h.get(pair,[])
                if len(encounters)==2:
                    for member in members:
                        member["h2h"]=sum(
                            3 if _format_result(e["result"],sp["white"],sp["black"])[
                                member["slug"]]==1 else
                            1 if _format_result(e["result"],sp["white"],sp["black"])[
                                member["slug"]]==.5 else 0
                            for sp,e in encounters)
                    members.sort(key=lambda x:(-x["h2h"],-x["sb"],x["slug"]))
                else:
                    members.sort(key=lambda x:(-x["sb"],x["slug"]))
            else:
                members.sort(key=lambda x:(-x["sb"],x["slug"]))
            table.extend(members)
        for rank,item in enumerate(table,1):
            item["rank"]=rank
        champion=table[0]["slug"] if next_game is None else None
        return {"rounds":details,"standings":table,"champion":champion,
                "completed_games":len(used),"total_games":20,
                "total_matches":20,"completed_matches":len(used),
                "next_game":next_game}

    def _state(self,state:dict,*,force=False) -> dict:
        if state.get("rules_digest")!=checksum(state["config"]):
            raise ValueError("Regras da Copa divergiram da configuração original")
        rows=self._receipts(state)
        if state["config"]["preset"]=="women":
            computed=self._women(state,rows,force=force)
        else:
            computed=self._knockout(state,rows,force=force)
        if state["status"] == "COMPLETED" and (
                computed["champion"] is None or
                state.get("champion") != computed["champion"]):
            raise ValueError("Campeão persistido diverge dos resultados comprovados")
        return {**computed,"game_receipts":rows}

    def _preflight(self,config:dict) -> dict:
        try:
            return resolve_qualified(self.root, config["participants"], config.get("personality_mode", MODE))[-1]
        except (OSError, ValueError, KeyError) as exc:
            raise CupInput(unavailable(config.get("personality_mode", MODE))) from exc

    def _persist_game(self,state:dict,spec:dict,game,meta:dict,
                      *, started_utc:str) -> None:
        method=state["config"]["execution_mode"]
        result=meta["result"]
        if meta["status"]!="COMPLETED" or result not in (
                "1-0","0-1","1/2-1/2"):
            raise RuntimeError("Partida inconclusiva; não será pontuada")
        directory=self._dir(state["id"])
        if not GAME_RX.fullmatch(spec["id"]):
            raise RuntimeError("ID de partida inválido")
        path=directory/"receipts"/(spec["id"]+".json")
        if path.is_symlink() or path.exists():
            raise ValueError("Recibo não pode ser sobrescrito")
        pgn_rel=None
        pgn_sha=None
        resources=None
        if method=="engine_full":
            if game is None or game.errors or game.headers.get("Result")!=result:
                raise ValueError("Jogo UCI não apresenta resultado comprovado")
            if state["config"].get("personality_mode") in MODES:
                verify_headers(game, spec["white"], spec["black"], state["resources"],
                               spec.get("opening_seed", state["config"]["seed"]), spec["round"])
            pgn_rel="games/"+spec["id"]+".pgn"
            pgn_file=directory/pgn_rel
            if pgn_file.parent.is_symlink() or pgn_file.is_symlink():
                raise ValueError("PGN ou diretório de jogos foi redirecionado")
            pgn_file.parent.mkdir(exist_ok=True)
            if pgn_file.exists():
                # Old orphan after a crash is never silently treated as a game.
                orphan=pgn_file.with_name(spec["id"]+".orphan-"+file_hash(pgn_file)[:12]+".pgn")
                if orphan.exists():
                    raise ValueError("Checkpoint órfão duplicado")
                pgn_file.rename(orphan)
            _atomic_text(pgn_file,str(game)+"\n")
            pgn_sha=file_hash(pgn_file)
            resources={
                "engine_sha256":state["resources"]["engine_sha256"],
                "white_profile_sha256":state["resources"]["profile_sha256"][spec["white"]],
                "black_profile_sha256":state["resources"]["profile_sha256"][spec["black"]],
            }
        row={
            **({"variation_policy": POLICY, "opening_seed": spec["opening_seed"],
                "opening_attempt": spec["opening_attempt"]}
               if "opening_seed" in spec else {}),
            "schema":RECEIPT_SCHEMA,"cup_id":state["id"],
            "id":spec["id"],"round":spec["round"],"stage":spec["stage"],
            "white":spec["white"],"black":spec["black"],
            "clock":spec["clock"],"bid_proof":spec.get("bid_proof"),
            "color_draw":spec.get("color_draw"),
            "source":method,"result":result,"termination":meta["termination"],
            "clock_left":meta.get("clock_left"),"pgn":pgn_rel,
            "pgn_sha256":pgn_sha,"resources":resources,
            "started_utc":started_utc,"finished_utc":utc(),
        }
        row["sha256"]=checksum(row)
        path.parent.mkdir(exist_ok=True)
        _atomic_text(path,json.dumps(row,ensure_ascii=False,indent=2,
                                     sort_keys=True,allow_nan=False)+"\n")

    def _next(self,state:dict) -> dict:
        computed=self._state(state)
        if computed["champion"]:
            state["status"]="COMPLETED"
            state["champion"]=computed["champion"]
            state["message"]="Copa concluída"
            self._save(state)
        return computed

    @staticmethod
    def _choose(computed:dict, target:str) -> dict:
        """The next game of the pairing the user picked, in any order."""
        for rd in computed.get("bracket", computed.get("rounds", [])):
            for item in rd.get("matches", rd.get("games", [])):
                if item["id"] != target:
                    continue
                if "players" in item:
                    if item["next_game"]:
                        return item["next_game"]
                    raise CupInput("Este confronto ainda aguarda os classificados"
                                   if item["status"] == "WAITING" else
                                   "Este confronto já foi decidido")
                if item["status"] == "COMPLETED":
                    raise CupInput("Esta partida já foi disputada")
                return {k: v for k, v in item.items()
                        if k not in ("status", "result", "source", "pgn")}
        raise CupInput("Confronto não encontrado nesta Copa")

    def _pick(self, session:Session, computed:dict) -> dict | None:
        """The next game that may start beside the ones being played.

        A pairing already under way comes first, so every tie goes through its
        tie-breaks up to armageddon before a new pairing takes the place.
        """
        if session.started and not session.auto:
            return None
        if "bracket" not in computed:
            return self._pick_round_robin(session, computed)
        playing = {spec["match_id"] for spec in session.games.values()}
        ready = [m for rd in computed["bracket"] for m in rd["matches"]
                 if m["next_game"] and m["id"] not in playing]
        ready.sort(key=lambda m: m["games"][-1]["finished_utc"] if m["games"] else "",
                   reverse=True)  # Stable: untouched pairings keep the bracket order.
        under_way = [m for m in ready if m["games"]]
        ranked = ([m for m in ready if m["id"] == session.first] + under_way +
                  [m for m in ready if m["id"] == session.queued] + ready)
        return ranked[0]["next_game"] if ranked else None

    def _pick_round_robin(self, session:Session, computed:dict) -> dict | None:
        """Games of the current round, or the one the user asked for."""
        occupied = {spec[side] for spec in session.games.values()
                    for side in ("white", "black")}
        pending = [[g for g in rd["games"] if g["status"] != "COMPLETED"]
                   for rd in computed["rounds"]]
        current = next((games for games in pending if games), [])
        asked = [g for wanted in (session.first, session.queued)
                 for games in pending for g in games if g["id"] == wanted]
        for game in asked + current:
            if game["id"] not in session.games and not {game["white"], game["black"]} & occupied:
                return self._choose(computed, game["id"])
        return None

    def run(self, ident:str,*, match:str|None=None, auto:bool=False,
            arena_busy=False) -> dict:
        with self._lock:
            session=self._sessions.get(ident)
            if match is not None and session is not None and not session.hold.is_set():
                self._choose(self._state(self._manifest(ident)),match)
                if any(match in (g["id"],g.get("match_id")) for g in session.games.values()):
                    raise CupInput("Este confronto já está em andamento")
                session.queued=match
                return {"id":ident,"status":"RUNNING","queued":match}
            if session is not None or arena_busy or self._closed.is_set():
                raise CupBusy("Esta Copa já está em andamento" if session is not None else
                              "Termine primeiro o duelo ou a partida em andamento")
            state=self._manifest(ident)
            computed=self._state(state)
            spec=computed["next_game"]
            if not spec or computed["champion"]:
                raise CupInput("Copa não possui partida pendente")
            if match is not None:
                spec=self._choose(computed,match)
            config=state["config"]
            if is_retired(config):
                raise CupInput(RETIRED)
            if config["execution_mode"]=="engine_full":
                resources=self._preflight(config)
                if state["resources"] is not None and resources!=state["resources"]:
                    raise CupInput("Motor ou perfis mudaram desde o início da Copa")
                state["resources"]=resources
            state["status"]="RUNNING"
            state["current_game"]=spec["id"]
            state["message"]=None
            state["updated_utc"]=utc()
            self._save(state)
            session=Session(ident,auto=auto)
            session.first=match
            session.thread=Thread(target=self._play,args=(session,),
                                  name="chesssim-cup",daemon=True)
            self._sessions[ident]=session
            session.thread.start()
            return {"id":ident,"status":"RUNNING","game":spec["id"],
                    "stage":spec["stage"]}

    def _play(self,session:Session) -> None:
        """Play one game or, with auto, keep going until the Cup ends or is paused."""
        ident=session.ident
        def pick(commit:bool) -> dict | None:
            state=self._manifest(ident)
            computed=self._state(state)
            spec=None if computed["champion"] else self._pick(session,computed)
            if spec is not None and commit:
                played=(spec["id"],spec.get("match_id"))
                session.first=None
                if session.queued in played:
                    session.queued=None
                state["current_game"]=next(iter(session.games),spec["id"])
                state["updated_utc"]=utc()
                self._save(state)
            return spec
        try:
            with self._lock:
                method=self._manifest(ident)["config"]["execution_mode"]
            session.drive(None if method=="fast_statistical" else self.slots,
                          self._lock,self._closed,pick,
                          lambda spec:self._play_game(session,spec))
        except Exception as exc:
            self._report(session,exc)
        finally:
            with self._lock:
                try:
                    self._finish(session)
                finally:
                    del self._sessions[ident]

    def _finish(self,session:Session) -> None:
        state=self._manifest(session.ident)
        champion=self._state(state)["champion"] if session.failure is None else None
        if champion:
            state.update(status="COMPLETED",champion=champion,message="Campeão definido")
        elif session.failure:
            state["status"],state["message"]=session.failure
        elif session.interrupted:
            state.update(status="PAUSED",message=(
                "Partida interrompida; ela recomeça do início" if session.interrupted==1 else
                "Partidas interrompidas; elas recomeçam do início"))
        else:
            state.update(status="PAUSED",message="Copa pausada")
        state["current_game"]=None
        state["updated_utc"]=utc()
        self._save(state)

    @staticmethod
    def _report(session:Session,exc:Exception) -> None:
        """The other games finish and count; then the Cup shows the problem."""
        session.fail("FAILED","A partida não pôde ser concluída e não contou para o placar")
        print("Falha na Copa local: "+type(exc).__name__+": "+str(exc),flush=True)

    def _play_game(self,session:Session,spec:dict) -> None:
        ident=session.ident
        try:
            with self._lock:
                state=self._manifest(ident)
                config=state["config"]
            started=utc()
            if config["execution_mode"]=="fast_statistical":
                game=None
                meta={"result":projected_game(config,spec),"status":"COMPLETED",
                      "termination":"SyntheticProjection",
                      "clock_left":None}
            else:
                attempts = self._dir(ident) / "variation"
                for retry in range(RETRIES_PER_RUN):
                    if attempts.is_symlink():
                        raise ValueError("Diretório de tentativas redirecionado")
                    attempts.mkdir(exist_ok=True)
                    prior = list(attempts.glob(spec["id"] + "-a*.json"))
                    attempt = len(prior) + 1
                    if attempt > MAX_ATTEMPTS:
                        raise ValueError("Limite de tentativas desta partida atingido")
                    spec = {**spec, "opening_attempt": attempt,
                            "opening_seed": opening_seed(ident, config, spec["id"], attempt)}
                    attempt_path = attempts / (spec["id"] + f"-a{attempt:04}.json")
                    if attempt_path.exists() or attempt_path.is_symlink():
                        raise ValueError("Tentativa não pode ser sobrescrita")
                    attempt_record = {"attempt": attempt, "seed": spec["opening_seed"], "status": "RUNNING"}
                    _atomic_text(attempt_path, json.dumps(attempt_record))
                    started = utc()
                    clock=spec["clock"]
                    initial=[clock[0],clock[1] if len(clock)==3 else clock[0]]
                    with self.observer.capture(ident,spec,initial):
                        game,meta=self.runner(
                            self.root,spec,config,state["resources"],
                            lambda:session.stop.is_set() or self._closed.is_set())
                    if meta["status"] != "COMPLETED":
                        attempt_record["status"] = "INCOMPLETE"
                        _atomic_text(attempt_path, json.dumps(attempt_record))
                        _atomic_text(attempt_path.with_suffix(".pgn"), str(game) + "\n")
                        break
                    digest, plies = mainline_identity(game)
                    # Read after the game: another competition may have just
                    # finished one between the same two players.
                    known = completed_mainlines(self.folder.parent, spec["white"], spec["black"])
                    duplicate = known.get(digest) if plies else None
                    attempt_record.update(status="DUPLICATE" if duplicate else "DISTINCT",
                                          mainline_sha256=digest, duplicate_of=duplicate)
                    if duplicate:
                        _atomic_text(attempt_path.with_suffix(".pgn"), str(game) + "\n")
                    _atomic_text(attempt_path, json.dumps(attempt_record))
                    if not duplicate:
                        break
                    if session.stop.is_set() or retry == RETRIES_PER_RUN - 1:
                        session.fail("PAUSED","A partida saiu repetida e não contou para o placar")
                        return
                    with self._lock:
                        state=self._manifest(ident)
                        state["message"]="A partida saiu repetida e será jogada de novo"
                        self._save(state)
            if meta["status"]!="COMPLETED" and (session.stop.is_set() or self._closed.is_set()):
                with self._lock:
                    session.interrupted+=1
                return
            with self._lock:
                state=self._manifest(ident)
                self._persist_game(state,spec,game,meta,started_utc=started)
                state["message"]=None
                state["updated_utc"]=utc()
                self._save(state)
        except Exception as exc:
            self._report(session,exc)

    def pause(self,ident:str) -> dict:
        with self._lock:
            session=self._sessions.get(ident)
            if session is None:
                raise CupBusy("Esta Copa não está em execução")
            many=len(session.games)>1
            if not session.hold.is_set():
                session.hold.set()
                return {"id":ident,"pause_requested":True,"stopping":False,
                        "message":"A Copa vai parar quando "+(
                            "as partidas em andamento terminarem" if many else
                            "esta partida terminar")}
            # A second request does not wait for the current games.
            session.stop.set()
            return {"id":ident,"pause_requested":True,"stopping":True,
                    "message":("Partidas interrompidas; elas recomeçam do início" if many else
                               "Partida interrompida; ela recomeça do início")}

    def detail(self,ident:str,*,compact:bool=False) -> dict:
        with self._lock:
            state=self._manifest(ident)
            summary=self._state(state)
            cfg=state["config"]
            total=summary["total_matches"]
            session=self._sessions.get(ident)
            overview={
                "schema":SCHEMA,"id":ident,"name":cfg["name"],"edition":cfg["edition"],
                "preset":cfg["preset"],"format":cfg["format"],
                "execution_mode":cfg["execution_mode"],
                "participants_count":len(cfg["participants"]),
                "completed_games":summary["completed_games"],
                "completed_matches":summary["completed_matches"],
                "total_matches":total,"champion":summary["champion"],
                "status":state["status"],"current_game":state["current_game"],
                "message":state.get("message"),
                "pause_requested":session is not None and session.hold.is_set(),
                "queued":session.queued if session else None,
                "live":list(session.games) if session else [],
                "available_pgn":sum(bool(x["pgn"]) for x in summary["game_receipts"].values()),
            }
            if compact:
                return overview
            rows=summary.pop("game_receipts")
            return {
                **overview,**summary,"config":cfg,"created_utc":state["created_utc"],
                "updated_utc":state["updated_utc"],
                "next_game":summary["next_game"],
                "source_warning":("Projeção sintética sem jogo UCI/PGN/Elo"
                                  if cfg["execution_mode"]=="fast_statistical" else
                                  "Motor Rodent IV: fidelidade histórica não comprovada"),
                "presets_version":cfg["rules_version"],
                "recent":[{
                    "id":r["id"],"round":r["round"],"stage":r["stage"],
                    "white":r["white"],"black":r["black"],"result":r["result"],
                    "pgn":bool(r["pgn"]), "source":r["source"],
                    "finished_utc":r["finished_utc"],
                } for r in list(rows.values())[-40:]]
            }

    def list(self) -> dict:
        with self._lock:
            leagues=[]
            for file in sorted(self.folder.glob("cup-*/cup.json"),
                               key=lambda p:p.stat().st_mtime,reverse=True):
                if CUP_RX.fullmatch(file.parent.name):
                    leagues.append(self.detail(file.parent.name,compact=True))
            return {"schema":SCHEMA,"cups":leagues}

    def export(self,ident:str,fmt:str) -> tuple[bytes,str]:
        with self._lock:
            state=self._manifest(ident)
            self._pgn_cache.clear()
            summary=self._state(state,force=True)
            rows=summary.pop("game_receipts")
            if fmt=="json":
                return (json.dumps({
                    "schema":SCHEMA,
                    "cup":self.detail(ident),
                    "completed_games":list(rows.values()),
                    "source":(CANDIDATES_SOURCE if state["config"]["preset"]=="candidates"
                              else SOURCE_URL),
                },ensure_ascii=False,indent=2,allow_nan=False).encode("utf-8"),
                        "application/json; charset=utf-8")
            if fmt!="pgn":
                raise CupInput("Formato de exportação desconhecido")
            games=[x for x in rows.values() if x["pgn"]]
            if not games:
                raise CupInput("Não existem PGNs reais comprovados")
            content=[]
            for entry in games:
                p=self._dir(ident)/entry["pgn"]
                if p.parent.is_symlink() or p.is_symlink():
                    raise ValueError("PGN redirecionado após auditoria")
                content.append(p.read_text(encoding="utf-8"))
            return ("\n".join(content).encode("utf-8"),
                    "application/x-chess-pgn; charset=utf-8")

    def observe(self, ident, game_id=None):
        from .competition_observer import verified_playback
        with self._lock:
            state = self._manifest(ident)
            summary = self._state(state)
            rows = summary["game_receipts"]
            if game_id is not None:
                if not GAME_RX.fullmatch(game_id):
                    raise CupInput("Partida inválida")
                live = self.observer.get(ident, game_id)
                if live is not None:
                    return live
                entry = rows.get(game_id)
                if entry and entry["pgn"]:
                    clock = entry["clock"]
                    initial = [clock[0], clock[1] if len(clock)==3 else clock[0]]
                    return verified_playback(self._dir(ident)/entry["pgn"], entry, initial)
                return {"status": "UNAVAILABLE"}
            games = [{"id": k, "white": v["white"], "black": v["black"],
                      "status": "COMPLETED", "result": v["result"], "pgn": bool(v["pgn"])}
                     for k,v in sorted(rows.items())]
            pending = []
            for rd in summary.get("bracket", summary.get("rounds", [])):
                if "matches" in rd:
                    pending.extend(m["next_game"] for m in rd["matches"] if m["next_game"])
                else:
                    pending.extend(g for g in rd.get("games", []) if g["id"] not in rows)
            live = self.observer.ids(ident)
            for g in games:
                g["pace"] = _pace(rows[g["id"]]["clock"])
            for spec in pending:
                if spec["id"] not in rows:
                    games.append({**spec, "pace": _pace(spec["clock"]),
                                  "status": "RUNNING" if spec["id"] in live else "PENDING"})
            games.sort(key=lambda g: g["id"])
            for g in games:
                g.update(white_name=find_player(g["white"]).name, black_name=find_player(g["black"]).name)
            return {"games": games, "live": live}

    def replay(self,ident:str,game_id:str) -> dict:
        with self._lock:
            if not GAME_RX.fullmatch(game_id):
                raise CupInput("Identificador de partida inválido")
            state=self._manifest(ident)
            summary=self._state(state)
            entry=summary["game_receipts"].get(game_id)
            if not entry or not entry["pgn"]:
                raise CupInput("Partida real não disponível para replay")
            path=self._dir(ident)/entry["pgn"]
            if path.parent.is_symlink() or path.is_symlink():
                raise ValueError("PGN redirecionado após auditoria")
            with path.open(encoding="utf-8") as stream:
                game=chess.pgn.read_game(stream)
            board=game.board()
            states=[{"fen":board.fen(),"last":None,"turn":"white"}]
            moves=[]
            for node in game.mainline():
                uci=node.move.uci()
                san=board.san(node.move)
                board.push(node.move)
                moves.append({"san":san,"uci":uci,"clock":node.clock()})
                states.append({"fen":board.fen(),"last":[uci[:2],uci[2:4]],
                               "turn":"white" if board.turn else "black"})
            return {"schema":"chesssim-cup-replay-v1","game":entry,
                    "states":states,"moves":moves}

    def shutdown(self) -> None:
        self._closed.set()
        with self._lock:
            workers=[session.thread for session in self._sessions.values()]
        for worker in workers:
            # Keep the workspace execution lock until the UCI workers stop.
            # Releasing the lock while an old worker writes receipts is unsafe.
            worker.join()
