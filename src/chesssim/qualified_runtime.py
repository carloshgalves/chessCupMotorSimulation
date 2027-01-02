"""Explicit opt-in, local, hash-verified product personality bundle."""
from dataclasses import replace
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import base64
import json
import shutil

from .catalog import find_player
from .matches import file_hash, validate
from .opening_books import load_opening_book, select_book_move
from .registry import add_to_first_set, registered_aliases

MODE = "qualified"
STRENGTH_PARTITION = "strength-equivalence-v1"
# strength_equivalence.CRITERION_SHA256; that module imports this one.
STRENGTH_CRITERION = "525a5fc6086ee5e2e23b949d28aa722abce93f3ee0565a43242b9c4db32bac6f"
# Larger serious-game sample: the attempt sets the interval of the decision.
STRENGTH_EXTENSION = "ba429cd52dbe3d1414d04ac8dce69e9da8a33abcd529bc673a482118e443ea12"
EXTENSION_INTERVALS = {1: (0.90, "ci90"), 2: (0.95, "ci95"), 3: (0.9667, "ci9667")}
# Releases whose exact profile bytes live in the registry.
EMBEDDED_PARTITIONS = frozenset(("cp-global-recovery-v3", STRENGTH_PARTITION))
VERSION = "qualified-product-v1"
NODE_CAP = 5_000_000
# Second family: 64 engines calculated once from every measured position. They
# are experimental, with their own registry, bundle and version.
CALIBRATED = "calibrated"
CALIBRATED_VERSION = "calibrated-historical-v2"
# Finished events stay verifiable against the budgets they were played with.
CALIBRATED_PREVIOUS = ("calibrated-historical-v1",)
CALIBRATED_NODE_CAP = 10_000_000
MODES = (MODE, CALIBRATED)
VERSIONS = {MODE: VERSION, CALIBRATED: CALIBRATED_VERSION}
KNOWN_VERSIONS = {MODE: (VERSION,), CALIBRATED: (CALIBRATED_VERSION, *CALIBRATED_PREVIOUS)}
ALL_VERSIONS = frozenset(v for versions in KNOWN_VERSIONS.values() for v in versions)
NODE_CEILINGS = {MODE: NODE_CAP, CALIBRATED: CALIBRATED_NODE_CAP}
LEGACY_SLUGS = frozenset(("fischer", "tal", "karpov", "kasparov"))
BOOKS = {
    "fischer": ("f6ce8e2f451e7701e3f9ea37a66a6a5688e56fa089172087218e05173fb835af", "bytes"),
    "tal": ("175706169f66e2648dcb8cc79dff50516544eaf057b9b0cc705b3cf0c798f44d", "bytes"),
    "karpov": ("89903c23be426fa7e151117d026588273b9601e682f217b4955dc57e3584d191", "digest"),
    "kasparov": ("cb415b7b928ade70572a5084d968ed17d9ccca451f60614a38d0fd5379a098ba", "digest"),
}
PROFILE_KEYS = {"fischer": "fischer_profile", "tal": "tal_balanced_profile",
                "karpov": "karpov_profile", "kasparov": "kasparov_profile"}


def resource_mode(resources):
    """Family of a recorded snapshot; old ones without a mode are homologated."""
    mode = resources.get("personality_mode", MODE)
    if mode not in MODES:
        raise ValueError("Modo de personalidade inválido")
    return mode


def resource_version(resources):
    """Version of a recorded snapshot; old homologated ones may omit it."""
    mode = resource_mode(resources)
    version = resources.get("version", VERSIONS[mode])
    if version not in KNOWN_VERSIONS[mode]:
        raise ValueError("Versão dos motores inválida")
    return version


def asset_node_cap(asset, ceiling=NODE_CAP):
    cap = asset.get("uci_node_cap", NODE_CAP)
    if type(cap) is not int or not 10_000 <= cap <= ceiling:
        raise ValueError("Invalid qualified individual node cap")
    return cap


