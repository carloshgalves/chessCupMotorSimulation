"""Registry-accurate homologated resources, without the real engine bundle."""
from __future__ import annotations

from chesssim import qualified_runtime as qr
from chesssim.opening_books import SCHEMA


def snapshot(slugs):
    registry = qr.assets()
    resources = {
        "engine_sha256": registry[slugs[0]]["hashes"]["rodent"],
        "profile_sha256": {s: registry[s]["hashes"][qr.PROFILE_KEYS[s]] for s in slugs},
        "book_sha256": {s: qr.BOOKS[s][0] for s in slugs},
        "depths": {s: registry[s]["depth"] for s in slugs},
        "personality_mode": qr.MODE, "version": qr.VERSION,
    }
    recipes = {s: recipe for s in slugs if (recipe := qr.asset_phase_recipes(registry[s]))}
    if recipes:
        resources["phase_recipes"] = recipes
    caps = {s: qr.asset_node_cap(registry[s]) for s in slugs}
    if set(caps.values()) == {qr.NODE_CAP}:
        resources["node_cap"] = qr.NODE_CAP
    else:
        resources["node_caps"] = caps
    return resources


def resolve(root, slugs, mode="qualified"):
    """Same shape as ``qualified_runtime.resolve``; empty books force a search."""
    slugs = tuple(slugs)
    if not slugs or not set(slugs) <= qr.SLUGS:
        raise ValueError("Bundle homologado indisponível")
    registry = qr.assets()
    resources = snapshot(slugs)
    books = {s: {"schema": SCHEMA, "player": s, "policy": {"max_plies": 16},
                 "positions": {"white": {}, "black": {}}} for s in slugs}
    return (root, {s: qr.player_for(s, registry[s]) for s in slugs}, books,
            resources["depths"], resources)


def sign(game, match, config):
    """Provenance that the real runner writes on a homologated competition game."""
    resources = snapshot((match["white"], match["black"]))
    game.headers.update({
        "EngineSHA256": resources["engine_sha256"],
        "WhiteProfileSHA256": resources["profile_sha256"][match["white"]],
        "BlackProfileSHA256": resources["profile_sha256"][match["black"]],
    })
    qr.headers(game, match["white"], match["black"], resources,
               match.get("opening_seed", config["seed"]), match["round"])
    return game
