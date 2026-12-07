from chesssim.cp_measure_reuse import MoveCache
from chesssim import cp_directional as directional


def test_key_is_profile_and_position_bound_not_alias_bound():
    row = {"id": "pos", "fen": "same"}
    a = MoveCache.key(row, ("old-name", 20, 100000), "sha")
    assert a == MoveCache.key(row, ("new-name", 20, 100000), "sha")
    assert a != MoveCache.key(row, ("old-name", 21, 100000), "sha")
    assert a != MoveCache.key(row, ("old-name", 20, 100001), "sha")
    assert a != MoveCache.key(row, ("old-name", 20, 100000), "other")
    assert a != MoveCache.key({"id": "other", "fen": "same"}, ("old-name", 20, 100000), "sha")


def test_conflicting_choices_never_reused():
    cache = MoveCache()
    cache.remember("key", "e2e4", {"nodes": 5})
    cache.remember("key", "e2e4", {"nodes": 5})
    assert cache.moves["key"][0] == "e2e4"
    cache.remember("key", "d2d4", {"nodes": 5})
    cache.remember("key", "e2e4", {"nodes": 5})
    assert "key" not in cache.moves and "key" in cache.conflicts


def test_phase_first_small_opening_correction():
    p = {"delta_cp": 0, "numeric": 90,
         "phase_delta": {"opening": -9, "middlegame": 1, "endgame": 2}}
    variants = ["retry-open-up5", "retry-open-down5", "retry-final-up"]
    recipes = directional.probes(("individual", 20, 2000000), p, p, alternatives=variants)
    assert recipes[0] == ("retry-open-up5", 20, 2000000)
    assert len(recipes) <= 12