def node_caps(resources, slugs):
    """Validate frozen per-player budgets, including legacy uniform snapshots."""
    mode = resource_mode(resources)
    registry = _registry(mode, resource_version(resources))
    expected = {slug: asset_node_cap(registry[slug], NODE_CEILINGS[mode]) for slug in slugs}
    recorded = resources.get("node_caps")
    if recorded is None:
        if resources.get("node_cap") != NODE_CAP or any(v != NODE_CAP for v in expected.values()):
            raise ValueError("Missing individual node caps")
    elif (not isinstance(recorded, dict)
          or any(type(recorded.get(s)) is not int or recorded[s] != v for s, v in expected.items())
          or ("node_cap" in resources and
              (resources["node_cap"] != NODE_CAP or any(v != NODE_CAP for v in expected.values())))):
        raise ValueError("Qualified node caps mismatch")
    return expected


PHASES = ("opening", "middlegame", "endgame")


def asset_phase_recipes(asset, ceiling=NODE_CAP):
    """Optional per-phase depth and node cap from a strength-equivalence fallback."""
    recipes = asset.get("phase_recipes")
    if recipes is None:
        return None
    if (not isinstance(recipes, dict) or set(recipes) != set(PHASES)
            or any(not isinstance(r, dict) or set(r) != {"depth", "cap"}
                   or type(r["depth"]) is not int or not 1 <= r["depth"] <= 24
                   or type(r["cap"]) is not int or not 10_000 <= r["cap"] <= ceiling
                   for r in recipes.values())):
        raise ValueError("Invalid qualified phase recipes")
    return {p: {"depth": recipes[p]["depth"], "cap": recipes[p]["cap"]} for p in PHASES}


def phase_recipes(resources, slugs):
    """Validate recorded per-phase budgets against the frozen registry."""
    mode = resource_mode(resources)
    registry = _registry(mode, resource_version(resources))
    expected = {s: asset_phase_recipes(registry[s], NODE_CEILINGS[mode]) for s in slugs}
    recorded = resources.get("phase_recipes") or {}
    if any(recorded.get(s) != v for s, v in expected.items()):
        raise ValueError("Qualified phase recipes mismatch")
    return expected


def turn_limit(resources, slug, board):
    """Depth and node cap for the side to move, honoring per-phase recipes."""
    recipes = phase_recipes(resources, (slug,))[slug]
    if recipes is None:
        return resources["depths"][slug], node_caps(resources, (slug,))[slug]
    from .fischer_baseline import phase
    chosen = recipes[phase(board)]
    return chosen["depth"], chosen["cap"]


def search_limit(resources, white, black):
    caps = node_caps(resources, (white, black))
    depths = resources["depths"]
    prefix = f"depth-white={depths[white]};depth-black={depths[black]};"
    recipes = phase_recipes(resources, (white, black))
    suffix = "".join(f";phase-{side}={_compact(recipes[slug])}"
                     for side, slug in (("white", white), ("black", black)) if recipes[slug])
    if caps[white] == caps[black]:
        return prefix + f"nodes={caps[white]}" + suffix
    return prefix + f"nodes-white={caps[white]};nodes-black={caps[black]}" + suffix


def _compact(recipes):
    return ",".join(f"{p}:{recipes[p]['depth']}/{recipes[p]['cap']}" for p in PHASES)


