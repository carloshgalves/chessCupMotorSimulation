"""Second family of playable engines: 64 budgets calculated once per phase.

The homologated registry answers "did this recipe pass a reserved test?". This
one answers "which budget reproduces the quality the player showed at the
peak?", from every position measured so far (docs/DIRECT_CALIBRATION.md). Its
engines are experimental until a league confirms them, so they live in their
own registry, bundle and version and never replace a homologated asset.

Opening books have two layers. The player's own choices come first. Where they
end, moves already played in the player's lifetime follow, never later ones.
"""
import argparse
import base64
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import chess

from .catalog import load_roster
from .fischer_full_games import digest
from .matches import file_hash
from .opening_books import SCHEMA as BOOK_SCHEMA, position_token

SCHEMA = "chesssim-calibrated-game-assets-v1"
OPENINGS_SCHEMA = "chesssim-calibrated-openings-v1"
# The first file is frozen: it proves the events played before the correction.
REGISTRIES = {"calibrated-historical-v1": "calibrated_game_assets.json",
              "calibrated-historical-v2": "calibrated_game_assets_v2.json"}
OPENINGS = "calibrated_openings.json"
# Separate only to respect the repository limit of 3 MiB per file.
ERA_OPENINGS = "calibrated_openings_era.json"
STATUS = "EXPERIMENTAL_CALCULATED"
MAX_PLIES = 16
# The era layer keeps moves of the last decades before the end of the peak.
ERA_YEARS = 40
ERA_MIN_COUNT = 2
ERA_MIN_SHARE = 0.08
# The pinned Rodent build aborts with more than 99 registered personalities.
MAX_PERSONALITIES = 99

_checked = {}


def _data(name):
    return files("chesssim.data").joinpath(name)


def check_asset(slug, asset):
    """Reject a registry entry whose recipe, profile or evidence is incomplete."""
    from .qualified_runtime import CALIBRATED_NODE_CAP, asset_node_cap, asset_phase_recipes
    profile = sha256(base64.b64decode(asset["profile_base64"], validate=True)).hexdigest()
    recipes = asset_phase_recipes(asset, CALIBRATED_NODE_CAP)
    start, end = asset["period"]
    if (asset["status"] != STATUS or recipes is None
            or asset["alias"] != alias(slug, profile) or profile != asset["hashes"]["profile"]
            or asset_node_cap(asset, CALIBRATED_NODE_CAP) != max(r["cap"] for r in recipes.values())
            or asset["depth"] != max(r["depth"] for r in recipes.values())
            or type(start) is not int or type(end) is not int or start > end
            or len(asset["historical_book_digest"]) != 64
            or set(asset["estimate"]) != set(recipes)):
        raise ValueError("Motor calculado inválido: " + slug)


def registry(version=None):
    """Checked registry, read again only when its file changes. Read-only."""
    from .qualified_runtime import CALIBRATED_VERSION
    name = REGISTRIES[version or CALIBRATED_VERSION]
    stat = _data(name).stat()
    key = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
    if name not in _checked or _checked[name][0] != key:
        doc = json.loads(_data(name).read_text(encoding="utf-8"))
        if doc["schema"] != SCHEMA or set(doc["players"]) - {p.slug for p in load_roster()}:
            raise ValueError("Registro da nova calibração inválido")
        for slug, asset in doc["players"].items():
            check_asset(slug, asset)
        _checked[name] = (key, doc["players"])
    return _checked[name][1]


def alias(slug, profile_sha256):
    return "Cal" + "".join(part.capitalize() for part in slug.split("-")) + profile_sha256[:8]


def bundle_name():
    from .qualified_runtime import CALIBRATED_VERSION
    raw = json.dumps(registry(), sort_keys=True, separators=(",", ":")).encode()
    return CALIBRATED_VERSION + "-" + sha256(raw).hexdigest()[:16]


def era_choices(moves, end):
    """Moves of one position known by ``end``, without rare or isolated tries."""
    counts = {move: sum(n for year, n in seen if end - ERA_YEARS <= year <= end)
              for move, seen in moves.items()}
    total = sum(counts.values())
    return {m: n for m, n in counts.items() if n >= max(ERA_MIN_COUNT, ERA_MIN_SHARE * total)}


@lru_cache(maxsize=1 << 15)
def _place(line):
    """Color to move and book key after the moves of ``line``."""
    board = chess.Board()
    for text in line.split():
        board.push_uci(text)
    return "white" if board.turn else "black", position_token(board)