def check_strength_release(slug, a):
    """A strength-equivalence pass keeps its confirmed statistics and recipe."""
    required = ("alias", "historical_source_sha256", "historical_book_digest", "qualification_run_id",
                "qualification_artifact", "qualification_report_sha256", "profile_base64", "practical_evidence")
    if (a.get("release_scope") != "MAINTAINER_APPROVED_PRODUCT" or a.get("test_gate") != "PRODUCT_PASS"
            or a.get("criterion_sha256") != STRENGTH_CRITERION or any(not a.get(k) for k in required)):
        raise ValueError("Incomplete strength release: " + slug)
    profile = sha256(base64.b64decode(a["profile_base64"], validate=True)).hexdigest()
    if profile != a["hashes"]["profile"] or a["alias"] != "Seq" + profile[:16]:
        raise ValueError("Frozen profile bytes mismatch: " + slug)
    recipes = asset_phase_recipes(a)
    # Fallback releases use the preregistered 95% interval. The full decision
    # rule is replayed against strength_equivalence.decide in the tests.
    level, key = (0.95, "ci95") if recipes else (0.90, "ci90")
    evidence = a["evidence"]
    if "extension" in a:
        extension = a["extension"]
        if extension["sha256"] != STRENGTH_EXTENSION or extension["attempt"] not in EXTENSION_INTERVALS:
            raise ValueError("Unknown strength extension: " + slug)
        level, key = EXTENSION_INTERVALS[extension["attempt"]]
        peak = extension["peak_evidence"]["point"]
        if peak and min(peak["support"].values()) >= 8 and abs(peak["global"]) > 0.5:
            raise ValueError("Strength evidence invalid at the peak: " + slug)
    if (evidence.get("interval_level", 0.90) != level or evidence["games"] < 20
            or not all(abs(v) <= 0.5 for v in (evidence["point"]["global"], *evidence[key]["global"]))
            or not all(abs(v) <= 1 for v in evidence["point"]["phase"].values())
            or not all(g["usable"] for g in a["practical_evidence"]["games"])
            or len(a["practical_evidence"]["games"]) != 4):
        raise ValueError("Strength evidence invalid: " + slug)


def assets():
    from .conversion_policy import require_review
    doc = json.loads(files("chesssim.data").joinpath("qualified_game_assets.json").read_text())
    result = doc["players"]
    if not LEGACY_SLUGS <= set(result) or any(a["status"] != "FROZEN_GAME_ASSET" for a in result.values()):
        raise ValueError("Qualified roster is not frozen")
    for slug, asset in result.items():
        require_review(slug, asset)
        asset_node_cap(asset)
    for slug in set(result) - LEGACY_SLUGS:
        a = result[slug]
        if a.get("partition_version") == STRENGTH_PARTITION:
            check_strength_release(slug, a)
            continue
        if a.get("partition_version") == "cp-global-recovery-v3":
            if (a.get("release_scope") != "MAINTAINER_APPROVED_PRODUCT"
                    or not a.get("qualification_run_id") or not a.get("qualification_artifact_id")
                    or not a.get("qualification_report_sha256") or not a.get("historical_source_sha256")
                    or not a.get("historical_book_digest") or not a.get("alias")
                    or not a.get("profile_base64") or not a.get("hashes", {}).get("profile")
                    or not a.get("test_gate")):
                raise ValueError("Incomplete explicit product release: " + slug)
            if sha256(base64.b64decode(a["profile_base64"], validate=True)).hexdigest() != a["hashes"]["profile"]:
                raise ValueError("Frozen profile bytes mismatch: " + slug)
            if a.get("evidence_policy") == "cp-numeric-product-v1":
                from .cp_product_policy import assess
                ev = a["evidence"]
                numeric = assess(ev["fit"], ev["tune"], ev["test"])
                if (not numeric["eligible"]
                        or abs(numeric["global_delta_cp"] - ev["global_delta_cp"]) > 1e-9
                        or abs(numeric["absolute_panel_delta_cp"] - ev["absolute_panel_delta_cp"]) > 1e-9
                        or numeric["category"] != ev["category"]
                        or a["test_gate"] not in ("EXCELLENT", "COMPATIBLE",
                                                  "UNCERTAIN_EQUIVALENCE", "INSUFFICIENT_RESERVED_EVIDENCE")):
                    raise ValueError("Numeric product evidence invalid: " + slug)
            elif slug not in ("chiburdanidze", "vachier-lagrave") or a["test_gate"] != "NOT_RUN_DEVELOPMENT_FAILED":
                raise ValueError("Unknown explicit product exception: " + slug)
            continue
        if (a.get("partition_version") != "product-development-v2"
                or a.get("release_scope") != "FULL_PRODUCT"
                or not a.get("qualification_run_id")
                or not a.get("release_artifact_ids")
                or len(set(a["release_artifact_ids"])) != 2
                or not a.get("wave_variant")
                or not a.get("historical_book_digest")
                or not a.get("historical_source_sha256")
                or not a.get("hashes", {}).get("profile")
                or not a.get("alias")):
            raise ValueError("Incomplete reviewed release: " + slug)
    return result


_checked = (None, None)


def _registry(mode=MODE, version=None):
    """The checked registry, read again only when its file changes.

    Every saved game is validated against it, so parsing it each time made
    history checks compete with the clocks of simultaneous games. Read-only.
    """
    if mode == CALIBRATED:
        from .calibrated_runtime import registry
        return registry(version)
    global _checked
    stat = files("chesssim.data").joinpath("qualified_game_assets.json").stat()
    key = (assets, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    if _checked[0] != key:
        _checked = (key, assets())
    return _checked[1]


SLUGS = frozenset(assets())
for _slug, _asset in assets().items():
    if _slug not in LEGACY_SLUGS:
        BOOKS[_slug] = (_asset["historical_book_digest"], "digest")
        PROFILE_KEYS[_slug] = "profile"


def mode_slugs(mode=MODE):
    """Players that can play in one family."""
    return SLUGS if mode == MODE else frozenset(_registry(mode))


def bundle_name(mode=MODE):
    if mode == CALIBRATED:
        from .calibrated_runtime import bundle_name as calibrated_name
        return calibrated_name()
    if SLUGS == LEGACY_SLUGS:
        return VERSION
    raw = json.dumps(assets(), sort_keys=True, separators=(",", ":")).encode()
    return VERSION + "-" + sha256(raw).hexdigest()[:16]


UNAVAILABLE = (
    "Motores homologados ausentes ou desatualizados nesta instalação. "
    "Execute: python -m chesssim.qualified_runtime prepare --rodent PASTA")
CALIBRATED_UNAVAILABLE = (
    "Motores da nova calibração ausentes ou desatualizados nesta instalação. "
    "Execute: python -m chesssim.calibrated_runtime prepare --rodent PASTA")
RETIRED = ("Esta competição foi criada com o Legado, que foi retirado. Ela continua "
           "disponível para consulta; crie outra para jogar.")


def new_event(raw):
    """Every new real event is homologated or calibrated; legacy ones can only be read."""
    if type(raw) is not dict or raw.get("execution_mode", "engine_full") != "engine_full":
        return raw
    mode = raw.get("personality_mode", MODE)
    if type(mode) is not str or mode not in MODES:
        raise ValueError("Escolha os motores homologados ou os da nova calibração")
    return {**raw, "personality_mode": mode}


def unavailable(mode=MODE):
    return CALIBRATED_UNAVAILABLE if mode == CALIBRATED else UNAVAILABLE


def is_retired(config):
    return config.get("execution_mode") == "engine_full" and config.get("personality_mode") not in MODES


def validate_mode(raw, slugs, *, real=True):
    mode = raw.get("personality_mode", "legacy")
    if type(mode) is not str or mode not in ("legacy", *MODES):
        raise ValueError("Modo de personalidade inválido")
    if mode == MODE and (not real or not slugs or not set(slugs) <= SLUGS):
        raise ValueError("Modo homologado exige apenas motores homologados e execução real")
    if mode == CALIBRATED and (not real or not slugs or not set(slugs) <= mode_slugs(CALIBRATED)):
        raise ValueError("A nova calibração exige motores calculados e execução real")
    return {"personality_mode": mode} if mode in MODES else (
        {"personality_mode": "legacy"} if "personality_mode" in raw else {})


def expected_book(slug, mode=MODE, version=None):
    return (_registry(CALIBRATED, version)[slug]["historical_book_digest"], "digest") if mode == CALIBRATED else BOOKS[slug]


def expected_profile(slug, mode=MODE, version=None):
    key = "profile" if mode == CALIBRATED else PROFILE_KEYS[slug]
    return _registry(mode, version)[slug]["hashes"][key]


def book_digest(book, slug, mode=MODE):
    expected, method = expected_book(slug, mode)
    if method == "bytes":
        data = (json.dumps(book, sort_keys=True, separators=(",", ":")) + "\n").encode()
        actual = sha256(data).hexdigest()
    else:
        from .fischer_full_games import digest
        actual = digest(book)
    if actual != expected:
        raise ValueError("Repertório homologado divergente: " + slug)
    return actual


def player_for(slug, asset):
    p = find_player(slug)
    alias = asset.get("alias", p.rodent_alias)
    return replace(p, rodent_alias=alias, rodent_file=alias.lower() + ".txt")


def prepare(root):
    """Build once from pinned corpora and exact Rodent build; never edit legacy files."""
    from .historical_quality_parity import source_rows
    from .product_peak_profiles import PEAKS, source, render
    from .product_repertoires import PERIODS, build, audit
    from .tal_strength_doe import render_tal_variant
    root = Path(root).resolve(strict=True)
    target = root / bundle_name()
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    registry = assets()
    if file_hash(root / "rodent-iv-plain.exe") != registry["fischer"]["hashes"]["rodent"]:
        raise ValueError("Rodent executável não homologado")
    sources = source_rows()
    for slug in PEAKS:
        sources[slug] = source(slug)
    with TemporaryDirectory(prefix=".qualified-", dir=root) as tmp:
        folder = Path(tmp) / VERSION
        folder.mkdir()
        shutil.copy2(root / "rodent-iv-plain.exe", folder / "rodent-iv-plain.exe")
        shutil.copytree(root / "personalities", folder / "personalities")
        if (root / "books").is_dir():
            shutil.copytree(root / "books", folder / "books")
        directory = folder / "personalities"
        books = folder / "qualified-books"
        books.mkdir()
        additions = {}
        active = registered_aliases(directory / "basic.ini")
        for slug, asset in registry.items():
            original = find_player(slug)
            p = player_for(slug, asset)
            if asset.get("partition_version") in EMBEDDED_PARTITIONS:
                from .roster_product_wave import source as wave_source, product_book
                data = wave_source(slug)
                if sha256(data[0]).hexdigest() != asset["historical_source_sha256"]:
                    raise ValueError("Reviewed source changed: " + slug)
                book = product_book(slug, data)
                raw = base64.b64decode(asset["profile_base64"], validate=True)
                if sha256(raw).hexdigest() != asset["hashes"]["profile"]:
                    raise ValueError("Frozen profile bytes mismatch: " + slug)
                path = directory / p.profile_filename
                if path.exists() and path.read_bytes() != raw:
                    raise ValueError("Frozen profile filename collision: " + slug)
                path.write_bytes(raw)
            elif slug not in LEGACY_SLUGS:
                from .roster_product_wave import overlay, source as wave_source, product_book, repair_blank_search
                if slug == "topalov" and asset["wave_variant"] == "balanced":
                    # Freeze the recovered recipe independently of experimental
                    # shortlist changes. This is the same repair/render sequence
                    # used by the successful Topalov calibration and release.
                    control = root / "personalities/simple.txt"
                    if file_hash(control) != asset["hashes"]["simple_control"]:
                        raise ValueError("Reviewed Simple control changed")
                    validate(root, original, original)
                    raw = (root / "personalities" / original.profile_filename).read_text(encoding="utf-8-sig")
                    repaired = repair_blank_search(raw, control.read_text(encoding="utf-8-sig"))
                    if p.rodent_alias != original.rodent_alias + "WaveBalanced":
                        raise ValueError("Reviewed Topalov alias mismatch")
                    (directory / p.profile_filename).write_text(
                        render(repaired, asset["overrides"]), encoding="utf-8")
                else:
                    with TemporaryDirectory(prefix="wave-profile-") as wtmp:
                        wave_dir = Path(wtmp) / "rodent"
                        base = Path(wtmp) / "base"
                        base.mkdir()
                        shutil.copy2(root / "rodent-iv-plain.exe", base / "rodent-iv-plain.exe")
                        shutil.copytree(root / "personalities", base / "personalities")
                        if (root / "books").is_dir():
                            shutil.copytree(root / "books", base / "books")
                        variants, params = overlay(base, wave_dir, slug)
                        selected = variants[asset["wave_variant"]]
                        if selected.rodent_alias != p.rodent_alias or params[asset["wave_variant"]] != asset["overrides"]:
                            raise ValueError("Reviewed candidate recipe mismatch: " + slug)
                        shutil.copy2(wave_dir / "personalities" / selected.profile_filename,
                                     directory / p.profile_filename)
                data = wave_source(slug)
                if sha256(data[0]).hexdigest() != asset["historical_source_sha256"]:
                    raise ValueError("Reviewed source changed: " + slug)
                book = product_book(slug, data)
            else:
                book = build(slug, sources[slug], period=(PERIODS | PEAKS)[slug])
            if slug in LEGACY_SLUGS and asset.get("overrides"):
                raw = (directory / original.profile_filename).read_text(encoding="utf-8-sig")
                renderer = render_tal_variant if slug == "tal" else render
                (directory / p.profile_filename).write_text(
                    renderer(raw, asset["overrides"]), encoding="utf-8", newline="\n")
            if p.rodent_alias in active:
                if active[p.rodent_alias] != p.profile_filename:
                    raise ValueError("Alias conflitante")
            else:
                additions[p.rodent_alias] = p.profile_filename
            audit(book)
            book_digest(book, slug)
            (books / (slug + ".json")).write_text(json.dumps(book, sort_keys=True), encoding="utf-8")
        ini = directory / "basic.ini"
        ini.write_text(add_to_first_set(ini.read_text(), additions), encoding="utf-8")
        resolve_bundle(folder, sorted(SLUGS))
        folder.rename(target)
    return target


def resolve_bundle(folder, slugs, mode=MODE):
    slugs = list(slugs)
    validate_mode({"personality_mode": mode}, slugs)
    registry = assets() if mode == MODE else _registry(mode)
    ceiling = NODE_CEILINGS[mode]
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(unavailable(mode))
    players, books, depths = {}, {}, {}
    profiles, book_hashes = {}, {}
    engine_hash = file_hash(folder / "rodent-iv-plain.exe")
    for slug in slugs:
        asset = registry[slug]
        p = player_for(slug, asset)
        exe, paths = validate(folder, p, p)
        profile = file_hash(paths[slug])
        if (file_hash(exe) != engine_hash or engine_hash != asset["hashes"]["rodent"]
                or profile != expected_profile(slug, mode)):
            raise ValueError("Motor ou perfil homologado divergente: " + slug)
        book = load_opening_book(folder / "qualified-books" / (slug + ".json"), slug)
        book_hashes[slug] = book_digest(book, slug, mode)
        profiles[slug] = profile
        players[slug], books[slug], depths[slug] = p, book, asset["depth"]
    resources = {"engine_sha256": engine_hash, "profile_sha256": profiles,
                 "book_sha256": book_hashes, "depths": depths,
                 "personality_mode": mode, "version": VERSIONS[mode]}
    caps = {slug: asset_node_cap(registry[slug], ceiling) for slug in slugs}
    recipes = {slug: asset_phase_recipes(registry[slug], ceiling) for slug in slugs}
    if any(recipes.values()):
        resources["phase_recipes"] = {s: r for s, r in recipes.items() if r}
    if mode == MODE and all(v == NODE_CAP for v in caps.values()):
        resources["node_cap"] = NODE_CAP
    else:
        resources["node_caps"] = caps
    return players, books, depths, resources


def resolve(root, slugs, mode=MODE):
    slugs = list(slugs)
    if mode == CALIBRATED:
        folder = Path(root) / bundle_name(CALIBRATED)
        return (folder, *resolve_bundle(folder, slugs, CALIBRATED))
    folder = Path(root) / bundle_name()
    if set(slugs) <= LEGACY_SLUGS and not folder.exists():
        folder = Path(root) / VERSION
    return (folder, *resolve_bundle(folder, slugs))


def headers(game, white, black, resources, seed, number):
    caps = node_caps(resources, (white, black))
    game.headers.update({
        "PersonalityMode": resource_version(resources), "WhiteBookSHA256": resources["book_sha256"][white],
        "BlackBookSHA256": resources["book_sha256"][black],
        "ProductDepthWhite": str(resources["depths"][white]),
        "ProductDepthBlack": str(resources["depths"][black]),
        "OpeningSeed": str(seed), "OpeningGameNumber": str(number),
    })
    recipes = phase_recipes(resources, (white, black))
    for side, slug in (("White", white), ("Black", black)):
        if recipes[slug]:
            game.headers[f"PhaseRecipes{side}"] = _compact(recipes[slug])
        else:
            game.headers.pop(f"PhaseRecipes{side}", None)
    if caps[white] == caps[black] == NODE_CAP:
        game.headers["NodeCap"] = str(NODE_CAP)
        game.headers.pop("NodeCapWhite", None)
        game.headers.pop("NodeCapBlack", None)
    else:
        game.headers.pop("NodeCap", None)
        game.headers["NodeCapWhite"] = str(caps[white])
        game.headers["NodeCapBlack"] = str(caps[black])


def verify_headers(game, white, black, resources, seed, number):
    import chess.pgn
    mode = resources.get("personality_mode")
    if mode not in MODES or resources.get("version") not in KNOWN_VERSIONS[mode]:
        raise ValueError("Snapshot homologado inválido")
    version = resources["version"]
    registry = _registry(mode, version)
    node_caps(resources, (white, black))
    for slug in (white, black):
        asset = registry[slug]
        if (resources["engine_sha256"] != asset["hashes"]["rodent"]
                or resources["profile_sha256"][slug] != expected_profile(slug, mode, version)
                or resources["book_sha256"][slug] != expected_book(slug, mode, version)[0]
                or resources["depths"][slug] != asset["depth"]):
            raise ValueError("Snapshot homologado divergente")
    expected = chess.pgn.Game()
    headers(expected, white, black, resources, seed, number)
    for key in ("PersonalityMode", "WhiteBookSHA256", "BlackBookSHA256",
                "ProductDepthWhite", "ProductDepthBlack", "NodeCap", "NodeCapWhite", "NodeCapBlack",
                "PhaseRecipesWhite", "PhaseRecipesBlack", "OpeningSeed",
                "OpeningGameNumber"):
        if game.headers.get(key) != expected.headers.get(key):
            raise ValueError("Proveniência homologada divergente: " + key)


def verify_openings(game, white, black, books, seed, number):
    board = game.board()
    for move in game.mainline_moves():
        slug = white if board.turn else black
        expected = select_book_move(books[slug], board, seed=seed, game_number=number)
        if expected is not None and expected != move:
            raise ValueError("Lance divergente do repertório homologado")
        if move not in board.legal_moves:
            raise ValueError("Lance ilegal")
        board.push(move)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("prepare", "check"))
    p.add_argument("--rodent", type=Path, required=True)
    a = p.parse_args()
    if a.action == "prepare":
        print(prepare(a.rodent))
    else:
        print(json.dumps(resolve(a.rodent, sorted(SLUGS))[-1], sort_keys=True))


if __name__ == "__main__":
    main()