def _own_positions(color, lines, avoid):
    """Count the player's moves in every position of their own games."""
    positions = defaultdict(Counter)
    for line in lines:
        board = chess.Board()
        for text in line.split():
            if board.turn == (color == "white"):
                token = position_token(board)
                if text not in avoid.get(token, ()):
                    positions[token][text] += 1
            board.push_uci(text)
    return {token: dict(sorted(moves.items())) for token, moves in positions.items()}


def build_book(slug, asset, openings):
    """The player's own choices, then what had been played by the end of the peak."""
    own = openings["players"][slug]
    # Gross mistakes and explicit exclusions, by position: transpositions count.
    avoid = {_place(line)[1]: moves for line, moves in own["avoid"].items()}
    positions = {color: _own_positions(color, own["lines"][color], avoid)
                 for color in ("white", "black")}
    own_positions = {c: len(v) for c, v in positions.items()}
    for line, moves in openings["era"].items():
        color, token = _place(line)
        choices = {m: n for m, n in era_choices(moves, asset["period"][1]).items()
                   if m not in avoid.get(token, ())}
        if choices:
            positions[color].setdefault(token, dict(sorted(choices.items())))
    return {"schema": BOOK_SCHEMA, "player": slug, "match_name": own["match_name"],
            "policy": {"max_plies": MAX_PLIES, "never_engine_verified": False,
                       "layers": ["own_repertoire", "era_knowledge"], "era_until": asset["period"][1]},
            "source": {**own["source"], "own_positions": own_positions,
                       "era_source": openings["era_source"]},
            "positions": {c: dict(sorted(v.items())) for c, v in positions.items()}}


def openings():
    doc = json.loads(_data(OPENINGS).read_text(encoding="utf-8"))
    era = json.loads(_data(ERA_OPENINGS).read_text(encoding="utf-8"))
    if doc["schema"] != OPENINGS_SCHEMA or era["schema"] != OPENINGS_SCHEMA:
        raise ValueError("Repertórios da nova calibração inválidos")
    return {**doc, "era": era["era"]}


def prepare(root):
    """Install the 64 engines next to the others; nothing existing is changed."""
    from .qualified_runtime import CALIBRATED, resolve_bundle
    root = Path(root).resolve(strict=True)
    target = root / bundle_name()
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    players, moves = registry(), openings()
    engine = file_hash(root / "rodent-iv-plain.exe")
    if any(a["hashes"]["rodent"] != engine for a in players.values()):
        raise ValueError("Rodent executável diferente do medido")
    with TemporaryDirectory(prefix=".calibrated-", dir=root) as tmp:
        folder = Path(tmp) / "bundle"
        personalities, books = folder / "personalities", folder / "qualified-books"
        personalities.mkdir(parents=True)
        books.mkdir()
        shutil.copy2(root / "rodent-iv-plain.exe", folder / "rodent-iv-plain.exe")
        if (root / "books").is_dir():
            shutil.copytree(root / "books", folder / "books")
        for name in ("simple.txt", "default.txt"):
            if (root / "personalities" / name).is_file():
                shutil.copy2(root / "personalities" / name, personalities / name)
        names = {"Simple": "simple.txt"}
        for slug, asset in players.items():
            names[asset["alias"]] = asset["alias"].lower() + ".txt"
            (personalities / names[asset["alias"]]).write_bytes(base64.b64decode(asset["profile_base64"]))
            # The digest identifies a book already audited when it was calculated.
            book = build_book(slug, asset, moves)
            if digest(book) != asset["historical_book_digest"]:
                raise ValueError("Repertório calculado divergente: " + slug)
            (books / (slug + ".json")).write_text(json.dumps(book, sort_keys=True), encoding="utf-8")
        if len(names) > MAX_PERSONALITIES:
            raise ValueError("Personalidades demais para este Rodent")
        # Only these engines: a longer list overflows a buffer of this build.
        (personalities / "basic.ini").write_text(
            "CLEAR_LOG\nHIDE_OPTIONS\nPERSONALITY_BOOKS\nUCI_ELO\nHIDE_PERSFILE\nPERSONALITY_SET=all\n" +
            "".join(f"{k}={v}\n" for k, v in sorted(names.items())), encoding="utf-8")
        resolve_bundle(folder, sorted(players), CALIBRATED)
        folder.rename(target)
    return target


def main():
    from .qualified_runtime import CALIBRATED, resolve
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("prepare", "check"))
    p.add_argument("--rodent", type=Path, required=True)
    a = p.parse_args()
    if a.action == "prepare":
        print(prepare(a.rodent))
    else:
        resolve(a.rodent, sorted(registry()), CALIBRATED)
        print(f"{len(registry())} motores da nova calibração conferidos: {bundle_name()}")


if __name__ == "__main__":
    main()
